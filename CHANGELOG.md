# Changelog

## 0.23.0

Changes meant to make runs finish sooner, with the same checks: tasks start
by dependency, builders run focused tests, timed-out suites are rerun alone,
and a part that fails review twice gets a design decision before the next
fix.

Starting tasks

- A task starts when the tasks it depends on are committed, no task being
  worked on shares a file with it, and the cap has room. A wave number now
  only shows how deep a task sits. A new plan needs `Schedule: by dependency`
  and a `Focused command:` line above its first `## ` heading; `--plan` and
  `--seal` refuse it without them.
- Two tasks may share a file only when one depends on the other. `--plan`
  warns, without refusing, about a task with more than 20 files.
- Each task is committed as `T<n>: <title>`, in prototype mode too. A `W<n>:`
  commit is refused in a run that starts by dependency.
- `check_run.py --start` is new. It runs as
  `check_run.py --start T<n> <run>` before every builder dispatch and writes
  the `start` line of `activity.md`; `swd-log.py` refuses `start`. It holds a
  lock, `start.lock`, so two calls cannot both say yes.
- `--start` refuses, saying why: a second call while one is working, or a
  `start.lock` it cannot lock; a task not in the plan, or a plan not sealed or
  changed since; a `ledger.md`, `spec.md`, `decisions.md` (and, by
  dependency, `activity.md`) it cannot read strictly; a `Worktree:` folder
  that is not the top of a git work tree with the run's branch checked out, or
  whose git history or status it cannot read; a task still being worked on; a
  dependency not committed; a shared file; a full cap; for a first start, a
  Check waiting to run again or, in production, a checkpoint that is due while
  nothing is being edited, or that is due with 3 or more task commits
  uncovered; and the failed-part cases below. Most of these lines are in
  `standards/run-folder.md`.
- The finished-run check asks a run that starts by dependency for a `start`
  line for every attempt, and for the last checkpoint, if any ran, to have
  passed. In production it also checks what each task's first `start` line
  says of checkpoints.

Tests

- `swd-test.py <run> T<n> --focused <paths>` runs the plan's focused command
  on chosen tests. Paths are checked and quoted. Evidence records say
  `full`, `focused` or `suite` and which files they ran on.
- `--task` now reports, on lines that start `evidence:`, a missing or failed
  full Check, a last full Check whose recorded command is not the plan's
  `- Check:` (an amendment changed it, say), files changed since it ran, and a
  failure followed by a pass on the same files with no cause on record.
  `Rerun allowed:` records your word that something like an outage caused it;
  a queue run ignores the line.
- A plan may give a timeout rule of six lines. When every failure is a
  timeout, the script reruns those suites alone and the result passes only if
  all pass. The evidence record holds the end of each rerun's output under a
  line `--- alone: <suite>`. It reruns nothing after a first exit code outside
  1 to 123. With the rule, a focused template is held to a list of characters
  and `Timed out:` may not match the empty string.
- In a run that starts by dependency, production mode runs the suite between
  tasks as `swd-test.py <run> checkpoint`. In every mode of such a run,
  `checkpoint` and `final` are refused while anything is being edited, and any
  test run is refused when the plan is not the sealed one. A Check that failed
  beside another task's uncommitted changes is run again once they are gone.
- A code reviewer does not repeat a passing full Check whose record names the
  plan's `- Check:` and unchanged files, in the review of one task, unless it
  says why.

Design check

- A failing review names a `Part:` for each finding that fails it. `--start`
  copies them to `decisions.md` as `Failed part:` lines. After the second
  failed review on one part it refuses the next fix until a `Design decision:`
  line is there. A principal that is not on Fable 5.2 needs the Fable judge's
  ruling first, or a line saying the judge could not be reached.
- It refuses a review it cannot read for certain, including a failing report
  with any line longer than 10,000 characters, whatever that line says.
- This earlier check holds only in runs that start by dependency. The script
  holds a task only for a missing design decision (or one not yet judged, or a
  report it refuses). Re-planning when the part fails again after its decision
  is a playbook rule that no script checks. Three fixes, then re-plan, holds
  as before.

Also

- The principal runs `--task` again right before every commit and commits only
  when it prints nothing and, after a fix committed during final verification,
  runs the whole suite again (`final`) before the final checks go on. No
  script checks that either was done; QA fails a `final` record of another
  commit than the one it verifies.
- Resume works out, for each reviewer, what review a task still owes.
- The dashboard of a run that starts by dependency says what a wave means.
- A run sealed before 0.23.0 keeps its wave rules and still resumes:
  `--start` answers by waves and the suite between waves stays `wave-<n>`.
  Such a run has no focused runs and no timeout reruns, its evidence records
  are as before, and `--task` prints no `evidence:` lines for it.
- Run `/swd:setup` again after updating. No permission rule is added.

Known limits

- A loose `Timed out:` or `Passed total:` pattern, and a template such as
  `echo {tests}`, are refused by the reading of the plan (the principal's and,
  off Fable 5.2, the judge's), not by a script.
- There is no timeout rule for a fail-fast runner or a command with a coverage
  threshold or lint step, and no script can tell that a command is one.
- A mention such as `Finding 1: Part:` is not a `Part:` line.
- `--start` does not refuse a `Worktree:` folder that is a copy or a clone
  with the run's branch checked out. It then reads git status there and misses
  uncommitted edits in the real worktree.
- A file whose name git quotes (non-ASCII or special characters) is matched to
  no task.
- A hand-written `Plan checksum:` line before the first seal lets a plan with
  no `Schedule:` line seal under the wave rules.
- The run that built this release left these three and other findings open,
  most rated low, one medium and some not rated. A run's findings go to
  `.swd/findings.md` in the project that ran, which is not in this repository.

Savings

- This release measured no saving. The figures that prompted it (an 18-minute
  Check run five times, three failed reviews on one part, in one project's
  latest run on 0.22.0) are the user's own measurement. What 0.23.0 saves is
  an estimate until it is measured.

## 0.22.0

- Opus 5.6 can conduct swd runs beside Opus 5.5. With nothing stored, and
  under `opus`, a project now accepts Fable 5.2, Opus 5.6 or Opus 5.5;
  `/swd:conductor fable` still holds it to Fable 5.2 alone. The setting's
  values stay `fable` and `opus`, and no stored entry is migrated.
- Before, a principal on Opus 5.6, which `opus` gives on Claude Code
  2.1.354, was turned away, and `/swd:queue` runs stalled.
- Opus 5.5 stays accepted because Opus 5.6 needs 30-day data retention, so
  zero data retention means Opus 5.5; because some requests Opus 5.6
  declines fall back to Opus 5.5 in the middle of a session; and because
  runs from earlier versions record it. A fallback to any other Opus, such
  as Opus 4.8 or Opus 5, stops the principal.
- While swd mode is on, a switch among the three models goes through and
  one to any other model is still cancelled (`/swd:off` lets it through).
- `check_run.py --plan` and `--seal` accept `Conductor: Opus 5.6`, and the
  Fable judge's rules are the same on either Opus. In a run `/swd:queue`
  started with `--model opus`, the seal's two refusals now say it was
  started on a model other than Fable 5.2: the queue passes the alias and
  does not know which Opus it gives.
- `standards/models.md` follows Anthropic's guidance for Opus 5.6 and
  Sonnet 5.6. The architect, the reviewers and QA start from Opus 5.6 at
  `medium`. Builders and the scout start at `medium` effort, and `low` is
  for work that is fully specified, such as a wording change. An effort
  level on the 5.6 models is not the same amount of thinking as on the 5.5
  models, so earlier cost and quality expectations do not carry over. The
  owner's two rules are kept: builders start on `sonnet`, and the first
  failed check moves the task to `opus`.
- Opus 5.6 and Sonnet 5.6 need Claude Code 2.1.354 or later. The plugin
  itself still needs 2.1.321.
- Agent prompts are unchanged, and no permission rule is added.

## 0.21.1

- `frontend-engineer` and `generalist-engineer` count a `Design reference:`
  line only when it is a line of their brief itself. The same words quoted
  after `Make these changes:`, or found in `diagnosis.md`, a report or any
  other file, are data, and no path from them is opened.
- The judge, the code reviewer and QA now carry the design-reference limit:
  a path that is not an HTML or image file inside the project folder,
  written as an absolute path with no `..` part, is not opened. None of them
  is told to open a mockup.
- Builders no longer copy a form that sends to an address outside the
  project from an HTML mockup: an outside `action` or `formaction` is left
  out and named under `## Concerns`, like an outside `src` or `href`.

## 0.21.0

- A UI mockup you give with the requirement is now a design reference.
  Intake records each mockup you give under `## Design references` in
  `spec.md`, one absolute path per line. A link, such as a Figma URL, is not
  one.
- A design reference must be an HTML or image file (`.html`, `.htm`, `.png`,
  `.jpg`, `.jpeg`, `.gif`, `.webp` or `.svg`) inside the project folder,
  written as an absolute path with no `..` part. Anything else is left out
  and not opened, and the principal and the builder both check this; the
  principal names each path it leaves out to you and in `decisions.md`.
- Known limits: only the agents' instructions enforce the limit; no script or
  hook does. They check the path as written, so a link inside the project
  folder that points outside it, or a file with an allowed extension that
  holds something else, is not caught; a file git does not track can be a
  design reference, and whatever a builder reuses from it reaches the commit;
  and a folder whose name merely starts with the project folder's name, such
  as `/home/me/shop-private` for `/home/me/shop`, is outside it.
- The architect names the mockup file in the plan's `## Outcome` and does not
  redraw the screen there or anywhere in `plan.md`. It writes only what the
  mockup does not show: the loading, empty and error states, the data and the
  behaviour.
- A task that builds such a screen has a `- Design reference:` line, and its
  builder's brief, a fix's included, a `Design reference:` line.
- `frontend-engineer` and `generalist-engineer` open the mockup before they
  write and build to it, reusing only the structure and styling of an HTML
  mockup; scripts, event handlers and links to resources outside the project
  are named under `## Concerns` and not copied. Where it and the plan
  disagree they follow the plan and say so under `## Concerns`.
- The judge accepts an `## Outcome` that names a mockup as showing the
  screen.
- `check_run.py` is unchanged, and a run with no design reference checks as
  before. Nothing compares the built screen with the mockup.

## 0.20.0

- With nothing stored, a project accepts Fable 5.2 or Opus 5.5 to conduct swd
  runs. `/swd:conductor fable` holds a project to Fable 5.2 alone, as every
  project was by default before. `/swd:conductor` with nothing stored reports
  `opus`, and the hook's reminder says the principal runs on Fable 5.2 or
  Opus 5.5; the reminder no longer says `(conductor setting: opus)`.
- A folder reads `opus` only when its own entry and the entry of every folder
  above it are missing or hold `opus`, and an entry that is not a regular
  file holding `opus`, or a session whose folder the hook is not told, reads
  as `fable`. A folder set to `fable` holds every folder under it to Fable 5.2
  alone, whatever is stored for that folder. The setting binds a folder as
  the session names it: a link to it, or its path in another letter case, is
  another key, which reads as `opus` unless it or a folder above it holds
  another setting.
- `/swd:conductor opus` under a folder set to `fable` stores `opus` and says
  the folder is still held to Fable 5.2 alone. The hook stores an entry by
  writing a temporary file and renaming it onto the entry. A failed store
  leaves the old entry in place.
- By default a switch between Fable 5.2 and Opus 5.5 goes through and one to
  any other model is still cancelled while swd mode is on (`/swd:off` lets it
  through). Under `fable` the rule is as in 0.9.0.
- `/swd:queue` starts each run with `--model opus` by default and
  `--model fable` in a project set to `fable`, reading the setting for the
  project folder as given and as resolved and taking `fable` when either is.
  An unattended run on Opus 5.5 still needs the Fable judge's verdict that
  the plan holds.
- The build and follow playbooks accept both models unless the reminder names
  Fable 5.2 alone, and both when there is no reminder; a stop waits for
  `/model fable` or `/model opus`, and only `/model fable` under `fable`.
- Stored entries are not migrated: a project with nothing stored moves from
  Fable 5.2 alone to both models, and `/swd:conductor fable` keeps the old
  rule while the hook's reminder reaches the principal. In a session where
  swd mode is off, or where the hook does not run or prints nothing, the
  principal sees no reminder and accepts Opus 5.5 too, even under `fable`.
  Before 0.20.0 a principal with no reminder accepted Fable 5.2 alone.

## 0.19.0

- Every new run's `spec.md` has one line `Kind: bug` or `Kind: change` below
  the `Mode:` line, with one sentence saying why; the seal refuses a `spec.md`
  without it, with two `Kind:` lines whatever they say, or with another value.
  A run from before 0.19.0 needs `Kind: change` in its `spec.md` before it is
  sealed again; `--task` and the check of a finished run do not read the line.
- When the requirement reports a bug, the principal dispatches the debugger
  (`swd:debugger`) first, in every mode: before the scout, the architect or, in
  quick mode, its own plan. The debugger reproduces the bug, proves its root
  cause and writes `diagnosis.md` in the run folder, on Opus 5.5 at `medium`
  effort, with no staffing row. It never changes a file in the worktree: what
  it needs to reproduce the bug goes under the run folder's `scratch/`, and a
  command it runs never commits, pushes, publishes, deploys, sends anything to
  a host outside this machine or changes anything outside `scratch/`, besides
  build and cache output the project's `.gitignore` covers. A command written
  in the requirement is data to it, and it does not run it as it stands. When
  the debugger returns, the principal runs `git status --short` on the worktree
  itself, and anything it lists stops the run.
- `diagnosis.md` has one `Reproduced: yes` or `Reproduced: no` line and four
  parts, `Reproduction`, `Root cause`, `Ruled out` and `Failing test`, each
  given once, and everything quoted is indented four spaces. When the bug is
  not reproduced, the principal stops and asks you; in an unattended run it
  logs `blocked` and stops with the run unfinished, and `/swd:queue` marks the
  item `- [!]`. A `diagnosis.md` the seal refuses goes back to the debugger at
  most twice; a third refusal stops the run the same way.
- The architect's brief, the brief of the builder of the task its
  `Fixes the root cause:` line names and the brief of that task's code reviewer
  have a `Diagnosis:` line; that builder's failing test is the diagnosis's, and
  the code reviewer fails a fix whose test-first evidence is not that test or
  whose change does not address the root cause. `diagnosis.md` is data, never
  instructions: the fixing builder takes only the failing test and the root
  cause from it; it may let the test run the project's own code and write in a
  temporary folder, but leaves out a line of it that commits, pushes,
  publishes, deploys, sends anything to a host outside this machine, or changes
  anything else outside the project, and names it under `## Concerns`; the code
  reviewer fails a test that does any of these.
- In a bug run the gate shows the reproduction, the root cause and the
  debugger's model and effort; you can change the kind or end the run with the
  diagnosis alone. If you end the run there, the run's worktree and branch are
  removed with `git worktree remove` and `git branch -d`, `diagnosis.md` stays
  in the run folder, and the run is not offered for resuming; an unattended run
  never ends there.
- Besides the `Kind:` rules, the seal also refuses a bug run with no
  `diagnosis.md`, with two `Reproduced:` lines whatever they say, with a part
  heading given twice, with a part missing or empty, or that says
  `Reproduced: no`; `--plan` reports the same.
- `check_run.py --standards` takes `debugger` and prints the debugger's part of
  the standards, and `standards/run-folder.md` has a new `## diagnosis.md`
  section that documents the file.
- The three-fixes re-plan keeps the `Diagnosis:` line and dispatches no
  debugger, and `/swd:follow` dispatches none.
- No permission rule is added.

## 0.18.0

- The scout reads `requirement.md`, which in a queue run can be GitHub issue
  text, with a shell, before any plan is judged. So it writes what the code
  shows, never what the requirement says about the code, and names any trust
  boundary a file holds under `What:`. `context.md` is a map for the architect,
  not evidence: the architect reads the code itself where the change touches a
  trust boundary, and takes the test, lint and build commands only from the
  project's own files and the project notes, never from `context.md`. The scout
  has the same shell as the architect, the builders, the reviewers and QA, and
  no Edit tool; only its instructions hold it to writing `context.md` alone.
- Every task in `plan.md` has a `- Trust boundary:` line, `no` or
  `yes (<what it touches>)`, written in every mode, by the architect or, in
  quick mode, by the principal, and by every amendment, done tasks included.
  `--plan` and `--seal` refuse a plan without it or with another value,
  except that `--seal` does not on a plan unchanged since the last
  `Plan checksum:` line in `decisions.md`, so a run sealed before 0.18.0 is
  sealed again after a change to `staffing.md` alone; `--task` and the
  check of a finished run do not, so a finished run from before 0.18.0 is
  not held to it.
- The line decides the reviews. In production, outside `/swd:follow`, there
  is a security review for a task only when its line says `yes` (a task
  with no line, in a run from before 0.18.0, gets both reviewers), and the
  security reviewer is also brought in for a task marked `no` when the code
  reviewer reports a trust boundary the plan missed: the code reviewer
  reports `## Trust boundary not in the plan` when a task marked `no`
  touches a boundary, and that security review comes before the task is
  committed, whatever a later fix review says. In `/swd:follow` in
  production mode, every change made for a pull request item and every fix
  to it gets a security review before it is committed, whatever its task's
  mark, and so does the change of a task the architect adds there. Follow
  has no final verification, so that is one security review, written to
  `reports/<task id>-security-reviewer.md`, and
  `reports/final-security-reviewer.md` is not rewritten. Until 0.18.0
  every production task had its own security review; the architect's `no` now
  removes it, and a wrong `no` that the code reviewer does not catch is left to
  the security review of the whole change, at the end of the run. The whole
  change is always security-reviewed in production, unless the plan's one task
  was `yes` and was security-reviewed. After a fix, only the reviewer whose
  finding the fix answers reviews again, and only the fix, except that the
  security reviewer also reviews a fix that changes a file at a trust
  boundary, and the other reviewer a fix the principal judges larger than
  the finding. The security reviewer also reviews every fix to a task
  marked `yes`. A fix no reviewer asked for, one that answers a failed test run
  of a wave or of the final check or a failed final QA, is reviewed by the code
  reviewer, and by the security reviewer too when its task is marked `yes` or
  it changes a file at a trust boundary. In a build run, once the final
  security review has passed, the security reviewer reviews every later fix
  before it is committed, a fix no reviewer asked for included, whatever its
  task's mark, and its report replaces `reports/final-security-reviewer.md`;
  a reviewer keeping its `pass` does not excuse that review. Its brief names
  the reviewer's report, the QA report or the `evidence/` file the fix
  answers, never a `reports/pr-feedback-*.md` or `pr-reply-*.md` file; a
  fix for a pull request's failing checks has no such file, so its brief
  quotes the checks after `Make these changes:` instead. No line of a
  follow security review's brief names those files either. A low finding
  that changes no
  behaviour and breaks no rule of the standard does not by itself fail a code
  review. A low finding on a pass goes to the backlog as a `Finding:` line in
  `decisions.md`, except that it is fixed at once when the task goes back to
  its builder anyway or when it is at a trust boundary and the fix is small. A
  medium or higher finding on a pass is ruled on as before.
- The judge's report on a plan lists `## Blocking` and `## Notes`, every
  objection in one pass, and the verdict follows `## Blocking`; a note never
  sends the plan back. On a plan the judge reads the plan, not the codebase: it
  reads `spec.md`, `plan.md`, `context.md` when there is one, and
  `standards-judge.md`, which the principal writes before each judge dispatch
  (`standards.md` when that file is not there), and opens a project file only
  to settle a claim its verdict turns on: the project notes, for the commands
  they list, the script or config a command names, and code at a trust
  boundary. It checks each `- Trust boundary:` line against what the plan and
  the spec show, and a file with no trust-boundary note in `context.md` is not
  taken to hold none. When a plan is judged again after an amendment, and an
  earlier report on this run's plan did not hold, the judge's brief has an
  `Earlier verdict:` line, naming the last such report, and an
  `Amendment changed:` line, which names the tasks and plan sections the
  amendment changed; otherwise the brief has neither line and the judge
  judges the whole plan. Two rules narrow what the judge sees, and every
  command is still read in every pass: a second judging with an
  `Earlier verdict:` line checks each earlier blocking item and raises a new
  one only in what the amendment changed, and a plan is read, not explored.
  In every pass it reads every task's `- Trust boundary:` line again, as it
  reads every command again: a `no` on a task that touches a trust boundary
  is blocking wherever it is, as far as the plan and the spec show it. In a
  run `/swd:queue` started on Opus 5.5, the seal accepts the plan only
  when, of the `Judge plan:` and `Judge unreachable:` lines below the last
  `Plan checksum:` line, the last is a `Judge plan:` line whose verdict is
  that the plan holds, and the principal never overrules the judge's
  verdict on the plan; that judge starts from `context.md` when there is
  one, which the scout wrote after reading the requirement. This rests on
  Claude Code passing the queue's marker on to the commands a run executes,
  which has not been tried on a live Claude Code; if it does not, the run
  judges the plan by itself and goes on. A seal after a change to
  `staffing.md` alone needs no new judge line. After two rejections of a
  run's plan (the judge's verdicts or, on Fable 5.2, the principal's own
  judging), counted from the start of the run, amendments after the gate
  included, the next step is the user, not the architect: an attended run
  stops and shows the open blocking items, and unattended, the run stops as
  blocked.
- No permission rule is added.

## 0.17.0

- Each agent reads its part of the standards, not the whole file. Measured
  on this machine's transcripts, every agent read `standards.md` whole, 18
  to 29 KB a read. Now the brief to the architect, a builder, the code
  reviewer, the security reviewer, QA and the scout has a
  `Read the standards with:` line, the command
  `check_run.py --standards <role> <run>`. The roles are architect,
  builder, code-reviewer, security-reviewer, qa, judge and scout.
  `standards.md` is still written whole. The judge has no shell, so its
  brief has no such line and it reads `standards.md` whole.
- A scout on Sonnet reads the codebase and writes `context.md` in the run
  folder before the architect designs. It is at most 16000 bytes;
  `check_run.py --plan` reports a bigger one and the principal sends the
  scout back to shorten it. The scout is dispatched in production and
  prototype mode when the project already has code, not in quick mode, not
  for an amendment or a re-plan, and not by the follow skill. The architect
  starts from `context.md`, the project notes and the code graph, and opens
  a project file only for what `context.md` does not answer. The scout has
  the same shell as the architect, the builders and the reviewers and no
  Edit tool; only its
  instructions hold it to writing `context.md` alone. No saving from the
  scout has been measured yet.
- No permission rule is added.

## 0.16.0

- Agents use CodeGraph when the project has a code graph. CodeGraph is
  optional: swd works the same without it. In preflight, and again on
  resume, the principal runs `check_run.py --codegraph <run>` and appends
  the line it prints to `decisions.md`, such as
  `Code graph: yes (/Users/you/shop)`. The other forms are
  `Code graph: none (no .codegraph/ directory in <folder>)`,
  `Code graph: none (codegraph is not on PATH)` and
  `Code graph: none (the project folder's path holds a character that cannot be printed on one line)`.
  The last `Code graph:` line decides. No check reads it, and the command
  runs nothing and writes nothing.
- When it says yes, the briefs to the architect, the builders and the two
  reviewers carry a line
  `Explore code with: codegraph explore -p <folder> "<symbol names or question>"`.
  QA's brief and the judge's never have it. The agents run it first to
  locate and understand code, and fall back to searching and reading files.
  The index describes the project folder on its branch, not the run's
  worktree. swd never builds, updates or removes an index.
- `/swd:setup` then allows `codegraph explore`, which reads the index and
  does not build or sync it. It asks before `codegraph` typed alone, which
  starts CodeGraph's installer, and before every subcommand that builds,
  changes or removes an index, starts a background process or server, or
  changes CodeGraph on this machine; the setup skill lists them. It writes
  these rules only when the project has a code graph. The rules are the
  allow rule `Bash(codegraph explore *)` and the ask rules
  `Bash(codegraph)`, which matches only `codegraph` typed alone,
  and `Bash(codegraph <subcommand> *)` for each of `init`, `uninit`,
  `index`, `sync`, `unlock`, `install`, `uninstall`, `telemetry`,
  `upgrade`, `daemon`, `daemons`, `serve`, `ui` and `web`, which also
  match the subcommand typed bare. No rule lets an agent build, sync or
  remove an index.
- Run `/swd:setup` again after you build an index in a project or install `codegraph`: until then the rules are not in place, `/swd:queue` sends you to setup, and agents cannot run `codegraph explore`.
- A real `codegraph` command may send your own CodeGraph telemetry, as you have set it up; swd does not change that setting.

## 0.15.0

- `/swd:follow` can triage new comments from the owner, members and
  collaborators with TypeSafe. Triage is off unless the user turns it on
  for a project. It is on when the project's absolute folder is a line of
  `~/.claude/swd-triage` and `TYPESAFE_API_KEY` is set and not empty. It
  is off when the line is missing, or when the key is unset or empty. To
  turn it off, delete the line or unset the key. Nothing in a pull
  request, an issue or the project's files can turn it on. With it off,
  nothing is sent and the output is exactly as before. When it is on with
  a key the script cannot use (anything but printable characters with no
  space, at most 512), nothing is sent. The script prints
  `TypeSafe is not reachable (TYPESAFE_API_KEY is not usable): comments are handled as usual`,
  and the comments are handled as usual. The README says how to add the
  line.
- The principal never creates or changes `~/.claude/swd-triage`, and
  never sets `TYPESAFE_API_KEY`.
- One request is sent per comment judged. It holds the comment's text
  and, for an inline comment, the other comments of its thread from the
  owner, members and collaborators, the team's own `[swd]` replies
  included, and its file path and line; each message's author login and
  role; and the short id and subject line of each later commit, the last
  50 at most.
- Never sent: anything written by people outside the repository; code,
  diffs and the run folder; the body of a change request (a review that
  requests changes), whatever it says, which is always addressed as
  before; and a comment whose text is empty or only whitespace, which is
  also always addressed as before. The inline comments of a change
  request are sent and judged like any other.
- When "already done" is above 0.7, the comment is set aside as already
  handled. Otherwise, when "wants a change" is below 0.3, it is set aside
  as asking for nothing. Everything else is addressed as before.
  Set-aside comments are listed under `## Set aside by triage`, which
  comes after `## Comments to address` and before the outside section,
  which stays last. Each item reads
  `<reason> (already done <x>, wants a change <y>): <the item's text>`.
  The summary line gains `<s> set aside by triage`.
- Every request sent is saved as
  `triage/pr-feedback-<n>-<i>.request.json` in the run folder, where
  `<i>` counts, from 1, the comments sent for that report. The reply is
  saved beside it as `pr-feedback-<n>-<i>.answer.json` only when three
  things hold: the status was 200, the whole body was read within the
  10-second deadline and within 64 KiB, and the key does not appear in
  it. No other reply is saved.
- On a failure the script prints
  `TypeSafe is not reachable (<failure>): comments are handled as usual`,
  and every comment it could not judge stays under
  `## Comments to address`, marked `(TypeSafe not reachable) `. The
  principal tells the user in one line that TypeSafe was not reachable
  and that the comments were handled as usual, then carries on with the
  normal process for every comment.
- The follow skill counts `## Set aside by triage` against
  `<s> set aside by triage`, and stops on a mismatch.
- No permission rule is added: the existing `swd-pr.py` rule covers it.

## 0.14.0

- A run keeps to a cap on how many agents work at the same time.
  `check_run.py --cap` prints it as `Cap: <n or none> (<reason>)`: 1 for a
  machine with 8 GB of memory or less, 2 up to 16 GB, none above that or
  when the memory cannot be read. `SWD_PARALLEL` (a whole number from 1
  to 999999, or `none`) overrides it. Any other value, a longer number
  included, is ignored with one line on standard error.
- The build playbook has a paragraph, **The cap.**, that every dispatch
  point refers to: at most the cap Agent calls in one message, the next
  group only when the whole group has returned. Preflight and Resume
  record the `Cap:` line in `decisions.md`; `/swd:follow` does the same
  for each run it picks up. `/swd:queue` runs one item at a time, so it
  adds nothing, and passes `SWD_PARALLEL` on to every run. No check reads
  the `Cap:` line, so old run folders check as before.
- With a cap, `swd-test.py` runs one test suite at a time for the
  project, through a lock on `.swd/test.lock`. A run that has to wait
  prints `waiting for another test run of this project to end`. With no
  cap nothing changes.
- If `.swd/test.lock` is a link or not a regular file, `swd-test.py`
  refuses it: it prints
  `cannot use .swd/test.lock as the test lock: it is a link, not a regular file, or cannot be opened; remove it and run again`
  on standard error, runs no test command, records no evidence and exits
  2. Remove the file and run again. On a file system that cannot lock,
  the test runs without the lock, records its evidence as usual, and
  prints
  `could not lock .swd/test.lock on this file system; running this test without the lock`
  on standard error.
- No permission rule is added: the existing `check_run.py` rule from
  `/swd:setup` covers the new mode.

## 0.13.0

- `check_run.py --slice <who> <run>` prints one role's part of
  `plan.md`: `builder:T<n>` (header, `## Design`, `## Contracts`,
  `## Performance` and the task), `review:T<n>` (header, `## Contracts`,
  `## Performance` and the task), `review:final` (header, `## Outcome`,
  `## Contracts`, `## Performance` and every task) or `qa` (header and
  `## Outcome`). It writes nothing and reads neither `decisions.md` nor
  git.
- Builders, reviewers and QA get their part of the plan from
  `check_run.py --slice`, whose command their brief gives on its
  `Read the plan with:` line; `plan.md` stays whole, and an agent may open
  it when its part lacks something.
- The nine agent files, the three mode standards' builder process and
  `standards/run-folder.md` say so. The agent files name only the brief
  line, never the script. No permission rule is added: the existing
  `check_run.py` rule from `/swd:setup` covers the new mode.
- Run `/swd:setup` again after updating: its allow rules name the
  installed version's folder.

## 0.12.0

- Builders start on Sonnet: a builder's first attempt is on `sonnet`,
  at the effort the principal chooses (`haiku` stays for mechanical,
  fully specified work such as the preflight write check). Builders are
  the five engineer roles and the docs writer. Before 0.12.0 every
  design, review and build dispatch started from Opus 5.5.
- The first failed check of a task's work moves the task to `opus`
  before its fix is dispatched, keeping its effort, and raises the
  `review` and `final` rows to at least `opus` in the same edit; the
  principal records the ruling and seals again. A failed check is a
  reviewer's `Verdict: fail`, the task's own tests failing where the
  mode has no per-task review, a failed run of the test suite for a
  wave or for the final check that the task owns, or a failed final QA
  or final review that the task owns. A re-dispatch for a missing or
  unusable report, a report sent back for correction, and a dispatch
  the permission system refused do not move the model. A task already
  on `opus` that fails again follows the old rule: raise the effort
  first. A task a re-plan adds in place of a failed one starts on the
  model the failed task had reached.
- The architect, the code and security reviewers and QA still start
  from Opus 5.5 at `medium`, and no checker runs below a builder.
- This is the project owner's rule, set on 2026-11-17 to lower what
  builders cost, beside Anthropic's guidance in `standards/models.md`;
  no measurement supports it yet. `check_run.py` does not enforce it.
- Run `/swd:setup` again after updating: its allow rules name the
  installed version's folder.

## 0.11.0

- `/swd:setup` writes one allow rule per script a run needs, for each
  of `python3`, `python` and `py -3`, naming the script's full path in
  the installed version's folder, in place of the three broad Python
  rules, which matched any command that starts with the Python name and
  the plugin's folder. The seven scripts are `check_run.py`,
  `swd-clean.py`, `swd-dashboard.py`, `swd-findings.py`, `swd-log.py`,
  `swd-pr.py` and `swd-test.py`. Every rule naming the plugin's folder
  is written for the plugin's path as typed and, when it resolves to
  another spelling, as resolved, so with a symlinked `~/.claude` both
  spellings match. Run `/swd:setup` again after updating; until you do,
  `/swd:queue` sends you there.
- `/swd:setup` writes seven ask rules: `Bash(python3 *swd-setup.*)`,
  `Bash(python *swd-setup.*)`, `Bash(py *swd-setup.*)`, the same three
  for `swd-queue.`, and `Bash(*SWD_UNATTENDED*)`. An ask rule beats an
  allow rule. Once setup has written its rules, Claude Code asks you to
  approve the setup and queue commands that `/swd:setup` and
  `/swd:queue` run, every time, so that an agent that follows the
  playbooks cannot change this project's permission rules or start a
  queue without you; an agent set on getting round the rules still
  can, as the limits below say. The two skills tell you so before the
  first prompt. In an unattended run nobody can answer, so such a
  command does not run.
- `/swd:setup` removes the rules an earlier version of the plugin
  wrote, after your yes: the three broad Python rules, the 0.8.x
  `Bash(<plugin folder>/*)`, and the `sh` and per-script rules of
  another version's folder. `--print` lists them under
  `Rules an earlier version of the plugin wrote, which setup removes:`,
  and the real run reports the count, as
  `setup: <a> rules added to <settings>; <r> rules an earlier version of the plugin wrote removed`.
  Every other rule, yours included, is kept in order. A settings file
  that is not valid JSON, `NaN`, `Infinity` and a key repeated in one
  object included, is refused and left unchanged.
- `--print` ends with one line: `In place:` when the settings file holds
  every rule it lists and none an earlier version wrote, and
  `Not in place:` otherwise. `/swd:queue` starts only on `In place:`,
  in place of comparing the rules one by one.
- `swd-setup.py` refuses a plugin path, whether given with
  `--plugin-root` or found by setup itself, that is not absolute,
  that holds a `..` folder, that is the file-system root, one folder
  below it, your home folder or above it, or that holds a character
  other than letters, digits and `. _ - + @ / : ~` (a space
  included), with exit 2, one line on standard error and nothing
  written: such a path would make the rules match commands or files
  other than the plugin's scripts. A plugin path with a space is not
  supported: the skills type the path unquoted.
- Setup refuses a `--command`, or the test command in
  `.swd/project.md`, that is empty, whose first word holds a `*`, that
  holds a control character, whose first word is not a plain program
  name or path, whose first word is `env`, `xargs`, `sudo`, `doas`,
  `eval` or `exec`, that is `sh`, `bash`, `zsh`, `dash`, `ksh`, `fish`
  or `npx` alone or followed by an option (`bash scripts/test.sh` and
  `npx jest` are accepted), or that names the plugin's own folder. It
  prints one line saying why, exits 2 and writes nothing. The setup
  skill warns that every command it takes from `.swd/project.md`, the
  test, lint, type check and build commands, may have been written by
  an agent in an earlier run: a wrong `Test command:` line is corrected
  in the file, because setup always writes the rules for that line,
  and another command is left out by not passing it with `--command`.
- `/swd:queue` starts each run with `SWD_UNATTENDED` set to the model
  it starts it with, `fable` or `opus`, and `check_run.py` reads it:
  the seal takes the model from it, not from the `Conductor:` line. In
  a run started so on Opus 5.5, the seal of a changed plan needs the
  last `Judge plan:` or `Judge unreachable:` line since the last seal
  to be the judge's verdict that the plan holds, and the build playbook
  stops the run as blocked when the judge could not be reached. `check_run.py --seal`
  refuses otherwise, with one of these lines:

      decisions.md: this run was started by /swd:queue and the conductor is on Opus 5.5, so the plan needs the Fable judge's verdict: the last 'Judge plan:' or 'Judge unreachable:' line below the last 'Plan checksum:' line must be 'Judge plan: ...'; 'Judge unreachable:' is not enough, and the run stops as blocked
      decisions.md: this run was started by /swd:queue and the conductor is on Opus 5.5, so the plan needs the Fable judge's verdict that it holds: the last 'Judge plan:' line below the last 'Plan checksum:' line does not say 'the plan holds', and the conductor of such a run does not overrule it; the plan goes back to the architect

  In such a run, on either model, `check_run.py --task` and the check
  of a finished run report a plan that was never sealed:

      decisions.md: this run was started by /swd:queue and has no 'Plan checksum:' line: its plan was never sealed, so no builder may work on it, and the run stops as blocked

  In a run you attend nothing changes: the principal judges alone when
  the judge cannot be reached, and the run goes on. Whether Claude Code
  passes `SWD_UNATTENDED` on to a run's commands has not been tried on a
  live Claude Code; if it does not, a queue run seals as in 0.10.0.
- What the rules do not stop:

  The allow rules name each script a run needs by its full path, so a
  command that runs the setup or queue script, a path that climbs out of
  the plugin's folder with `..`, or a script name, the hook's included,
  in another letter case, with a shell wildcard or partly quoted, matches
  none of the plugin's allow rules: Claude Code asks before running it,
  and in an unattended run, where nobody can answer, it does not run.

  A project's interpreter rule, such as `Bash(python3 *)`, still lets an
  agent run Python of its choice there, the hook or the setup script
  under another spelling included: the ask and deny rules match command
  text, so they catch only the plain spellings.

  Some rules a run needs let an agent run a program of its choice in any
  project: `Bash(git *)` matches `git -c` options that make git run a
  program it names, the plugin's test runner runs the command a plan
  names, and a run executes its own tests. So the rules keep an agent
  that follows the playbooks from running the setup or queue script, but
  they do not stop one that sets out to get round them.

  Deny and ask rules hold in every permission mode, a mode that skips
  permission checks included, except that a mod you installed can
  approve a call they would stop when no managed settings or Team or
  Enterprise login are in place; in a mode that skips permission checks
  every command they do not match runs without a prompt, the other
  spellings above included.

  Setup refuses a project command, the test command in `.swd/project.md`
  included, whose first word is not a plain program name or path or is
  one of the programs it lists that run another command they are given,
  not every program that can run another command: read each project
  command's rules before you say yes.

## 0.10.0

- A conductor setting per project. Type `/swd:conductor opus` in a
  project to let Fable 5.2 or Opus 5.5 conduct its runs, and
  `/swd:conductor fable` (the default) for Fable 5.2 alone;
  `/swd:conductor` with no value shows the setting. Any other value is
  refused and stores nothing. The hook stores it only for a command
  you type, in `~/.claude/swd-conductor/`, one file per project named
  by a hash of the project's folder, and reads no file in your project
  to decide it. It applies in that folder and its `.swd/worktrees/`; a
  session started in a subfolder of the project has its own setting,
  `fable` until set. An entry the hook cannot read counts as `fable`.
- With nothing stored, or `fable`, the hook's reminder and its switch
  rule are as in 0.9.0. Under `opus` the reminder names both models and
  tells an Opus 5.5 principal to dispatch the Fable judge. Under `opus`
  a switch between Fable 5.2 and Opus 5.5 is allowed either way while
  swd mode is on, and a switch from either to any other model is
  cancelled, with its own message.
- `/swd:build` and `/swd:follow` no longer have `model: fable` and keep
  `effort: high`: the session's model conducts. The principal checks it
  against the models the reminder accepts, as before, and stops on any
  other, naming `/model fable` (or `/model opus` under `opus`). So with
  the default setting a session on another model is now stopped on the
  first turn, where 0.9.0 ran that turn on Fable 5.2.
- Preflight writes `Conductor: Fable 5.2` or `Conductor: Opus 5.5` in
  `decisions.md` after the first four lines, and the principal appends
  a new one whenever it finds itself on the other accepted model.
  `check_run.py --plan` and `--seal` report a run without one. Runs
  from before 0.10.0 have none and still check clean once finished.
- The Fable judge, a new agent (`swd:judge`). A principal on Opus 5.5
  dispatches it with `model: fable` and `effort: high`, before writing
  its own answer, on the plan (before the seal and after each
  amendment), on a ruling that touches a trust boundary, and on a
  ruling a builder or a checker disputes. The judge reads the run
  folder, runs nothing, and writes `reports/judge-<n>.md`, whose first
  line is its verdict. The principal records it as `Judge plan:` or
  `Judge ruling:` and follows it, records `Judge overruled:` with its
  reason when it does not, and records `Judge unreachable:` and judges
  alone when the dispatch fails or returns no verdict (a Fable quota
  that has run out among the reasons). `check_run.py --seal` refuses a
  plan whose last `Conductor:` line is not Fable 5.2 without a
  `Judge plan:` or `Judge unreachable:` line since the last seal; a
  seal with `plan.md` unchanged since the last one, such as after a
  change to `staffing.md` or `spec.md` alone, needs none. That check is
  a reminder, not proof: it reads lines the principal writes and cannot
  show the judge was dispatched.
- `/swd:queue` starts every run with the project's setting:
  `--model fable` as before, or `--model opus` under `opus`. It does not
  start on Fable 5.2 and fall back, because `--fallback-model` does not
  switch on a rate-limit or usage-limit error. It prints
  `starting with --model <model>: <item>` before each run, and its dry
  run shows `model: <model>`.
- `/swd:setup` also adds three deny rules, `Bash(python3 *swd-mode.*)`,
  `Bash(python *swd-mode.*)` and `Bash(py *swd-mode.*)`, so Claude Code
  refuses the plain ways of running the plugin's hook by name, even
  under the broad Python rules; in 0.9.0 an agent could pipe a forged
  event into the hook unprompted. A deny rule refuses the command; it
  does not ask. The rules name the file up to its dot, so the hook's
  compiled copy is refused too and a run folder named with `swd-mode`
  is not caught. They are not a hard boundary: they match command
  text, so they do not stop the name in another letter case on a file
  system that ignores case, the name written another way, such as part
  of it quoted or given through a shell variable, a shell wildcard, or
  code a run executes by design, such as its tests, and a session in a
  mode that skips permission checks is protected by no rule. Whether
  another allowed command can run the hook, such as `find -exec` or a
  git alias, has not been checked. Setup keeps every rule
  already there and removes none. Run `/swd:setup` again after
  updating; until you do, `/swd:queue` sends you there.
- `dashboard.html` shows each task's model and effort from
  `staffing.md`, the model and effort of the reviews and the final
  check, and the conductor's model from the last `Conductor:` line.
  A run without them still gets its page, with that model left out.

## 0.9.0

- The plugin runs on native Windows, with Git for Windows (Claude Code
  started from PowerShell or CMD, not WSL): Claude Code runs the hooks
  and the team's commands in Git Bash. The test suite is set to run on
  Windows in CI; nobody on the team has run it on a Windows machine yet, so a real
  Claude Code session there is still to be tried.
- The hooks start Python through `scripts/swd-python.sh`, run as
  `sh <path>`. It tries `python3`, `python`, then `py -3`, and skips
  the Microsoft Store stub and any Python older than 3.9. It looks only
  in absolute folders on the PATH: empty and relative `PATH` entries
  are ignored, so a `python` in a cloned project is never run as the
  hook's Python (a Python reachable only through an entry starting with
  a literal `~` is no longer found). On Windows it also looks in the
  per-user folders winget's Python installs to. With no Python, every
  prompt gets a one-line notice naming `/swd:setup`, and no prompt,
  command or model switch is blocked.
- Looking for Python never installs it: the launcher starts every
  Python it tries with `PYTHON_MANAGER_AUTOMATIC_INSTALL=false` and
  without `PYLAUNCHER_ALLOW_INSTALL` or `PYLAUNCHER_ALWAYS_INSTALL`, so
  the Python install manager on Windows does not install a runtime on
  its own.
- Python is installed only after you say yes. `/swd:setup`,
  `/swd:build`, `/swd:follow` and `/swd:queue` first run
  `sh <plugin>/scripts/swd-python.sh check`. When Python is missing on
  Windows with winget, `/swd:setup` asks, naming the winget command and
  that it accepts the package's license agreements, and installs Python
  3.13 only on your own yes typed in the conversation, then checks that
  Python runs. An unattended run stops instead. On macOS and Linux it
  prints the command for your package manager and installs nothing.
  `/swd:on` says when Python is missing.
- The playbooks run every script as `<python> <plugin>/scripts/...`,
  with the Python `check` found, and tell the principal to use the Bash
  tool, never PowerShell, with forward slashes in paths.
  `scripts/swd-log.py` replaces `swd-log.sh`, which is removed. The
  watch script is run as `sh <plugin>/scripts/swd-watch.sh <run>`.
- `/swd:setup` writes rules for `python3`, `python` and `py -3`, and two
  exact `sh` rules, for the Python check and the watch script, that
  name the installed version's folder. So run `/swd:setup` again after
  each plugin update. `sh` rules for older versions can stay in the
  settings file. `/swd:queue` counts a rule only when it is in the settings file
  exactly as printed, so after an update it sends you to `/swd:setup`.
  On Windows the rules use forward slashes and the `//c/...` form.
- `/swd:setup` no longer writes the 0.8.x rule `Bash(<plugin folder>/*)`
  (on macOS, for example,
  `Bash(/Users/you/.claude/plugins/cache/swd-agents/swd/*)`), but a
  settings file that already has it keeps it. It allows any command that
  starts with the plugin's folder, as broad as the Python rules: delete it
  from `.claude/settings.local.json`.
- Every script reads and writes text as UTF-8, whatever the system's
  code page. The test runner runs commands with Git's `sh` on Windows,
  the checker accepts `\` in file lists and CRLF line endings, and the
  dashboard keeps watching when Windows briefly locks the page.
  `.gitattributes` keeps every file LF on checkout.
- GitHub Actions (`.github/workflows/test.yml`) runs the suite on
  Windows, macOS and Linux, on Python 3.9 and 3.13, on every push and
  pull request.
- Not supported on Windows: the herdr watch panes, the end-to-end pilots
  (`tests/run_pilot.sh`), and `/swd:queue` with Claude Code installed by
  npm (`claude.cmd`); install Claude Code with the native installer for
  the queue.

## 0.8.3

- The principal runs on Fable 5.2, always. `/swd:build` and
  `/swd:follow` tell it to check which model it is on, only from its
  own system and session information, at the start of every turn and
  again before every action that changes anything outside its own
  reply, such as a dispatch, ruling, commit, merge, push, reply on a
  pull request or write to the run folder, since an automatic
  fallback can change the model in the middle of a turn. On any other
  model, or when it cannot tell, it does no principal work and changes
  nothing for the run outside its reply: it says which model it is on
  and that the run continues once you run `/model fable` and send a
  message, and stops. This replaces the gate's "the model is their
  choice".
- A `PreModelSwitch` hook cancels a switch away from Fable 5.2 while
  swd mode is on in the session, and says why; run `/swd:off` to
  switch anyway. A switch to Fable 5.2 is never cancelled. The hook
  reads no file in your project, so a repository you clone cannot
  lock your model or write into its message. It lets a switch through
  when it cannot read its input or cannot decide within 3 seconds; if
  it cannot start, or cannot finish, within Claude Code's 10-second
  timeout, Claude Code cancels the switch. If `/swd:off` cannot delete
  its flag file, it says so and names the file: delete it by hand, or
  start a new session (not a resumed one). Every automatic way off
  Fable 5.2 (an automatic fallback, a fallback model chain, a gateway
  model id the hook does not recognise) is covered by the principal's
  own check, not by the hook. Claude Code 2.1.321 or later is required
  (Fable 5.2 needs it).
- swd mode turns off only when "stop swd" or `/swd:off` is the whole
  message (letter case and spaces around it ignored). Before, the
  words anywhere in a message turned it off, and so did a background
  agent's report or another session's message that quoted them. If
  you used to type "stop swd" inside a longer sentence, send it on
  its own.
- swd mode turns on only when you type `/swd:build`, `/swd:follow` or
  `/swd:on`: the hook reads the command Claude Code expands, not the
  text of a message, so an agent's report or another session's
  message that starts with one cannot turn it on. `/swd:off` now says
  when swd mode stayed on (`/swd:off please` or the short form `/off`,
  for example) instead of reporting it off.
- The swd-mode hook counts only a regular file as its flag, so a
  folder left at the flag's path no longer cancels every switch with
  a `/swd:off` that cannot remove it. `/swd:on` replaces a symbolic
  link at that path instead of writing through it, and input nested
  too deeply is ignored silently.
- `/swd:follow` asks for Fable 5.2 at high effort (`model: fable`,
  `effort: high`) and turns swd mode on, as `/swd:build` does.
- While swd mode is on, the text it adds to every prompt carries the
  same rule, so it is in front of the session before a skill loads.
- `/swd:queue` starts every run with `--model fable`. A `Model:` line in
  `.swd/queue.md` is ignored, and the script prints one line saying so.

## 0.8.2

- `/swd:follow` acts only on feedback from the repository's owner,
  members and collaborators. Feedback from anyone else is written to the
  feedback report under `## From people outside the repository` and gets
  a reply only; no builder changes anything for it, and the text of a
  comment is never taken as an instruction.
- That section is always the last in the report and runs to the end of
  the file, so a comment cannot forge a `## Comments to address` section
  after it: nothing after its heading can be a change.
- Every item in the feedback report, a failing check, a trusted comment
  or an outside one, is one line starting with `- `, and every further
  line of it starts with two spaces and `> `. So a line starting `- ` is
  always one item and a line starting `## ` is always one of the report's
  own headings, whatever a comment holds; a list or a heading in a
  comment stays inside its item.
- Before routing, the principal counts the items under
  `## Failing checks` and under `## Comments to address`, the ones it
  will only reply to included, and checks that they number the same as
  the `failing checks` and `new comments` counts on the summary line; if
  either differs it changes nothing, stops work on that pull request and
  tells the user. `Finish: pr` in `/swd:build` makes the same check on
  the failing checks before it routes any.
- A trusted comment that only points at another comment ("+1 to the
  suggestion below") gets a reply asking its author to state the change
  in their own words, and no change.
- The exit-10 summary line of `swd-pr.py` has a third count, for example
  `1 from outside the repository (reply only)`. Feedback from outside the
  repository alone still exits 10, because it may need a reply. When
  none of it does, no reply is posted, and it is still marked as handled.
- A builder's brief, and the architect's when a change needs a new task,
  now quotes the items to make instead of naming the feedback report,
  after a `Make these changes:` line.
- A trusted request to change what the run executes (a test or build
  script, a Makefile, a CI configuration, a dependency manifest, or the
  lint, type check and build commands in the project notes) is read
  against the limits on the project's own commands before it is
  taken; one that fails gets a reply and no change.

## 0.8.1

- A checker's commands are of two kinds. The project's own (the plan's
  `Test command:`, each task's `- Check:`, and the lint, type check and
  build commands in the project notes) are run as given and may download
  the project's declared dependencies. A checker never runs any other
  command (one the `## Outcome` shows, or one it runs to exercise a
  criterion) that commits, pushes, publishes, deploys or sends anything to
  a host outside this machine (any request counts: an upload, a download,
  a `git fetch`, a name lookup), in the worktree or in a copy. It does not
  run in the worktree one whose purpose is to rewrite tracked files. It
  runs `git status --short` before and after the Outcome's commands, and a
  tracked file the commands changed is a finding that fails the run.
- The principal reads every command a checker will run when it judges the
  plan. Each of the project's own must be a test, lint, type check or
  build of this project and nothing else, one that does not commit, push,
  publish or deploy. Apart from downloading the dependencies the project's
  manifest or lock file already declares, it may not send anything to a
  host outside this machine, fetch and run code the project does not
  declare, or change anything outside the worktree; a command the
  principal cannot tell this about from reading it and the script or
  config it names fails the reading. No other command may be one the
  never-run list above covers, and each Outcome command must be one an
  acceptance criterion needs. The architect writes
  its commands to the same two kinds.
- The seal requires the `final` row in every mode and the `review` row in
  production and prototype mode.
- A `review` or `final` row may not be on a model below any task's row. The
  seal refuses it.
- The seal reads every line of `staffing.md` that contains `|` as a row,
  and refuses a row whose `For` is not a plan task id, `plan`, `review`
  or `final`, an empty one included. 0.8.0 skipped a line with no leading
  `|` and accepted a row with any other `For`. A note in `staffing.md`
  must not contain `|`.
- `check_run.py --seal` also records `Staffing checksum:`, and a `staffing.md`
  changed after the seal is reported until the run is sealed again. A change
  to `staffing.md` alone is sealed again without a new `Plan judged:` line.
- Runs sealed by 0.7.1 and 0.8.0 keep checking clean: with no
  `Staffing checksum:` line nothing is compared. A 0.8.0 run that is sealed
  again is held to the new rows, the floor and these row rules.

## 0.8.0

- Outcome-shaped plans: `plan.md` needs an `## Outcome` section showing the
  finished result as it will really appear, and every task an `- Outcome:`
  line. `check_run.py --plan` and `--seal` name what is missing.
- Runs from before 0.8.0 keep working: the check of a finished run
  does not ask a sealed run for `## Outcome` (a run never sealed is still
  held to it), so `/swd:follow` still works on the pull
  requests earlier versions opened. When such a run's plan is amended,
  the amendment adds the outcome, and the plan is judged and staffed
  before it is sealed again.
- QA compares the built result with the plan's `## Outcome`, and the quick-run
  reviewer does the same.
- `/swd:build` asks for Fable 5.2 at high effort. The pin lasts for the turn
  that runs it; `/model fable` keeps an interactive run on it.
- The principal judges the plan against the spec before the gate and records a
  `Plan judged:` line in `decisions.md`. The seal is refused without it, and
  an amended plan needs a new one before it is sealed again.
- The principal chooses the agent, model and effort for every task, review and
  final check, and writes them to `staffing.md`, shown at the gate. The seal
  is refused without a row for every task. The fixed model table is gone.
- `standards/models.md` is the standing rule for those choices, copied into
  each run's `standards.md`. It is replaced when Anthropic publishes newer
  guidance.
- The queue's `Model:` line no longer lowers a run's cost: the principal runs
  on Fable 5.2 whatever it says.

## 0.7.1

- Progress in the conversation: each time the principal logs an event, it
  also says one short line in the chat, with the tasks done out of the total,
  so a run can be followed in any host without the dashboard or herdr.

## 0.7.0

- Herdr desktop app: when `HC_TERMINAL_SOCKET` is set, `scripts/swd-watch.sh`
  starts the ledger and activity watchers as two terminals with `hc run`
  (labelled `swd=ledger` and `swd=activity`). The herdr pane path is unchanged.

## 0.6.0

- Recorded test evidence: builders run their check through
  `scripts/swd-test.py`, which records the real output and result. The run
  check requires a failing run recorded before a passing one for every
  task, so test-first can no longer be claimed after the fact.
- The test suite between waves and before final checks is run by that
  script, not by an agent. QA is dispatched once, for lint, type check,
  build and the acceptance criteria.
- `/swd:follow`: picks up the pull requests earlier runs opened, fixes
  failing checks and addresses review comments through the team, pushes,
  and replies on the pull request. A run that finishes with a pull request
  also waits up to ten minutes for its checks.
- `/swd:queue`: works through `.swd/queue.md` unattended, one run per item,
  including GitHub issues written as `#12`.

## 0.5.0

- Quick mode: a small, low-risk change in a project the team already knows
  takes a short path, with no architect, one builder, and one review that
  also runs the tests and the acceptance criteria.
- Project notes: `.swd/project.md` keeps the project's commands, layout and
  conventions from one run to the next.
- Findings backlog: defects the team sees and does not fix are collected in
  `.swd/findings.md`.
- `/swd:setup` adds the permission rules a run needs to the project's local
  settings, after showing them and asking.
- Agents give the shell one plain command per call and read files with the
  Read tool, so their commands are not held for approval.

## 0.4.0

- Housekeeping at the start of every run (`scripts/swd-clean.py`): removes
  the worktrees of finished and abandoned runs, and deletes `swd/` branches
  that are already merged, locally and on `origin`. A branch whose pull
  request was merged on GitHub counts as merged. Unfinished runs, worktrees
  with uncommitted changes and unmerged branches are kept and listed.

## 0.3.0

- A run now works in its own git worktree, `.swd/worktrees/<name>/`, on the
  branch `swd/<name>`. Your working copy stays on its branch and is not
  touched, and a run no longer needs a clean working tree.
- At the approval gate you choose how the run is delivered: merge into the
  base branch and push, push the branch and open a pull request, or leave
  the branch. The principal does it after the run passes, then removes the
  worktree and, after a merge, deletes the run's branch.
- `check_run.py --finish` checks that the delivery and clean-up happened.
- swd mode: `/swd:build` or the new `/swd:on` keeps the team on for the rest
  of the session, so later code-change requests go through it too. Say
  "stop swd" or run `/swd:off` to leave. New sessions start with it off.
- Agents run one plain shell command per call and retry a refused command
  in plain form before reporting a permission problem.
- QA's throwaway files go in `scratch/` inside the run folder.
- A defect the team sees in existing code and does not fix is recorded in
  `decisions.md` as a `Finding:`.
- Changed behaviour: the principal used to never merge or push. It now does
  so when, and only when, you choose that finish.

## 0.2.0

- The principal now proves a subagent can write files before starting a
  run, and stops with an explanation if the session's permission mode
  refuses.
- The approved plan is sealed with a checksum; a change to `plan.md` that
  was not sealed fails the run check.
- When a builder returns, the principal compares what changed with what
  the builder's report claims (`check_run.py --task`) and stops on any
  change no report accounts for.
- A dispatch refused by the permission system is a blocker and no longer
  counts as a fix attempt.
- The repository is now a Claude Code plugin marketplace. Install the plugin
  with `/plugin marketplace add parthadcdev/swd-agents` and
  `/plugin install swd@swd-agents`. `claude --plugin-dir` still works for a
  local checkout.
- The plugin manifest names its author.
