#!/usr/bin/env python3
"""Static audit of docs/api/openapi.json (OpenSpecimen REST API reference).

Usage:
    python3 docs/api/audit_openapi.py [SPEC | --spec SPEC] [--live-check]

Default run is static only (no network). Uses the Python standard library; if the optional
package from requirements-audit.txt (openapi-spec-validator) is installed, it is used as well.

--live-check (manual only) calls a running server. It reads:
    OS_BASE_URL   e.g. http://localhost:8080/openspecimen/rest/ng
    OS_USERNAME, OS_PASSWORD, OS_DOMAIN (OS_DOMAIN optional)
It signs in (POST /sessions), checks GET /permissible-values?attribute=specimen_type against the
documented schemas, then signs out (DELETE /sessions).

Exit status: 0 when there are no errors (warnings allowed), 1 otherwise.
"""
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request

HTTP_METHODS = ('get', 'put', 'post', 'delete', 'patch', 'head', 'options', 'trace')
ERROR_CODE_RE = re.compile(r'\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b')
DEFAULT_SPEC = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'openapi.json')


class Report:
    def __init__(self):
        self.errors, self.warnings, self.passed = [], [], []

    def error(self, check, msg):
        self.errors.append(f'[{check}] {msg}')

    def warn(self, check, msg):
        self.warnings.append(f'[{check}] {msg}')

    def ok(self, check, msg):
        self.passed.append(f'[{check}] {msg}')


# ---------------------------------------------------------------- helpers
def resolve(spec, ref):
    if not ref.startswith('#/'):
        raise KeyError(f'external or malformed $ref {ref}')
    node = spec
    for part in ref[2:].split('/'):
        part = part.replace('~1', '/').replace('~0', '~')
        node = node[part]
    return node


def walk(node, path=''):
    """Yield (path, dict) for every dict in the document."""
    if isinstance(node, dict):
        yield path, node
        for k, v in node.items():
            yield from walk(v, f'{path}/{k}')
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from walk(v, f'{path}[{i}]')


def operations(spec):
    for p, item in spec.get('paths', {}).items():
        for m in HTTP_METHODS:
            if m in item:
                yield p, m, item[m]


def deref(spec, schema):
    """Follow $ref chains; a broken $ref yields {} (it is reported by check_refs)."""
    seen = 0
    while isinstance(schema, dict) and '$ref' in schema and seen < 20:
        try:
            schema = resolve(spec, schema['$ref'])
        except (KeyError, TypeError, IndexError):
            return {}
        seen += 1
    return schema


def merged_properties(spec, schema):
    """Properties of a schema including allOf parts. Returns (props, open) where open=True means
    the schema cannot be checked key-by-key (oneOf/anyOf/additionalProperties)."""
    schema = deref(spec, schema)
    if not isinstance(schema, dict):
        return {}, True
    props, open_ = dict(schema.get('properties', {})), False
    for part in schema.get('allOf', []):
        p, o = merged_properties(spec, part)
        props = {**p, **props}
        open_ = open_ or o
    if 'oneOf' in schema or 'anyOf' in schema or schema.get('additionalProperties') not in (None, False):
        open_ = True
    return props, open_


def example_values(media):
    if 'example' in media:
        yield 'example', media['example']
    for name, ex in (media.get('examples') or {}).items():
        if isinstance(ex, dict) and 'value' in ex:
            yield name, ex['value']


# ---------------------------------------------------------------- static checks
def check_version(spec, r):
    v = spec.get('openapi')
    (r.ok if v == '3.0.3' else r.error)('openapi-version', f'openapi = {v!r}')
    for key in ('info', 'paths'):
        if key not in spec:
            r.error('structure', f'missing top-level "{key}"')
    if 'version' not in spec.get('info', {}) or 'title' not in spec.get('info', {}):
        r.error('structure', 'info.title and info.version are required')


def check_validator(spec, r):
    try:
        from openapi_spec_validator import validate
    except ImportError:
        r.warn('spec-validator', 'openapi-spec-validator not installed; full schema validation skipped (see requirements-audit.txt)')
        return
    try:
        validate(spec)
        r.ok('spec-validator', 'openapi-spec-validator: valid OpenAPI 3.0.3')
    except Exception as e:  # noqa: BLE001 - report any validator failure
        r.error('spec-validator', f'openapi-spec-validator: {str(e).splitlines()[0]}')


def check_refs(spec, r):
    total, broken = 0, 0
    for path, node in walk(spec):
        ref = node.get('$ref')
        if isinstance(ref, str):
            total += 1
            try:
                resolve(spec, ref)
            except (KeyError, TypeError, IndexError):
                broken += 1
                r.error('refs', f'broken $ref {ref} at {path}')
    if not broken:
        r.ok('refs', f'{total} $ref pointers, 0 broken')


def check_unused_components(spec, r):
    text = json.dumps(spec)
    unused = [f'{sec}/{name}' for sec, items in spec.get('components', {}).items() if sec != 'securitySchemes'
              for name in items if f'"#/components/{sec}/{name}"' not in text]
    if unused:
        for u in unused:
            r.warn('unused-components', f'components/{u} is not referenced')
    else:
        r.ok('unused-components', 'every component is referenced')


def check_operations(spec, r):
    ids = {}
    count = 0
    for p, m, op in operations(spec):
        count += 1
        where = f'{m.upper()} {p}'
        for field in ('operationId', 'summary', 'description'):
            if not str(op.get(field, '')).strip():
                r.error('operation-fields', f'{where}: missing {field}')
        oid = op.get('operationId')
        if oid:
            ids.setdefault(oid, []).append(where)
    for oid, wheres in ids.items():
        if len(wheres) > 1:
            r.error('operation-fields', f'operationId {oid!r} used by {", ".join(wheres)}')
    if not r.errors or not any(e.startswith('[operation-fields]') for e in r.errors):
        r.ok('operation-fields', f'{count} operations: unique operationId, summary and description present')


def check_untyped_objects(spec, r):
    found = 0
    for path, node in walk(spec):
        if '/examples/' in path or path.endswith('/example') or '/x-' in path:
            continue
        if node.get('type') == 'object' and not node.get('properties') and '$ref' not in node \
                and not any(k in node for k in ('allOf', 'oneOf', 'anyOf')):
            ap = node.get('additionalProperties')
            documented = ap not in (None, True) or (ap is True and node.get('description'))
            if not documented:
                found += 1
                r.error('untyped-object', f'{path}: type object with no properties, $ref or documented additionalProperties')
    if not found:
        r.ok('untyped-object', 'no untyped object schemas')


def check_error_codes(spec, r):
    problems = 0
    for p, m, op in operations(spec):
        codes = set(ERROR_CODE_RE.findall(op.get('description', '')))
        if not codes:
            continue
        resp = op.get('responses', {}).get('400')
        documented = set()
        if resp:
            resp = deref(spec, resp)
            for media in resp.get('content', {}).values():
                for _, val in example_values(media):
                    for item in val if isinstance(val, list) else [val]:
                        if isinstance(item, dict) and item.get('code'):
                            documented.add(item['code'])
        missing = sorted(codes - documented)
        if missing:
            problems += 1
            r.error('error-codes', f'{m.upper()} {p}: codes in description without a 400 example: {", ".join(missing)}')
        else:
            r.ok('error-codes', f'{m.upper()} {p}: {len(codes)} code(s) in description, all have 400 examples')


def check_example_keys(spec, r):
    """Example objects must use documented keys; request examples must not carry readOnly
    properties and response examples must not carry writeOnly ones."""
    issues = []

    def visit(value, schema, mode, where):
        schema = deref(spec, schema)
        if not isinstance(schema, dict):
            return
        if schema.get('type') == 'array' or (isinstance(value, list) and 'items' in schema):
            for i, item in enumerate(value if isinstance(value, list) else []):
                visit(item, schema.get('items', {}), mode, f'{where}[{i}]')
            return
        if not isinstance(value, dict):
            return
        if 'oneOf' in schema or 'anyOf' in schema:
            options = schema.get('oneOf') or schema.get('anyOf')
            fits = [o for o in options if set(value) <= set(merged_properties(spec, o)[0])]
            if not fits:
                issues.append(f'{where}: example matches no oneOf/anyOf option')
            else:
                visit(value, fits[0], mode, where)
            return
        props, open_ = merged_properties(spec, schema)
        if not props and open_:
            return
        for key, sub in value.items():
            prop = props.get(key)
            if prop is None:
                if not open_:
                    issues.append(f'{where}.{key}: not a documented property')
                continue
            flags = prop if '$ref' not in prop else {**deref(spec, prop), **prop}
            if mode == 'request' and flags.get('readOnly'):
                issues.append(f'{where}.{key}: readOnly property in a request example')
            if mode == 'response' and flags.get('writeOnly'):
                issues.append(f'{where}.{key}: writeOnly property in a response example')
            target = prop
            if 'allOf' in prop and len(prop['allOf']) == 1:
                target = prop['allOf'][0]
            visit(sub, target, mode, f'{where}.{key}')

    count = 0
    for p, m, op in operations(spec):
        body = op.get('requestBody')
        if body:
            for ctype, media in deref(spec, body).get('content', {}).items():
                for name, val in example_values(media):
                    count += 1
                    visit(val, media.get('schema', {}), 'request', f'{m.upper()} {p} request:{name}')
        for status, resp in op.get('responses', {}).items():
            for ctype, media in deref(spec, resp).get('content', {}).items():
                if 'json' not in ctype:
                    continue
                for name, val in example_values(media):
                    count += 1
                    visit(val, media.get('schema', {}), 'response', f'{m.upper()} {p} {status}:{name}')
    for i in issues:
        r.error('example-keys', i)
    if not issues:
        r.ok('example-keys', f'{count} examples use documented keys with the right read/write direction')


def check_security(spec, r):
    schemes = spec.get('components', {}).get('securitySchemes', {})
    for p, m, op in operations(spec):
        for req in op.get('security', spec.get('security', [])):
            for name in req:
                if name not in schemes:
                    r.error('security', f'{m.upper()} {p}: unknown security scheme {name}')
    r.ok('security', 'all security requirements name defined schemes')


# ---------------------------------------------------------------- live check
def http(method, url, body=None, token=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header('Accept', 'application/json')
    if data is not None:
        req.add_header('Content-Type', 'application/json')
    if token:
        req.add_header('X-OS-API-TOKEN', token)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, resp.read().decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode('utf-8', 'replace')


def live_check(spec, r):
    base = os.environ.get('OS_BASE_URL', '').rstrip('/')
    user, pwd, domain = os.environ.get('OS_USERNAME'), os.environ.get('OS_PASSWORD'), os.environ.get('OS_DOMAIN')
    if not (base and user and pwd):
        r.error('live', 'set OS_BASE_URL, OS_USERNAME and OS_PASSWORD (OS_DOMAIN optional) for --live-check')
        return
    schemas = spec['components']['schemas']

    body = {'loginName': user, 'password': pwd}
    if domain:
        body['domainName'] = domain
    try:
        status, text = http('POST', f'{base}/sessions', body)
    except urllib.error.URLError as e:
        r.error('live', f'POST /sessions: cannot reach {base}: {e.reason}')
        return
    if status != 200:
        r.error('live', f'POST /sessions returned HTTP {status}: {text[:200]}')
        return
    session = json.loads(text)
    if 'resetPasswordToken' in session:
        r.error('live', 'POST /sessions: user must reset the password first (PasswordResetRequired); use another account')
        return
    sd = schemas['SessionDetail']
    missing = [k for k in sd.get('required', []) if k not in session]
    extra = [k for k in session if k not in sd['properties']]
    if missing or extra or not session.get('token'):
        r.error('live', f'POST /sessions response: missing={missing} undocumented={extra} token={"present" if session.get("token") else "absent"}')
    else:
        r.ok('live', 'POST /sessions: token and all documented SessionDetail fields present')
    token = session.get('token')

    try:
        status, text = http('GET', f'{base}/permissible-values?attribute=specimen_type', token=token)
        if status != 200:
            r.error('live', f'GET /permissible-values returned HTTP {status}: {text[:200]}')
        else:
            items = json.loads(text)
            if not isinstance(items, list):
                r.error('live', 'GET /permissible-values: top-level response is not an array')
            else:
                pv = schemas['PvDetail']
                bad = sorted({k for it in items for k in it if k not in pv['properties']})
                lacking = sorted({k for it in items for k in pv.get('required', []) if k not in it})
                if bad or lacking:
                    r.error('live', f'GET /permissible-values items: undocumented={bad} missing required={lacking}')
                else:
                    r.ok('live', f'GET /permissible-values?attribute=specimen_type: array of {len(items)} items, keys match PvDetail')
    finally:
        if token:
            status, text = http('DELETE', f'{base}/sessions', token=token)
            if status == 200 and json.loads(text).get('Status') == 'Success':
                r.ok('live', 'DELETE /sessions: {"Status": "Success"}')
            else:
                r.error('live', f'DELETE /sessions returned HTTP {status}: {text[:200]}')


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--spec', default=DEFAULT_SPEC, help='path to openapi.json (default: next to this script)')
    ap.add_argument('spec_path', nargs='?', help='same as --spec (positional form)')
    ap.add_argument('--live-check', action='store_true', help='also call a running server (see module docstring)')
    args = ap.parse_args()
    if args.spec_path:
        args.spec = args.spec_path

    r = Report()
    try:
        with open(args.spec, encoding='utf-8') as f:
            spec = json.load(f)
        r.ok('json', f'{args.spec} is valid JSON')
    except (OSError, json.JSONDecodeError) as e:
        print(f'ERROR: cannot read {args.spec}: {e}')
        return 1

    check_version(spec, r)
    check_validator(spec, r)
    check_refs(spec, r)
    check_unused_components(spec, r)
    check_operations(spec, r)
    check_untyped_objects(spec, r)
    check_error_codes(spec, r)
    check_example_keys(spec, r)
    check_security(spec, r)
    if args.live_check:
        live_check(spec, r)

    ops = list(operations(spec))
    print(f'OpenAPI audit: {args.spec}')
    print(f'  {len(spec.get("paths", {}))} paths, {len(ops)} operations, '
          f'{len(spec.get("components", {}).get("schemas", {}))} schemas'
          f'{", live check run" if args.live_check else " (static only)"}')
    for line in r.passed:
        print(f'  PASS  {line}')
    for line in r.warnings:
        print(f'  WARN  {line}')
    for line in r.errors:
        print(f'  FAIL  {line}')
    print(f'Summary: {len(r.passed)} passed, {len(r.warnings)} warning(s), {len(r.errors)} error(s)')
    return 1 if r.errors else 0


if __name__ == '__main__':
    sys.exit(main())
