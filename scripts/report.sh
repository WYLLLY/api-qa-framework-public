#!/usr/bin/env bash
set -euo pipefail

root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
output="$(cd -- "${1:?pass a run artifact directory}" && pwd)"
if ! compgen -G "$output/allure-results/*-result.json" >/dev/null; then
    printf 'No Allure result files in %s\n' "$output" >&2
    exit 2
fi
docker build -f "$root/docker/report.Dockerfile" -t apiqa-report:2.46.1 "$root/docker"
docker run --rm --network none --user "$(id -u):$(id -g)" \
    -e JAVA_TOOL_OPTIONS=-Duser.home=/tmp --volume "$output:/evidence" \
    apiqa-report:2.46.1 generate /evidence/allure-results -o /evidence/allure-html --clean
test -s "$output/allure-html/index.html"
