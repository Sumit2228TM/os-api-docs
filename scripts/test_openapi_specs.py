#!/usr/bin/env python3
"""
Tests for docs/<version>/*.yaml:

  1. every file is a valid OpenAPI 3.0 document (openapi-spec-validator);
  2. every example (parameters, request bodies, responses) validates against its schema (jsonschema);
  3. request examples contain all - and for create operations only - the `required` body fields;
  4. path parameters match the URL template, operationIds are unique per version;
  5. every operation not flagged `x-os-route-verified: false` matches a Spring @RequestMapping in WEB-INF/src.

Usage:  python3 scripts/test_openapi_specs.py [docs/master docs/v12.2]      (exit code 1 on failure)
Needs:  pip install openapi-spec-validator jsonschema pyyaml
"""

from __future__ import annotations

import copy
import re
import sys
from collections import Counter
from pathlib import Path

import yaml
from jsonschema import Draft4Validator, FormatChecker
from openapi_spec_validator import validate as validate_openapi

REPO = Path(__file__).resolve().parents[1]
CONTROLLERS = REPO / "WEB-INF" / "src"
HTTP = ("get", "put", "post", "delete", "patch", "head", "options")


def java_routes() -> set[tuple[str, str]]:
    routes = set()
    for f in CONTROLLERS.rglob("*Controller.java"):
        src = f.read_text(errors="ignore")
        cls = re.search(r'@RequestMapping\s*\(\s*(?:value\s*=\s*)?\{?\s*"([^"]*)"[^)]*\)\s*(?:@\w+[^\n]*\n\s*)*public\s+class', src)
        base = cls.group(1) if cls else ""
        for m in re.finditer(r"@RequestMapping\s*\(([^)]*)\)", src):
            args = m.group(1)
            meth = re.search(r"RequestMethod\.(\w+)", args)
            if not meth:
                continue
            vm = re.search(r'value\s*=\s*(\{[^}]*\}|"[^"]*")', args)
            vals = re.findall(r'"([^"]*)"', vm.group(1)) if vm else [""]
            for v in vals:
                p = "/" + base.strip("/") + "/" + v.strip("/")
                p = re.sub(r"/+", "/", p).rstrip("/") or "/"
                routes.add((meth.group(1).lower(), re.sub(r"\{[^}]+\}", "{}", p)))
    return routes


def to_json_schema(node):
    """OpenAPI 3.0 schema -> JSON Schema draft 4 (drop OAS-only keywords, map refs)."""
    if isinstance(node, dict):
        out = {}
        for k, v in node.items():
            if k in ("example", "examples", "xml", "externalDocs", "discriminator", "readOnly", "writeOnly",
                     "deprecated", "nullable") or k.startswith("x-"):
                continue
            if k == "$ref" and isinstance(v, str):
                out[k] = v.replace("#/components/schemas/", "#/definitions/")
            elif k == "properties" and isinstance(v, dict):
                out[k] = {pk: to_json_schema(pv) for pk, pv in v.items()}
            else:
                out[k] = to_json_schema(v)
        return out
    if isinstance(node, list):
        return [to_json_schema(v) for v in node]
    return node


def check_file(path: Path, routes, op_ids: Counter) -> list[str]:
    errors: list[str] = []
    name = path.relative_to(REPO)
    spec = yaml.safe_load(path.read_text())
    try:
        validate_openapi(copy.deepcopy(spec))
    except Exception as e:  # noqa: BLE001
        errors.append(f"{name}: invalid OpenAPI: {str(e).splitlines()[0][:200]}")
    defs = to_json_schema(spec.get("components", {}).get("schemas", {}))
    for ref in sorted(set(re.findall(r"#/components/schemas/([\w.-]+)", yaml.safe_dump(spec)))):
        if ref not in spec.get("components", {}).get("schemas", {}):
            errors.append(f"{name}: dangling $ref to schema '{ref}'")

    def validate_example(where: str, schema, value) -> None:
        js = to_json_schema(schema or {})
        js["definitions"] = defs
        try:
            for e in Draft4Validator(js, format_checker=FormatChecker()).iter_errors(value):
                loc = "/".join(map(str, e.absolute_path))
                errors.append(f"{name}: {where} example invalid at '{loc}': {e.message[:160]}")
        except Exception as e:  # noqa: BLE001 - dangling $ref etc.
            errors.append(f"{name}: {where} schema unusable: {str(e).splitlines()[0][:160]}")

    for p, item in spec.get("paths", {}).items():
        for m, op in item.items():
            if m not in HTTP:
                continue
            op_ids[op.get("operationId")] += 1
            tmpl = re.findall(r"\{([^}]+)\}", p)
            pp = [x["name"] for x in op.get("parameters", []) if x.get("in") == "path"]
            if sorted(tmpl) != sorted(pp):
                errors.append(f"{name}: path params {pp} do not match template {tmpl}")
            for prm in op.get("parameters", []):
                if "example" not in prm:
                    errors.append(f"{name}: parameter '{prm['name']}' has no example")
                else:
                    validate_example(f"parameter '{prm['name']}'", prm.get("schema"), prm["example"])
            rb = op.get("requestBody")
            if rb:
                for ct, media in rb.get("content", {}).items():
                    schema = media.get("schema")
                    exs = media.get("examples") or {}
                    if ct == "application/json" and not exs:
                        errors.append(f"{name}: request body has no example")
                    for ex_name, ex in exs.items():
                        validate_example(f"request '{ex_name}'", schema, ex.get("value"))
                        target = schema
                        if isinstance(schema, dict) and "$ref" in schema:
                            target = spec["components"]["schemas"][schema["$ref"].split("/")[-1]]
                        req = (target or {}).get("required", []) if isinstance(target, dict) else []
                        val = ex.get("value")
                        if ex_name == "minimal" and isinstance(val, dict):
                            extra = sorted(set(val) - set(req))
                            if extra:
                                errors.append(f"{name}: minimal example has non-required fields {extra}")
            for code, resp in op.get("responses", {}).items():
                if "$ref" in resp:
                    continue
                for ct, media in (resp.get("content") or {}).items():
                    if "example" in media:
                        validate_example(f"response {code}", media.get("schema"), media["example"])
                    for ex_name, ex in (media.get("examples") or {}).items():
                        validate_example(f"response {code} '{ex_name}'", media.get("schema"), ex.get("value"))
            if op.get("x-os-route-verified", True):
                key = (m, re.sub(r"\{[^}]+\}", "{}", p))
                if "{entity}" in p:
                    enum = next((x["schema"].get("enum") for x in op["parameters"] if x["name"] == "entity"), []) or []
                    missing = [e for e in enum if (m, key[1].replace("/{}", "/" + e, 1)) not in routes]
                    if missing:
                        errors.append(f"{name}: {m.upper()} {p} not implemented for entity {missing}")
                elif key not in routes:
                    errors.append(f"{name}: {m.upper()} {p} has no matching @RequestMapping (flag it x-os-route-verified: false)")
    for code, resp in spec.get("components", {}).get("responses", {}).items():
        for ct, media in (resp.get("content") or {}).items():
            if "example" in media:
                validate_example(f"components.responses.{code}", media.get("schema"), media["example"])
    return errors


def main(argv: list[str]) -> int:
    dirs = [Path(a) if Path(a).is_absolute() else REPO / a for a in argv] or [REPO / "docs" / "master", REPO / "docs" / "v12.2"]
    routes = java_routes()
    failed = False
    for d in dirs:
        op_ids: Counter = Counter()
        errors: list[str] = []
        files = sorted(d.glob("*.yaml"))
        for f in files:
            errors += check_file(f, routes, op_ids)
        dups = [k for k, v in op_ids.items() if v > 1]
        if dups:
            errors.append(f"{d.name}: duplicate operationIds {dups}")
        bad_files = len({e.split(":")[0] for e in errors})
        print(f"{d.relative_to(REPO)}: {len(files)} specs, {len(files) - bad_files} passed, {len(errors)} problems")
        for e in errors:
            print("  - " + e)
        failed |= bool(errors)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
