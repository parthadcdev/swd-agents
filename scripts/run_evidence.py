"""Evidence records, file fingerprints, test paths and the timeout rule, for check_run.py and swd-test.py.

It imports neither of them and runs nothing. Test paths, and suite names read from test output, reach a
shell, so whatever is in doubt is refused."""
import hashlib
import json
import os
import re
import shlex
from pathlib import Path

PATH_RE = re.compile(r"[A-Za-z0-9._@+()\[\]/-]+")
CHAIN_RE = re.compile(r"[;|\n]|(?<!>)&")
# A template beside a timeout rule. An allow list: '|| true', '!' and '$( )' each turn a rerun that failed into a pass.
PLAIN_RE = re.compile(r"(?! *-)[A-Za-z0-9 ._+@/=:,-]*\{tests\}[A-Za-z0-9 ._+@/=:,-]*")
COLOUR_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")

# The timeout rule's lines and the groups each pattern must have; None for any number.
RULE_LINES = {"Failed suite": 1, "Failed test": None, "Failed total": 1, "Passed total": 1,
              "Timed out": None, "Other failure": None}

NEEDS_FOCUSED = ("plan.md: needs exactly one line 'Focused command: `<command with {tests}>`' or "
                 "'Focused command: none (<why>)' above its first '## ' heading")
# By focused_template's problem. For the header, NEEDS_FOCUSED stands in for 'form'.
TEMPLATE_PROBLEMS = {
    "form": "'Focused command:' must be a command with {tests} in backticks, or 'none (<why>)'",
    "holds": "'Focused command:' must hold {tests} once, as a word of its own outside quotes",
    "letters": "'Focused command:' may hold only letters, digits, spaces and . _ - + @ / = : , besides {tests}, and "
               "must not start with '-', when the plan has a timeout rule"}
NEEDS_RULE = ("plan.md: the timeout rule needs all of 'Failed suite:', 'Failed test:', 'Failed total:', "
              "'Passed total:', 'Timed out:' and 'Other failure:', once each, and a Focused command")


def _record(path):
    """One record. Headers count only above the first '---' line; without that line there are none."""
    try:
        lines = path.read_text(encoding="utf-8").split("\n")
    except (OSError, UnicodeDecodeError):
        lines = []  # kept, with no exit code: a record that cannot be read is not a pass
    head = {}
    if "---" in lines:
        for line in lines[:lines.index("---")]:
            key, _, value = line.partition(": ")
            head.setdefault(key, value.strip())
    try:
        other = json.loads(head.get("Other edits", ""))
    except (ValueError, RecursionError):
        other = None
    known = isinstance(other, dict)  # a missing or damaged line must not read as "no other edits"
    code = head.get("Exit", "")
    return {"name": path.name, "command": head.get("Command"),
            "exit": int(code) if re.fullmatch(r"-?[0-9]{1,10}", code) else None,
            "kind": head.get("Kind", "full"), "commit": head.get("Commit"), "files": head.get("Files"),
            "files_after": head.get("Files after"), "other": other if known else {},
            "other_known": known}


def records(run_dir, label):
    """The records of one label, in the order they were numbered."""
    name = re.compile(re.escape(label) + r"-([0-9]+)\.txt")
    found = []
    for path in (Path(run_dir) / "evidence").glob("*.txt"):
        match = name.fullmatch(path.name)
        if match:
            found.append((int(match.group(1)), path.name, path))
    return [_record(path) for _, _, path in sorted(found)]


def passed(record):
    """Exit 0, on files that did not change while the tests ran."""
    return record["exit"] == 0 and record["files"] == record["files_after"]


def fingerprint(work, names):
    """SHA-256 over the named files of the worktree as they are now."""
    total = hashlib.sha256()
    for name in sorted(names):
        path = Path(work, name)
        if os.path.islink(path):
            content = "link:" + os.readlink(path)
        else:
            try:
                content = hashlib.sha256(path.read_bytes()).hexdigest()
            except (FileNotFoundError, NotADirectoryError):
                content = "missing"  # any other error is raised: 'missing' would hide later edits
        total.update(f"{name}\0{content}\0".encode("utf-8", "surrogateescape"))
    return total.hexdigest()


def header(text):
    """The text of a plan above its first '## ' line."""
    return re.split(r"^## ", text, maxsplit=1, flags=re.M)[0]


def focused_template(value, has_rule=False):
    """(template, problem) for the text after 'Focused command:'. A template of None with no problem is
    'none (<why>)'; problem is 'form', 'holds' or, only in a plan that has a timeout rule, 'letters'."""
    value = value.strip()
    if value.startswith("none (") and value.endswith(")") and value[6:-1].strip():  # a regex here backtracks
        return None, None
    quoted = re.fullmatch(r"`([^`]+)`", value)  # an inner backtick would be command substitution in sh
    if not quoted:
        return None, "form"
    template = quoted.group(1)
    try:
        # sh drops what follows a # that starts a word; shlex cuts at any #. So {tests} must stand before the first
        # one (cut), and none may hide behind it (whole).
        words = [[word for word in shlex.split(template, comments=cut) if "{tests}" in word] for cut in (True, False)]
    except ValueError:
        words = []
    # Both: shlex alone takes "{tests}", and quoting a path inside quotes undoes the quoting.
    if words != [["{tests}"]] * 2 or len(re.findall(r"(?<!\S)\{tests\}(?!\S)", template)) != 1:
        return None, "holds"
    if has_rule and not PLAIN_RE.fullmatch(template):
        return None, "letters"
    return template, None


def _task_problems(plan_text, has_rule):
    """One problem per task whose own 'Focused command:' line is bad; the last line of a task counts."""
    lines, task = {}, None
    for line in plan_text.splitlines():  # split and read as check_run.parse_plan does
        heading = re.match(r"^### (T\d+): (.+)$", line)
        if heading:
            task = heading.group(1)
        elif line.startswith("#"):
            task = None
        elif task and line.startswith("- Focused command: "):
            lines[task] = line.partition(": ")[2]
    problems = []
    for task, value in lines.items():
        problem = focused_template(value, has_rule)[1]
        if problem:
            problems.append(f"plan.md: {task} {TEMPLATE_PROBLEMS[problem]}")
    return problems


def plan_rules(plan_text):
    """(rules, problems): the header's focused template and timeout rule, each None unless wholly valid.
    rules['timeout'] is keyed by the plan's own line names. problems also covers the tasks' templates."""
    head = header(plan_text)
    found = {name: re.findall(rf"^{name}:(.*)$", head, re.M) for name in RULE_LINES}
    has_rule = any(found.values())
    problems = []
    values = re.findall(r"^Focused command:(.*)$", head, re.M)
    focused, problem = focused_template(values[0], has_rule) if len(values) == 1 else (None, "form")
    if problem:
        problems.append(NEEDS_FOCUSED if problem == "form" else "plan.md: " + TEMPLATE_PROBLEMS[problem])

    timeout = None
    if has_rule:
        # A bad 'Focused command:' line has its own problem; only 'none' or no line at all is missing one.
        if any(len(v) != 1 for v in found.values()) or (focused is None and not (values and problem)):
            problems.append(NEEDS_RULE)
        else:
            timeout = {}
            for name, groups in RULE_LINES.items():
                value = found[name][0].strip()
                quoted = re.fullmatch(r"`(.+)`", value)
                try:
                    pattern = re.compile(quoted.group(1)) if quoted else None
                except (re.error, OverflowError, RecursionError):
                    pattern = None
                if pattern is None or groups not in (None, pattern.groups):
                    shown = quoted.group(1) if quoted else value
                    problems.append(f"plan.md: '{name}:' is not a pattern with {groups or 0} group: {shown}")
                elif name == "Timed out" and pattern.search(""):  # '.*' or a stray '|' would mark every failure
                    problems.append(f"plan.md: 'Timed out:' must not match the empty string: {quoted.group(1)}")
                else:
                    timeout[name] = pattern
            if len(timeout) != len(RULE_LINES) or focused is None:
                timeout = None
    return {"focused": focused, "timeout": timeout}, problems + _task_problems(plan_text, has_rule)


def _shown(text):
    """For a message that must stay one line: it can reach a record's header."""
    return "".join(c if c.isprintable() else "?" for c in text)


def _unsafe(path):
    """'letters' or 'place' when a path's text alone rules it out, else None."""
    if not PATH_RE.fullmatch(path):
        return "letters"
    if path.startswith(("-", "/")) or ".." in path.split("/"):
        return "place"
    return None


def test_path(work, path):
    """(path, None) for a test path inside the worktree that is safe to hand a shell, else (None, problem)."""
    refused = f"not a test path: '{_shown(path)}': "
    unsafe = _unsafe(path)
    if unsafe == "letters":
        return None, refused + "only letters, digits and . _ - + @ / ( ) [ ] may be used; run the full Check instead"
    if unsafe:
        return None, refused + "give a path inside the worktree that does not start with '-'"
    full = os.path.join(str(work), path)
    inside = os.path.join(os.path.realpath(str(work)), "")
    if not os.path.exists(full) or not os.path.realpath(full).startswith(inside):
        return None, refused + "no such file or folder in the worktree"
    return path, None


def fill(template, paths):
    """The focused command: {tests} replaced by the paths, each quoted."""
    return template.replace("{tests}", " ".join(shlex.quote(path) for path in paths))


def timed_out_suites(command, output, rule):
    """(suites, None) when every failure in the whole output is a timeout by the plan's rule, else ([], why).

    The caller still has to check that each suite passes test_path and is a file, and never asks about a
    command its own time limit killed."""
    if CHAIN_RE.search(command):
        return [], "the command chains more than one step"
    lines = COLOUR_RE.sub("", output).splitlines()
    if any(rule["Other failure"].search(line) for line in lines):
        return [], "the output shows another failure"

    suite, current, total = None, None, None
    failed_suites = set()
    failures = {}  # (suite, title) -> [marked, ...], one flag per printed block
    for line in lines:
        opened = False
        match = rule["Failed suite"].search(line)
        if match:
            suite, current = match.group(1), None
            failed_suites.add(suite)  # None too: a failed suite the rule cannot name must show up below
        if rule["Failed test"].search(line):
            if suite is None:
                return [], "a failure names no suite"
            current = failures.setdefault((suite, line.strip()), [])
            current.append(False)
            opened = True
        match = rule["Failed total"].search(line)
        if match:
            if not re.fullmatch(r"[0-9]{1,9}", match.group(1) or ""):
                return [], "the output has no total of failed tests"
            total, current = (total or 0) + int(match.group(1)), None
        if current and rule["Timed out"].search(line):
            current[-1] = True
        if line.strip() and not opened:
            current = None  # only the first line with text may mark: further down it can be quoted or another test's

    if not failures:
        return [], "the output names no failure"
    if total is None:
        return [], "the output has no total of failed tests"
    unmarked = sum(not all(marks) for marks in failures.values())
    if unmarked:
        return [], f"{unmarked} of {len(failures)} failures is not a timeout"
    suites = list(dict.fromkeys(name for name, _ in failures))
    if len(failures) != total or failed_suites - set(suites):
        return [], "the failures shown do not add up to the total"
    for name in suites:
        if _unsafe(name):
            return [], f"a timed-out suite is not a test path here: {_shown(name)}"
    return suites, None
