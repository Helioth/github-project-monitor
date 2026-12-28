#!/bin/sh
# Installs GitHub Project Monitor for the current user, on any Linux distribution:
#   - installs the missing packages, after asking, with the package manager of the distribution;
#   - adds the program, with its icon, to the application menu.
#
#   ./install.sh               run it again at any time, for example after moving the folder
#   ./install.sh --yes         does not ask before installing packages
#   ./install.sh --uninstall   removes the program from the menu and stops the daily collection;
#                              the history and the settings are kept
#
# From a clone, the program stays where it is. From an archive, or if this file was downloaded alone,
# it is first put in ~/.local/share/github-project-monitor/program.
set -eu

REPOSITORY="https://github.com/Helioth/github-project-monitor.git"
ID="io.github.helioth.GitHubProjectMonitor"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
ENTRY="$DATA/applications/$ID.desktop"
OLD_ENTRY="$DATA/applications/github-project-monitor.desktop" # of version 2.0
COPY="$DATA/github-project-monitor/program"
HERE="$(dirname "$(readlink -f "$0")")"

say() { printf '%s\n' "$*"; }
fail() { say "$*" >&2; exit 1; }
have() { command -v "$1" >/dev/null 2>&1; }

refresh_menu() {
    if have update-desktop-database; then
        update-desktop-database "$DATA/applications" 2>/dev/null || true
    fi
}

yes=0
uninstall=0
for argument in "$@"; do
    case "$argument" in
        -y | --yes) yes=1 ;;
        --uninstall) uninstall=1 ;;
        -h | --help) sed -n '2,13s/^# \{0,1\}//p' "$0"; exit 0 ;;
        *) fail "Unknown option: $argument (see --help)" ;;
    esac
done
if [ "$(id -u)" = 0 ] && [ -n "${SUDO_USER:-}" ]; then
    fail "Run this script without sudo: the program is installed for your own account."
fi

# ---------------------------------------------------------------- packages

# Python 3.9 or later that can open a window and draw in it
CHECK='
import sys
assert sys.version_info >= (3, 9)
import cairo, gi
gi.require_version("Gtk", "3.0")
gi.require_foreign("cairo")
from gi.repository import Gtk
'

find_python() {
    # That of the distribution first: another one (pyenv, conda…) seldom has GTK
    for python in /usr/bin/python3 /usr/bin/python3.[0-9]* "$(command -v python3 || true)"; do
        if [ -x "$python" ] && "$python" -c "$CHECK" 2>/dev/null; then
            say "$python"
            return
        fi
    done
}

# Sets “manager”, the command that installs packages, “packages”, and “extras”: GitHub CLI, which is
# the easiest way to sign in, and what gives access to the keyring of the desktop
find_packages() {
    manager=""
    packages=""
    extras=""
    if [ -e /run/ostree-booted ] || [ -e /etc/NIXOS ]; then
        return # packages are not installed one by one on these systems
    elif have apt-get; then # Debian, Ubuntu, Linux Mint, Pop!_OS, Raspberry Pi OS…
        manager="apt-get install -y"
        packages="python3 python3-gi python3-gi-cairo gir1.2-gtk-3.0 librsvg2-common ca-certificates"
        extras="gh gir1.2-secret-1"
    elif have dnf; then # Fedora, RHEL, AlmaLinux, Rocky Linux…
        manager="dnf install -y"
        packages="python3 python3-gobject python3-cairo gtk3 librsvg2"
        extras="gh libsecret"
    elif have zypper; then # openSUSE
        manager="zypper --non-interactive install"
        packages="python3 python3-gobject python3-gobject-Gdk python3-gobject-cairo typelib-1_0-Gtk-3_0 gdk-pixbuf-loader-rsvg"
        extras="gh typelib-1_0-Secret-1"
    elif have pacman; then # Arch Linux, Manjaro, EndeavourOS…
        manager="pacman -S --needed --noconfirm"
        packages="python python-gobject python-cairo gtk3 librsvg"
        extras="github-cli libsecret"
    elif have apk; then # Alpine Linux, postmarketOS
        manager="apk add"
        packages="python3 py3-gobject3 py3-cairo gtk+3.0 librsvg font-dejavu adwaita-icon-theme"
        extras="github-cli libsecret"
    elif have xbps-install; then # Void Linux
        manager="xbps-install -y"
        packages="python3 python3-gobject python3-cairo gtk+3 librsvg dejavu-fonts-ttf adwaita-icon-theme"
        extras="github-cli libsecret"
    fi
    if [ -n "$packages" ] && ! have git; then
        packages="$packages git" # to get the program and its updates, and for your local clones
    fi
}

# Runs a command as the administrator
as_root() {
    if [ "$(id -u)" = 0 ]; then
        "$@"
    elif have sudo; then
        sudo "$@"
    elif have doas; then
        doas "$@"
    elif have pkexec; then
        pkexec "$@"
    else
        fail "Run this command as root, then run this script again: $*"
    fi
}

# Asks whether to run the command that was just shown. Nobody to answer: no
agree() {
    [ "$yes" = 0 ] || return 0
    [ -t 0 ] || return 1
    printf 'Run it now? [Y/n] '
    read -r answer
    case "$answer" in
        "" | [Yy]*) return 0 ;;
        *) return 1 ;;
    esac
}

PYTHON="$(find_python)"

if [ "$uninstall" = 1 ]; then
    if [ -n "$PYTHON" ] && [ -f "$HERE/collector.py" ]; then
        "$PYTHON" "$HERE/collector.py" --daily off || true
    fi
    rm -f "$ENTRY"
    refresh_menu
    say "The program is no longer in the menu."
    if [ -f "$COPY/github_project_monitor.py" ]; then
        rm -rf "$COPY"
        say "Removed: $COPY"
    fi
    say "Your history and your settings are kept in $DATA/github-project-monitor and ${XDG_CONFIG_HOME:-$HOME/.config}/github-project-monitor."
    exit 0
fi

find_packages
if [ -z "$PYTHON" ] || { [ ! -f "$HERE/github_project_monitor.py" ] && ! have git; }; then
    if [ -z "$packages" ]; then
        fail "Some of these are missing: Python 3.9 or later, PyGObject, pycairo, GTK 3 with its introspection
files, librsvg and Git. Install them with the tools of your distribution, then run this script again."
    fi
    say "Some packages are missing. This command installs them:" "" >&2
    say "  $manager $packages" >&2
    agree || fail "Nothing was installed. Run it as root, then run this script again."
    # shellcheck disable=SC2086  # one word for each package
    as_root $manager $packages || fail "The packages could not be installed."
    PYTHON="$(find_python)"
    [ -n "$PYTHON" ] || fail "The packages are installed, but Python still cannot open a window with GTK 3."
fi
if ! have gh && [ -n "$extras" ]; then
    say "GitHub CLI (gh) is the easiest way to sign in to GitHub. This command installs it:"
    say "  $manager $extras"
    if agree; then
        # shellcheck disable=SC2086
        if ! as_root $manager $extras; then
            say "It could not be installed: see https://cli.github.com, or sign in with a token."
            as_root $manager ${extras#* } || true # the rest, which keeps a token in the keyring
        fi
    else
        say "Without it, you can sign in with a token in the preferences."
    fi
fi

# ---------------------------------------------------------------- program

if [ ! -f "$HERE/github_project_monitor.py" ]; then
    if [ -d "$COPY/.git" ]; then
        say "The program is already in $COPY. Its updates are in its menu, under About."
    else
        [ ! -e "$COPY" ] || fail "$COPY already exists. Run “$0 --uninstall” first."
        mkdir -p "$(dirname "$COPY")"
        git clone --quiet "$REPOSITORY" "$COPY" || fail "The program could not be downloaded from $REPOSITORY"
    fi
    HERE="$COPY"
elif [ ! -e "$HERE/.git" ] && [ "$HERE" != "$COPY" ]; then
    # An archive: the folder where it was opened may well be deleted later
    rm -rf "$COPY.new"
    mkdir -p "$COPY.new"
    for item in gpm collector.py github_project_monitor.py assets docs install.sh CHANGELOG.md README.md LICENSE data; do
        [ ! -e "$HERE/$item" ] || cp -R "$HERE/$item" "$COPY.new/"
    done
    rm -rf "$COPY"
    mv "$COPY.new" "$COPY"
    HERE="$COPY"
fi

# ---------------------------------------------------------------- menu

case "$HERE$PYTHON" in
    *[\"\\\`\$%]*) fail "Menus do not accept the characters \" \\ \` \$ % in the name of a folder: $HERE" ;;
esac
mkdir -p "$DATA/applications"
cat > "$ENTRY" <<EOT
[Desktop Entry]
Version=1.0
Type=Application
Name=GitHub Project Monitor
GenericName=Statistics of GitHub repositories
Comment=See what needs your attention on GitHub and how your projects evolve
Exec="$PYTHON" "$HERE/github_project_monitor.py"
Icon=$HERE/assets/github-project-monitor.svg
Terminal=false
Categories=Development;
StartupNotify=true
StartupWMClass=$ID
Keywords=GitHub;Repositories;Traffic;Statistics;Issues;Stars;
EOT
chmod 0644 "$ENTRY"
if have desktop-file-validate; then
    desktop-file-validate "$ENTRY"
fi
if [ -f "$OLD_ENTRY" ] && grep -q "github_project_monitor.py" "$OLD_ENTRY"; then
    rm -f "$OLD_ENTRY"
fi
refresh_menu
# A daily collection that already exists must follow the program
"$PYTHON" "$HERE/collector.py" --renew-daily || say "The daily collection could not be renewed: see Preferences › Collection."
say "GitHub Project Monitor is installed: look for it in your menu, among the development tools."
say "It can also be started with: $PYTHON \"$HERE/github_project_monitor.py\""
