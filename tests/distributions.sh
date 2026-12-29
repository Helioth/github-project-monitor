#!/usr/bin/env bash
# Installs the program with install.sh in containers of other distributions, then runs the tests there.
# Needs Docker and Xvfb. Downloads several hundred MB; the images that were not there before are removed.
#   tests/distributions.sh [image…]
cd "$(dirname "$(readlink -f "$0")")/.." || exit 1
images=("$@")
((${#images[@]})) || images=(
    debian:12 debian:13 ubuntu:22.04 fedora:latest almalinux:9 opensuse/tumbleweed archlinux:latest alpine:latest
)
logs="$(mktemp -d)"
number=90 screens=()
trap 'kill "${screens[@]}"; rm -rf "$logs"' EXIT

# shellcheck disable=SC2016
STEPS='
set -e
command -v apt-get >/dev/null && apt-get update -qq
command -v pacman >/dev/null && pacman -Sy --noconfirm >/dev/null
mkdir /tmp/archive && cp -R /program/. /tmp/archive/ && rm -rf /tmp/archive/.git
if sh /tmp/archive/install.sh </dev/null; then echo "nothing was missing?"; exit 1; fi
sh /tmp/archive/install.sh --yes
entry=/root/.local/share/applications/io.github.helioth.GitHubProjectMonitor.desktop
program=/root/.local/share/github-project-monitor/program
python="$(sed -n "s/^Exec=\"\([^\"]*\)\".*/\1/p" $entry)"
test -f "$(sed -n s/^Icon=//p $entry)"
"$python" --version
"$python" $program/collector.py --version
"$python" $program/collector.py --status
if ! fc-list | grep -q .; then # an image without any font, unlike a desktop: boxes would be tested, not letters
    if command -v zypper >/dev/null; then zypper -n -q install dejavu-fonts
    elif command -v pacman >/dev/null; then pacman -S --noconfirm ttf-dejavu; fi
fi
echo "Font: $(fc-match sans-serif)"
cp -R /tmp/archive/tests $program/ && rm -rf /tmp/archive && cd $program/tests
export PATH=/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin NO_AT_BRIDGE=1
"$python" -m unittest test_history test_figures test_system test_environment test_exchange test_update test_opening test_github test_collect probe_window probe_again probe_theme probe_progress
sh $program/install.sh --uninstall
test ! -e $entry && test ! -e $program && echo INSTALLED, TESTED AND REMOVED
'
one() { # image, its index, its screen
    local image="$1" log="$logs/$2" known=0
    docker image inspect "$image" >/dev/null 2>&1 && known=1
    timeout 900 docker run --rm --network host -e DISPLAY=":$3" -e PYTHONDONTWRITEBYTECODE=1 \
        -v /tmp/.X11-unix:/tmp/.X11-unix -v "$PWD:/program:ro" "$image" sh -c "$STEPS" >"$log" 2>&1
    echo $? >"$log.status"
    ((known)) || docker image rm "$image" >/dev/null 2>&1
}
for index in "${!images[@]}"; do
    # a screen for each: a theme chosen on a screen changes all the programs on it
    while [[ -e /tmp/.X11-unix/X$number ]]; do ((number++)); done
    Xvfb ":$number" -screen 0 1366x900x24 -ac -nolisten tcp >/dev/null 2>&1 &
    screens+=($!)
    # Docker would make the folder of the screens itself, for the administrator only, if it came first
    while [[ ! -e /tmp/.X11-unix/X$number ]] && kill -0 $! 2>/dev/null; do sleep 0.1; done
    one "${images[index]}" "$index" "$number" &
    jobs+=($!)
    ((number++))
done
wait "${jobs[@]}"
failed=0
for index in "${!images[@]}"; do
    echo "== ${images[index]}"
    if [[ $(<"$logs/$index.status") == 0 ]]; then
        grep -h "^Python \|^Font: \|^Ran \|^OK\|REMOVED" "$logs/$index"
    else
        tail -n "${LINES_OF_A_FAILURE:-40}" "$logs/$index"
        failed=1
    fi
done
exit "$failed"
