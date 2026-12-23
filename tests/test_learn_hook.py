"""The learning hook: counting searches, deciding at Stop, and staying quiet."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from helpers import SCRIPTS, git, init_git, make_wiki, subprocess_env, write_config
import learn_hook

MAP = "# Net\n\n<!-- wiki-map v1 -->\n## Where to look\n\n- `src/mapped.py` — known\n"


class ClassifyCommand(unittest.TestCase):
    def test_kinds(self):
        cases = {
            "rg timeout src": "s", "git grep -n x": "s", "cd a && grep -rn x .": "s", "find . -name x": "s",
            "sed -n 1,40p src/a.py": "r", "cat src/a.py | head": "r", "cat a.py; rg x": "s",
            "npm test | grep FAIL": None, "sed -i s/a/b/ a.py": None, "git status": None, "ls": None,
            "python3 - <<'X'\ngrep x\nX": None, "": None,
        }
        for command, kind in cases.items():
            with self.subTest(command=command):
                found = learn_hook.classify_command(command)
                self.assertEqual(found[0] if found else None, kind)


class LearnHook(unittest.TestCase):
    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp())
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        self.addCleanup(shutil.rmtree, self.tmp)
        init_git(self.root)
        src = Path(self.root) / "src"
        src.mkdir()
        for name in ("answer.py", "wrong.py", "mapped.py", "x<y>.py"):
            (src / name).write_text("class Client: pass\n", encoding="utf-8")
        make_wiki(self.root, {"net.md": MAP}, "# Topics\n- [Net](net.md) — network\n", {"main_ref": "main"})
        git(self.root, "add", ".")
        git(self.root, "commit", "--quiet", "-m", "base")

    def hook(self, payload, **env):
        env = {"TMPDIR": self.tmp, **env}
        run = subprocess.run([sys.executable, str(SCRIPTS / "learn_hook.py")], input=json.dumps(payload),
                             capture_output=True, text=True, encoding="utf-8", cwd=self.root,
                             env=subprocess_env(**env))
        self.assertEqual((run.returncode, run.stderr), (0, ""))
        return run.stdout

    def tool(self, name, prompt="p1", agent=None, env=None, **tool_input):
        payload = {"hook_event_name": "PostToolUse", "session_id": "s1", "prompt_id": prompt, "cwd": self.root,
                   "tool_name": name, "tool_input": tool_input}
        if agent:
            payload["agent_id"] = agent
        self.assertEqual(self.hook(payload, **(env or {})), "")

    def search(self, n=5, **kw):
        for _ in range(n):
            self.tool("Grep", pattern="SECRET-TERM", **kw)

    def read(self, name, **kw):
        self.tool("Read", file_path=os.path.join(self.root, "src", name), **kw)

    def stop(self, prompt="p1", env=None, **extra):
        out = self.hook({"hook_event_name": "Stop", "session_id": "s1", "prompt_id": prompt, "cwd": self.root,
                         "stop_hook_active": False, **extra}, **(env or {}))
        if not out:
            return None
        data = json.loads(out)
        self.assertEqual(data["decision"], "block")
        return data["reason"]

    def test_long_search_asks_and_names_the_files(self):
        self.search()
        self.read("wrong.py")
        self.read("mapped.py")
        self.read("answer.py")
        reason = self.stop()
        self.assertIn("took 8 searches and reads", reason)
        self.assertIn("in no map: `src/answer.py`, `src/wrong.py`", reason)
        self.assertIn("already mapped: `src/mapped.py` (net.md)", reason)
        self.assertIn("prompt_hook.py 'WORDS THE USER USED'", reason)
        self.assertNotIn("&lt;", reason)   # nothing in the instructions themselves needs escaping

    def test_short_search_is_silent(self):
        self.search(4)
        self.read("answer.py")
        self.assertIsNone(self.stop())

    def test_reads_without_a_search_are_silent(self):
        for _ in range(8):
            self.read("answer.py")
        self.assertIsNone(self.stop())

    def test_only_work_before_the_first_edit_counts(self):
        self.search(2)
        self.tool("Edit", file_path=os.path.join(self.root, "src/answer.py"))
        self.search(8)
        self.assertIsNone(self.stop())

    def test_edited_file_comes_first(self):
        self.search(6)
        self.read("wrong.py")
        self.tool("Edit", file_path=os.path.join(self.root, "src/answer.py"))
        self.assertIn("in no map: `src/answer.py`, `src/wrong.py`", self.stop())

    def test_wiki_and_outside_reads_do_not_count_as_files(self):
        self.search(6)
        self.tool("Read", file_path=os.path.join(self.root, ".claude/memory/net.md"))
        self.tool("Read", file_path=os.path.join(self.tmp, "elsewhere.py"))
        self.assertIsNone(self.stop())

    def test_files_missing_from_main_ref_are_left_out(self):
        (Path(self.root) / "src/new.py").write_text("x = 1\n", encoding="utf-8")
        self.search(6)
        self.read("new.py")
        self.assertIsNone(self.stop())

    def test_bash_searches_and_reads_count(self):
        for _ in range(5):
            self.tool("Bash", command="rg timeout src")
        self.tool("Bash", command="sed -n '1,20p' src/answer.py")
        self.assertIn("`src/answer.py`", self.stop())

    def test_subagent_searches_count_and_older_prompts_do_not(self):
        self.search(6, prompt="old")
        self.read("wrong.py", prompt="old")
        self.search(5, prompt="other", agent="a1")
        self.read("answer.py")
        reason = self.stop()
        self.assertIn("took 6 searches", reason)
        self.assertNotIn("wrong.py", reason)

    def test_same_files_are_offered_once_and_session_cap_holds(self):
        for prompt, name, asked in (("p1", "answer.py", True), ("p2", "answer.py", False),
                                    ("p3", "wrong.py", True), ("p4", "mapped.py", False)):
            with self.subTest(prompt=prompt):
                self.search(6, prompt=prompt)
                self.read(name, prompt=prompt)
                self.assertEqual(self.stop(prompt) is not None, asked)

    def test_silent_cases(self):
        cases = {"continuing": ({"stop_hook_active": True}, {}), "plan": ({"permission_mode": "plan"}, {}),
                 "env off": ({}, {"WAYMARK_LEARN": "0"}), "headless": ({}, {"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"})}
        for name, (extra, env) in cases.items():
            with self.subTest(name):
                self.search(6)
                self.read("answer.py")
                self.assertIsNone(self.stop(env=env, **extra))
        self.search(6)
        self.read("answer.py")
        self.assertIsNotNone(self.stop(env={"WAYMARK_LEARN": "1", "CLAUDE_CODE_ENTRYPOINT": "sdk-cli"}))

    def test_config_switch(self):
        write_config(self.root, main_ref="main", learn=False)
        self.search(6)
        self.read("answer.py")
        self.assertIsNone(self.stop())

    def test_unresolved_main_ref_and_missing_wiki_are_silent(self):
        write_config(self.root, main_ref="origin/none")
        self.search(6)
        self.read("answer.py")
        self.assertIsNone(self.stop())
        shutil.rmtree(os.path.join(self.root, ".claude"))
        self.search(6)
        self.read("answer.py")
        self.assertIsNone(self.stop())

    def test_paths_cannot_imitate_harness_tags(self):
        self.search(6)
        self.read("x<y>.py")
        reason = self.stop()
        self.assertIn("x&lt;y&gt;.py", reason)
        self.assertNotIn("<", reason)

    def test_state_is_private_holds_no_queries_and_is_cleared(self):
        self.search(6)
        folder = next(Path(self.tmp).glob("waymark-learn-*"))
        self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
        self.assertNotIn("SECRET-TERM", (folder / "s1.jsonl").read_text(encoding="utf-8"))
        self.stop()
        self.assertFalse((folder / "s1.jsonl").exists())

    def test_never_touches_the_repository(self):
        before = git(self.root, "status", "--porcelain")
        self.search(6)
        self.read("answer.py")
        self.assertIsNotNone(self.stop())
        self.assertEqual(git(self.root, "status", "--porcelain"), before)

    def test_bad_input_is_silent(self):
        for payload in ([], {}, {"hook_event_name": "Stop"}, {"hook_event_name": "PostToolUse", "tool_input": 3},
                        {"hook_event_name": "PostToolUse", "session_id": "../x", "tool_name": "Read",
                         "tool_input": {"file_path": "a\0b"}}):
            with self.subTest(payload=payload):
                self.assertEqual(self.hook(payload), "")


if __name__ == "__main__":
    unittest.main()
