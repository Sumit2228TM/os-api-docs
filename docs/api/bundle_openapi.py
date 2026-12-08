#!/usr/bin/env python3
"""Bundle the modular OpenSpecimen OpenAPI 3.0.3 sources into one docs/api/openapi.json.

Usage:
    python3 docs/api/bundle_openapi.py [--core docs/api/openapi-core.json]
                                       [--out docs/api/openapi.json]
                                       [--inventory docs/api/inventory-openapi.csv]
                                       [--wave A|B|C] [--allow-extra-ops]
                                       [--skip-inventory] [--skip-audit]

Sources:
    --core               merge base: openapi, info, servers, security, tags, shared paths/components
    *.openapi.json       modules, found in the directory of --core and merged in sorted basename
                         order; openapi.json and the --core file itself are never modules
    openapi.json         output only: never edit it by hand

Merge rules:
    - The core is deep-copied; each module's paths, tags and components are merged into it.
      Other top-level module keys (besides openapi, info, paths, tags, components) are ignored
      with a warning.
    - $ref "openapi-core.json#/..." and "./openapi-core.json#/..." become "#/..."; any other $ref
      that does not start with "#/" is an error.
    - A (path, method) defined twice, or an operationId used twice, is an error.
    - A path template in several sources is merged: its operations (get, put, post, delete,
      options, head, patch, trace) are combined; path-level fields (parameters, servers, summary,
      description, $ref) must be identical JSON wherever they repeat.
    - Tags merge by name and components merge by (section, name); a repeat must be identical JSON.

Inventory rules (on unless --skip-inventory; CSV read as utf-8-sig):
    - Required columns: openapi_path, http_method, operation_id. Optional: inventory_num, tier,
      include_in_openapi. Rows with include_in_openapi = no are skipped.
    - Each checked row's operation must exist in the bundle with exactly that operationId.
      --wave X checks only rows whose tier is X (the CSV must have a tier column and at least one
      such row).
    - Every operation in the bundle must be listed in the CSV (whole CSV, whatever --wave says);
      otherwise it is an "undocumented" error, or a warning with --allow-extra-ops.

Output:
    The bundle is written to a temporary file beside --out, audited with audit_openapi.py
    (unless --skip-audit), and only then moved onto --out. On any failure --out is left as it was.

Exit codes:
    0  success
    1  merge, inventory or audit failure
    2  bad or missing input (unreadable JSON or CSV, missing CSV columns, --wave the CSV cannot satisfy)

Python standard library only.
"""
import argparse
import copy
import csv
import glob
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
AUDIT_SCRIPT = os.path.join(HERE, 'audit_openapi.py')
OUT_NAME = 'openapi.json'
MODULE_GLOB = '*.openapi.json'
HTTP_METHODS = ('get', 'put', 'post', 'delete', 'options', 'head', 'patch', 'trace')
PATH_LEVEL_KEYS = ('parameters', 'servers', 'summary', 'description', '$ref')
MODULE_KEYS = ('openapi', 'info', 'paths', 'tags', 'components')
COMPONENT_SECTIONS = ('schemas', 'responses', 'parameters', 'examples', 'requestBodies', 'headers',
                      'securitySchemes', 'links', 'callbacks')
CORE_REF_PREFIXES = ('openapi-core.json#/', './openapi-core.json#/')
REQUIRED_COLUMNS = ('openapi_path', 'http_method', 'operation_id')


class InputError(Exception):
    """Bad or missing input: exit 2."""


def canon(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False)


def load_json(path):
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        raise InputError(f'cannot read {path}: {e}')
    if not isinstance(data, dict):
        raise InputError(f'{path}: top level is not a JSON object')
    return data


# ---------------------------------------------------------------- merge
def rewrite_refs(obj, where, errors, pointer='#'):
    """Rewrite core refs to local refs in place; report any ref still external."""
    if isinstance(obj, dict):
        for key, val in obj.items():
            if key == '$ref' and isinstance(val, str):
                for prefix in CORE_REF_PREFIXES:
                    if val.startswith(prefix):
                        val = '#/' + val[len(prefix):]
                        obj[key] = val
                        break
                if not val.startswith('#/'):
                    errors.append(f'external $ref "{val}" in {where} at {pointer}')
            else:
                rewrite_refs(val, where, errors, f'{pointer}/{str(key).replace("~", "~0").replace("/", "~1")}')
    elif isinstance(obj, list):
        for i, val in enumerate(obj):
            rewrite_refs(val, where, errors, f'{pointer}/{i}')


class Merger:
    def __init__(self):
        self.errors, self.warnings = [], []
        self.result = None
        self.op_owner = {}      # (path, method) -> source
        self.opid_owner = {}    # operationId -> (source, path, method)
        self.field_owner = {}   # (path, path-level key) -> source
        self.tag_owner = {}     # tag name -> source
        self.comp_owner = {}    # (section, name) -> source

    def merge_paths(self, paths, src):
        if not isinstance(paths, dict):
            self.errors.append(f'{src}: "paths" is not an object')
            return
        out = self.result['paths']
        for path, item in paths.items():
            if not isinstance(item, dict):
                self.errors.append(f'{src}: path item {path} is not an object')
                continue
            target = out.setdefault(path, {})
            for key, val in item.items():
                if key in HTTP_METHODS:
                    self.add_operation(path, key, val, src, target)
                else:
                    self.add_path_field(path, key, val, src, target)

    def add_operation(self, path, method, op, src, target):
        k = (path, method)
        if k in self.op_owner:
            self.errors.append(f'duplicate operation {method.upper()} {path}: in {self.op_owner[k]} and {src}')
            return
        self.op_owner[k] = src
        target[method] = op
        opid = op.get('operationId') if isinstance(op, dict) else None
        if opid:
            if opid in self.opid_owner:
                s, p, m = self.opid_owner[opid]
                self.errors.append(f'duplicate operationId "{opid}": {m.upper()} {p} ({s}) '
                                   f'and {method.upper()} {path} ({src})')
            else:
                self.opid_owner[opid] = (src, path, method)

    def add_path_field(self, path, key, val, src, target):
        if key not in PATH_LEVEL_KEYS and not key.startswith('x-'):
            self.warnings.append(f'{src}: path {path}: unknown path-item key "{key}" kept as a path-level field')
        k = (path, key)
        if k in self.field_owner:
            if canon(target[key]) != canon(val):
                self.errors.append(f'path {path}: path-level "{key}" differs between {self.field_owner[k]} and {src}')
            return
        self.field_owner[k] = src
        target[key] = val

    def merge_tags(self, tags, src):
        if not isinstance(tags, list):
            self.errors.append(f'{src}: "tags" is not an array')
            return
        out = self.result['tags']
        for tag in tags:
            name = tag.get('name') if isinstance(tag, dict) else None
            if not name:
                self.errors.append(f'{src}: tag without a name')
                continue
            if name in self.tag_owner:
                existing = next(t for t in out if t.get('name') == name)
                if canon(existing) != canon(tag):
                    self.errors.append(f'tag "{name}" differs between {self.tag_owner[name]} and {src}')
                continue
            self.tag_owner[name] = src
            out.append(tag)

    def merge_components(self, components, src):
        if not isinstance(components, dict):
            self.errors.append(f'{src}: "components" is not an object')
            return
        out = self.result['components']
        for section, entries in components.items():
            if section not in COMPONENT_SECTIONS and not section.startswith('x-'):
                self.warnings.append(f'{src}: unknown components section "{section}" merged as is')
            if not isinstance(entries, dict):
                self.errors.append(f'{src}: components.{section} is not an object')
                continue
            target = out.setdefault(section, {})
            for name, val in entries.items():
                k = (section, name)
                if k in self.comp_owner:
                    if canon(target[name]) != canon(val):
                        self.errors.append(f'components.{section}.{name} differs between '
                                           f'{self.comp_owner[k]} and {src}')
                    continue
                self.comp_owner[k] = src
                target[name] = val

    def run(self, core_path, module_paths):
        core = copy.deepcopy(load_json(core_path))
        core_src = os.path.basename(core_path)
        rewrite_refs(core, core_src, self.errors)
        # Start from the core without paths/tags/components, then merge those through the same checks.
        self.result = {k: v for k, v in core.items() if k not in ('paths', 'tags', 'components')}
        self.result['paths'], self.result['tags'], self.result['components'] = {}, [], {}
        self.merge_paths(core.get('paths', {}), core_src)
        self.merge_tags(core.get('tags', []), core_src)
        self.merge_components(core.get('components', {}), core_src)
        # Keep the core's key order in the output.
        self.result = {**{k: None for k in core}, **self.result}

        for mpath in module_paths:
            src = os.path.basename(mpath)
            module = load_json(mpath)
            extra = [k for k in module if k not in MODULE_KEYS]
            if extra:
                self.warnings.append(f'{src}: top-level key(s) ignored: {", ".join(extra)}')
            paths = copy.deepcopy(module.get('paths', {}))
            tags = copy.deepcopy(module.get('tags', []))
            components = copy.deepcopy(module.get('components', {}))
            for part in (paths, tags, components):
                rewrite_refs(part, src, self.errors)
            self.merge_paths(paths, src)
            self.merge_tags(tags, src)
            self.merge_components(components, src)
        if not self.result['tags'] and 'tags' not in core:
            del self.result['tags']
        if not self.result['components'] and 'components' not in core:
            del self.result['components']
        return self.result


def bundle_operations(bundle):
    for path, item in bundle.get('paths', {}).items():
        for method in HTTP_METHODS:
            op = item.get(method)
            if op is not None:
                yield path, method, op.get('operationId') if isinstance(op, dict) else None


# ---------------------------------------------------------------- inventory
def load_inventory(csv_path, wave):
    try:
        with open(csv_path, newline='', encoding='utf-8-sig') as f:
            reader = csv.DictReader(f)
            header = reader.fieldnames or []
            rows = [r for r in reader if any((v or '').strip() for v in r.values() if isinstance(v, str))]
    except (OSError, csv.Error, UnicodeDecodeError) as e:
        raise InputError(f'cannot read {csv_path}: {e}')
    missing = [c for c in REQUIRED_COLUMNS if c not in header]
    if missing:
        raise InputError(f'{csv_path}: missing required column(s): {", ".join(missing)}')
    if wave:
        if 'tier' not in header:
            raise InputError(f'--wave {wave}: {csv_path} has no "tier" column')
        if not any(cell(r, 'tier').upper() == wave and cell(r, 'include_in_openapi').lower() != 'no' for r in rows):
            raise InputError(f'--wave {wave}: no inventory row has tier {wave}')
    return rows


def cell(row, key):
    return (row.get(key) or '').strip()


def template_shape(path):
    return '/'.join('{}' if s.startswith('{') and s.endswith('}') else s for s in path.split('/'))


def check_inventory(bundle, rows, wave, allow_extra):
    errors, warnings = [], []
    report = {'missing': [], 'wrong_operation_id': [], 'undocumented': []}
    ops = {(p, m): opid for p, m, opid in bundle_operations(bundle)}
    shapes = {}
    for p, m in ops:
        shapes.setdefault((template_shape(p), m), p)

    listed, row_of_key, row_of_opid, active = set(), {}, {}, []
    for line_no, row in enumerate(rows, start=2):
        num = cell(row, 'inventory_num') or f'line {line_no}'
        if cell(row, 'include_in_openapi').lower() == 'no':
            continue
        path, method, expected = cell(row, 'openapi_path'), cell(row, 'http_method').lower(), cell(row, 'operation_id')
        if not path or method not in HTTP_METHODS or not expected:
            errors.append(f'inventory #{num}: needs openapi_path, http_method (one of {", ".join(HTTP_METHODS)}) '
                          f'and operation_id')
            continue
        key = (path, method)
        if key in row_of_key:
            errors.append(f'inventory #{num}: {method.upper()} {path} already listed by #{row_of_key[key]}')
        else:
            row_of_key[key] = num
        if expected in row_of_opid:
            errors.append(f'inventory #{num}: operation_id "{expected}" already used by #{row_of_opid[expected]}')
        else:
            row_of_opid[expected] = num
        listed.add(key)
        if wave and cell(row, 'tier').upper() != wave:
            continue
        active.append((num, path, method, expected))

    for num, path, method, expected in active:
        if (path, method) not in ops:
            other = shapes.get((template_shape(path), method))
            report['missing'].append((num, path, method, expected,
                                      f'bundle has {other} (path-variable name differs)' if other else ''))
        elif ops[(path, method)] != expected:
            report['wrong_operation_id'].append((num, path, method, expected, ops[(path, method)]))
    for (path, method), opid in ops.items():
        if (path, method) not in listed:
            report['undocumented'].append((path, method, opid))

    print('Inventory check' + (f' (wave {wave})' if wave else ''))
    print(f'  inventory_rows_checked: {len(active)}')
    print(f'  operations_in_bundle:   {len(ops)}')
    print(f'  missing:                {len(report["missing"])}')
    for num, path, method, expected, hint in report['missing']:
        print(f'    #{num}  {method.upper():<6} {path}  expected operationId {expected}' + (f'  ({hint})' if hint else ''))
    print(f'  wrong_operation_id:     {len(report["wrong_operation_id"])}')
    for num, path, method, expected, actual in report['wrong_operation_id']:
        print(f'    #{num}  {method.upper():<6} {path}  expected {expected}, actual {actual}')
    print(f'  undocumented:           {len(report["undocumented"])}' + (' (allowed)' if allow_extra else ''))
    for path, method, opid in report['undocumented']:
        print(f'    {method.upper():<6} {path}  operationId {opid}')

    failed = len(report['missing']) + len(report['wrong_operation_id'])
    if allow_extra:
        warnings += [f'undocumented operation: {m.upper()} {p} (operationId {o})' for p, m, o in report['undocumented']]
    else:
        failed += len(report['undocumented'])
    if failed:
        errors.append(f'inventory check: {len(report["missing"])} missing, {len(report["wrong_operation_id"])} '
                      f'wrong operationId, {len(report["undocumented"])} undocumented (see report above)')
    return report, errors, warnings


# ---------------------------------------------------------------- main
def parse_args(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--core', default=os.path.join(HERE, 'openapi-core.json'), help='merge base')
    ap.add_argument('--out', default=os.path.join(HERE, OUT_NAME), help='output file')
    ap.add_argument('--inventory', default=os.path.join(HERE, 'inventory-openapi.csv'), help='inventory CSV')
    ap.add_argument('--wave', type=str.upper, choices=['A', 'B', 'C'], help='check only inventory rows of this tier')
    ap.add_argument('--allow-extra-ops', action='store_true', help='operations not in the CSV only warn')
    ap.add_argument('--skip-inventory', action='store_true', help='do not check the inventory CSV')
    ap.add_argument('--skip-audit', action='store_true', help='do not run audit_openapi.py')
    return ap.parse_args(argv)


def fail(errors, warnings):
    for w in warnings:
        print(f'  WARN  {w}')
    for e in errors:
        print(f'  ERROR {e}')
    print(f'FAILED: {len(errors)} error(s); output not written.')
    return 1


def main(argv=None):
    try:
        args = parse_args(sys.argv[1:] if argv is None else argv)
    except SystemExit as e:  # argparse usage errors and --help
        return e.code if isinstance(e.code, int) else 2

    core_path = os.path.abspath(args.core)
    out_path = os.path.abspath(args.out)
    src_dir = os.path.dirname(core_path)
    excluded = {OUT_NAME, os.path.basename(core_path), os.path.basename(out_path)}
    modules = sorted((p for p in glob.glob(os.path.join(src_dir, MODULE_GLOB))
                      if os.path.basename(p) not in excluded), key=os.path.basename)

    try:
        rows = None if args.skip_inventory else load_inventory(os.path.abspath(args.inventory), args.wave)
        merger = Merger()
        bundle = merger.run(core_path, modules)
    except InputError as e:
        print(f'ERROR: {e}')
        print('FAILED: bad input.')
        return 2

    print(f'Merge: {os.path.basename(core_path)} + {len(modules)} module(s)'
          + (': ' + ', '.join(os.path.basename(m) for m in modules) if modules else ''))
    errors, warnings = merger.errors, merger.warnings
    if errors:
        return fail(errors, warnings)
    if rows is not None:
        _, inv_errors, inv_warnings = check_inventory(bundle, rows, args.wave, args.allow_extra_ops)
        errors, warnings = errors + inv_errors, warnings + inv_warnings
        if errors:
            return fail(errors, warnings)
    for w in warnings:
        print(f'  WARN  {w}')

    if not args.skip_audit and not os.path.isfile(AUDIT_SCRIPT):
        print(f'ERROR: audit script not found: {AUDIT_SCRIPT} (use --skip-audit to bundle without it)')
        print('FAILED: bad input.')
        return 2

    out_dir = os.path.dirname(out_path)
    os.makedirs(out_dir, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=out_dir, prefix='.bundle-', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(bundle, f, indent=2, ensure_ascii=False)
            f.write('\n')
        if not args.skip_audit:
            print(f'Running audit: {os.path.basename(AUDIT_SCRIPT)}')
            res = subprocess.run([sys.executable, AUDIT_SCRIPT, tmp_path], stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, universal_newlines=True)
            print(res.stdout, end='')
            rc = res.returncode
            if rc != 0:
                print(f'FAILED: audit exited with status {rc}; {out_path} left unchanged.')
                return 1
        os.replace(tmp_path, out_path)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)

    n_ops = sum(1 for _ in bundle_operations(bundle))
    n_schemas = len(bundle.get('components', {}).get('schemas', {}))
    print(f'Wrote {out_path}: {len(bundle.get("paths", {}))} paths, {n_ops} operations, {n_schemas} schemas')
    return 0


if __name__ == '__main__':
    sys.exit(main())
