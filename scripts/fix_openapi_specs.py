#!/usr/bin/env python3
"""
Post-process the per-endpoint OpenAPI 3.0.3 specs in docs/<version>/*.yaml in place.

Keeps one YAML file per endpoint (same names) and fixes what the generator gets wrong:
  * info.version, real server URL template, HTTP Basic as an alternative to X-OS-API-TOKEN,
    public (token-free) endpoints;
  * routes that do not exist in the Java controllers (see openapi_curated.ROUTES / UNVERIFIED);
  * path parameters named differently from the URL template, typed/described/exemplified parameters;
  * DTO properties the generator missed (fields with initializers), empty `schema:` values,
    Java `Date` fields (epoch milliseconds in responses, several input formats accepted);
  * file uploads as multipart/form-data;
  * error responses as OpenSpecimen really returns them (400 / 401 / 500 only - there is no 403/404,
    not-found and access-denied are 400 with an entity specific code);
  * request examples with only the required fields (openapi_curated.BODIES), `required` lists,
    response examples consistent with the request and valid against the schema;
  * human readable summaries, unique operationIds, a ready-to-run curl sample per operation.

Usage:  python3 scripts/fix_openapi_specs.py [docs/master docs/v12.2 ...]
"""

from __future__ import annotations

import copy
import json
import re
import sys
from pathlib import Path
from typing import Any

import yaml

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))

import generate_openapi_specs as gen  # noqa: E402
from openapi_curated import (  # noqa: E402
    BODIES, CANONICAL_VALUES, FORM_DATA_SCHEMAS, IDS, NOT_FOUND_CODES, PUBLIC_OPS, RESPONSE_EXAMPLES, RESPONSE_SCHEMAS, ROUTES,
    SAMPLE_STRINGS, UNVERIFIED,
)

REPO = SCRIPTS.parent
MESSAGES = REPO / "WEB-INF" / "resources" / "errors" / "messages.properties"
HTTP_METHODS = ("get", "put", "post", "delete", "patch", "head", "options")
REF = "#/components/schemas/"
DATE_SCHEMA = {"$ref": REF + "OsDateTime"}


# ---------------------------------------------------------------------------------------------
# YAML I/O (block style, multi-line strings as literal blocks, key order preserved)
# ---------------------------------------------------------------------------------------------
class _Dumper(yaml.SafeDumper):
    def ignore_aliases(self, data: Any) -> bool:  # never emit &anchors / *aliases
        return True


def _str_rep(dumper: yaml.SafeDumper, data: str):
    if "\n" in data:
        return dumper.represent_scalar("tag:yaml.org,2002:str", data, style="|")
    return dumper.represent_scalar("tag:yaml.org,2002:str", data)


_Dumper.add_representer(str, _str_rep)


def dump(spec: dict, path: Path) -> None:
    text = yaml.dump(spec, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=200, indent=2)
    path.write_text(text, encoding="utf-8")


# ---------------------------------------------------------------------------------------------
# Error messages (real texts from messages.properties)
# ---------------------------------------------------------------------------------------------
def load_messages() -> dict[str, str]:
    msgs: dict[str, str] = {}
    if MESSAGES.exists():
        for line in MESSAGES.read_text(encoding="utf-8", errors="replace").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                msgs[k.strip()] = v.strip()
    return msgs


MSGS = load_messages()


def message_for(code: str, *params: Any) -> str:
    text = MSGS.get(code.lower(), "") or code.replace("_", " ").capitalize() + "."
    # {1, choice, 1#Specimen | 2#Specimens} -> singular form
    text = re.sub(r"\{\d+,\s*[cC]hoice,\s*([^}]*)\}",
                  lambda m: re.split(r"\|", m.group(1))[0].split("#", 1)[-1].strip(), text)
    for i, p in enumerate(params):
        text = text.replace("{%d}" % i, str(p))
    text = re.sub(r"\{\d+\}", "", text)
    return re.sub(r"\s+", " ", text).replace(" .", ".").strip()


def err(code: str, *params: Any) -> list[dict[str, str]]:
    return [{"code": code, "message": message_for(code, *params)}]


# ---------------------------------------------------------------------------------------------
# Schema helpers
# ---------------------------------------------------------------------------------------------
def resolve(spec: dict, schema: Any) -> dict:
    seen = 0
    while isinstance(schema, dict) and "$ref" in schema and seen < 20:
        schema = spec["components"]["schemas"].get(schema["$ref"].split("/")[-1], {})
        seen += 1
    return schema if isinstance(schema, dict) else {}


def ref_name(schema: Any) -> str | None:
    if isinstance(schema, dict):
        if "$ref" in schema:
            return schema["$ref"].split("/")[-1]
        if schema.get("type") == "array" and isinstance(schema.get("items"), dict) and "$ref" in schema["items"]:
            return schema["items"]["$ref"].split("/")[-1]
    return None


def is_date_schema(s: Any) -> bool:
    return isinstance(s, dict) and s.get("type") == "string" and s.get("format") == "date-time"


def walk_schemas(node: Any, fn) -> Any:
    """Apply fn to every schema-like dict bottom-up (properties, items, additionalProperties)."""
    if isinstance(node, dict):
        if "properties" in node and isinstance(node["properties"], dict):
            for k, v in list(node["properties"].items()):
                node["properties"][k] = walk_schemas(v, fn)
        if isinstance(node.get("items"), dict):
            node["items"] = walk_schemas(node["items"], fn)
        if isinstance(node.get("additionalProperties"), dict):
            node["additionalProperties"] = walk_schemas(node["additionalProperties"], fn)
        return fn(node)
    return node


STANDARD_SCHEMAS = {
    "OsDate": {
        "type": "string", "format": "date",
        "description": "Calendar date `yyyy-MM-dd`.", "example": "2026-12-08",
    },
    "OsDateTime": {
        "description": (
            "Java `Date`. **Responses** carry epoch milliseconds (e.g. `1765180800000`). **Requests** accept "
            "epoch milliseconds, `yyyy-MM-dd` or ISO-8601 date-time (`2026-12-08T10:00:00Z`)."
        ),
        "anyOf": [
            {"type": "integer", "format": "int64", "description": "Epoch milliseconds"},
            {"type": "string", "format": "date-time"},
            {"type": "string", "format": "date"},
        ],
        "example": 1765180800000,
    },
    "ErrorMessage": {
        "type": "object",
        "description": "One REST error (`com.krishagni.catissueplus.rest.ErrorMessage`).",
        "required": ["code", "message"],
        "properties": {
            "code": {"type": "string", "description": "Error code, e.g. `SPECIMEN_NOT_FOUND`.", "example": "SPECIMEN_NOT_FOUND"},
            "message": {"type": "string", "description": "Localised message.", "example": "Specimen 1001 does not exist."},
        },
    },
    "ErrorResponse": {
        "type": "array",
        "description": "Error payload: JSON array of `ErrorMessage` (`RestErrorController`).",
        "items": {"$ref": REF + "ErrorMessage"},
    },
}


# ---------------------------------------------------------------------------------------------
# Java route index: (method, normalised path) -> HTTP status from @ResponseStatus (Spring default 200)
# ---------------------------------------------------------------------------------------------
def java_route_status() -> dict[tuple[str, str], str]:
    out: dict[tuple[str, str], str] = {}
    for f in (REPO / "WEB-INF" / "src").rglob("*Controller.java"):
        src = f.read_text(errors="ignore")
        cls = re.search(r'@RequestMapping\s*\(\s*(?:value\s*=\s*)?\{?\s*"([^"]*)"[^)]*\)\s*(?:@\w+[^\n]*\n\s*)*public\s+class', src)
        base = cls.group(1) if cls else ""
        for m in re.finditer(r"@RequestMapping\s*\(([^)]*)\)((?:\s*@\w+(?:\([^)]*\))?)*)\s*public", src):
            args, annotations = m.group(1), m.group(2)
            meth = re.search(r"RequestMethod\.(\w+)", args)
            if not meth:
                continue
            st = re.search(r"HttpStatus\.(\w+)", annotations)
            code = {"OK": "200", "CREATED": "201", "NO_CONTENT": "204", "ACCEPTED": "202"}.get(st.group(1) if st else "OK", "200")
            vm = re.search(r'value\s*=\s*(\{[^}]*\}|"[^"]*")', args)
            for v in (re.findall(r'"([^"]*)"', vm.group(1)) if vm else [""]):
                pth = re.sub(r"/+", "/", "/" + base.strip("/") + "/" + v.strip("/")).rstrip("/") or "/"
                out[(meth.group(1).lower(), re.sub(r"\{[^}]+\}", "{}", pth))] = code
    return out


JAVA_STATUS = java_route_status()

# Fields the server fills in on create, per DTO (shown in create responses next to the echoed request).
SERVER_FIELDS = {
    "SpecimenDetail": {"label": "BRC-001-0001-SER-01", "lineage": "New", "specimenClass": "Fluid",
                       "status": "Collected", "activityStatus": "Active"},
    "VisitDetail": {"name": "BRC-001-0001-V1", "status": "Complete", "activityStatus": "Active"},
    "CollectionProtocolRegistrationDetail": {"activityStatus": "Active"},
}


# ---------------------------------------------------------------------------------------------
# 1. Components: missing Java fields, null schemas, dates
# ---------------------------------------------------------------------------------------------
def committed_props(rel_path: str) -> set[tuple[str, str]] | None:
    """(schema, property) pairs of a spec as committed in git HEAD, or None when unavailable."""
    import subprocess
    res = subprocess.run(["git", "show", f"HEAD:{rel_path}"], cwd=REPO, capture_output=True, text=True)
    if res.returncode != 0:
        return None
    doc = yaml.safe_load(res.stdout) or {}
    return {(n, p) for n, sc in ((doc.get("components") or {}).get("schemas") or {}).items()
            for p in ((sc or {}).get("properties") or {})}


_LIBRARY: dict[str, dict[str, dict]] = {}
_PROPS: dict[str, set[tuple[str, str]]] = {}


def committed_version_props(version_dir: Path) -> set[tuple[str, str]]:
    """Union of (schema, property) over all committed specs of one version."""
    key = str(version_dir)
    if key not in _PROPS:
        out: set[tuple[str, str]] = set()
        for p in sorted(version_dir.glob("*.yaml")):
            out |= committed_props(str(p.relative_to(REPO))) or set()
        _PROPS[key] = out
    return _PROPS[key]


def version_only_master_props(version_dir: Path) -> set[tuple[str, str]]:
    """Properties the committed master specs have but this version's never had: real version differences."""
    own = committed_version_props(version_dir)
    master = committed_version_props(version_dir.parent / "master")
    own_schemas = {n for n, _ in own}
    return {(n, p) for n, p in master - own if n in own_schemas}


def version_library(version_dir: Path) -> dict[str, dict]:
    """First committed definition of every schema name across one version's specs (git HEAD)."""
    key = version_dir.name
    if key not in _LIBRARY:
        import subprocess
        lib: dict[str, dict] = {}
        for p in sorted(version_dir.glob("*.yaml")):
            res = subprocess.run(["git", "show", f"HEAD:{p.relative_to(REPO)}"], cwd=REPO, capture_output=True, text=True)
            if res.returncode == 0:
                for n, sc in (((yaml.safe_load(res.stdout) or {}).get("components") or {}).get("schemas") or {}).items():
                    if isinstance(sc, dict) and sc.get("properties"):
                        lib.setdefault(n, sc)
        _LIBRARY[key] = lib
    return _LIBRARY[key]


def import_schema(spec: dict, name: str, library: dict[str, dict]) -> None:
    """Add schema `name` (and everything it references) from the version library or the Java sources."""
    schemas = spec["components"]["schemas"]
    if name in schemas:
        return
    if name in library:
        schemas[name] = copy.deepcopy(library[name])
        for ref in re.findall(r"#/components/schemas/(\w+)", json.dumps(library[name])):
            import_schema(spec, ref, library)
        return
    reg = gen.SchemaRegistry()
    reg.schemas.update(schemas)
    reg.ensure_class_schema(name)
    for k, v in reg.schemas.items():
        schemas.setdefault(k, v)


def augment_from_java(spec: dict, skip: set[tuple[str, str]] | None = None,
                      library: dict[str, dict] | None = None) -> int:
    """Add DTO properties the original generator missed (fields declared with an initializer).

    WEB-INF/src holds the master sources. For other versions, `skip` lists properties that only the
    master spec has (real version differences), so they are not copied into that version."""
    skip = skip or set()
    schemas = spec["components"]["schemas"]
    reg = gen.SchemaRegistry()
    reg.schemas.update({k: v for k, v in schemas.items()})
    added = 0
    for name in list(schemas):
        sc = schemas[name]
        m = re.search(r"From `([^`]+\.java)`", sc.get("description", "") or "")
        if not m or sc.get("type") != "object":
            continue
        path = REPO / m.group(1)
        if not path.exists():
            continue
        try:
            model = gen.parse_java_class(path)
        except Exception:
            continue
        props = sc.setdefault("properties", {}) or {}
        sc["properties"] = props
        for fld in reg._collect_fields(model, set()):
            if fld.name in props or (name, fld.name) in skip:
                continue
            props[fld.name] = reg.java_type_to_schema(fld.java_type)
            added += 1
    for k, v in reg.schemas.items():  # nested DTOs pulled in by the new properties
        if k not in schemas:
            schemas[k] = copy.deepcopy(library.get(k, v)) if library else v
    return added


def fix_component_schemas(spec: dict) -> None:
    schemas = spec["components"]["schemas"]
    for name, sc in list(schemas.items()):
        if sc is None:
            schemas[name] = {"type": "object"}
            continue
        if isinstance(sc, dict) and "properties" in sc and sc["properties"] is None:
            sc["properties"] = {}
        for pname, pv in list((sc.get("properties") or {}).items()):
            if pv is None:
                sc["properties"][pname] = {"description": "Any JSON value (Java `Object`)."}

    def to_date(node: dict) -> dict:
        return copy.deepcopy(DATE_SCHEMA) if is_date_schema(node) else node

    for name, sc in list(schemas.items()):
        if name in STANDARD_SCHEMAS:
            continue
        if is_date_schema(sc):
            schemas[name] = copy.deepcopy(DATE_SCHEMA)
            continue
        walk_schemas(sc, to_date)
        if sc.get("description", "").startswith("Type `Map`"):
            sc["description"] = "Free-form JSON object (Java `Map`)."
            sc["additionalProperties"] = True
    schemas.pop("ErrorMessageList", None)
    for k, v in STANDARD_SCHEMAS.items():
        schemas[k] = copy.deepcopy(v)
    repair_refs(spec)


JAVA_BUILTINS = {"String": {"type": "string"}, "Long": {"type": "integer", "format": "int64"},
                 "Integer": {"type": "integer", "format": "int32"}, "Boolean": {"type": "boolean"},
                 "Double": {"type": "number", "format": "double"}}


def repair_refs(spec: dict) -> None:
    """Fix generator artefacts: static fields emitted as `$ref: static String`, mangled generics."""
    schemas = spec["components"]["schemas"]
    for bad in [n for n in schemas if not re.fullmatch(r"[A-Za-z_][\w.]*", n)]:
        schemas.pop(bad)  # e.g. "String, Object" produced from List<Map<String, Object>>
    for sc in list(schemas.values()):
        props = (sc or {}).get("properties") or {}
        for pname, pv in list(props.items()):
            if isinstance(pv, dict) and "static " in pv.get("$ref", ""):
                props.pop(pname)  # static fields are not serialised

    def fix(node: Any) -> Any:
        if isinstance(node, list):
            return [fix(v) for v in node]
        if not isinstance(node, dict):
            return node
        target = node.get("$ref", "")
        if isinstance(target, str) and target.startswith(REF) and target[len(REF):] not in schemas:
            name = target[len(REF):]
            return dict(JAVA_BUILTINS.get(name, {"type": "object", "additionalProperties": True}))
        return {k: fix(v) for k, v in node.items()}

    spec["paths"] = fix(spec["paths"])
    for name, sc in list(schemas.items()):
        schemas[name] = fix(sc)


# ---------------------------------------------------------------------------------------------
# 2. Operation level
# ---------------------------------------------------------------------------------------------
def human_summary(spec: dict) -> str:
    title = spec.get("info", {}).get("title", "")
    return title.split("—", 1)[-1].strip() if "—" in title else title


def camel(stem: str) -> str:
    parts = stem.split("-")
    return parts[0] + "".join(p.capitalize() for p in parts[1:])


def template_names(path: str) -> list[str]:
    return re.findall(r"\{([^}]+)\}", path)


def sample_for_param(name: str, schema: dict) -> Any:
    if schema.get("enum"):
        return schema["enum"][0]
    t = schema.get("type")
    if t == "array":
        inner = sample_for_param(name, schema.get("items") or {})
        return [inner]
    if t == "boolean":
        return bool(schema.get("default", False)) if isinstance(schema.get("default"), bool) else False
    if t in ("integer", "number"):
        if name in IDS:
            return IDS[name]
        if name.endswith("Id") or name.lower().endswith("id"):
            return IDS["id"]
        if name in ("startAt",):
            return 0
        if name in ("maxResults", "maxRecs"):
            return 100
        return 1
    if name in SAMPLE_STRINGS:
        return SAMPLE_STRINGS[name]
    if "date" in name.lower() or schema.get("format") == "date" or name in ("activeSince",):
        return "2026-12-08"
    if name.lower().endswith("id"):
        return str(IDS["id"])
    return name


PARAM_DESCRIPTIONS = {
    "id": "Numeric identifier of the {entity}.",
    "startAt": "Zero-based index of the first record to return (paging).",
    "maxResults": "Maximum number of records to return (paging).",
    "maxRecs": "Maximum number of records to return.",
    "includeStats": "When true, include usage statistics in each record.",
    "exactMatch": "When true, match names exactly instead of by prefix.",
    "query": "Free-text search string.",
    "searchString": "Free-text search string.",
    "listAll": "When true, return all records the user can access.",
}


def describe_param(p: dict, entity: str) -> str:
    name = p["name"]
    if name in PARAM_DESCRIPTIONS:
        return PARAM_DESCRIPTIONS[name].format(entity=entity)
    words = re.sub(r"([a-z])([A-Z])", r"\1 \2", name).replace("_", " ").lower()
    if p["in"] == "path":
        return f"Path variable `{name}` ({words})."
    return f"Filter / option `{name}` ({words})."


def coerce_default(schema: dict) -> None:
    if not isinstance(schema, dict) or "default" not in schema:
        return
    d = schema["default"]
    t = schema.get("type")
    if t == "array" and not isinstance(d, list):
        schema["default"] = [d]
    elif t == "string" and isinstance(d, bool):
        schema["type"] = "boolean"
        schema.pop("format", None)
    elif t == "string" and not isinstance(d, str):
        schema["default"] = str(d)
    elif t == "integer" and isinstance(d, str):
        try:
            schema["default"] = int(d)
        except ValueError:
            schema.pop("default")
    elif t == "boolean" and isinstance(d, str):
        schema["default"] = d.lower() == "true"


def date_param_schema(schema: dict) -> dict | None:
    """Query/path dates are bound with @DateTimeFormat: `yyyy-MM-dd`, or `yyyy-MM-dd HH:mm` for Instant."""
    ref = schema.get("$ref", "") if isinstance(schema, dict) else ""
    if ref.endswith("/Instant"):
        return {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$",
                "description": "`yyyy-MM-dd HH:mm` (or ISO-8601 instant)", "x-example": "2026-12-01 00:00"}
    if ref.endswith(("/OsDateTime", "/Date", "/OsDate")) or is_date_schema(schema):
        return {"type": "string", "format": "date"}
    return None


def fix_parameters(op: dict, path: str, entity: str, extra: list | None) -> None:
    params = [p for p in (op.get("parameters") or []) if isinstance(p, dict)]
    # Drop file pseudo-parameters (uploads become multipart bodies).
    params = [p for p in params if not (p.get("name") == "file" and p.get("in") in ("path", "query"))]
    names = template_names(path)
    path_params = [p for p in params if p.get("in") == "path"]
    others = [p for p in params if p.get("in") != "path"]
    fixed_path: list[dict] = []
    for i, n in enumerate(names):
        match = next((p for p in path_params if p["name"] == n), None)
        if match is None and i < len(path_params) and path_params[i]["name"] not in names:
            match = path_params[i]
        if match is None:
            match = {"name": n, "in": "path", "required": True, "schema": {"type": "integer", "format": "int64"}}
        match = dict(match)
        match["name"] = n
        match["required"] = True
        if n in ("entity", "module", "property"):
            match["schema"] = {"type": "string"}
        fixed_path.append(match)
    if extra:
        for e in extra:
            if e["in"] == "path":
                fixed_path = [e if p["name"] == e["name"] else p for p in fixed_path]
            else:
                others = [p for p in others if p["name"] != e["name"]] + [e]
    result = []
    for p in fixed_path + others:
        p = dict(p)
        p.setdefault("schema", {"type": "string"})
        p["schema"] = date_param_schema(p["schema"]) or p["schema"]
        coerce_default(p["schema"])
        if p["schema"].get("type") == "array" and isinstance(p["schema"].get("items"), dict):
            coerce_default(p["schema"]["items"])
        if not p.get("description"):
            p["description"] = describe_param(p, entity)
        if p["schema"].get("x-example"):
            p["example"] = p["schema"].pop("x-example")
        if "example" not in p or (p["schema"].get("format") == "date" and not re.match(r"^\d{4}-\d{2}-\d{2}$", str(p["example"]))):
            ex = sample_for_param(p["name"], p["schema"])
            if p["schema"].get("type") == "integer" and isinstance(ex, str):
                ex = IDS["id"]
            p["example"] = ex
        # Keep the key order readable.
        ordered = {k: p[k] for k in ("name", "in", "required", "description", "schema", "example") if k in p}
        ordered.update({k: v for k, v in p.items() if k not in ordered})
        result.append(ordered)
    if result:
        op["parameters"] = result
    else:
        op.pop("parameters", None)


# ---------------------------------------------------------------------------------------------
# Example generation / sanitising against the schema
# ---------------------------------------------------------------------------------------------
SAMPLE_BY_NAME = {
    "label": "BRC-0001-SER-01", "barcode": "BC-0001", "type": "Serum", "specimenClass": "Fluid",
    "lineage": "New", "status": "Collected", "activityStatus": "Active", "name": "Sample name",
    "shortTitle": "BRC-001", "title": "Breast Cancer Cohort Study", "cpShortTitle": "BRC-001",
    "ppid": "BRC-001-0001", "eventLabel": "Baseline", "siteName": "Main Hospital",
    "instituteName": "Example Institute", "firstName": "Jane", "lastName": "Doe",
    "loginName": "jdoe", "emailAddress": "jane.doe@example.org", "domainName": "openspecimen",
    "visitName": "BRC-001-0001-V1", "anatomicSite": "Not Specified", "laterality": "Not Specified",
    "pathology": "Not Specified", "storageType": "Manual", "code": "CODE-01", "value": "Value",
    "attribute": "specimen_type", "description": "Description", "comments": "Comment",
    "quantityUnit": "ml", "objectType": "specimen", "module": "biospecimen", "token": "4b1f0b5c-37f5-4c3e-9a4e-0f0d5d8f9c11",
}


def sample_value(spec: dict, schema: Any, name: str = "", depth: int = 0) -> Any:
    if depth > 3:
        return None
    if isinstance(schema, dict) and "$ref" in schema:
        if schema["$ref"].endswith("/OsDateTime"):
            return 1765180800000
        return sample_value(spec, resolve(spec, schema), name, depth + 1)
    if not isinstance(schema, dict):
        return None
    if "anyOf" in schema:
        return sample_value(spec, schema["anyOf"][0], name, depth)
    if schema.get("enum"):
        return schema["enum"][0]
    t = schema.get("type")
    if t == "object" or "properties" in schema:
        out = {}
        for r in schema.get("required", []) or []:
            v = sample_value(spec, (schema.get("properties") or {}).get(r, {}), r, depth + 1)
            if v is not None:
                out[r] = v
        if not out and "id" in (schema.get("properties") or {}):
            out["id"] = IDS.get(name, IDS["id"]) if name.endswith("Id") else IDS["id"]
        return out
    if t == "array":
        v = sample_value(spec, schema.get("items") or {}, name, depth + 1)
        return [] if v is None else [v]
    if t == "integer":
        if name in IDS:
            return IDS[name]
        return IDS["id"] if name == "id" or name.endswith("Id") else 1
    if t == "number":
        return 5.0 if "qty" in name.lower() or "quantity" in name.lower() else 1.0
    if t == "boolean":
        return False
    if t == "string":
        if schema.get("format") == "date":
            return "2026-12-08"
        if schema.get("format") == "date-time":
            return "2026-12-08T10:00:00Z"
        return SAMPLE_BY_NAME.get(name, name or "text")
    return None


def _type_ok(value: Any, t: str | None) -> bool:
    if t is None:
        return True
    return {
        "string": isinstance(value, str),
        "integer": isinstance(value, int) and not isinstance(value, bool),
        "number": isinstance(value, (int, float)) and not isinstance(value, bool),
        "boolean": isinstance(value, bool),
        "array": isinstance(value, list),
        "object": isinstance(value, dict),
    }.get(t, True)


_MISSING = object()


def sanitize(spec: dict, value: Any, schema: Any, name: str = "", depth: int = 0) -> Any:
    """Return `value` reshaped to match `schema` (unknown keys dropped, types coerced) or _MISSING."""
    if depth > 12:
        return value
    if isinstance(schema, dict) and "$ref" in schema:
        if schema["$ref"].endswith("/OsDateTime"):
            if isinstance(value, bool):
                return _MISSING
            if isinstance(value, (int, str)):
                return value
            return _MISSING
        return sanitize(spec, value, resolve(spec, schema), name, depth + 1)
    if not isinstance(schema, dict) or not schema:
        return value
    if "anyOf" in schema:
        for alt in schema["anyOf"]:
            v = sanitize(spec, value, alt, name, depth + 1)
            if v is not _MISSING:
                return v
        return _MISSING
    t = schema.get("type") or ("object" if "properties" in schema else None)
    if schema.get("enum") and value not in schema["enum"]:
        return _MISSING
    if t == "object":
        if not isinstance(value, dict):
            return _MISSING
        props = schema.get("properties")
        addl = schema.get("additionalProperties")
        out = {}
        for k, v in value.items():
            if props and k in props:
                sv = sanitize(spec, v, props[k], k, depth + 1)
            elif not props or addl:
                sv = v if not isinstance(addl, dict) else sanitize(spec, v, addl, k, depth + 1)
            else:
                continue
            if sv is not _MISSING:
                out[k] = sv
        for r in schema.get("required", []) or []:
            if r not in out and props and r in props:
                sv = sample_value(spec, props[r], r)
                if sv is not None:
                    out[r] = sv
        return out
    if t == "array":
        if not isinstance(value, list):
            return _MISSING
        items = [sanitize(spec, v, schema.get("items") or {}, name, depth + 1) for v in value]
        return [i for i in items if i is not _MISSING]
    if t == "integer":
        if isinstance(value, bool):
            return _MISSING
        if isinstance(value, float) and value.is_integer():
            return int(value)
        if isinstance(value, str) and value.lstrip("-").isdigit():
            return int(value)
        return value if isinstance(value, int) else _MISSING
    if t == "number":
        if isinstance(value, bool):
            return _MISSING
        if isinstance(value, str):
            try:
                return float(value)
            except ValueError:
                return _MISSING
        return value if isinstance(value, (int, float)) else _MISSING
    if t == "boolean":
        if isinstance(value, str) and value.lower() in ("true", "false"):
            return value.lower() == "true"
        return value if isinstance(value, bool) else _MISSING
    if t == "string":
        if isinstance(value, bool):
            return _MISSING
        if isinstance(value, (int, float)):
            return str(value)
        if not isinstance(value, str):
            return _MISSING
        if schema.get("format") == "date-time" and not re.match(r"^\d{4}-\d{2}-\d{2}T", value):
            return _MISSING
        if schema.get("format") == "date" and not re.match(r"^\d{4}-\d{2}-\d{2}$", value):
            return _MISSING
        return value
    return value


def canonicalize(value: Any) -> Any:
    """Rewrite well-known keys to the shared sample dataset so all examples tell one story."""
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            c = CANONICAL_VALUES.get(k)
            if c is not None and type(c) is type(v):
                out[k] = c
            else:
                out[k] = canonicalize(v)
        return out
    if isinstance(value, list):
        return [canonicalize(v) for v in value]
    return value


def deep_merge(base: Any, top: Any) -> Any:
    if isinstance(base, dict) and isinstance(top, dict):
        out = dict(base)
        for k, v in top.items():
            out[k] = deep_merge(base.get(k), v) if k in base else v
        return out
    return top


# ---------------------------------------------------------------------------------------------
# Error responses
# ---------------------------------------------------------------------------------------------
def error_responses(stem: str, method: str, path: str, has_body: bool, public: bool, path_params: list[str]) -> dict:
    seg = path.strip("/").split("/")[0] or ""
    if seg.startswith("{"):
        seg = "specimens"
    examples: dict[str, Any] = {}
    curated = BODIES.get(stem, {})
    if curated.get("error"):
        examples["validationError"] = {"summary": "Required field missing / business rule violated",
                                       "value": err(curated["error"])}
    if has_body:
        examples["invalidRequest"] = {"summary": "Malformed JSON or wrong value type",
                                      "value": err("COMMON_INVALID_REQUEST")}
    if path_params:
        code = NOT_FOUND_CODES.get(seg, "COMMON_INVALID_INPUT")
        first = path_params[0]
        examples["notFound"] = {"summary": "No record for the given identifier (OpenSpecimen returns 400, not 404)",
                                "value": err(code, IDS.get(first, IDS["id"]), 1)}
    if ROUTES.get(stem, {}).get("not_found"):
        code, value = ROUTES[stem]["not_found"]
        examples["notFound"] = {"summary": "No such record (OpenSpecimen returns 400, not 404)", "value": err(code, value)}
    if not public:
        examples["accessDenied"] = {"summary": "Authenticated, but the role lacks rights (OpenSpecimen returns 400, not 403)",
                                    "value": err("RBAC_ACCESS_DENIED")}
    if stem == "sign-in":
        examples = {"invalidCredentials": {"summary": "Wrong login name or password", "value": err("AUTH_INVALID_CREDENTIALS")},
                    "invalidRequest": examples.get("invalidRequest")}
    if not examples:
        examples["invalidInput"] = {"summary": "Invalid input", "value": err("COMMON_INVALID_INPUT", "...")}
    out = {
        "400": {
            "description": (
                "Validation, business-rule, not-found or access-denied error (`ErrorType.USER_ERROR`). "
                "OpenSpecimen reports all of these with HTTP 400; inspect `code` to tell them apart."
            ),
            "content": {"application/json": {"schema": {"$ref": REF + "ErrorResponse"},
                                              "examples": {k: v for k, v in examples.items() if v}}},
        },
    }
    if not public:
        out["401"] = {"$ref": "#/components/responses/Unauthorized"}
    out["500"] = {"$ref": "#/components/responses/InternalError"}
    return out


COMMON_RESPONSES = {
    "Unauthorized": {
        "description": (
            "Missing, invalid or expired `X-OS-API-TOKEN` / Basic credentials. Sent by `AuthTokenFilter` via "
            "`HttpServletResponse.sendError`, so the body is the servlet container's error page, not JSON."
        ),
        "content": {"text/html": {"schema": {"type": "string"},
                                  "example": "You must supply valid credentials to access the OpenSpecimen REST API"}},
    },
    "InternalError": {
        "description": "Unexpected server failure (`ErrorType.SYSTEM_ERROR`, code `internal_error`).",
        "content": {"application/json": {"schema": {"$ref": REF + "ErrorResponse"},
                                          "example": [{"code": "internal_error",
                                                       "message": message_for("internal_error", "7f3c2a")}]}},
    },
}


# ---------------------------------------------------------------------------------------------
# curl sample
# ---------------------------------------------------------------------------------------------
def curl_sample(method: str, path: str, params: list[dict], body: Any, multipart: bool, public: bool) -> str:
    url_path = path
    query = []
    for p in params:
        if p["in"] == "path":
            url_path = url_path.replace("{%s}" % p["name"], str(p.get("example")))
        elif p["in"] == "query" and p.get("required"):
            v = p.get("example")
            v = ",".join(map(str, v)) if isinstance(v, list) else str(v).lower() if isinstance(v, bool) else v
            query.append(f"{p['name']}={v}")
    url = "https://<host>/openspecimen/rest/ng" + url_path + ("?" + "&".join(query) if query else "")
    lines = [f'curl -X {method.upper()} "{url}"' if method != "head" else f'curl -I "{url}"']
    if not public:
        lines.append('-H "X-OS-API-TOKEN: $OS_TOKEN"')
    if multipart:
        lines.append('-F "file=@/path/to/file"')
    elif body is not None:
        lines.append('-H "Content-Type: application/json"')
        lines.append("-d '" + json.dumps(body, ensure_ascii=False).replace("'", "'\\''") + "'")
    return " \\\n  ".join(lines)


# ---------------------------------------------------------------------------------------------
# Main per-file fix
# ---------------------------------------------------------------------------------------------
def fix_spec(path: Path, version: str, used_op_ids: set[str]) -> dict:
    stem = path.stem
    spec = yaml.safe_load(path.read_text(encoding="utf-8"))
    report = {"file": str(path.relative_to(REPO)), "changes": []}

    # ---- info / servers / security ----------------------------------------------------------
    info = spec.setdefault("info", {})
    info["version"] = version
    desc = info.get("description", "") or ""
    desc = desc.replace("generated from repository inspection.", "documented from the OpenSpecimen Java sources.")
    info["description"] = desc
    spec["servers"] = [{
        "url": "{scheme}://{host}/{context}/rest/ng",
        "description": "OpenSpecimen REST API",
        "variables": {
            "scheme": {"default": "https", "enum": ["https", "http"]},
            "host": {"default": "localhost:8080", "description": "Host name and port of the OpenSpecimen server"},
            "context": {"default": "openspecimen", "description": "Web application context path"},
        },
    }]
    comps = spec.setdefault("components", {})
    comps["securitySchemes"] = {
        "ApiToken": {"type": "apiKey", "in": "header", "name": "X-OS-API-TOKEN",
                     "description": "Token returned by `POST /sessions` (sign-in)."},
        "BasicAuth": {"type": "http", "scheme": "basic",
                      "description": "HTTP Basic authentication with OpenSpecimen login name and password (accepted by `AuthTokenFilter`)."},
    }
    spec["security"] = [{"ApiToken": []}, {"BasicAuth": []}]
    comps["responses"] = copy.deepcopy(COMMON_RESPONSES)

    # ---- components -------------------------------------------------------------------------
    dto = (ROUTES.get(stem) or {}).get("body_dto")
    if dto:
        import_schema(spec, dto, version_library(path.parent) if version != "master" else {})
    skip = version_only_master_props(path.parent) if version != "master" else set()
    library = version_library(path.parent) if version != "master" else None
    added = 0
    for _ in range(5):  # nested schemas pulled in may themselves miss fields: run to a fixed point
        n = augment_from_java(spec, skip, library)
        added += n
        if not n:
            break
    if added:
        report["changes"].append(f"{added} DTO properties added from Java")
    fix_component_schemas(spec)

    # ---- the single operation ---------------------------------------------------------------
    (old_path, path_item), = spec["paths"].items()
    (method, op), = [(m, o) for m, o in path_item.items() if m in HTTP_METHODS]
    route = ROUTES.get(stem)
    new_path, new_method = old_path, method
    if route:
        new_path, new_method = route["path"], route["method"]
        if (new_path, new_method) != (old_path, method):
            report["changes"].append(f"route {method.upper()} {old_path} -> {new_method.upper()} {new_path}")
        if route.get("body_dto"):
            route = {**route, "body": {"$ref": REF + route["body_dto"]}}
        extra = route.get("extra_schemas") or {}
        if extra == "FORM_DATA":
            extra = FORM_DATA_SCHEMAS
        for k, v in extra.items():
            comps["schemas"][k] = copy.deepcopy(v)
    public = (new_method, new_path) in PUBLIC_OPS or bool(route and route.get("public"))
    entity = (op.get("tags") or ["record"])[0].rstrip("s").lower()

    fix_parameters(op, new_path, entity, (route or {}).get("params"))
    if route and route.get("entity_enum"):
        for p in op["parameters"]:
            if p["name"] == "entity":
                p["schema"] = {"type": "string", "enum": route["entity_enum"]}
                p["example"] = route["entity_enum"][0]
                p["description"] = "Entity collection that owns the forms."
    if new_method in ("get", "head", "delete") and stem not in ("delete-specimens",):
        if "requestBody" in op and stem not in BODIES:
            op.pop("requestBody")
    if stem == "delete-specimens":
        op.pop("requestBody", None)
        op["parameters"] = [
            {"name": "id", "in": "query", "required": True, "description": "IDs of the specimens to delete (repeat the parameter).",
             "schema": {"type": "array", "items": {"type": "integer", "format": "int64"}}, "style": "form",
             "explode": True, "example": [1001, 1002]},
            {"name": "reason", "in": "query", "required": False, "description": "Reason recorded in the audit trail.",
             "schema": {"type": "string", "default": ""}, "example": "Duplicate entry"},
        ]
    path_param_names = [p["name"] for p in op.get("parameters", []) if p["in"] == "path"]

    # ---- request body -----------------------------------------------------------------------
    multipart = False
    body_example: Any = None
    curated = BODIES.get(stem)
    rb = op.get("requestBody")
    if stem.startswith("upload-"):
        multipart = True
        op["requestBody"] = {
            "required": True,
            "content": {"multipart/form-data": {
                "schema": {"type": "object", "required": ["file"],
                           "properties": {"file": {"type": "string", "format": "binary",
                                                   "description": "File to upload (form field `file`)."}}},
                "encoding": {"file": {"contentType": "application/octet-stream"}},
            }},
        }
        report["changes"].append("upload documented as multipart/form-data")
    elif rb or (route and route.get("body")):
        rb = rb or {"required": True, "content": {"application/json": {}}}
        media = rb.setdefault("content", {}).setdefault("application/json", {})
        for k in list(rb["content"]):
            if k != "application/json":
                rb["content"].pop(k)
        if route and route.get("body"):
            media["schema"] = copy.deepcopy(route["body"])
        schema = media.get("schema") or {}
        if not schema:
            schema = {"type": "object", "additionalProperties": True}
            media["schema"] = schema
        target = resolve(spec, schema if "$ref" in schema else (schema.get("items") if schema.get("type") == "array" else schema))
        req_fields = (curated or {}).get("required", [])
        if req_fields and isinstance(target, dict):
            props = target.setdefault("properties", {})
            for r in req_fields:
                if r not in props:
                    props[r] = {"type": "string"}
            target["required"] = list(req_fields)
        if curated is not None and curated.get("example") is not None:
            body_example = copy.deepcopy(curated["example"])
        else:
            old = media.get("example")
            if old is None and media.get("examples"):
                old = next(iter(media["examples"].values())).get("value")
            body_example = sanitize(spec, canonicalize(old), schema) if old is not None else None
            if body_example is _MISSING or body_example in ({}, []) and old not in ({}, []):
                body_example = sample_value(spec, schema)
        media.pop("examples", None)
        media.pop("example", None)
        if body_example is not None:
            label = "minimal" if req_fields else "typical"
            media["examples"] = {label: {
                "summary": ("Only the required fields" if req_fields else "Partial update - only the attributes being changed")
                if not isinstance(body_example, list) or req_fields else "Request body",
                "value": body_example,
            }}
        rb["required"] = True
        rb["description"] = (
            f"Required: {', '.join('`%s`' % r for r in req_fields)}." if req_fields else
            ("Only the attributes present in the body are changed (`isAttrModified`)."
             if new_method in ("put", "patch") else "Request payload.")
        )
        if curated and curated.get("note"):
            rb["description"] += " " + curated["note"]
        op["requestBody"] = rb
    elif "requestBody" in op and not op["requestBody"]:
        op.pop("requestBody")

    # ---- success response -------------------------------------------------------------------
    responses = op.get("responses") or {}
    old_ok = next((c for c in responses if str(c).startswith("2")), "200")
    ok = responses.get(old_ok) or {"description": "Success"}
    java_key = (new_method, re.sub(r"\{[^}]+\}", "{}", new_path))
    ok_code = JAVA_STATUS.get(java_key, str(old_ok))
    if ok_code != str(old_ok):
        report["changes"].append(f"success status {old_ok} -> {ok_code} (@ResponseStatus)")
    if new_method == "head":
        ok = {"description": "The specimen exists (an absent label is reported as an error)."}
    else:
        content = ok.setdefault("content", {}).setdefault("application/json", {})
        if route and route.get("response"):
            content["schema"] = copy.deepcopy(route["response"])
        if stem in RESPONSE_SCHEMAS:
            content["schema"] = copy.deepcopy(RESPONSE_SCHEMAS[stem])
        if not content.get("schema"):
            content["schema"] = {"type": "object", "additionalProperties": True}
        rschema = content["schema"]
        old = content.pop("example", None)
        if old is None and content.get("examples"):
            old = next(iter(content["examples"].values())).get("value")
        content.pop("examples", None)
        if stem in RESPONSE_EXAMPLES:
            resp_ex = copy.deepcopy(RESPONSE_EXAMPLES[stem])
        elif route and "response_example" in route:
            resp_ex = copy.deepcopy(route["response_example"])
        else:
            req_schema = (op.get("requestBody") or {}).get("content", {}).get("application/json", {}).get("schema")
            echoes_request = (isinstance(body_example, dict) and new_method in ("post", "put", "patch")
                              and ref_name(rschema) and ref_name(rschema) == ref_name(req_schema))
            if echoes_request and new_method == "post":
                old = SERVER_FIELDS.get(ref_name(rschema), {"activityStatus": "Active"})
            resp_ex = sanitize(spec, canonicalize(old), rschema) if old is not None else _MISSING
            if resp_ex is _MISSING or resp_ex in ({}, []):
                resp_ex = sample_value(spec, rschema)
            # Echo the request so request and response tell the same story.
            if echoes_request:  # response = request + server-assigned fields, so both tell the same story
                merged = deep_merge(resp_ex if isinstance(resp_ex, dict) else {}, body_example)
                if "id" in (resolve(spec, rschema).get("properties") or {}):
                    rec_id = IDS.get(path_param_names[0], IDS["id"]) if path_param_names else IDS["id"]
                    merged = {"id": rec_id, **{k: v for k, v in merged.items() if k != "id"}}
                resp_ex = sanitize(spec, merged, rschema)
            if resp_ex is _MISSING:
                resp_ex = sample_value(spec, rschema)
        content["example"] = resp_ex
        if not ok.get("description") or "completed successfully" in ok.get("description", ""):
            ok["description"] = f"{human_summary(spec)} succeeded."
        ok["content"] = {"application/json": content}
    new_responses = {ok_code: ok}
    new_responses.update(error_responses(stem, new_method, new_path,
                                         "requestBody" in op and not multipart, public, path_param_names))
    op["responses"] = new_responses

    # ---- metadata -----------------------------------------------------------------------------
    summary = human_summary(spec)
    op["summary"] = summary
    op_id = op.get("operationId") or camel(stem)
    if op_id in used_op_ids:  # used_op_ids = operationIds that occur in more than one file
        op_id = camel(stem)
    op["operationId"] = op_id
    op["security"] = [] if public else [{"ApiToken": []}, {"BasicAuth": []}]

    notes = []
    if route and route.get("note"):
        notes.append(route["note"])
    deprecated_note = UNVERIFIED.get(stem)
    if deprecated_note:
        op["deprecated"] = True
        op["x-os-route-verified"] = False
        notes.append("**Not found in the OpenSpecimen core sources** - this catalog entry has no matching "
                     "`@RequestMapping`. " + deprecated_note)
        report["changes"].append("flagged as unverified route")
    else:
        op["x-os-route-verified"] = True
    controller = re.search(r"Controller: `([^`]+)`", info.get("description", ""))
    body_for_curl = None
    if "requestBody" in op and not multipart:
        exs = op["requestBody"]["content"]["application/json"].get("examples") or {}
        body_for_curl = next(iter(exs.values()))["value"] if exs else None
    curl = curl_sample(new_method, new_path, op.get("parameters", []), body_for_curl, multipart, public)
    desc_lines = [f"`{new_method.upper()} {new_path}`" + (f" - `{controller.group(1).split('/')[-1]}`" if controller else "") + "."]
    desc_lines += notes
    if public:
        desc_lines.append("Public endpoint: no `X-OS-API-TOKEN` needed.")
    desc_lines.append("")
    desc_lines.append("**Try it** (minimal request):")
    desc_lines.append("")
    desc_lines.append("```bash")
    desc_lines.append(curl)
    desc_lines.append("```")
    op["description"] = "\n".join(desc_lines)
    op["x-codeSamples"] = [{"lang": "Shell", "label": "curl", "source": curl}]

    order = ["operationId", "summary", "description", "deprecated", "tags", "security", "parameters",
             "requestBody", "responses", "x-os-route-verified", "x-codeSamples"]
    op = {k: op[k] for k in order if k in op} | {k: v for k, v in op.items() if k not in order}
    spec["paths"] = {new_path: {new_method: op}}

    # ---- drop unused component schemas ----------------------------------------------------------
    prune_components(spec)
    ordered = {k: spec[k] for k in ("openapi", "info", "servers", "security", "tags", "paths", "components") if k in spec}
    ordered.update({k: v for k, v in spec.items() if k not in ordered})
    dump(ordered, path)
    return report


def prune_components(spec: dict) -> None:
    schemas = spec["components"]["schemas"]
    used: set[str] = set()

    def collect(node: Any) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                if k == "$ref" and isinstance(v, str) and v.startswith(REF):
                    name = v[len(REF):]
                    if name not in used:
                        used.add(name)
                        collect(schemas.get(name))
                else:
                    collect(v)
        elif isinstance(node, list):
            for v in node:
                collect(v)

    collect(spec["paths"])
    collect(spec["components"].get("responses"))
    for name in list(schemas):
        if name not in used:
            schemas.pop(name)


def main(argv: list[str]) -> int:
    dirs = [Path(a) for a in argv] or [REPO / "docs" / "master", REPO / "docs" / "v12.2"]
    for d in dirs:
        d = d if d.is_absolute() else REPO / d
        version = d.name
        files = sorted(d.glob("*.yaml"))
        counts: dict[str, int] = {}
        for p in files:
            for item in (yaml.safe_load(p.read_text()) or {}).get("paths", {}).values():
                for m, o in item.items():
                    if m in HTTP_METHODS and o.get("operationId"):
                        counts[o["operationId"]] = counts.get(o["operationId"], 0) + 1
        shared = {k for k, v in counts.items() if v > 1}
        reports = [fix_spec(p, version, shared) for p in files]
        changed = sum(1 for r in reports if r["changes"])
        print(f"{d.relative_to(REPO)}: {len(reports)} specs rewritten ({changed} with structural changes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
