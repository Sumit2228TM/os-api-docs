#!/usr/bin/env python3
"""Tests for bundle_openapi.py (standard library unittest only).

Run:
    python3 -m unittest docs/api/test_bundle_openapi.py
"""
import contextlib
import copy
import csv
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('bundle_openapi', os.path.join(HERE, 'bundle_openapi.py'))
bundle_openapi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bundle_openapi)

CSV_FIELDS = ['inventory_num', 'openapi_path', 'http_method', 'operation_id', 'tier', 'include_in_openapi']

CORE = {
    'openapi': '3.0.3',
    'info': {'title': 'Test API', 'version': '1.0.0'},
    'servers': [{'url': 'https://api.example.org/rest/ng'}],
    'security': [{'token': []}],
    'tags': [],
    'paths': {},
    'components': {
        'securitySchemes': {'token': {'type': 'apiKey', 'in': 'header', 'name': 'X-Token'}},
        'schemas': {
            'Error': {'type': 'object', 'properties': {'code': {'type': 'string'}}},
        },
    },
}


def op(op_id, ref=None, **extra):
    schema = {'$ref': ref} if ref else {'type': 'string'}
    o = {
        'operationId': op_id,
        'summary': f'{op_id} summary',
        'description': f'{op_id} description',
        'responses': {'200': {'description': 'OK', 'content': {'application/json': {'schema': schema}}}},
    }
    o.update(extra)
    return o


def module(paths=None, tags=None, components=None, **extra):
    m = {'openapi': '3.0.3', 'info': {'title': 'module', 'version': '1.0.0'}, 'paths': paths or {}}
    if tags is not None:
        m['tags'] = tags
    if components is not None:
        m['components'] = components
    m.update(extra)
    return m


class BundleTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name
        self.core = os.path.join(self.dir, 'openapi-core.json')
        self.out = os.path.join(self.dir, 'openapi.json')
        self.inv = os.path.join(self.dir, 'inventory-openapi.csv')
        self.write_json('openapi-core.json', CORE)

    def tearDown(self):
        self._tmp.cleanup()

    # helpers
    def write_json(self, name, data):
        with open(os.path.join(self.dir, name), 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2)

    def write_csv(self, rows, fields=CSV_FIELDS):
        with open(self.inv, 'w', newline='', encoding='utf-8') as f:
            w = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
            w.writeheader()
            for r in rows:
                w.writerow(r)

    def row(self, num, path, method, op_id, tier='A', include='yes'):
        return {'inventory_num': num, 'openapi_path': path, 'http_method': method, 'operation_id': op_id,
                'tier': tier, 'include_in_openapi': include}

    def run_main(self, *args, inventory=False, audit=False):
        argv = ['--core', self.core, '--out', self.out, '--inventory', self.inv, *args]
        if not inventory:
            argv.append('--skip-inventory')
        if not audit:
            argv.append('--skip-audit')
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = bundle_openapi.main(argv)
        self.output = buf.getvalue()
        return rc

    def read_out(self):
        with open(self.out, encoding='utf-8') as f:
            return json.load(f)

    def seed_out(self, text='{"seeded": true}\n'):
        with open(self.out, 'w', encoding='utf-8') as f:
            f.write(text)
        return text

    def out_text(self):
        with open(self.out, encoding='utf-8') as f:
            return f.read()

    def fake_audit(self, exit_code):
        path = os.path.join(self.dir, f'fake_audit_{exit_code}.py')
        with open(path, 'w', encoding='utf-8') as f:
            f.write('import json, sys\n'
                    'json.load(open(sys.argv[1]))\n'
                    f'sys.exit({exit_code})\n')
        return path

    def no_temp_files_left(self):
        leftovers = [n for n in os.listdir(self.dir) if n.startswith('.bundle-')]
        self.assertEqual(leftovers, [], 'temporary bundle file left behind')

    def add_specimens_module(self):
        self.write_json('specimens.openapi.json', module(
            paths={'/specimens': {'post': op('createSpecimen', 'openapi-core.json#/components/schemas/Error')}},
            tags=[{'name': 'Specimens', 'description': 'Specimens.'}]))


# ---------------------------------------------------------------- merge
class MergeTests(BundleTestCase):
    def test_01_happy_merge(self):
        self.add_specimens_module()
        self.assertEqual(self.run_main(), 0, self.output)
        out = self.read_out()
        self.assertEqual(out['openapi'], '3.0.3')
        self.assertEqual(out['paths']['/specimens']['post']['operationId'], 'createSpecimen')
        self.assertEqual([t['name'] for t in out['tags']], ['Specimens'])
        self.assertIn('Wrote', self.output)
        self.no_temp_files_left()

    def test_02_duplicate_path_method_fails_and_keeps_out(self):
        self.add_specimens_module()
        seeded = self.seed_out()
        self.write_json('z.openapi.json', module(paths={'/specimens': {'post': op('createSpecimenAgain')}}))
        self.assertEqual(self.run_main(), 1)
        self.assertIn('duplicate operation POST /specimens', self.output)
        self.assertIn('FAILED', self.output)
        self.assertEqual(self.out_text(), seeded)
        self.no_temp_files_left()

    def test_03_duplicate_operation_id_fails(self):
        self.add_specimens_module()
        self.write_json('z.openapi.json', module(paths={'/other': {'get': op('createSpecimen')}}))
        self.assertEqual(self.run_main(), 1)
        self.assertIn('duplicate operationId "createSpecimen"', self.output)
        self.assertFalse(os.path.exists(self.out))

    def test_04_path_level_parameters_merged_once(self):
        param = [{'name': 'id', 'in': 'path', 'required': True, 'schema': {'type': 'integer'}}]
        self.write_json('a.openapi.json', module(paths={'/items/{id}': {'parameters': param, 'get': op('getItem')}}))
        self.write_json('b.openapi.json', module(paths={'/items/{id}': {'parameters': param, 'put': op('updateItem')}}))
        self.assertEqual(self.run_main(), 0, self.output)
        item = self.read_out()['paths']['/items/{id}']
        self.assertEqual(item['parameters'], param)
        self.assertEqual(sorted(item), ['get', 'parameters', 'put'])
        self.assertNotIn('parameters', bundle_openapi.HTTP_METHODS)
        ops = list(bundle_openapi.bundle_operations(self.read_out()))
        self.assertEqual(sorted((p, m) for p, m, _ in ops), [('/items/{id}', 'get'), ('/items/{id}', 'put')])

    def test_05_conflicting_path_level_parameters_fail(self):
        p1 = [{'name': 'id', 'in': 'path', 'required': True, 'schema': {'type': 'integer'}}]
        p2 = [{'name': 'id', 'in': 'path', 'required': True, 'schema': {'type': 'string'}}]
        self.write_json('a.openapi.json', module(paths={'/items/{id}': {'parameters': p1, 'get': op('getItem')}}))
        self.write_json('b.openapi.json', module(paths={'/items/{id}': {'parameters': p2, 'put': op('updateItem')}}))
        self.assertEqual(self.run_main(), 1)
        self.assertIn('path-level "parameters" differs', self.output)

    def test_06_core_refs_rewritten(self):
        self.write_json('a.openapi.json', module(
            paths={'/a': {'get': op('getA', 'openapi-core.json#/components/schemas/Error')},
                   '/b': {'get': op('getB', './openapi-core.json#/components/schemas/Error')}}))
        self.assertEqual(self.run_main(), 0, self.output)
        text = self.out_text()
        self.assertNotIn('openapi-core.json', text)
        out = self.read_out()
        for p in ('/a', '/b'):
            schema = out['paths'][p]['get']['responses']['200']['content']['application/json']['schema']
            self.assertEqual(schema, {'$ref': '#/components/schemas/Error'})

    def test_07_external_ref_fails(self):
        self.write_json('a.openapi.json', module(paths={'/a': {'get': op('getA', 'common.json#/components/schemas/X')}}))
        self.assertEqual(self.run_main(), 1)
        self.assertIn('external $ref "common.json#/components/schemas/X" in a.openapi.json', self.output)

    def test_component_conflict_fails_identical_ok(self):
        same = {'Error': copy.deepcopy(CORE['components']['schemas']['Error'])}
        self.write_json('a.openapi.json', module(paths={'/a': {'get': op('getA')}}, components={'schemas': same}))
        self.assertEqual(self.run_main(), 0, self.output)
        self.write_json('b.openapi.json', module(components={'schemas': {'Error': {'type': 'string'}}}))
        self.assertEqual(self.run_main(), 1)
        self.assertIn('components.schemas.Error differs', self.output)

    def test_tag_conflict_fails(self):
        self.write_json('a.openapi.json', module(tags=[{'name': 'T', 'description': 'one'}]))
        self.write_json('b.openapi.json', module(tags=[{'name': 'T', 'description': 'one'}]))
        self.assertEqual(self.run_main(), 0, self.output)
        self.assertEqual(len(self.read_out()['tags']), 1)
        self.write_json('c.openapi.json', module(tags=[{'name': 'T', 'description': 'two'}]))
        self.assertEqual(self.run_main(), 1)
        self.assertIn('tag "T" differs', self.output)

    def test_extra_top_level_key_warns(self):
        self.write_json('a.openapi.json', module(paths={'/a': {'get': op('getA')}}, servers=[{'url': 'x'}]))
        self.assertEqual(self.run_main(), 0, self.output)
        self.assertIn('WARN', self.output)
        self.assertIn('servers', self.output)
        self.assertNotIn('x', [s['url'] for s in self.read_out()['servers']])

    def test_module_discovery_excludes_core_and_out(self):
        self.write_json('openapi.json', module(paths={'/stale': {'get': op('stale')}}))
        self.add_specimens_module()
        self.assertEqual(self.run_main(), 0, self.output)
        self.assertNotIn('/stale', self.read_out()['paths'])

    def test_bad_json_exit_2(self):
        with open(os.path.join(self.dir, 'a.openapi.json'), 'w') as f:
            f.write('{not json')
        self.assertEqual(self.run_main(), 2)


# ---------------------------------------------------------------- inventory
class InventoryTests(BundleTestCase):
    def setUp(self):
        super().setUp()
        self.write_json('a.openapi.json', module(paths={
            '/a': {'get': op('getA'), 'post': op('createA')},
        }))

    def test_08_inventory_match_passes(self):
        self.write_csv([self.row(1, '/a', 'GET', 'getA'), self.row(2, '/a', 'post', 'createA')])
        self.assertEqual(self.run_main(inventory=True), 0, self.output)
        self.assertIn('inventory_rows_checked: 2', self.output)
        self.assertIn('operations_in_bundle:   2', self.output)

    def test_08_missing_row_fails(self):
        self.write_csv([self.row(1, '/a', 'get', 'getA'), self.row(2, '/a', 'post', 'createA'),
                        self.row(3, '/b/{bId}', 'get', 'getB')])
        self.write_json('b.openapi.json', module(paths={'/b/{id}': {'put': op('updateB')}}))
        self.assertEqual(self.run_main(inventory=True), 1)
        self.assertIn('missing:                1', self.output)
        self.assertIn('#3  GET    /b/{bId}  expected operationId getB', self.output)
        self.assertFalse(os.path.exists(self.out))

    def test_08_missing_row_shape_hint(self):
        self.write_json('b.openapi.json', module(paths={'/b/{id}': {'get': op('getB')}}))
        self.write_csv([self.row(1, '/a', 'get', 'getA'), self.row(2, '/a', 'post', 'createA'),
                        self.row(3, '/b/{bId}', 'get', 'getB'), self.row(4, '/b/{id}', 'get', 'getB2')])
        self.assertEqual(self.run_main(inventory=True), 1)
        self.assertIn('bundle has /b/{id} (path-variable name differs)', self.output)

    def test_09_wrong_operation_id_fails(self):
        self.write_csv([self.row(1, '/a', 'get', 'getAlpha'), self.row(2, '/a', 'post', 'createA')])
        self.assertEqual(self.run_main(inventory=True), 1)
        self.assertIn('wrong_operation_id:     1', self.output)
        self.assertIn('expected getAlpha, actual getA', self.output)

    def test_10_undocumented_fails_allow_extra_passes(self):
        self.write_csv([self.row(1, '/a', 'get', 'getA')])
        self.assertEqual(self.run_main(inventory=True), 1)
        self.assertIn('undocumented:           1', self.output)
        self.assertIn('POST   /a  operationId createA', self.output)
        self.assertEqual(self.run_main('--allow-extra-ops', inventory=True), 0, self.output)
        self.assertIn('WARN  undocumented operation: POST /a (operationId createA)', self.output)
        self.assertTrue(os.path.exists(self.out))

    def test_10_allow_extra_still_fails_on_missing(self):
        self.write_csv([self.row(1, '/a', 'get', 'getA'), self.row(2, '/zzz', 'get', 'getZ')])
        self.assertEqual(self.run_main('--allow-extra-ops', inventory=True), 1)

    def test_11_wave_checks_only_that_tier(self):
        self.write_csv([self.row(1, '/a', 'get', 'getA', tier='A'), self.row(2, '/a', 'post', 'createA', tier='A'),
                        self.row(3, '/later', 'get', 'getLater', tier='B')])
        self.assertEqual(self.run_main('--wave', 'A', inventory=True), 0, self.output)
        self.assertIn('inventory_rows_checked: 2', self.output)
        self.assertEqual(self.run_main('--wave', 'b', inventory=True), 1)
        self.assertIn('/later', self.output)
        self.assertEqual(self.run_main(inventory=True), 1)

    def test_11_wave_undocumented_uses_whole_csv(self):
        self.write_csv([self.row(1, '/a', 'get', 'getA', tier='A'), self.row(2, '/a', 'post', 'createA', tier='B')])
        self.assertEqual(self.run_main('--wave', 'A', inventory=True), 0, self.output)
        self.assertIn('undocumented:           0', self.output)

    def test_12_include_no_not_required(self):
        self.write_csv([self.row(1, '/a', 'get', 'getA'), self.row(2, '/a', 'post', 'createA'),
                        self.row(3, '/a', 'get', 'getAVariant', include='NO')])
        self.assertEqual(self.run_main(inventory=True), 0, self.output)

    def test_13_wave_without_tier_column_exit_2(self):
        self.write_csv([self.row(1, '/a', 'get', 'getA')], fields=['openapi_path', 'http_method', 'operation_id'])
        self.assertEqual(self.run_main('--wave', 'A', inventory=True), 2)
        self.assertIn('no "tier" column', self.output)

    def test_14_wave_with_no_matching_rows_exit_2(self):
        self.write_csv([self.row(1, '/a', 'get', 'getA', tier='B'), self.row(2, '/a', 'post', 'createA', tier='C')])
        self.assertEqual(self.run_main('--wave', 'A', inventory=True), 2)
        self.assertIn('no inventory row has tier A', self.output)

    def test_missing_required_column_exit_2(self):
        self.write_csv([self.row(1, '/a', 'get', 'getA')], fields=['openapi_path', 'http_method'])
        self.assertEqual(self.run_main(inventory=True), 2)

    def test_missing_csv_exit_2(self):
        self.assertEqual(self.run_main(inventory=True), 2)

    def test_duplicate_csv_rows_fail(self):
        self.write_csv([self.row(1, '/a', 'get', 'getA'), self.row(2, '/a', 'get', 'getA2'),
                        self.row(3, '/a', 'post', 'getA')])
        self.assertEqual(self.run_main(inventory=True), 1)
        self.assertIn('GET /a already listed by #1', self.output)
        self.assertIn('operation_id "getA" already used by #1', self.output)

    def test_csv_with_bom(self):
        with open(self.inv, 'w', newline='', encoding='utf-8-sig') as f:
            f.write('openapi_path,http_method,operation_id\r\n/a,get,getA\r\n/a,post,createA\r\n')
        self.assertEqual(self.run_main(inventory=True), 0, self.output)


# ---------------------------------------------------------------- write and audit
class AuditTests(BundleTestCase):
    def setUp(self):
        super().setUp()
        self.add_specimens_module()

    def test_15_skip_inventory_and_audit_without_audit_script(self):
        with mock.patch.object(bundle_openapi, 'AUDIT_SCRIPT', os.path.join(self.dir, 'no_such_audit.py')):
            self.assertEqual(self.run_main(), 0, self.output)
        self.assertTrue(os.path.exists(self.out))
        self.assertNotIn('Running audit', self.output)

    def test_missing_audit_script_without_skip_exit_2(self):
        seeded = self.seed_out()
        with mock.patch.object(bundle_openapi, 'AUDIT_SCRIPT', os.path.join(self.dir, 'no_such_audit.py')):
            self.assertEqual(self.run_main(audit=True), 2)
        self.assertEqual(self.out_text(), seeded)

    def test_16_audit_failure_keeps_previous_out(self):
        seeded = self.seed_out()
        with mock.patch.object(bundle_openapi, 'AUDIT_SCRIPT', self.fake_audit(1)):
            self.assertEqual(self.run_main(audit=True), 1)
        self.assertIn('FAILED: audit exited with status 1', self.output)
        self.assertEqual(self.out_text(), seeded)
        self.no_temp_files_left()

    def test_audit_success_replaces_out(self):
        self.seed_out()
        with mock.patch.object(bundle_openapi, 'AUDIT_SCRIPT', self.fake_audit(0)):
            self.assertEqual(self.run_main(audit=True), 0, self.output)
        self.assertIn('/specimens', self.read_out()['paths'])
        self.assertTrue(self.out_text().endswith('}\n'))
        self.no_temp_files_left()

    @unittest.skipUnless(os.path.isfile(os.path.join(HERE, 'audit_openapi.py')), 'audit_openapi.py not present')
    def test_real_audit_pass_and_fail(self):
        # Uses the real sibling audit_openapi.py, run in a subprocess.
        self.assertEqual(self.run_main(audit=True), 0, self.output)
        good = self.out_text()
        broken = op('listThings')
        del broken['description']  # the audit requires a description on every operation
        self.write_json('t.openapi.json', module(paths={'/things': {'get': broken}}))
        self.assertEqual(self.run_main(audit=True), 1)
        self.assertEqual(self.out_text(), good)
        self.no_temp_files_left()


if __name__ == '__main__':
    unittest.main()
