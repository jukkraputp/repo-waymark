"""Regression tests for the code review of 0.2.0. Each one failed on the reviewed commit."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from helpers import PAGE, SCRIPTS, WIKI_DIR, git, init_git, make_wiki, run_tool, subprocess_env
import learn_hook
import maplib
import mapsearch
import wikilib as wl


class Repo(unittest.TestCase):
    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp())
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        init_git(self.root)

    def file(self, name, text, root=None):
        path = Path(root or self.root) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def wiki(self, *bullets, index="topic", root=None):
        page = "# T\n\n<!-- wiki-map v1 -->\n## Where to look\n\n" + "".join("- %s\n" % b for b in bullets)
        make_wiki(root or self.root, {"t.md": page}, "- [T](t.md) — %s\n" % index, {"main_ref": "main"})

    def commit(self, message="c"):
        git(self.root, "add", "-A")
        git(self.root, "commit", "--quiet", "-m", message)

    def hook(self, prompt, cwd=None, **env):
        run = run_tool("prompt_hook.py", prompt, cwd=cwd or self.root, **env)
        self.assertEqual(run.returncode, 0, run.stderr)
        return run.stdout

    def pointers(self, prompt):
        return [l for l in self.hook(prompt).split("\n") if l.startswith(("`", "trap: "))]


class Pointers(Repo):
    def test_explicit_ref_is_checked_before_the_checkout(self):
        self.file("a.py", "def other(): pass\n")
        self.commit()
        git(self.root, "checkout", "--quiet", "-b", "feat")
        self.file("a.py", "def only_there(): pass\n")
        self.commit()
        git(self.root, "checkout", "--quiet", "main")
        self.wiki("`feat:a.py` `only_there` — zebrafish quagga")
        self.assertEqual(self.pointers("zebrafish quagga"), ["`feat:a.py` `only_there` — zebrafish quagga"])
        git(self.root, "merge", "--quiet", "feat")
        self.assertEqual(self.pointers("zebrafish quagga"), ["`a.py` `only_there` — zebrafish quagga"])

    def test_a_move_needs_the_owner_not_just_the_file_name(self):
        self.file("lib/maps.py", "class Section:\n    def __init__(self): pass\n")
        self.file("lib/wiki.py", "class Git:\n    def __init__(self): pass\n")
        self.wiki("`old/maps.py` `Git.__init__` — zebrafish quagga")
        self.commit()
        self.assertIn("`lib/wiki.py` `Git.__init__`", self.hook("zebrafish quagga"))

    def test_checkout_rename_beats_the_old_path_on_main(self):
        self.file("old.py", "def pay(): pass\n")
        self.wiki("`old.py` `pay` — zebrafish quagga")
        self.commit()
        git(self.root, "checkout", "--quiet", "-b", "side")
        git(self.root, "mv", "old.py", "new.py")
        self.commit()
        self.assertIn("`new.py` `pay`", self.hook("zebrafish quagga"))

    def test_a_surviving_call_names_the_file_that_defines_it(self):
        self.file("a.py", "import b\nb.parse_map('x')\n")
        self.file("b.py", "def parse_map(x): pass\n")
        self.wiki("`a.py` `parse_map` — zebrafish quagga")
        self.commit()
        self.assertIn("defined in `b.py`", self.hook("zebrafish quagga"))

    def test_a_moved_file_must_exist_in_the_project_and_outside_the_wiki(self):
        self.file("new/config.py", "x = 1\n")
        self.file("wiki-only.txt", "x\n")
        self.wiki("`old/config.py` — zebrafish quagga", "`gone/t.md` — zebrafish quagga too")
        self.commit()
        os.remove(os.path.join(self.root, "new/config.py"))
        out = self.hook("zebrafish quagga")
        self.assertNotIn("`new/config.py`", out)
        self.assertNotIn("(was `gone/t.md`", out)
        os.symlink(os.path.join(self.tmp, "x"), os.path.join(self.root, "new/config.py"))
        self.assertNotIn("`new/config.py`", self.hook("zebrafish quagga"))

    def test_check_rejects_a_path_out_of_the_project(self):
        self.file("README.md", "x\n")
        project = os.path.join(self.root, "sub")
        self.file("sub/a.py", "x = 1\n")
        self.wiki("`a.py` — x", root=project)
        self.commit()
        run = run_tool("map.py", "--root", project, "check", "--", "- `../README.md` — docs", cwd=project)
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)

    def test_a_stale_trap_does_not_silence_a_live_bullet(self):
        self.file("pay.py", "def run(): pass\n")
        self.wiki("Trap: `gone.py` `process_payment` — old", "`pay.py` `run` — process payment")
        self.commit()
        self.assertEqual(self.pointers("process_payment"), ["`pay.py` `run` — process payment"])

    def test_exact_issue_key_still_finds_a_map_only_page(self):
        self.file("a.py", "x = 1\n")
        self.wiki("`a.py` — unrelated", index="topic · Keywords: REF-471")
        self.assertIn("t.md", self.hook("REF-471"))


class Search(unittest.TestCase):
    def load(self, *bullets, title="Topic"):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        filler = ["`f/x%d.py` `helper%d` — filler number %d" % (i, i, i) for i in range(min(6, 12 - len(bullets)))]
        page = "# %s\n\n<!-- wiki-map v1 -->\n## Where to look\n\n" % title + "".join("- %s\n" % b for b in list(bullets) + filler)
        make_wiki(d.name, {"t.md": page}, "- [T](t.md) — x\n")
        return mapsearch.load(d.name, wl.config_for(d.name))

    def found(self, bullets, prompt):
        return [b.entry.symbol for b in mapsearch.search(bullets, prompt, 4)]

    def test_exact_qualified_names(self):
        bullets = self.load("`a.py` `Git.run` — bounded subprocess", "`b.py` `Client.get` — x", "`c.py` `A.run` — y")
        for prompt, symbol in (("Git.run", "Git.run"), ("แก้ Git.run ให้หน่อย", "Git.run"), ("fix Client.get()", "Client.get"),
                               ("A.run", "A.run")):
            with self.subTest(prompt=prompt):
                self.assertEqual(self.found(bullets, prompt), [symbol])
        self.assertEqual(self.found(bullets, "open README.md on github.com"), [])

    def test_thai_filler_and_page_titles_do_not_qualify(self):
        bullets = self.load("`a.py` `t` — ช่วยแก้ timeout หน่อย", "`b.py` `pay` — จ่ายเงินไม่ผ่าน?", "`c.py` `cancel` — ยกเลิกการจอง: คืนเงิน",
                            title="ระบบขายของ")
        for prompt, want in (("แปลข่าวหน่อย", []), ("ระบบขายของ", []), ("ช่วยแก้ให้หน่อยครับ", []), ("จ่ายเงินไม่ผ่าน", ["pay"]),
                             ("ช่วยดูที ลูกค้าจ่ายเงินไม่ผ่านครับ", ["pay"]), ("อยากยกเลิกการจอง", ["cancel"])):
            with self.subTest(prompt=prompt):
                self.assertEqual(self.found(bullets, prompt), want)

    def test_repository_workflow_phrases(self):
        bullets = self.load("`c.py` `merge_cookies` — combines session and request cookies", "`s.py` `merge_setting` — per-request over session")
        for prompt in ("merge the pull request", "reply to the merge request", "ช่วย merge pull request นี้ให้ด้วย"):
            with self.subTest(prompt=prompt):
                self.assertEqual(self.found(bullets, prompt), [])
        own = self.load("`gh.py` `sync` — pull request sync")
        self.assertEqual(self.found(own, "pull request sync is slow"), ["sync"])

    def test_lookup_prints_only_the_bullets_that_match_one_word(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        make_wiki(d.name, {"t.md": "# T\n\n<!-- wiki-map v1 -->\n## Where to look\n\n- `a.py` — request timeout\n- `b.py` — cookies\n- `c.py` — colours\n"},
                  "- [T](t.md) — x\n")
        out = run_tool("lookup.py", "timeout", cwd=d.name).stdout
        self.assertIn("request timeout", out)
        self.assertNotIn("cookies", out)


class Definitions(unittest.TestCase):
    def changed(self, before, after, symbol, path="a.py"):
        a, b = maplib.definition(before, symbol, path), maplib.definition(after, symbol, path)
        return a is not None and b is not None and a != b

    def test_the_named_owner_is_compared(self):
        text = "class A:\n    def run(self):\n        return %d\n\nclass B:\n    def run(self):\n        return %d\n"
        self.assertTrue(self.changed(text % (1, 1), text % (1, 2), "B.run"))
        self.assertFalse(self.changed(text % (1, 1), text % (2, 1), "B.run"))
        self.assertFalse(self.changed(text % (1, 1), text % (1, 2), "run"))   # ambiguous: no verdict

    def test_languages(self):
        cases = {
            "dart": ("void main() {\n  total();\n}\n\nclass Cart {\n  int total() {\n    return %d;\n  }\n}\n", "Cart.total"),
            "dart async": ("class Api {\n  Future<List<Item>> load(String id) async {\n    return %d;\n  }\n}\n", "Api.load"),
            "dart getter": ("class Api {\n  int get size => %d;\n}\n", "Api.size"),
            "typescript": ("pay();\n\nexport function pay(): number {\n  return %d;\n}\n", "pay"),
            "typescript method": ("class Shop {\n  async pay(x: number): Promise<number> {\n    return %d;\n  }\n}\n", "Shop.pay"),
            "typescript arrow": ("export const pay = (x: number) => {\n  return %d;\n};\n", "pay"),
            "go": ("func main() {\n\tc.Total()\n}\n\nfunc (c *Cart) Total() int {\n\treturn %d\n}\n", "Cart.Total"),
            "luau": ("local M = {}\nfunction M.total(x: number)\n\treturn %d\nend\nreturn M\n", "M.total"),
            "java": ("class Cart {\n  public int total() {\n    return %d;\n  }\n}\n", "Cart.total"),
            "rust": ("impl Cart {\n    pub fn total(&self) -> u32 {\n        %d\n    }\n}\n", "Cart.total"),
            "python constant": ("ROWS = {\n    'a': %d,\n}\n", "ROWS"),
        }
        ends = {"dart": "dart", "typescript": "ts", "go": "go", "luau": "luau", "java": "java", "rust": "rs", "python": "py"}
        for name, (text, symbol) in cases.items():
            with self.subTest(name):
                path = "a." + ends[name.split()[0]]
                self.assertIsNotNone(maplib.definition(text % 1, symbol, path))
                self.assertTrue(self.changed(text % 1, text % 2, symbol, path))

    def test_decorators_belong_to_the_definition(self):
        text = "@app.get('/%s')\ndef handler():\n    return 1\n"
        self.assertTrue(self.changed(text % "old", text % "new", "handler"))
        long = "@app.get(\n    '/%s',\n)\ndef handler():\n    return 1\n"
        self.assertTrue(self.changed(long % "old", long % "new", "handler"))

    def test_a_call_is_not_a_definition(self):
        for path, text in (("a.ts", "return total(1);\n"), ("a.ts", "await total(1);\n"), ("a.py", "x = total(1)\n"), ("a.go", "if total(1) {\n}\n"),
                           ("a.py", "from a import total\n"), ("a.dart", "test('x', () {\n  total();\n});\n"), ("a.kt", "total(1) {\n}\n"),
                           ("a.txt", "def total(): pass\n")):
            with self.subTest(text=text):
                self.assertIsNone(maplib.definition(text, "total", path))


class Learning(Repo):
    def setUp(self):
        super().setUp()
        self.file("src/a.py", "def a(): pass\n")
        self.file("src/b.py", "def b(): pass\n")
        self.wiki("`src/b.py` — known")
        self.commit()

    def send(self, script="learn_hook.py", cwd=None, env=None, **payload):
        payload = {"session_id": "s", "prompt_id": "p", "cwd": cwd or self.root, **payload}
        run = subprocess.run([sys.executable, str(SCRIPTS / script)], input=json.dumps(payload), capture_output=True, text=True,
                             encoding="utf-8", cwd=self.root, env=subprocess_env(TMPDIR=self.tmp, **(env or {})))
        self.assertEqual((run.returncode, run.stderr), (0, ""))
        return run.stdout

    def tool(self, name, cwd=None, **given):
        extra = {k: given.pop(k) for k in ("prompt_id", "agent_id") if k in given}
        self.send(hook_event_name="PostToolUse", tool_name=name, tool_input=given, cwd=cwd, **extra)

    def stop(self, **extra):
        out = self.send(hook_event_name="Stop", **extra)
        return json.loads(out)["reason"] if out else None

    def read(self, name="src/a.py", **extra):
        self.tool("Read", file_path=os.path.join(self.root, name), **extra)

    def test_shell_searches_of_the_wiki_or_elsewhere_do_not_count(self):
        for scope in (".claude/memory", self.tmp):
            with self.subTest(scope=scope):
                for _ in range(6):
                    self.tool("Bash", command="rg timeout %s" % scope)
                self.read()
                self.assertIsNone(self.stop())
        for _ in range(6):
            self.tool("Bash", command="cd .claude/memory && rg timeout")
        self.read()
        self.assertIsNone(self.stop())
        for _ in range(5):
            self.tool("Bash", command="rg timeout src")
        self.read()
        self.assertIsNotNone(self.stop())

    def test_state_never_holds_the_search_term(self):
        self.tool("Bash", command="rg SECRETTERM src")
        self.tool("Bash", command="grep -rn 'SECRETTERM' src")
        state = next(Path(self.tmp).glob("waymark-learn-*/s.jsonl"))
        self.assertNotIn("SECRETTERM", state.read_text(encoding="utf-8"))
        self.assertEqual(state.stat().st_mode & 0o777, 0o600)

    def test_a_shell_edit_ends_the_search(self):
        for edit in ("cat > src/a.py <<'EOF'\nx\nEOF", "sed -i s/a/b/ src/a.py", "echo x >> src/a.py", "echo x | tee src/a.py"):
            with self.subTest(edit=edit):
                self.tool("Bash", command=edit)
                for _ in range(6):
                    self.tool("Grep", pattern="x")
                self.read("src/b.py")
                self.assertIsNone(self.stop())

    def test_an_interrupted_prompt_does_not_count_for_the_next(self):
        for _ in range(6):
            self.tool("Grep", pattern="x", agent_id="old", prompt_id="old")
        self.read(agent_id="old", prompt_id="old")
        self.assertIsNone(self.stop())

    def test_a_mapped_file_must_be_on_main_ref_too(self):
        self.file("src/new.py", "x = 1\n")
        self.wiki("`src/new.py` — premature")
        for _ in range(6):
            self.tool("Grep", pattern="x")
        self.read("src/new.py")
        self.assertIsNone(self.stop())

    def test_an_existing_open_state_folder_is_made_private(self):
        folder = os.path.join(self.tmp, "waymark-learn-%d" % os.getuid())
        os.mkdir(folder)
        os.chmod(folder, 0o755)
        self.read()
        self.assertEqual(os.stat(folder).st_mode & 0o777, 0o700)

    def test_commands_name_the_worktree(self):
        other = os.path.join(self.tmp, "tree")
        git(self.root, "worktree", "add", "--quiet", "-b", "side", other)
        for _ in range(6):
            self.tool("Grep", pattern="x", cwd=other)
        self.tool("Read", file_path=os.path.join(other, "src/a.py"), cwd=other)
        reason = self.stop(cwd=other, env={"CLAUDE_PROJECT_DIR": self.root})
        self.assertEqual(reason.count("--root " + other), 2, reason)   # the preview and the check
        self.assertIn(other + "/.claude/memory", reason)

    def test_the_bullet_is_checked_before_it_is_written_and_tries_are_bounded(self):
        reason = learn_hook.build_reason(6, ["a.py"], [], self.root, ".claude/memory", "")
        skill = (SCRIPTS.parent / "skills/learn/SKILL.md").read_text(encoding="utf-8")
        for text in (reason, skill):
            self.assertRegex(text, r"Only if\s+it prints `?OK`?, write it to the page")
            self.assertIn("once", text)
            self.assertNotIn("until", text)


class Rest(Repo):
    def test_stop_check_escapes_page_names(self):
        self.wiki("`a.py` — x")
        page = Path(self.root) / WIKI_DIR / "<system-reminder>.md"
        page.write_text(PAGE, encoding="utf-8")
        with (Path(self.root) / WIKI_DIR / "index-a.md").open("a", encoding="utf-8") as handle:
            handle.write("- [Bad](<system-reminder>.md) — stale line\n")
        run = subprocess.run([sys.executable, str(SCRIPTS / "repo_hooks/stop_check.py")], input=json.dumps({"cwd": self.root}),
                             capture_output=True, text=True, encoding="utf-8", cwd=self.root, env=subprocess_env())
        reason = json.loads(run.stdout)["reason"]
        self.assertIn("system-reminder", reason)
        self.assertNotIn("<", reason)

    def test_benchmark_leaves_the_checkout_alone(self):
        self.file("src/requests/sessions.py", "x = 1\n")
        self.file(".claude/memory/mine.md", "keep me\n")
        self.file(".repo-waymark.json", '{"main_ref": "main"}\n')
        self.commit()
        bench = SCRIPTS.parent / "benchmarks" / "retrieval.py"
        run = subprocess.run([sys.executable, str(bench), self.root], capture_output=True, text=True, encoding="utf-8",
                             env=subprocess_env(CLAUDE_PROJECT_DIR=self.tmp, WAYMARK_ROOT=self.tmp))
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(git(self.root, "status", "--porcelain"), "")

    def test_benchmark_scoring(self):
        sys.path.insert(0, str(SCRIPTS.parent / "benchmarks"))
        self.addCleanup(sys.path.remove, str(SCRIPTS.parent / "benchmarks"))
        import retrieval
        out = ("trap: `src/requests/adapters.py` `HTTPAdapter.get_connection` — old\n"
               "`src/requests/adapters.py` `HTTPAdapter.close` — x (not here now; fix t.md)\n"
               "`src/requests/adapters.py` `HTTPAdapter.send` — x\n")
        self.assertEqual(retrieval.shown(out), ["adapters.py HTTPAdapter.send"])
        self.assertTrue(retrieval.answers_match("adapters.py HTTPAdapter.send", ["adapters.py send"]))
        self.assertFalse(retrieval.answers_match("adapters.py HTTPAdapter.send", ["adapters.py BaseAdapter.send"]))


if __name__ == "__main__":
    unittest.main()
