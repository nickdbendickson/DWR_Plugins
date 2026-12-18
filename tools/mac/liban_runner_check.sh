#!/bin/bash
# Runner + LiBan check on a Mac (Runner 3.180.0). Builds LiBan (ANUGA 4.2 with a Metal GPU back
# end) into the conda env liban_gpu with LiBan's own Mac script, then runs the Runner's ANUGA
# worker twice on the same small breach with a Boyd culvert (CPU ANUGA, then LiBan on Metal)
# and compares depth, speed, water surface, arrival time and volume. Writes only under
# ~/liban_phase4 and the conda env liban_gpu. Usage:
#   curl -fsSL https://raw.githubusercontent.com/nickdbendickson/dwr_plugins/<branch>/tools/mac/liban_runner_check.sh | bash
# DWR_BRANCH defaults to main (set it to test another branch). LIBAN_BRANCH picks the LiBan
# branch. NDBREACH_TEST_LIBAN_AREA is the triangle size (m2).
set -eo pipefail
DWR_BRANCH="${DWR_BRANCH:-main}"
LIBAN_BRANCH="${LIBAN_BRANCH:-claude/project-thread-swdkj2}"
BASE="$HOME/liban_phase4"
mkdir -p "$BASE"

echo "== Building LiBan ($LIBAN_BRANCH) into conda env liban_gpu"
curl -fsSL "https://raw.githubusercontent.com/nickdbendickson/LiBan/$LIBAN_BRANCH/tools/mac/liban_metal_gate.sh" \
  | LIBAN_BRANCH="$LIBAN_BRANCH" LIBAN_GATE=build bash

PY=""
for c in "$HOME/miniconda3/envs/liban_gpu/bin/python" "$HOME/miniforge3/envs/liban_gpu/bin/python" \
         "$HOME/anaconda3/envs/liban_gpu/bin/python" "/opt/homebrew/Caskroom/miniconda/base/envs/liban_gpu/bin/python"; do
  if [ -x "$c" ]; then PY="$c"; break; fi
done
[ -n "$PY" ] || { echo "conda env liban_gpu not found after the build"; exit 1; }

echo "== Runner $DWR_BRANCH"
rm -rf "$BASE/dwr_check"
git clone -q --depth 1 -b "$DWR_BRANCH" https://github.com/nickdbendickson/dwr_plugins "$BASE/dwr_check"
cd "$BASE/dwr_check"
echo "Runner at $(git rev-parse --short HEAD); ANUGA Python $PY"

PERF="$(sysctl -n hw.perflevel0.physicalcpu 2>/dev/null || echo 8)"
export NDBREACH_TEST_LIBAN_PYTHON="$PY"
export NDBREACH_TEST_LIBAN_AREA="${NDBREACH_TEST_LIBAN_AREA:-6}"
export NDBREACH_TEST_LIBAN_THREADS="${NDBREACH_TEST_LIBAN_THREADS:-$PERF}"
export PYTHONPATH="$BASE/dwr_check"
echo "Breach job: triangles of ${NDBREACH_TEST_LIBAN_AREA} m2, CPU ANUGA on ${NDBREACH_TEST_LIBAN_THREADS} threads"
"$PY" - <<'PYEOF'
import sys, traceback
from nd_breach_runner.tests import test_anuga_engine as M
from nd_breach_runner.tests.registry import TESTS, Skip
fails = 0
for fn in [f for f in TESTS if f.__module__ == M.__name__]:
    try:
        fn()
        print("ok    ", fn.__name__)
    except Skip as e:
        print("skip  ", fn.__name__, "({})".format(e))
    except Exception:
        fails += 1
        print("FAIL  ", fn.__name__)
        traceback.print_exc()
print("\nRUNNER + LIBAN CHECK: " + ("PASS" if not fails else "FAIL"))
sys.exit(1 if fails else 0)
PYEOF
