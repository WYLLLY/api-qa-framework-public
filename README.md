# API QA Framework

A reusable Python 3.13 REST API test framework. Its reference suite drives a
FastAPI task service over real HTTP and PostgreSQL. A second echo service
demonstrates that the same client and contract checks work without importing
the task application's code or data model.

## Reproduce the local demo

Requirements: a running Docker engine, Docker Compose v2 and host Python 3.
Use a clean checkout. Use a fresh artifact directory for every run:

```sh
output=$(mktemp -d "$HOME/apiqa-report.XXXXXX")
APIQA_OUTPUT="$output" bash scripts/run-api.sh -q \
  --cov=apiqa --cov-branch --cov-report=json:/evidence/coverage.json
python3 scripts/check_coverage.py "$output/coverage.json"
test -s "$output/junit.xml"
test -s "$output/allure-html/index.html"
```

Open `allure-html/index.html` through a local static server rooted at the report
directory. To keep it on this machine, bind the server to loopback:

```sh
python3 -m http.server 8765 --bind 127.0.0.1 --directory "$output/allure-html"
```

Visit `http://127.0.0.1:8765` and stop the server with Ctrl+C. The run writes
JUnit, a run manifest, coverage JSON and an Allure report. CI enforces at least
90% core branch coverage. Generated artifacts are not committed.

To run just the secondary service portability demo, without changing the
client or OpenAPI assertion API:

```sh
output=$(mktemp -d "$HOME/apiqa-echo.XXXXXX")
APIQA_OUTPUT="$output" bash scripts/run-api.sh -q tests/portability
```

The wrapper uses a unique Compose project and a private network. The reference
database and APIs publish no ports to the host. It normally cleans up its own
containers, network and disposable PostgreSQL state on exit. An interrupted or
hard-killed run may need scoped cleanup; identify that run first and never run a
global Docker prune. Tests only target the included local synthetic services.

## Architecture and coverage

```mermaid
flowchart LR
  P[pytest + Hypothesis + xdist] --> C[apiqa client and contract assertions]
  C -->|real loopback TCP in runner| T[FastAPI task service]
  C -->|real loopback TCP in runner| E[Echo portability service]
  T -->|isolated worker database| D[(PostgreSQL 17)]
  P --> R[JUnit, Allure and branch coverage]
```

| Suite | What it establishes |
| --- | --- |
| Framework | Configuration, HTTP/auth behavior, OpenAPI validation, diagnostics and reporting without the reference database |
| HTTP acceptance | Project membership, permissions, task state transitions, pagination and response contracts through real HTTP |
| Database integration | Migrations, rollback, persistence, uniqueness, concurrency and cascade on PostgreSQL |
| Property testing | Reproducible state transitions and invariants under generated synthetic inputs |
| Portability | The reusable client and contract validators exercised against a separate echo API |

For framework-only work install Python 3.13 and uv, then run
`uv sync --locked` and `uv run pytest -q tests/framework`. For parallel review,
run the full Compose command with `-n 2` and a fresh output directory. Reports
are diagnostic evidence, not proof of production performance or security.
Redaction is tested with registered canaries; do not put real credentials or
customer data in this lab.

## Engineering and verification

- [Implementation plan](docs/implementation-plan.md)
- [Acceptance and test matrix](docs/test-plan.md)

The project was built test-first in milestones, with independent review before
closing each milestone. The full synthetic reference baseline recorded **135
passing tests** and **96.38% branch coverage** for the reusable core (133 of
138 branches). These figures describe a verified run of the same executable
source; use this repository's CI run and its JUnit/Allure artifacts to verify
the published revision. The results are not a production or security claim.

This source snapshot does not contain private development history, credentials
or raw QA reports. The CI workflow builds new reports from synthetic fixtures.

The API QA client requires HTTPS for non-loopback origins. Plain HTTP is
reserved for local fixtures (localhost or a literal loopback address).

### Diagnostic privacy and response limits

HTTP evidence omits the request path because application routes can carry opaque
credentials. The client still sends the original path. The default 64 KiB reporting
limit applies after a response is read. Set `ApiClient(settings, max_response_bytes=N)`
to cap a streamed response body at the transport boundary. This mode requests identity
encoding and closes responses that are compressed or exceed the cap.
