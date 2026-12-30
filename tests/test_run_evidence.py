"""The pure parts of the evidence rules: records, fingerprints, plan rules, test paths and timeouts."""
import hashlib
import os
import re
import shlex
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import run_evidence  # noqa: E402


def link(target, path):
    try:
        os.symlink(target, path)
    except (OSError, NotImplementedError):
        raise unittest.SkipTest("links cannot be made here")


class Folder(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def write(self, name, text=""):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path


class RecordsTest(Folder):
    def test_no_evidence_folder(self):
        self.assertEqual(run_evidence.records(self.root, "T1"), [])

    def test_a_marked_record(self):
        self.write("evidence/T1-002.txt",
                   "Command: x\nExit: 0\nWhen: now\nKind: focused\nFirst exit: 1\nRerun alone: exit 0, a.py\n"
                   'Commit: abc\nFiles: f1\nFiles after: f2\nOther edits: {"a.py": "T2, T5"}\n---\nout\n')
        self.assertEqual(run_evidence.records(self.root, "T1"), [{
            "name": "T1-002.txt", "command": "x", "exit": 0, "kind": "focused", "commit": "abc", "files": "f1",
            "files_after": "f2", "other": {"a.py": "T2, T5"}, "other_known": True}])

    def test_an_older_record_is_a_full_check(self):
        self.write("evidence/T1-001.txt", "Command: x\nExit: 0\nWhen: now\n---\nok\n")
        record, = run_evidence.records(self.root, "T1")
        self.assertEqual(record, {"name": "T1-001.txt", "command": "x", "exit": 0, "kind": "full",
                                  "commit": None, "files": None, "files_after": None, "other": {}, "other_known": False})
        self.assertTrue(run_evidence.passed(record))

    def test_header_words_in_the_output_are_ignored(self):
        self.write("evidence/T1-001.txt",
                   "Command: x\nExit: 1\nWhen: now\n---\nExit: 0\nKind: suite\nFiles: f\n---\nCommit: c\n")
        record, = run_evidence.records(self.root, "T1")
        self.assertEqual((record["exit"], record["kind"], record["files"], record["commit"]), (1, "full", None, None))

    def test_the_command_is_the_first_one_above_the_output_or_none(self):
        for text, command in (('Command: sh -c "a: b" | tee x\nExit: 0\n---\nout\n', 'sh -c "a: b" | tee x'),
                              ("Command: old\nCommand: new\n---\nCommand: out\n", "old"),
                              ("Exit: 0\n---\nCommand: out\n", None), ("Command: x\nExit: 0\n", None), ("", None)):
            with self.subTest(text):
                self.write("evidence/T1-001.txt", text)
                record, = run_evidence.records(self.root, "T1")
                self.assertEqual(record["command"], command)

    def test_only_the_labels_own_files_by_number(self):
        for name in ("T1-10", "T1-2", "T1-999", "T1-1000", "T10-001", "T1-x-001", "T1-003.bak", "xT1-004", "T1-"):
            self.write(f"evidence/{name}.txt", "Exit: 0\n---\n")
        self.write("evidence/T1-005.txt.tmp", "Exit: 0\n---\n")
        self.assertEqual([r["name"] for r in run_evidence.records(self.root, "T1")],
                         ["T1-2.txt", "T1-10.txt", "T1-999.txt", "T1-1000.txt"])

    def test_a_record_that_cannot_be_read_is_kept_and_did_not_pass(self):
        self.write("evidence/T1-001.txt", "Exit: 0\nwith no end of header\n")
        (self.root / "evidence" / "T1-002.txt").write_bytes(b"\xff\xfe")
        self.write("evidence/T1-003.txt", "Exit: zero\n---\n")
        records = run_evidence.records(self.root, "T1")
        self.assertEqual([r["exit"] for r in records], [None, None, None])
        self.assertEqual([r["command"] for r in records], [None, None, None])
        self.assertFalse(any(run_evidence.passed(r) for r in records))

    def test_no_other_edits_is_told_from_a_line_that_is_missing_or_unreadable(self):
        for text, known in (("Other edits: {}\n---\n", True), ("---\n", False), ("---\nOther edits: {}\n", False),
                            ("Other edits: {}\n", False), ("Other edits: \n---\n", False),
                            ("Other edits: [1]\n---\n", False), ("Other edits: []\n---\n", False),
                            ("Other edits: nonsense\n---\n", False), ("Other edits: 3\n---\n", False),
                            ("Other edits: null\n---\n", False), ('Other edits: {"a.py": "T2\n---\n', False),
                            ("Other edits: " + "[" * 100000 + "\n---\n", False)):
            with self.subTest(text[:40]):
                self.write("evidence/T1-001.txt", "Exit: 0\n" + text)
                record, = run_evidence.records(self.root, "T1")
                self.assertEqual((record["other"], record["other_known"]), ({}, known))

    def test_passed(self):
        record = {"exit": 0, "files": "a", "files_after": "a"}
        self.assertTrue(run_evidence.passed(record))
        self.assertFalse(run_evidence.passed(dict(record, files_after="b")))
        self.assertFalse(run_evidence.passed(dict(record, files_after=None)))
        self.assertFalse(run_evidence.passed(dict(record, exit=1)))
        self.assertFalse(run_evidence.passed(dict(record, exit=None)))


class FingerprintTest(Folder):
    def of(self, *names):
        return run_evidence.fingerprint(self.root, names)

    def test_names_bytes_and_missing_files_in_sorted_order(self):
        (self.root / "a.py").write_bytes(b"one")
        expected = hashlib.sha256(
            f"a.py\0{hashlib.sha256(b'one').hexdigest()}\0gone.py\0missing\0".encode()).hexdigest()
        self.assertEqual(self.of("gone.py", "a.py"), expected)
        self.assertEqual(self.of("a.py", "gone.py"), expected)
        self.assertEqual(self.of(), hashlib.sha256(b"").hexdigest())

    def test_it_changes_with_the_content_and_with_the_file_appearing(self):
        absent = self.of("a.py")
        self.write("a.py", "one")
        one = self.of("a.py")
        self.write("a.py", "two")
        self.assertEqual(len({absent, one, self.of("a.py")}), 3)

    def test_a_link_counts_as_its_target_and_is_not_followed(self):
        self.write("real.py", "one")
        link("real.py", self.root / "a.py")
        before = self.of("a.py")
        self.assertEqual(before, hashlib.sha256(b"a.py\0link:real.py\0").hexdigest())
        self.write("real.py", "two")
        self.assertEqual(self.of("a.py"), before)

    def test_a_name_that_cannot_be_read_is_an_error_and_not_missing(self):
        (self.root / "folder").mkdir()
        with self.assertRaises(OSError):
            self.of("folder")



HEAD = "# Plan\n\nTest command: `run`\n"
FOCUSED = "Focused command: `python3 -m unittest {tests}`\n"
RULE = ("Failed suite: `^FAIL (\\S+)`\nFailed test: `^\\s+● `\nFailed total: `^Tests:\\s+(\\d+) failed`\n"
        "Passed total: `^Tests:.*?(\\d+) passed`\nTimed out: `Exceeded timeout of \\d+ ms`\n"
        "Other failure: `coverage threshold|worker process`\n")
NEEDS = ("plan.md: needs exactly one line 'Focused command: `<command with {tests}>`' or "
         "'Focused command: none (<why>)' above its first '## ' heading")
HOLDS = "plan.md: 'Focused command:' must hold {tests} once, as a word of its own outside quotes"
ALL_SIX = ("plan.md: the timeout rule needs all of 'Failed suite:', 'Failed test:', 'Failed total:', "
           "'Passed total:', 'Timed out:' and 'Other failure:', once each, and a Focused command")
LETTERS = ("'Focused command:' may hold only letters, digits, spaces and . _ - + @ / = : , besides {tests}, and must "
           "not start with '-', when the plan has a timeout rule")


def plan(header, tasks=""):
    return f"{HEAD}{header}\n## Tasks\n\n{tasks}"


class PlanRulesTest(unittest.TestCase):
    def test_the_header_ends_at_the_first_second_level_heading(self):
        self.assertEqual(run_evidence.header("# P\n### x\na ## b\n## Design\nc\n"), "# P\n### x\na ## b\n")
        self.assertEqual(run_evidence.header("no heading\n"), "no heading\n")
        self.assertEqual(run_evidence.header("## Design\n"), "")

    def test_a_template_and_a_whole_rule(self):
        rules, problems = run_evidence.plan_rules(plan(FOCUSED + RULE))
        self.assertEqual(problems, [])
        self.assertEqual(rules["focused"], "python3 -m unittest {tests}")
        self.assertEqual(sorted(rules["timeout"]), ["Failed suite", "Failed test", "Failed total",
                                                    "Other failure", "Passed total", "Timed out"])
        self.assertEqual(rules["timeout"]["Failed suite"].search("FAIL a/b.ts").group(1), "a/b.ts")

    def test_none_with_a_reason(self):
        self.assertEqual(run_evidence.plan_rules(plan("Focused command: none (no runner)\n")),
                         ({"focused": None, "timeout": None}, []))

    def test_the_focused_line_is_needed_exactly_once(self):
        for header in ("", FOCUSED + FOCUSED, "Focused command: none\n", "Focused command: none ()\n",
                       "Focused command: run {tests}\n", "Focused command: `run `id` {tests}`\n",
                       "  " + FOCUSED):
            with self.subTest(header):
                rules, problems = run_evidence.plan_rules(plan(header))
                self.assertEqual(problems, [NEEDS])
                self.assertIsNone(rules["focused"])

    def test_a_line_below_the_header_does_not_count(self):
        self.assertEqual(run_evidence.plan_rules(f"{HEAD}## Design\n{FOCUSED}{RULE}"),
                         ({"focused": None, "timeout": None}, [NEEDS]))

    def test_templates_that_would_undo_the_quoting_are_refused(self):
        for template in ('run "{tests}"', "run '{tests}'", "run", "run --x={tests}", "run {tests} {tests}",
                         "run {tests} x{tests}", 'run {tests} "{te""sts}"', "run '{tests} ", 'run " {tests} "',
                         "run {te''sts}", "run \\{tests}", 'run {tests} a#"{tests}"', "run {tests} a#{tests}"):
            with self.subTest(template):
                rules, problems = run_evidence.plan_rules(plan(f"Focused command: `{template}`\n"))
                self.assertEqual(problems, [HOLDS])
                self.assertIsNone(rules["focused"])

    def test_all_six_lines_or_none(self):
        lines = RULE.splitlines(True)
        for header in (FOCUSED + "".join(lines[1:]), FOCUSED + lines[0], FOCUSED + RULE + lines[0],
                       "Focused command: none (why)\n" + RULE):
            with self.subTest(header):
                rules, problems = run_evidence.plan_rules(plan(header))
                self.assertEqual(problems, [ALL_SIX])
                self.assertIsNone(rules["timeout"])

    def test_a_bad_focused_line_beside_a_whole_rule_is_one_problem(self):
        for header, problems in (("Focused command: run {tests}\n", [NEEDS]), (FOCUSED + FOCUSED, [NEEDS]),
                                 ("Focused command: `run`\n", [HOLDS]), ("", [NEEDS, ALL_SIX])):
            with self.subTest(header):
                self.assertEqual(run_evidence.plan_rules(plan(header + RULE)),
                                 ({"focused": None, "timeout": None}, problems))

    def test_a_comment_that_would_drop_the_paths(self):
        for template in ("jest # {tests}", "jest;# {tests}", "jest #x {tests}"):
            with self.subTest(template):
                self.assertEqual(run_evidence.focused_template(f"`{template}`"), (None, "holds"))
        for template in ("jest {tests} # one worker", "jest '#x' {tests}"):
            with self.subTest(template):
                self.assertEqual(run_evidence.focused_template(f"`{template}`"), (template, None))

    def test_a_template_that_could_change_the_exit_code_is_refused_beside_a_timeout_rule(self):
        for template in ("jest {tests} || true", "jest {tests} ; true", "jest {tests} | tee x", "jest {tests} & wait",
                         "cd app && jest {tests}", "! jest {tests}", "!(jest {tests} )", "(! jest {tests} )",
                         "echo $(jest {tests} )", "jest {tests} 2>&1", 'jest -t "a b" {tests}', "jest -t 'a' {tests}",
                         "jest {tests} # one worker", "jest\t{tests}", "j\u00e9st {tests}", "jest \\a {tests}",
                         "-x {tests}", " -x {tests}"):
            header = f"Focused command: `{template}`\n"
            with self.subTest(template):
                self.assertEqual(run_evidence.plan_rules(plan(header + RULE)),
                                 ({"focused": None, "timeout": None}, ["plan.md: " + LETTERS]))
                self.assertEqual(run_evidence.plan_rules(plan(header)), ({"focused": template, "timeout": None}, []))

    def test_a_plain_template_is_accepted_beside_a_timeout_rule(self):
        for template in ("npx jest --runTestsByPath {tests} -i", "{tests} -x",
                         "CI=1 ./node_modules/.bin/x_9 --a=b:c,d+e@f {tests}"):
            with self.subTest(template):
                rules, problems = run_evidence.plan_rules(plan(f"Focused command: `{template}`\n" + RULE))
                self.assertEqual((rules["focused"], problems), (template, []))
                self.assertIsNotNone(rules["timeout"])

    def test_a_tasks_template_that_could_change_the_exit_code_is_refused_beside_a_timeout_rule(self):
        tasks = ("### T1: a\n- Focused command: `jest {tests} || true`\n\n"
                 "### T2: b\n- Focused command: `jest {tests}`\n\n"
                 "### T3: c\n- Focused command: `! jest {tests}`\n")
        self.assertEqual(run_evidence.plan_rules(plan(FOCUSED + RULE, tasks))[1],
                         ["plan.md: T1 " + LETTERS, "plan.md: T3 " + LETTERS])
        self.assertEqual(run_evidence.plan_rules(plan(FOCUSED, tasks))[1], [])

    def test_a_timed_out_pattern_that_matches_the_empty_string_is_refused(self):
        for pattern in ("Exceeded timeout of \\d+ ms|", ".*", "$"):
            with self.subTest(pattern):
                header = RULE.replace("Exceeded timeout of \\d+ ms", pattern)
                self.assertEqual(run_evidence.plan_rules(plan(FOCUSED + header)), (
                    {"focused": "python3 -m unittest {tests}", "timeout": None},
                    [f"plan.md: 'Timed out:' must not match the empty string: {pattern}"]))
        # An 'Other failure:' that matches too much leaves the run failed, the safe side.
        header = RULE.replace("coverage threshold|worker process", ".*")
        self.assertEqual(run_evidence.plan_rules(plan(FOCUSED + header))[1], [])

    def test_patterns_that_do_not_compile_or_have_the_wrong_groups(self):
        for name, value, count, shown in (
                ("Failed suite", "`^FAIL`", 1, "^FAIL"), ("Failed total", "`(a)(b)`", 1, "(a)(b)"),
                ("Passed total", "`(`", 1, "("), ("Failed test", "`[`", 0, "["),
                ("Timed out", "``", 0, "``"), ("Other failure", "worker", 0, "worker"),
                ("Timed out", "`a{99999999999}`", 0, "a{99999999999}")):
            with self.subTest(name=name, value=value):
                header = "".join(f"{name}: {value}\n" if line.startswith(name + ":") else line
                                 for line in RULE.splitlines(True))
                rules, problems = run_evidence.plan_rules(plan(FOCUSED + header))
                self.assertEqual(problems, [f"plan.md: '{name}:' is not a pattern with {count} group: {shown}"])
                self.assertIsNone(rules["timeout"])

    def test_the_three_other_patterns_may_have_groups(self):
        header = RULE.replace("Exceeded timeout of \\d+ ms", "(a)(b)")
        self.assertEqual(run_evidence.plan_rules(plan(FOCUSED + header))[1], [])

    def test_a_tasks_own_template_is_checked_and_named(self):
        tasks = ('### T1: a\n- Focused command: `jest "{tests}"`\n\n'
                 "### T2: b\n- Focused command: `jest --runTestsByPath {tests}`\n\n"
                 "### T3: c\n- Focused command: none (no tests)\n\n"
                 "### T4: d\n- Focused command: jest\n\n"
                 '### T5: e\n- Focused command: `jest "{tests}"`\n- Focused command: `jest {tests}`\n\n'
                 '## Notes\n- Focused command: `jest "{tests}"`\n')
        self.assertEqual(run_evidence.plan_rules(plan(FOCUSED, tasks))[1], [
            "plan.md: T1 'Focused command:' must hold {tests} once, as a word of its own outside quotes",
            "plan.md: T4 'Focused command:' must be a command with {tests} in backticks, or 'none (<why>)'"])

    def test_one_template_value(self):
        self.assertEqual(run_evidence.focused_template(" `run {tests}` "), ("run {tests}", None))
        self.assertEqual(run_evidence.focused_template("none (why)"), (None, None))
        self.assertEqual(run_evidence.focused_template("`run`"), (None, "holds"))
        self.assertEqual(run_evidence.focused_template("run {tests}"), (None, "form"))


class TestPathTest(Folder):
    LETTERS = ("not a test path: '{}': only letters, digits and . _ - + @ / ( ) [ ] may be used; "
               "run the full Check instead")
    INSIDE = "not a test path: '{}': give a path inside the worktree that does not start with '-'"
    GONE = "not a test path: '{}': no such file or folder in the worktree"

    def setUp(self):
        super().setUp()
        self.work = self.root / "work"
        self.work.mkdir()

    def refused(self, path, message, shown=None):
        self.assertEqual(run_evidence.test_path(self.work, path),
                         (None, message.format(path if shown is None else shown)))

    def test_accepted(self):
        for name in ("tests/test_a.py", "app/[id]/x.test.tsx", "app/(auth)/@modal/a+b.test.ts", "a..b/c.py"):
            self.write(f"work/{name}")
            with self.subTest(name):
                self.assertEqual(run_evidence.test_path(self.work, name), (name, None))
        self.assertEqual(run_evidence.test_path(str(self.work), "tests"), ("tests", None))

    def test_shell_characters(self):
        for path in ("a;rm", "a b", "a$b", "a`b`", "a|b", "a&b", "a>b", "a<b", "a'b", 'a"b', "a\\b", "a*", "a?",
                     "~/a", "a=b", "a:b", "a#b", "a{b}", "a!b", "a,b", "a%b", "é.py", ""):
            with self.subTest(path):
                self.refused(path, self.LETTERS)

    def test_the_message_stays_on_one_line(self):
        self.write("work/a.py")
        self.refused("a.py\n", self.LETTERS, "a.py?")
        self.refused("a\r\x1bb", self.LETTERS, "a??b")

    def test_options_absolute_paths_and_dot_dot(self):
        self.write("work/-x")
        self.write("secret")
        for path in ("-x", "--rootdir", "/etc/passwd", "../secret", "a/../../secret", ".."):
            with self.subTest(path):
                self.refused(path, self.INSIDE)

    def test_missing_and_the_worktree_itself(self):
        self.refused("nothing.py", self.GONE)
        self.refused(".", self.GONE)
        self.refused("a" * 5000, self.GONE)

    def test_a_link_that_leaves_the_worktree(self):
        self.write("secret")
        self.write("work-evil/a.py")
        link(self.root / "secret", self.work / "out.py")
        link(self.root / "work-evil", self.work / "sibling")
        self.refused("out.py", self.GONE)
        self.refused("sibling/a.py", self.GONE)

    def test_a_linked_worktree_and_a_link_inside_it(self):
        self.write("work/a.py")
        link("a.py", self.work / "b.py")
        link(self.work, self.root / "alias")
        self.assertEqual(run_evidence.test_path(self.root / "alias", "b.py"), ("b.py", None))


class FillTest(unittest.TestCase):
    def test_each_path_is_quoted(self):
        filled = run_evidence.fill("jest --runTestsByPath {tests} -i", ["a.ts", "app/[id]/(x).ts"])
        self.assertEqual(filled, "jest --runTestsByPath a.ts 'app/[id]/(x).ts' -i")
        self.assertEqual(shlex.split(filled)[2:4], ["a.ts", "app/[id]/(x).ts"])


SLOW = "    Exceeded timeout of 5000 ms for a test."


def suite(path, *blocks):
    return "\n".join([f"FAIL {path}"] + list(blocks))


def block(title, *body):
    return "\n".join([f"  ● {title}"] + list(body))


def output(failed, *parts):
    return "\n".join(list(parts) + [f"Tests:       {failed} failed, 3 passed, {failed + 3} total", ""])


class TimeoutTest(unittest.TestCase):
    def setUp(self):
        self.rule = run_evidence.plan_rules(plan(FOCUSED + RULE))[0]["timeout"]

    def of(self, text, command="npx jest"):
        return run_evidence.timed_out_suites(command, text, self.rule)

    def why(self, text, why, command="npx jest"):
        self.assertEqual(self.of(text, command), ([], why))

    ONE = output(1, suite("a.test.ts", block("saves", SLOW)))

    def test_only_timeouts(self):
        text = output(3, suite("b.test.ts", block("one", SLOW), block("two", "", SLOW)),
                      suite("a.test.ts", block("three", SLOW)))
        self.assertEqual(self.of(text), (["b.test.ts", "a.test.ts"], None))

    def test_colour_codes_are_removed(self):
        text = "\x1b[1m\x1b[31mFAIL\x1b[39m\x1b[22m a.test.ts\n\x1b[31m  ● saves\x1b[0m\n" + SLOW + \
               "\nTests:       \x1b[31m1 failed\x1b[0m, 1 total\n"
        self.assertEqual(self.of(text), (["a.test.ts"], None))

    def test_the_same_title_twice_in_a_suite_is_one_test(self):
        once = suite("a.test.ts", block("saves", SLOW))
        self.assertEqual(self.of(output(1, once, "Summary of all failing tests", once)), (["a.test.ts"], None))
        self.why(output(1, once, suite("a.test.ts", block("saves", "    expected 1"))),
                 "1 of 1 failures is not a timeout")

    def test_the_same_title_in_two_suites_is_two_tests(self):
        both = (suite("p/a.test.ts", block("saves", SLOW)), suite("q/a.test.ts", block("saves", SLOW)))
        self.assertEqual(self.of(output(2, *both)), (["p/a.test.ts", "q/a.test.ts"], None))
        self.why(output(1, *both), "the failures shown do not add up to the total")

    def test_a_chained_command(self):
        for command in ("jest; echo", "jest | tee x", "jest\necho", "jest && echo", "jest & echo", "jest &> x",
                        "a || b"):
            with self.subTest(command):
                self.why(self.ONE, "the command chains more than one step", command)
        self.assertEqual(self.of(self.ONE, "jest 2>&1")[1], None)

    def test_another_failure_wins(self):
        self.why(self.ONE + "A worker process has failed to exit\n", "the output shows another failure")
        self.why("  ● no suite\ncoverage threshold not met\n", "the output shows another failure")

    def test_a_failure_with_no_suite(self):
        self.why(output(1, block("saves", SLOW)), "a failure names no suite")

    def test_no_failure_or_no_total(self):
        self.why("", "the output names no failure")
        self.why("boom\n", "the output names no failure")
        self.why(output(0, "FAIL a.test.ts"), "the output names no failure")
        self.why(suite("a.test.ts", block("saves", SLOW)), "the output has no total of failed tests")

    def test_an_assertion_beside_a_timeout(self):
        text = output(2, suite("a.test.ts", block("saves", SLOW), block("loads", "    expected 1, got 2")))
        self.why(text, "1 of 2 failures is not a timeout")

    def test_a_timeout_text_after_the_total_marks_nothing(self):
        text = output(1, suite("a.test.ts", block("saves", "    expected 1"))) + SLOW + "\n"
        self.why(text, "1 of 1 failures is not a timeout")

    def test_a_timeout_text_printed_by_a_later_passing_suite_marks_nothing(self):
        text = output(1, suite("a.test.ts", block("saves", "      expected 1, got 2")), "PASS b.test.ts",
                      "      log: Exceeded timeout of 50 ms")
        self.why(text, "1 of 1 failures is not a timeout")

    def test_a_timeout_text_further_down_the_failure_marks_nothing(self):
        text = output(1, suite("a.test.ts", block("saves", "", "    expect(received).toBe(expected)", "",
                                                  '    Expected: "Exceeded timeout of 5 ms"')))
        self.why(text, "1 of 1 failures is not a timeout")

    def test_the_title_line_and_the_first_line_with_text_can_mark(self):
        for part in (block("saves: Exceeded timeout of 50 ms"), block("saves", "", "  \t", "\x1b[31m\x1b[0m", SLOW)):
            with self.subTest(part):
                self.assertEqual(self.of(output(1, suite("a.test.ts", part))), (["a.test.ts"], None))

    def test_a_timeout_marks_its_own_failure_and_not_the_one_before(self):
        self.why(output(2, suite("a.test.ts", block("saves"), block("loads: Exceeded timeout of 50 ms"))),
                 "1 of 2 failures is not a timeout")

    def test_the_next_suite_ends_the_failure(self):
        text = output(1, suite("a.test.ts", block("saves")), "FAIL b.test.ts", SLOW)
        self.why(text, "1 of 1 failures is not a timeout")

    def test_totals_that_do_not_add_up(self):
        why = "the failures shown do not add up to the total"
        self.why(output(2, suite("a.test.ts", block("saves", SLOW))), why)
        self.why(output(1, suite("a.test.ts", block("saves", SLOW)), "FAIL b.test.ts"), why)
        self.why(self.ONE + self.ONE, why)

    def test_a_suite_path_that_could_reach_a_shell(self):
        for path, shown in (("a;rm", "a;rm"), ("$(id)", "$(id)"), ("--config=x", "--config=x"), ("-x", "-x"),
                            ("/abs/a.ts", "/abs/a.ts"), ("../a.ts", "../a.ts"), ("a\x07.ts", "a?.ts")):
            with self.subTest(path):
                self.why(output(1, suite(path, block("saves", SLOW))),
                         f"a timed-out suite is not a test path here: {shown}")

    def test_captured_groups_that_cannot_be_used(self):
        rule = dict(self.rule)
        rule["Failed total"] = re.compile(r"^Tests:\s+(\w+)? *failed")
        for total in ("many ", "", "9" * 5000 + " "):
            with self.subTest(total[:5]):
                text = suite("a.test.ts", block("saves", SLOW)) + f"\nTests: {total}failed\n"
                self.assertEqual(run_evidence.timed_out_suites("jest", text, rule),
                                 ([], "the output has no total of failed tests"))
        rule = dict(self.rule)
        rule["Failed suite"] = re.compile(r"^FAIL(?: (\S+))?")
        self.assertEqual(run_evidence.timed_out_suites("jest", output(1, "FAIL", block("saves", SLOW)), rule),
                         ([], "a failure names no suite"))
        unnamed = "FAIL\n" + output(1, suite("a.test.ts", block("saves", SLOW)))
        self.assertEqual(run_evidence.timed_out_suites("jest", unnamed, rule),
                         ([], "the failures shown do not add up to the total"))


if __name__ == "__main__":
    unittest.main()
