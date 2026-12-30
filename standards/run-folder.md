# Run folder format

Every run has a folder at `.swd/runs/<YYYY-MM-DD>-<short-name>/` in the
project being worked on. It is the team's shared memory. An agent knows only
what is in its brief and in this folder.

These formats are checked by `scripts/check_run.py`. Follow them exactly.
A finished run must also have every change committed, and every checker
report in `reports/` must say `Verdict: pass`.

## Who writes what

| File | Written by | Holds |
|---|---|---|
| `requirement.md` | Principal | The requirement verbatim, plus the user's answers to clarifying questions |
| `spec.md` | Principal | What will be built, acceptance criteria, assumptions, delivery mode and why |
| `standards.md` | Principal | The engineering bar for this run, the model guidance, then this document |
| `standards-judge.md` | Principal | The judge's part of `standards.md`, written with `check_run.py --standards judge` before a judge dispatch; the judge reads it in place of `standards.md` |
| `context.md` | Scout | Where in the project the requirement lands: files, line ranges, what changes with them. Read by the architect |
| `diagnosis.md` | Debugger | In a bug run: the reproduction, the root cause with file and line, the causes ruled out and the failing test. Read by the architect, the builder that fixes the root cause and its code reviewer |
| `plan.md` | Architect | Outcome, design, contracts, test command, task list and what each task depends on |
| `staffing.md` | Principal | The agent, model and effort for each task, for the reviews and for the final check |
| `ledger.md` | Principal only | One row per task: status, role, attempt count |
| `activity.md` | Principal only | A timeline of the run, one line per event |
| `start.lock` | `check_run.py --start` only | Nothing: it is the lock that lets one `--start` of the run work at a time. The first call makes it and it stays, so a refusal may leave an empty `start.lock` behind. Its being there means nothing: the system frees the lock when the call ends, after a crash too. Never delete it during a run: two calls could then both say yes |
| `decisions.md` | Principal; `check_run.py --start` adds the `Failed part:` lines, also when it refuses | Every ruling and assumption made after the gate, and the parts that failed review |
| `dashboard.html` | `swd-dashboard.py`, started by the principal | The live view of the run; never edited by hand |
| `reports/*.md` | The agent that did the work | One report per piece of work |
| `evidence/*.txt` | `swd-test.py` only | What each recorded test run printed and how it exited. Never written by hand |

An agent writes only its owned files and its own report.

Two files outlive runs and sit beside the `runs/` folder, in `.swd/`:

| File | Written by | Holds |
|---|---|---|
| `project.md` | Architect | The project notes: test, lint and build commands, layout, conventions. Your brief names its path on the `Project notes:` line. Read it before you start |
| `findings.md` | `swd-findings.py`, run by the principal | The backlog of defects the team has seen and not fixed |

## Where to work

The run's code lives in a worktree of its own, not in the user's working
copy. Your brief names it on the `Work in:` line, and you start in it: your
shell's working directory is already the worktree. Run `pwd` once to
confirm; if it prints anything else, stop and say so in your report.

Run commands plainly from there, without `cd`: one plain command per call,
with no shell variables, no `;` or `&&` chains, and no pipes where you can
avoid them. Plain commands are the least likely to be held for approval.
Read files with the Read tool, not with `cat`. With the file tools, use
paths under the worktree. File paths in `plan.md` and in reports are
relative to it. A design reference is the one exception to both: it is
read where it is, inside the user's project folder, and written as an
absolute path.

If a command is refused, that is usually about the form of that one command,
not about your access to the shell. Run it again as one plain command, or
split it into several. Report a permission problem as a blocker only when
one plain command, such as `pwd` or the task's check command on its own, is
refused too, and quote the exact command and the refusal in your report.

The run folder is somewhere else, at the path your brief gives on the
`Run folder:` line. Never change anything in the project outside the
worktree.

Files you need only for your own checking (sample inputs, captured output,
throwaway scripts) are not part of the project. Put them in `scratch/`
inside the run folder, never in the worktree and never in the user's
working copy.

Agents get their part of the standards from `check_run.py --standards`,
whose command their brief gives on its `Read the standards with:` line;
`standards.md` stays whole.

## spec.md

Must contain a mode line and an acceptance criteria section:

```markdown
# Spec: cart total

Mode: production

Why this mode: the repo is an existing library with users.

Kind: bug

Why this kind: the report says `total()` ignores the discount, which a command shows.

## What will be built
A `total()` function in `shop/cart.py`.

## Acceptance criteria
- `total([(100, 2)])` returns `200`.
- A 10% discount on 200 returns `180`.

## Assumptions
- Tax is applied after the discount.
```

The mode line is exactly `Mode: prototype` or `Mode: production`. `spec.md`
has exactly one line that starts `Kind:` at the left margin, and it is
exactly `Kind: bug` or `Kind: change`. `check_run.py --plan` and `--seal`
refuse a `spec.md` without it, with two or more, or with another value,
and, for `Kind: bug`, a missing, unreproduced or incomplete `diagnosis.md`.
The check of a finished run does not, so a run from before 0.19.0 still
checks clean; one sealed again gets the line first.

`spec.md` may have a `## Design references` section: the UI mockups the user
supplied, one per line as `` - `<absolute path>` ``. A design reference is an
HTML or image file (`.html`, `.htm`, `.png`, `.jpg`, `.jpeg`, `.gif`, `.webp`
or `.svg`) inside the user's project folder, written as an absolute path with
no `..` part. A path that is anything else, or that leaves the project
folder, is not a design reference: it is not recorded and not opened. The
section is optional, and nothing checks it: a run without it is planned and
checked as before. Known limit: agents check the path as written, and only
their instructions enforce the limit; no script or hook does. So a link
inside the project folder that points outside it, or a file with an allowed
extension that holds something else, is not caught. A file git does not track
can be a design reference, and whatever a builder reuses from it reaches the
commit. Inside means under the project folder: a folder whose name merely
starts with the project folder's name, such as `/home/me/shop-private` for
`/home/me/shop`, is outside it.

## context.md

The scout writes it before the architect, in a project that already has
code, at most 16000 bytes. `check_run.py --plan` reports a bigger one. One
entry per file, no approach and no tasks:

```markdown
# Context: cart total

## shop/cart.py
- Lines: 10-40, 88-95
- What: subtotal() and apply_discount(), where total() will go.
- Why: the spec adds total() to the cart.
- Changes with it: tests/test_cart.py, README.md
```

## diagnosis.md

The debugger writes it in a bug run, before anything is planned. It has
exactly one line that starts `Reproduced:` at the left margin,
`Reproduced: yes` or `Reproduced: no`, then four parts, each heading once:

```markdown
# Diagnosis: cart total

Reproduced: yes

## Reproduction
Command: `python3 -c "from shop.cart import total; print(total([(100, 2)], discount_percent=10))"`

    200.0

It should print 180.0.

## Root cause
`shop/cart.py:42`: `total()` never passes `discount_percent` to `apply_discount()`.

## Ruled out
- `apply_discount()` itself: `apply_discount(200, 10)` prints `180.0`.

## Failing test
Add to `tests/test_cart.py`:

    def test_total_applies_the_discount(self):
        self.assertEqual(total([(100, 2)], discount_percent=10), 180.0)

`python3 -m unittest tests.test_cart` fails with `AssertionError: 200.0 != 180.0`.
```

When the bug was not reproduced, `Reproduced: no` and `## Reproduction`
with every command tried and what it printed; no other part:

```markdown
# Diagnosis: cart total

Reproduced: no

## Reproduction
Tried `python3 -c "from shop.cart import total; print(total([(100, 2)], discount_percent=10))"`:

    180.0

Also tried 0 and 100 percent: both correct. The report's steps could not be made to fail.
```

`## Failing test` says where the test goes in the project, its text, the
command that runs it and how it fails now. Everything quoted, output and
the bug report's own words alike, is indented four spaces. The checker
does not know code fences, so a quoted line at the margin that starts
`## ` or `Reproduced:` counts, and a second `Reproduced:` line or part
heading is refused. A part is empty when the text under its heading is
empty or a placeholder such as `TBD`; a missing heading counts the same.
Files the debugger needs go under `scratch/`, never in the worktree.

`--plan` and `--seal` print, in this order, a line for: no `Kind:` line,
two or more, or another value; `missing diagnosis.md`; `Reproduced: no`
when it is the only such line (this line alone: stop and ask the user);
no valid `Reproduced:` line, or two or more `Reproduced:` lines whatever
they say; then, for each part in order, a part heading given twice or
more, or else the part missing or empty.

## plan.md

Must contain a test command line and at least one task:

```markdown
# Plan: cart total

Test command: `python3 -m unittest`
Schedule: by dependency
Focused command: `python3 -m unittest {tests}`

## Outcome
$ python3 -c "from shop.cart import total; print(total([(100, 2)], discount_percent=10))"
180.0

## Design
`total()` composes `subtotal()` and `apply_discount()`.

## Contracts
`total(items, discount_percent=0, tax_percent=0) -> float`, rounded to 2 decimals.

## Tasks

### T1: Add total() to cart
- Role: generalist-engineer
- Wave: 1
- Files: shop/cart.py, tests/test_cart.py
- Depends: none
- Check: `python3 -m unittest tests.test_cart`
- Outcome: `total([(100, 2)], discount_percent=10)` returns `180.0`
- Trust boundary: no
```

The `## Outcome` section is required. It shows the finished result as it
will really appear: the command and what it prints, the screen, or the text
of the file. It does not describe the result. A screen that has a design
reference is shown by naming its mockup file; the plan does not reproduce
its layout. Quoted text that contains headings or task fields is indented
four spaces, because the checker does not know code fences.

Builders, reviewers and QA get their part of the plan from
`check_run.py --slice`, whose command their brief gives on its
`Read the plan with:` line; `plan.md` stays whole, and an agent may open
it when its part lacks something.

`check_run.py --plan` and `--seal` require `## Outcome` and every
task's `- Outcome:`. The check of a finished run does not, for a run that
has a `Plan checksum:` line, so a run that was sealed before these existed
still checks clean; a run never sealed is held to them. When a sealed run's
plan is amended, the amendment adds them, because the plan is sealed again.

`check_run.py --plan` also requires the `- Trust boundary:` line on every
task and refuses a value that is neither. So does `--seal`, except on a plan
unchanged since the last `Plan checksum:` line in `decisions.md`, so a run
sealed before 0.18.0 is sealed again after a change to `staffing.md` alone.
`--task` and the check of a finished run do not require it, so a run from
before 0.18.0 still checks clean. When a sealed run's plan is amended, the
amendment adds the line to every task, done tasks included.

Rules for tasks:

- The heading is `### T<n>: <title>`. Ids are unique.
- All six fields are required, written exactly as `- Role:`, `- Wave:`,
  `- Files:`, `- Depends:`, `- Check:`, `- Outcome:`.
- `Role` is a builder: `generalist-engineer`, `backend-engineer`,
  `frontend-engineer`, `database-engineer`, `devops-engineer` or
  `docs-writer`.
- `Wave` is a number: one more than the highest wave among the tasks a task
  depends on, 1 with none. It shows how deep a task sits in the dependencies
  and holds nothing back. A task starts when the tasks it depends on are
  committed, no task being worked on shares a file with it, and the cap has
  room.
- `Files` is a comma-separated list of every file the task may create or
  change, tests included. In a run that starts by dependency two tasks may
  name the same file only when one depends on the other, directly or through
  others; that says which goes first. Prefer tasks that share none.
- `Depends` is `none` or a comma-separated list of task ids, each in an
  earlier wave. Nothing else orders tasks, so `Depends` names every task whose
  result this one needs, the files its tests read included. When setting up a
  test runner is `T1`, every other task depends on it.
- `Check` is the command that proves the task is done.
- `Outcome` is one line saying what observably exists or happens once the
  task is done.
- A `- Trust boundary:` line, besides the six fields, on every task in every
  mode: `- Trust boundary: no` or `- Trust boundary: yes (<what it touches>)`.
  A trust boundary is authentication, permissions, secrets, input that
  reaches a query or a shell, or payments. The value, stripped, is exactly
  `no`, or `yes` followed by text in parentheses; anything else (`No`,
  `yes`, `yes ()`, `maybe`) is refused. When a task has the line twice, the
  last counts.
- An optional `- Design reference:` line on a `frontend-engineer` or
  `generalist-engineer` task that builds a screen with a design reference:
  the mockup files from `spec.md`, as comma-separated absolute paths, the one
  exception to paths being relative to the worktree. The checker ignores the
  line, and `--slice builder:T<n>` prints it with the task.

**The header.** The header is the text above the first line that starts `## `,
and only it is read for the lines below. `--plan` and `--seal` report a
problem with them.

`Schedule: by dependency`, exactly once, makes the run start tasks by
dependency. `--seal` copies it to `decisions.md`, and that copy decides from
then on, so an amendment can neither drop nor add it. A run sealed before
0.23.0 keeps the rules it was sealed under, amended or not, and its plan never
gets a `Schedule:` line.

In such a run two tasks that share a file must be ordered, and a task with
more than 20 files gets a warning on standard error that changes no exit code
and does not send the plan back.

`Focused command:`, exactly once, is a command in backticks that holds
`{tests}` once, as a word of its own outside quotes, or `none (<why>)`. A task
may override it with a line of its own, `- Focused command:`, read like the
trust boundary line. `swd-test.py` puts the test paths, each quoted, in place
of `{tests}`.

**The timeout rule.** It is six lines, all or none, each a Python regular
expression in backticks, matched with `re.search` one line at a time; it
needs a focused command in the header:

    Focused command: `npx jest --runTestsByPath {tests}`
    Failed suite: `^FAIL (\S+)`
    Failed test: `^\s+● `
    Failed total: `^Tests:\s+(\d+) failed`
    Passed total: `^Tests:.*?(\d+) passed`
    Timed out: `^\s+thrown: "Exceeded timeout of \d+ ms for a (test|hook)`
    Other failure: `coverage threshold|worker process`

`Failed suite`, `Failed total` and `Passed total` have exactly one group.
When a plan should have the rule, and when not, is in the architect's
instructions.

## ledger.md

```markdown
| Task | Role | Status | Attempts |
|---|---|---|---|
| T1 | generalist-engineer | done | 1 |
| T2 | backend-engineer | in-review | 2 |
```

Status is one of `todo`, `in-progress`, `in-review`, `done`, `blocked`.
`Attempts` counts dispatches of the task, starting at 1 for the first. Change
the row to `in-progress` and add 1 to `Attempts` right after `--start` says
yes, not before. A dispatch that then did not happen is logged as `return`.

## activity.md

One line per event, oldest first:

```markdown
- 10:00:00 start T1 generalist-engineer attempt 1, checkpoint not due
- 10:04:12 return T1 report written
- 10:04:30 dispatch T1 code-reviewer
- 10:06:02 verdict T1 code-reviewer pass
- 10:06:10 commit T1
- 10:09:40 done all tasks complete
```

The form is `- <HH:MM:SS> <event> <detail>`. Events: `dispatch`, `return`,
`verdict`, `commit`, `fix`, `replan`, `ruling`, `wave-done`, `start`,
`checkpoint`, `resume`, `blocked`, `done`. `wave-done` is for a run sealed
before 0.23.0. Every task has at least one `dispatch` or `start` line naming
its id. Give each line one task id and write an agent's name bare, with no
punctuation attached: the cap counts from these lines. A `resume` line empties
the count. The last line of a finished run is a `done` event.

**Starting a builder.** `check_run.py --start T<n> <run>` runs before every
builder dispatch, fixes and resumed tasks included: dispatch only when it says
yes. Run it one call at a time, never two in one message: it reads, then
writes. It holds a lock on `start.lock` in the run folder from its first read
to its write. A second call meanwhile does not wait: it is refused. Allowed, it
prints `<T> may start`, appends the line below and exits 0:

    - HH:MM:SS start <T> <role> attempt <n>, checkpoint <state>

`<state>` is `failed`; else `due, <n> uncovered`; else, for a task with
dependencies in a production run, `covered by checkpoint-<NNN>`; else
`not due`. In a run sealed before 0.23.0 the line has no `, checkpoint <state>`
part. It writes the `start` line, so nobody logs one by hand, and `swd-log.py`
refuses it with `'start' is written only by check_run.py --start`.

Refused, it prints why, one reason per line with any character that cannot be
printed shown escaped, appends nothing to `activity.md` and exits 1. It checks
in stages, and a stage that refuses is the last one run. The first stage prints
the first of these that holds:

    another check_run.py --start of this run is working: run this one again once it has answered
    start.lock: cannot be locked: <error>
    <T> is not in plan.md
    the plan is not sealed: no 'Plan checksum:' line in decisions.md

The second line is for a `start.lock` that is a link (remove it) or a folder,
that cannot be opened, or that is on a file system with no locks: `--start`
never goes on without the lock. In place of the last line it can print the
seal's own lines for a plan or staffing changed since it was sealed. The second
stage prints what is wrong in the run's own files, and `--start` refuses until
it is put right:

    missing ledger.md
    ledger.md line <n>: expected '| <task id> | <role> | <status> | <attempts> |' with a task of plan.md, the header or the separator
    ledger.md line <n>: unknown status '<s>'
    ledger.md line <n>: Attempts must be a number, got '<a>'
    ledger.md line <n>: expected 4 columns, got <m>
    ledger.md: <T> has <n> rows
    ledger.md: no row for <T>
    activity.md: cannot be read
    activity.md line <n>: holds a carriage return or another hidden line separator
    activity.md line <n>: expected '- HH:MM:SS <event> <detail>'
    spec.md: needs a line 'Mode: quick', 'Mode: prototype' or 'Mode: production'
    spec.md: needs exactly one line 'Mode: quick', 'Mode: prototype' or 'Mode: production', found <n>
    decisions.md: has 'Worktree:' lines that differ: <a>, <b>
    decisions.md: has 'Base commit:' lines that differ: <a>, <b>
    decisions.md: has 'Branch:' lines that differ: <a>, <b>
    decisions.md: needs a line 'Worktree: ...'
    decisions.md: needs a line 'Branch: ...'
    decisions.md: the worktree <path> is not there

`missing ledger.md` and the `needs a line 'Mode: ...'` refusal are also printed
when the file is there but cannot be read.

`--start` reads `ledger.md` strictly: every line that is not blank must be the
header, the separator or a row of four cells, with its opening and closing `|`,
whose id is a task of `plan.md`, one row per task. A note there, or a row for a
task the plan no longer has, refuses. The `4 columns` line is only for a row
whose last cells are empty and unspaced, such as
`|T2|backend-engineer|in-review||`. `no row for <T>` is printed only when
nothing else is wrong in `ledger.md`, and can name any task of the plan.

In `decisions.md` it compares all lines of each of the keys `Worktree`,
`Base commit` and `Branch`, whatever the white space before the key and around
the colon; a line with no value differs from one with a value. A line with
anything else before the key, such as `- Worktree: ...`, is not compared. Write
each with exactly one space after the colon: any other spacing can refuse.
`the worktree <path> is not there` is printed only when none of the five lines
above it is.

The two `activity.md line <n>` refusals are only for a run that starts by
dependency. The first of them also refuses a file saved with Windows line
endings (CRLF). The second is for a line, not blank, that does not have the
form, whose event is unknown, or that is a `dispatch` naming nothing or a
`start` not as `--start` writes it. The third stage is git, one of these three
lines:

    decisions.md: the worktree <path> is not the top of a git work tree on the branch <branch>
    <worktree>: cannot read git history
    <worktree>: cannot read git status

The first is for a `Worktree:` that is a relative path or a folder that git
does not name as the top of a work tree, such as a plain folder inside a
project, and for a worktree where the run's `Branch:` is not checked out. The
second also stands for a `Base commit:` that is missing, is not a commit id or
has more text after it, a folder in no repository or with no commit yet, a
checked-out branch git cannot name, and a commit subject that is not UTF-8; the
third also for a file name that is not UTF-8. The last stage prints every
reason that holds:

    <T> is still being worked on: <agent>, <agent>
    <T> depends on <D>, which is not committed: <why>
    <T> shares <file> with <O>, which is <status>
    <T> shares <file> with <O>, which is being built
    <T> shares <file> with <O>, which has uncommitted changes
    the cap is <n> and <m> agents are working: <label> <agent>, ...
    a checkpoint is due and nothing is being edited: run swd-test.py <run> checkpoint first
    a checkpoint is due and <n> task commits have none: start nothing new until it has run
    <W>'s Check waits to run again without the uncommitted changes of <O>: start nothing new until it has

`<why>` is `its ledger row is <status>`, `no '<D>:' commit since the base`,
`uncommitted changes in <file>`, `it is being built` or `it is not in plan.md`.
The last three reasons hold first starts only, never a fix or a resumed task.
This stage's reasons about failed parts and design decisions are under
`## decisions.md`. With no reason left, a `start` line that cannot be written
still refuses, with `activity.md: cannot be written: <error>`. In a run sealed
before 0.23.0 `--start` answers by waves, with these in place of the dependency
line:

    <T> is in wave <w>, and <O> of wave <v> is not committed: <why>
    <T> is in wave <w>, and the last wave-<v> run of the test suite did not pass
    <T> is in wave <w>, and there is no wave-<v> run

When a task there has no wave number,
`plan.md: every task needs a wave number` stands in place of the three.

**Checkpoints.** A production run that starts by dependency runs the plan's
`Test command:` with `swd-test.py <run> checkpoint` between tasks. One is due
when a task not yet committed has all its dependencies committed and at least
one of them is not covered by a passing checkpoint, or when the last one failed
and a commit has landed since. A due checkpoint does not by itself stop a
start. It holds first starts once it could have run (nothing is being edited)
or once 3 task commits are uncovered; fixes and resumed tasks are never held.
While no commit has landed after a failed one its state is `failed`, not due,
and it holds nothing by script, but only its fix may start. Once that fix is
committed the checkpoint is due, and is run again. A failed checkpoint or final
run is never simply run again. The final run stays in every mode.

**What `swd-test.py` refuses.** A refusal exits 2, prints one line per cause
on standard error and records nothing:

    this run goes by waves: use wave-<n>
    this run goes by dependency: use checkpoint
    <label> runs only when nothing is being edited: <file> has uncommitted changes (T2), T4 is being built
    the plan has no Focused command for <T>: run the full Check
    not a test path: '<path>': only letters, digits and . _ - + @ / ( ) [ ] may be used; run the full Check instead
    not a test path: '<path>': give a path inside the worktree that does not start with '-'
    not a test path: '<path>': no such file or folder in the worktree
    the plan is not sealed: no 'Plan checksum:' line in decisions.md
    plan.md: changed while this run was waiting to start: run it again
    cannot read the files of <work>: <error>

A run that starts by dependency also refuses a plan or staffing changed since
the seal, with the seal's own lines, so seal again right after a change to
`staffing.md`. `checkpoint` and `final` are the two labels refused while
anything is being edited.

**Parallel Checks.** A Check runs in parallel by default, and a few fragile
suites are no reason to make it serial: give the timeout rule instead. The
focused template must take its paths literally. Jest reads bare arguments as
patterns, so it needs `--runTestsByPath`; check the runner's own help. The
template must run exactly the paths it is given and every test in them: no name
filter, and no option that skips tests, retries them or ignores failures.
Anchor `Timed out:` to the runner's own wording: a loose pattern marks a real
failure as a timeout. `Passed total:` must match only the runner's own total of
passed tests. Give no timeout rule for a command that can fail for anything but
a test, such as a coverage threshold or a lint step in the same script, or for
a runner that stops at its first failure (`--bail`, `-x`, a fail-fast script),
whose unrun suites a pass would cover. With no rule a failure is a failure.
Beside a timeout rule a focused template, the header's or a task's own, is held
to a list of characters, so it cannot chain steps or invert an exit code.

**What `--plan` and `--seal` print** about a plan's header and tasks, those for
a task's own template naming it (`T1`); the `warning:` line comes from `--plan`
alone:

    plan.md: needs exactly one line 'Schedule: by dependency' above its first '## ' heading
    plan.md: this run was sealed under the wave rules and keeps them; remove the 'Schedule:' line
    plan.md: T2 and T5 both own a.py and neither depends on the other; say in Depends which goes first
    warning: plan.md: T3 lists 59 files; split it if it holds independent changes
    plan.md: needs exactly one line 'Focused command: `<command with {tests}>`' or 'Focused command: none (<why>)' above its first '## ' heading
    plan.md: 'Focused command:' must hold {tests} once, as a word of its own outside quotes
    plan.md: T1 'Focused command:' must be a command with {tests} in backticks, or 'none (<why>)'
    plan.md: the timeout rule needs all of 'Failed suite:', 'Failed test:', 'Failed total:', 'Passed total:', 'Timed out:' and 'Other failure:', once each, and a Focused command
    plan.md: '<name>:' is not a pattern with <0 or 1> group: <pattern>
    plan.md: 'Timed out:' must not match the empty string: <pattern>
    plan.md: 'Focused command:' may hold only letters, digits, spaces and . _ - + @ / = : , besides {tests}, and must not start with '-', when the plan has a timeout rule

**Running tests.** A builder writes the failing and passing runs as focused
runs, with the command on its brief's `Run focused tests with:` line, given
only the tests for what is being changed. Then it runs the full Check once,
with `Run tests with:`, before returning, and again after any later edit. With
no focused line, or a refused path, it uses the full Check. In quick mode the
project's test command still runs too, as the plan's `Test command:` line
writes it. The forms are:

    swd-test.py <run> <T>                              the task's full Check
    swd-test.py <run> <T> --focused <path> [<path>...]  the focused template
    swd-test.py <run> checkpoint                        the Test command, in a run that starts by dependency
    swd-test.py <run> wave-<n>                          the Test command, in an older run
    swd-test.py <run> final                             the Test command

**Timeout reruns.** The script alone decides, and only when the first exit code
is from 1 to 123, the output shows no other failure, the runner's total of
failed tests equals the timeouts found, and every failure has the timeout text
on its `Failed test` line or the first non-blank line after it. Each timed-out
suite then runs once, alone, with the header's template, and passes when it
exits 0 with 1 or more tests passed. All pass: the final exit is 0. Anything
else leaves the first exit standing.

**What `--task` asks** of a run that starts by dependency, each line starting
`evidence: `:

    evidence: <T> has no full Check recorded; run swd-test.py <run> <T>
    evidence: <T>'s last full Check did not pass (evidence/<name>)
    evidence: <T>'s last full Check did not run the plan's '- Check:' (evidence/<name>); run swd-test.py <run> <T>
    evidence: <T>'s files changed since its last full Check (evidence/<name>)
    evidence: <T>'s files cannot be read: <error>
    evidence: <T> failed (evidence/<F>) and then passed on the same files (evidence/<P>): running again does not clear a failure

The second ends `; it ran beside uncommitted changes of <ids> (<files>): run it again before any fix, once they are gone`
when the run had other edits. The third is printed whether that record passed
or not, and when it has no `Command:` line. Only `--task` compares the
command: `--start` and the finished-run check do not. The last ends
`; run it again once <files> are committed` when it still ran beside them.

**A pass on files that once failed** counts only with a cause on record: the
other edits it ran beside are gone, a real commit (one that changes a file) of
another task that already had one landed since, or, in an attended run only,
the user's `Rerun allowed:` line. This holds for every earlier failing full
Check on the same `Files:`, however far back.

**A Check that failed beside other edits.** The builder looks for a cause in
its own files first, says what it saw under `## Concerns`, and returns. The
principal runs the full Check again, with no fix, once those changes are
committed; `--start` holds new tasks until then. A second failure without them
is a real failure and goes to the Fix loop. A failure nothing in the files
explains, such as a service that was down, is a blocker: ask the user. An
unattended run stops as blocked.

**What the finished-run check asks** of such a run besides: a failing run
recorded before each builder task's first passing full Check, its last full
Check passing, a passing `final`, and:

    ledger.md: <T> has <a> attempts and activity.md has <s> 'start' lines: every builder dispatch goes through check_run.py --start
    activity.md: <T> started while a checkpoint was held
    evidence: <T> started on work no passing checkpoint covers
    evidence: the last checkpoint run of the test suite did not pass

## decisions.md

It starts with five lines the principal writes in preflight:
`Base commit: <sha>`, `Base branch: <name>`, `Branch: swd/<short-name>`,
`Worktree: <path>` and `Conductor: Fable 5.2`, `Conductor: Opus 5.6` or
`Conductor: Opus 5.5`, the model the principal conducts on. Whenever the
last `Conductor:` line does not name the model the principal is on, it
appends a new one. `check_run.py --plan` and `--seal` read only the last,
and report a run without one:

    decisions.md: needs a line 'Conductor: Fable 5.2', 'Conductor: Opus 5.6' or 'Conductor: Opus 5.5'; the principal records the model it conducts on

The check of a finished run does not ask for it, so a run from before
0.10.0, which has none, still checks clean. Preflight housekeeping adds `Housekeeping: removed <n>,
kept <m>`. At the gate it gains `Finish: merge-push`, `Finish: pr`
or `Finish: branch`. Below those, a list: each entry says what was decided,
why, and what it costs if wrong.

The principal also records the cap, the most agents it has working at the
same time, as the line `check_run.py --cap` prints, copied as it is:

    Cap: 2 (total memory 16.0 GB)

It writes it in preflight after the five opening lines, and again on
resume, and `/swd:follow` writes it below any `Conductor:` line it must
append first. The last `Cap:` line is the cap. The cap comes from total
memory unless `SWD_PARALLEL`, a whole number from 1 to 999999 or `none`,
overrides it. Any other value, a longer number included, is ignored with
one line on standard error. No check reads it, so a run from before 0.14.0, which has
none, still checks clean.

The principal also records whether the project has a code graph, as the
line `check_run.py --codegraph <run>` prints, copied as it is:

    Code graph: yes (/Users/you/shop)

It writes it in preflight after the `Cap:` line, and again on resume. The
other forms are `Code graph: none (no .codegraph/ directory in <folder>)`,
`Code graph: none (codegraph is not on PATH)` and
`Code graph: none (the project folder's path holds a character that cannot be printed on one line)`.
The last `Code graph:` line decides. When it says yes, the briefs to the
architect, the builders and the two reviewers carry
`Explore code with: codegraph explore -p <folder> "<symbol names or question>"`.
No check reads it, so a run from before 0.16.0, which has none, still
checks clean.

When there is a cap, `swd-test.py` also takes a lock on `.swd/test.lock` in
the project before it runs a test command and keeps it until the evidence is
written, any timeout reruns included, so only one test suite runs at a time
for the project. A run that has to wait prints
`waiting for another test run of this project to end`. The lock file is
never deleted and is not part of any task's changes.

If `.swd/test.lock` is a link or not a regular file, `swd-test.py`
refuses it: it prints
`cannot use .swd/test.lock as the test lock: it is a link, not a regular file, or cannot be opened; remove it and run again`
on standard error, runs no test command, records no evidence and exits 2.
Remove the file and run again. On a file system that cannot lock, the test
runs without the lock, records its evidence as usual, and prints
`could not lock .swd/test.lock on this file system; running this test without the lock`
on standard error.

`--seal` on a run that starts by dependency also appends
`Schedule sealed: by dependency` after the checksum lines. It counts only as
part of a seal block: on the line straight after a `Plan checksum:` line, or
after the `Staffing checksum:` line that follows one. Every quoted line in
`decisions.md` starts with `> `, whatever it begins with, and the first line
added after a seal is never quoted text. Indenting is not enough: `--start` also
compares an indented `Worktree:`, `Base commit:` or `Branch:` line, and refuses
when its value differs from the run's own.

**Failed parts and design decisions.** All of this holds only in a run that
starts by dependency. In an older run `--start` records no failed part and asks
for no design decision, and the build playbook's **Three fixes, then re-plan.**
holds for every failure.

A report with `Verdict: fail` names the part of each finding that fails it
(**Parts**, under `## Checker reports`). In its last stage `--start <T>` reads
the code and security reviews of `<T>` and the two final ones, and for each
`Part:` line of a failing report it has not recorded yet adds a line, whether
or not the task may then start:

    Failed part: T2 P1, attempt 1, reports/T2-code-reviewer.md, 1a2b3c4d5e6f: save and upload can overlap

Only `--start` writes these lines: nobody adds, changes or deletes one, except
to complete a line cut short, as said below. `attempt` is the number of `start`
lines the task has when `--start` first reads the report. A refusal in an
earlier stage records nothing. When anything in a report is refused, no line of
that report is recorded. A record cut short, by a full disk or a killed call, is
completed by the next call that reads the same report. The 12 digits are the
start of a SHA-256 over the report's time stamp and its bytes, so a report still
there from an earlier round is not recorded twice. One whose time stamp changes
counts as written again, even with the same words: never copy or touch a report.
The reviewer's words are kept on one line, without unprintable characters and
cut to 120 characters; a `new:` part whose words are then those of an earlier
part of that task is that part.

After the second failed review on one part, no fix goes out until the design
decision is recorded, as `Design decision: <T> <P>: <text>` below the second
attempt's line. On Fable 5.2 the principal decides. Otherwise the judge does,
in every run, unattended included, so the judge now has four points, not
three; the principal decides itself only when the judge cannot be reached. The
order is: `--start`, which records the second `Failed part:` line and refuses;
the judge; the `Judge ruling:` and `Design decision:` lines; `--start` again.
The decision says which design, what to take out and what test proves it, and
goes in the fix's brief. When it changes the plan's contracts or files, the
architect amends the plan. If the same part fails again after it, the next
step is the root-cause re-plan at once, whatever `Attempts` says. Whichever
comes first, that or `Attempts` 4, causes the one re-plan; then the build
playbook's **If the re-planned work also fails** holds. Its **Three fixes, then
re-plan.** still holds for all other failures.

How `--start` counts and judges these:

- Attempts count, not reports, and a report counts for the attempt current when
  `--start` first reads it: two reviews read before the task's next `start` line
  are one failure, one read after it is a new one. So no fix goes out until
  every reviewer of the round has returned, in every round and not only the
  final one.
- A decision below the second failure counts when judged by the last
  `Conductor:` line above it. One that needs the judge and stands above the
  judge's line does not count: write it again below that line.
- An empty or placeholder value, such as `none` or `TBD`, does not count in a
  `Design decision:`, `Judge ruling:` or `Judge unreachable:` line.
- In a run `/swd:queue` started the queue's own model counts, not the
  `Conductor:` line, and `<model>` reads `a model other than Fable 5.2`.
- A part that failed twice holds its task only until its design decision counts.
  What follows the decision (the re-plan at once if the same part fails again;
  that or `Attempts` 4 causing the one re-plan) is the build playbook's rule,
  and no script checks it.

It refuses what it cannot read for certain, because a failed part could be lost
there:

    decisions.md line <n>: expected 'Failed part: ...' as check_run.py --start writes it
    decisions.md: cannot be written: <error>
    reports/<name>: cannot be read
    reports/<name>: needs exactly one Verdict line, found <n>
    reports/<name> line <n>: expected 'Part: <task id>, new: <what is wrong>' or 'Part: <task id>, P<n>' at the left margin, with a task of plan.md; send it back to its reviewer
    reports/<name>: Verdict: fail with no 'Part: <T>, ...' line; send it back to its reviewer to add one
    reports/<name>: Verdict: fail with no 'Part: T<n>, ...' line; send it back to its reviewer to add one
    reports/<name>: 'Part: <T>, P9': <T> has no such part; send it back to its reviewer

The first line is for a `Failed part:` line at the left margin that no longer
has the form `--start` writes: put it back as it was. While it is printed
nothing is recorded. `--start` checks only the form: a changed line, or a quote
at the left margin, that keeps the form is not noticed and counts as a record.
So never change one, and put `> ` before a quote.

**A `Failed part:` line cut short** is completed, never removed: removing it can
free a task that needs a design decision. Run `--start` for the task whose call
was cut: it finishes the line while the report is unchanged. If that call prints
the first line too, the principal completes the line by hand. Keep the task,
part and attempt it shows. They can be told only when the comma after the
attempt is there, because `P1` may be the start of `P12`; when they cannot, stop
and ask the user, and an unattended run stops as blocked. Fill in the rest: the
report's name, any digits from 0 to 9 and a to f for those lost of the 12, and
the words of the part's earlier line or, with none, of its reviewer. End the
line, and say in a ruling below it that it was completed by hand. Cut inside a
character such as `é`, `decisions.md` cannot be read and `--start` prints
`the plan is not sealed: no 'Plan checksum:' line in decisions.md`: remove only
the broken bytes at its end, not the line and with no line end after it, and go
on as above.

The verdict line is asked of every review `--start` reads, a passing one too,
and counted after every kind of line break, a hidden one included; `found 0`
also stands for a single line that is not exactly `Verdict: pass` or
`Verdict: fail`. The line with `T<n>` as it stands is for a final report, which
may name any task. What is wrong in a final report refuses every task's start
until it is put right.

The reasons about the design decision itself:

    <T> <P> (<name>) failed review after attempts <a> and <b>: record 'Design decision: <T> <P>: <the design>' in decisions.md before the next fix
    <T> <P>: the conductor is on <model>, so its design decision needs the Fable judge first: a 'Judge ruling: ...' line, or 'Judge unreachable: ...', above it

**Other lines the rules read.** `Rerun allowed: T3-004, <their words>` clears
one failed run (see `## activity.md`); it is written only on the user's word,
when something like a service being down failed it, and a run `/swd:queue`
started ignores it.

Set a task's changes aside in two cases only: every task with uncommitted
changes has returned and each waits for another to commit, or a fix cannot
start because the task holding a shared file waits for that fix. Never do it
while a builder is working on the files. The lowest task number (in the second
case the fix) goes first and each other one is set aside: set its row to
`todo`, then

    git -C <work> stash push -u -m "swd <run name> T3" -- <T3's changed files>
    git -C <work> stash list --format="%H %gs"

and write `Set aside: T3 <sha>`. From then on find the stash by that id, never
by its message alone. When the first task has passed, been reviewed and been
committed, run `git -C <work> stash apply <sha>`, add `Restored: T3 <sha>`, set
the row back to `in-progress` and run its Check again. This is no new dispatch,
so `Attempts` stays as it is. Never `stash pop`: the stash is shared with the
user's copy. A conflict goes to that task's builder. When the task is committed,
drop the entry whose line in `git -C <work> stash list --format="%gd %H"` has
that id.

Before the seal the principal adds one line, `Plan judged: <one sentence>`,
saying the plan was judged against the spec.
Each time the plan is amended and sealed again, the principal adds a
new `Plan judged:` line below the last `Plan checksum:` line;
`check_run.py --seal` refuses to seal without it. A change to `staffing.md`
alone is sealed again without a new `Plan judged:` line.

A principal that is not on Fable 5.2 asks the Fable judge first (the build
playbook's **The Fable judge.**) and records what came back in these lines:

    Judge plan: <the verdict sentence> (reports/judge-<n>.md)
    Judge ruling: <the verdict sentence> (reports/judge-<n>.md)
    Judge overruled: reports/judge-<n>.md, because <why>
    Judge unreachable: <what the dispatch returned, in one line>

While the last `Conductor:` line names a model other than Fable 5.2,
`check_run.py --seal` refuses a plan with neither a `Judge plan:` nor a
`Judge unreachable:` line below the last `Plan checksum:` line, a value that
is empty or a placeholder not counting:

    decisions.md: the conductor is on Opus 5.6, so the plan needs the Fable judge: a 'Judge plan: ...' line, or 'Judge unreachable: ...', below the last 'Plan checksum:' line

The line names the model the last `Conductor:` line gives.

As with `Plan judged:`, a seal after a change to `staffing.md` alone needs
no new judge line.

In a run `/swd:queue` started on a model other than Fable 5.2, which
nobody attends, the seal takes the model from the queue, not from the
`Conductor:` line, and a `Judge unreachable:` line does not count: of
the `Judge plan:` and `Judge unreachable:` lines below the last
`Plan checksum:` line, the last must be a `Judge plan:` line whose
verdict is that the plan holds. Otherwise `check_run.py --seal`
refuses, and the run stops as blocked, or, for a verdict that the plan
does not hold, the plan goes back to the architect:

    decisions.md: this run was started by /swd:queue on a model other than Fable 5.2, so the plan needs the Fable judge's verdict: the last 'Judge plan:' or 'Judge unreachable:' line below the last 'Plan checksum:' line must be 'Judge plan: ...'; 'Judge unreachable:' is not enough, and the run stops as blocked
    decisions.md: this run was started by /swd:queue on a model other than Fable 5.2, so the plan needs the Fable judge's verdict that it holds: the last 'Judge plan:' line below the last 'Plan checksum:' line does not say 'the plan holds', and the conductor of such a run does not overrule it; the plan goes back to the architect

A run started any other way seals as above. In a run `/swd:queue`
started, `check_run.py --task` and the check of a finished run also
report a run whose `decisions.md` has no `Plan checksum:` line, and
no builder is dispatched for a plan the seal has not accepted:

    decisions.md: this run was started by /swd:queue and has no 'Plan checksum:' line: its plan was never sealed, so no builder may work on it, and the run stops as blocked

`check_run.py --seal` adds lines of the form `Plan checksum: <sha256>` and,
from 0.8.1, `Staffing checksum: <sha256>`. The last of each must match
`plan.md` and `staffing.md`; nobody writes these by hand. A run with no
`Staffing checksum:` line was sealed by an earlier version, and its
`staffing.md` is not compared.

## staffing.md

The principal writes it before the seal. A row per plan task is required;
the `plan`, `review` and `final` rows are written in the modes that have
those dispatches. The `review` row is for the code reviewer and the
security reviewer wherever the mode dispatches them, for one task or for
the whole change; the `final` row is for final QA. A prototype's `review`
row is its one review at the end. A quick run has no `plan` or `review`
row, and its `final` row names `code-reviewer`. The seal requires the
`final` row in every mode and the `review` row in production and prototype
mode.

```markdown
# Staffing

| For | Agent | Model | Effort | Why |
|---|---|---|---|---|
| plan | architect | opus | medium | Design in an existing codebase |
| T1 | generalist-engineer | sonnet | medium | Multistep change to the checker and its tests |
| T2 | docs-writer | sonnet | low | Well-specified wording change |
| review | code-reviewer, security-reviewer | opus | medium | Review needs judgement across the whole change |
| final | qa-engineer | opus | low | Runs commands and compares output |
```

`For` is a task id, or `plan`, `review` or `final`. `Agent` is the bare role
name as in the ledger, with no `swd:` prefix; agents sharing a row are
comma-separated. A task's `Agent` is the `Role` its plan names. `Model` is
`haiku`, `sonnet`, `opus` or `fable`; `Effort` is `low`, `medium`, `high` or
`xhigh`. When a task is moved up after a failed check, its row is changed and
the ruling goes in `decisions.md`, and the run is sealed again.

Every line of this file that contains `|` is read as a row, with or
without a leading `|`. Only the header (its first four cells are `For`,
`Agent`, `Model`, `Effort`) and a separator whose cells hold nothing but
dashes and colons are skipped. `check_run.py --seal` refuses a row that
does not have five cells, and a row whose `For` cell is not a task id of
the plan, `plan`, `review` or `final`, an empty cell included. So a note
in this file must not contain `|`, and neither may a `Why` cell.

The model on a `review` or `final` row may not rank below the model on
any task's row (`haiku` < `sonnet` < `opus` < `fable`); a row naming
two agents is compared once, by its one `Model` cell. Effort is not
compared. `check_run.py --seal` refuses a table that breaks this.

The seal covers this file. After it, a changed row is reported by
`check_run.py --task` and by the check of a finished run until the
principal seals again.

## Builder reports

File: `reports/T<n>-<role>.md`, for example `reports/T1-generalist-engineer.md`.
All six headings are required. The two test sections must contain the real
command and its real output. `## Files changed` lists every file the task
created, changed or deleted, one per line, by its path from the project
root: the principal compares it with what actually changed.

```markdown
## Summary
Added total() and fixed apply_discount().

## Files changed
- shop/cart.py
- tests/test_cart.py

## Test first (failing)
$ python3 -m unittest tests.test_cart
AttributeError: module 'shop.cart' has no attribute 'total'
FAILED (errors=4)

## Test after (passing)
$ python3 -m unittest tests.test_cart
Ran 6 tests in 0.001s
OK

## Complexity
total() is O(n) time in the number of items, O(1) extra space.

## Concerns
None.
```

A fix for a task overwrites the same report with the new evidence.

When `swd-test.py` refuses a run it exits 2, records nothing and says why.

**Evidence records.** A record is `evidence/<label>-<n>.txt`. Headers are read
only above the first line that is exactly `---`. An older run's record has
`Command:`, `Exit:` and `When:`. A run that starts by dependency adds, in this
order:

    Kind: full | focused | suite
    First exit: <code>
    Rerun alone: exit <code>, <path>
    Timeout rerun: not tried, <why>
    Commit: <HEAD sha>
    Files: <fingerprint>
    Files after: <fingerprint>
    Other edits: <JSON object>

`Exit:` is the final result. `Kind:` is `full` for the task's Check, `focused`
for chosen tests and `suite` for a checkpoint or the final run. A record with
no `Kind:` line counts as a full Check; a focused run never stands for one.
`Commit:` is HEAD when the run began. `First exit:` is there only when reruns
were tried, with one `Rerun alone:` line per suite (`exit 0 but no test ran` is
a failure). `Timeout rerun:` is on a failed Check or suite run whose plan has a
timeout rule and got no rerun, saying why. `Files:` fingerprints the task's
files, or for a suite run the tree; `Files after:` holds the first fingerprint
that differed from `Files:`, or the same one when none did. `Other edits:` maps
each uncommitted file of another task to its ids, leaving out the task's own
files and files no task owns. A run passed when `Exit:` is 0 and `Files after:`
equals `Files:`. When they differ the script prints
`files changed while the tests ran: this run does not count` and returns 1
where the command returned 0. So files a test run leaves behind must be in
`.gitignore`, or a suite run does not count, and a test run that rewrites an
owned file never passes. The last line is
`exit <code>; recorded in evidence/<name>`, or after reruns:

    exit <code> after running <n> timed-out suites alone (first exit <code>); recorded in evidence/<name>

Below the `---` stands the end of what the command printed. After reruns a
block follows for each suite run alone, passed or failed, in the order of the
`Rerun alone:` lines:

    ---
    <the end of the first output>
    --- alone: <path>
    <the end of what that suite printed when run alone>

Each output is cut by itself to its last 300 lines, so none pushes out the end
of another. How a rerun ended is its `Rerun alone:` header, never a line in a
block.

## Checker reports

A checker report has a verdict line and a findings section:

```markdown
Verdict: fail

## Findings
- high, shop/cart.py:14 — apply_discount subtracts the percent as an amount. Multiply by (1 - percent / 100).
Part: T1, new: the percent is subtracted as an amount
```

The verdict line is exactly `Verdict: pass` or `Verdict: fail`, and a report
has exactly one. Do not quote another report's verdict line at the start of
a line.

| Report | File |
|---|---|
| Code review of one task | `reports/T<n>-code-reviewer.md` |
| Security review of one task | `reports/T<n>-security-reviewer.md` |
| Code review of the whole change | `reports/final-code-reviewer.md` |
| Security review of the whole change | `reports/final-security-reviewer.md` |
| Final QA | `reports/final-qa-engineer.md` |

**Not running the Check again.** In the review of one task, when its last full
record has `Exit: 0`, a `Files after:` line equal to its `Files:` line and a
`Command:` line that is the task's `- Check:` in the plan, without the
backticks, the principal has checked it belongs to the files as they are: the
code reviewer reads it and does not run the Check again unless there is a
reason, which goes in the report under `## Check run again`. Otherwise it runs
it. Any focused test may be run, with the command on the brief's
`Run focused tests with:` line; with no such line, none. The code is read either way. A record with
`First exit:` is a pass after a timeout rerun: read what timed out. A fix that
changed no file fails.

**Parts.** In a failing report each finding that fails it has one line at the
left margin under it:

    Part: T2, new: save and upload can overlap
    Part: T2, P1

A part is one underlying cause. Before you write a failing report, read the
`Failed part: T<n>` lines of the task in `decisions.md`. Take each finding that
fails the review and ask, for each earlier part, lowest number first: 1. Is it
the same wrong behaviour, still there or back? 2. Would one change at that
part's cause have prevented both? 3. Is the defect in code that a fix for that
part added or changed? The first yes makes it that part: write
`Part: T<n>, P<k>`. Three noes make it a new one: write
`Part: T<n>, new: <what is wrong, in a few words>`. In doubt, it is the earlier
part. Which reviewer found it counts for nothing.

`Part:` lines are read only in a run that starts by dependency, one whose
`decisions.md` has the line `Schedule sealed: by dependency`; an older run
needs none. `--start` refuses one that is indented, numbered, in a bullet, bold
or in backticks, misses its colon, has text after `P<k>` or none after `new:`,
or names a task that is not in the plan. To quote or mention a `Part:` line, put
`> ` before it, or keep it inside a sentence with other words before it on the
same line. Indenting is not enough, and in a code block it still counts.

## Judge reports

File: `reports/judge-<n>.md`, numbered from 1 in the run, written only by
the judge (`swd:judge`). It is not a checker report: its verdict is a
sentence, not `pass` or `fail`, and `check_run.py` does not read it.

    Verdict: <one sentence: the decision the principal is to follow>

    ## Question
    <the question from the brief, word for word>

    ## Reasoning
    <what in the run folder and the project decides it, by file and line>

The `Verdict: ` line is the first line and the only line that starts with
`Verdict:`. On the plan it is `Verdict: the plan holds` or
`Verdict: the plan does not hold: <what must change>`.

A report on a plan has two more sections after `## Reasoning`, `## Blocking`
then `## Notes`, each a list of `- ` items or `None.`:

    ## Blocking
    - <what makes the plan not hold, and what must change>

    ## Notes
    - <anything else>

The verdict is `Verdict: the plan does not hold: <what must change>` exactly
when `## Blocking` has an item, and `Verdict: the plan holds` otherwise. A
report on a ruling has neither section. The brief of a second judging of the
plan has `Earlier verdict: reports/judge-<n>.md`, the last report on this
run's plan that did not hold, and, on a line of its own beside it,
`Amendment changed: <the tasks and plan sections the amendment changed>`,
taken from the architect's report; it states no answer. When no earlier
report on the plan did not hold, the brief has neither line and the judge
judges the whole plan.

The judge reads the plan, not the codebase: `spec.md`, `plan.md`,
`context.md` when there is one, and `standards-judge.md`, which the
principal writes before each judge dispatch with
`check_run.py --standards judge <run> > <run>/standards-judge.md`; it reads
`standards.md` when that file is not there. It opens a project file only to
settle a claim its verdict turns on: the project notes, for the commands
they list, the script or config a command names, and code at a trust
boundary.

After the second rejection of a run's plan (the judge's verdict that it
does not hold, or, on Fable 5.2, the principal's own judging that finds it
does not), counted from the start of the run, amendments after the gate
included, the next step is the user, not the architect: an attended run
stops and shows the user the open blocking items; an unattended run sets
every task in the ledger that is not `done` to `blocked` when the ledger
exists, logs `blocked` and stops. The refusal above still refuses the seal;
only its sending the plan back to the architect holds for the first
rejection only.

Before each judge dispatch, choose the lowest `n` with no
`reports/judge-<n>.md`; a reply that starts `No verdict` did not reach
the judge, whatever file is there. The judge never reads
`reports/pr-feedback-*.md` or `pr-reply-*.md`; a brief quotes the items
a question turns on.

## Feedback reports and triage

`swd-pr.py` writes the failing checks and new comments of a pull request to
`reports/pr-feedback-<n>.md`. The sections come in this order, and a
section with no items is left out: `## Failing checks`,
`## Comments to address`, `## Set aside by triage`, and last, to the end of
the file, `## From people outside the repository`.

`## Set aside by triage` exists only when the user turned triage on for the
project and something was set aside. When "already done" is above 0.7,
the comment is set aside as already handled. Otherwise, when "wants a
change" is below 0.3, it is set aside as asking for nothing. Everything
else is addressed as before. Set-aside comments are listed under
`## Set aside by triage`, which comes after `## Comments to address` and
before the outside section, which stays last. Each item reads
`<reason> (already done <x>, wants a change <y>): <the item's text>`.
The summary line gains `<s> set aside by triage`, between the new comments
and the outside count, and `/swd:follow` counts the section against it.

Never sent: anything written by people outside the repository; code,
diffs and the run folder; the body of a change request (a review that
requests changes), whatever it says, which is always addressed as before;
and a comment whose text is empty or only whitespace, which is also always
addressed as before. The inline comments of a change request are sent and
judged like any other. The body of a change request and a comment whose
text is empty or only whitespace stay under `## Comments to address`
unmarked.

Every request sent is saved as `triage/pr-feedback-<n>-<i>.request.json`
in the run folder, where `<i>` counts, from 1, the comments sent for that
report, in report order, so items never sent leave no gap. The request file
holds the exact bytes sent. The reply is saved beside it as
`pr-feedback-<n>-<i>.answer.json` only when three things hold: the status
was 200, the whole body was read within the 10-second deadline and within
64 KiB, and the key does not appear in it. No other reply is saved. The
`triage/` folder sits beside `reports/`, and no check reads it.

On a failure the script prints
`TypeSafe is not reachable (<failure>): comments are handled as usual`,
and every comment it could not judge stays under `## Comments to address`,
marked `(TypeSafe not reachable) `. The line comes before the summary
line. The principal tells the user in one line that TypeSafe was not
reachable and that the comments were handled as usual, then carries on
with the normal process for every comment.

## Commits

- A task commit has the subject `T<n>: <title>` and changes only that task's
  files. One commit per task, in every mode, as soon as its Check passes
  `--task` (and, in production, its reviews). A task that changed nothing is
  committed with `--allow-empty`.
- A `W<n>: <summary>` commit is only for a run from before 0.23.0, where it
  changes only files owned by the tasks it covers. A run that starts by
  dependency refuses it:
  `commit 'W1: ...': this run commits per task, as 'T<n>: <title>'`.
- Files under `.swd/` may be included in any commit.
