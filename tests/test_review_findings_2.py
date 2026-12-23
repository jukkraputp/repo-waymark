"""Regression tests for the second code review of 0.2.0. Each one failed on the reviewed commit."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

from helpers import SCRIPTS, WIKI_DIR, git, make_wiki, run_tool, subprocess_env
import maplib
import mapsearch
import prompt_hook
import wikilib as wl
import test_review_findings as first

ASK = "zebrafish quagga"


class Pointers(first.Repo):
    def one(self):
        lines = self.pointers(ASK)
        self.assertEqual(len(lines), 1, lines)
        return lines[0]

    def test_an_ancestor_ref_is_kept_when_the_checkout_dropped_the_symbol(self):
        self.file("a.py", "def old_name(): pass\n")
        self.commit()
        git(self.root, "branch", "rel")
        self.file("a.py", "def new_name(): pass\n")
        self.wiki("`rel:a.py` `old_name` — " + ASK)
        self.commit()
        self.assertEqual(self.one(), "`rel:a.py` `old_name` — " + ASK)

    def test_refs_cannot_leave_the_project_or_turn_into_another_ref(self):
        self.file("README.md", "x\n")
        self.file("sub/a.py", "def there(): pass\n")
        project = os.path.join(self.root, "sub")
        self.wiki("`HEAD:../README.md` — " + ASK, root=project)
        self.commit()
        self.assertIn("(not here now;", self.hook(ASK, cwd=project))
        self.wiki("`typo:a.py` `only_in_feature` — " + ASK, root=project)
        os.remove(os.path.join(project, "a.py"))
        self.assertIn("`typo:a.py` `only_in_feature` — %s (not here now;" % ASK, self.hook(ASK, cwd=project))

    def test_no_move_to_examples_comments_strings_or_lookalikes(self):
        decoys = {
            "docs/example.md": "```python\nclass Cart:\n    def total(self): pass\n```\n",
            "notes.py": '"""\nclass Cart:\n    def total(self): pass\n"""\n',
            "old.ts": "// class Cart {\n//   total(): number { return 1; }\n// }\n",
            "nested.py": "class Cart:\n    class Inner:\n        def total(self): pass\n",
            "sub.ts": "class Order extends Cart {\n  total(): number {\n    return 1;\n  }\n}\n",
            "gen.go": "func (r *Order[Cart]) Total() int {\n\treturn 1\n}\n",
        }
        self.wiki("`gone.py` `Cart.total` — " + ASK)
        for name, text in decoys.items():
            with self.subTest(name):
                self.file(name, text)
                self.commit()
                self.assertIn("`gone.py` `Cart.total` — %s (not here now;" % ASK, self.one())
                git(self.root, "rm", "--quiet", "-f", name)
        self.file("real.ts", "export class Cart {\n  total(\n    x: number,\n  ): number {\n    return 1;\n  }\n}\n")
        self.commit()
        self.assertIn("`real.ts` `Cart.total`", self.one())

    def test_the_file_name_does_not_stand_in_for_a_class(self):
        self.file("Payment.java", "class Payment {\n}\nclass Fake {\n  int pay() {\n    return 1;\n  }\n}\n")
        self.file("alt.java", "class Payment {\n  int pay() {\n    return 2;\n  }\n}\n")
        self.wiki("`old/Payment.java` `Payment.pay` — " + ASK)
        self.commit()
        self.assertIn("`alt.java` `Payment.pay`", self.one())

    def test_a_rename_needs_git_evidence_not_a_shared_name(self):
        self.file("tools/map.py", "".join("line%d = %d\n" % (i, i) for i in range(30)))
        self.wiki("`tools/map.py` — " + ASK)
        self.commit()
        git(self.root, "checkout", "--quiet", "-b", "side")
        self.file("tests/map.py", "unrelated = 1\n")
        git(self.root, "mv", "tools/map.py", "commands.py")
        self.assertIn("`commands.py` — %s (was `tools/map.py`" % ASK, self.one())   # staged
        self.commit()
        self.file("more.py", "x = 1\n")
        self.commit()
        self.assertIn("`commands.py` — ", self.one())   # and from history
        git(self.root, "rm", "--quiet", "commands.py")
        self.commit()
        self.assertEqual(self.one(), "`main:tools/map.py` — " + ASK)

    def test_module_qualified_names_and_symlinks(self):
        self.file("src/bridge.py", "import client\nclient.connect()\n")
        self.file("new/client.py", "def connect(): pass\n")
        self.wiki("`src/bridge.py` `client.connect` — " + ASK)
        self.commit()
        self.assertIn("defined in `new/client.py`", self.one())
        self.wiki("`gone/settings.py` `load_it` — " + ASK)
        (Path(self.root) / WIKI_DIR / "real.py").write_text("def load_it(): pass\n", encoding="utf-8")
        os.symlink(".claude/memory/real.py", os.path.join(self.root, "settings.py"))
        self.commit()
        self.assertIn("(not here now;", self.one())

    def test_a_trap_missing_from_the_checkout_is_dropped_without_git(self):
        self.file("old.py", "def parse_map(): pass\n")
        self.file("live.py", "x = 1\n")
        self.wiki("Trap: `old.py` `parse_map` — old", "`live.py` — parse map")
        self.commit()
        os.remove(os.path.join(self.root, "old.py"))
        self.assertEqual(self.pointers("parse_map"), ["`live.py` — parse map"])

    def test_relocation_work_is_bounded(self):
        self.wiki(*["`gone%d.py` `Cart.total` — %s" % (i, ASK) for i in range(12)])
        self.commit()
        calls = []
        real = wl.Git.run
        with mock.patch.object(wl.Git, "run", lambda git_, *a, **k: calls.append(a[0]) or real(git_, *a, **k)):
            prompt_hook._pointer_lines(self.root, wl.config_for(self.root), ASK, 90)
        self.assertLessEqual(calls.count("grep"), 1, calls)
        self.assertLess(len(calls), 40, calls)

    def test_the_page_is_named_when_its_pointer_does_not_fit(self):
        self.file("a.py", "class Git:\n    def run(self): pass\n")
        self.wiki("`a.py` `Git.run` — x", index="topic · Keywords: REF-471")
        self.assertIn("t.md", self.hook("REF-471 Git.run", WAYMARK_HOOK_WHERE_CHARS=5))


class Words(first.Search):
    # Only the tests below; the inherited ones run in their own module.
    test_exact_qualified_names = test_thai_filler_and_page_titles_do_not_qualify = None
    test_repository_workflow_phrases = test_lookup_prints_only_the_bullets_that_match_one_word = None

    def test_thai_operations_and_compounds(self):
        bullets = self.load("`a.py` `add` — เพิ่มสินค้า", "`b.py` `remove` — ลบสินค้า", "`c.py` `address` — ที่อยู่", "`d.py` `checkin` — เช็คอิน",
                            "`e.py` `score` — คะแนนสะสม", "`f.py` `reset` — ลืมรหัสผ่าน", "`g.py` `refund` — โอนเงิน ถอนเงิน คืนเงิน")
        for prompt, want in (("ลบสินค้า", ["remove"]), ("อยากลบสินค้าครับ", ["remove"]), ("ที่อยู่", ["address"]), ("เช็คอิน", ["checkin"]),
                             ("ดูคะแนนสะสมหน่อย", ["score"]), ("ผ่าน", []), ("หาเงิน", []), ("ลืมรหัสผ่านทำยังไง", ["reset"])):
            with self.subTest(prompt=prompt):
                self.assertEqual(self.found(bullets, prompt), want)

    def test_names_that_look_like_files_and_conflicting_owners(self):
        bullets = self.load("`a.py` `Client.go` — x", "`b.py` `X.json` — y", "`c.py` `Admin.Client.run` — z")
        for prompt, want in (("Client.go()", ["Client.go"]), ("X.json", ["X.json"]), ("Client.run", ["Admin.Client.run"]),
                             ("Admin.Client.run", ["Admin.Client.run"]), ("Public.Client.run", [])):
            with self.subTest(prompt=prompt):
                self.assertEqual(self.found(bullets, prompt), want)

    def test_workflow_phrases_are_judged_per_bullet(self):
        bullets = self.load("`g.py` `sync` — sync pull request", "`c.py` `merge_cookies` — combines session and request cookies",
                            "`h.py` `set_timeout` — change the request timeout")
        self.assertEqual([s for s in self.found(bullets, "merge the pull request") if s != "sync"], [])
        self.assertEqual(self.found(bullets, "change request timeout")[:1], ["set_timeout"])

    def test_lookup_shows_the_bullet_behind_the_match_beside_a_trap(self):
        self.root = None
        import tempfile
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        make_wiki(d.name, {"t.md": "# T\n\n<!-- wiki-map v1 -->\n## Where to look\n\n- Trap: `a.py` — request timeout payment\n- `b.py` — process timeout\n"},
                  "- [T](t.md) — x\n")
        self.assertIn("process timeout", run_tool("lookup.py", "payment timeout", cwd=d.name).stdout)


class Snapshots(unittest.TestCase):
    def same(self, before, after, symbol, path):
        a, b = maplib.definition(before, symbol, path), maplib.definition(after, symbol, path)
        self.assertIsNotNone(a)
        return a == b

    def test_a_sibling_does_not_change_the_last_method(self):
        before = "class Cart {\n  int total() {\n    return 1;\n  }\n}\n"
        after = "class Cart {\n  int total() {\n    return 1;\n  }\n\n  int size() {\n    return 2;\n  }\n}\n"
        self.assertTrue(self.same(before, after, "Cart.total", "Cart.java"))

    def test_decorators_across_comments_and_blank_lines(self):
        for gap in ("# note\n", "\n"):
            text = "@app.get('/%s')\n" + gap + "def handler():\n    return 1\n"
            with self.subTest(gap=gap):
                self.assertFalse(self.same(text % "old", text % "new", "handler", "a.py"))

    def test_owner_is_the_immediate_one(self):
        text = "class A:\n    def run(self): return 1\nclass B:\n    def run(self): return %d\n"
        self.assertFalse(self.same(text % 1, text % 2, "B.run", "B.py"))
        self.assertTrue(self.same(text % 1, text % 2, "A.run", "B.py"))
        self.assertIsNone(maplib.definition("class Outer:\n    class Inner:\n        def run(self): pass\n", "Outer.run", "a.py"))


class Counting(first.Learning):
    for _name in [n for n in dir(first.Learning) if n.startswith("test_")]:
        locals()[_name] = None

    def rows(self):
        state = list(Path(self.tmp).glob("waymark-learn-*/s.jsonl"))
        return [json.loads(l) for l in state[0].read_text(encoding="utf-8").splitlines()] if state else []

    def test_patterns_and_option_values_are_never_recorded(self):
        self.file("README.md", "x\n")
        self.file("auth", "x\n")
        for command in ("rg -e README.md %s", "rg -C 2 auth %s", "grep -rn -e README.md %s", "grep -A3 README.md %s", "rg -g README.md auth %s"):
            self.tool("Bash", command=command % self.tmp)
        for row in self.rows():
            self.assertEqual(row["f"], [self.tmp], row)

    def test_quoted_operators(self):
        import learn_hook
        wiki = os.path.join(self.root, ".claude/memory")
        self.assertEqual(learn_hook.classify_command("rg 'foo|bar' .claude/memory", self.root), [("s", [wiki])])
        self.assertEqual([k for k, _ in learn_hook.classify_command("cat src/a.py | grep '=>'", self.root)], ["r"])
        self.assertEqual(learn_hook.classify_command("rg 'unbalanced", self.root), [])

    def test_tee_and_heredoc_redirects_are_edits(self):
        import learn_hook
        a = os.path.join(self.root, "src/a.py")
        for command in ("tee src/a.py <<'EOF'\nit's\nEOF", "cat <<EOF > src/a.py\nx\nEOF", "cat <<'EOF' >src/a.py\nx\nEOF"):
            with self.subTest(command=command):
                self.assertEqual(learn_hook.classify_command(command, self.root), [("e", [a])])

    def test_harness_turns_do_not_reset_and_late_agents_do_not_count(self):
        for _ in range(5):
            self.tool("Grep", pattern="x")
        self.read()
        self.send("prompt_hook.py", hook_event_name="UserPromptSubmit", prompt="<task-notification>\nx\n</task-notification>")
        self.assertIsNotNone(self.stop())
        for _ in range(5):
            self.tool("Grep", pattern="x", agent_id="late", prompt_id="old")
        self.read("src/b.py", agent_id="late", prompt_id="old")
        self.assertIsNone(self.stop(prompt_id="new"))

    def test_existing_state_files_become_private(self):
        folder = Path(self.tmp) / ("waymark-learn-%d" % os.getuid())
        folder.mkdir()
        (folder / "s.jsonl").write_text("", encoding="utf-8")
        os.chmod(folder / "s.jsonl", 0o644)
        self.read()
        self.assertEqual((folder / "s.jsonl").stat().st_mode & 0o777, 0o600)

    def test_a_first_bullet_can_be_checked_before_its_page_exists(self):
        import learn_hook
        reason = learn_hook.build_reason(6, ["a.py"], [], self.root, ".claude/memory", "")
        skill = (SCRIPTS.parent / "skills/learn/SKILL.md").read_text(encoding="utf-8")
        for text in (reason, skill):
            self.assertRegex(text, r"without `--page`")


class Benchmark(unittest.TestCase):
    def test_trap_only_symbols_are_not_answers(self):
        sys.path.insert(0, str(SCRIPTS.parent / "benchmarks"))
        self.addCleanup(sys.path.remove, str(SCRIPTS.parent / "benchmarks"))
        import retrieval
        self.assertNotIn(("adapters.py", "HTTPAdapter.get_connection"), retrieval.mapped_symbols())
        self.assertIn(("adapters.py", "HTTPAdapter.send"), retrieval.mapped_symbols())


if __name__ == "__main__":
    unittest.main()
