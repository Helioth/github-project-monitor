#!/usr/bin/env bash
# Runs all the tests, side by side. The window tests need xvfb-run and dbus-run-session.
# Nothing here touches your own settings, your history, your desktop or GitHub.
cd "$(dirname "$(readlink -f "$0")")/tests" || exit 1
export PYTHONDONTWRITEBYTECODE=1 PYTHONWARNINGS=error::DeprecationWarning NO_AT_BRIDGE=1
logs="$(mktemp -d)"
trap 'rm -rf "$logs"' EXIT

run() { # name, command…
    local name="$1"
    shift
    "$@" >"$logs/$name" 2>&1 &
    jobs+=($!)
}

for file in test_*.py; do
    run "${file%.py}" python3 -m unittest "${file%.py}"
done
if command -v xvfb-run >/dev/null 2>&1 && command -v dbus-run-session >/dev/null 2>&1; then
    for file in probe_*.py; do
        run "${file%.py}" xvfb-run -a -s "-screen 0 1366x900x24" \
            dbus-run-session --config-file=bus.conf -- env G_DEBUG=fatal-criticals python3 -m unittest "${file%.py}"
    done
else
    echo "xvfb-run or dbus-run-session is missing: the window is NOT tested"
fi

failed=0
for job in "${jobs[@]}"; do wait "$job" || failed=1; done
for log in "$logs"/*; do
    echo "== $(basename "$log")"
    if tail -n 1 "$log" | grep -q '^OK'; then tail -n 3 "$log" | grep .; else cat "$log"; fi
done
if ((failed)); then echo "FAILED"; else echo "All the tests passed"; fi
exit "$failed"
