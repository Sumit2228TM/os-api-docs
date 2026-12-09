# OpenSpecimen REST API: conventions and workflows

Companion to `openapi.json`. The spec's `info.description` gives the short version of these rules. This page explains them and shows how the Wave A operations fit together. Every statement here comes from the OpenSpecimen source (master `c196570`). The `x-source` fields in the spec give the exact class and method.

## Base URL and authentication

- Base path: `{scheme}://{host}/openspecimen/rest/ng`. `/openspecimen` is the default web-application context path; your deployment may use another one.
- Sign in with `POST /sessions` (`loginName`, `password`, optional `domainName`). The response carries a `token`. Send it on every later call in the `X-OS-API-TOKEN` header. HTTP Basic authentication is also accepted.
- Sign out with `DELETE /sessions`.
- Missing, invalid or expired credentials return **401** with the web server's HTML error page, not JSON. Sign in again.

## Requests and responses

- **JSON only.** Request and response bodies are `application/json` unless an operation says otherwise.
- **Dates** are epoch milliseconds (UTC) in both directions, e.g. `1733650200000`.
- **Create returns 200**, not 201, with the created object in the body.
- **Null properties are omitted** from responses unless the schema says otherwise. The exceptions are documented on the schema. For example, a specimen's `collectionEvent` and `receivedEvent`, `PmiDetail`, `ParticipantSummary` and `MatchedParticipant` return unset properties as `null`.
- **Some properties are always present** because they are primitive booleans or counts on the server: e.g. `forceDelete` (always `false` in responses), a visit's specimen counts (`0` unless `includeStats=true`), a participant's `phiAccess` and `cpId` (`-1`).
- **`readOnly`** properties are ignored on input. **`writeOnly`** properties are never returned.
- **Updates (PUT) are partial** for registrations and specimens: only the properties present in the body change, and the ID comes from the path. `POST /visits/collect` with an existing `visit.id` is the exception: it replaces the visit, and properties not sent take their create defaults.
- **Permissible values (PVs).** Many string fields (gender, specimen type, anatomic site, clinical diagnosis, ...) must be an existing permissible value of a named attribute. The schema names the attribute. Check or list values with `GET /permissible-values?attribute=<name>`.

## Errors

| Situation | HTTP | Body |
|---|---|---|
| Validation failure, record not found, access denied | 400 | `ErrorResponse`: array of `{code, message}` |
| Path or query parameter of the wrong type | 400 | `ErrorResponse` with `INVALID_REQUEST`, e.g. `The parameter "cprId" must be an integer.` |
| Malformed JSON body | 400 | `ErrorResponse` with `INVALID_REQUEST`, message starts with `Invalid JSON:` |
| Required query parameter missing (`GET /visits` without `cprId`, `GET /collection-protocol-registrations` without `id`) | 400 | `application/problem+json` (`ProblemDetail`), e.g. `detail: "Required parameter 'cprId' is not present."` |
| Missing or bad credentials | 401 | HTML page |
| Unknown URL / unsupported method | 404 / 405 | `application/problem+json` |
| Unexpected server error | 500 | `ErrorResponse` with code `internal_error` |

Rules for clients:

- **Branch on `code`, not on HTTP status.** A missing record is never 404 and missing rights are never 403. Both are 400, with codes such as `SPECIMEN_NOT_FOUND`, `VISIT_NOT_FOUND`, `CPR_M_NOT_FOUND` and `RBAC_ACCESS_DENIED`.
- One response can carry several errors: all validation errors found in one pass are returned together.
- Messages are rendered from the server's message catalogue. Show them to users if you like, but do not parse them. A few templates render with odd spacing, e.g. `CPE_NOT_FOUND` gives `Event  Baseline does not exist .`. Numeric IDs in messages are digit-grouped (`Specimen 999,999 does not exist.`), while IDs passed as text or lists are not (`Storage Container [999999] does not exist.`).
- Path-parameter type errors name the Java parameter, which can differ from the path template. `GET /collection-protocol-registrations/{id}` reports a non-numeric ID as `"cprId"`.

## PHI (protected health information)

Callers without PHI access still get the record, masked:

- Participant `firstName`, `middleName`, `lastName`, `emailAddress`, `phoneNumber`, `empi`, `uid` and each MRN are returned as `###`. `birthDate` and `deathDate` are omitted. `phiAccess` is `false`.
- A visit's `surgicalPathologyNumber` is returned as `###`.
- PHI custom fields are left out of `extensionDetail`.

## Trailing slash on create registration

Register with **`POST /collection-protocol-registrations/`**, with the trailing slash. The server maps this operation to `/` under `/collection-protocol-registrations` and does not treat the slash as optional. `POST /collection-protocol-registrations` without the slash returns 405.

## Typical workflow: register, visit, collect

1. **Find the collection protocol (CP).** `GET /collection-protocols?query=DEMO` returns the CPs you can read. `GET /collection-protocols/{id}` returns its settings. Check `ppidFmt` and `manualPpidEnabled`: they decide whether you must send a PPID (next step). Check `specimenCentric`: specimen-centric CPs have no registrations or visits.
2. **Avoid duplicate participants (optional).** `POST /participants/match` with the MRN (`pmis`), `empi`, `uid`, or `lastName` + `birthDate`. Each match says which criteria matched (`matchedAttrs`).
3. **Register.** `POST /collection-protocol-registrations/` with the CP (`cpId`, `cpTitle` or `cpShortTitle`), `registrationDate` and, if needed, `ppid`.
   - New participant: send `participant` without `id`.
   - Existing participant (from step 2): send `participant: {"id": ...}`.
4. **Create the visit and collect specimens in one call.** `POST /visits/collect` with `{visit: {cprId, eventId or eventLabel, visitDate}, specimens: [...]}`. Nest aliquots and derivatives in `children`. Specimens with a `reqId` fill the planned slots of the event.
   - Alternatively, create the visit with `POST /visits`, then each specimen with `POST /specimens`.
5. **Read back.**
   - `GET /visits?cprId=...` lists the participant's visits, plus anticipated visits for events not yet visited.
   - `GET /specimens?cprId=...` returns the participant's specimen tree.
   - `GET /specimens/{id}` returns one specimen.
6. **Maintain.**
   - `PUT /specimens/{id}`: partial edits such as quantity or storage location.
   - `PUT /specimens/{id}/status`: close (`Closed`), re-open (`Active`) or delete (`Disabled`).
   - `PUT /collection-protocol-registrations/{id}`: partial edits of the registration and its participant.

## Looking records up

| Record | By ID | Other keys |
|---|---|---|
| Registration | `cprId` | `ppid` + `cpId` / `cpTitle` / `cpShortTitle` (visit create; a lookup error reports the key as `CP:PPID`) |
| Visit's event | `eventId` | `eventLabel` + the CP |
| Specimen (list) | `id` | `label`, `barcode` (one value: substring, unless `exactMatch=true`; several values: exact) |
| Users inside bodies | `id` | `emailAddress` |
| Sites | – | name (`site`, `siteName`) |

## Lists and paging

- `GET /collection-protocols` pages with `startAt` (default 0) and `maxResults` (default 100).
- `GET /specimens` has no paging. With `cpId` it returns at most 100 primary specimens. With `id`, IDs you cannot read are silently left out.
- `GET /collection-protocol-registrations?id=...` fails as a whole if any ID is unknown or unreadable.
