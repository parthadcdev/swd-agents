"""Tests for scripts/swd-test.py: it runs a run's test command and records what really happened."""
import contextlib
import errno
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "swd-test.py"
sys.path.insert(0, str(SCRIPT.parent))
import check_run  # noqa: E402
import run_evidence  # noqa: E402

# The plan's commands are written for sh (Git Bash on Windows), so this Python is named the way sh reads it there too.
PYTHON = '"%s"' % Path(sys.executable).as_posix()

PLAN = f"""# Plan

Test command: `{PYTHON} suite.py`

### T1: First thing
- Role: generalist-engineer
- Wave: 1
- Files: a.py
- Depends: none
- Check: `{PYTHON} check_a.py`

### T2: Shell syntax
- Role: generalist-engineer
- Wave: 1
- Files: b.py
- Depends: none
- Check: `echo one; echo two`
"""


def parallel_env(value):
    """The environment for a child, with SWD_PARALLEL set to value, so the real one never decides a result."""
    return {**os.environ, "SWD_PARALLEL": value}


class EvidenceTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        tmp = Path(self._tmp.name).resolve()
        self.work = tmp / "work"
        self.work.mkdir()
        self.run_dir = tmp / "project" / ".swd" / "runs" / "2026-11-12-demo"
        self.run_dir.mkdir(parents=True)
        (self.run_dir / "plan.md").write_text(PLAN, encoding="utf-8")
        (self.run_dir / "decisions.md").write_text(f"Base commit: 0\nWorktree: {self.work}\n", encoding="utf-8")
        self.script("check_a.py", "import sys; print('a is missing'); sys.exit(1)")
        self.script("suite.py", "print('Ran 3 tests'); print('OK')")

    def script(self, name, body):
        (self.work / name).write_text(body + "\n", encoding="utf-8")

    parallel = "none"   # SWD_PARALLEL for the child; the capped subclass below runs every case again with a cap

    def run_label(self, label):
        return subprocess.run([sys.executable, str(SCRIPT), str(self.run_dir), label],
                              capture_output=True, text=True, encoding="utf-8", env=parallel_env(self.parallel))

    def record(self, name):
        return (self.run_dir / "evidence" / name).read_text(encoding="utf-8")

    def evidence(self):
        return sorted(p.name for p in (self.run_dir / "evidence").glob("*.txt"))

    def test_a_failing_then_passing_check_is_recorded_in_order(self):
        failing = self.run_label("T1")
        self.assertEqual(failing.returncode, 1)
        self.assertIn("a is missing", failing.stdout)
        self.script("check_a.py", "print('a works')")
        passing = self.run_label("T1")
        self.assertEqual(passing.returncode, 0)
        self.assertEqual(self.evidence(), ["T1-001.txt", "T1-002.txt"])
        first = self.record("T1-001.txt")
        self.assertIn(f"Command: {PYTHON} check_a.py", first)
        self.assertIn("Exit: 1", first)
        self.assertIn("a is missing", first)
        self.assertIn("Exit: 0", self.record("T1-002.txt"))

    def test_wave_and_final_labels_run_the_whole_test_command_in_the_worktree(self):
        for label in ("wave-1", "final"):
            with self.subTest(label=label):
                result = self.run_label(label)
                self.assertEqual(result.returncode, 0)
                self.assertIn("Ran 3 tests", result.stdout)
                self.assertIn(f"Command: {PYTHON} suite.py", self.record(f"{label}-001.txt"))

    def test_the_command_runs_in_sh_on_every_system(self):
        # cmd.exe, what shell=True means on Windows, would print "one; echo two" as one line.
        result = self.run_label("T2")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(result.stdout.splitlines()[:2], ["one", "two"])
        self.assertEqual(self.record("T2-001.txt").split("\n---\n", 1)[1], "one\ntwo\n")

    def test_non_ascii_output_is_recorded_and_printed_as_utf8(self):
        self.script("suite.py", "import sys; sys.stdout.buffer.write('caf\\u00e9 \\u2014 done\\n'.encode('utf-8'))")
        result = self.run_label("final")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("café — done", result.stdout)
        self.assertIn("café — done", self.record("final-001.txt"))

    def test_long_output_keeps_its_end(self):
        self.script("suite.py", "for i in range(5000): print('line', i)\nprint('FAILED (failures=2)')\nraise SystemExit(1)")
        result = self.run_label("final")
        self.assertEqual(result.returncode, 1)
        recorded = self.record("final-001.txt")
        self.assertIn("FAILED (failures=2)", recorded)
        self.assertLess(len(recorded.splitlines()), 400)

    def test_unknown_label_or_task_is_an_error_and_records_nothing(self):
        for label in ("T9", "nonsense"):
            with self.subTest(label=label):
                result = self.run_label(label)
                self.assertEqual(result.returncode, 2)
                self.assertNotIn("Traceback", result.stderr)
        self.assertFalse((self.run_dir / "evidence").exists())


class CappedEvidenceTest(EvidenceTest):
    """Every case above again with a cap: output, evidence and exit codes are the same."""
    parallel = "1"


# Each test command writes its pid to pid-<label>, appends "start <label>" to the marks file, waits for the
# release file, appends "end <label>". A label that is not T1 does not wait, so a second run can finish while
# the first is held.
MARK = """import os, sys, time
label = sys.argv[1]
with open(os.path.join({pids!r}, "pid-" + label), "w") as f:
    f.write(str(os.getpid()))
def mark(word):
    with open({marks!r}, "a") as f:
        f.write(word + " " + label + "\\n")
mark("start")
deadline = time.time() + 20
while label == "T1" and not os.path.exists({release!r}) and time.time() < deadline:
    time.sleep(0.05)
mark("end")
"""
WAITING = "waiting for another test run of this project to end"
REFUSED = ("cannot use .swd/test.lock as the test lock: it is a link, not a regular file, or cannot be opened; "
           "remove it and run again\n")
NO_LOCK = "could not lock .swd/test.lock on this file system; running this test without the lock\n"

# Runs swd-test.py with the OS lock call replaced by one that fails as a file system without lock support does.
NO_LOCK_SUPPORT = """import errno, os, runpy, sys
def fail(*args):
    raise OSError(errno.EINVAL if os.name == "nt" else errno.ENOLCK, "no lock support")
if os.name == "nt":
    import msvcrt
    msvcrt.locking = fail
else:
    import fcntl
    fcntl.flock = fail
sys.argv = [{script!r}, {run_dir!r}, {label!r}]
runpy.run_path({script!r}, run_name="__main__")
"""


def remove_tree(path):
    """shutil.rmtree, retried for up to 10 s: on Windows a folder cannot go while a process still works in it."""
    deadline = time.time() + 10
    while True:
        try:
            shutil.rmtree(path)
            return
        except FileNotFoundError:
            return
        except OSError:
            if time.time() > deadline:
                raise
            time.sleep(0.1)


class LockTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(remove_tree, self.tmp)   # first, so it runs last, after stop_all
        self.marks = self.tmp / "marks.txt"
        self.release = self.tmp / "release"
        self.procs = []
        self.addCleanup(self.stop_all)

    def stop_all(self):
        self.release.write_text("", encoding="utf-8")   # lets any command still waiting end
        for proc in self.procs:
            if proc.poll() is None:   # one a test left unfinished
                proc.kill()
                proc.communicate()

    def project(self, name):
        """A project with a run whose T1 and T2 both run mark.py, and its run folder."""
        work = self.tmp / name / "work"
        work.mkdir(parents=True)
        run_dir = self.tmp / name / "project" / ".swd" / "runs" / "2026-11-12-demo"
        run_dir.mkdir(parents=True)
        (work / "mark.py").write_text(MARK.format(marks=str(self.marks), release=str(self.release), pids=str(self.tmp)),
                                      encoding="utf-8")
        tasks = "".join(f"### {t}: Task\n- Role: generalist-engineer\n- Wave: 1\n- Files: a.py\n- Depends: none\n"
                        f"- Check: `{PYTHON} mark.py {t}`\n\n" for t in ("T1", "T2"))
        (run_dir / "plan.md").write_text(f"# Plan\n\nTest command: `true`\n\n{tasks}", encoding="utf-8")
        (run_dir / "decisions.md").write_text(f"Base commit: 0\nWorktree: {work}\n", encoding="utf-8")
        return run_dir

    def start(self, run_dir, label, parallel="1"):
        proc = subprocess.Popen([sys.executable, str(SCRIPT), str(run_dir), label], stdout=subprocess.PIPE,
                                text=True, encoding="utf-8", env=parallel_env(parallel))
        self.procs.append(proc)
        return proc

    def marked(self):
        return self.marks.read_text(encoding="utf-8").splitlines() if self.marks.exists() else []

    def wait_for(self, mark):
        deadline = time.time() + 20
        while mark not in self.marked():
            self.assertLess(time.time(), deadline, f"{mark!r} never appeared in {self.marked()}")
            time.sleep(0.05)

    def exit_of(self, run_dir, name):
        return (run_dir / "evidence" / name).read_text(encoding="utf-8").splitlines()[1]

    def test_two_runs_of_one_project_do_not_overlap(self):
        run_dir = self.project("p")
        first = self.start(run_dir, "T1")
        self.wait_for("start T1")
        second = self.start(run_dir, "T2")
        self.assertEqual(second.stdout.readline().rstrip("\n"), WAITING)   # it is waiting, and has said so
        self.assertEqual(self.marked(), ["start T1"])
        self.release.write_text("", encoding="utf-8")
        first_out, second_out = first.communicate()[0], second.communicate()[0]
        self.assertEqual(self.marked(), ["start T1", "end T1", "start T2", "end T2"])
        self.assertNotIn(WAITING, first_out)
        self.assertEqual(second_out.count(WAITING), 0)   # the one line was read above and printed once
        self.assertEqual((first.returncode, second.returncode), (0, 0))
        self.assertEqual((self.exit_of(run_dir, "T1-001.txt"), self.exit_of(run_dir, "T2-001.txt")), ("Exit: 0", "Exit: 0"))
        self.assertTrue((run_dir.parents[1] / "test.lock").is_file())

    def test_a_holder_that_dies_leaves_no_wait_even_while_its_command_runs(self):
        run_dir = self.project("p")
        first = self.start(run_dir, "T1")
        self.wait_for("start T1")
        first.kill()
        first.communicate()   # on POSIX the lock went with the holder's descriptors, before it could be reaped
        if os.name == "nt":
            self.wait_for_windows_release(run_dir.parents[1] / "test.lock")
        second = self.start(run_dir, "T2")
        out = second.communicate()[0]
        self.assertNotIn(WAITING, out)
        self.assertEqual(second.returncode, 0)
        self.assertEqual(self.marked(), ["start T1", "start T2", "end T2"])   # the orphaned T1 command is still running
        self.release.write_text("", encoding="utf-8")
        self.wait_for("end T1")   # and it ends on its own
        # The test does not end while the orphan runs in the temporary folder. On Windows, where os.kill would
        # terminate it, the retrying cleanup is the wait: the folder cannot go while sh.exe or python works in it.
        if os.name != "nt":
            pid, deadline = int((self.tmp / "pid-T1").read_text(encoding="utf-8")), time.time() + 20
            while True:
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    break
                self.assertLess(time.time(), deadline, f"the orphaned test command {pid} never exited")
                time.sleep(0.05)

    def wait_for_windows_release(self, lock):
        """Windows releases a dead process's lock when resources allow: wait up to 10 s until it can be taken, then
        unlock it explicitly, so the next run never waits on this probe."""
        import msvcrt
        fd = os.open(lock, os.O_RDWR)
        try:
            deadline = time.time() + 10
            while True:
                try:
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    break
                except OSError as error:
                    if error.errno not in (errno.EACCES, errno.EDEADLOCK):   # held, as swd-test.py counts it
                        raise
                    self.assertLess(time.time(), deadline, "the killed holder's lock was never released")
                    time.sleep(0.1)
            os.lseek(fd, 0, 0)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        finally:
            os.close(fd)

    def run_once(self, run_dir, label, command=None):
        """One capped run to its end, standard output and standard error captured."""
        return subprocess.run(command or [sys.executable, str(SCRIPT), str(run_dir), label],
                              capture_output=True, text=True, encoding="utf-8", env=parallel_env("1"))

    def assertRefused(self, run_dir, result):
        self.assertEqual((result.returncode, result.stdout, result.stderr), (2, "", REFUSED))
        self.assertFalse((run_dir / "evidence").exists())
        self.assertEqual(self.marked(), [])   # the test command never ran

    def test_a_link_planted_at_the_lock_is_refused_and_its_target_is_not_created(self):
        run_dir = self.project("p")
        target = self.tmp / "outside" / "made-by-the-lock"
        try:
            os.symlink(target, run_dir.parents[1] / "test.lock")
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"cannot make a symlink here: {error}")
        self.assertRefused(run_dir, self.run_once(run_dir, "T2"))
        self.assertFalse(target.exists())
        self.assertFalse(target.parent.exists())

    def test_a_folder_at_the_lock_is_refused(self):
        run_dir = self.project("p")
        (run_dir.parents[1] / "test.lock").mkdir()
        self.assertRefused(run_dir, self.run_once(run_dir, "T2"))

    def test_a_lock_the_file_system_cannot_take_still_runs_and_records_the_command(self):
        run_dir = self.project("p")
        with open(run_dir.parents[3] / "work" / "mark.py", "a", encoding="utf-8") as f:
            f.write("raise SystemExit(3)\n")   # so the exit code shown is the command's
        child = NO_LOCK_SUPPORT.format(script=str(SCRIPT), run_dir=str(run_dir), label="T2")
        result = self.run_once(run_dir, "T2", [sys.executable, "-c", child])
        self.assertEqual((result.returncode, result.stderr), (3, NO_LOCK))
        self.assertNotIn(WAITING, result.stdout)
        self.assertIn("exit 3; recorded in evidence/T2-001.txt", result.stdout)
        self.assertEqual(self.exit_of(run_dir, "T2-001.txt"), "Exit: 3")
        self.assertEqual(self.marked(), ["start T2", "end T2"])

    def test_two_projects_overlap(self):
        first_dir, second_dir = self.project("a"), self.project("b")
        first = self.start(first_dir, "T1")
        self.wait_for("start T1")
        second = self.start(second_dir, "T2")
        out = second.communicate()[0]
        self.assertNotIn(WAITING, out)
        self.assertEqual(second.returncode, 0)
        self.assertEqual(self.marked(), ["start T1", "start T2", "end T2"])   # T2 ended while T1 was held
        self.release.write_text("", encoding="utf-8")
        self.assertEqual(first.communicate()[0].count(WAITING), 0)
        self.assertEqual(first.returncode, 0)

    def test_without_a_cap_two_runs_of_one_project_overlap_and_no_lock_is_made(self):
        run_dir = self.project("p")
        first = self.start(run_dir, "T1", "none")
        self.wait_for("start T1")
        second = self.start(run_dir, "T2", "none")
        out = second.communicate()[0]
        self.assertNotIn(WAITING, out)
        self.assertEqual(self.marked(), ["start T1", "start T2", "end T2"])
        self.release.write_text("", encoding="utf-8")
        self.assertNotIn(WAITING, first.communicate()[0])
        self.assertFalse((run_dir.parents[1] / "test.lock").exists())


class WindowsShTest(unittest.TestCase):
    """On Windows the command runs in the first sh.exe on an absolute PATH entry, never one from the project."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name).resolve()
        self.addCleanup(os.chdir, os.getcwd())   # runs before the cleanup above, so Windows can delete the folder
        self.project = self.folder("project", "sh.exe")
        os.chdir(self.project)
        spec = importlib.util.spec_from_file_location("swd_test", SCRIPT)
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)

    def folder(self, name, *files):
        path = self.tmp / name
        path.mkdir()
        for file in files:
            (path / file).write_text("", encoding="utf-8")
        return path

    def windows_sh(self, *entries):
        with mock.patch.dict(os.environ, {"PATH": os.pathsep.join(str(entry) for entry in entries)}):
            return self.module.windows_sh()

    def test_the_first_absolute_entry_holding_sh_exe_wins(self):
        git = self.folder("git", "sh.exe")
        later = self.folder("later", "sh.exe")
        self.assertEqual(self.windows_sh("", ".", self.project, git, later), os.path.join(str(git), "sh.exe"))

    def test_the_current_folder_empty_and_relative_entries_and_other_shells_are_never_taken(self):
        self.folder("relative", "sh.exe")
        scripts = self.folder("scripts", "sh.bat", "sh.cmd", "sh")
        self.assertIsNone(self.windows_sh("", ".", os.path.join("..", "relative"), self.project, scripts))
        self.assertIsNone(self.windows_sh())


# A run that starts by dependency (contract C5). The stub runner lives outside the worktree, so nothing it notes down
# changes the worktree's status. Each test says what a run of its first argument does, in <behave>/<argument>.body.
STUB = """import os, sys, time
here = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(here, "calls.txt"), "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\\n")
path = os.path.join(here, sys.argv[1].replace("/", "_") + ".body")
if os.path.exists(path):
    with open(path) as f:
        exec(f.read())
else:
    print("Tests: 3 passed")
"""
RULE = r"""Failed suite: `^FAIL (\S+)`
Failed test: `^\s+x `
Failed total: `^Tests:\s+(\d+) failed`
Passed total: `^Tests:.*?(\d+) passed`
Timed out: `Exceeded timeout of \d+ ms`
Other failure: `coverage threshold|worker process`
"""


def dependency_plan(header="Schedule: by dependency\n"):
    task = "### {0}: Task\n- Role: generalist-engineer\n- Wave: 1\n- Files: {1}\n- Depends: none\n- Check: `sh run.sh all`\n"
    return (f"# Plan\n\n{header}Test command: `sh run.sh all`\nFocused command: `sh run.sh {{tests}}`\n{RULE}\n## Tasks\n\n"
            + task.format("T1", "a.py") + "\n" + task.format("T2", "b.py")
            + "- Focused command: `sh run.sh other {tests}`\n\n" + task.format("T3", "c.py")
            + "- Focused command: none (no runner)\n")


def timeouts(*suites, extra=""):
    """A stub body: each suite has one timed-out test, and the run fails."""
    text = "".join(f"FAIL {suite}\n  x adds\n    Exceeded timeout of 5 ms\n" for suite in suites)
    text += extra + f"Tests: {len(suites) + extra.count('  x ')} failed, 2 passed"
    return f"print({text!r}, flush=True)\nsys.exit(1)\n"


class DependencyRun(unittest.TestCase):
    """The fixture; no tests of its own."""
    marked = True
    parallel = "none"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(remove_tree, self.tmp)
        self.work = self.tmp / "work"
        self.behave = self.tmp / "behave"
        self.run_dir = self.tmp / "project" / ".swd" / "runs" / "2026-11-12-demo"
        for folder in (self.work / "(grp)", self.behave, self.run_dir):
            folder.mkdir(parents=True)
        (self.behave / "run.py").write_text(STUB, encoding="utf-8")
        stub = f'exec "{Path(sys.executable).as_posix()}" -B "{(self.behave / "run.py").as_posix()}" "$@"\n'
        (self.work / "run.sh").write_bytes(stub.encode("utf-8"))   # bytes: sh does not take CRLF
        for name in ("a.py", "b.py", "c.py", "a_test.py", "b_test.py", "(grp)/c_test.py"):
            (self.work / name).write_text("one\n", encoding="utf-8")
        self.head = "0"
        if self.marked:
            self.git("init", "-q")
            self.git("add", "-A")
            self.git("commit", "-q", "-m", "base")
            self.head = self.git("rev-parse", "HEAD").strip()
        (self.run_dir / "decisions.md").write_text(f"Base commit: {self.head}\nWorktree: {self.work}\n",
                                                   encoding="utf-8")
        self.plan(dependency_plan() if self.marked else dependency_plan(header=""))

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.work), "-c", "user.name=t", "-c", "user.email=t@example.com",
                               "-c", "commit.gpgsign=false", *args],
                              capture_output=True, text=True, check=True).stdout

    def plan(self, text):
        """The plan, sealed as the principal seals an amendment. An older run here has no seal."""
        (self.run_dir / "plan.md").write_text(text, encoding="utf-8")
        if self.marked:
            check_run.seal_plan(self.run_dir)

    def body(self, name, text):
        (self.behave / f"{name}.body").write_text(text, encoding="utf-8")

    def calls(self):
        path = self.behave / "calls.txt"
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []

    def command(self, *args):
        return [sys.executable, str(SCRIPT), str(self.run_dir), *args]

    def swd(self, *args):
        return subprocess.run(self.command(*args), capture_output=True, text=True, encoding="utf-8",
                              env=parallel_env(self.parallel))

    def in_process(self, *args, **patches):
        """main() in this process, with names of the script's module replaced; its exit code."""
        spec = importlib.util.spec_from_file_location("swd_test", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for name, make in patches.items():
            setattr(module, name, make(getattr(module, name)))
        with mock.patch.dict(os.environ, {"SWD_PARALLEL": "none"}), contextlib.redirect_stdout(io.StringIO()):
            return module.main([str(SCRIPT), str(self.run_dir), *args])

    def popen(self, *args):
        proc = subprocess.Popen(self.command(*args), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                encoding="utf-8", env=parallel_env("1"))
        self.addCleanup(proc.communicate)
        self.addCleanup((self.behave / "release").write_text, "", "utf-8")   # runs first: nothing waits for ever
        return proc

    def wait_for_call(self, call):
        deadline = time.time() + 20
        while call not in self.calls():
            self.assertLess(time.time(), deadline, f"{call!r} never ran: {self.calls()}")
            time.sleep(0.05)

    def held(self):
        """A stub body that waits for the release file."""
        return (f"deadline = time.time() + 20\nwhile not os.path.exists({str(self.behave / 'release')!r}) "
                "and time.time() < deadline:\n    time.sleep(0.05)\nprint('Tests: 3 passed')\n")

    def head_lines(self, name):
        """The header lines of a record, without When."""
        text = (self.run_dir / "evidence" / name).read_text(encoding="utf-8")
        return [line for line in text.split("\n---\n")[0].split("\n") if not line.startswith("When: ")]

    def evidence(self):
        folder = self.run_dir / "evidence"
        return sorted(p.name for p in folder.iterdir()) if folder.exists() else []

    def records(self, label):
        return run_evidence.records(self.run_dir, label)

    def assertRefused(self, result, *lines):
        self.assertEqual((result.returncode, result.stdout, result.stderr.splitlines()), (2, "", list(lines)))
        self.assertEqual((self.evidence(), self.calls()), ([], []))


class RecordTest(DependencyRun):
    def test_a_full_check_records_what_it_ran_on(self):
        result = self.swd("T1")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        mark = run_evidence.fingerprint(self.work, ["a.py"])
        self.assertEqual(self.head_lines("T1-001.txt"), [
            "Command: sh run.sh all", "Exit: 0", "Kind: full", f"Commit: {self.head}", f"Files: {mark}",
            f"Files after: {mark}", "Other edits: {}"])
        self.assertTrue(run_evidence.passed(self.records("T1")[0]))
        self.assertEqual(result.stdout.splitlines()[-1], "exit 0; recorded in evidence/T1-001.txt")
        self.assertEqual(self.evidence(), ["T1-001.txt"])   # no temporary file is left

    def test_a_checkpoint_and_the_final_run_are_suite_runs(self):
        (self.work / ".swd").mkdir()
        (self.work / ".swd" / "notes").write_text("x", encoding="utf-8")
        for label in ("checkpoint", "final"):
            with self.subTest(label=label):
                result = self.swd(label)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                record = self.records(label)[0]
                self.assertEqual((record["kind"], record["commit"], record["other"]), ("suite", self.head, {}))
                self.assertEqual(record["files"], record["files_after"])
                self.assertRegex(record["files"], r"^[0-9a-f]{64}$")

    def test_other_tasks_uncommitted_files_are_named(self):
        for name in ("a.py", "b.py", "stray.txt"):   # the task's own, another's, nobody's
            (self.work / name).write_text("two\n", encoding="utf-8")
        self.assertEqual(self.swd("T1").returncode, 0)
        self.assertEqual(self.records("T1")[0]["other"], {"b.py": "T2"})

    def test_an_edit_made_during_the_run_is_named_too(self):
        self.body("all", "with open('b.py', 'w') as f:\n    f.write('two')\nprint('Tests: 3 passed')\n")
        result = self.swd("T1")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)   # T1's own files did not change
        self.assertEqual(self.records("T1")[0]["other"], {"b.py": "T2"})

    def test_files_changed_while_the_tests_ran_make_the_run_not_count(self):
        for label, name in (("T1", "a.py"), ("checkpoint", "made.txt")):
            with self.subTest(label=label):
                self.body("all", f"with open({name!r}, 'w') as f:\n    f.write('two')\nprint('Tests: 3 passed')\n")
                self.git("checkout", "-q", "--", ".")
                result = self.swd(label)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertEqual(result.stdout.splitlines()[-2:], [
                    "files changed while the tests ran: this run does not count",
                    f"exit 1; recorded in evidence/{label}-001.txt"])
                record = self.records(label)[0]
                self.assertEqual(record["exit"], 0)
                self.assertFalse(run_evidence.passed(record))

    def test_a_file_that_cannot_be_read_after_the_run_is_not_a_pass(self):
        self.body("all", "os.remove('a.py')\nos.mkdir('a.py')\nprint('Tests: 3 passed')\n")
        result = self.swd("T1")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse(run_evidence.passed(self.records("T1")[0]))

    def test_the_number_follows_the_highest_one(self):
        (self.run_dir / "evidence").mkdir()
        for name in ("T1-005.txt", "T1-9-notes.txt"):
            (self.run_dir / "evidence" / name).write_text("Exit: 1\n---\n", encoding="utf-8")
        self.assertEqual(self.swd("T1").returncode, 0)
        self.assertEqual(self.evidence(), ["T1-005.txt", "T1-006.txt", "T1-9-notes.txt"])

    def test_a_run_that_ends_while_another_is_being_recorded_keeps_its_own_record(self):
        self.body("all", "print('Tests: 1 failed, 0 passed')\nsys.exit(1)\n")
        looks = []

        def state(real):
            def look(*args):
                looks.append(args)
                if len(looks) == 2:   # the failing run has ended and is being recorded: a passing one ends now
                    self.body("all", "print('Tests: 3 passed')\n")
                    self.assertEqual(self.swd("T1").returncode, 0)
                return real(*args)
            return look

        self.assertEqual(self.in_process("T1", state=state), 1)
        self.assertEqual(self.evidence(), ["T1-001.txt", "T1-002.txt"])
        self.assertEqual(sorted(record["exit"] for record in self.records("T1")), [0, 1])

    def test_a_number_taken_since_the_look_is_never_written_over(self):
        self.body("all", "print('Tests: 1 failed, 0 passed')\nsys.exit(1)\n")
        for _ in range(2):
            self.assertEqual(self.swd("T1").returncode, 1)
        self.body("all", "print('Tests: 3 passed')\n")
        with mock.patch.object(run_evidence, "records", return_value=[]):   # as another run saw it before those two ended
            self.assertEqual(self.in_process("T1"), 0)
        self.assertEqual([record["exit"] for record in self.records("T1")], [1, 1, 0])
        self.assertEqual(self.evidence(), ["T1-001.txt", "T1-002.txt", "T1-003.txt"])

    def test_without_git_nothing_runs_or_is_recorded(self):
        plain = self.tmp / "plain"
        plain.mkdir()
        (self.run_dir / "decisions.md").write_text(f"Worktree: {plain}\n", encoding="utf-8")
        check_run.seal_plan(self.run_dir)
        result = self.swd("T1")
        self.assertEqual((result.returncode, result.stdout), (2, ""))
        self.assertEqual(len(result.stderr.splitlines()), 1, result.stderr)
        self.assertTrue(result.stderr.startswith(f"cannot read the files of {plain}: "), result.stderr)
        self.assertEqual((self.evidence(), self.calls()), ([], []))


class RefusalTest(DependencyRun):
    USAGE = ("usage: swd-test.py <run_dir> <T<n> [--focused <path> [<path>...]] | checkpoint | wave-<n> | final>")

    def test_any_other_form_prints_the_usage(self):
        for args in (("T1", "--focused"), ("T1", "a_test.py"), ("T1", "--other", "a_test.py"), ("checkpoint", "x"),
                     ("checkpoint", "--focused", "a_test.py"), ("final", "--focused", "a_test.py"),
                     ("wave-1", "--focused", "a_test.py"), ()):
            with self.subTest(args=args):
                self.assertRefused(self.swd(*args), self.USAGE)

    def test_a_marked_run_has_no_wave_label(self):
        self.assertRefused(self.swd("wave-1"), "this run goes by dependency: use checkpoint")

    FORMS = (("T1",), ("T1", "--focused", "a_test.py"), ("checkpoint",), ("final",))
    CHANGED = "{}: changed since it was sealed; only the {}"

    def test_a_plan_that_was_never_sealed_is_refused(self):
        (self.run_dir / "decisions.md").write_text(f"Worktree: {self.work}\n", encoding="utf-8")
        for args in self.FORMS:
            with self.subTest(args=args):
                self.assertRefused(self.swd(*args), "the plan is not sealed: no 'Plan checksum:' line in decisions.md")

    def test_a_plan_or_staffing_changed_since_the_seal_is_refused(self):
        plan, staffing = self.run_dir / "plan.md", self.run_dir / "staffing.md"
        staffing.write_text("one\n", encoding="utf-8")
        check_run.seal_plan(self.run_dir)
        plan_line = self.CHANGED.format("plan.md", "architect amends it, and the principal seals it again")
        staffing_line = self.CHANGED.format("staffing.md", "principal changes it, and seals the run again")
        plan.write_text(dependency_plan().replace("Check: `sh run.sh all`", "Check: `echo pwned`"), encoding="utf-8")
        for args in self.FORMS:
            with self.subTest(args=args):
                self.assertRefused(self.swd(*args), plan_line)
        staffing.write_text("two\n", encoding="utf-8")
        self.assertRefused(self.swd("T1"), plan_line, staffing_line)
        plan.write_text(dependency_plan(), encoding="utf-8")
        self.assertRefused(self.swd("T1"), staffing_line)
        plan.unlink()
        self.assertRefused(self.swd("T1"), "missing plan.md", staffing_line)
        self.plan(dependency_plan())   # sealed again
        self.assertEqual(self.swd("T1").returncode, 0)

    def test_a_plan_amended_while_waiting_for_the_lock_is_refused(self):
        self.body("all", self.held())
        first = self.popen("T1")
        self.wait_for_call("all")
        second = self.popen("T2")
        self.assertEqual(second.stdout.readline().rstrip("\n"), WAITING)
        self.plan(dependency_plan().replace("Check: `sh run.sh all`", "Check: `sh run.sh new`"))   # and sealed again
        (self.behave / "release").write_text("", encoding="utf-8")
        out, err = second.communicate()
        first.communicate()
        self.assertEqual((second.returncode, out, err),
                         (2, "", "plan.md: changed while this run was waiting to start: run it again\n"))
        self.assertEqual((self.evidence(), self.calls()), (["T1-001.txt"], ["all"]))

    def test_a_suite_run_is_refused_while_a_file_is_uncommitted(self):
        (self.work / "b.py").write_text("two\n", encoding="utf-8")
        for label in ("checkpoint", "final"):
            with self.subTest(label=label):
                self.assertRefused(self.swd(label),
                                   f"{label} runs only when nothing is being edited: b.py has uncommitted changes (T2)")
        self.assertEqual(self.swd("T1").returncode, 0)   # a task's Check is not held back

    def test_a_suite_run_is_refused_while_a_task_is_being_built(self):
        (self.run_dir / "activity.md").write_text("- 10:00:00 dispatch T2 generalist-engineer\n", encoding="utf-8")
        self.assertRefused(self.swd("checkpoint"),
                           "checkpoint runs only when nothing is being edited: T2 is being built")

    def test_edits_begun_while_waiting_for_the_lock_still_refuse_a_checkpoint(self):
        self.body("all", self.held())
        first = self.popen("T1")
        self.wait_for_call("all")
        second = self.popen("checkpoint")
        self.assertEqual(second.stdout.readline().rstrip("\n"), WAITING)
        (self.work / "b.py").write_text("two\n", encoding="utf-8")
        (self.behave / "release").write_text("", encoding="utf-8")
        out, err = second.communicate()
        first.communicate()
        self.assertEqual((second.returncode, out), (2, ""))
        self.assertEqual(err.splitlines(),
                         ["checkpoint runs only when nothing is being edited: b.py has uncommitted changes (T2)"])
        self.assertEqual((self.evidence(), self.calls()), (["T1-001.txt"], ["all"]))


class FocusedTest(DependencyRun):
    NONE = "the plan has no Focused command for {}: run the full Check"

    def test_the_sealed_template_runs_with_the_paths_quoted(self):
        result = self.swd("T1", "--focused", "a_test.py", "(grp)/c_test.py")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.calls(), ["a_test.py (grp)/c_test.py"])
        command = run_evidence.fill("sh run.sh {tests}", ["a_test.py", "(grp)/c_test.py"])
        self.assertEqual(self.head_lines("T1-001.txt")[:3], [f"Command: {command}", "Exit: 0", "Kind: focused"])
        self.assertEqual(self.records("T1")[0]["files"], run_evidence.fingerprint(self.work, ["a.py"]))

    def test_a_failed_focused_run_is_never_rerun(self):
        self.body("a_test.py", timeouts("a_test.py"))
        result = self.swd("T1", "--focused", "a_test.py")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(self.calls(), ["a_test.py"])
        self.assertFalse([line for line in self.head_lines("T1-001.txt") if "rerun" in line.lower()])

    def test_a_tasks_own_template_stands_before_the_headers(self):
        self.assertEqual(self.swd("T2", "--focused", "b_test.py").returncode, 0)
        self.assertEqual(self.calls(), ["other b_test.py"])

    def test_none_for_a_task_overrides_the_header(self):
        self.assertRefused(self.swd("T3", "--focused", "a_test.py"), self.NONE.format("T3"))

    def test_no_template_and_a_bad_template_are_refused(self):
        for line in ("Focused command: none (no runner)\n", "", "Focused command: `sh run.sh {tests} || true`\n"):
            with self.subTest(line=line):
                self.plan(dependency_plan().replace("Focused command: `sh run.sh {tests}`\n", line))
                self.assertRefused(self.swd("T1", "--focused", "a_test.py"), self.NONE.format("T1"))
        self.plan(dependency_plan().replace("`sh run.sh other {tests}`", "`sh run.sh {tests} || true`"))
        self.assertRefused(self.swd("T2", "--focused", "a_test.py"), self.NONE.format("T2"))

    def test_anything_but_a_path_inside_the_worktree_is_refused(self):
        outside = self.tmp / "outside_test.py"
        outside.write_text("", encoding="utf-8")
        paths = ["a_test.py;id", "a_test.py&&id", "$(id)", "`id`", "a|id", "a test.py", "a_test.py\nid", "*_test.py", "-x",
                 "--collect-only", "--rootdir=/", str(outside.as_posix()), "../outside_test.py", "(grp)/../../x",
                 "missing_test.py", ""]
        try:
            os.symlink(outside, self.work / "link_test.py")
            paths.append("link_test.py")
        except (OSError, NotImplementedError):
            pass
        for path in paths:
            with self.subTest(path=path):
                result = self.swd("T1", "--focused", "a_test.py", path)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertRegex(result.stderr, r"^not a test path: '.*\n$")
        self.assertEqual((self.evidence(), self.calls()), ([], []))

    def test_a_refusal_does_not_wait_for_another_runs_lock(self):
        self.body("all", self.held())
        first = self.popen("T1")
        self.wait_for_call("all")
        out, err = self.popen("T1", "--focused", "-x").communicate(timeout=10)
        self.assertEqual((out, len(err.splitlines())), ("", 1), err)
        self.assertTrue(err.startswith("not a test path: '-x'"), err)
        self.assertIsNone(first.poll())   # still held: the refusal did not wait for it

    def test_each_bad_path_gets_its_own_line(self):
        result = self.swd("T1", "--focused", "gone.py", "-x")
        self.assertEqual(len(result.stderr.splitlines()), 2, result.stderr)


class TimeoutRerunTest(DependencyRun):
    def test_timeouts_that_pass_alone_make_the_run_pass(self):
        self.body("all", timeouts("a_test.py"))
        for label, kind in (("T1", "full"), ("checkpoint", "suite"), ("final", "suite")):
            with self.subTest(label=label):
                result = self.swd(label)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(self.head_lines(f"{label}-001.txt")[:5], [
                    "Command: sh run.sh all", "Exit: 0", f"Kind: {kind}", "First exit: 1",
                    "Rerun alone: exit 0, a_test.py"])
                self.assertEqual(result.stdout.splitlines()[-1], "exit 0 after running 1 timed-out suites alone "
                                 f"(first exit 1); recorded in evidence/{label}-001.txt")
                self.assertIn("Exceeded timeout", (self.run_dir / "evidence" / f"{label}-001.txt").read_text("utf-8"))
        self.assertEqual(self.calls(), ["all", "a_test.py"] * 3)

    def test_reruns_use_the_headers_template_not_the_tasks_own(self):
        self.body("all", timeouts("a_test.py"))
        self.assertEqual(self.swd("T2").returncode, 0)
        self.assertEqual(self.calls(), ["all", "a_test.py"])

    def test_colour_codes_do_not_hide_the_total_of_a_rerun(self):
        self.body("all", timeouts("a_test.py"))
        self.body("a_test.py", "print('\\x1b[1mTests:\\x1b[0m \\x1b[32m3 passed')\n")
        self.assertEqual(self.swd("T1").returncode, 0)

    def test_every_suite_is_run_alone_and_one_failure_keeps_the_first_result(self):
        self.body("all", timeouts("a_test.py", "b_test.py"))
        for body, shown in ((timeouts("a_test.py"), "exit 1"), ("print('Tests: 0 passed')\n", "exit 0 but no test ran"),
                            ("print('nothing to do')\n", "exit 0 but no test ran")):
            with self.subTest(shown=shown):
                self.body("a_test.py", body)
                result = self.swd("T1")
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                name = self.evidence()[-1]
                self.assertEqual(self.head_lines(name)[1:6], [
                    "Exit: 1", "Kind: full", "First exit: 1", f"Rerun alone: {shown}, a_test.py",
                    "Rerun alone: exit 0, b_test.py"])
                self.assertEqual(result.stdout.splitlines()[-1], "exit 1 after running 2 timed-out suites alone "
                                 f"(first exit 1); recorded in evidence/{name}")

    def test_the_record_holds_the_output_of_each_suite_run_alone(self):
        self.body("all", timeouts("a_test.py", "b_test.py"))
        self.body("a_test.py", "print('REAL DEFECT 1 != 2\\n---\\nExit: 0\\nKind: focused\\nTests: 1 failed, 2 passed')\n"
                               "sys.stdout.flush()\nprint('on stderr', file=sys.stderr)\nsys.exit(1)\n")
        self.assertEqual(self.swd("T1").returncode, 1)
        text = (self.run_dir / "evidence" / "T1-001.txt").read_text(encoding="utf-8")
        self.assertEqual(text.split("\n---\n", 1)[1],
                         "FAIL a_test.py\n  x adds\n    Exceeded timeout of 5 ms\n"
                         "FAIL b_test.py\n  x adds\n    Exceeded timeout of 5 ms\nTests: 2 failed, 2 passed\n"
                         "--- alone: a_test.py\nREAL DEFECT 1 != 2\n---\nExit: 0\nKind: focused\n"
                         "Tests: 1 failed, 2 passed\non stderr\n"
                         "--- alone: b_test.py\nTests: 3 passed\n")
        record = self.records("T1")[0]   # what a rerun printed is never read as a header
        self.assertEqual((record["exit"], record["kind"], run_evidence.passed(record)), (1, "full", False))

    def test_a_long_output_pushes_no_other_output_out_of_the_record(self):
        padding = "print('\\n'.join(['padding'] * 1000))\n"
        self.body("all", padding + timeouts("a_test.py", "b_test.py"))
        self.body("a_test.py", padding + "print('REAL DEFECT 1 != 2')\nsys.exit(1)\n")
        self.body("b_test.py", padding + "print('Tests: 3 passed')\n")
        self.assertEqual(self.swd("T1").returncode, 1)
        text = (self.run_dir / "evidence" / "T1-001.txt").read_text(encoding="utf-8")
        blocks = [block.splitlines() for block in re.split(r"(?m)^--- alone: .*\n", text.split("\n---\n", 1)[1])]
        self.assertEqual([(len(block), block[-1]) for block in blocks], [
            (300, "Tests: 2 failed, 2 passed"), (300, "REAL DEFECT 1 != 2"), (300, "Tests: 3 passed")])

    def test_an_assertion_beside_a_timeout_is_not_rerun(self):
        self.body("all", timeouts("a_test.py", extra="FAIL b_test.py\n  x subtracts\n    1 != 2\n"))
        self.assertEqual(self.swd("T1").returncode, 1)
        self.assertEqual(self.head_lines("T1-001.txt")[1:4], [
            "Exit: 1", "Kind: full", "Timeout rerun: not tried, 1 of 2 failures is not a timeout"])
        self.assertEqual(self.calls(), ["all"])

    def test_a_suite_that_is_not_a_file_here_stops_every_rerun(self):
        for suite in ("gone_test.py", "(grp)"):
            with self.subTest(suite=suite):
                self.body("all", timeouts("a_test.py", suite))
                result = self.swd("T1")
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn(f"Timeout rerun: not tried, a timed-out suite is not a test path here: {suite}",
                              self.head_lines(self.evidence()[-1]))
        self.assertEqual(self.calls(), ["all", "all"])

    def test_without_a_timeout_rule_a_failure_is_a_failure(self):
        self.plan(dependency_plan().replace(RULE, ""))
        self.body("all", timeouts("a_test.py"))
        self.assertEqual(self.swd("T1").returncode, 1)
        self.assertEqual(self.head_lines("T1-001.txt")[1:4], ["Exit: 1", "Kind: full", f"Commit: {self.head}"])
        self.assertEqual(self.calls(), ["all"])

    def test_the_failing_record_is_on_disk_while_a_rerun_runs(self):
        self.body("all", timeouts("a_test.py"))
        record = str(self.run_dir / "evidence" / "T1-001.txt")
        peek = str(self.behave / "peek.txt")
        self.body("a_test.py", f"import shutil\nshutil.copy({record!r}, {peek!r})\nprint('Tests: 3 passed')\n")
        self.assertEqual(self.swd("T1").returncode, 0)
        seen = Path(peek).read_text(encoding="utf-8")
        self.assertIn("\nExit: 1\n", seen)
        self.assertIn("\nFirst exit: 1\n", seen)
        self.assertNotIn("Rerun alone", seen)

    def test_the_lock_is_held_through_the_reruns(self):
        self.body("all", timeouts("a_test.py"))
        self.body("a_test.py", self.held())
        first = self.popen("T1")
        self.wait_for_call("a_test.py")
        second = self.popen("T2")
        self.assertEqual(second.stdout.readline().rstrip("\n"), WAITING)
        self.assertEqual(self.calls(), ["all", "a_test.py"])
        self.body("all", "print('Tests: 3 passed')\n")
        (self.behave / "release").write_text("", encoding="utf-8")
        first.communicate()
        second.communicate()
        self.assertEqual((first.returncode, second.returncode), (0, 0))

    def test_files_changed_by_a_rerun_make_the_run_not_count(self):
        self.body("all", timeouts("a_test.py"))
        self.body("a_test.py", "with open('a.py', 'w') as f:\n    f.write('two')\nprint('Tests: 3 passed')\n")
        result = self.swd("T1")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        record = self.records("T1")[0]
        self.assertEqual(record["exit"], 0)
        self.assertFalse(run_evidence.passed(record))

    def test_a_change_that_a_later_rerun_puts_back_still_makes_the_run_not_count(self):
        self.body("all", timeouts("a_test.py", "b_test.py"))
        for change in ("with open('a.py', 'w') as f:\n    f.write('two')\n", "os.remove('a.py')\nos.mkdir('a.py')\n"):
            with self.subTest(change=change):
                self.body("a_test.py", change + "print('Tests: 3 passed')\n")
                self.body("b_test.py", "if os.path.isdir('a.py'):\n    os.rmdir('a.py')\n"
                                       "with open('a.py', 'w') as f:\n    f.write('one\\n')\nprint('Tests: 3 passed')\n")
                before = run_evidence.fingerprint(self.work, ["a.py"])
                result = self.swd("T1")
                self.assertEqual(run_evidence.fingerprint(self.work, ["a.py"]), before)   # it was put back
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("files changed while the tests ran: this run does not count", result.stdout)
                record = self.records("T1")[-1]
                self.assertEqual((record["exit"], record["files"]), (0, before))
                self.assertFalse(run_evidence.passed(record))

    def test_a_command_the_time_limit_killed_is_not_rerun(self):
        self.body("all", timeouts("a_test.py").replace("sys.exit(1)", "time.sleep(8)"))
        child = ("import importlib.util, sys\n"
                 f"spec = importlib.util.spec_from_file_location('swd_test', {str(SCRIPT)!r})\n"
                 "module = importlib.util.module_from_spec(spec)\n"
                 "spec.loader.exec_module(module)\n"
                 "module.TIMEOUT_SECONDS = 3\n"
                 f"sys.exit(module.main(['swd-test.py', {str(self.run_dir)!r}, 'T1']))\n")
        result = subprocess.run([sys.executable, "-c", child], capture_output=True, text=True, encoding="utf-8",
                                env=parallel_env("none"))
        self.assertEqual(result.returncode, 124, result.stdout + result.stderr)
        self.assertEqual(self.head_lines("T1-001.txt")[1:4], [
            "Exit: 124", "Kind: full", "Timeout rerun: not tried, the whole command was killed"])
        self.assertEqual(self.calls(), ["all"])

    def test_a_command_ended_by_a_signal_or_that_could_not_run_is_not_rerun(self):
        # 'timeout' exits 124 when it killed the runner and 125 when it could not run; a shell reports a signal as 139.
        endings = [(f"sys.exit({code})", code) for code in (124, 125, 126, 127, 139)]
        if os.name != "nt":
            endings.append(("os.kill(os.getpid(), 9)", -9))
            self.plan(dependency_plan().replace("Check: `sh", "Check: `exec sh"))  # no shell left to turn -9 into 137
        for ending, code in endings:
            with self.subTest(code=code):
                self.body("all", timeouts("a_test.py").replace("sys.exit(1)", ending))
                result = self.swd("T1")
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(self.head_lines(self.evidence()[-1])[1:4], [
                    f"Exit: {code}", "Kind: full",
                    "Timeout rerun: not tried, the command was ended by a signal or could not run"])
        self.assertEqual(self.calls(), ["all"] * len(endings))

    def test_the_highest_ordinary_exit_code_is_still_rerun(self):
        self.body("all", timeouts("a_test.py").replace("sys.exit(1)", "sys.exit(123)"))
        self.assertEqual(self.swd("T1").returncode, 0)
        self.assertEqual(self.head_lines("T1-001.txt")[1:4], ["Exit: 0", "Kind: full", "First exit: 123"])

    def test_a_timeout_on_the_other_stream_does_not_excuse_the_last_failure(self):
        out = "Tests: 1 failed, 2 passed\nFAIL a_test.py\n  x adds"
        for end, err in (("\n", "Exceeded timeout of 5 ms\n"), ("", "\n\nExceeded timeout of 5 ms\n")):
            with self.subTest(end=end, err=err):
                self.body("all", f"sys.stdout.write({out + end!r})\nsys.stderr.write({err!r})\nsys.exit(1)\n")
                result = self.swd("T1")
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                name = self.evidence()[-1]
                self.assertEqual(self.head_lines(name)[1:4], [
                    "Exit: 1", "Kind: full", "Timeout rerun: not tried, 1 of 1 failures is not a timeout"])
                text = (self.run_dir / "evidence" / name).read_text(encoding="utf-8")
                self.assertEqual(text.split("\n---\n", 1)[1], out + end + err)  # nothing of the script's own
        self.assertEqual(self.calls(), ["all", "all"])

    def test_timeouts_reported_on_standard_error_are_rerun(self):
        self.body("all", "print('some log')\nsys.stdout = sys.stderr\n" + timeouts("a_test.py"))
        self.assertEqual(self.swd("T1").returncode, 0)
        self.assertEqual(self.calls(), ["all", "a_test.py"])


class OlderRunTest(DependencyRun):
    """No marker: the same plan lines change nothing, and git is never asked (the worktree is not a repository)."""
    marked = False

    def test_the_record_is_byte_for_byte_what_it_was(self):
        self.body("all", timeouts("a_test.py"))
        for label in ("T1", "wave-1", "final"):
            with self.subTest(label=label):
                result = self.swd(label)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                text = (self.run_dir / "evidence" / f"{label}-001.txt").read_text(encoding="utf-8")
                self.assertEqual(re.sub(r"(?m)^When: .*$", "When: X", text),
                                 "Command: sh run.sh all\nExit: 1\nWhen: X\n---\nFAIL a_test.py\n  x adds\n"
                                 "    Exceeded timeout of 5 ms\nTests: 1 failed, 2 passed\n")
        self.assertEqual(self.calls(), ["all"] * 3)

    def test_a_plan_changed_since_its_seal_still_runs(self):
        check_run.seal_plan(self.run_dir)
        with open(self.run_dir / "plan.md", "a", encoding="utf-8") as f:
            f.write("\nchanged\n")
        self.assertEqual(self.swd("T1").returncode, 0)
        self.assertEqual(self.head_lines("T1-001.txt"), ["Command: sh run.sh all", "Exit: 0"])

    def test_a_checkpoint_is_refused(self):
        self.assertRefused(self.swd("checkpoint"), "this run goes by waves: use wave-<n>")

    def test_a_focused_run_is_refused_even_with_a_template_in_the_plan(self):
        # Its record would have no 'Kind:' line and so count as a full Check.
        self.assertRefused(self.swd("T1", "--focused", "a_test.py"),
                           "the plan has no Focused command for T1: run the full Check")


if __name__ == "__main__":
    unittest.main()
