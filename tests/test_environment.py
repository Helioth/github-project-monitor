"""The daily collection does not have the environment of the window: it finds the same folders and the same sign-in."""

import contextlib
import io
import itertools
import os
import re
import shlex
import socket
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from fake_github import FakeGitHub
from helpers import FAKES, ROOT, TestCase

from gpm import command, config, environment, notify, opening, schedule, signin
from gpm.store import stamp, utc_now

HARD = 'it\'s 100% "mine" $HOME \\ é'  # the name of a folder
# What a program that is started by cron would find on this computer is that of the tests. It is read before the program
ELSEWHERE = """
import os, sys
sys.path.insert(0, {root!r})
from pathlib import Path
from gpm import config, environment, signin
environment.RUNTIME, environment.PROCESSES = Path({folder!r}) / "sessions", Path({folder!r}) / "processes"
config.OLD_HISTORY = Path({folder!r}) / "none"
def keyring():
    file = Path(os.environ.get(environment.BUS, "").replace("unix:path=", "") + ".pasted")
    return file.read_text() if file.is_file() else None
signin.from_keyring, signin.keyring_can_be_read = keyring, lambda: os.environ[environment.BUS] != environment.NO_BUS
"""


def as_cron(line):
    """The command that cron gives to the shell: it ends at the first %, except if this one is written \\%."""
    return re.split(r"(?<!\\)%", line)[0].replace("\\%", "%")


def as_systemd(unit):
    """The words of the command that systemd starts."""
    command = re.search("^ExecStart=(.*)$", unit, re.M)[1].replace("%%", "%").replace("$$", "$")
    return [re.sub(r"\\(.)", r"\1", word) for word in re.findall(r'"((?:[^"\\]|\\.)*)"', command)]


class Around(TestCase):
    """A computer with one user, whose session may be open: its bus is a real socket."""

    def setUp(self):
        super().setUp()
        self.runtime = self.folder / "sessions" / str(os.getuid())
        self.processes = self.folder / "processes"
        self.runtime.mkdir(parents=True)
        self.processes.mkdir()
        self.replace(environment, "RUNTIME", self.runtime.parent)
        self.replace(environment, "PROCESSES", self.processes)
        self.replace(schedule, "_cron_is_running", lambda: True)
        for name in (*environment.FOLDERS, "XDG_RUNTIME_DIR", environment.BUS, "DISPLAY"):
            os.environ.pop(name, None)
        os.environ.update(HOME=str(self.folder), FAKE_CRONTAB=str(self.folder / "crontab"))
        os.environ.update(XDG_STATE_HOME=str(self.folder / "state"))

    def listen(self, address):
        """A bus where someone answers."""
        bus = socket.socket(socket.AF_UNIX)
        self.addCleanup(bus.close)
        bus.bind(address)
        bus.listen()

    def process(self, number, **given):
        (self.processes / str(number)).mkdir()
        text = "\0".join(f"{name}={value}" for name, value in given.items())
        (self.processes / str(number) / "environ").write_text(f"{text}\0")

    def in_cron(self):
        os.environ["FAKE_SYSTEMD"] = "no"
        return self.folder / "crontab"


class Session(Around):
    """What cron does not give."""

    def prepared(self):
        environment.prepare()
        return os.environ.get("XDG_RUNTIME_DIR"), os.environ.get(environment.BUS)

    def test_the_bus_at_its_usual_place(self):
        self.listen(str(self.runtime / "bus"))
        self.assertEqual(self.prepared(), (str(self.runtime), f"unix:path={self.runtime}/bus"))

    def test_what_is_given_is_not_changed(self):
        self.listen(str(self.runtime / "bus"))
        os.environ.update({"XDG_RUNTIME_DIR": "/mine", environment.BUS: "unix:path=/mine/bus"})
        self.assertEqual(self.prepared(), ("/mine", "unix:path=/mine/bus"))

    def test_the_bus_of_a_session_without_systemd(self):
        """Its address is only known by the programs of the session. That of a former session does not answer."""
        alive = f"\0gpm-test-{os.getpid()}"
        self.listen(alive)
        address = f"unix:abstract={alive[1:]},guid=1234"
        for number, bus in enumerate(["unix:path=/tmp/closed"] * 3 + [address] * 2 + ["tcp:host=localhost"]):
            self.process(number + 10, HOME="/home/ann", DBUS_SESSION_BUS_ADDRESS=bus)
        self.process(9, HOME="/home/ann")
        self.assertEqual(self.prepared()[1], address)

    def test_the_bus_of_someone_else(self):  # N3
        """The address of a session that has ended is free: who takes it would read the notifications."""
        for kind, place in (("path", str(self.runtime / "bus")), ("abstract", f"gpm-test-theirs-{os.getpid()}")):
            self.listen(place if kind == "path" else f"\0{place}")
            self.assertTrue(environment._answers(f"unix:{kind}={place}"))
            with mock.patch.object(os, "getuid", return_value=os.getuid() + 1):
                self.assertFalse(environment._answers(f"unix:{kind}={place}"))

    def test_no_session(self):
        """GitHub CLI must not start a bus: nobody would stop it."""
        self.runtime.rmdir()
        self.assertEqual(self.prepared(), (None, environment.NO_BUS))
        del os.environ[environment.BUS]
        os.environ["DISPLAY"] = ":0"
        self.assertEqual(self.prepared(), (None, None))


class Folders(Around):
    def moved(self):
        """The variables of someone who put everything elsewhere."""
        places = {name: str(self.folder / HARD / name) for name in environment.FOLDERS if name != "HOME"}
        os.environ.update(places)
        return places

    def daily(self):
        """The variables that the daily collection has, read as systemd or cron and a shell do."""
        table = self.folder / "crontab"
        if os.environ.get("FAKE_SYSTEMD") == "no":
            line = next(line for line in table.read_text().splitlines() if schedule.MARK in line).split(" ", 5)[5]
            read = as_cron(line), line  # that of BusyBox leaves it to the shell
            program = shlex.quote(sys.executable)  # which is never started here: it would find the real home
            shells, *shown = [
                set(subprocess.run(["sh", "-c", one], capture_output=True, env={}).stdout.splitlines())
                for one in ("env", *(one[: one.index(program)] or "env" for one in read))
            ]
            self.assertEqual(*shown)
            return dict(os.fsdecode(one).split("=", 1) for one in shown[0] - shells)
        words = as_systemd((schedule._units() / f"{schedule.UNIT}.service").read_text())
        return dict(word.split("=", 1) for word in words[1:-3])

    def test_those_that_were_moved_are_written(self):
        for systemd in ("yes", "no"):
            with self.subTest(systemd), mock.patch.dict(os.environ, {"FAKE_SYSTEMD": systemd, "GH_TOKEN": "ghp_mine"}):
                schedule.enable("07:30")
                self.assertLessEqual({"XDG_STATE_HOME"}, set(self.daily()))
                self.assertNotIn("XDG_DATA_HOME", self.daily())
                places = self.moved()
                schedule.enable("07:30")
                state, daily = schedule.state(), self.daily()
                self.assertLessEqual(places.items(), daily.items())
                with mock.patch.dict(os.environ, FAKE_MANAGER="\n".join(f"{k}={v}" for k, v in places.items())):
                    schedule.enable("07:30")  # systemd has them for now, from this session
                    self.assertEqual(self.daily(), daily)
                self.assertEqual(daily, state.written)
                self.assertEqual((state.time, state.broken, state.elsewhere), ("07:30", False, ""))
                files = [self.folder / "crontab", *self.folder.rglob("*.service")]
                self.assertFalse(any("ghp_mine" in file.read_text() for file in files if file.exists()))

    def test_a_home_that_is_not_that_of_the_account(self):
        with mock.patch.object(environment, "_home", lambda: str(self.folder)):
            self.assertNotIn("HOME", environment.moved({}))
        self.assertEqual(environment.moved({})["HOME"], str(self.folder))
        self.assertEqual(environment.different({}), ["HOME", "XDG_STATE_HOME"])

    def test_values_that_are_not_folders(self):
        for value in ("", "data", "~/data"):
            os.environ["XDG_DATA_HOME"] = value
            self.assertNotIn("XDG_DATA_HOME", environment.moved({}))
            self.assertEqual(config.data_folder(), self.folder / ".local/share/github-project-monitor")
        os.environ["XDG_DATA_HOME"] = "/a\nb"
        with self.assertRaises(schedule.Impossible):
            schedule.enable()

    def test_github_cli_that_a_timer_would_not_find(self):
        self.replace(environment, "PLACES", ("/nowhere",))
        self.assertEqual(environment.moved({})["PATH"], f"{FAKES}:/nowhere")
        self.replace(environment, "PLACES", (str(FAKES),))
        self.assertNotIn("PATH", environment.moved({}))

    def test_a_change_is_noticed(self):
        """Never a second history that grows in silence."""
        self.replace(environment, "_home", lambda: str(self.folder))
        for systemd in ("yes", "no"):
            with self.subTest(systemd), mock.patch.dict(os.environ, {"FAKE_SYSTEMD": systemd}):
                schedule.enable("07:30")
                self.assertEqual(schedule.state().elsewhere, "")
                os.environ["XDG_CACHE_HOME"] = "/cache"  # nothing is lost with it
                self.assertEqual(schedule.state().elsewhere, "")
                os.environ["XDG_DATA_HOME"] = str(self.folder / ".local/share/")
                self.assertEqual(schedule.state().elsewhere, "", "it is the usual one")
                os.environ["XDG_DATA_HOME"] = str(self.folder / "mine")
                self.assertEqual(
                    schedule.state().elsewhere,
                    "The daily collection uses other folders (XDG_DATA_HOME): its history is in"
                    " ~/.local/share/github-project-monitor.",
                )
                with contextlib.redirect_stdout(io.StringIO()) as said:
                    command.main(["--status"])
                self.assertIn(schedule.state().elsewhere, said.getvalue())
                schedule.renew(time="09:00")
                self.assertEqual((schedule.state().time, schedule.state().elsewhere), ("07:30", ""))
                os.environ["GH_CONFIG_DIR"] = "/gh"
                self.assertEqual(
                    schedule.state().elsewhere,
                    "The daily collection uses other folders (GH_CONFIG_DIR).",
                )
                schedule.disable()

    def test_a_daily_collection_that_knows_no_folder(self):
        """That of an older version goes on as it is. install.sh completes it, then keeps what it has."""
        program = config.PROGRAM / "collector.py"
        os.environ["FAKE_MANAGER"] = f"HOME={self.folder}\nXDG_STATE_HOME={self.folder}/state"
        units = self.folder / ".config" / "systemd" / "user"
        units.mkdir(parents=True)
        (units / f"{schedule.UNIT}.service").write_text(f"[Service]\nExecStart=/usr/bin/python3 {program} --once\n")
        (units / f"{schedule.UNIT}.timer").write_text("[Timer]\nOnCalendar=*-*-* 08:20:00\n")
        (units / f"{schedule.UNIT}.timer.enabled").touch()
        os.environ["FAKE_UNITS"] = str(units)
        line = f"20 8 * * * /usr/bin/python3 {program} --once {schedule.MARK}"
        (self.folder / "crontab").write_text(f"XDG_STATE_HOME = '{self.folder}/state'\nHOME={self.folder}\n{line}\n")
        for systemd in ("yes", "no"):
            with self.subTest(systemd), mock.patch.dict(os.environ, {"FAKE_SYSTEMD": systemd}):
                state = schedule.state()
                self.assertEqual((state.time, state.program, state.elsewhere), ("08:20", str(program), ""))
                os.environ["XDG_DATA_HOME"] = str(self.folder / "one")
                self.assertEqual(command.main(["--renew-daily"]), 0)
                self.assertEqual((schedule.state().time, schedule.state().elsewhere), ("08:20", ""))
                os.environ["XDG_DATA_HOME"] = str(self.folder / "two")  # those of another terminal
                self.assertEqual(command.main(["--renew-daily"]), 0)
                self.assertEqual(schedule.state().written["XDG_DATA_HOME"], str(self.folder / "one"))
                self.assertIn("one/github-project-monitor", schedule.state().elsewhere)

    def test_units_are_where_systemd_looks(self):
        """It does not look where XDG_CONFIG_HOME says, except if it knew this variable when it started."""
        os.environ["XDG_CONFIG_HOME"] = str(self.folder / "mine")
        for place in (".config", "mine"):
            units = self.folder / place / "systemd" / "user"
            os.environ["FAKE_UNITS"] = str(units)
            schedule.enable("07:30")
            self.assertTrue((units / f"{schedule.UNIT}.service").is_file())
            self.assertEqual((schedule.state().time, schedule.state().elsewhere), ("07:30", ""))
            schedule.disable()
            self.assertEqual([file.name for file in units.iterdir()], [])
        os.environ["FAKE_UNITS"] = "/home/someone/.config/systemd/user"  # never in the home of someone else
        for change in (schedule.enable, schedule.disable):
            with self.assertRaisesRegex(schedule.Impossible, "its variable HOME or XDG_CONFIG_HOME is another one"):
                change()

    def test_the_window_of_a_notification(self):
        """systemd starts it: it gets the folders that systemd does not know, and no other variable. Those would also
        reach the programs that are opened from it: nvm looks elsewhere as soon as XDG_CONFIG_HOME is there."""  # P1
        started = []
        popen = SimpleNamespace(Popen=lambda words, **_: started.append(words), DEVNULL=subprocess.DEVNULL)
        self.replace(notify, "subprocess", popen)
        os.environ["INVOCATION_ID"] = "1"
        self.usual_folders()

        def given():
            notify.open_window()
            words = started.pop()
            self.assertEqual(words[:4], ["systemd-run", "--user", "--collect", "--quiet"])
            self.assertEqual(words[-2:], [sys.executable, str(ROOT / "github_project_monitor.py")])
            return dict(word.replace("--setenv=", "").split("=", 1) for word in words[4:-2])

        self.assertEqual(given(), {})
        data = f"{self.folder}/.local/share"
        self.give("systemd", XDG_DATA_HOME=data, XDG_CACHE_HOME="")
        self.assertEqual(given(), {})
        self.give("systemd", XDG_DATA_HOME="/other")  # the daily collection has the usual one all the same
        self.assertEqual(given(), {"XDG_DATA_HOME": data})
        os.environ["XDG_DATA_HOME"] = "/other"
        self.assertEqual(given(), {})
        self.give("systemd")
        self.assertEqual(given(), {"XDG_DATA_HOME": "/other"})
        self.assertEqual(self.moved(), given())
        os.environ["FAKE_SYSTEMD"] = "no"  # it does not answer
        self.assertEqual(self.moved(), given())

    def usual_folders(self):
        """No variable at all, and a systemd that looks in the usual place."""
        self.replace(environment, "_home", lambda: str(self.folder))
        del os.environ["XDG_STATE_HOME"]
        units = self.folder / ".config" / "systemd" / "user"
        os.environ["FAKE_UNITS"] = str(units)
        return units

    def give(self, kind, **variables):
        """Someone else than this program gives them to the daily collection."""
        lines = "".join(f"{name}={value}\n" for name, value in variables.items())
        if kind == "systemd":
            os.environ["FAKE_MANAGER"] = f"HOME={self.folder}\n{lines}"
        elif kind == "override":  # systemctl --user edit
            file = schedule._units() / f"{schedule.UNIT}.service.d" / "override.conf"
            file.parent.mkdir(exist_ok=True)
            file.write_text("[Service]\n" + re.sub("(.+)", r'Environment="\1"', lines))
        elif kind == "for everyone":
            schedule.FOR_EVERYONE.write_text(lines)
        else:
            ours = "".join(f"{line}\n" for line in schedule._crontab() if line.endswith(schedule.MARK))
            table = self.folder / "crontab"
            table.write_text(ours + lines if kind == "after our line" else lines + ours)

    def test_repair_it_repairs(self):  # N2
        """Whoever has the variables, the daily collection then uses the folders of this program."""
        self.usual_folders()
        for kind, theirs, ours in itertools.product(
            ("systemd", "override", "for everyone", "before our line", "after our line"),
            ("", "/theirs"),
            ("", "/ours"),
        ):
            cron = kind not in ("systemd", "override")
            # For HOME with systemd, see test_units_are_where_systemd_looks
            names = [name for name in environment.FOLDERS if name != "HOME" or (cron and not ours)]
            given = {name: f"{theirs}/{name}" for name in names} if theirs else {}
            with self.subTest(kind=kind, theirs=theirs, ours=ours), mock.patch.dict(os.environ):
                os.environ["FAKE_SYSTEMD"] = "no" if cron else "yes"
                schedule.enable("07:30")
                self.give(kind, **given)
                os.environ.update({name: f"{ours}/{name}" for name in names} if ours else {})
                seen = {} if kind == "after our line" else given
                self.assertEqual(environment.different(schedule.state().given), names if ours or seen else [])
                for _ in range(2):  # it stays so
                    schedule.renew(replace=True)
                    self.assertEqual(schedule.state().elsewhere, "")
                    self.assertEqual(environment.different({**seen, **self.daily()}), [])
                self.give(kind)
                schedule.disable()

    def test_what_someone_else_gives_is_never_copied(self):  # N1
        """It may be a secret, from a file that nobody else can read."""
        units = self.usual_folders()
        secrets = {"GH_TOKEN": "ghp_secret", "https_proxy": "http://me:secret@proxy", "PATH": "/secret"}
        for kind in ("systemd", "override", "before our line"):
            cron = kind == "before our line"
            os.environ["FAKE_SYSTEMD"] = "no" if cron else "yes"
            file = self.folder / "crontab" if cron else units / f"{schedule.UNIT}.service"
            schedule.enable("07:30")
            usual = file.read_text()
            for change in (lambda: schedule.renew(keep=True), lambda: schedule.renew(replace=True), schedule.enable):
                with self.subTest(kind=kind):
                    self.give(kind, **secrets)
                    change()
                    self.assertEqual(schedule.state().given["GH_TOKEN"], "ghp_secret", "it is used all the same")
                    self.give(kind)
                    self.assertEqual(file.read_text().replace("0 9 *", "30 7 *"), usual)
            schedule.disable()

    def test_what_an_unfinished_version_copied_is_removed(self):  # N1
        file = self.usual_folders() / f"{schedule.UNIT}.service"
        schedule.enable("07:30")
        usual = file.read_text()
        for before, after in (
            ("ExecStart=", 'Environment="GH_TOKEN=ghp_secret"\nExecStart='),
            ("ExecStart=", 'ExecStart="/usr/bin/env" "GH_TOKEN=ghp_secret" '),
        ):
            file.write_text(usual.replace(before, after))
            self.assertEqual(command.main(["--renew-daily"]), 0)
            self.assertEqual(file.read_text(), usual)


class SignIn(Around):
    def said(self, given=None):
        with mock.patch.dict(os.environ, given or {}):
            return signin.for_the_daily_collection(signin.find())

    def test_a_variable(self):
        """What the daily collection sees is asked, not supposed."""
        folder = self.folder / ".config" / "gh"
        folder.mkdir(parents=True)
        for name in ("GITHUB_TOKEN", "GH_TOKEN"):
            hidden = f"The daily collection does not see the variable {name}"
            ours, theirs = {name: "one"}, {"FAKE_MANAGER": f"{name}=one"}
            for systemd in ("yes", "no"):
                ours["FAKE_SYSTEMD"] = systemd
                self.assertEqual(
                    self.said(ours), f"{hidden}. To suit both, remove it, then sign in with “gh auth login”."
                )
                (folder / "token").write_text("two")
                self.assertEqual(self.said(ours), f"{hidden}: it uses GitHub CLI instead.")
                (folder / "token").unlink()
            (self.folder / "crontab").write_text(f"{name}=one\n")
            self.assertEqual(self.said(ours), "")
            (self.folder / "crontab").unlink()
            self.assertEqual(self.said({**ours, **theirs, "FAKE_SYSTEMD": "yes"}), "")
            with mock.patch.dict(os.environ, ours), contextlib.redirect_stdout(io.StringIO()) as shown:
                self.assertEqual(command.main(["--daily", "07:30"]), 0)
            self.assertIn(f"every day at 07:30. {hidden}", shown.getvalue())
        os.environ["FAKE_SYSTEMD"] = "yes"
        schedule.enable("07:30")
        more = schedule._units() / f"{schedule.UNIT}.service.d" / "override.conf"
        more.parent.mkdir()
        more.write_text("[Service]\nEnvironmentFile=%h/.secret\n")
        self.assertEqual(self.said({"GH_TOKEN": "one"}), "", "nobody knows what is in this file")
        self.replace(schedule, "_cron_is_running", lambda: False)
        self.assertEqual(self.said(ours), "", "nothing is collected every day")

    def test_the_keyring(self):
        """cron also works when the session is closed; the timer of systemd does not."""
        sentence = " can only read the keyring of the desktop while your session is open."
        os.environ[environment.BUS] = f"unix:path={self.runtime}/bus"
        (self.runtime / "bus.gh").write_text("two")
        self.assertEqual(self.said(), "")
        self.in_cron()
        self.assertEqual(self.said(), f"The daily collection{sentence}")
        self.assertEqual(
            self.said({"GH_TOKEN": "one"}),
            f"The daily collection does not see the variable GH_TOKEN: it uses GitHub CLI instead. It{sentence}",
        )
        (self.runtime / "bus.gh").unlink()
        self.replace(signin, "from_keyring", lambda: "three")
        self.assertEqual(self.said(), f"The daily collection{sentence}")
        self.assertEqual(self.said({"FAKE_GH": "in its file"}), "")


class EveryStart(Around):
    """The collection for real, with the environment of cron and nothing else, then with that of a timer of systemd."""

    def setUp(self):
        super().setUp()
        self.fake = FakeGitHub(now=stamp(utc_now()))
        self.addCleanup(self.fake.close)
        self.fake.add("octo/tool", views={self.fake.day(1): (30, 9)})
        before = self.folder / "before"
        before.mkdir()
        (before / "sitecustomize.py").write_text(ELSEWHERE.format(root=str(ROOT), folder=str(self.folder)))
        self.nothing_else = {
            "HOME": str(self.folder),
            "LOGNAME": "ann",
            "SHELL": "/bin/sh",
            "PATH": f"{FAKES}:/usr/bin:/bin",
            # What the tests need
            "GPM_GITHUB_API": self.fake.address,
            "PYTHONPATH": str(before),
            "PYTHONDONTWRITEBYTECODE": "1",
        }

    def start(self, kind):
        """What the daily collection says, and the places of the histories."""
        if kind == "cron":
            line = (self.folder / "crontab").read_text().splitlines()[-1].split(" ", 5)[5]
            words, given = ["/bin/sh", "-c", as_cron(line)], self.nothing_else
        else:
            words = as_systemd((schedule._units() / f"{schedule.UNIT}.service").read_text())
            bus = {"XDG_RUNTIME_DIR": str(self.runtime), environment.BUS: f"unix:path={self.runtime}/bus"}
            given = {**self.nothing_else, **bus}
        done = subprocess.run(words, env=given, cwd="/", capture_output=True, text=True, timeout=60)
        return done.stderr + done.stdout, set(self.folder.rglob("history.sqlite3"))

    def test_the_same_sign_in_and_the_same_history(self):
        self.listen(str(self.runtime / "bus"))
        for number, (kind, file) in enumerate(
            (kind, file)
            for kind in ("cron", "systemd")
            for file in ("{runtime}/bus.gh", "{runtime}/bus.pasted", "{config}/gh/token", "{home}/.config/gh/token")
        ):
            with self.subTest(kind=kind, file=file):
                moved = self.folder / f"{number} {HARD}"
                given = {"FAKE_SYSTEMD": "no" if kind == "cron" else "yes", "XDG_DATA_HOME": f"{moved}/data"}
                if "{config}" in file:
                    given["XDG_CONFIG_HOME"] = f"{moved}/config"
                token = Path(file.format(runtime=self.runtime, config=f"{moved}/config", home=self.folder))
                token.parent.mkdir(parents=True, exist_ok=True)
                token.write_text("invented")
                with mock.patch.dict(os.environ, given):
                    schedule.enable("07:30")
                    said, histories = self.start(kind)
                    self.assertIn("Collected 1 of 1 repositories.", said)
                    self.assertEqual(histories, {config.history_file()})
                    config.history_file().unlink()
                    schedule.disable()
                token.unlink()

    def test_the_session_is_closed(self):
        """A token that is in a file is found all the same. For the keyring, the reason is said."""
        self.in_cron()
        schedule.enable("07:30")
        (self.runtime / "bus.gh").write_text("invented")
        self.assertIn(
            "your sign-in is in the keyring of the desktop, which can only be read while", self.start("cron")[0]
        )
        store = opening.open_history()
        self.addCleanup(store.close)
        self.assertRegex(store.last_run()["problem"], "your session is open and this keyring unlocked.*“gh auth login”")
        folder = self.folder / ".config" / "gh"
        folder.mkdir(parents=True)
        (folder / "token").write_text("invented")
        self.assertIn("Collected 1 of 1 repositories.", self.start("cron")[0])
