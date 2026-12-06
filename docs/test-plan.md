# Acceptance and test matrix

| Requirement | Suite | Principal scenarios |
| --- | --- | --- |
| CORE-01 Config/client | framework | precedence, invalid URL/timeouts, payload unchanged, 4xx/5xx, timeout, closure |
| CORE-02 Safe diagnostics | framework | nested secrets, unknown bodies, query/header secrets, failing pytest artifacts |
| API-01 Identity | unit + functional | login, claims, expiry boundary, unknown user, token alteration |
| API-02 Projects | functional | owner CRUD, unique names, exact text, list visibility, cascade, repeat delete |
| API-03 Tasks | functional | CRUD, defaults, transitions, PATCH absent/null, filters/pagination |
| API-04 Permissions | functional | owner/editor/viewer/outsider across every action, cross-project and direct task routes |
| API-05 Validation | functional | status400/415/422, unknown/reserved keys, boundaries +/-1, Unicode/NUL, no write on failure |
| DB-01 Persistence | integration | clean migration, restart persistence, constraints, rollback, privileges |
| DB-02 Concurrency | integration | duplicate simultaneous creates; no partial owner/membership state |
| CONTRACT-01 OpenAPI | contract + framework | valid document, local refs, invalid payload/media/status,204, drift, every operation |
| PROP-01 Properties | property | roundtrip, invalid invariance, pagination, permissions, model sequences, example reset/replay |
| ISO-01 Isolation | integration + scripts | serial/2/4 workers, repeated and simultaneous runs, process failure and cleanup |
| PORT-01 Reuse | portability | echo/ping over TCP, same generic client and validators, no demo imports |
| REPORT-01 Evidence | framework + scripts | setup/call/teardown failure, canary scan, nonzero exits, artifacts/metadata |

Function-scoped scenario fixtures are explicit, not autouse. Hypothesis receives
a session-scoped factory and enters fresh_scenario inside each example. SQL
assertions are limited to integration/support; functional observations use HTTP.
There are no test reruns. Infrastructure absence fails selected integration tests;
it never silently skips them. Stable unit tests do not require Docker.
