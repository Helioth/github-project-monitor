#!/usr/bin/env bash
# Runs all the tests, a class at a time and several side by side. The window tests need xvfb-run and dbus-run-session.
# Nothing here touches your own settings, your history, your desktop or GitHub.
#   ./run_tests.sh [word…]       only the classes whose name holds one of these words
#   JOBS=2 ./run_tests.sh        how many at once, instead of three processors out of four
#   WM=openbox ./run_tests.sh EachWindow     the places of the windows, with a real window manager
cd "$(dirname "$(readlink -f "$0")")/tests" || exit 1
# In memory, where files cost less than on the disk, if programs can be started there: the tests invent some
for place in /dev/shm "${TMPDIR:-/tmp}"; do
    logs="$(mktemp -d -p "$place")" && printf '#!/bin/sh\n' >"$logs/try" && chmod +x "$logs/try" && "$logs/try" && break
    rm -rf "$logs"
done 2>/dev/null
[[ -d $logs ]] || { echo "No program can be started in ${TMPDIR:-/tmp}: give another folder in TMPDIR"; exit 1; }
export TMPDIR="$logs" PYTHONPYCACHEPREFIX="$logs/bytecode" NO_AT_BRIDGE=1
export PYTHONWARNINGS=default::DeprecationWarning # asks helpers.py for more: in the program, it is then an error
export MESA_SHADER_CACHE_DISABLE=true # written by the invisible screen while the folder is removed at the end
trap 'rm -rf "$logs"' EXIT
# Each test has a home of its own (helpers.py). This one is for a test that would forget it: without it, the
# daily collection of the person who runs the tests could be changed.
mkdir -m 700 "$logs/home" "$logs/home/run" "$logs/home/state"
export HOME="$logs/home" XDG_DATA_HOME="$logs/home/data" XDG_CONFIG_HOME="$logs/home/config"
export XDG_STATE_HOME="$logs/home/state" XDG_CACHE_HOME="$logs/home/cache" XDG_RUNTIME_DIR="$logs/home/run"
export DBUS_SESSION_BUS_ADDRESS="unix:path=$logs/home/no-bus" PATH="$PWD/fakes:$PATH"
unset GH_TOKEN GITHUB_TOKEN GH_CONFIG_DIR SESSION_MANAGER # a window manager would join the session of the desktop

classes() { # as file.Class, those that take the longest first
    for file in test_install.py probe_*.py test_[!i]*.py; do
        sed -n "s/^class \([A-Z][A-Za-z0-9]*\)(.*/${file%.py}.\1/p" "$file"
    done
}

one() { # file.Class
    local display=()
    # Each one looks for a free screen from another number on: at the same moment, two of them could take the same one
    [[ $1 == probe_* ]] && display=(xvfb-run -n $((200 + RANDOM % 9000)) -a -s "-screen 0 1366x900x24"
        dbus-run-session --config-file=bus.conf -- env BUS_OF_THE_TESTS=yes G_DEBUG=fatal-criticals)
    [[ $1 == probe_* && -n $WM ]] && display+=(bash -c 'env -u G_DEBUG $WM >/dev/null 2>&1 & sleep 1; "$@"' with)
    "${display[@]}" python3 -m unittest "$1" >"$logs/$1" 2>&1
    if grep -q '^Ran 0 tests' "$logs/$1"; then # a class that only helps the others
        return
    elif tail -n 1 "$logs/$1" | grep -q '^OK'; then
        echo "$1: $(grep '^Ran ' "$logs/$1")"
    else
        echo "== $1"
        cat "$logs/$1"
        touch "$logs/failed"
    fi
}

mapfile -t chosen < <(classes | grep -F "$(printf '%s\n' "${@:-.}")")
if ! command -v xvfb-run >/dev/null 2>&1 || ! command -v dbus-run-session >/dev/null 2>&1; then
    echo "xvfb-run or dbus-run-session is missing: the window is NOT tested"
    mapfile -t chosen < <(printf '%s\n' "${chosen[@]}" | grep -v '^probe_')
fi
jobs="${JOBS:-$((($(nproc) * 3 + 3) / 4))}"
for class in "${chosen[@]}"; do
    while (($(jobs -rp | wc -l) >= jobs)); do wait -n; done
    one "$class" &
done
wait
if [[ -e $logs/failed || ${#chosen[@]} == 0 ]]; then echo "FAILED"; exit 1; fi
echo "All the tests passed"
