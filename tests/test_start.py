"""Tests for check_run.py --start, the gate before every builder dispatch. Run from the repo root:
python3 -m unittest tests.test_start"""
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
SCRIPT = TESTS.parent / "scripts" / "check_run.py"
sys.path[:0] = [str(TESTS), str(TESTS.parent / "scripts")]

import check_run  # noqa: E402
from test_check_run import commit, git, replace  # noqa: E402  (functions only: its test classes must not run twice)

HELD = "a checkpoint is due and {} task commits have none: start nothing new until it has run"
RUN_FIRST = "a checkpoint is due and nothing is being edited: run swd-test.py <run> checkpoint first"
LEDGER_LINE = ("ledger.md line {}: expected '| <task id> | <role> | <status> | <attempts> |' with a task of plan.md, "
               "the header or the separator")
NO_TREE = "decisions.md: the worktree {} is not the top of a git work tree on the branch {}"
BUSY = "another check_run.py --start of this run is working: run this one again once it has answered"
WAITS = "{}'s Check waits to run again without the uncommitted changes of {}: start nothing new until it has"
# (id, wave, files, depends)
TASKS = (("T1", 1, "a.py", "none"), ("T2", 1, "b.py", "none"), ("T3", 2, "c.py", "T2"))
# For the checkpoint rules: a chain behind T1, and tasks that depend on nothing.
CHAIN = (("T1", 1, "a.py", "none"), ("T2", 2, "b.py", "T1"), ("T3", 3, "c.py", "T2"), ("T4", 1, "d.py", "none"),
         ("T5", 1, "e.py", "none"), ("T6", 1, "f.py", "none"), ("T7", 1, "g.py", "none"))
# T2 builds on T1's file.
SHARED = (("T1", 1, "a.py", "none"), ("T2", 2, "a.py, b.py", "T1"), ("T3", 1, "c.py", "none"))

# A process that holds the run's start lock until it is killed.
HOLDER = """import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import check_run
with check_run.start_lock(Path(sys.argv[2])) as refused:
    print(refused, flush=True)
    time.sleep(60)
"""
# --start on a file system without lock support.
NO_LOCKS = """import errno, os, sys
sys.path.insert(0, sys.argv[1])
import check_run
def fail(*args):
    raise OSError(errno.EINVAL, "no lock support")
if os.name == "nt":
    import msvcrt
    msvcrt.locking = fail
else:
    import fcntl
    fcntl.flock = fail
sys.exit(check_run.main(["--start", "T1", sys.argv[2]]))
"""
# --start on a disk that is full once a file has argv[3] bytes.
FULL_DISK = """import resource, sys
sys.path.insert(0, sys.argv[1])
import check_run
resource.setrlimit(resource.RLIMIT_FSIZE, (int(sys.argv[3]), resource.RLIM_INFINITY))
sys.exit(check_run.main(["--start", "T1", sys.argv[2]]))
"""


class StartCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def make(self, tasks=TASKS, mode="production", marked=True):
        """A sealed run with nothing started, in a repo whose base commit an earlier run's T2 made."""
        self.repo = Path(tempfile.mkdtemp(dir=self._tmp.name))
        self.run_dir = self.repo / ".swd" / "runs" / "2026-11-12-demo"
        self.run_dir.mkdir(parents=True)
        self.tasks = {t[0]: t for t in tasks}
        marker = "Schedule: by dependency\n" if marked else ""
        body = "".join(f"### {i}: thing\n- Role: backend-engineer\n- Wave: {w}\n- Files: {f}\n- Depends: {d}\n\n"
                       for i, w, f, d in tasks)
        self.write("plan.md", f"# Plan\n\n{marker}Test command: `true`\n\n## Tasks\n\n{body}")
        self.write("spec.md", f"# Spec\n\nMode: {mode}\n")
        self.write("ledger.md", "| Task | Role | Status | Attempts |\n|---|---|---|---|\n"
                   + "".join(f"| {t[0]} | backend-engineer | todo | 0 |\n" for t in tasks))
        git(self.repo, "init", "-q")
        git(self.repo, "symbolic-ref", "HEAD", "refs/heads/swd/demo")
        commit(self.repo, "T2: an earlier run's task", ["old.py"])
        self.base = self.head()
        self.write("decisions.md", f"Base commit: {self.base}\nBranch: swd/demo\nWorktree: {self.repo}\n")
        check_run.seal_plan(self.run_dir)

    def write(self, name, text):
        (self.run_dir / name).write_text(text, encoding="utf-8")

    def read(self, name):
        return (self.run_dir / name).read_text(encoding="utf-8")

    def head(self):
        return subprocess.run(["git", "-C", str(self.repo), "rev-parse", "HEAD"], capture_output=True, text=True,
                              encoding="utf-8", check=True).stdout.strip()

    def log(self, *lines):
        with open(self.run_dir / "activity.md", "a", encoding="utf-8", newline="\n") as f:
            f.write("".join(f"- 10:00:00 {line}\n" for line in lines))

    def row(self, task, status, attempts):
        text = re.sub(rf"(?m)^\| {task} \|.*$", f"| {task} | backend-engineer | {status} | {attempts} |",
                      self.read("ledger.md"))
        self.write("ledger.md", text)

    def edit(self, name):
        with open(self.repo / name, "a", encoding="utf-8") as f:
            f.write("edit\n")

    def committed(self, task):
        """The task as the principal leaves it once it is through: its commit, its row done, its builder back."""
        files = [name.strip() for name in self.tasks[task][2].split(",")]
        commit(self.repo, f"{task}: thing", files)
        self.row(task, "done", 1)
        self.log(f"return {task}")

    def record(self, label, code=0, other="{}", kind=None, at=None, files="1" * 64):
        """The next record of a label, as swd-test.py writes one in a marked run."""
        folder = self.run_dir / "evidence"
        folder.mkdir(exist_ok=True)
        number = len(list(folder.glob(f"{label}-*.txt"))) + 1
        lines = [f"Command: x\nExit: {code}\nWhen: now\nKind: {kind or ('suite' if label == 'checkpoint' else 'full')}",
                 f"Commit: {at or self.head()}"]
        if files:
            lines.append(f"Files: {files}\nFiles after: {files}")
        lines.append(f"Other edits: {other}\n---\noutput\n")
        (folder / f"{label}-{number:03d}.txt").write_text("\n".join(lines), encoding="utf-8")

    def env(self, cap="none", queue=None):
        env = {**{k: v for k, v in os.environ.items() if k != "SWD_UNATTENDED"}, "SWD_PARALLEL": cap}
        return env if queue is None else {**env, "SWD_UNATTENDED": queue}

    def cli(self, *args, cap="none", queue=None):
        return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, encoding="utf-8",
                              env=self.env(cap, queue), timeout=30)   # no report may make it hang

    def files(self):
        """Every file of the run folder but the lock, with its bytes."""
        return {p: p.read_bytes() for p in self.run_dir.rglob("*") if p.is_file() and p.name != "start.lock"}

    def start(self, task, cap="none", queue=None, added=()):
        """(exit code, printed lines) of --start. decisions.md must gain the added lines and no other, '#' standing for
        the digest of a report; a refusal must leave every other file of the run folder as it was."""
        before = self.files()
        result = self.cli("--start", task, str(self.run_dir), cap=cap, queue=queue)
        self.assertEqual(result.stderr, "")
        after = self.files()
        decisions = self.run_dir / "decisions.md"
        old, new = before.pop(decisions), after.pop(decisions)
        self.assertTrue(new.startswith(old), result.stdout)
        gained = re.sub(r"(?m)^(Failed part: .*?, )[0-9a-f]{12}: ", r"\1#: ", new[len(old):].decode("utf-8"))
        self.assertEqual(gained, "".join(line + "\n" for line in added), result.stdout)
        if result.returncode:
            self.assertEqual(after, before, result.stdout)
        return result.returncode, result.stdout.splitlines()

    def assertStarts(self, task, state="not due", attempt=1, **how):
        self.assertEqual(self.start(task, **how), (0, [f"{task} may start"]))
        line = self.read("activity.md").split("\n")[-2]
        end = f", checkpoint {state}" if state else ""
        self.assertRegex(line, rf"^- \d\d:\d\d:\d\d start {task} backend-engineer attempt {attempt}{re.escape(end)}$")

    def assertRefused(self, task, *reasons, **how):
        self.assertEqual(self.start(task, **how), (1, list(reasons)))


class DependencyTest(StartCase):
    def test_a_later_wave_starts_while_an_earlier_one_is_still_being_built(self):
        self.make()
        self.assertStarts("T1")
        self.row("T1", "in-progress", 1)
        self.committed("T2")
        self.assertStarts("T3", "due, 1 uncovered")

    def test_a_dependency_must_be_committed(self):
        self.make()
        refused = "T3 depends on T2, which is not committed: "
        for status in ("todo", "in-progress", "in-review", "blocked"):
            self.row("T2", status, 0)
            self.assertRefused("T3", refused + f"its ledger row is {status}")
        self.row("T2", "done", 1)   # the base commit is an earlier run's 'T2:'
        self.assertRefused("T3", refused + "no 'T2:' commit since the base")
        commit(self.repo, "T2: thing", ["b.py"])
        self.edit("b.py")
        self.assertRefused("T3", refused + "uncommitted changes in b.py")

    def test_a_dependency_being_fixed_again_is_not_committed(self):
        self.make()
        self.committed("T2")
        self.log("start T2 backend-engineer attempt 2")   # the ledger row is changed right after
        self.assertRefused("T3", "T3 depends on T2, which is not committed: it is being built")

    def test_a_task_that_changed_nothing_is_committed_by_an_empty_commit(self):
        self.make()
        git(self.repo, "commit", "--allow-empty", "-m", "T2: nothing to change")
        self.row("T2", "done", 1)
        self.record("checkpoint")
        self.assertStarts("T3", "covered by checkpoint-001")


class SharedFileTest(StartCase):
    def test_a_fix_is_refused_beside_a_task_sharing_its_file(self):
        self.make(SHARED)
        self.committed("T1")
        shares = "T1 shares a.py with T2, which "
        for status in ("in-progress", "in-review"):
            self.row("T2", status, 1)
            self.assertRefused("T1", shares + f"is {status}")
        self.row("T2", "todo", 1)
        self.log("dispatch T2 backend-engineer")
        self.assertRefused("T1", shares + "is being built")
        self.log("return T2")
        self.edit("b.py")   # any uncommitted file of T2, the shared one or not
        self.assertRefused("T1", shares + "has uncommitted changes")

    def test_a_task_that_shares_no_file_is_not_held_by_one_being_worked_on(self):
        self.make(SHARED)
        self.row("T1", "in-review", 1)
        self.edit("a.py")
        self.assertStarts("T3")

    def test_a_resumed_task_is_not_held_by_its_own_edits_in_a_shared_file(self):
        self.make(SHARED)
        self.committed("T1")
        self.log("start T2 backend-engineer attempt 1", "resume after a crash")
        self.row("T2", "todo", 1)
        self.edit("a.py")
        self.assertStarts("T2", "due, 1 uncovered", attempt=2)


class CapTest(StartCase):
    def test_agents_of_any_kind_count_and_resume_frees_the_places(self):
        self.make()
        self.log("dispatch final code-reviewer and security-reviewer")
        working = "final code-reviewer, final security-reviewer"
        self.assertRefused("T1", f"the cap is 2 and 2 agents are working: {working}", cap="2")
        self.log("resume after a crash")
        self.assertStarts("T1", cap="2")

    def test_the_first_of_two_starts_takes_the_last_place(self):
        self.make()
        self.assertStarts("T1", cap="1")
        self.assertRefused("T2", "the cap is 1 and 1 agents are working: T1 backend-engineer", cap="1")
        self.log("return T1")
        self.assertStarts("T2", cap="1")

    def test_a_task_with_an_agent_still_on_it_is_refused(self):
        self.make()
        self.log("dispatch T1 code-reviewer, security-reviewer")
        self.assertRefused("T1", "T1 is still being worked on: code-reviewer, security-reviewer")


class CheckpointTest(StartCase):
    def test_tasks_that_depend_on_nothing_make_none_due(self):
        self.make(CHAIN)
        self.committed("T4")
        self.committed("T5")
        self.row("T2", "done", 1)   # not committed, so T3's dependencies are not: nothing builds on unchecked work
        self.assertStarts("T6")

    def test_one_that_could_have_run_holds_first_starts_only(self):
        self.make(CHAIN)
        self.committed("T1")
        for task in ("T2", "T4"):
            self.assertRefused(task, RUN_FIRST)
        self.row("T4", "in-progress", 1)   # a fix or a resumed task is never held
        self.assertStarts("T4", "due, 1 uncovered")

    def test_a_task_started_before_is_not_held_though_its_row_was_never_changed(self):
        self.make(CHAIN)
        self.log("start T4 backend-engineer attempt 1", "return T4")
        self.committed("T1")
        self.assertStarts("T4", "due, 1 uncovered", attempt=2)

    def test_under_the_bound_it_holds_nothing_while_something_is_being_edited(self):
        self.make(CHAIN)
        self.assertStarts("T6")
        self.row("T6", "in-progress", 1)
        self.committed("T1")
        self.committed("T4")
        self.assertStarts("T2", "due, 2 uncovered")
        self.log("return T2")
        self.committed("T5")
        self.assertRefused("T7", HELD.format(3))   # past the bound every first start is held

    def test_both_halves_of_the_bound_are_named(self):
        self.make(CHAIN)
        for task in ("T1", "T4", "T5"):
            self.committed(task)
        self.assertRefused("T2", RUN_FIRST, HELD.format(3))

    def test_an_unowned_file_still_counts_as_being_edited(self):
        self.make(CHAIN)
        self.committed("T1")
        self.edit("stray.txt")
        self.assertStarts("T2", "due, 1 uncovered")

    def test_a_passing_one_covers_the_commits_before_it(self):
        self.make(CHAIN)
        self.committed("T1")
        self.record("checkpoint")
        self.assertStarts("T2", "covered by checkpoint-001")
        self.log("return T2")
        self.committed("T2")   # not covered: it came after
        self.assertRefused("T3", RUN_FIRST)
        self.record("checkpoint")
        self.assertStarts("T3", "covered by checkpoint-002")

    def test_a_fix_of_covered_work_makes_one_due_again(self):
        self.make(CHAIN)
        self.committed("T1")
        self.record("checkpoint")
        commit(self.repo, "T1: fix", ["a.py"])
        self.assertRefused("T2", RUN_FIRST)

    def test_a_failed_one_on_this_commit_holds_nothing(self):
        self.make(CHAIN)
        for task in ("T1", "T4", "T5"):
            self.committed(task)
        self.record("checkpoint", code=1)
        self.assertStarts("T2", "failed")

    def test_a_failed_one_on_an_older_commit_is_due(self):
        self.make(CHAIN)
        self.record("checkpoint", code=1)
        self.committed("T4")
        self.assertRefused("T6", RUN_FIRST)   # due even with no dependent task waiting

    def test_a_record_that_cannot_count_as_passing_covers_nothing(self):
        for name, extra in (("no Files line", {"files": None}), ("a commit of no run", {"at": "f" * 40})):
            with self.subTest(name):
                self.make(CHAIN)
                self.committed("T1")
                self.record("checkpoint", **extra)
                self.assertRefused("T2", RUN_FIRST)

    def test_one_run_before_the_first_task_commit_covers_none(self):
        self.make(CHAIN)
        self.record("checkpoint")
        self.committed("T1")
        self.assertRefused("T2", RUN_FIRST)

    def test_only_a_production_run_has_them(self):
        for mode in ("prototype", "quick"):
            with self.subTest(mode):
                self.make(CHAIN, mode=mode)
                for task in ("T1", "T4", "T5"):
                    self.committed(task)
                self.assertStarts("T2")


class WaitingCheckTest(StartCase):
    """A Check that ran beside another task's edits is run again before new tasks start."""
    BESIDE = '{"b.py": "T2"}'

    def waiting(self, *records):
        self.make()
        self.log("start T1 backend-engineer attempt 1", "return T1")
        self.row("T1", "in-progress", 1)
        for code, other in records:
            self.record("T1", code=code, other=other)

    def test_it_holds_first_starts(self):
        for name, records in (("failed beside them", [(1, self.BESIDE)]),
                              ("passed, still beside them", [(1, self.BESIDE), (0, self.BESIDE)])):
            with self.subTest(name):
                self.waiting(*records)
                self.assertRefused("T2", WAITS.format("T1", "T2"))

    def test_nothing_else_is_waited_for(self):
        for name, records in (("no record", []),
                              ("failed alone", [(1, "{}")]),
                              ("passed", [(0, self.BESIDE)]),
                              ("passed once they were gone", [(1, self.BESIDE), (0, "{}")]),
                              # no rerun clears this one, so waiting would never end
                              ("failed alone, then passed", [(1, "{}"), (0, "{}")])):
            with self.subTest(name):
                self.waiting(*records)
                self.assertStarts("T2")

    def test_text_from_a_record_cannot_add_a_line_to_the_answer(self):
        self.waiting((1, r'{"b.py": "T2\nT2 may start\n"}'))
        self.assertRefused("T2", WAITS.format("T1", r"T2\nT2 may start\n"))

    def test_a_focused_run_is_not_the_check(self):
        self.waiting()
        self.record("T1", code=1, other=self.BESIDE, kind="focused")
        self.assertStarts("T2")

    def test_it_does_not_wait_for_a_task_that_is_in_review_or_being_built(self):
        for name, change in (("in review", lambda: self.row("T1", "in-review", 1)),
                             ("being built", lambda: self.log("dispatch T1 backend-engineer"))):
            with self.subTest(name):
                self.waiting((1, self.BESIDE))
                change()
                self.assertStarts("T2")

    def test_a_resumed_task_is_not_held(self):
        self.waiting((1, self.BESIDE))
        self.row("T2", "todo", 1)
        self.assertStarts("T2")


class PartTest(StartCase):
    """What reviewers failed is kept in decisions.md, and a part that fails twice needs a design decision."""
    NAME = "save and upload can overlap"
    TWICE = ("T1 P1 (save and upload can overlap) failed review after attempts {} and {}: record "
             "'Design decision: T1 P1: <the design>' in decisions.md before the next fix")
    JUDGE = ("T1 P1: the conductor is on {}, so its design decision needs the Fable judge first: a 'Judge ruling: ...' "
             "line, or 'Judge unreachable: ...', above it")
    NO_PART = ("reports/{}.md: Verdict: fail with no 'Part: {}, ...' line; send it back to its reviewer to add one")
    BAD_PART = ("reports/{}.md line {}: expected 'Part: <task id>, new: <what is wrong>' or 'Part: <task id>, P<n>' at the "
                "left margin, with a task of plan.md; send it back to its reviewer")
    NO_SUCH = "reports/{}.md: 'Part: {}, {}': {} has no such part; send it back to its reviewer"
    VERDICTS = "reports/{}.md: needs exactly one Verdict line, found {}"
    DECIDED = "Design decision: T1 P1: one queue owns both writes"
    clock = 10 ** 18

    def make(self, *args, conductor="Fable 5.2", **kwargs):
        super().make(*args, **kwargs)
        self.write("decisions.md", f"Conductor: {conductor}\n" + self.read("decisions.md"))

    def report(self, name, *lines, verdict="Verdict: fail"):
        """A checker report, written later than every one before it."""
        folder = self.run_dir / "reports"
        folder.mkdir(exist_ok=True)
        path = folder / f"{name}.md"
        path.write_bytes("\n".join([verdict, "", "## Findings", "- high, a.py:1: it is wrong. Change it.", *lines, ""])
                         .encode("utf-8"))
        PartTest.clock += 1000   # one Windows file time tick is 100
        os.utime(path, ns=(self.clock, self.clock))

    def decide(self, *lines):
        with open(self.run_dir / "decisions.md", "a", encoding="utf-8", newline="\n") as f:
            f.write("".join(line + "\n" for line in lines))

    def failed(self, attempt, part="P1", name=NAME, task="T1", report="T1-code-reviewer"):
        return f"Failed part: {task} {part}, attempt {attempt}, reports/{report}.md, #: {name}"

    def attempt(self, number, task="T1", **how):
        """The task's builder is sent out and comes back."""
        self.assertStarts(task, attempt=number, **how)
        self.log(f"return {task}")

    def failed_twice(self, **how):
        self.make(**how)
        self.attempt(1)
        self.report("T1-code-reviewer", f"Part: T1, new: {self.NAME}")
        self.attempt(2, added=[self.failed(1)])
        self.report("T1-code-reviewer", "Part: T1, P1")

    def test_one_failure_is_recorded_once_and_holds_nothing(self):
        self.make()
        self.attempt(1)
        self.report("T1-code-reviewer", f"Part: T1, new: {self.NAME}")
        self.log("dispatch T2 judge")
        self.assertRefused("T1", "the cap is 1 and 1 agents are working: T2 judge", cap="1", added=[self.failed(1)])
        self.log("return T2 judge")
        for number in (2, 3):   # the same report, still on disk, is never a second failure
            self.attempt(number)

    def test_a_second_failure_needs_a_design_decision(self):
        self.failed_twice()
        self.decide(self.DECIDED)   # too early: it stands above the second failure
        self.assertRefused("T1", self.TWICE.format(1, 2), added=[self.failed(2)])
        self.assertStarts("T2")   # another task is not held by it
        for line in ("Design decision: T1 P1:", "Design decision: T1 P1: TBD", "Design decision: T1 P2: x", "Design decision: T2 P1: x",
                     "Design decision: T1 P11: x", "    " + self.DECIDED, "- " + self.DECIDED, "note\u2028" + self.DECIDED):
            with self.subTest(line):
                self.decide(line)
                self.assertRefused("T1", self.TWICE.format(1, 2))
        self.decide(self.DECIDED)
        self.attempt(3)

    def test_a_part_that_fails_passes_and_fails_again(self):
        self.failed_twice()
        self.report("T1-code-reviewer", verdict="Verdict: pass")
        self.attempt(3)
        self.report("T1-security-reviewer", "Part: T1, P1")
        self.assertRefused("T1", self.TWICE.format(1, 3), added=[self.failed(3, report="T1-security-reviewer")])

    def test_two_reviewers_in_one_round_are_one_failure(self):
        self.make()
        self.attempt(1)
        self.report("T1-code-reviewer", f"Part: T1, new: {self.NAME}", "Part: T1, new: no test")
        self.report("T1-security-reviewer", "Part: T1, P1")
        self.attempt(2, added=[self.failed(1), self.failed(1, "P2", "no test"), self.failed(1, report="T1-security-reviewer")])

    def test_a_late_report_of_the_same_round_is_not_a_failure_after_the_decision(self):
        self.failed_twice()
        self.assertRefused("T1", self.TWICE.format(1, 2), added=[self.failed(2)])
        self.decide(self.DECIDED)
        self.report("T1-security-reviewer", "Part: T1, P1")
        self.attempt(3, added=[self.failed(2, report="T1-security-reviewer")])

    def test_a_report_written_again_is_collected_again(self):
        self.failed_twice()
        self.assertRefused("T1", self.TWICE.format(1, 2), added=[self.failed(2)])
        self.decide(self.DECIDED)
        self.attempt(3)
        self.report("T1-code-reviewer", "Part: T1, P1")   # word for word the report of the round before
        self.attempt(4, added=[self.failed(3)])

    def test_the_same_words_are_the_same_part(self):
        self.make()
        self.attempt(1)
        self.report("T1-code-reviewer", f"Part: T1, new: {self.NAME}", f"Part: T1, new: {self.NAME}")
        self.attempt(2, added=[self.failed(1)])
        self.report("T1-code-reviewer", f"Part: T1, new:   {self.NAME} ")
        self.assertRefused("T1", self.TWICE.format(1, 2), added=[self.failed(2)])

    def test_a_part_with_its_decision_is_recorded_and_not_held(self):
        self.failed_twice()
        self.assertRefused("T1", self.TWICE.format(1, 2), added=[self.failed(2)])
        self.decide(self.DECIDED)
        self.attempt(3)
        for number in (4, 5):   # what follows the decision is the playbook's rule
            self.report("T1-code-reviewer", "Part: T1, P1")
            self.attempt(number, added=[self.failed(number - 1)])
        self.report("T1-code-reviewer", "Part: T1, new: no test")
        self.attempt(6, added=[self.failed(5, "P2", "no test")])
        self.report("T1-code-reviewer", "Part: T1, P2")   # each part needs its own
        self.assertRefused("T1", self.TWICE.format(5, 6).replace("P1", "P2").replace(self.NAME, "no test"),
                           added=[self.failed(6, "P2", "no test")])

    def test_off_fable_the_judge_comes_before_the_decision(self):
        ruling, unreachable = "Judge ruling: one queue (reports/judge-2.md)", "Judge unreachable: quota"
        for model, queue, lines, shown in (
                ("Opus 5.6", None, [self.DECIDED], "Opus 5.6"),
                ("Opus 5.6", None, [self.DECIDED, ruling], "Opus 5.6"),   # after it is too late
                ("Opus 5.6", None, ["Judge ruling:", "Judge unreachable: none", self.DECIDED], "Opus 5.6"),
                ("Opus 5.6", None, [ruling, self.DECIDED], None),
                ("Opus 5.6", None, [unreachable, self.DECIDED], None),
                # any decision below the second failure counts, not only the first or the last
                ("Opus 5.6", None, [self.DECIDED, ruling, self.DECIDED], None),
                ("Opus 5.6", None, [self.DECIDED, "Conductor: Fable 5.2", self.DECIDED], None),
                ("Fable 5.2", None, [self.DECIDED, "Conductor: Opus 5.6", self.DECIDED], None),
                ("Opus 5.6", None, [self.DECIDED, self.DECIDED], "Opus 5.6"),
                ("Fable 5.2", None, [self.DECIDED], None),
                # the model that decided counts, whichever one the run goes on with
                ("Fable 5.2", None, [self.DECIDED, "Conductor: Opus 5.6"], None),
                ("Fable 5.2", None, ["Conductor: Opus 5.6", self.DECIDED], "Opus 5.6"),
                # a queue run's own model counts first
                ("Fable 5.2", "opus", [self.DECIDED], "a model other than Fable 5.2"),
                ("Fable 5.2", "opus", [unreachable, self.DECIDED], None),
                ("Opus 5.6", "fable", [self.DECIDED], None)):
            with self.subTest(model=model, queue=queue, lines=lines):
                self.failed_twice(conductor=model)
                self.decide("Judge ruling: an older one")   # above the second failure: about something else
                self.assertRefused("T1", self.TWICE.format(1, 2), added=[self.failed(2)], queue=queue)
                self.decide(*lines)
                if shown:
                    self.assertRefused("T1", self.JUDGE.format(shown), queue=queue)
                else:
                    self.assertStarts("T1", attempt=3, queue=queue)

    def test_a_final_report_fails_several_tasks(self):
        self.make()
        self.attempt(1)
        self.attempt(1, "T2")
        self.attempt(2, "T2")
        self.report("final-code-reviewer", "Part: T2, new: no limit", f"Part: T1, new: {self.NAME}")
        self.report("final-security-reviewer", "Part: T1, new: token in the log")
        final = "final-code-reviewer"
        self.attempt(2, added=[self.failed(2, "P1", "no limit", "T2", final), self.failed(1, "P2", report=final),
                               self.failed(1, "P3", "token in the log", report="final-security-reviewer")])
        self.report("T2-code-reviewer", "Part: T2, P1")
        self.attempt(3)   # T2's own report is collected when T2 is asked for
        self.attempt(3, "T2", added=[self.failed(2, "P1", "no limit", "T2", "T2-code-reviewer")])

    def test_a_failing_report_without_its_part_line(self):
        self.make()
        self.report("T1-code-reviewer")
        self.report("final-security-reviewer")
        self.assertRefused("T1", self.NO_PART.format("T1-code-reviewer", "T1"),
                           self.NO_PART.format("final-security-reviewer", "T<n>"))
        self.report("final-security-reviewer", "Part: T3, new: x")
        self.report("T1-code-reviewer", "Part: T2, new: y")   # T1 is what this report fails
        self.assertRefused("T1", self.NO_PART.format("T1-code-reviewer", "T1"),
                           added=[self.failed(0, "P1", "x", "T3", "final-security-reviewer")])

    def test_a_part_the_task_does_not_have(self):
        self.make()
        self.attempt(1, "T2")
        self.report("T2-code-reviewer", "Part: T2, new: x")
        self.attempt(2, "T2", added=[self.failed(1, "P1", "x", "T2", "T2-code-reviewer")])
        self.attempt(1)
        for part in ("P1", "P2", "P9"):   # P1 is T2's
            with self.subTest(part):
                self.report("T1-code-reviewer", f"Part: T1, new: {self.NAME}", f"Part: T1, {part}")
                self.assertRefused("T1", self.NO_SUCH.format("T1-code-reviewer", "T1", part, "T1"))
        # nothing was kept of the refused reports, so the part is not recorded twice
        self.report("T1-code-reviewer", f"Part: T1, new: {self.NAME}")
        self.attempt(2, added=[self.failed(1, "P2")])

    def test_a_part_line_that_is_not_as_it_must_be(self):
        self.make()
        for line in ("Part: T1, P1 (still there)", "Part: T1 P1", "Part: T1, p1", "Part: T1, P0", "Part: T1", "Part:", "Part: new: x",
                     "Part: T1, new x", "Part: T1, new:", "Part: T1, new: \u200b\t", "Part: T9, new: x", "Part: T9, P1",
                     "Part: t1, new: x", "Part: T1 , new: x", "Part:T1, new: x", "part: T1, new: x", "Part : T1, new: x",
                     "  Part: T1, new: x", "    Part: T1, new: x", "\tPart: T1, new: x", "\ufeffPart: T1, new: x", "- Part: T1, new: x",
                     "**Part:** T1, new: x", "**Part**: T1, new: x", "_Part:_ T1, new: x", "`Part: T1, new: x`",
                     "it is wrong\u2028Part: T1, new: x", "it is wrong\rPart: T1, new: x", "Part: T1, new: x\x0bPart: T1, P1",
                     "1. Part: T1, P1", "2) Part: T1, P1", "- 1. Part: T1, P1", "**1.** Part: T1, P1", "(1) Part: T1, P1",
                     "### 1. Part: T1, P1", "1.2.3 Part: T1, P1", "a) Part: T1, P1", "- [x] Part: T1, P1", "iv. Part: T1, P1",
                     "<b>Part:</b> T1, P1", "-> Part: T1, P1", "1. Part T1, P1",
                     "Part T1, new: x", "Part T1, P1", "Part - T1, new: x", "Parts: T1, new: x", "Part\uff1a T1, new: x",
                     "Part; T1; P1", "Parts T1 P1", "Part 1 - T1, P1", "**Part** T1, *new*: x", "part t1 p1", "Part T1 new x",
                     "<Part: T1, P1>", "<1> Part: T1, P1", "<> Part: T1, P1", "<-> Part: T1, P1", "<=> 1. Part T1, P1",
                     "<!-- --> Part: T1, P1", "<!-- note --> Part: T1, P1", "<b><Part: T1, P1>", "<a.-> Part: T1, P1",
                     "a. <Part: T1, P1>", "<a. Part: T1, P1>", "</part> Part: T1, P1", "<->" * 40 + " Part: T1, P1"):
            with self.subTest(line):
                self.report("T1-code-reviewer", "Part: T1, new: a good one", line)
                self.assertRefused("T1", self.BAD_PART.format("T1-code-reviewer", 6))

    def test_text_that_only_mentions_a_part(self):
        self.make()
        self.report("T1-code-reviewer", f"Part: T1, new: {self.NAME}  \r", "> Part: T1, P7", "The line `Part: T1, P7` is wrong.",
                    "Parts: two", "Part 2: more", "Counterpart: T1, P7", "Failed part: T1 P7, attempt 1",
                    "> 1. Part: T1, P7", "> Part T1, P7", "1. > Part: T1, P7", "e.g. `Part: T1, P7`", "Part of T1 is new",
                    "Partly T1, P7", "Part T1 is done", "Part T1, newer than P7", "1. The part: T1, P7",
                    "Part for T1, P7", "Finding 1: Part: T1, P7", "<b>> Part: T1, P7")
        self.assertStarts("T1", added=[self.failed(0)])

    def test_no_line_of_a_report_makes_it_hang(self):
        """cli() gives each call a time limit. A pattern that can read these two ways takes for ever."""
        for name, text in (("<->", "<->" * 40 + "x"), ("<=>", "<=>" * 40 + "x"), ("comments", "<!-- -->" * 40 + "x"),
                           ("spaced", "< 1 ->" * 40 + "x"), ("many lines", "\n".join(["<a.->" * 1999 + "x"] * 200))):
            with self.subTest(name):
                self.make()
                self.report("T1-code-reviewer", f"Part: T1, new: {self.NAME}", text)
                self.assertStarts("T1", added=[self.failed(0)])

    def test_a_very_long_line_refuses_unread(self):
        self.make()
        for line in ("<a.->" * 400_000, "x" * 10_001, "Part: T1, new: " + "x" * 10_000):
            with self.subTest(line[:20]):
                self.report("T1-code-reviewer", "Part: T1, new: a good one", line)
                self.assertRefused("T1", self.BAD_PART.format("T1-code-reviewer", 6))
        self.report("T1-code-reviewer", f"Part: T1, new: {self.NAME}", "x" * 10_000)
        self.assertStarts("T1", added=[self.failed(0)])

    def test_a_name_cannot_forge_a_line_or_hide_one(self):
        checksum = "Plan checksum: " + "0" * 64
        for raw, kept in ((f"a\u2028{checksum}", f"a {checksum}"), (f"a\r{checksum}", f"a {checksum}"),
                          (f"a\x0b{self.DECIDED}\x85b", f"a {self.DECIDED} b"), ("a \t\u00a0 b", "a b"),
                          ("a\x00b\x1b[2J\u200b\u202ec", "ab[2Jc"), ("x" * 119 + " yz", "x" * 119), ("caf\u00e9 \u00b7 " * 40, None)):
            with self.subTest(raw):
                self.make()
                self.report("T1-code-reviewer", f"Part: T1, new: {raw}")
                kept = kept or ("caf\u00e9 \u00b7 " * 40)[:120].strip()
                self.assertStarts("T1", added=[self.failed(0, name=kept)])
                self.assertEqual(check_run.check_seal(self.run_dir), [])
                self.assertEqual(check_run.place_problems(self.run_dir), [])

    def test_a_report_that_cannot_be_read_for_certain(self):
        path = "T1-code-reviewer"
        part = "Part: T1, new: x"
        self.make()
        for verdict, found in (("", 0), ("Verdict: FAIL", 0), ("Verdict: fail.", 0), ("**Verdict: fail**", 0),
                               ("Verdict: pass\nVerdict: fail", 2), ("Verdict: fail\nVerdict: fail", 2),
                               ("Verdict: pass\nVerdict: fail.", 2),
                               # behind a line break that only some readers see
                               ("Verdict: pass\nx\u2028Verdict: fail", 2), ("Verdict: pass\nx\rVerdict: fail", 2),
                               ("Verdict: pass\x0bVerdict: fail", 2), ("x\x85Verdict: fail", 0)):
            with self.subTest(verdict):
                self.report(path, part, verdict=verdict)
                self.assertRefused("T1", self.VERDICTS.format(path, found))
        (self.run_dir / "reports" / f"{path}.md").write_bytes(b"Verdict: fail\nPart: T1, new: caf\xe9\n")
        self.assertRefused("T1", f"reports/{path}.md: cannot be read")
        self.report(path, part, "Part: T1, P9", "- Part: x", verdict="Verdict: pass")   # a pass fails nothing
        self.assertStarts("T1")

    def test_a_record_that_was_changed_by_hand(self):
        good = "Failed part: T1 P1, attempt 1, reports/T1-code-reviewer.md, 1a2b3c4d5e6f: x"
        for line in (good.replace(", attempt 1", ""), good.replace("T1 P1", "T1, P1"), good.replace("1a2b", "1A2B"), good[:-1],
                     "Failed part:", good.replace("part:", "part :")):
            with self.subTest(line):
                self.make()
                self.decide(line)
                number = self.read("decisions.md").count("\n")
                self.report("T1-code-reviewer", "Part: T1, new: y")
                self.assertRefused("T1", f"decisions.md line {number}: expected 'Failed part: ...' as check_run.py --start "
                                         "writes it")
        self.make()
        self.decide("    " + good[:-1], "- Failed part: a note")   # quoted text and prose
        self.assertStarts("T1")

    def test_a_refusal_before_the_last_stage_records_nothing(self):
        self.make()
        self.report("T1-code-reviewer", f"Part: T1, new: {self.NAME}")
        self.log("dispatch")   # the attempt is counted from a log that cannot be trusted
        self.assertRefused("T1", "activity.md line 1: expected '- HH:MM:SS <event> <detail>'")

    def test_the_line_is_added_on_its_own(self):
        self.make()
        self.report("T1-code-reviewer", f"Part: T1, new: {self.NAME}")
        path = self.run_dir / "decisions.md"
        path.write_bytes(path.read_bytes() + b"- a note")   # no newline at the end
        self.assertEqual(self.cli("--start", "T1", str(self.run_dir)).stdout, "T1 may start\n")
        self.assertRegex(path.read_bytes().decode("utf-8"),
                         r"\n- a note\nFailed part: T1 P1, attempt 0, reports/T1-code-reviewer\.md, [0-9a-f]{12}: save[^\r\n]*\n\Z")

    def test_a_record_that_cannot_be_written_refuses(self):
        self.make()
        self.report("T1-code-reviewer", f"Part: T1, new: {self.NAME}")
        path = self.run_dir / "decisions.md"
        path.chmod(0o444)
        self.addCleanup(path.chmod, 0o644)
        if os.access(path, os.W_OK):
            self.skipTest("this user may write to a read-only file")
        code, lines = self.start("T1")
        self.assertEqual((code, len(lines)), (1, 1), lines)
        self.assertRegex(lines[0], r"^decisions\.md: cannot be written: .")

    def test_a_record_cut_short_by_a_full_disk_is_taken_back(self):
        try:
            import resource  # noqa: F401
        except ImportError:
            self.skipTest("no file size limit here")
        self.failed_twice()
        self.report("T1-code-reviewer", "Part: T1, new: no test", "Part: T1, P1")
        path = self.run_dir / "decisions.md"
        before = path.read_bytes()
        for room in (0, 60, 150):   # nothing fits, part of the first line, the first line and part of the second
            with self.subTest(room):
                result = subprocess.run([sys.executable, "-c", FULL_DISK, str(SCRIPT.parent), str(self.run_dir),
                                         str(len(before) + room)], capture_output=True, text=True, encoding="utf-8", env=self.env())
                self.assertEqual((result.returncode, result.stderr), (1, ""))
                self.assertRegex(result.stdout, r"\Adecisions\.md: cannot be written: [^\n]+\n\Z")
                self.assertEqual(path.read_bytes(), before)
        self.assertRefused("T1", self.TWICE.format(1, 2), added=[self.failed(2, "P2", "no test"), self.failed(2)])

    def test_a_record_cut_short_anywhere_is_completed(self):
        self.failed_twice()
        self.report("T1-code-reviewer", "Part: T1, new: no test", "Part: T1, P1")
        self.report("T1-security-reviewer", "Part: T1, new: token in the log")
        path = self.run_dir / "decisions.md"
        for end in (b"", b"- a note"):   # the file before, with and without its last line's end
            before = path.read_bytes() + end
            path.write_bytes(before)
            self.cli("--start", "T1", str(self.run_dir))
            whole = path.read_bytes()
            self.assertEqual(whole.count(b"\nFailed part: "), 4)
            for cut in range(len(before), len(whole)):
                path.write_bytes(whole[:cut])   # what a killed process leaves
                self.assertEqual(check_run.collect_parts(self.run_dir, "T1", self.tasks), [], whole[:cut])
                self.assertEqual(path.read_bytes(), whole)
            path.write_bytes(before[:len(before) - len(end)])

    def test_a_cut_line_whose_report_is_gone_refuses(self):
        self.failed_twice()
        self.cli("--start", "T1", str(self.run_dir))
        path = self.run_dir / "decisions.md"
        path.write_bytes(path.read_bytes()[:-5])
        self.report("T1-code-reviewer", "Part: T1, new: no test")
        number = self.read("decisions.md").count("\n") + 1
        self.assertRefused("T1", f"decisions.md line {number}: expected 'Failed part: ...' as check_run.py --start writes it",
                           self.TWICE.format(1, 2))   # what is left of the line still holds the task

    def test_a_recorded_report_may_name_a_task_the_plan_has_dropped(self):
        self.make()
        self.report("final-code-reviewer", "Part: T3, new: no limit", f"Part: T1, new: {self.NAME}")
        final = "final-code-reviewer"
        self.attempt(1, added=[self.failed(0, "P1", "no limit", "T3", final), self.failed(0, "P2", report=final)])
        plan = self.read("plan.md")
        self.write("plan.md", plan[:plan.index("### T3")])
        self.write("ledger.md", re.sub(r"(?m)^\| T3 .*\n", "", self.read("ledger.md")))
        check_run.seal_plan(self.run_dir)
        self.attempt(2)

    def test_an_older_run_knows_no_failed_parts(self):
        self.make(marked=False)
        self.report("T1-code-reviewer", f"Part: T1, new: {self.NAME}")
        self.report("final-code-reviewer", verdict="")
        finished = self.cli(str(self.run_dir)).stdout
        record = "Failed part: T1 P1, attempt {}, reports/T1-code-reviewer.md, 1a2b3c4d5e6f: x"
        self.decide("Failed part: a note", record.format(1), record.format(2))   # a marked run would refuse on each
        self.assertEqual(self.cli(str(self.run_dir)).stdout, finished)
        for number in (1, 2):   # a first build and a fix
            self.assertStarts("T1", None, attempt=number)
            self.log("return T1")


class OlderRunTest(StartCase):
    def test_a_wave_waits_for_the_one_before_and_its_suite(self):
        self.make(marked=False)
        wave = "T3 is in wave 2, and "
        todo = [wave + f"{t} of wave 1 is not committed: its ledger row is todo" for t in ("T1", "T2")]
        self.assertRefused("T3", *todo, wave + "there is no wave-1 run")
        self.assertStarts("T1", None)
        self.assertStarts("T2", None)   # the same wave starts together
        for task in ("T1", "T2"):
            self.row(task, "done", 1)
            self.log(f"return {task}")
        self.assertRefused("T3", *[wave + f"{t} of wave 1 is not committed: no '{t}:' commit since the base"
                                   for t in ("T1", "T2")], wave + "there is no wave-1 run")
        commit(self.repo, "W1: first wave", ["a.py", "b.py"])
        self.record("wave-1", code=1)
        self.assertRefused("T3", wave + "the last wave-1 run of the test suite did not pass")
        self.record("wave-1", files=None)
        self.assertStarts("T3", None)

    def test_a_task_commit_counts_and_prototype_asks_for_no_suite(self):
        self.make(mode="prototype", marked=False)
        commit(self.repo, "T1: thing", ["a.py"])
        self.row("T1", "done", 1)
        self.row("T2", "done", 1)
        self.assertRefused("T3", "T3 is in wave 2, and T2 of wave 1 is not committed: no 'T2:' commit since the base")
        commit(self.repo, "T2: thing", ["b.py"])
        self.assertStarts("T3", None)

    def test_it_has_no_checkpoints_and_waits_for_no_check(self):
        self.make(marked=False)
        self.row("T1", "in-progress", 1)
        self.record("T1", code=1, other='{"b.py": "T2"}')
        self.record("checkpoint", code=1, at=self.base)
        self.assertStarts("T2", None)


class RefusalTest(StartCase):
    def test_a_task_not_in_the_plan(self):
        self.make()
        self.assertRefused("T9", "T9 is not in plan.md")
        self.assertFalse((self.run_dir / "activity.md").exists())

    def test_an_unsealed_or_changed_plan_stops_the_check(self):
        self.make()
        self.row("T2", "in-progress", 1)   # a reason that must not be reached
        replace(self.run_dir / "plan.md", "c.py", "c.py, z.py")
        self.assertRefused("T3", "plan.md: changed since it was sealed; only the architect amends it, "
                                 "and the principal seals it again")
        self.write("decisions.md", f"Base commit: {self.base}\nWorktree: {self.repo}\n")
        self.assertRefused("T3", "the plan is not sealed: no 'Plan checksum:' line in decisions.md")

    def test_a_ledger_that_cannot_be_trusted(self):
        for name, change, reason in (
                ("missing", lambda: (self.run_dir / "ledger.md").unlink(), "missing ledger.md"),
                ("an unknown status", lambda: self.row("T2", "in progress", 1),
                 "ledger.md line 4: unknown status 'in progress'"),
                ("no row", lambda: replace(self.run_dir / "ledger.md", "| T2 | backend-engineer | todo | 0 |\n", ""),
                 "ledger.md: no row for T2"),
                ("two rows", lambda: self.write("ledger.md", self.read("ledger.md").replace(
                    "| T2 |", "| T2 | backend-engineer | in-review | 1 |\n| T2 |")), "ledger.md: T2 has 2 rows"),
                ("a row behind a hidden break", lambda: self.write("ledger.md", self.read("ledger.md").replace(
                    "| T3 |", "| T2 | backend-engineer | in-review | 1 |\u2028| T3 |")), "ledger.md: T2 has 2 rows")):
            with self.subTest(name):
                self.make()
                change()
                self.assertRefused("T1", reason)

    def test_a_ledger_line_that_is_not_recognised(self):
        row = "backend-engineer | in-review | 1 |"
        lines = ("T2 | in-review | 1", f"T2 | {row}", f"| T2 | {row[:-2]}", f"|| T2 | {row}", f"| T2 | {row} |",
                 "| T2 | in-review | 1 |", f"T2 {row}", "text", "# Ledger", "<!-- T2 in-review -->", "|",
                 # an id that is not exactly one of the plan's
                 f"| t2 | {row}", f"| **T2** | {row}", f"| `T2` | {row}", f"| T2\u200b | {row}", f"| T2: thing | {row}",
                 f"| T02 | {row}", f"| T9 | {row}",
                 # rows whose first cell alone looks like the header or the separator
                 f"| Task | {row}", f"| | {row}", f"| - | {row}", "| Task | Role | Status |", "|---|---|", "---",
                 "| | | | |", "| : | : | : | : |")
        for marked in (True, False):
            self.make(SHARED, marked=marked)
            good = self.read("ledger.md")
            for line in lines:
                with self.subTest(line, marked=marked):
                    self.rewrite("ledger.md", good + "\n" + line + "\n")
                    self.assertRefused("T1", LEDGER_LINE.format(7))
                    self.rewrite("ledger.md", line + "\n" + good)
                    self.assertRefused("T1", LEDGER_LINE.format(1))

    def test_every_unrecognised_ledger_line_is_named_once_beside_the_other_problems(self):
        self.make()
        self.write("ledger.md", self.read("ledger.md").replace("| T2 | backend-engineer | todo |", "| T2 | todo |")
                   + "text\n| T3 | backend-engineer | paused | x |\n")
        self.assertRefused("T1", LEDGER_LINE.format(4), LEDGER_LINE.format(6), "ledger.md line 7: unknown status 'paused'",
                           "ledger.md line 7: Attempts must be a number, got 'x'", "ledger.md: T3 has 2 rows")

    def test_a_padded_ledger_is_read(self):
        self.make()
        self.write("ledger.md", "\n| Task | Role             | Status | Attempts |\n| :--- | :---: | --- | ---: |\n\n"
                                "|T1|backend-engineer|todo|0|\n  | T2   | backend-engineer | todo   | 0        |  \n"
                                "| T3 | backend-engineer | todo | 0 |\n \t\n")
        self.assertStarts("T1")

    def test_a_mode_that_cannot_be_read_does_not_read_as_not_production(self):
        refused = "spec.md: needs a line 'Mode: quick', 'Mode: prototype' or 'Mode: production'"
        for marked in (True, False):
            for name, change in (("missing", lambda: (self.run_dir / "spec.md").unlink()),
                                 ("a bad value", lambda: self.write("spec.md", "# Spec\n\nMode: Production\n"))):
                with self.subTest(name, marked=marked):
                    self.make(marked=marked)
                    change()
                    self.assertRefused("T1", refused)

    def test_a_second_mode_line(self):
        for second in ("Mode: production", "Mode: whatever"):
            with self.subTest(second):
                self.make()
                self.write("spec.md", f"# Spec\n\nMode: prototype\n{second}\n")
                self.assertRefused("T1", "spec.md: needs exactly one line 'Mode: quick', 'Mode: prototype' or "
                                         "'Mode: production', found 2")

    def damaged(self, line, marked=True):
        self.make(marked=marked)
        (self.run_dir / "activity.md").write_bytes(b"- 10:00:00 ruling carry on\n\n" + line.encode("utf-8") + b"\n")

    def test_an_activity_line_that_would_be_skipped(self):
        for line in ("- 10:00 dispatch T2 backend-engineer", "10:00:00 dispatch T2 backend-engineer",
                     " - 10:00:00 dispatch T2 backend-engineer", "- 10:00:00 Dispatch T2 backend-engineer",
                     "- 10:00:00 dispatch: T2 backend-engineer", "- 10:00:00 dispatch\tT2 backend-engineer",
                     "\ufeff- 10:00:00 dispatch T2 backend-engineer", "text",
                     # well-formed, but they would take no place
                     "- 10:00:00 dispatch", "- 10:00:00 dispatch ,\u00a0", "- 10:00:00 start", "- 10:00:00 start T2",
                     "- 10:00:00 start T2 Backend-engineer attempt 1", "- 10:00:00 start backend-engineer T2 attempt 1"):
            with self.subTest(line):
                self.damaged(line)
                self.assertRefused("T1", "activity.md line 3: expected '- HH:MM:SS <event> <detail>'", cap="1")

    def test_an_activity_line_with_a_hidden_break(self):
        for mark in "\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029":
            for line in (f"- 10:00:00 ruling x{mark}- 10:00:00 resume", f"- 10:00:00 dispatch T2 judge{mark}", mark):
                with self.subTest(line=line):
                    self.damaged(line)
                    self.assertRefused("T1", "activity.md line 3: holds a carriage return or another hidden line "
                                             "separator", cap="1")

    def test_an_older_run_reads_its_activity_log_as_before(self):
        for line in ("- 10:00 dispatch T2 backend-engineer", "- 10:00:00 ruling x\r"):
            with self.subTest(line):
                self.damaged(line, marked=False)
                self.assertStarts("T1", None)

    def test_an_activity_log_that_cannot_be_read_does_not_read_as_no_agents(self):
        self.make()
        (self.run_dir / "activity.md").write_bytes(b"- 10:00:00 dispatch T2 backend-engineer \xff\n")
        self.assertRefused("T1", "activity.md: cannot be read")

    def test_history_that_cannot_be_read(self):
        for name, base in (("no base line", ""), ("not a commit id", "Base commit: --output=stolen\n"),
                           ("more than a commit id", "Base commit: {base} or {base}\n"), ("no space", "Base commit:{base}\n"),
                           ("unknown commit", "Base commit: " + "f" * 40 + "\n")):
            with self.subTest(name):
                self.make()
                replace(self.run_dir / "decisions.md", f"Base commit: {self.base}\n", base.format(base=self.base))
                self.assertRefused("T1", f"{self.repo}: cannot read git history")
                self.assertEqual(list(self.repo.glob("stolen*")), [])

    def test_a_worktree_that_is_no_repository(self):
        self.make()
        folder = tempfile.mkdtemp(dir=self._tmp.name)
        self.work_in(folder)
        self.assertRefused("T1", f"{folder}: cannot read git history")

    def rewrite(self, name, text):
        """The file as given, in a run with nothing started."""
        self.write(name, text)
        (self.run_dir / "activity.md").unlink(missing_ok=True)

    def work_in(self, folder):
        replace(self.run_dir / "decisions.md", f"Worktree: {self.repo}\n", f"Worktree: {folder}\n")

    def test_a_folder_git_does_not_name_as_a_work_tree(self):
        # git answers for the project around each of these, which is on the run's branch
        for name, inside in (("a plain folder", ""), ("an empty .git", ".git"), ("a .git with content", ".git/objects")):
            for marked in (True, False):
                with self.subTest(name, marked=marked):
                    self.make(marked=marked)
                    folder = self.repo / ".swd" / "worktrees" / "demo"
                    (folder / inside).mkdir(parents=True)
                    self.work_in(folder)
                    self.assertRefused("T1", NO_TREE.format(folder, "swd/demo"))

    def test_a_worktree_on_another_branch(self):
        for name, move in (("another branch", ("checkout", "-q", "-b", "main-copy")),
                           ("a branch that ends the same", ("checkout", "-q", "-b", "x/swd/demo")),
                           ("no branch", ("checkout", "-q", "--detach"))):
            for marked in (True, False):
                with self.subTest(name, marked=marked):
                    self.make(marked=marked)
                    git(self.repo, *move)
                    self.assertRefused("T1", NO_TREE.format(self.repo, "swd/demo"))

    def test_a_relative_worktree(self):
        for path in (".", "./"):
            with self.subTest(path):
                self.make()
                self.work_in(path)
                result = subprocess.run([sys.executable, str(SCRIPT), "--start", "T1", str(self.run_dir)], cwd=self.repo,
                                        capture_output=True, text=True, encoding="utf-8", env=self.env())
                self.assertEqual((result.returncode, result.stdout), (1, NO_TREE.format(path, "swd/demo") + "\n"))

    def test_a_real_worktree_also_through_a_link(self):
        self.make()
        git(self.repo, "checkout", "-q", "-b", "users-own")
        folder = self.repo / ".swd" / "worktrees" / "demo"
        git(self.repo, "worktree", "add", "-q", str(folder), "swd/demo")
        self.work_in(folder)
        self.assertStarts("T1")
        link = Path(self._tmp.name) / "link"
        try:
            os.symlink(folder, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("links cannot be made here")
        replace(self.run_dir / "decisions.md", f"Worktree: {folder}\n", f"Worktree: {link}\n")
        self.assertStarts("T2")

    def test_a_tag_named_head(self):
        self.make()
        git(self.repo, "update-ref", "refs/tags/HEAD", "HEAD")   # git then names no branch, and still exits 0
        self.assertRefused("T1", f"{self.repo}: cannot read git history")

    def test_a_run_that_names_no_branch(self):
        for line in ("", "Branch:\n", "Branch:swd/demo\n"):
            with self.subTest(line):
                self.make()
                replace(self.run_dir / "decisions.md", "Branch: swd/demo\n", line)
                self.assertRefused("T1", "decisions.md: needs a line 'Branch: ...'")

    def test_a_worktree_that_is_not_there_or_not_named(self):
        gone = self._tmp.name + "/gone"
        for name, line, reason in (("gone", f"Worktree: {gone}\n", f"decisions.md: the worktree {gone} is not there"),
                                   ("no line", "", "decisions.md: needs a line 'Worktree: ...'"),
                                   ("no value", "Worktree:\n", "decisions.md: needs a line 'Worktree: ...'")):
            for marked in (True, False):
                with self.subTest(name, marked=marked):
                    self.make(marked=marked)
                    replace(self.run_dir / "decisions.md", f"Worktree: {self.repo}\n", line)
                    self.assertRefused("T1", reason)

    def test_place_lines_that_differ(self):
        forms = ("{}: {}", "{}:{}", "{}:  {}", "{}:\t{}", "{}:\u00a0{}", "{} : {}", "{}\t:{}", " {}: {}", "    {}: {}", "\t{}:{}",
                 "\ufeff{}: {}", "- 10:00 x\u2028{}: {}")
        for marked in (True, False):
            self.make(marked=marked)
            sealed = self.read("decisions.md")
            for key, value, other in (("Worktree", str(self.repo), self._tmp.name), ("Base commit", self.base, "f" * 40),
                                      ("Branch", "swd/demo", "swd/other")):
                for form in forms:
                    line = form.format(key, other) + "\n"
                    for where, text, values in (("above", line + sealed, f"{other}, {value}"),
                                                ("below", sealed + line, f"{value}, {other}")):
                        with self.subTest(form, key=key, where=where, marked=marked):
                            self.rewrite("decisions.md", text)
                            self.assertRefused("T1", f"decisions.md: has '{key}:' lines that differ: {values}")
                with self.subTest("one without a value", key=key, marked=marked):
                    self.rewrite("decisions.md", sealed + f"{key}:\n")
                    self.assertRefused("T1", f"decisions.md: has '{key}:' lines that differ: {value}, ")

    def test_place_lines_that_say_one_thing(self):
        self.make()
        sealed = self.read("decisions.md")
        for form in ("{}: {}", "{}:{}", "  {} :\t{}  "):
            with self.subTest(form):
                lines = [form.format(key, value) for key, value in
                         (("Worktree", self.repo), ("Base commit", self.base), ("Branch", "swd/demo"))]
                self.rewrite("decisions.md", "\n".join(lines) + "\n" + sealed
                             + "- Ruling: the Worktree: and Base commit: lines stay\nBase branch: main\n")
                self.assertStarts("T1")

    def test_names_and_subjects_that_are_not_utf_8(self):
        def feed(data, *args):
            subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@example.com",
                            "-c", "commit.gpgsign=false", *args], input=data, check=True, capture_output=True)
        self.make()
        # git turns bad UTF-8 into good, unless the commit names an encoding it does not know
        feed(b"T1: caf\xe9\n", "-c", "i18n.commitEncoding=no-such", "commit", "--allow-empty", "-F", "-")
        self.assertRefused("T1", f"{self.repo}: cannot read git history")
        self.make()
        blob = subprocess.run(["git", "-C", str(self.repo), "rev-parse", "HEAD:old.py"], capture_output=True, check=True).stdout
        feed(b"100644 " + blob.strip() + b"\tcaf\xe9.py\n", "update-index", "--index-info")
        self.assertRefused("T1", f"{self.repo}: cannot read git status")


class LockTest(StartCase):
    """Only one --start of a run works at a time, from its first read to its write."""

    def test_of_two_calls_at_once_only_one_says_yes(self):
        self.make(SHARED)
        self.committed("T1")
        self.record("checkpoint")
        before = self.read("activity.md")
        for turn in range(8):
            with self.subTest(turn):   # a fix of T1 and the first start of T2, which both own a.py
                self.write("activity.md", before)
                calls = [subprocess.Popen([sys.executable, str(SCRIPT), "--start", task, str(self.run_dir)],
                                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=self.env())
                         for task in ("T1", "T2")]
                printed = [call.communicate()[0].decode("utf-8") for call in calls]
                self.assertEqual(sorted(call.returncode for call in calls), [0, 1], printed)
                self.assertEqual(self.read("activity.md").count(" start "), 1, printed)

    def test_a_held_lock_refuses_and_a_killed_holder_leaves_none(self):
        self.make()
        holder = subprocess.Popen([sys.executable, "-c", HOLDER, str(SCRIPT.parent), str(self.run_dir)],
                                  stdout=subprocess.PIPE)
        self.addCleanup(holder.stdout.close)
        self.addCleanup(holder.wait)
        self.addCleanup(holder.kill)
        self.assertEqual(holder.stdout.readline().strip(), b"None")
        self.assertRefused("T1", BUSY)
        self.assertRefused("T9", BUSY)   # nothing is read before the lock is held
        holder.kill()
        holder.wait()
        self.assertTrue((self.run_dir / "start.lock").exists())
        deadline = time.time() + 10   # Windows frees a dead process's lock when it gets to it
        answer = self.start("T1")
        while answer == (1, [BUSY]) and time.time() < deadline:
            time.sleep(0.2)
            answer = self.start("T1")
        self.assertEqual(answer, (0, ["T1 may start"]))

    def refused_lock(self, code, lines):
        self.assertEqual((code, len(lines)), (1, 1), lines)
        self.assertRegex(lines[0], r"^start\.lock: cannot be locked: .")
        self.assertFalse((self.run_dir / "activity.md").exists())

    def test_a_lock_that_cannot_be_used_refuses(self):
        self.make()
        (self.run_dir / "start.lock").mkdir()
        self.refused_lock(*self.start("T1"))

    def test_a_link_at_the_lock_is_not_followed(self):
        self.make()
        target = Path(self._tmp.name) / "made-by-the-lock"
        try:
            os.symlink(target, self.run_dir / "start.lock")
        except (OSError, NotImplementedError):
            self.skipTest("links cannot be made here")
        self.refused_lock(*self.start("T1"))
        self.assertFalse(target.exists())

    def test_a_file_system_without_locks_refuses(self):
        self.make()
        result = subprocess.run([sys.executable, "-c", NO_LOCKS, str(SCRIPT.parent), str(self.run_dir)],
                                capture_output=True, text=True, encoding="utf-8", env=self.env())
        self.assertEqual(result.stderr, "")
        self.refused_lock(result.returncode, result.stdout.splitlines())


class CommandTest(StartCase):
    def test_start_takes_no_other_mode(self):
        self.make()
        for other in (["--plan"], ["--seal"], ["--task", "T1"], ["--finish"], ["--slice", "qa"], ["--cap"],
                      ["--codegraph"], ["--standards", "builder"]):
            with self.subTest(other):
                result = self.cli("--start", "T1", *other, str(self.run_dir))
                self.assertEqual((result.returncode, result.stdout), (2, ""), result.stderr)
                self.assertIn("--start takes no other mode", result.stderr)
        self.assertFalse((self.run_dir / "activity.md").exists())

    def test_the_line_is_added_on_its_own_with_lf(self):
        self.make()
        (self.run_dir / "activity.md").write_bytes(b"- 10:00:00 ruling carry on")   # no newline at the end
        self.assertStarts("T1")
        data = (self.run_dir / "activity.md").read_bytes()
        self.assertTrue(data.startswith(b"- 10:00:00 ruling carry on\n- ") and data.endswith(b"not due\n"), data)
        self.assertNotIn(b"\r", data)

    def test_the_log_is_created_when_missing(self):
        self.make()
        self.assertStarts("T1")
        self.assertEqual(self.read("activity.md").count("\n"), 1)


class FinishedRunTest(StartCase):
    """What --start wrote is what the finished-run check reads."""

    def start_problems(self):
        return [p for p in check_run.check_run(self.run_dir, self.repo)
                if "'start' lines" in p or "started while" in p or "started on work" in p]

    def test_tasks_in_flight_when_a_hold_began_finish_clean(self):
        self.make(CHAIN)

        def go(task, state="not due"):
            self.assertStarts(task, state)
            self.row(task, "in-progress", 1)

        go("T6")
        go("T1")
        self.log("return T1")
        self.committed("T1")
        go("T2", "due, 1 uncovered")
        for uncovered, task in enumerate(("T4", "T5"), 1):
            go(task, f"due, {uncovered} uncovered")
            self.log(f"return {task}")
            self.committed(task)
        self.assertRefused("T7", HELD.format(3))
        for task in ("T6", "T2"):
            self.log(f"return {task}")
            self.committed(task)
        self.assertRefused("T7", RUN_FIRST, HELD.format(5))
        self.record("checkpoint")
        go("T3", "covered by checkpoint-001")
        self.log("return T3")
        self.committed("T3")
        go("T7")
        self.log("return T7")
        self.committed("T7")
        self.assertEqual(self.start_problems(), [])


if __name__ == "__main__":
    unittest.main()
