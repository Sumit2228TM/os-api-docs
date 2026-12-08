"""
Curated, source-verified corrections for the per-endpoint OpenAPI specs in docs/<version>/.

Every entry here was checked against the Java sources in WEB-INF/src:
  * REQUIRED / MIN_BODY  -> factory validation (`*FactoryImpl` / `*ServiceImpl` raising `*_REQUIRED`
                            error codes). Update (PUT/PATCH) operations in OpenSpecimen only touch the
                            attributes present in the body (`detail.isAttrModified(...)`), so they have
                            no required body fields; their minimal example shows one typical change.
  * ROUTES               -> the real `@RequestMapping` for catalog entries whose documented route does
                            not exist in the controllers.
  * UNVERIFIED           -> catalog entries with no implementation in the Java sources; they stay in the
                            docs (same file names) but are flagged `deprecated` + `x-os-route-verified: false`.

Consumed by scripts/fix_openapi_specs.py.
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# Sample identifiers reused across every example so that the examples tell one consistent story.
# ---------------------------------------------------------------------------
IDS = {
    "id": 1001,
    "cpId": 1,
    "cprId": 11,
    "visitId": 21,
    "eventId": 31,
    "specimenId": 1001,
    "srId": 41,
    "userId": 5,
    "siteId": 2,
    "instituteId": 1,
    "containerId": 51,
    "dpId": 3,
    "orderId": 61,
    "listId": 7,
    "formId": 12,
    "recordId": 901,
    "formCtxtId": 4,
    "objectId": 1001,
    "jobId": 81,
    "runId": 82,
    "queryId": 91,
    "tierId": 6,
    "roleId": 8,
    "subjectId": 5,
    "shipmentId": 71,
    "groupId": 9,
    "typeId": 13,
    "ruleId": 14,
}

SAMPLE_STRINGS = {
    "module": "biospecimen",
    "property": "spmn_label_pre_print_mode",
    "entity": "specimens",
    "name": "Sample name",
    "label": "BRC-001-0001-SER-01",
    "attribute": "specimen_biohazard",
    "objectType": "specimen",
    "operation": "ADD",
    "reason": "Exhausted",
    "searchString": "BRC",
}

# ---------------------------------------------------------------------------
# Route corrections: file -> (method, path, note)
# ---------------------------------------------------------------------------
ROUTES: dict[str, dict] = {
    "change-user-password": {
        "method": "put", "path": "/users/password",
        "note": "OpenSpecimen exposes password change as `PUT /users/password`; the user is identified by `userId` in the body.",
    },
    "check-specimen-exists": {
        "method": "head", "path": "/specimens",
        "note": "Implemented as `HEAD /specimens?label=...` (`SpecimensController.doesSpecimenExists`): 200 when the label exists, 400 with `SPECIMEN_NOT_FOUND` when it does not (HEAD responses carry no body).",
        "not_found": ("SPECIMEN_NOT_FOUND", "BRC-001-0001-SER-01"),
        "params": [
            {"name": "label", "in": "query", "required": True, "schema": {"type": "string"},
             "description": "Specimen label to look up.", "example": "BRC-001-0001-SER-01"},
            {"name": "cpShortTitle", "in": "query", "required": False, "schema": {"type": "string"},
             "description": "Restrict the lookup to one collection protocol.", "example": "BRC-001"},
        ],
    },
    "create-derived-specimen-requirement": {
        "method": "post", "path": "/specimen-requirements/{id}/derived",
        "note": "The Java mapping is `/specimen-requirements/{id}/derived` (not `/derivatives`).",
    },
    "merge-collection-protocols": {
        "method": "post", "path": "/collection-protocols/merge",
        "note": "Implemented as `POST /collection-protocols/merge`; source and target are named in the body.",
    },
    "share-specimen-list": {
        "method": "put", "path": "/specimen-lists/{listId}/users",
        "note": "Implemented as `PUT /specimen-lists/{listId}/users?operation=ADD|UPDATE|REMOVE` with a JSON array of user IDs.",
        "params": [
            {"name": "operation", "in": "query", "required": False,
             "schema": {"type": "string", "enum": ["ADD", "UPDATE", "REMOVE"], "default": "UPDATE"},
             "description": "How the given user IDs are applied to the existing share list.", "example": "ADD"},
        ],
        "body": {"type": "array", "items": {"type": "integer", "format": "int64"}},
        "response": {"type": "array", "items": {"$ref": "#/components/schemas/UserSummary"}},
    },
    "get-config-settings-by-module": {
        "method": "get", "path": "/config-settings",
        "note": "There is no `/config-settings/{module}` mapping; filter `GET /config-settings` with the `module` query parameter.",
        "params": [
            {"name": "module", "in": "query", "required": True, "schema": {"type": "string"},
             "description": "Configuration module name.", "example": "biospecimen"},
            {"name": "property", "in": "query", "required": False, "schema": {"type": "string"},
             "description": "Optional property name within the module.", "example": "spmn_label_pre_print_mode"},
        ],
    },
    "update-config-setting": {
        "method": "put", "path": "/config-settings",
        "note": "Implemented as `PUT /config-settings`; module and property name travel in the body.",
    },
    "patch-distribution-protocol": {
        "method": "put", "path": "/distribution-protocols/{id}/activity-status",
        "note": "OpenSpecimen has no PATCH for distribution protocols; the partial update it supports is `PUT /distribution-protocols/{id}/activity-status`.",
    },
    "unreserve-specimens-for-dp": {
        "method": "put", "path": "/distribution-protocols/{id}/reserved-specimens",
        "note": "There is no DELETE mapping; cancel a reservation with `PUT /distribution-protocols/{id}/reserved-specimens` and `cancelOp: true`.",
        "body_dto": "ReserveSpecimensDetail",
        "response": {"type": "object", "additionalProperties": {"type": "integer"}},
        "response_example": {"updated": 1},
    },
    "update-distribution-order-status": {
        "method": "put", "path": "/distribution-orders/{id}",
        "note": "Order status is changed through `PUT /distribution-orders/{id}` with the new `status`.",
    },
    "get-event-specimen-requirements": {
        "method": "get", "path": "/specimen-requirements",
        "note": "Implemented as `GET /specimen-requirements?eventId=...`.",
        "params": [
            {"name": "eventId", "in": "query", "required": True, "schema": {"type": "integer", "format": "int64"},
             "description": "Collection protocol event ID.", "example": 31},
            {"name": "includeChildReqs", "in": "query", "required": False, "schema": {"type": "boolean", "default": True},
             "description": "Include aliquot/derivative requirements.", "example": True},
        ],
    },
    "get-cpr-consent-responses": {
        "method": "get", "path": "/collection-protocol-registrations/{id}/consents",
        "note": "Consent responses are returned by `GET /collection-protocol-registrations/{id}/consents` (same route as get-cpr-consents).",
    },
    "get-cpr-consents": {
        "method": "get", "path": "/collection-protocol-registrations/{id}/consents",
        "note": "Path variable is `{id}` in `CollectionProtocolRegistrationsController.getConsents`.",
    },
    "save-cpr-consents": {
        "method": "put", "path": "/collection-protocol-registrations/{id}/consents",
        "note": "Path variable is `{id}` in `CollectionProtocolRegistrationsController.saveConsents`.",
    },
    "query-audit-query-times": {
        "method": "get", "path": "/query-audit-logs",
        "note": "Query execution times are part of the query audit logs: `GET /query-audit-logs`.",
    },
    "create-specimen-aliquots": {
        "method": "post", "path": "/specimens",
        "note": "Aliquots are created with `POST /specimens` using `lineage: Aliquot` and the parent specimen ID.",
    },
    "create-specimen-derivatives": {
        "method": "post", "path": "/specimens",
        "note": "Derivatives are created with `POST /specimens` using `lineage: Derived`, the parent specimen ID and the derived type.",
    },
    "create-specimen-event": {
        "method": "post", "path": "/specimen-events/{formId}",
        "note": "Specimen events are form records saved through `POST /specimen-events/{formId}` (`SpecimenEventsController`).",
        "params": [
            {"name": "formId", "in": "path", "required": True, "schema": {"type": "integer", "format": "int64"},
             "description": "ID of the specimen event form (e.g. the Frozen event form).", "example": 12},
        ],
        "body": {"type": "array", "items": {"type": "object", "additionalProperties": True}},
        "response": {"type": "array", "items": {"type": "object", "additionalProperties": True}},
    },
    "create-specimen-events-bulk": {
        "method": "post", "path": "/specimen-events/{formId}",
        "note": "Bulk events use the same `POST /specimen-events/{formId}` endpoint with several records in the array.",
        "params": [
            {"name": "formId", "in": "path", "required": True, "schema": {"type": "integer", "format": "int64"},
             "description": "ID of the specimen event form.", "example": 12},
        ],
        "body": {"type": "array", "items": {"type": "object", "additionalProperties": True}},
        "response": {"type": "array", "items": {"type": "object", "additionalProperties": True}},
    },
    "export-distribution-order": {
        "method": "get", "path": "/distribution-orders/{id}/report",
        "note": "The order report export is `GET /distribution-orders/{id}/report`.",
        "response": {"$ref": "#/components/schemas/QueryDataExportResult"},
        "extra_schemas": {
            "QueryDataExportResult": {
                "type": "object",
                "description": "Result of a data export (`QueryDataExportResult`).",
                "properties": {
                    "dataFile": {"type": "string", "description": "Name of the generated file."},
                    "completed": {"type": "boolean", "description": "False when the export continues in the background."},
                },
            }
        },
        "response_example": {"dataFile": "order_61_report.csv", "completed": True},
    },
    "get-version": {
        "method": "get", "path": "/config-settings/app-props",
        "note": "There is no `/version` endpoint; the build version is the `build_version` key of `GET /config-settings/app-props` (public).",
        "public": True,
        "response": {"type": "object", "additionalProperties": True},
        "response_example": {"build_version": "12.2", "build_date": "2026-11-20", "build_commit_revision": "a1b2c3d"},
    },
    "get-about": {
        "method": "get", "path": "/config-settings/app-props",
        "note": "There is no `/about` endpoint; the About details come from `GET /config-settings/app-props` (public).",
        "public": True,
        "response": {"type": "object", "additionalProperties": True},
        "response_example": {"build_version": "12.2", "build_date": "2026-11-20", "build_commit_revision": "a1b2c3d"},
    },
    "create-biohazard": {
        "method": "post", "path": "/permissible-values",
        "note": "Biohazards are permissible values of attribute `specimen_biohazard`; create them with `POST /permissible-values`.",
    },
    "get-all-biohazards": {
        "method": "get", "path": "/permissible-values",
        "note": "Biohazards are permissible values: `GET /permissible-values?attribute=specimen_biohazard`.",
        "params": [
            {"name": "attribute", "in": "query", "required": True, "schema": {"type": "string", "enum": ["specimen_biohazard"]},
             "description": "Permissible value attribute that holds biohazards.", "example": "specimen_biohazard"},
        ],
    },
    "get-biohazard": {
        "method": "get", "path": "/permissible-values/v/{id}",
        "note": "Read one biohazard (permissible value) with `GET /permissible-values/v/{id}`.",
    },
    "update-biohazard": {
        "method": "put", "path": "/permissible-values/{id}",
        "note": "Update a biohazard (permissible value) with `PUT /permissible-values/{id}`.",
    },
    "delete-biohazard": {
        "method": "delete", "path": "/permissible-values/{id}",
        "note": "Delete a biohazard (permissible value) with `DELETE /permissible-values/{id}`.",
    },
    "save-form-data": {
        "method": "post", "path": "/forms/{formId}/data",
        "note": "Body is the form's field-name/value map plus `appData` that links the record to its owner (form context + object ID).",
        "body": {"$ref": "#/components/schemas/FormDataValueMap"},
        "response": {"$ref": "#/components/schemas/FormDataValueMap"},
        "extra_schemas": "FORM_DATA",
    },
    "update-form-data-record": {
        "method": "put", "path": "/forms/{formId}/data",
        "note": "There is no `/forms/{formId}/data/{recordId}` PUT; send the record `id` in the body of `PUT /forms/{formId}/data`.",
        "body": {"$ref": "#/components/schemas/FormDataValueMap"},
        "response": {"$ref": "#/components/schemas/FormDataValueMap"},
        "extra_schemas": "FORM_DATA",
    },
    "run-scheduled-job": {
        "method": "post", "path": "/scheduled-jobs/{jobId}/runs",
        "note": "Body carries optional run-time arguments as a string map (`Map<String, String>`); send `{}` when the job takes none.",
        "body": {"type": "object", "additionalProperties": {"type": "string"}},
    },
    "get-entity-form-metadata": {
        "method": "get", "path": "/{entity}/{objectId}/forms",
        "note": "Generic form listing; `entity` is one of the controllers that expose `/{id}/forms`.",
        "entity_enum": ["specimens", "visits", "collection-protocol-registrations", "users"],
    },
    "get-entity-form-records": {
        "method": "get", "path": "/{entity}/{objectId}/forms/{formCtxtId}/records",
        "note": "Generic form-record listing; `entity` is one of the controllers that expose `/{id}/forms/{formCtxtId}/records`.",
        "entity_enum": ["specimens", "visits", "collection-protocol-registrations", "users"],
    },
}

# Catalog entries with no implementation in WEB-INF/src. Value = what to use instead.
UNVERIFIED: dict[str, str] = {
    "check-in-out-specimens": "No check-in/out endpoint exists in the core controllers; use specimen status updates (`PUT /specimens/status`).",
    "create-department": "No departments controller exists in the core sources.",
    "get-all-departments": "No departments controller exists in the core sources.",
    "get-department": "No departments controller exists in the core sources.",
    "update-department": "No departments controller exists in the core sources.",
    "create-participant": "Participants are created by registering them to a protocol: `POST /collection-protocol-registrations` (see create-cpr).",
    "update-participant": "Participant details are updated through `PUT /collection-protocol-registrations/{id}` (see update-cpr).",
    "delete-participant": "Participants are removed by deleting their registrations: `DELETE /collection-protocol-registrations/{id}` (see delete-cpr).",
    "merge-participants": "No participant merge endpoint exists in the core controllers.",
    "get-export-job-status": "Only `GET /export-jobs/{id}/output` exists; there is no status endpoint.",
    "get-query-aql": "No `/query/aql` endpoint exists; run AQL directly with `POST /query`.",
    "reparent-specimen-requirement": "No re-parent endpoint exists in `SpecimenRequirementsController`.",
    "update-specimen-labels": "No bulk label endpoint exists; update labels with `PUT /specimens/bulk-update`.",
    "update-storage-container-extension": "No container extension endpoint exists; send `extensionDetail` in `PUT /storage-containers/{id}`.",
    "validate-password": "No password validation endpoint exists; the password policy is available from `GET /config-settings/password`.",
    "patch-biohazard": "Permissible values have no PATCH mapping; use `PUT /permissible-values/{id}` (see update-biohazard).",
    "patch-print-rule": "Print rules have no PATCH mapping; use `PUT /print-rules/{id}` (see update-print-rule) with only the changed fields.",
}

# Endpoints that do not need X-OS-API-TOKEN (applicationContext.xml -> AuthTokenFilter.excludeUrls).
PUBLIC_OPS = {
    ("post", "/sessions"), ("post", "/users/forgot-password"), ("post", "/users/reset-password"),
    ("get", "/config-settings/app-props"), ("get", "/config-settings/locale"), ("get", "/config-settings/password"),
}

# ---------------------------------------------------------------------------
# Request bodies: file -> {"required": [...], "example": <minimal example>, "error": (code, field)}
# "required" lists the body properties OpenSpecimen rejects the request without.
# ---------------------------------------------------------------------------
SR_PRIMARY = {
    "eventId": 31, "specimenClass": "Fluid", "type": "Serum", "anatomicSite": "Not Specified",
    "laterality": "Not Specified", "pathology": "Not Specified", "storageType": "Manual",
    "collectionProcedure": "Not Specified", "collectionContainer": "Not Specified",
}

BODIES: dict[str, dict] = {
    # ---- auth / users -------------------------------------------------------------------
    "sign-in": {"required": ["loginName", "password"],
                "example": {"loginName": "admin", "password": "Login@123"},
                "error": "AUTH_INVALID_CREDENTIALS"},
    "forgot-password": {"required": ["loginName"], "example": {"loginName": "jdoe"}},
    "reset-password": {"required": ["loginName", "resetPasswordToken", "newPassword"],
                       "example": {"loginName": "jdoe", "resetPasswordToken": "3f1c9a54-6b1e-4a43-9d0e-2b6f0b7c1d2e",
                                   "newPassword": "NewPass@2026"}},
    "change-user-password": {"required": ["userId", "oldPassword", "newPassword"],
                             "example": {"userId": 5, "oldPassword": "Login@123", "newPassword": "NewPass@2026"},
                             "error": "USER_OLD_PASSWD_NOT_SPECIFIED"},
    "validate-password": {"required": [], "example": {"newPassword": "NewPass@2026"}},
    "create-user": {"required": ["firstName", "lastName", "emailAddress", "domainName", "loginName", "instituteName"],
                    "example": {"firstName": "Jane", "lastName": "Doe", "emailAddress": "jane.doe@example.org",
                                "domainName": "openspecimen", "loginName": "jdoe", "instituteName": "Example Institute"},
                    "error": "USER_FIRST_NAME_REQUIRED"},
    "update-user": {"required": [], "example": {"phoneNumber": "+1-555-0100"}},
    "patch-user": {"required": [], "example": {"phoneNumber": "+1-555-0100"}},
    "assign-user-role": {"required": ["role"], "example": {"role": {"name": "Coordinator"}},
                         "error": "RBAC_ROLE_NOT_FOUND"},
    "create-role": {"required": ["name"], "example": {"name": "Lab Technician"}, "error": "RBAC_ROLE_NAME_REQUIRED"},
    "update-role": {"required": [], "example": {"description": "Can collect and store specimens"}},
    # ---- institutes / sites / departments ------------------------------------------------
    "create-institute": {"required": ["name"], "example": {"name": "Example Institute"}, "error": "INSTITUTE_NAME_REQUIRED"},
    "update-institute": {"required": [], "example": {"name": "Example Institute of Health"}},
    "create-site": {"required": ["name", "instituteName", "type"],
                    "example": {"name": "Main Hospital", "instituteName": "Example Institute", "type": "Repository"},
                    "error": "SITE_NAME_REQUIRED"},
    "update-site": {"required": [], "example": {"code": "MH"}},
    "patch-site": {"required": [], "example": {"code": "MH"}},
    "create-department": {"required": [], "example": {"name": "Pathology"}},
    "update-department": {"required": [], "example": {"name": "Pathology"}},
    # ---- collection protocols -------------------------------------------------------------
    "create-collection-protocol": {
        "required": ["shortTitle", "title", "principalInvestigator", "cpSites"],
        "example": {"shortTitle": "BRC-001", "title": "Breast Cancer Cohort Study",
                    "principalInvestigator": {"id": 2}, "cpSites": [{"siteName": "Main Hospital"}]},
        "error": "CP_SHORT_TITLE_REQUIRED"},
    "update-collection-protocol": {"required": [], "example": {"title": "Breast Cancer Cohort Study (Phase II)"}},
    "merge-collection-protocols": {"required": ["srcCpShortTitle", "tgtCpShortTitle"],
                                   "example": {"srcCpShortTitle": "BRC-OLD", "tgtCpShortTitle": "BRC-001"}},
    "update-collection-protocol-group": {"required": [], "example": {"name": "Oncology protocols"}},
    "add-consent-tier": {"required": ["statementCode"], "example": {"statementCode": "CS-001"},
                         "error": "CONSENT_STATEMENT_CODE_REQUIRED"},
    "update-consent-tier": {"required": ["statementCode"], "example": {"statementCode": "CS-002"}},
    "create-collection-protocol-event": {"required": ["cpShortTitle", "eventLabel"],
                                         "example": {"cpShortTitle": "BRC-001", "eventLabel": "Baseline"},
                                         "error": "CPE_LABEL_REQUIRED"},
    "update-collection-protocol-event": {"required": [], "example": {"eventPoint": 30, "eventPointUnit": "DAYS"}},
    # ---- specimen requirements ------------------------------------------------------------
    "create-specimen-requirement": {"required": list(SR_PRIMARY), "example": dict(SR_PRIMARY),
                                    "error": "SR_SPECIMEN_CLASS_REQUIRED"},
    "update-specimen-requirement": {"required": [], "example": {"initialQty": 5}},
    "create-aliquot-requirements": {"required": ["noOfAliquots"], "example": {"noOfAliquots": 2}},
    "create-derived-specimen-requirement": {"required": ["specimenClass", "type"],
                                            "example": {"specimenClass": "Molecular", "type": "DNA"},
                                            "error": "SR_SPECIMEN_CLASS_REQUIRED"},
    "copy-specimen-requirement-tree": {"required": [], "example": {}},
    "reparent-specimen-requirement": {"required": [], "example": {"parentSrCode": "SR-PRIMARY-01"}},
    # ---- registrations / participants -----------------------------------------------------
    "create-cpr": {"required": ["cpId", "ppid", "registrationDate", "participant"],
                   "example": {"cpId": 1, "ppid": "BRC-001-0001", "registrationDate": "2026-12-08", "participant": {}},
                   "error": "CPR_REG_DATE_REQUIRED",
                   "note": "`ppid` can be omitted when the protocol auto-generates PPIDs. `participant` may be empty; add `firstName`, `lastName`, `birthDate`, `pmis`, ... as needed."},
    "update-cpr": {"required": [], "example": {"externalSubjectId": "EXT-0001"}},
    "create-participant": {"required": [], "example": {"lastName": "Doe"}},
    "update-participant": {"required": [], "example": {"vitalStatus": "Alive"}},
    "merge-participants": {"required": [], "example": {}},
    "match-participants": {"required": [], "example": {"lastName": "Doe", "birthDate": "1980-01-31"},
                           "note": "Send at least one identifying attribute (`empi`, `uid`, `pmis`, or `lastName` + `birthDate`)."},
    "save-cpr-consents": {"required": ["code", "response"], "example": {"code": "CS-001", "response": "Yes"}},
    # ---- visits ---------------------------------------------------------------------------
    "create-visit": {"required": ["cprId", "eventId"], "example": {"cprId": 11, "eventId": 31},
                     "error": "CPR_PPID_REQUIRED",
                     "note": "Instead of `cprId` you may send `cpShortTitle` + `ppid`; instead of `eventId`, `eventLabel`. `visitDate` defaults to now and `status` to Complete."},
    "update-visit": {"required": [], "example": {"clinicalStatus": "Not Specified"}},
    "lock-unlock-spr": {"required": ["locked"], "example": {"locked": True}},
    "collect-visit-and-specimen": {
        "required": ["visit", "specimens"],
        "example": {"visit": {"cprId": 11, "eventId": 31}, "specimens": [{"type": "Serum", "initialQty": 5}]}},
    # ---- specimens ------------------------------------------------------------------------
    "create-specimen": {"required": ["visitId", "type"], "example": {"visitId": 21, "type": "Serum"},
                        "error": "SPECIMEN_SPECIMEN_TYPE_REQUIRED",
                        "note": "`visitName` can replace `visitId`. `specimenClass` is derived from `type`, `lineage` defaults to New and `status` to Collected. `label` is required only when the protocol has no label format."},
    "create-specimen-aliquots": {"required": ["lineage", "parentId", "initialQty"],
                                 "example": {"lineage": "Aliquot", "parentId": 1001, "initialQty": 0.5},
                                 "error": "SPECIMEN_PARENT_REQUIRED",
                                 "note": "`initialQty` is required while the `biospecimen.mandatory_aliquot_qty` setting is on (default) and the aliquot has no requirement quantity."},
    "create-specimen-derivatives": {"required": ["lineage", "parentId", "type"],
                                    "example": {"lineage": "Derived", "parentId": 1001, "type": "DNA"},
                                    "error": "SPECIMEN_PARENT_REQUIRED"},
    "update-specimen": {"required": [], "example": {"availableQty": 4.5}},
    "update-specimen-status": {"required": ["status"], "example": {"status": "Closed"}},
    "update-specimens-status": {"required": ["id", "status"], "example": [{"id": 1001, "status": "Closed"}]},
    "check-in-out-specimens": {"required": [], "example": {"status": "Collected"}},
    "update-specimen-labels": {"required": [], "example": {"labelFmt": "%CP_CODE%-%SYS_UID%"}},
    "create-specimen-event": {"required": [], "example": [
        {"appData": {"formCtxtId": 4, "objectId": 1001}, "user": 5, "time": "2026-12-08T10:00:00Z"}]},
    "create-specimen-events-bulk": {"required": [], "example": [
        {"appData": {"formCtxtId": 4, "objectId": 1001}, "user": 5, "time": "2026-12-08T10:00:00Z"},
        {"appData": {"formCtxtId": 4, "objectId": 1002}, "user": 5, "time": "2026-12-08T10:00:00Z"}]},
    # ---- specimen lists -------------------------------------------------------------------
    "create-specimen-list": {"required": ["name"], "example": {"name": "Tumour samples"},
                             "error": "SPECIMEN_LIST_NAME_REQUIRED"},
    "update-specimen-list": {"required": [], "example": {"description": "Samples selected for RNA extraction"}},
    "share-specimen-list": {"required": [], "example": [5, 6]},
    "update-specimen-list-specimens": {"required": [], "example": [1001, 1002]},
    # ---- storage --------------------------------------------------------------------------
    "create-container-type": {"required": ["name", "noOfRows", "noOfColumns"],
                              "example": {"name": "9x9 Box", "noOfRows": 9, "noOfColumns": 9},
                              "error": "CONTAINER_TYPE_NAME_REQUIRED"},
    "update-container-type": {"required": [], "example": {"temperature": -80}},
    "create-storage-container": {"required": ["name", "siteName", "noOfRows", "noOfColumns"],
                                 "example": {"name": "Freezer-01", "siteName": "Main Hospital", "noOfRows": 5, "noOfColumns": 4},
                                 "error": "STORAGE_CONTAINER_NAME_REQUIRED",
                                 "note": "`name` may be omitted when `typeName` has a name format. Instead of `siteName`, a `storageLocation` with a parent container can be sent."},
    "update-storage-container": {"required": [], "example": {"temperature": -80}},
    "patch-storage-container": {"required": [], "example": {"temperature": -80}},
    "update-storage-container-extension": {"required": [], "example": {}},
    "reserve-storage-positions": {"required": ["cpId"], "example": {"cpId": 1}},
    "search-empty-storage-places": {"required": ["requiredPlaces"], "example": {"requiredPlaces": 5}},
    # ---- distribution ---------------------------------------------------------------------
    "create-distribution-protocol": {
        "required": ["shortTitle", "title", "principalInvestigator", "instituteName"],
        "example": {"shortTitle": "DP-001", "title": "Tumour Research Distribution",
                    "principalInvestigator": {"id": 2}, "instituteName": "Example Institute"},
        "error": "DP_TITLE_REQUIRED"},
    "update-distribution-protocol": {"required": [], "example": {"irbId": "IRB-2026-17"}},
    "patch-distribution-protocol": {"required": ["activityStatus"], "example": {"activityStatus": "Closed"}},
    "reserve-specimens-for-dp": {"required": ["specimens"], "example": {"specimens": [{"id": 1001}]}},
    "unreserve-specimens-for-dp": {"required": ["specimens", "cancelOp"],
                                   "example": {"specimens": [{"id": 1001}], "cancelOp": True}},
    "create-distribution-order": {
        "required": ["name", "distributionProtocol", "requester", "siteName"],
        "example": {"name": "ORD-2026-001", "distributionProtocol": {"shortTitle": "DP-001"},
                    "requester": {"id": 5}, "siteName": "Main Hospital"},
        "error": "DIST_ORDER_NAME_REQUIRED"},
    "update-distribution-order": {"required": [], "example": {"comments": "Shipped on dry ice"}},
    "update-distribution-order-status": {"required": ["status"], "example": {"status": "EXECUTED"}},
    # ---- shipments ------------------------------------------------------------------------
    "create-shipment": {"required": ["name", "sendingSite", "receivingSite", "status"],
                        "example": {"name": "SHP-2026-001", "sendingSite": "Main Hospital",
                                    "receivingSite": "Research Lab", "status": "Pending"},
                        "error": "SHIPMENT_NAME_REQUIRED"},
    "update-shipment": {"required": [], "example": {"status": "Shipped"}},
    # ---- permissible values / biohazards --------------------------------------------------
    "create-permissible-value": {"required": ["attribute", "value"],
                                 "example": {"attribute": "specimen_type", "value": "Buffy Coat"},
                                 "error": "PV_VALUE_REQUIRED"},
    "create-biohazard": {"required": ["attribute", "value"],
                         "example": {"attribute": "specimen_biohazard", "value": "Radioactive"},
                         "error": "PV_VALUE_REQUIRED"},
    "update-biohazard": {"required": [], "example": {"value": "Radioactive (Class II)"}},
    "patch-biohazard": {"required": [], "example": {"value": "Radioactive (Class II)"}},
    # ---- print rules / config ---------------------------------------------------------------
    "create-print-rule": {"required": ["objectType"], "example": {"objectType": "SPECIMEN"}},
    "update-print-rule": {"required": [], "example": {"description": "Serum tube labels"}},
    "patch-print-rule": {"required": [], "example": {"description": "Serum tube labels"}},
    "update-config-setting": {"required": ["module", "name", "value"],
                              "example": {"module": "biospecimen", "name": "spmn_label_pre_print_mode", "value": "NONE"}},
    # ---- import / export / query / jobs -----------------------------------------------------
    "create-export-job": {"required": ["objectType"], "example": {"objectType": "specimen"}},
    "create-import-job": {"required": ["objectType", "inputFileId"],
                          "example": {"objectType": "specimen", "inputFileId": "e3b0c442-98fc-1c14-9afb-f4c8996fb924"}},
    "run-query": {"required": ["cpId", "aql"],
                  "example": {"cpId": -1, "aql": "select Specimen.label, Specimen.type where Specimen.type = \"Serum\""}},
    "export-query-data": {"required": ["cpId", "aql"],
                          "example": {"cpId": -1, "aql": "select Specimen.label, Specimen.type where Specimen.type = \"Serum\""}},
    "get-query-aql": {"required": [], "example": {"cpId": -1}},
    "run-scheduled-job": {"required": [], "example": {}},
    "send-external-app-message": {"required": ["protocol", "messages"],
                                  "example": {"protocol": "HL7", "messages": []}},
    "save-form-data": {"required": ["appData"],
                       "example": {"appData": {"formCtxtId": 4, "objectId": 1001}}},
    "update-form-data-record": {"required": ["id", "appData"],
                                "example": {"id": 901, "appData": {"formCtxtId": 4, "objectId": 1001}}},
    "delete-specimens": {"required": [], "example": None},
}

# Per-file overrides for success-response examples that cannot be derived from the request.
RESPONSE_EXAMPLES: dict[str, object] = {
    "sign-in": {"id": 2, "firstName": "Admin", "lastName": "User", "loginName": "admin",
                "token": "4b1f0b5c-37f5-4c3e-9a4e-0f0d5d8f9c11", "admin": True, "instituteAdmin": False},
    "sign-out": {"Status": "Success"},
    "change-user-password": True,
    "reset-password": True,
    "forgot-password": True,
}

RESPONSE_SCHEMAS: dict[str, dict] = {
    "sign-in": {
        "type": "object",
        "description": "Signed-in user and API token (`AuthenticationController.authenticate`).",
        "required": ["id", "loginName", "token"],
        "properties": {
            "id": {"type": "integer", "format": "int64"},
            "firstName": {"type": "string"},
            "lastName": {"type": "string"},
            "loginName": {"type": "string"},
            "token": {"type": "string", "description": "Send as `X-OS-API-TOKEN` on later requests."},
            "admin": {"type": "boolean"},
            "instituteAdmin": {"type": "boolean"},
        },
    },
    "change-user-password": {"type": "boolean"},
    "reset-password": {"type": "boolean"},
    "forgot-password": {"type": "boolean"},
}

# Not-found error code per first path segment (codes verified in WEB-INF/resources/errors/messages.properties).
NOT_FOUND_CODES = {
    "specimens": "SPECIMEN_NOT_FOUND",
    "participants": "PARTICIPANT_NOT_FOUND",
    "collection-protocol-registrations": "CPR_NOT_FOUND",
    "collection-protocols": "CP_NOT_FOUND",
    "collection-protocol-events": "CPE_NOT_FOUND",
    "collection-protocol-groups": "CP_GROUP_NOT_FOUND",
    "specimen-requirements": "SR_NOT_FOUND",
    "visits": "VISIT_NOT_FOUND",
    "users": "USER_NOT_FOUND",
    "sites": "SITE_NOT_FOUND",
    "institutes": "INSTITUTE_NOT_FOUND",
    "storage-containers": "STORAGE_CONTAINER_NOT_FOUND",
    "container-types": "CONTAINER_TYPE_NOT_FOUND",
    "distribution-protocols": "DP_NOT_FOUND",
    "distribution-orders": "DIST_ORDER_NOT_FOUND",
    "specimen-lists": "SPECIMEN_LIST_NOT_FOUND",
    "permissible-values": "PV_NOT_FOUND",
    "forms": "FORMS_NOT_FOUND",
    "query": "QUERY_NOT_FOUND",
    "scheduled-jobs": "SCHEDULED_JOB_NOT_FOUND",
    "shipments": "SHIPMENT_NOT_FOUND",
    "rbac": "RBAC_ROLE_NOT_FOUND",
    "print-rules": "PRINT_RULE_CFG_NOT_FOUND",
    "import-jobs": "IMPORT_JOB_NOT_FOUND",
    "export-jobs": "EXPORT_JOB_NOT_FOUND",
    "specimen-events": "FORMS_NOT_FOUND",
}

FORM_DATA_SCHEMAS = {
    "FormDataValueMap": {
        "type": "object",
        "description": "Form record as a map of form field names (UDNs) to values, plus `appData`.",
        "properties": {
            "id": {"type": "integer", "format": "int64", "description": "Record ID (absent when creating)."},
            "appData": {"$ref": "#/components/schemas/FormAppData"},
        },
        "additionalProperties": True,
    },
    "FormAppData": {
        "type": "object",
        "description": "Links the record to the entity it belongs to.",
        "required": ["formCtxtId", "objectId"],
        "properties": {
            "formCtxtId": {"type": "integer", "format": "int64", "description": "Form context ID (form attached to a protocol/entity)."},
            "objectId": {"type": "integer", "format": "int64", "description": "ID of the owning object, e.g. specimen ID."},
        },
    },
}

# Canonical values: examples inherited from the generator are rewritten to this one sample dataset.
CANONICAL_VALUES = {
    "cpId": 1, "cprId": 11, "visitId": 21, "eventId": 31, "specimenId": 1001, "parentId": 1001,
    "userId": 5, "siteId": 2, "instituteId": 1, "dpId": 3, "listId": 7, "formId": 12, "formCtxtId": 4,
    "label": "BRC-001-0001-SER-01", "barcode": "BC-0001", "ppid": "BRC-001-0001", "cpShortTitle": "BRC-001",
    "cpTitle": "Breast Cancer Cohort Study", "visitName": "BRC-001-0001-V1", "eventLabel": "Baseline",
    "siteName": "Main Hospital", "instituteName": "Example Institute", "parentLabel": "BRC-001-0001-SER-01",
}
