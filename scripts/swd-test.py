#!/usr/bin/env python3
"""Run a run's test command and record what really happened.

    python3 swd-test.py <run_dir> T1            the task's Check command from plan.md
    python3 swd-test.py <run_dir> T1 --focused <path> [<path>...]
                                                the plan's focused command, on those tests (marked runs)
    python3 swd-test.py <run_dir> checkpoint    the plan's Test command (marked runs)
    python3 swd-test.py <run_dir> wave-1        the plan's Test command, after a wave (older runs)
    python3 swd-test.py <run_dir> final         the plan's Test command, before the run is checked

The command runs in the run's worktree. Its output and exit code are written to
<run_dir>/evidence/<label>-<n>.txt, numbered in the order they happened, and the exit code is
passed on. Because the script writes the record, a failing run recorded before a passing one
is proof the test was written first; nobody can fill it in afterwards.

A marked run is one whose tasks start by dependency. Its records also say what kind of run it was and which files it
ran on, its suite runs are refused while anything is being edited, and when every failure of a Check or suite run is a
timeout by the plan's rule, the timed-out suites are run again alone, here, by the script. An older run is recorded
as it always was. /swd:setup allows this script with any arguments, so it runs only the plan's own commands, with
nothing added but test paths that run_evidence.test_path accepts, and a marked run's plan must be the sealed one.

When check_run.py --cap gives a number, one run at a time per project takes <project>/.swd/test.lock
and the others wait for it ("waiting for another test run of this project to end").
"""
import datetime
import errno
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_evidence  # noqa: E402
from check_run import (SEAL_RE, being_edited, by_dependency, check_seal, edits, git, parallel_cap,  # noqa: E402
                       parse_ledger, parse_plan, read, work_dir)

KEEP_LINES = 300        # of each command's output, in the record
SHOW_LINES = 40         # of the output, printed back to whoever ran this
TIMEOUT_SECONDS = 30 * 60
SUITE_RE = re.compile(r"wave-\d+|checkpoint|final")
USAGE = "usage: swd-test.py <run_dir> <T<n> [--focused <path> [<path>...]] | checkpoint | wave-<n> | final>"


def seal_problems(run_dir):
    """Why plan.md and staffing.md are not the sealed ones; check_seal alone says nothing of a run without a seal."""
    if not SEAL_RE.search(read(run_dir / "decisions.md") or ""):
        return ["the plan is not sealed: no 'Plan checksum:' line in decisions.md"]
    return check_seal(run_dir)


def focused_command(rules, task, work, paths):
    """(command, problems): the task's own focused template, else the header's, filled with the checked paths."""
    template = rules["focused"]
    if task["focused"] is not None:  # its own line decides, 'none (<why>)' included
        template = run_evidence.focused_template(task["focused"], rules["timeout"] is not None)[0]
    if not template:
        return None, [f"the plan has no Focused command for {task['id']}: run the full Check"]
    problems = [problem for problem in (run_evidence.test_path(work, path)[1] for path in paths) if problem]
    return run_evidence.fill(template, paths), problems


def windows_sh():
    """The first sh.exe on an absolute PATH entry other than the current folder, or None.
    Not shutil.which: on Windows it searches the current folder first, which is the project."""
    here = os.path.normcase(os.getcwd())
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        candidate = os.path.join(folder, "sh.exe")
        if (folder and os.path.isabs(folder) and os.path.normcase(os.path.abspath(folder)) != here
                and os.path.isfile(candidate)):
            return candidate
    return None


def open_lock(path):
    """A descriptor on path as a regular file, never through a link (.swd/ can come in a commit), or None."""
    fd = None
    try:
        if os.name == "nt":
            # shortcut: lstat then open leaves a short race on Windows, which has no O_NOFOLLOW; upgrade if Windows gains one
            try:
                if not stat.S_ISREG(os.lstat(path).st_mode):
                    return None
            except FileNotFoundError:
                pass
        fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        if stat.S_ISREG(os.fstat(fd).st_mode):
            return fd
    except OSError:
        pass
    if fd is not None:
        os.close(fd)
    return None


def take_lock(project):
    """Wait for, then hold until this process exits, the project's test lock. The OS drops it when the holder dies.
    False when the lock file is refused; a file system that cannot lock runs the test without it."""
    folder = project / ".swd"
    folder.mkdir(exist_ok=True)
    fd = open_lock(folder / "test.lock")  # never closed or deleted once locked; not inherited by the command
    if fd is None:
        print("cannot use .swd/test.lock as the test lock: it is a link, not a regular file, or cannot be opened; "
              "remove it and run again", file=sys.stderr)
        return False
    waiting = "waiting for another test run of this project to end"
    try:
        if os.name == "nt":
            import msvcrt
            os.lseek(fd, 0, 0)
            while True:
                try:
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)  # not LK_LOCK: it gives up after about 10 seconds
                    return True
                except OSError as error:
                    if error.errno not in (errno.EACCES, errno.EDEADLOCK):  # not held by another run
                        raise
                    if waiting:
                        print(waiting, flush=True)
                        waiting = None
                    time.sleep(1)
        import fcntl
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(waiting, flush=True)
            fcntl.flock(fd, fcntl.LOCK_EX)
    except OSError:  # losing the evidence record is worse than two suites overlapping
        print("could not lock .swd/test.lock on this file system; running this test without the lock", file=sys.stderr)
    return True


def run_command(command, work):
    """(exit code, standard output, standard error, whether the time limit killed it)."""
    # The command is the project's own test command, exactly as the plan states it, written for sh.
    # On Windows shell=True would mean cmd.exe, so it runs in Git's sh there, as the team's Bash tool does.
    sh = windows_sh() if os.name == "nt" else None
    try:
        done = subprocess.run([sh, "-c", command] if sh else command, shell=not sh, cwd=work, capture_output=True,
                              text=True, timeout=TIMEOUT_SECONDS, encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired as error:
        return 124, f"{error.stdout or ''}", f"{error.stderr or ''}\ntimed out after {TIMEOUT_SECONDS} seconds", True
    return done.returncode, done.stdout, done.stderr, False


def state(run_dir, work, task):
    """(HEAD, fingerprint of the task's files or of the whole suite's, {uncommitted file of another task: its ids}).
    Raises when they cannot be read."""
    head = git(work, "rev-parse", "HEAD").strip()
    if task:
        mark = run_evidence.fingerprint(work, task["files"])
    else:
        status = git(work, "status", "--porcelain", "--untracked-files=all").splitlines()
        status = [line for line in status if not line[3:].split(" -> ")[-1].strip('"').startswith(".swd/")]
        mark = hashlib.sha256("\n".join([head, *status]).encode("utf-8")).hexdigest()
    tasks = parse_plan(read(run_dir / "plan.md") or "")[0]
    held = edits(run_dir, work, tasks, parse_ledger(read(run_dir / "ledger.md") or "")[0])
    own = set(task["files"]) if task else set()
    # A file here can excuse a later failure (C6), so never the task's own, nor one that no task owns.
    return head, mark, {name: ids for name, ids in held.items() if ids and name not in own}


def timed_out(command, code, output, killed, rule, work):
    """(suites to run alone, why none is) for a failed run."""
    if killed:
        return [], "the whole command was killed"
    # No test timeout explains a crash (a shell reports one as 128 plus the signal), and 'timeout' exits 124 when it
    # killed the runner partway, 125 when it could not run.
    if not 1 <= code <= 123:
        return [], "the command was ended by a signal or could not run"
    suites, why = run_evidence.timed_out_suites(command, output, rule)
    for suite in suites:  # all of them before any runs: the names come from test output and reach a shell
        if run_evidence.test_path(work, suite)[1] or not os.path.isfile(os.path.join(str(work), suite)):
            shown = "".join(c if c.isprintable() else "?" for c in suite)
            return [], f"a timed-out suite is not a test path here: {shown}"
    return suites, why


def passed_alone(code, output, total):
    """How one suite's rerun went, as the record says it; only 'exit 0' is a pass."""
    if code:
        return f"exit {code}"
    matches = map(total.search, run_evidence.COLOUR_RE.sub("", output).splitlines())
    ran = sum(int(m.group(1)) for m in matches if m and re.fullmatch(r"[0-9]{1,9}", m.group(1) or ""))
    return "exit 0" if ran else "exit 0 but no test ran"


def next_record(run_dir, label, reserve):
    """A new record's path: the highest number there is, plus 1. With reserve its file is made here and now, so two
    runs that end together never share a number."""
    found = run_evidence.records(run_dir, label)
    number = int(found[-1]["name"][len(label) + 1:-len(".txt")]) + 1 if found else 1
    while True:
        record = run_dir / "evidence" / f"{label}-{number:03d}.txt"
        try:
            if reserve:
                record.touch(exist_ok=False)
            return record
        except FileExistsError:
            number += 1


def write_record(run_dir, label, record, head, lines, reserve):
    """Whole or not at all: a reader never sees half a record, and a script that dies leaves the last one.
    Returns its path; the first time record is None, and the number is taken last, so it is not left empty."""
    folder = run_dir / "evidence"
    folder.mkdir(exist_ok=True)
    temporary = folder / f"{label}.{os.getpid()}.tmp"
    temporary.unlink(missing_ok=True)
    with open(temporary, "x", encoding="utf-8") as f:  # 'x' never writes through a link someone left there
        f.write("\n".join(head) + "\n---\n" + "\n".join(lines) + "\n")
    record = record or next_record(run_dir, label, reserve)
    os.replace(temporary, record)
    return record


def main(argv):
    focused = len(argv) > 4 and argv[3] == "--focused"
    if not (len(argv) == 3 or focused and not SUITE_RE.fullmatch(argv[2])):
        print(USAGE, file=sys.stderr)
        return 2
    run_dir, label = Path(argv[1]).resolve(), argv[2]
    suite_run = bool(SUITE_RE.fullmatch(label))
    marked = by_dependency(run_dir)
    if not marked and label == "checkpoint":
        print("this run goes by waves: use wave-<n>", file=sys.stderr)
        return 2
    if marked and label.startswith("wave-"):
        print("this run goes by dependency: use checkpoint", file=sys.stderr)
        return 2

    plan = read(run_dir / "plan.md") or ""
    problems = seal_problems(run_dir) if marked else []
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 2
    task = None
    if suite_run:
        match = re.search(r"^Test command: `(.+?)`", plan, re.M)
        command = match.group(1) if match else None
    else:
        task = next((t for t in parse_plan(plan)[0] if t["id"] == label), None)
        command = task["check"].strip().strip("`") if task else None
    if not command:
        print(f"no command for '{label}' in {run_dir / 'plan.md'}", file=sys.stderr)
        return 2
    work = work_dir(run_dir, run_dir.parents[2])
    rules = run_evidence.plan_rules(plan)[0] if marked else None
    if focused:  # refused before the lock: a mistake in a path need not wait for another run's suite
        if not marked:  # its record would have no 'Kind:' line, and so would count as a full Check
            print(f"the plan has no Focused command for {label}: run the full Check", file=sys.stderr)
            return 2
        command, problems = focused_command(rules, task, work, argv[4:])
        if problems:
            print("\n".join(problems), file=sys.stderr)
            return 2
    # A capped machine runs one test suite at a time per project.
    if parallel_cap(os.environ)[0] is not None and not take_lock(run_dir.parents[2]):
        return 2

    # After the lock: waiting for it can take long, and what is found here must hold for what runs.
    if marked and (read(run_dir / "plan.md") or "") != plan:  # sealed again or not, the command is the old plan's
        print("plan.md: changed while this run was waiting to start: run it again", file=sys.stderr)
        return 2
    if marked and label in ("checkpoint", "final"):
        editing = being_edited(run_dir, work)
        if editing:
            print(f"{label} runs only when nothing is being edited: {', '.join(editing)}", file=sys.stderr)
            return 2
    if marked:
        try:
            commit, before, edited = state(run_dir, work, task)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            print(f"cannot read the files of {work}: {error}", file=sys.stderr)
            return 2

    code, stdout, stderr, killed = run_command(command, work)
    lines = (stdout + stderr).splitlines()[-KEEP_LINES:]
    record = None
    when = datetime.datetime.now().isoformat(timespec="seconds")
    first, suites, alone, why = code, [], [], None
    others = {}  # file -> {task id: None}, over every look taken
    after = None

    def note(held):
        for name, ids in held.items():
            others.setdefault(name, {}).update(dict.fromkeys(ids))

    def save():
        nonlocal after, record
        head = [f"Command: {command}", f"Exit: {code}", f"When: {when}"]
        if marked:
            try:
                _, now, held = state(run_dir, work, task)
                note(held)
            except (OSError, ValueError, subprocess.SubprocessError):
                now = "unreadable"  # never equal to 'Files', so the run does not count
            if after in (None, before):  # the first change seen stays: a later rerun can put the file back
                after = now
            head.append(f"Kind: {'focused' if focused else 'full' if task else 'suite'}")
            if suites:
                head += [f"First exit: {first}", *alone]
            if why:
                head.append(f"Timeout rerun: not tried, {why}")
            joined = {name: ", ".join(ids) for name, ids in sorted(others.items())}
            head += [f"Commit: {commit}", f"Files: {before}", f"Files after: {after}",
                     f"Other edits: {json.dumps(joined)}"]
        record = write_record(run_dir, label, record, head, lines, marked)

    if marked:
        note(edited)
    save()  # the first result is on disk before anything else can go wrong
    print("\n".join(lines[-SHOW_LINES:]), flush=True)

    rule = rules["timeout"] if marked and not focused and code else None
    if rule:
        # A line of our own between the streams: a timeout that opens one must not mark the failure that ends the other.
        suites, why = timed_out(command, code, f"{stdout}\n---\n{stderr}", killed, rule, work)
        save()
        failed = False
        for number, suite in enumerate(suites, 1):
            print(f"running {suite} alone", flush=True)
            alone_code, out, err, _ = run_command(run_evidence.fill(rules["focused"], [suite]), work)
            alone_lines = (out + err).splitlines()[-KEEP_LINES:]  # by itself: no output pushes another's end out
            print("\n".join(alone_lines[-SHOW_LINES:]), flush=True)
            lines += [f"--- alone: {suite}", *alone_lines]
            result = passed_alone(alone_code, f"{out}\n{err}", rule["Passed total"])
            alone.append(f"Rerun alone: {result}, {suite}")
            failed = failed or result != "exit 0"
            if number == len(suites) and not failed:
                code = 0
            save()

    final = code
    if marked and before != after:
        print("files changed while the tests ran: this run does not count")
        final = code or 1
    reran = f" after running {len(suites)} timed-out suites alone (first exit {first})" if suites else ""
    print(f"exit {final}{reran}; recorded in evidence/{record.name}")
    return final


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main(sys.argv))
