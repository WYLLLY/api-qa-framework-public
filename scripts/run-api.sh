#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
project="apiqa-$(python3 -c 'from uuid import uuid4; print(uuid4().hex)')"
output="${APIQA_OUTPUT:-$PWD/artifacts/runs/$project}"
mkdir -p "$output"
output="$(cd -- "$output" && pwd)"
if [[ -e "$output/manifest.json" ]] || ! mkdir -m 700 -- "$output/.apiqa-run" 2>/dev/null; then
    printf 'Artifact directory already contains a run or is not writable: %s\n' "$output" >&2
    exit 2
fi
source_sha="$(git rev-parse HEAD 2>/dev/null || printf unavailable)"
source_dirty=unknown
if [[ "$source_sha" != unavailable ]]; then
    source_dirty=false
    if [[ -n "$(git status --porcelain --untracked-files=normal)" ]]; then source_dirty=true; fi
fi
export APIQA_DB_PASSWORD
APIQA_DB_PASSWORD="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"

compose() { docker compose --project-name "$project" "$@"; }
cleanup() {
    local status=$?
    trap - EXIT
    compose down --volumes --remove-orphans || {
        printf 'Cleanup failed for Compose project %s\n' "$project" >&2
        if (( status == 0 )); then status=1; fi
    }
    if docker image inspect "$project-runner:latest" >/dev/null 2>&1; then
        docker image rm "$project-runner:latest" || {
            printf 'Could not remove the runner image for %s\n' "$project" >&2
            if (( status == 0 )); then status=1; fi
        }
    fi
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
compose build runner
compose up --detach --wait --wait-timeout 35 db
if (( $# == 0 )); then set -- -q; fi
test_status=0
compose run --rm --no-deps -T --user "$(id -u):$(id -g)" \
    --volume "$output:/evidence" \
    -e APIQA_ARTIFACTS=/evidence -e COVERAGE_FILE=/evidence/.coverage \
    -e "APIQA_SOURCE_SHA=$source_sha" -e "APIQA_SOURCE_DIRTY=$source_dirty" \
    -e "APIQA_RUNNER_IMAGE=$project-runner:latest" -e APIQA_DB_IMAGE=postgres:17.11-alpine \
    -e "APIQA_HYPOTHESIS_PROFILE=${APIQA_HYPOTHESIS_PROFILE:-local}" \
    runner python -m scripts.run_tests "$@" || test_status=$?
report_status=0
if [[ -d "$output/allure-results" ]]; then
    bash scripts/report.sh "$output" || report_status=$?
elif (( test_status == 0 )); then
    printf 'The test run produced no Allure results.
' >&2
    report_status=2
fi
printf 'Run evidence: %s
' "$output"
if (( test_status != 0 )); then exit "$test_status"; fi
exit "$report_status"
