# OpenSpecimen REST API reference (OpenAPI 3.0.3)

`openapi.json` is **generated**. Do not hand-edit it: your changes are overwritten by the next bundle.

## Files

| File | Role |
|---|---|
| `openapi-core.json` | Merge base: `info`, `servers`, global `security`, security schemes, shared responses and every schema used by more than one module (errors, `ProblemDetail`, user/location summaries, custom-field extension, the specimen family `SpecimenInfo`/`SpecimenDetail`/events/pool items, and the participant family `ParticipantDetail`/`PmiDetail`/`CprSummary`/`ParticipantSummary`). |
| `*.openapi.json` | One module per API area: `audit`, `authentication`, `bulk-import`, `collection-protocol-events`, `collection-protocol-groups`, `collection-protocol-registrations`, `collection-protocols`, `configuration`, `container-types`, `distribution-orders`, `distribution-protocols`, `export-jobs`, `external-app-messages`, `forms`, `institutes`, `participants`, `permissible-values`, `print-rules`, `query`, `query-audit-logs`, `rbac`, `scheduled-jobs`, `shipments`, `sites`, `specimen-lists`, `specimen-requirements`, `specimens`, `storage-containers`, `users`, `visits`. Each holds its `paths`, `tags` and the schemas only it uses. |
| `api-conventions.md` | Companion to `info.description`: errors, PHI masking, null handling, lookups and the register → visit → collect workflow. |
| `inventory-openapi.csv` | The checklist: every row (`openapi_path`, `http_method`, `operation_id`) must appear in the bundle with exactly that operationId, and every operation in the bundle must be listed. |
| `bundle_openapi.py` | Merges core + modules into `openapi.json`, checks it against the inventory, then runs the audit. |
| `test_bundle_openapi.py` | Unit tests for the bundler. |
| `audit_openapi.py` | Static checks on the bundle (refs, unused components, operation fields, error-code examples, example keys, security). Optional `--live-check` against a running server. |
| `requirements-audit.txt` | Optional: `openapi-spec-validator`, used by the audit if installed. Both scripts otherwise need only the Python standard library. |
| `inventory.csv`, `inventory-resolution.csv` | Mapping of the original inventory to the Java controllers (reference only). |
| `openapi.json` | Output. Do not edit. |

## Editing

1. Edit only `openapi-core.json` and the `*.openapi.json` modules, never `openapi.json`. To add an area, create a new `<area>.openapi.json`; modules are merged in sorted filename order.
2. In a module, refer to a component of the core as `openapi-core.json#/components/...` and to a component of the same module as `#/components/...`. Core refs are rewritten to `#/...`; any other external `$ref` fails the bundle. A module cannot refer to another module's components: move a schema that two modules need into the core.
3. A path + method or an operationId may be defined only once across all files. A tag, a component, or a path-level field (`parameters`, `servers`, `summary`, `description`) repeated with identical JSON is accepted; a different definition fails.
4. When you add or rename an operation, update `inventory-openapi.csv` in the same change.

## Building

Full-spec gate (every inventory row must be present):

```bash
python3 docs/api/bundle_openapi.py
```

Partial wave (only rows with that tier must be present; anything in the bundle must still be listed in the CSV):

```bash
python3 docs/api/bundle_openapi.py --wave A
```

The bundler merges the sources, checks the inventory, writes a temporary file, runs `audit_openapi.py` on it, and only then replaces `openapi.json`. If anything fails, it prints `FAILED` and leaves the existing `openapi.json` untouched.

Options:

- `--wave A|B|C`: check only inventory rows of that tier. The CSV must have a `tier` column and at least one row of that tier.
- `--allow-extra-ops`: operations in the bundle that are not in the CSV are warnings instead of errors.
- `--skip-inventory`: merge only, no CSV check (for debugging).
- `--skip-audit`: do not run `audit_openapi.py`.
- `--core PATH`, `--out PATH`, `--inventory PATH`: other locations. Modules are read from the directory of `--core`.

Exit status: 0 success; 1 merge, inventory or audit failure; 2 bad or missing input (unreadable JSON or CSV, missing CSV columns, a `--wave` the CSV cannot satisfy).

To re-run the audit on its own:

```bash
python3 docs/api/audit_openapi.py docs/api/openapi.json
```

## Tests

```bash
python3 -m unittest docs/api/test_bundle_openapi.py
```

Standard library only (`unittest`); no pytest needed.
