# Implementation plan

The Python 3.13 REST API QA framework uses
pytest, HTTPX, Hypothesis, OpenAPI 3.1, Allure and xdist. The reference API uses
FastAPI, SQLAlchemy, Alembic, PostgreSQL 17, PyJWT and Argon2. A local echo API
proves reuse. Documentation is English. No refresh tokens, external APIs, UI,
load testing, deployment, PyPI publication or automatic merge.

| Milestone | Behavior and acceptance |
| --- | --- |
| M0 | Skills, canonical contract, requirements and test matrix; static validation and independent review |
| M1 | Immutable config, HTTP client, bearer auth, assertions, safe diagnostics; behavior-first offline tests, no business imports |
| M2 | Protected owner CRUD over real TCP/PostgreSQL; migrations, uniqueness, cascade, rollback, persistence and scoped lifecycle |
| M3 | Project membership permissions, JWT claims and negative cases; matrix, Unicode, PATCH semantics and concurrent uniqueness |
| M4 | JSON/OpenAPI validators; local refs only, invalid responses rejected, live/canonical structural drift, operation coverage |
| M5 | Properties: roundtrip, invalid-input invariance, pagination, permissions and short model sequences; fresh state per example, replay |
| M6 | Worker/run DB/process/port separation; five serial/2/4-worker repetitions and simultaneous runs; second real TCP API |
| M7 | Allure/JUnit/coverage/CI; pytest failure phases, secret canaries in raw artifacts, core branch coverage >=90% |
| M8 | Verified clean-checkout demos, English docs and independent final acceptance review |

For every technical milestone: tests before behavior, focused behavioral Red,
minimal Green, refactor, complete current regression and quality checks. Missing
imports or infrastructure do not establish a behavioral Red. Record the actual
commands, outcomes and independent review findings. Address confirmed findings
before closing a milestone. Follow SOLID through composition, existing
library interfaces and clear module responsibilities; avoid speculative ABCs.

## Reference service rules

UUID identifiers and UTC timestamps. Users are seeded synthetic fixtures. Roles
belong to projects: owner manages project/members/tasks, editor reads/writes tasks,
viewer reads, outsider sees404. Anyone authenticated may create an owned project.
Owner is immutable. Owner may add/update editor/viewer only. Unknown target or
absent membership returns404. Same-project forbidden action403, invalid identity401.
Membership changes apply immediately; JWT contains no project role.

Project name1..80 nonblank, exact case-sensitive uniqueness per owner. Task
title1..120 nonblank, nullable description<=2000, strict integer priority1..5.
Preserve text; reject NUL and isolated Unicode surrogates before PostgreSQL.
Creation always starts todo and rejects input status/server fields. PATCH is
nonempty; absent means unchanged, only description accepts null. Forward status
steps todo -> in_progress -> done, or same status; otherwise409. Delete204 with
empty body; repeated delete404. Project deletion cascades. Pagination limit1..100
(default20), offset0..10000, order(created_at,id), task status filter.

JWT HS256 allowlist, required iss/aud/sub/iat/nbf/exp, 300s TTL, Argon2. No refresh
or revocation. Problem Details:400 malformed JSON/UTF8,401 auth,403 permission,
404 absent/invisible,409 conflict,415 media,422 invalid values,503 readiness.
For structurally valid input: identity -> visibility -> permission -> business.
Parsing can precede authentication. Never reflect raw validation inputs.

## Execution and evidence

Client has no retries, automatic refresh, raise_for_status or mandatory request
validation. Timeouts connect2/read5/write5/pool2. CLI > environment > defaults.
Canonical contract is independent of demo model imports; compare live document
structurally, ignoring dynamic servers only. Resolve local refs only.

Compose provides ephemeral DB and runner. Each run/worker has its own migrated DB
and real API process using a reserved socket. App role has no database creation
rights. Cleanup validates names and run ownership. Reset before/after scenarios;
do not pretend rollback around HTTP undoes other connections. Hard kills require
outer scoped cleanup. Hypothesis uses a fresh context per example/shrink, profiles
local25/ci50/extended200, sequences<=10, saved counterexamples and replay metadata.

The isolation review covers serial, 2-worker and 4-worker runs with no reruns
or worker restarts. Reports redact credential canaries and hide unknown bodies;
attachments are capped at 64 KiB. CI has a 20-minute API budget, seven-day
artifact retention, SHA-pinned actions and read-only GitHub permissions.
