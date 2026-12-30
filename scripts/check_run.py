#!/usr/bin/env python3
"""Validate an swd run folder.

    python3 check_run.py --plan <run_dir>      check spec.md, plan.md, the Kind line and, in a bug run, diagnosis.md and the 'Conductor:' line only (before the gate)
    python3 check_run.py --seal <run_dir>      check the plan, the Kind line and, in a bug run, diagnosis.md, the 'Plan judged:' line, staffing.md and, on a conductor other than Fable 5.2, the Fable judge's line and, in a run /swd:queue started, the judge's own verdict that the plan holds, then record the checksums of the plan and of staffing.md in decisions.md
    python3 check_run.py --start T1 <run_dir>  before any builder dispatch: say whether the task may start and, if so, write its 'start' line to activity.md; in a run that starts by dependency, first record the parts a failing review names as 'Failed part:' lines in decisions.md
    python3 check_run.py --task T1 <run_dir>   check a returned task's changes before review and, in a run that starts by dependency, its recorded full Check and, in a run /swd:queue started, a sealed plan
    python3 check_run.py <run_dir>             check a finished run (a sealed run is not asked for '## Outcome'; an unsealed one is) and, in a run /swd:queue started, a sealed plan
    python3 check_run.py --finish <run_dir>    check the run was delivered and cleaned up
    python3 check_run.py --slice <who> <run_dir>   print one role's part of plan.md: builder:T1, review:T1, review:final or qa
    python3 check_run.py --standards <role> <run_dir>   print one role's part of standards.md: architect, builder, code-reviewer, security-reviewer, qa, judge, scout or debugger
    python3 check_run.py --cap                 print how many agents may work at once, from SWD_PARALLEL or total memory (no run folder)
    python3 check_run.py --codegraph <path>     print whether the project has a code graph (a .codegraph/ directory and codegraph on PATH); runs nothing, writes nothing

A run /swd:queue started has SWD_UNATTENDED set to the model the queue started it on; the seal takes the
model from it, not from the 'Conductor:' line.

<run_dir> is .swd/runs/<name>/ in the project. A project folder also works: its last run by
name is checked.

Prints one problem per line. Exit 0 when there are none, 1 otherwise.
The formats checked here are documented in standards/run-folder.md.
"""
import argparse
import collections
import contextlib
import datetime
import errno
import hashlib
import itertools
import os
import posixpath
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

# run_evidence is imported where it is used: swd-queue.py and others import this module for its readers alone.

BUILDERS = {
    "generalist-engineer", "backend-engineer", "frontend-engineer",
    "database-engineer", "devops-engineer", "docs-writer",
}
AGENTS = BUILDERS | {"code-reviewer", "security-reviewer", "qa-engineer", "architect", "judge", "scout", "debugger"}
STATUSES = {"todo", "in-progress", "in-review", "done", "blocked"}
EVENTS = {"dispatch", "return", "verdict", "commit", "fix", "replan", "ruling", "wave-done", "blocked", "done", "start", "checkpoint", "resume"}
TASK_FIELDS = ("Role", "Wave", "Files", "Depends", "Check", "Outcome")
MODELS = ("haiku", "sonnet", "opus", "fable")
EFFORTS = ("low", "medium", "high", "xhigh")
BUILDER_SECTIONS = ("Summary", "Files changed", "Test first (failing)", "Test after (passing)", "Complexity", "Concerns")
CHECKER_SUFFIXES = ("code-reviewer", "security-reviewer", "qa-engineer")
PLACEHOLDERS = {"todo", "tbd", "n/a", "na", "none", "...", "-"}  # not evidence
VERDICT_RE = re.compile(r"^Verdict: (pass|fail)\s*$", re.M)
EVIDENCE_SECTIONS = ("Test first (failing)", "Test after (passing)")

TASK_RE = re.compile(r"^### (T\d+): (.+)$")
TASK_LIKE_RE = re.compile(r"^#+\s*T(ask)?\s*\d+\b", re.I)  # a heading that was meant to be a task
BASE_RE = re.compile(r"^Base commit: (\S+)", re.M)
COMMIT_ID_RE = re.compile(r"[0-9a-fA-F]{4,64}")  # decisions.md is text: only a commit id may reach git
FINISHES = ("merge-push", "pr", "branch")
CONDUCTORS = ("Fable 5.2", "Opus 5.6", "Opus 5.5")
SEAL_RE = re.compile(r"^Plan checksum: ([0-9a-f]{64})\s*$", re.M)
STAFFING_SEAL_RE = re.compile(r"^Staffing checksum: ([0-9a-f]{64})\s*$", re.M)
MARKER = "by dependency"  # 'Schedule: by dependency' in plan.md's header: tasks start by dependency, not by wave
SCHEDULE_SEAL = f"Schedule sealed: {MARKER}"
# The schedule line counts only where --seal writes it: in its block, so a line added elsewhere changes no rules.
MARKED_SEAL_RE = re.compile(r"^Plan checksum: [0-9a-f]{64}[ \t]*\n(?:Staffing checksum: [0-9a-f]{64}[ \t]*\n)?"
                            rf"{SCHEDULE_SEAL}[ \t]*$", re.M)
FILES_WARNING = 20  # --plan warns about a task that lists more files than this
HELD_AFTER = 3  # task commits without a checkpoint: from here on a due one holds every first start
FIELD_RE = re.compile(r"^- (%s): (.*)$" % "|".join(TASK_FIELDS))
TRUST_RE = re.compile(r"^- Trust boundary: (.*)$")
FOCUSED_RE = re.compile(r"^- Focused command: (.*)$")
TRUST_VALUE_RE = re.compile(r"yes \(.*\S.*\)")
ACTIVITY_RE = re.compile(r"^- \d{2}:\d{2}:\d{2} (\S+)( .*)?$")
START_DETAIL_RE = re.compile(rf" T\d+ (?:{'|'.join(sorted(BUILDERS))}) attempt \d+(?:, checkpoint .+)?")  # as --start writes it
COMMIT_RE = re.compile(r"^([TW]\d+):")
LEDGER_HEADER = ["Task", "Role", "Status", "Attempts"]
LEDGER_LINE_RE = re.compile(r"\|([^|]*)\|([^|]*)\|([^|]*)\|([^|]*)\|")
PART_RE = re.compile(r"Part: (T\d+), (?:(P[1-9][0-9]*)|new: (.*))\s*")  # in a failing review
REPORT_LINE_LIMIT = 10_000  # a longer line of a failing review is refused unread; the longest so far had 1,885 characters
# A line that was meant to be one: after marks, tags, digits and one list letter ('a)', 'iv.'), the word and its colon,
# or, with no colon, a task id and then 'new' or 'P<n>'. '> ' before it makes it a quote.
# The time must stay linear in the line, so MARKS reads any text one way only: '<->' is '<' and an arrow, never a tag,
# and a '<' that opens a tag is never a mark. The word may still stand inside a tag, but only the last: '<Part: T1, P1>'.
MARK = r"(?:[^\w<>]|[\d_])*"
MARKS = rf"(?:<(?!{MARK}[-=]>)[^<>]*>|<(?={MARK}[-=]>|[^<>]*(?:<|\Z))|[-=]>|[^\w<>]|[\d_])*"
LIST_LETTER = r"(?:[ivx]{2,4}|[a-z])[.)\]]"
PART_LIKE_RE = re.compile(rf"{MARKS}(?:{LIST_LETTER}{MARKS}(?:<{MARK})?|<{MARK}(?:{LIST_LETTER}{MARK})?)?"
                          r"part(?:(?:[^\w:]|_)*:|s?[\W\d_]*T\d+[\W_]*(?:new(?![^\W_])|P\d))", re.I)
FAILED_PART_RE = re.compile(r"Failed part: (T\d+) (P[1-9][0-9]*), attempt ([0-9]+), reports/(\S+), ([0-9a-f]{12}): (.+)")


def git_path(name):
    """A file path as git writes it: forward slashes (a plan or report written on Windows may use \\), normalised."""
    return posixpath.normpath(name.replace("\\", "/"))


def parse_plan(text):
    """Return (tasks, problems). A task is a dict: id, title, role, wave, files, depends, check."""
    tasks, problems, raw, current = [], [], {}, None
    for number, line in enumerate(text.splitlines(), 1):
        header = TASK_RE.match(line)
        if header:
            current = {"id": header.group(1), "title": header.group(2).strip(), "trust": None, "focused": None}
            raw[current["id"]] = {}
            tasks.append(current)
            continue
        if line.startswith("#"):
            current = None  # any other heading ends the task
            if TASK_LIKE_RE.match(line):
                problems.append(f"plan.md line {number}: a task heading must be '### T<n>: <title>'")
            continue
        trust = TRUST_RE.match(line)
        if trust and current:
            current["trust"] = trust.group(1).strip()  # the last line counts
        focused = FOCUSED_RE.match(line)
        if focused and current:
            current["focused"] = focused.group(1).strip()
        field = FIELD_RE.match(line)
        if field and current:
            raw[current["id"]][field.group(1)] = field.group(2).strip()
        elif field:
            problems.append(f"plan.md line {number}: '- {field.group(1)}:' is not under a task heading")

    for task in tasks:
        fields = raw[task["id"]]
        for name in TASK_FIELDS:
            if not fields.get(name):
                problems.append(f"plan.md: {task['id']} is missing '- {name}:'")
        task["role"] = fields.get("Role", "")
        task["check"] = fields.get("Check", "")
        task["files"] = [git_path(f.strip().strip("`")) for f in fields.get("Files", "").split(",") if f.strip()]
        depends = fields.get("Depends", "")
        task["depends"] = [] if depends.lower() in ("", "none") else [d.strip() for d in depends.split(",")]
        wave = fields.get("Wave", "")
        task["wave"] = int(wave) if wave.isdecimal() else None
        if wave and task["wave"] is None:
            problems.append(f"plan.md: {task['id']} Wave must be a number, got '{wave}'")
    return tasks, problems


def trust_problems(tasks):
    """One problem per task whose '- Trust boundary:' line is missing or not 'no' or 'yes (<what it touches>)'."""
    problems = []
    for task in tasks:
        value = task["trust"]
        if value is None:
            problems.append(f"plan.md: {task['id']} is missing '- Trust boundary:'; write '- Trust boundary: no' or '- Trust boundary: yes (<what it touches>)'")
        elif value != "no" and not TRUST_VALUE_RE.fullmatch(value):
            problems.append(f"plan.md: {task['id']} '- Trust boundary:' must be 'no' or 'yes (<what it touches>)', got '{value}'")
    return problems


# No [ \t]* beside the group: that form backtracks quadratically on a long run of blanks.
KIND_RE = re.compile(r"^Kind:(.*)$", re.M)
REPRODUCED_RE = re.compile(r"^Reproduced:(.*)$", re.M)
DIAGNOSIS_PARTS = ("Reproduction", "Root cause", "Ruled out", "Failing test")


def kind_problems(run_dir):
    """The 'Kind:' line of spec.md and, for 'Kind: bug', a reproduced and complete diagnosis.md. Only --plan and --seal call it.

    Every margin line counts and none overrides another: quoted issue text must not outvote the debugger's own line."""
    spec = read(run_dir / "spec.md")
    if spec is None:
        return []  # check_plan reports it
    kinds = [k.strip(" \t") for k in KIND_RE.findall(spec)]
    if not kinds:
        return ["spec.md: needs a line 'Kind: bug' or 'Kind: change'"]
    if len(kinds) > 1:
        return [f"spec.md: needs exactly one line 'Kind: bug' or 'Kind: change', found {len(kinds)}"]
    if kinds[0] not in ("bug", "change"):
        return [f"spec.md: 'Kind:' must be 'bug' or 'change', got '{kinds[0]}'"]
    if kinds[0] == "change":
        return []
    text = read(run_dir / "diagnosis.md")
    if text is None:
        return ["missing diagnosis.md: a 'Kind: bug' run is planned from the debugger's diagnosis"]
    reproduced = [r.strip(" \t") for r in REPRODUCED_RE.findall(text)]
    if reproduced == ["no"]:
        return ["diagnosis.md: 'Reproduced: no': the bug was not reproduced, so no fix may be planned; stop and ask the user"]
    if len(reproduced) > 1:
        problems = [f"diagnosis.md: needs exactly one line 'Reproduced: yes' or 'Reproduced: no', found {len(reproduced)}"]
    else:
        problems = [] if reproduced == ["yes"] else ["diagnosis.md: needs a line 'Reproduced: yes' or 'Reproduced: no'"]
    found = sections(text)
    headings = [line[3:].strip() for line in text.splitlines() if line.startswith("## ")]  # the key sections() uses
    for part in DIAGNOSIS_PARTS:
        n = headings.count(part)
        if n > 1:
            problems.append(f"diagnosis.md: '## {part}' appears {n} times; it must appear once")
        elif found.get(part, "").strip().lower() in PLACEHOLDERS | {""}:
            problems.append(f"diagnosis.md: needs a '## {part}' section with something under it")
    return problems


def parse_ledger(text):
    """Return ({task id: {role, status, attempts}}, problems)."""
    rows, problems = {}, []
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if cells[0] == "Task" or set(cells[0]) <= set("-: "):
            continue  # header and separator rows
        if len(cells) != 4:
            problems.append(f"ledger.md line {number}: expected 4 columns, got {len(cells)}")
            continue
        task_id, role, status, attempts = cells
        if status not in STATUSES:
            problems.append(f"ledger.md line {number}: unknown status '{status}'")
        if not attempts.isdecimal():
            problems.append(f"ledger.md line {number}: Attempts must be a number, got '{attempts}'")
        rows[task_id] = {"role": role, "status": status, "attempts": int(attempts) if attempts.isdecimal() else 0}
    return rows, problems


def read(path):
    """File text, or None when the file is missing or unreadable."""
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def decision(run_dir, key):
    """The value of the last 'Key: value' line in decisions.md, or None."""
    values = re.findall(rf"^{re.escape(key)}: (.+?)\s*$", read(run_dir / "decisions.md") or "", re.M)
    return values[-1] if values else None


def work_dir(run_dir, default):
    """Where the run's code is: its worktree while that exists, otherwise the given folder."""
    path = decision(run_dir, "Worktree")
    return Path(path) if path and Path(path).is_dir() else default


def check_finish_choice(run_dir):
    if decision(run_dir, "Finish") not in FINISHES:
        return ["decisions.md: needs a line 'Finish: merge-push', 'Finish: pr' or 'Finish: branch'"]
    return []


def check_conductor(run_dir):
    """For --plan and --seal only: a run from before 0.10.0 has no 'Conductor:' line and must still check clean."""
    if decision(run_dir, "Conductor") not in CONDUCTORS:
        return ["decisions.md: needs a line 'Conductor: Fable 5.2', 'Conductor: Opus 5.6' or 'Conductor: Opus 5.5'; the principal records the model it conducts on"]
    return []


def check_judge(run_dir, unattended=None):
    """Before the seal: a conductor not on Fable 5.2 has the Fable judge's line (or its failure) since the last seal.
    A seal with plan.md unchanged since the last one (a change to staffing.md alone) needs no new line.
    unattended is None (attended), "Fable 5.2", or "opus", a run /swd:queue started on a model other than Fable 5.2;
    the last two replace the 'Conductor:' line. The checker does not know which Opus the alias gave and does not need
    to. On "opus" nobody is there to judge instead, so the last judge line since the
    seal must be the judge's own verdict that the plan holds; there every 'Judge unreachable:' line counts, an empty
    or placeholder one included, so a failed re-dispatch never leaves an earlier verdict in force."""
    value = decision(run_dir, "Conductor") if unattended is None else unattended
    if value in (None, "Fable 5.2"):
        return []
    # Only \n, as decision() and Markdown viewers do: splitlines() would let \x0b or   hide a line inside another.
    lines = (read(run_dir / "decisions.md") or "").split("\n")
    sealed = [i for i, l in enumerate(lines) if SEAL_RE.match(l)]
    if sealed and plan_checksum(run_dir, missing="") == SEAL_RE.match(lines[sealed[-1]]).group(1):
        return []
    judged = []  # (key, value) of each real judge line since the last seal, in order
    for line in lines[sealed[-1] + 1 if sealed else 0:]:
        for key in ("Judge plan:", "Judge unreachable:"):
            if line.startswith(key) and (line[len(key):].strip().lower() not in PLACEHOLDERS | {""}
                                         or unattended is not None and key == "Judge unreachable:"):
                judged.append((key, line[len(key):].strip()))
    if unattended is None:
        return [] if judged else [f"decisions.md: the conductor is on {value}, so the plan needs the Fable judge: "
                                  "a 'Judge plan: ...' line, or 'Judge unreachable: ...', below the last 'Plan checksum:' line"]
    if not judged or judged[-1][0] != "Judge plan:":
        return ["decisions.md: this run was started by /swd:queue on a model other than Fable 5.2, so the plan needs "
                "the Fable judge's verdict: the last 'Judge plan:' or 'Judge unreachable:' line below the last "
                "'Plan checksum:' line must be 'Judge plan: ...'; 'Judge unreachable:' is not enough, "
                "and the run stops as blocked"]
    if not re.fullmatch(r"the plan holds\.?(?: \(reports/judge-\d+\.md\))?", judged[-1][1]):
        return ["decisions.md: this run was started by /swd:queue on a model other than Fable 5.2, so the plan needs "
                "the Fable judge's verdict that it holds: the last 'Judge plan:' line below the last 'Plan checksum:' "
                "line does not say 'the plan holds', and the conductor of such a run does not overrule it; "
                "the plan goes back to the architect"]
    return []


def check_staffing(run_dir):
    """Before the seal: the plan is judged, and staffing.md gives every task its agent, model and effort."""
    problems = []
    lines = (read(run_dir / "decisions.md") or "").splitlines()
    judged = [i for i, l in enumerate(lines) if l.startswith("Plan judged:") and l[12:].strip().lower() not in PLACEHOLDERS | {""}]
    sealed = [i for i, l in enumerate(lines) if SEAL_RE.match(l)]
    if not judged:
        problems.append("decisions.md: needs a line 'Plan judged: ...'; the principal judges the plan against the spec before the gate")
    elif sealed and judged[-1] < sealed[-1] and plan_checksum(run_dir, missing="") != SEAL_RE.match(lines[sealed[-1]]).group(1):
        problems.append("decisions.md: the 'Plan judged:' line is older than the last 'Plan checksum:'; "
                        "judge the amended plan and add a new 'Plan judged: ...' line")
    text = read(run_dir / "staffing.md")
    if text is None:
        return problems + ["missing staffing.md: the agent, model and effort for each task"]
    tasks = load_plan(run_dir)[0]
    ids = {t["id"] for t in tasks}
    labels = ids | {"plan", "review", "final"}
    agents = {}  # first cell -> Agent cell
    rows = []  # (line number, For, Model) of every well-formed row, in file order
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if "|" not in line:
            continue  # any line with a pipe is a row: Markdown renders one without a leading pipe as a row too
        cells = [c.strip() for c in line.strip("|").split("|")]
        if cells[:4] == ["For", "Agent", "Model", "Effort"] or all(c and set(c) <= set("-: ") for c in cells):
            continue  # the header and the separator, judged by the whole row: a first cell alone can be a real row's
        if len(cells) != 5:
            problems.append(f"staffing.md line {number}: expected 5 columns, got {len(cells)}")
            continue
        if cells[0] not in labels:
            problems.append(f"staffing.md line {number}: For must be a task id, plan, review or final, got '{cells[0]}'")
            continue
        agents[cells[0]] = cells[1]
        rows.append((number, cells[0], cells[2]))
        if cells[2] not in MODELS:
            problems.append(f"staffing.md line {number}: Model must be one of {', '.join(MODELS)}, got '{cells[2]}'")
        if cells[3] not in EFFORTS:
            problems.append(f"staffing.md line {number}: Effort must be one of {', '.join(EFFORTS)}, got '{cells[3]}'")
    for task in tasks:
        if task["id"] not in agents:
            problems.append(f"staffing.md: no row for {task['id']}")
        elif agents[task["id"]] != task["role"]:
            problems.append(f"staffing.md: {task['id']} Agent '{agents[task['id']]}' is not the plan's Role '{task['role']}'")
    for name in ("review", "final"):
        if name not in agents and not (name == "review" and run_mode(run_dir) == "quick"):
            problems.append(f"staffing.md: no row for {name}")
    builders = [(MODELS.index(model), _for) for _, _for, model in rows if _for in ids and model in MODELS]
    if builders:
        top = max(rank for rank, _ in builders)
        top_id = next(task_id for rank, task_id in builders if rank == top)
        for number, name, model in rows:
            if name in ("review", "final") and model in MODELS and MODELS.index(model) < top:
                problems.append(f"staffing.md line {number}: the {name} row is on {model}, below {top_id} on {MODELS[top]}; "
                                "a checker's model may not rank below any builder's")
    return problems


def run_mode(run_dir):
    match = re.search(r"^Mode: (prototype|production|quick)\s*$", read(run_dir / "spec.md") or "", re.M)
    return match.group(1) if match else None


def load_plan(run_dir):
    text = read(run_dir / "plan.md")
    return parse_plan(text) if text is not None else ([], [])


def schedule_lines(run_dir):
    """The values of the 'Schedule:' lines above plan.md's first '## ' heading."""
    header = re.split(r"^## ", read(run_dir / "plan.md") or "", maxsplit=1, flags=re.M)[0]
    return [value.strip() for value in re.findall(r"^Schedule:(.*)$", header, re.M)]


def by_dependency(run_dir):
    """Whether this run's tasks start by dependency. The seal's copy of the marker decides once there is a seal."""
    decisions = read(run_dir / "decisions.md") or ""
    if SEAL_RE.search(decisions):
        return bool(MARKED_SEAL_RE.search(decisions))
    return MARKER in schedule_lines(run_dir)


def schedule_problems(run_dir):
    """The marker rules of --plan and --seal: a new run needs it, and no amendment changes a sealed run's rules."""
    lines = schedule_lines(run_dir)
    if SEAL_RE.search(read(run_dir / "decisions.md") or "") and not by_dependency(run_dir):
        return ["plan.md: this run was sealed under the wave rules and keeps them; remove the 'Schedule:' line"] if lines else []
    if lines == [MARKER]:
        return []
    return [f"plan.md: needs exactly one line 'Schedule: {MARKER}' above its first '## ' heading"]


def rule_problems(run_dir):
    """C5, for --plan and --seal only: the focused command and timeout rule of a run that starts by dependency."""
    import run_evidence
    return run_evidence.plan_rules(read(run_dir / "plan.md") or "")[1] if by_dependency(run_dir) else []


def unordered_sharing(tasks):
    """C2: two tasks with a common file need one to reach the other through Depends."""
    depends = {t["id"]: t["depends"] for t in tasks}
    reached = {}

    def reaches(start, goal):
        if start not in reached:
            seen, todo = set(), [start]
            while todo:
                for dep in depends.get(todo.pop(), ()):
                    if dep not in seen:
                        seen.add(dep)
                        todo.append(dep)
            reached[start] = seen
        return goal in reached[start]

    owners = {}  # file -> {task id: None}, in plan order
    for task in tasks:
        for name in task["files"]:
            owners.setdefault(name, {})[task["id"]] = None
    return [f"plan.md: {first} and {second} both own {name} and neither depends on the other; say in Depends which goes first"
            for name, ids in owners.items() for first, second in itertools.combinations(ids, 2)
            if not (reaches(first, second) or reaches(second, first))]


def check_plan(run_dir, outcome=True):
    """Problems in spec.md and plan.md. Run before the approval gate.

    outcome=False leaves out the two Outcome rules, so a plan from before they existed still passes."""
    problems = []
    for key in ("Base branch", "Branch", "Worktree"):
        if not decision(run_dir, key):
            problems.append(f"decisions.md: needs a line '{key}: ...'; the run works on its own branch in its own worktree")
    if not (read(run_dir.parent.parent / "project.md") or "").strip():
        problems.append("missing .swd/project.md: the project's notes (test command, conventions, layout)")
    if not decision(run_dir, "Housekeeping"):
        problems.append("decisions.md: needs a 'Housekeeping:' line; run swd-clean.py <run> in preflight")
    if (read(run_dir / "write-check.txt") or "").strip() != "edited":
        problems.append("write-check.txt: the preflight write check has not passed (a subagent must write, then edit, this file)")
    spec = read(run_dir / "spec.md")
    if spec is None:
        problems.append("missing spec.md")
    else:
        if run_mode(run_dir) is None:
            problems.append("spec.md: needs a line 'Mode: quick', 'Mode: prototype' or 'Mode: production'")
        if "## Acceptance criteria" not in spec:
            problems.append("spec.md: needs a '## Acceptance criteria' section")

    plan = read(run_dir / "plan.md")
    if plan is None:
        return problems + ["missing plan.md"]
    if not re.search(r"^Test command: `.+`", plan, re.M):
        problems.append("plan.md: needs a line 'Test command: `<command>`'")
    if outcome:
        section = []  # the section's text up to the first task heading, which a plan with no '## Tasks' puts right below it
        for line in sections(plan).get("Outcome", "").splitlines():
            if TASK_RE.match(line) or TASK_LIKE_RE.match(line):
                break
            section.append(line)
        if "\n".join(section).strip().lower() in PLACEHOLDERS | {""}:
            problems.append("plan.md: needs a '## Outcome' section showing the finished result as it will really appear")
    tasks, parse_problems = parse_plan(plan)
    if not outcome:
        parse_problems = [p for p in parse_problems if not p.endswith(" is missing '- Outcome:'")]
    problems += parse_problems
    if not tasks:
        problems.append("plan.md: has no tasks")
    if run_mode(run_dir) == "quick" and len(tasks) > 1:
        problems.append("plan.md: quick mode is for one task; use prototype or production mode for more")

    by_id = {}
    for task in tasks:
        if task["id"] in by_id:
            problems.append(f"plan.md: task id {task['id']} is used twice")
        by_id[task["id"]] = task
        if task["role"] and task["role"] not in BUILDERS:
            problems.append(f"plan.md: {task['id']} Role '{task['role']}' is not a builder role")

    marked = by_dependency(run_dir)
    owners = {}  # (wave, file) -> first task id that owns it
    for task in tasks:
        for dep in task["depends"]:
            other = by_id.get(dep)
            if other is None:
                problems.append(f"plan.md: {task['id']} depends on {dep}, which does not exist")
            elif None not in (task["wave"], other["wave"]) and other["wave"] >= task["wave"]:
                problems.append(f"plan.md: {task['id']} depends on {dep}, which is not in an earlier wave")
        for name in () if marked else task["files"]:
            first = owners.setdefault((task["wave"], name), task["id"])
            if first != task["id"]:
                problems.append(f"plan.md: {first} and {task['id']} both own {name} in wave {task['wave']}")
    if marked:
        problems += unordered_sharing(tasks)
    return problems


def sections(text):
    """Map each '## Heading' to the text under it."""
    out, current = {}, None
    for line in text.splitlines():
        if line.startswith("## "):
            current = line[3:].strip()
            out[current] = ""
        elif current is not None:
            out[current] += line + "\n"
    return out


def check_verdict(run_dir, name):
    text = read(run_dir / "reports" / name)
    if text is None:
        return [f"missing reports/{name}"]
    verdicts = VERDICT_RE.findall(text)
    if len(verdicts) != 1:
        return [f"reports/{name}: needs exactly one Verdict line, found {len(verdicts)}"]
    if verdicts[0] != "pass":
        return [f"reports/{name}: Verdict is not pass"]
    return []


def git(repo_dir, *args):
    """Output of a git command in repo_dir. Paths come back unquoted, so non-ASCII names compare equal."""
    return subprocess.run(
        ["git", "-C", str(repo_dir), "-c", "core.quotePath=false", *args],
        capture_output=True, text=True, check=True, encoding="utf-8",
    ).stdout


def file_checksum(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def plan_checksum(run_dir, missing=None):
    """plan.md's checksum; a missing file gives `missing` when that is given, otherwise raises."""
    try:
        return file_checksum(run_dir / "plan.md")
    except OSError:
        if missing is None:
            raise
        return missing


def seal_plan(run_dir):
    """Record the checksums of plan.md and (when it exists) staffing.md in decisions.md. Done at the gate, and again after an approved re-plan or a staffing change."""
    checksum = plan_checksum(run_dir)
    marked = by_dependency(run_dir)  # before the checksum is written: a first seal reads the header
    before = read(run_dir / "decisions.md") or ""
    text = f"Plan checksum: {checksum}\n"
    if (run_dir / "staffing.md").is_file():
        text += f"Staffing checksum: {file_checksum(run_dir / 'staffing.md')}\n"
    if marked:
        text += SCHEDULE_SEAL + "\n"
    with open(run_dir / "decisions.md", "a", encoding="utf-8") as f:
        # A last line with no newline would swallow the checksum, and the seal would never be read back.
        f.write(("" if before.endswith("\n") or not before else "\n") + text)
    return checksum


def check_seal(run_dir):
    """plan.md and staffing.md must still be what was last sealed. An unsealed run has nothing to compare,
    and a run with no 'Staffing checksum:' line (sealed before 0.8.1) has nothing to compare for staffing.md."""
    decisions = read(run_dir / "decisions.md") or ""
    seals = SEAL_RE.findall(decisions)
    staffing = STAFFING_SEAL_RE.findall(decisions)
    problems = []
    try:
        current = plan_checksum(run_dir)
    except OSError:
        problems += ["missing plan.md"] if seals else []
    else:
        if seals and seals[-1] != current:
            problems.append("plan.md: changed since it was sealed; only the architect amends it, and the principal seals it again")
    if staffing:
        try:
            now = file_checksum(run_dir / "staffing.md")
        except OSError:
            now = None
        if staffing[-1] != now:
            problems.append("staffing.md: changed since it was sealed; only the principal changes it, and seals the run again")
    return problems


def changed_files(repo_dir, *options):
    """Uncommitted paths in the working copy, outside the run folder."""
    names = []
    for line in git(repo_dir, "status", "--porcelain", "--untracked-files=all", *options).splitlines():
        name = line[3:].split(" -> ")[-1].strip('"')
        if not name.startswith(".swd/"):
            names.append(name)
    return names


def activity(run_dir):
    """activity.md's well-formed lines as (event, words of the detail)."""
    matches = map(ACTIVITY_RE.match, (read(run_dir / "activity.md") or "").split("\n"))  # as in decision(): no hidden break
    return [(m.group(1), [w for w in re.split(r"[\s,]+", m.group(2) or "") if w]) for m in matches if m]


def starts(run_dir, task_id):
    """How many times task_id was started: its 'start' lines."""
    return sum(event == "start" and words[:1] == [task_id] for event, words in activity(run_dir))


def open_agents(run_dir):
    """(label, agent) for every agent dispatched or started and not yet back, in order of opening."""
    opened = {}  # an ordered set
    for event, words in activity(run_dir):
        if event == "resume":
            opened.clear()
        if event not in ("start", "dispatch", "return", "verdict") or not words:
            continue
        label, named = words[0], []
        for word in words if words[0] in AGENTS else words[1:]:
            if word in AGENTS:
                named.append(word)
            elif word != "and":
                break
        if event in ("start", "dispatch"):
            for agent in named or (["agent"] if event == "dispatch" else []):
                opened[label, agent] = None
        else:
            for pair in [p for p in opened if p[0] == label and (p[1] in named if named else p[1] in BUILDERS | {"agent"})]:
                del opened[pair]
    return list(opened)


def edits(run_dir, repo_dir, tasks, rows):
    """{uncommitted file: ids of the tasks that hold it}: its started, unfinished owners, else all its owners.
    Raises when git cannot be read."""
    started = {words[0] for event, words in activity(run_dir) if event == "start" and words}
    started |= {task_id for task_id, row in rows.items() if row["attempts"] > 0}
    started -= {task_id for task_id, row in rows.items() if row["status"] == "done"}
    owners = {}
    for task in tasks:
        for name in dict.fromkeys(task["files"]):
            owners.setdefault(name, []).append(task["id"])
    return {name: [i for i in owners.get(name, []) if i in started] or owners.get(name, [])
            for name in changed_files(repo_dir, "--no-renames")}  # a rename also touches its old path


def being_edited(run_dir, repo_dir):
    """What is being edited now, one line each; empty when nothing is."""
    rows = parse_ledger(read(run_dir / "ledger.md") or "")[0]
    try:
        held = edits(run_dir, repo_dir, load_plan(run_dir)[0], rows)
    except (OSError, subprocess.CalledProcessError):
        return [f"{repo_dir}: cannot read git status"]  # not empty: unknown is not 'nothing'
    lines = [f"{name} has uncommitted changes ({', '.join(ids) or 'no task'})" for name, ids in held.items()]
    building = dict.fromkeys(label for label, agent in open_agents(run_dir) if agent in BUILDERS)
    return lines + [f"{label} is being built" for label in building]


def ancestors(history, sha):
    """sha and every commit of history, {commit: (parents, ...)}, that it comes after."""
    found, todo = set(), [sha]
    while todo:
        sha = todo.pop()
        if sha in history and sha not in found:
            found.add(sha)
            todo += history[sha][0]
    return found


def fix_landed(history, failed_at):
    """history is {commit: (parents, task id or None)} up to the passing run. True when a commit after failed_at is
    for a task that had already committed by then."""
    before = ancestors(history, failed_at)
    committed = {history[sha][1] for sha in before} - {None}
    return any(task in committed for sha, (_, task) in history.items() if sha not in before)


def task_history(run_dir, repo_dir, head, task_id):
    """This run's commits up to head, for fix_landed; empty when they cannot be told. A commit of task_id itself,
    or one that changes no file, keeps its place but counts for no task."""
    base = BASE_RE.search(read(run_dir / "decisions.md") or "")
    # head is text from a record file, which swd-test.py writes whole: nothing shorter, a branch name, say, reaches git
    if not base or not COMMIT_ID_RE.fullmatch(base.group(1)) or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", head or ""):
        return {}
    try:
        log = git(repo_dir, "log", "--name-only", "--format=%x00%H%x00%P%x00%s%x00", f"{base.group(1)}..{head}")
    except (OSError, subprocess.CalledProcessError):
        return {}
    history = {}
    parts = log.split("\0")[1:]
    for sha, parents, subject, files in zip(*[iter(parts)] * 4):
        match = COMMIT_RE.match(subject)
        task = match.group(1) if match and match.group(1)[0] == "T" and files.strip() else None
        history[sha] = (parents.split(), None if task == task_id else task)
    return history


def standing_failures(full):
    """(F, the files of F's other edits that the last run still ran beside) for each earlier full record F on the same
    files as the last one that did not pass and that C6's condition 1 does not clear."""
    import run_evidence
    last = full[-1]
    # however far back; a record with no 'Files:' says nothing about which files it ran on
    for failed in full[:-1]:
        if failed["files"] and failed["files"] == last["files"] and not run_evidence.passed(failed):
            beside = [name for name in failed["other"] if name in last["other"]]
            if beside or not (failed["other"] and last["other_known"]):  # else what it ran beside is gone
                yield failed, beside


def beside_ids(other, names):
    """The tasks a record's 'Other edits' gives for the named files, as one message names them."""
    ids = dict.fromkeys(i for name in names for i in str(other[name]).split(", ") if i)
    return ", ".join(ids) or "no task"


def rerun_problems(run_dir, repo_dir, task_id, full, unattended=None):
    """C6: an earlier failure on the same files as the passing last full Check needs more than a second run."""
    last = full[-1]
    # only the user can allow a rerun, and a run nobody attends has no user to write the line
    lines = [] if unattended else (read(run_dir / "decisions.md") or "").split("\n")  # as in decision(): no hidden break
    problems, history = [], None
    for failed, beside in standing_failures(full):
        allowed = f"Rerun allowed: {failed['name'][:-len('.txt')]}, "
        if any(line.startswith(allowed) and line[len(allowed):].strip().lower() not in PLACEHOLDERS | {""} for line in lines):
            continue
        if history is None:
            history = task_history(run_dir, repo_dir, last["commit"], task_id)  # one git call, however many failures
        if fix_landed(history, failed["commit"]):
            continue
        end = f"; run it again once {', '.join(beside)} are committed" if beside else ": running again does not clear a failure"
        problems.append(f"evidence: {task_id} failed (evidence/{failed['name']}) and then passed on the same files "
                        f"(evidence/{last['name']}){end}")
    return problems


def task_evidence(run_dir, repo_dir, task, unattended=None):
    """C6, what --task asks of a run that starts by dependency: a passing full run of the plan's
    Check on the files as they are."""
    import run_evidence
    task_id = task["id"]
    full = [r for r in run_evidence.records(run_dir, task_id) if r["kind"] == "full"]
    if not full:
        return [f"evidence: {task_id} has no full Check recorded; run swd-test.py <run> {task_id}"]
    last = full[-1]
    where = f"(evidence/{last['name']})"
    problems = []
    if not run_evidence.passed(last):
        line = f"evidence: {task_id}'s last full Check did not pass {where}"
        if last["other"]:
            line += (f"; it ran beside uncommitted changes of {beside_ids(last['other'], last['other'])} ({', '.join(last['other'])}): "
                     "run it again before any fix, once they are gone")
        problems.append(line)
    # the command as swd-test.py takes it from the plan, less the outer spaces a record's header does not keep
    if last["command"] != task["check"].strip().strip("`").strip():
        problems.append(f"evidence: {task_id}'s last full Check did not run the plan's '- Check:' {where}; "
                        f"run swd-test.py <run> {task_id}")
    try:
        if run_evidence.fingerprint(repo_dir, task["files"]) != last["files"]:
            problems.append(f"evidence: {task_id}'s files changed since its last full Check {where}")
    except OSError as error:  # a folder or submodule under 'Files:', or no permission
        problems.append(f"evidence: {task_id}'s files cannot be read: {error}")
    if run_evidence.passed(last):
        problems += rerun_problems(run_dir, repo_dir, task_id, full, unattended)
    return problems


def check_task(run_dir, repo_dir, task_id, unattended=None):
    """Before a returned task is reviewed: every uncommitted change must be owned, and the task's
    own changes must be ones its report claims. A change nobody claims means something wrote
    outside the process, and that is for the user to look at, not for the run to absorb."""
    problems = check_seal(run_dir)
    tasks, _ = load_plan(run_dir)
    task = next((t for t in tasks if t["id"] == task_id), None)
    if task is None:
        return problems + [f"{task_id} is not in plan.md"]

    report_name = f"{task_id}-{task['role']}.md"
    report = read(run_dir / "reports" / report_name)
    claimed = set()
    if report is None:
        problems.append(f"missing reports/{report_name}")
    else:
        for line in sections(report).get("Files changed", "").splitlines():
            entry = line.strip().lstrip("-*").strip().strip("`")
            if entry:  # "path", or "path (what changed)"
                claimed |= {git_path(entry), git_path(entry.split()[0].strip("`"))}
    if by_dependency(run_dir):
        problems += task_evidence(run_dir, repo_dir, task, unattended)

    owned_by_any = {name for t in tasks for name in t["files"]}
    try:
        changed = changed_files(repo_dir)
    except (OSError, subprocess.CalledProcessError):
        return problems + [f"{repo_dir}: cannot read git status"]
    for name in changed:
        if name not in owned_by_any:
            problems.append(f"{name} changed, but no task owns it")
        elif name in task["files"] and report is not None and name not in claimed:
            problems.append(f"{name} changed, but is not listed under 'Files changed' in reports/{report_name}")
    return problems


def green(record):
    """A marked run's record that counts as passing: with no 'Files:' lines, None == None would read as files that
    stayed still."""
    import run_evidence
    return bool(record["files"]) and run_evidence.passed(record)


def exits(run_dir, label):
    """The exit code of each record of a label, as a run that goes by waves is judged."""
    codes = []
    for path in sorted((run_dir / "evidence").glob(f"{label}-[0-9]*.txt")):
        match = re.search(r"^Exit: (-?\d+)\s*$", read(path) or "", re.M)
        codes.append(int(match.group(1)) if match else None)
    return codes


def run_commits(run_dir, repo_dir):
    """(HEAD, {commit: (parents, subject)} since the base), or None when they cannot be told."""
    base = BASE_RE.search(read(run_dir / "decisions.md") or "")
    if not base or not COMMIT_ID_RE.fullmatch(base.group(1)):
        return None
    try:
        head = git(repo_dir, "rev-parse", "HEAD").strip()
        log = git(repo_dir, "log", "--format=%x00%H%x00%P%x00%s", f"{base.group(1)}..HEAD")
    except (OSError, subprocess.CalledProcessError, UnicodeDecodeError):
        return None
    parts = log.split("\0")[1:]
    return head, {sha: (parents.split(), subject.rstrip("\n")) for sha, parents, subject in zip(*[iter(parts)] * 3)}


def why_not_committed(task_id, row, committed, holding, building):
    """None when the task is committed: its row is done, it has its commit and nothing of it is being edited."""
    if row["status"] != "done":
        return f"its ledger row is {row['status']}"
    if task_id not in committed:
        return f"no '{task_id}:' commit since the base"
    if task_id in holding:
        return f"uncommitted changes in {holding[task_id]}"
    return "it is being built" if task_id in building else None  # a fix started, its row not yet changed


def checkpoint_state(run_dir, head, commits, tasks, why, task):
    """(what the 'start' line says of checkpoints, how many task commits no passing one covers)."""
    import run_evidence
    found = run_evidence.records(run_dir, "checkpoint")
    good = next((record for record in reversed(found) if green(record)), None)
    covered = ancestors(commits, good["commit"]) if good else set()
    matches = (COMMIT_RE.match(subject) for sha, (_, subject) in commits.items() if sha not in covered)
    uncovered = {m.group(1) for m in matches if m and m.group(1).startswith("T")}
    if found and not run_evidence.passed(found[-1]) and found[-1]["commit"] == head:
        return "failed", len(uncovered)
    # someone would build on work no checkpoint has seen
    waiting = any(why[t["id"]] and not any(why.get(d, True) for d in t["depends"]) and uncovered.intersection(t["depends"])
                  for t in tasks)
    if waiting or found and not green(found[-1]):
        return f"due, {len(uncovered)} uncovered", len(uncovered)
    if good and task["depends"] and not uncovered.intersection(task["depends"]):
        return f"covered by {good['name'][:-len('.txt')]}", len(uncovered)
    return "not due", len(uncovered)


def waits_for(run_dir, task_id):
    """The tasks whose uncommitted changes this task's full Check has to be run again without, or None."""
    import run_evidence
    full = [r for r in run_evidence.records(run_dir, task_id) if r["kind"] == "full"]
    if not full:
        return None
    other = full[-1]["other"]
    if not run_evidence.passed(full[-1]):
        return beside_ids(other, other) if other else None
    for failed, beside in standing_failures(full):
        if failed["other"]:  # one that failed alone is not cleared by waiting
            return beside_ids(other, beside) if beside else beside_ids(failed["other"], failed["other"])
    return None


def activity_problems(run_dir, marked):
    """Why activity.md cannot be trusted to show every agent at work. In a marked run each line must have its form, and
    each 'start' or 'dispatch' must name what it opens: activity() and open_agents() skip any other."""
    try:
        text = (run_dir / "activity.md").read_bytes().decode("utf-8")  # not read(): it turns \r into a line break
    except FileNotFoundError:
        return []
    except (OSError, UnicodeDecodeError):
        return ["activity.md: cannot be read"]
    problems = []
    for number, line in enumerate(text.split("\n") if marked else [], 1):
        match = ACTIVITY_RE.match(line)
        if line and line.splitlines() != [line]:  # before the blank lines: strip() takes these characters for blanks
            problems.append(f"activity.md line {number}: holds a carriage return or another hidden line separator")
            continue
        if not line.strip():
            continue
        event, detail = (match.group(1), match.group(2) or "") if match else (None, "")
        if (event not in EVENTS or event == "dispatch" and not re.search(r"[^\s,]", detail)
                or event == "start" and not START_DETAIL_RE.fullmatch(detail)):
            problems.append(f"activity.md line {number}: expected '- HH:MM:SS <event> <detail>'")
    return problems


def read_ledger(text, ids):
    """(rows, problems) of ledger.md for --start. ids are the plan's. parse_ledger passes over a line it does not take
    for a row; here each line that is not blank must be the header, the separator or the one row of a task."""
    problems, kept, listed = [], [], []
    for number, line in enumerate(text.splitlines(), 1):
        match = LEDGER_LINE_RE.fullmatch(line.strip())
        row = [c.strip() for c in match.groups()] if match else []
        known = row and (row[0] in ids or row == LEDGER_HEADER or all(re.fullmatch(":?-+:?", c) for c in row))
        if line.strip() and not known:
            problems.append(f"ledger.md line {number}: expected '| <task id> | <role> | <status> | <attempts> |' with a "
                            "task of plan.md, the header or the separator")
        elif known and row[0] in ids:
            listed.append(row[0])
        kept.append(line if known else "")  # a blank keeps parse_ledger's line numbers right
    rows, found = parse_ledger("\n".join(kept))
    problems += found + [f"ledger.md: {i} has {n} rows" for i, n in collections.Counter(listed).items() if n > 1]
    return rows, problems or [f"ledger.md: no row for {i}" for i in ids if i not in rows]


def place_problems(run_dir):
    """Why decisions.md does not say for certain which worktree, branch and base commit are this run's. Any spacing
    makes such a line, and so does one behind a hidden line break; decision() and BASE_RE would pass over them."""
    lines = (read(run_dir / "decisions.md") or "").splitlines()
    problems = []
    for key in ("Worktree", "Base commit", "Branch"):
        matches = (re.match(rf"[\s\ufeff]*{key}\s*:(.*)", line) for line in lines)
        values = [m.group(1).strip() for m in matches if m]
        if len(set(values)) > 1:
            problems.append(f"decisions.md: has '{key}:' lines that differ: {', '.join(dict.fromkeys(values))}")
    problems += [f"decisions.md: needs a line '{key}: ...'" for key in ("Worktree", "Branch") if decision(run_dir, key) is None]
    work = decision(run_dir, "Worktree")
    if not problems and not Path(work).is_dir():  # work_dir() would give the user's own copy
        problems.append(f"decisions.md: the worktree {work} is not there")
    return problems


def part_name(text):
    """A reviewer's words for a part, fit for decisions.md, whose lines the seal reads: one short printable line."""
    return " ".join("".join(c for c in text if c.isprintable() or c.isspace()).split())[:120].rstrip()


def report_parts(name, text, ids, known):
    """([(task, part or None for a new one, its words)], problems) of one review; a passing one fails nothing.
    What cannot be read for certain is a problem, never passed over: it could hide a failed part."""
    verdicts = VERDICT_RE.findall(text)
    count = sum(line.startswith("Verdict:") for line in text.splitlines())  # also behind a hidden break
    if count != 1 or len(verdicts) != 1:
        return [], [f"reports/{name}: needs exactly one Verdict line, found {count if count != 1 else 0}"]
    if verdicts == ["pass"]:
        return [], []
    parts, problems = [], []
    for number, line in enumerate(text.split("\n"), 1):
        too_long = len(line) > REPORT_LINE_LIMIT
        # also behind a hidden break
        meant = 0 if too_long else sum(bool(PART_LIKE_RE.match(piece)) for piece in line.splitlines())
        if not (meant or too_long):
            continue
        match = PART_RE.fullmatch(line) if meant == 1 else None
        task, part, words = match.groups() if match else (None, None, None)
        words = part_name(words or "")
        if task not in ids or not (part or words):
            problems.append(f"reports/{name} line {number}: expected 'Part: <task id>, new: <what is wrong>' or "
                            "'Part: <task id>, P<n>' at the left margin, with a task of plan.md; send it back to its reviewer")
        elif part and (task, part) not in known:
            problems.append(f"reports/{name}: 'Part: {task}, {part}': {task} has no such part; send it back to its reviewer")
        else:
            parts.append((task, part, words))
    owner = name.split("-")[0]  # a task's review fails that task; a final one any
    if not problems and not any(owner in ("final", task) for task, _, _ in parts):
        problems.append(f"reports/{name}: Verdict: fail with no 'Part: {'T<n>' if owner == 'final' else owner}, ...' line; "
                        "send it back to its reviewer to add one")
    return parts, problems


def collect_parts(run_dir, task_id, ids):
    """C8: add a 'Failed part:' line to decisions.md for each part the failing reviews of task_id, and of the whole
    change, name and that is not there yet. Gives why it could not. A report with a problem is not recorded at all: the
    corrected one is another report, and would be recorded again. A record cut short is completed."""
    path = run_dir / "decisions.md"
    *whole, tail = (read(path) or "").split("\n")  # the tail has no line end: it may be a line cut short
    recorded, problems = [], []
    for number, line in enumerate(whole, 1):
        if re.match(r"Failed part\s*:", line):
            match = FAILED_PART_RE.fullmatch(line)
            if match:
                recorded.append(match.groups())
            else:
                problems.append(f"decisions.md line {number}: expected 'Failed part: ...' as check_run.py --start writes it")
    if problems:
        return problems
    known = {}  # (task, part) -> its first words
    for task, part, _, _, _, words in recorded:
        known.setdefault((task, part), words)
    numbers = {(task, words): part for (task, part), words in reversed(known.items())}  # of two alike, the earlier
    last = max((int(part[1:]) for _, part in known), default=0)
    collected = {(report, digest, task, part) for task, part, _, report, digest, _ in recorded}
    begun = {key[:2] for key in collected}
    attempts = collections.Counter(words[0] for event, words in activity(run_dir) if event == "start" and words)

    lines = []
    for name in (f"{i}-{role}.md" for i in (task_id, "final") for role in ("code-reviewer", "security-reviewer")):
        review = run_dir / "reports" / name
        try:
            stamp, data = review.stat().st_mtime_ns, review.read_bytes()
            text = data.decode("utf-8")
        except FileNotFoundError:
            continue
        except (OSError, UnicodeDecodeError):
            problems.append(f"reports/{name}: cannot be read")
            continue
        digest = hashlib.sha256(f"{stamp}\0".encode() + data).hexdigest()[:12]  # with the time: the same words can fail twice
        parts, found = report_parts(name, text, ids, known)
        if found and (name, digest) not in begun:  # one begun had no problem then: a re-plan can have dropped its task
            problems += found
            continue
        for task, part, words in parts:
            part = part or numbers.get((task, words))  # the same words are the same part
            if part is None:
                last += 1
                part = numbers[task, words] = f"P{last}"
                known[task, part] = words
            if (name, digest, task, part) not in collected:
                collected.add((name, digest, task, part))
                lines.append(f"Failed part: {task} {part}, attempt {attempts[task]}, reports/{name}, {digest}: {known[task, part]}\n")
    lines.sort(key=lambda line: not line.startswith(tail))  # the one cut short first: only its rest is written
    completes = bool(lines) and lines[0].startswith(tail)
    if re.match(r"Failed part\s*:", tail) and not completes:
        return problems + [f"decisions.md line {len(whole) + 1}: expected 'Failed part: ...' as check_run.py --start writes it"]
    if lines:
        size = path.stat().st_size
        try:
            with open(path, "a", encoding="utf-8", newline="\n") as f:
                f.write("".join(lines)[len(tail):] if completes else "\n" + "".join(lines))
        except OSError as error:
            problems.append(f"decisions.md: cannot be written: {error}")
            with contextlib.suppress(OSError):  # the next call completes what this leaves
                os.truncate(path, size)
    return problems


def design_reasons(run_dir, task_id, unattended=None):
    """C8: why no fix of task_id may start: a part that failed review after two attempts needs a design decision. What
    follows the decision is the playbook's. Attempts count, not reports: two reviewers failing one is one failure."""
    lines = (read(run_dir / "decisions.md") or "").split("\n")  # as in decision(): no hidden break

    def says(line, key):
        return line.startswith(key) and line[len(key):].strip().lower() not in PLACEHOLDERS | {""}

    def conductor(at):
        """The model that wrote line `at`: the queue's own, else the last 'Conductor:' line above it."""
        if unattended:
            return unattended if unattended == "Fable 5.2" else "a model other than Fable 5.2"
        named = [line[len("Conductor:"):].strip() for line in lines[:at] if line.startswith("Conductor: ")]
        return ([name for name in named if name] or ["an unknown model"])[-1]

    failures = {}  # part -> [(line index, attempt, words)]
    for i, line in enumerate(lines):
        match = FAILED_PART_RE.fullmatch(line)
        if match and match.group(1) == task_id:
            failures.setdefault(match.group(2), []).append((i, int(match.group(3)), match.group(6)))
    reasons = []
    for part, failed in failures.items():
        label = f"{task_id} {part}"
        first, words = failed[0][1:]
        second = next(((i, attempt) for i, attempt, _ in failed if attempt != first), None)
        if second is None:
            continue
        decided = [i for i, line in enumerate(lines) if i > second[0] and says(line, f"Design decision: {label}:")]
        if not decided:
            reasons.append(f"{label} ({words}) failed review after attempts {first} and {second[1]}: record "
                           f"'Design decision: {label}: <the design>' in decisions.md before the next fix")
            continue
        judged = next((i for i, line in enumerate(lines) if i > second[0]
                       and (says(line, "Judge ruling:") or says(line, "Judge unreachable:"))), len(lines))
        if not any(i > judged or conductor(i) == "Fable 5.2" for i in decided):
            reasons.append(f"{label}: the conductor is on {conductor(decided[-1])}, so its design decision needs the Fable judge "
                           "first: a 'Judge ruling: ...' line, or 'Judge unreachable: ...', above it")
    return reasons


def start_reasons(run_dir, task_id, unattended=None):
    """C4: (why task_id may not start now, the 'start' line to write when there is no reason)."""
    tasks = load_plan(run_dir)[0]
    task = next((t for t in tasks if t["id"] == task_id), None)
    if task is None:
        return [f"{task_id} is not in plan.md"], None
    if not SEAL_RE.search(read(run_dir / "decisions.md") or ""):
        return ["the plan is not sealed: no 'Plan checksum:' line in decisions.md"], None
    problems = check_seal(run_dir)
    if problems:
        return problems, None

    # Everything below is read from these. Unknown is not 'nothing', so whatever cannot be read refuses.
    text = read(run_dir / "ledger.md")
    rows, problems = ({}, ["missing ledger.md"]) if text is None else read_ledger(text, dict.fromkeys(t["id"] for t in tasks))
    marked = by_dependency(run_dir)
    problems += activity_problems(run_dir, marked)
    mode, modes = run_mode(run_dir), re.findall(r"^Mode:", read(run_dir / "spec.md") or "", re.M)
    if len(modes) > 1:
        problems.append("spec.md: needs exactly one line 'Mode: quick', 'Mode: prototype' or 'Mode: production', "
                        f"found {len(modes)}")
    elif mode is None:  # not sealed, and read as 'not production' it would drop the checkpoints and wave suites
        problems.append("spec.md: needs a line 'Mode: quick', 'Mode: prototype' or 'Mode: production'")
    problems += place_problems(run_dir)
    if problems:
        return problems, None
    work, branch = decision(run_dir, "Worktree"), decision(run_dir, "Branch")
    repo_dir, history = Path(work), None
    try:
        top, ref = git(repo_dir, "rev-parse", "--show-toplevel", "--symbolic-full-name", "HEAD").rstrip("\n").rsplit("\n", 1)
        # In a folder that is no worktree git answers for the project around it.
        if not os.path.isabs(work) or not os.path.samefile(top, work) or ref != f"refs/heads/{branch}":
            return [f"decisions.md: the worktree {work} is not the top of a git work tree on the branch {branch}"], None
        # BASE_RE takes the first word of a value that says more
        history = run_commits(run_dir, repo_dir) if COMMIT_ID_RE.fullmatch(decision(run_dir, "Base commit") or "") else None
    except (OSError, subprocess.CalledProcessError, ValueError):  # not UTF-8, or no branch: git exits 0 on a tag named HEAD
        pass  # history stays None
    if history is None:
        return [f"{repo_dir}: cannot read git history"], None
    try:
        held = edits(run_dir, repo_dir, tasks, rows)
    except (OSError, subprocess.CalledProcessError, UnicodeDecodeError):
        return [f"{repo_dir}: cannot read git status"], None

    head, commits = history
    opened = open_agents(run_dir)
    building = {label for label, agent in opened if agent in BUILDERS}
    committed = {m.group(1) for m in (COMMIT_RE.match(subject) for _, subject in commits.values()) if m}
    if not marked:  # a wave's commit is each of its tasks' commit
        committed |= {t["id"] for t in tasks if f"W{t['wave']}" in committed}
    holding = {}  # task id -> the first uncommitted file it holds
    for name, ids in held.items():
        for i in ids:
            holding.setdefault(i, name)
    why = {t["id"]: why_not_committed(t["id"], rows[t["id"]], committed, holding, building) for t in tasks}
    reasons = []

    working = [agent for label, agent in opened if label == task_id]
    if working:
        reasons.append(f"{task_id} is still being worked on: {', '.join(working)}")

    if marked:
        reasons += [f"{task_id} depends on {d}, which is not committed: {why.get(d, 'it is not in plan.md')}"
                    for d in task["depends"] if why.get(d, True)]
    elif any(t["wave"] is None for t in tasks):
        reasons.append("plan.md: every task needs a wave number")
    else:
        here = f"{task_id} is in wave {task['wave']}, and "
        reasons += [f"{here}{t['id']} of wave {t['wave']} is not committed: {why[t['id']]}"
                    for t in tasks if t["wave"] < task["wave"] and why[t["id"]]]
        if mode == "production":
            for wave in sorted({t["wave"] for t in tasks if t["wave"] < task["wave"]}):
                codes = exits(run_dir, f"wave-{wave}")
                if not codes:
                    reasons.append(f"{here}there is no wave-{wave} run")
                elif codes[-1] != 0:
                    reasons.append(f"{here}the last wave-{wave} run of the test suite did not pass")

    mine = set(task["files"])
    for other in tasks:
        shared = next((name for name in other["files"] if name in mine), None)
        if other is task or shared is None:
            continue
        status = rows[other["id"]]["status"]
        if status in ("in-progress", "in-review"):
            state = f"is {status}"
        elif other["id"] in building:
            state = "is being built"
        elif other["id"] in holding:
            state = "has uncommitted changes"
        else:
            continue
        reasons.append(f"{task_id} shares {shared} with {other['id']}, which {state}")

    cap = parallel_cap(os.environ)[0]
    if cap is not None and len(opened) >= cap:
        working = ", ".join(f"{label} {agent}" for label, agent in opened)
        reasons.append(f"the cap is {cap} and {len(opened)} agents are working: {working}")

    count = starts(run_dir, task_id)
    line = f"start {task_id} {task['role']} attempt {count + 1}"
    if not marked:
        return reasons, line
    state, uncovered = "not due", 0
    if mode == "production":
        state, uncovered = checkpoint_state(run_dir, head, commits, tasks, why, task)
    # A fix or a resumed task is never held: a dirty tree and a held task would wait for each other.
    if not count and not rows[task_id]["attempts"]:
        if state.startswith("due"):
            if not held and not building:
                reasons.append("a checkpoint is due and nothing is being edited: run swd-test.py <run> checkpoint first")
            if uncovered >= HELD_AFTER:
                reasons.append(f"a checkpoint is due and {uncovered} task commits have none: "
                               "start nothing new until it has run")
        for other in tasks:
            label = other["id"]
            if label == task_id or rows[label]["status"] != "in-progress" or label in building:
                continue
            ids = waits_for(run_dir, label)
            if ids:
                reasons.append(f"{label}'s Check waits to run again without the uncommitted changes of {ids}: "
                               "start nothing new until it has")
    # Before the fix, so before a new review overwrites the report; and whether or not the task may start.
    reasons += collect_parts(run_dir, task_id, rows)
    reasons += design_reasons(run_dir, task_id, unattended)
    return reasons, f"{line}, checkpoint {state}"


@contextlib.contextmanager
def start_lock(run_dir):
    """Hold the run's start lock: gives None, or why it could not be taken. The OS drops it when its holder dies, so
    the file stays and says nothing by being there."""
    fd = refused = None
    try:
        path = run_dir / "start.lock"
        if path.is_symlink():
            raise OSError("it is a link; remove it")
        fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        if fd is not None and error.errno in (errno.EAGAIN, errno.EACCES):  # EACCES is how Windows says it
            refused = "another check_run.py --start of this run is working: run this one again once it has answered"
        else:
            refused = f"start.lock: cannot be locked: {error}"
    try:
        yield refused
    finally:
        if fd is not None:
            if os.name == "nt" and refused is None:
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)  # closing alone may free it late
            os.close(fd)


def start_main(run_dir, task_id, unattended=None):
    """--start: when nothing stands in the way, write the task's 'start' line, which takes its place at once.
    Everything it decides on is read under the lock, or two calls could both say yes."""
    with start_lock(run_dir) as refused:
        reasons, line = ([refused], None) if refused else start_reasons(run_dir, task_id, unattended)
        if not reasons:
            path = run_dir / "activity.md"
            before = read(path) or ""
            try:
                with open(path, "a", encoding="utf-8", newline="\n") as f:   # LF on Windows too
                    # A last line with no newline would swallow this one, and the place would not be taken.
                    f.write(("" if before.endswith("\n") or not before else "\n")
                            + f"- {datetime.datetime.now():%H:%M:%S} {line}\n")
            except OSError as error:
                reasons = [f"activity.md: cannot be written: {error}"]
            else:
                print(f"{task_id} may start")
                return 0
    for reason in reasons:  # some quote a record or a file: one reason stays one line
        print("".join(c if c.isprintable() else c.encode("unicode_escape").decode() for c in reason))
    return 1


def start_line_problems(task, lines, attempts, mode, checkpoints):
    """C6 for one builder task of a finished run that starts by dependency. lines are its 'start' lines, in order."""
    problems = []
    if len(lines) < max(attempts, 1):
        problems.append(f"ledger.md: {task['id']} has {attempts} attempts and activity.md has {len(lines)} 'start' lines: "
                        "every builder dispatch goes through check_run.py --start")
    if not lines:
        return problems
    # Only the first start is judged: what was in flight when a hold began may finish.
    due = re.search(r" checkpoint due (\d{1,6}) uncovered$", lines[0])
    if due and int(due.group(1)) >= HELD_AFTER:
        problems.append(f"activity.md: {task['id']} started while a checkpoint was held")
    elif mode == "production" and task["depends"] and not due and not lines[0].endswith(" checkpoint failed"):
        named = re.search(r" checkpoint covered by (checkpoint-\d+)$", lines[0])
        record = checkpoints.get(named.group(1)) if named else None
        if not (record and green(record)):
            problems.append(f"evidence: {task['id']} started on work no passing checkpoint covers")
    return problems


def check_commits(run_dir, repo_dir, tasks):
    """Everything is committed, and each T<n>:/W<n>: commit of this run changes only files it owns."""
    # Only this run's commits count: an earlier run in the same project has its own T1.
    base = BASE_RE.search(read(run_dir / "decisions.md") or "")
    if base and not COMMIT_ID_RE.fullmatch(base.group(1)):
        return [f"{repo_dir}: cannot read git history"]
    try:
        log = git(repo_dir, "log", "--name-only", "--format=%x00%s", *([f"{base.group(1)}..HEAD"] if base else []))
        uncommitted = changed_files(repo_dir)
    except (OSError, subprocess.CalledProcessError):
        return [f"{repo_dir}: cannot read git history"]

    problems = [f"uncommitted change: {name}" for name in uncommitted]

    by_task = {t["id"]: set(t["files"]) for t in tasks}
    by_wave = {}
    for task in tasks:
        by_wave.setdefault(f"W{task['wave']}", set()).update(task["files"])

    marked = by_dependency(run_dir)
    for entry in log.split("\0")[1:]:
        lines = [l for l in entry.splitlines() if l.strip()]
        if not lines:
            continue
        subject, changed = lines[0], lines[1:]
        match = COMMIT_RE.match(subject)
        if not match:
            continue
        key = match.group(1)
        if marked and key.startswith("W"):
            problems.append(f"commit '{subject}': this run commits per task, as 'T<n>: <title>'")
            continue
        owned = by_task.get(key) if key.startswith("T") else by_wave.get(key)
        if owned is None:
            problems.append(f"commit '{subject}': {key} is not in plan.md")
            continue
        for name in changed:
            if name not in owned and not name.startswith(".swd/"):
                problems.append(f"commit '{subject}' changes {name}, which {key} does not own")
    return problems


def check_run(run_dir, repo_dir):
    """Problems in a finished run. Includes what check_plan reports; a sealed run is not held to the Outcome rules, which --plan and --seal enforce."""
    import run_evidence
    sealed = bool(SEAL_RE.search(read(run_dir / "decisions.md") or ""))
    problems = check_plan(run_dir, outcome=not sealed) + check_seal(run_dir)
    for name in ("requirement.md", "standards.md", "ledger.md", "decisions.md", "activity.md"):
        if read(run_dir / name) is None:
            problems.append(f"missing {name}")

    if not (run_dir / "dashboard.html").is_file():
        problems.append("missing dashboard.html: start it with swd-dashboard.py --watch --open <run>")

    tasks, _ = load_plan(run_dir)
    mode = run_mode(run_dir)

    rows, ledger_problems = parse_ledger(read(run_dir / "ledger.md") or "")
    problems += ledger_problems
    for task in tasks:
        row = rows.get(task["id"])
        if row is None:
            problems.append(f"ledger.md: no row for {task['id']}")
        elif row["status"] != "done":
            problems.append(f"ledger.md: {task['id']} is {row['status']}, not done")

    for task in tasks:
        if task["role"] not in BUILDERS:
            continue
        name = f"{task['id']}-{task['role']}.md"
        text = read(run_dir / "reports" / name)
        if text is None:
            problems.append(f"missing reports/{name}")
        else:
            found = sections(text)
            for heading in BUILDER_SECTIONS:
                if heading not in found:
                    problems.append(f"reports/{name}: missing section '{heading}'")
                elif heading in EVIDENCE_SECTIONS and found[heading].strip().lower() in PLACEHOLDERS | {""}:
                    problems.append(f"reports/{name}: section '{heading}' has no command output")

    # Reports the mode requires, then every checker report that exists: none may be a fail.
    # A prototype may still hold per-task reviews, for a risky task held to the production bar.
    # Quick mode has one checker: its final code review also runs the tests and the acceptance criteria.
    required = set() if mode == "quick" else {"final-qa-engineer.md"}
    if mode == "production":
        for task in tasks:
            if task["role"] in BUILDERS:
                required.add(f"{task['id']}-code-reviewer.md")
                if task["trust"] != "no":  # None, a run from before the line: today's rule
                    required.add(f"{task['id']}-security-reviewer.md")
        if len(tasks) > 1:  # with one task, its own reviews already covered the whole change
            required |= {"final-code-reviewer.md", "final-security-reviewer.md"}
        elif tasks and tasks[0]["trust"] == "no":  # ...unless it skipped its security review
            required.add("final-security-reviewer.md")
    else:
        required.add("final-code-reviewer.md")  # a prototype's only review
    present = set()
    for suffix in CHECKER_SUFFIXES:
        present |= {p.name for p in (run_dir / "reports").glob(f"*-{suffix}.md")}
    for name in sorted(required | present):
        problems += check_verdict(run_dir, name)

    # What swd-test.py recorded. The script writes these, so a failing run before a passing one is
    # proof the test came first, and a passing last run is proof the work passes now.
    marked = by_dependency(run_dir)  # such a run's records say what kind they are and whether files moved
    started, checkpoints = {}, {}
    if marked:
        for event, words in activity(run_dir):
            if event == "start" and words:
                started.setdefault(words[0], []).append(" ".join(words))
        checkpoints = {r["name"][:-len(".txt")]: r for r in run_evidence.records(run_dir, "checkpoint")}

    for task in tasks:
        if task["role"] not in BUILDERS:
            continue
        if marked:
            problems += start_line_problems(task, started.get(task["id"], []),
                                            rows.get(task["id"], {}).get("attempts", 0), mode, checkpoints)
            found = run_evidence.records(run_dir, task["id"])
            full = [r for r in found if r["kind"] == "full"]
            first = next((i for i, r in enumerate(found) if r["kind"] == "full" and green(r)), None)
            red_first = first is not None and any(r["exit"] not in (0, None) for r in found[:first])
            green_last = bool(full) and green(full[-1])
        else:
            codes = exits(run_dir, task["id"])
            red_first = 0 in codes and any(code not in (0, None) for code in codes[:codes.index(0)])
            green_last = codes[-1:] == [0]
        if not red_first:
            problems.append(f"evidence: {task['id']} has no failing run recorded before a passing one; "
                            "builders run their check with swd-test.py")
        elif not green_last:
            problems.append(f"evidence: {task['id']}'s last recorded run did not pass")

    def passes(label):
        if marked:
            return [green(r) for r in run_evidence.records(run_dir, label)]
        return [code == 0 for code in exits(run_dir, label)]

    suites = ["final"]
    if marked:
        if passes("checkpoint"):   # none is asked for by name; the 'start' rules say which work one had to cover
            suites.insert(0, "checkpoint")
    elif mode == "production":
        waves = sorted({t["wave"] for t in tasks if t["wave"] is not None})
        suites = [f"wave-{wave}" for wave in waves[:-1]] + suites   # the last wave is covered by final
    for label in suites:
        results = passes(label)
        if not results:
            problems.append(f"evidence: no {label} run of the test suite recorded; run swd-test.py <run> {label}")
        elif not results[-1]:
            problems.append(f"evidence: the last {label} run of the test suite did not pass")

    # Defects the run saw and left must be in the project's backlog, where the next run can find them.
    backlog = read(run_dir.parent.parent / "findings.md") or ""
    for finding in re.findall(r"^Finding: (.+?)\s*$", read(run_dir / "decisions.md") or "", re.M):
        if finding not in backlog:
            problems.append("a Finding is not in .swd/findings.md: run swd-findings.py <run>")
            break

    timeline = read(run_dir / "activity.md")
    if timeline is not None:
        events = []  # (event, detail)
        for number, line in enumerate(timeline.splitlines(), 1):
            if not line.strip():
                continue
            match = ACTIVITY_RE.match(line)
            if not match or match.group(1) not in EVENTS:
                problems.append(f"activity.md line {number}: expected '- HH:MM:SS <event> <detail>'")
                continue
            events.append((match.group(1), match.group(2) or ""))
        for task in tasks:
            if not any(e in ("dispatch", "start") and re.search(rf"\b{task['id']}\b", d) for e, d in events):
                problems.append(f"activity.md: no dispatch line for {task['id']}")
        if not events or events[-1][0] != "done":
            problems.append("activity.md: last line must be a 'done' event")

    return problems + check_commits(run_dir, repo_dir, tasks)


def check_finish(run_dir, project_dir):
    """After delivery: the worktree is gone and the recorded finish really happened."""
    problems = check_finish_choice(run_dir)
    if problems:
        return problems
    finish = decision(run_dir, "Finish")
    branch, base, work = (decision(run_dir, key) for key in ("Branch", "Base branch", "Worktree"))
    if not (branch and base):
        return ["decisions.md: needs 'Branch:' and 'Base branch:' lines"]
    if work and Path(work).exists():
        problems.append(f"worktree {work} is still there; remove it with git worktree remove")

    def ref(name):
        try:
            return git(project_dir, "rev-parse", "--verify", "--quiet", name).strip() or None
        except (OSError, subprocess.CalledProcessError):
            return None

    def contains(ancestor, descendant):
        try:
            git(project_dir, "merge-base", "--is-ancestor", ancestor, descendant)
            return True
        except (OSError, subprocess.CalledProcessError):
            return False

    try:
        has_remote = "origin" in git(project_dir, "remote").split()
    except (OSError, subprocess.CalledProcessError):
        return problems + [f"{project_dir}: cannot read git remotes"]
    branch_sha, base_sha = ref(f"refs/heads/{branch}"), ref(f"refs/heads/{base}")

    if finish == "merge-push":
        base_commit = BASE_RE.search(read(run_dir / "decisions.md") or "")
        if branch_sha and base_sha and contains(branch_sha, base_sha):
            problems.append(f"{branch} is merged; delete it with git branch -d")
        elif branch_sha or (base_commit and base_sha and base_sha.startswith(base_commit.group(1))):
            problems.append(f"{branch} is not merged into {base}")
        if has_remote and base_sha != ref(f"refs/remotes/origin/{base}"):
            problems.append(f"{base} is not pushed to origin")
    elif not branch_sha:
        problems.append(f"{branch} is gone; 'Finish: {finish}' keeps the branch")
    elif finish == "pr":
        if not has_remote:
            problems.append("'Finish: pr' needs a remote; without one, record 'Finish: branch'")
        elif ref(f"refs/remotes/origin/{branch}") != branch_sha:
            problems.append(f"{branch} is not pushed to origin")
    return problems


SLICE_SECTIONS = {"builder": ("Design", "Contracts", "Performance"), "review": ("Contracts", "Performance"),
                  "review:final": ("Outcome", "Contracts", "Performance"), "qa": ("Outcome",)}
HEADING_RE = re.compile(r"^(#{1,6}) ")


def slice_plan(text, sections_wanted, tasks_wanted):
    """The header, the wanted '## ' sections and the wanted tasks (None for every task), unchanged and in plan order.
    A section ends at the next heading of its level or higher, or at a task heading."""
    out, in_header, level = [], True, None   # level: of the section being printed, None when not printing
    for line in text.splitlines():
        heading = HEADING_RE.match(line)
        if line.startswith("## "):
            in_header = False
        if heading:
            task = TASK_RE.match(line)
            if level is not None and (task or len(heading.group(1)) <= level):
                level = None
            if task and (tasks_wanted is None or task.group(1) in tasks_wanted):
                level = 3
            elif line.startswith("## ") and line[3:].strip() in sections_wanted:
                level = 2
        if in_header or level is not None:
            out.append(line + "\n")
    return out


def total_memory():
    """Total physical memory in bytes, or None when it cannot be read."""
    try:
        if os.name == "nt":
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            status = Status()
            status.dwLength = ctypes.sizeof(Status)
            total = status.ullTotalPhys if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)) else 0
        else:
            total = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (ValueError, OSError, AttributeError):
        return None
    return total if total > 0 else None


def parallel_cap(environ):
    """(cap, reason, ignored): the most agents to work at once (None for no cap), why, and a bad SWD_PARALLEL value."""
    value = environ.get("SWD_PARALLEL", "")
    if re.fullmatch(r"[1-9][0-9]{0,5}", value):  # at most 999999, so int() never meets Python's digit limit
        return int(value), f"SWD_PARALLEL={value}", None
    if value == "none":
        return None, "SWD_PARALLEL=none", None
    ignored = value or None
    nbytes = total_memory()
    if nbytes is None:
        return None, "total memory could not be read", ignored
    gb = 2 ** 30
    return (1 if nbytes <= 8 * gb else 2 if nbytes <= 16 * gb else None), f"total memory {nbytes / gb:.1f} GB", ignored


def cap_main():
    """--cap: print `Cap: <n or none> (<reason>)`. A bad SWD_PARALLEL is named on standard error."""
    cap, reason, ignored = parallel_cap(os.environ)
    if ignored is not None:
        print(f"SWD_PARALLEL={ignored!r} ignored: use a whole number of 1 or more, or none", file=sys.stderr)
    print(f"Cap: {'none' if cap is None else cap} ({reason})")
    return 0


def codegraph_main(path):
    """--codegraph: print `Code graph: yes (<folder>)` or why not. Runs nothing, writes nothing."""
    path = path.resolve()
    project = path.parents[2] if path.parent.name in ("runs", "worktrees") and path.parent.parent.name == ".swd" else path
    folder = shlex.quote(project.as_posix())
    if not project.as_posix().isprintable():
        print("Code graph: none (the project folder's path holds a character that cannot be printed on one line)")
    elif not (project / ".codegraph").is_dir():
        print(f"Code graph: none (no .codegraph/ directory in {folder})")
    elif shutil.which("codegraph") is None:
        print("Code graph: none (codegraph is not on PATH)")
    else:
        print(f"Code graph: yes ({folder})")
    return 0


def slice_main(who, path):
    """--slice: print one role's part of plan.md. Errors go to standard error, one line, exit 1."""
    match = re.fullmatch(r"(builder|review):(T\d+)", who)
    kind = match.group(1) if match else who if who in ("review:final", "qa") else None
    if kind is None:
        print(f"--slice: '{who}' is not one of builder:T<n>, review:T<n>, review:final, qa", file=sys.stderr)
        return 1
    path = path.resolve()
    run_dir = path if path.parent.name == "runs" and path.parent.parent.name == ".swd" else latest_run(path)
    if run_dir is None or not run_dir.is_dir():
        print("no run folder found under .swd/runs/", file=sys.stderr)
        return 1
    text = read(run_dir / "plan.md")
    if text is None:
        print("missing plan.md", file=sys.stderr)
        return 1
    if match and not any(TASK_RE.match(l) and l.startswith(f"### {match.group(2)}:") for l in text.splitlines()):
        print(f"plan.md: no task {match.group(2)}", file=sys.stderr)
        return 1
    sys.stdout.writelines(slice_plan(text, SLICE_SECTIONS[kind], {match.group(2)} if match else None if kind == "review:final" else set()))
    return 0


CONTEXT_LIMIT = 16000  # bytes of the scout's context.md as stored
STANDARDS_ROLES = ("architect", "builder", "code-reviewer", "security-reviewer", "qa", "judge", "scout", "debugger")
_W = tuple(r for r in STANDARDS_ROLES if r not in ("scout", "debugger"))
_RC = ("architect", "builder", "code-reviewer", "security-reviewer", "qa")
_CHECKERS = ("code-reviewer", "security-reviewer", "qa")
STANDARDS_SECTIONS = {
    **{("standard", h): _W for h in ("Priority", "Builder process", "Testing", "Review", "Security", "Performance", "Docs", "Commits")},
    ("models", "Every agent"): STANDARDS_ROLES,
    ("models", "The principal: model and effort for each dispatch"): ("judge",),
    ("run-folder", "Who writes what"): STANDARDS_ROLES,
    ("run-folder", "Where to work"): _RC + ("scout", "debugger"),
    ("run-folder", "spec.md"): ("architect", "judge"),
    ("run-folder", "plan.md"): ("architect",) + _CHECKERS + ("judge",),
    ("run-folder", "context.md"): ("architect", "scout"),
    ("run-folder", "diagnosis.md"): ("debugger", "architect", "builder"),
    **{("run-folder", h): () for h in ("ledger.md", "activity.md", "decisions.md", "staffing.md", "Feedback reports and triage")},
    ("run-folder", "Builder reports"): ("builder",) + _CHECKERS,
    ("run-folder", "Checker reports"): _CHECKERS + ("judge",),
    ("run-folder", "Judge reports"): ("judge",),
    ("run-folder", "Commits"): _RC,
}
STANDARDS_DOCS = {"Engineering standard": "standard", "Model guidance": "models", "Run folder format": "run-folder"}


def split_standards(text):
    """standards.md as (doc, heading, lines) pieces in file order; fenced lines never start a heading."""
    parts, doc, fenced = [(None, None, [])], None, False
    for line in text.splitlines(keepends=True):
        if line.startswith("```"):
            fenced = not fenced
        elif not fenced and line.startswith("# "):
            doc = STANDARDS_DOCS.get(line[2:].split(":")[0].strip())
            parts.append((doc, None, []))
        elif not fenced and line.startswith("## "):
            parts.append((doc, line[3:].strip(), []))
        parts[-1][2].append(line)
    return [p for p in parts if p[2]]


def standards_for(text, role):
    """The sections `role` takes; a section the table does not know goes to every role."""
    parts = split_standards(text)
    takes = lambda doc, heading: doc is None or role in STANDARDS_SECTIONS.get((doc, heading), (role,))
    docs = {d for d, h, _ in parts if h is not None and takes(d, h)}
    return "".join("".join(lines) for d, h, lines in parts
                   if (d in docs if h is None and d is not None else takes(d, h)))


def standards_main(role, path):
    """--standards: print one role's part of standards.md. Errors go to standard error, one line, exit 1."""
    if role not in STANDARDS_ROLES:
        print(f"--standards: '{role}' is not one of {', '.join(STANDARDS_ROLES)}", file=sys.stderr)
        return 1
    path = path.resolve()
    run_dir = path if path.parent.name == "runs" and path.parent.parent.name == ".swd" else latest_run(path)
    if run_dir is None or not run_dir.is_dir():
        print("no run folder found under .swd/runs/", file=sys.stderr)
        return 1
    text = read(run_dir / "standards.md")
    if text is None:
        print("missing standards.md", file=sys.stderr)
        return 1
    sys.stdout.write(standards_for(text, role))
    return 0


def latest_run(repo_dir):
    runs = repo_dir / ".swd" / "runs"
    folders = sorted(p for p in runs.iterdir() if p.is_dir()) if runs.is_dir() else []
    return folders[-1] if folders else None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--plan", action="store_true", help="check spec.md, plan.md and the Conductor line only")
    parser.add_argument("--seal", action="store_true", help="check the plan, the Plan judged line, staffing.md and, off Fable 5.2, the Fable judge's line and, in a run /swd:queue started, the judge's own verdict that the plan holds, then record the checksums of the plan and staffing.md")
    parser.add_argument("--start", metavar="ID", help="say whether a task may start now and, if it may, write its 'start' line to activity.md; first record failed parts in decisions.md")
    parser.add_argument("--task", metavar="ID", help="check a returned task's changes before review and, in a run that starts by dependency, its recorded full Check")
    parser.add_argument("--finish", action="store_true", help="check the run was delivered and cleaned up")
    parser.add_argument("--slice", metavar="WHO", help="print one role's part of plan.md: builder:T<n>, review:T<n>, review:final or qa")
    parser.add_argument("--cap", action="store_true", help="print how many agents may work at once, from SWD_PARALLEL or total memory; needs no path")
    parser.add_argument("--codegraph", action="store_true", help="print whether the project has a code graph: a .codegraph/ directory in the project folder and a codegraph command on PATH")
    parser.add_argument("--standards", metavar="ROLE", help="print one role's part of standards.md: " + ", ".join(STANDARDS_ROLES))
    parser.add_argument("path", nargs="?", type=Path, help="a run folder, or a project folder")
    args = parser.parse_args(argv)
    if args.start is not None and (args.plan or args.seal or args.task is not None or args.finish or args.slice is not None
                                   or args.cap or args.codegraph or args.standards is not None):
        parser.error("--start takes no other mode")  # first: it writes to the run folder
    if args.standards is not None:
        if args.plan or args.seal or args.task is not None or args.finish or args.slice is not None or args.cap or args.codegraph:
            print("--standards takes no other mode", file=sys.stderr)  # not parser.error: one line, not two
            return 2
        if args.path is None:
            parser.error("the following arguments are required: path")
        return standards_main(args.standards, args.path)
    if args.cap:
        if args.plan or args.seal or args.task is not None or args.finish or args.slice is not None or args.codegraph:
            parser.error("--cap takes no other mode")
        return cap_main()  # first: reads no run folder
    if args.path is None:
        parser.error("the following arguments are required: path")
    if args.codegraph:
        if args.plan or args.seal or args.task is not None or args.finish or args.slice is not None:
            parser.error("--codegraph takes no other mode")
        return codegraph_main(args.path)
    if args.slice is not None:
        return slice_main(args.slice, args.path)  # before every other mode: reads only plan.md

    path = args.path.resolve()
    if path.parent.name == "runs" and path.parent.parent.name == ".swd":
        run_dir, project_dir = path, path.parents[2]
    else:
        run_dir, project_dir = latest_run(path), path
    if run_dir is None or not run_dir.is_dir():
        print("no run folder found under .swd/runs/")
        return 1
    # /swd:queue sets this to the model it started the run on; nothing in the run folder can change it.
    queue = os.environ.get("SWD_UNATTENDED", "")
    unattended = None if not queue else "Fable 5.2" if queue == "fable" else "opus"   # any other value fails closed
    if args.start is not None:
        return start_main(run_dir, args.start, unattended)  # it finds the worktree itself, under its lock and with no fallback
    repo_dir = work_dir(run_dir, project_dir)  # git checks look at the run's worktree, not the user's copy
    unsealed = []
    if unattended and not SEAL_RE.search(read(run_dir / "decisions.md") or ""):
        unsealed = ["decisions.md: this run was started by /swd:queue and has no 'Plan checksum:' line: its plan was "
                    "never sealed, so no builder may work on it, and the run stops as blocked"]
    if args.finish:
        problems = check_finish(run_dir, project_dir)
    elif args.seal:
        # A plan unchanged since its last seal (one sealed before 0.18.0, say) is not held to the trust line.
        seals = SEAL_RE.findall(read(run_dir / "decisions.md") or "")
        trust = [] if seals and seals[-1] == plan_checksum(run_dir, missing="") else trust_problems(load_plan(run_dir)[0])
        problems = (check_plan(run_dir) + schedule_problems(run_dir) + rule_problems(run_dir) + kind_problems(run_dir) + trust + check_conductor(run_dir) + check_finish_choice(run_dir)
                    + check_staffing(run_dir) + check_judge(run_dir, unattended=unattended))
        if not problems:
            print(f"sealed plan.md: {seal_plan(run_dir)}")
            print(f"sealed staffing.md: {file_checksum(run_dir / 'staffing.md')}")
    elif args.task:
        problems = unsealed + check_task(run_dir, repo_dir, args.task, unattended)
    elif args.plan:
        problems = (check_plan(run_dir) + schedule_problems(run_dir) + rule_problems(run_dir) + kind_problems(run_dir)
                    + trust_problems(load_plan(run_dir)[0]) + check_conductor(run_dir))
        for task in load_plan(run_dir)[0] if by_dependency(run_dir) else []:
            if len(task["files"]) > FILES_WARNING:
                print(f"warning: plan.md: {task['id']} lists {len(task['files'])} files; split it if it holds independent changes",
                      file=sys.stderr)
        size = (run_dir / "context.md").stat().st_size if (run_dir / "context.md").is_file() else 0
        if size > CONTEXT_LIMIT:
            problems.append(f"context.md: {size} bytes, over the limit of {CONTEXT_LIMIT}; send the scout back to shorten it")
    else:
        problems = unsealed + check_run(run_dir, repo_dir)
    for problem in problems:
        print(problem)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
