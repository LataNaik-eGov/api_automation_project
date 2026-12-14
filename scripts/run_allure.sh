#!/usr/bin/env bash
# Run the API suite against the environment configured in .env and build an
# Allure report.
#
#   scripts/run_allure.sh                      # whole suite
#   scripts/run_allure.sh tests/test_facility_service.py -m positive
#   OPEN_REPORT=0 scripts/run_allure.sh        # build the report but don't open it
#
# Any arguments are passed straight to pytest (default: tests/).
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PYTHON="$ROOT/venv/bin/python"
[ -x "$PYTHON" ] || PYTHON="$(command -v python3)"

RESULTS_DIR="$ROOT/allure-results"
REPORT_DIR="$ROOT/allure-report"

if [ "$#" -eq 0 ]; then
  set -- tests/
fi

echo "Target: $(grep -E '^BASE_URL=' .env | cut -d= -f2-)  tenant: $(grep -E '^TENANTID=' .env | cut -d= -f2-)"

"$PYTHON" -m pytest "$@" -v --alluredir="$RESULTS_DIR" --clean-alluredir
PYTEST_EXIT=$?

if ! command -v allure >/dev/null 2>&1; then
  echo "Allure CLI not found. Install it (npm i -g allure-commandline) and run:"
  echo "  allure generate $RESULTS_DIR --clean -o $REPORT_DIR"
  exit "$PYTEST_EXIT"
fi

allure generate "$RESULTS_DIR" --clean -o "$REPORT_DIR"
echo "Allure report: $REPORT_DIR/index.html"

if [ "${OPEN_REPORT:-1}" = "1" ]; then
  # 'allure open' serves the report over HTTP; opening index.html from disk
  # shows a blank page because of browser file:// restrictions.
  allure open "$REPORT_DIR"
fi

exit "$PYTEST_EXIT"
