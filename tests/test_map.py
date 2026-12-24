"""Parsing and audit checks for the optional "Where to look" map."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from helpers import PAGE, WIKI_DIR, git, init_git, make_wiki, run_tool, subprocess_env, write_config
import map as maptool
import maplib
import mapsearch
import wikilib as wl

maplib_free_parse = maptool.parse_numstat

MAP = """<!-- wiki-map v1 -->
## Where to look

- `lib/app.py` `App.start` — entry point
- Trap: `lib/old.py` — legacy; use `lib/app.py`
- `feat:lib/new.py` — unmerged, on its branch only
"""


def codes(section, g=None, ref="main"):
    return [c for c, _ in maplib.audit_section(section, g, ref)]


class CheckBullet(unittest.TestCase):
    """`map.py check` judges one proposed bullet and never writes."""

    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        init_git(self.root)
        for name in ("lib/app.py", "lib/old.py"):
            path = Path(self.root) / name
            path.parent.mkdir(exist_ok=True)
            path.write_text("class App: pass\n", encoding="utf-8")
        head = "# %s\n\n<!-- wiki-map v1 -->\n## Where to look\n\n"
        full = head % "Full" + "".join("- `lib/app.py` `App` — role %d\n" % i for i in range(12))
        self.wiki = make_wiki(self.root, {
            "plain.md": "# Plain\n\nAbout.\n", "full.md": full, "status.md": PAGE,
            "one.md": head % "One" + "- `lib/app.py` `App` — entry\n- `lib/gone.py` — stale already\n",
            "bad.md": head % "Bad" + "* `lib/app.py` — star\n",
        }, "# Topics\n- [One](one.md) — x\n", {"main_ref": "main"})
        git(self.root, "add", ".")
        git(self.root, "commit", "--quiet", "-m", "base")
        git(self.root, "checkout", "--quiet", "-b", "feat")
        (Path(self.root) / "lib/new.py").write_text("x = 1\n", encoding="utf-8")
        git(self.root, "add", ".")
        git(self.root, "commit", "--quiet", "-m", "feature")

    def check(self, *args):
        before = {p.name: p.read_bytes() for p in self.wiki.iterdir()}
        run = run_tool("map.py", "--root", self.root, "check", *args, cwd=self.root)
        self.assertEqual({p.name: p.read_bytes() for p in self.wiki.iterdir()}, before)
        return run.returncode, run.stdout + run.stderr

    def test_results(self):
        old = "- `lib/old.py` `App` — legacy"
        cases = [
            (("--page", "plain.md", "--", old), 0, "OK bullet 1 of 1"),
            (("--", old), 0, "in a new page"),
            (("--page", "status.md", "--", old), 0, "OK bullet 1 of 1"),
            (("--page", "one.md", "--", old), 0, "OK bullet 3 of 3"),
            (("--page", "one.md", "--replace", "2", "--", old), 0, "OK bullet 2 of 2"),
            (("--page", "full.md", "--replace", "12", "--", old), 0, "OK bullet 12 of 12"),
            (("--page", "full.md", "--", old), 1, "--replace N"),
            (("--page", "one.md", "--", "- `./lib/app.py` `App` — again"), 1, "DUPLICATE same pointer and symbol as bullet 1"),
            (("--page", "one.md", "--replace", "1", "--", "- `lib/app.py` `App` — better"), 0, "OK bullet 1 of 2"),
            (("--page", "plain.md", "--", "- `lib/app.py` `App` — entry"), 0, "note: one.md already has this pointer"),
            (("--page", "one.md", "--", "- `lib/new.py` — new"), 1, "W7"),
            (("--page", "one.md", "--", "- `feat:lib/new.py` — new"), 0, "OK"),
            (("--page", "one.md", "--", "- `lib/old.py` `Nope` — x"), 1, "W8"),
            (("--page", "one.md", "--", "- `lib/old.py:3` — x"), 1, "W8"),
            (("--page", "one.md", "--", "- `lib/old.py`"), 1, "S18"),
            (("--page", "one.md", "--", "lib/old.py"), 1, "S18"),
            (("--page", "one.md", "--", "- `.claude/memory/one.md` — x"), 1, "WIKI"),
            (("--page", "bad.md", "--", old), 2, "fix the page's map first"),
            (("--page", "one.md", "--replace", "0", "--", old), 2, "--replace must be 1 to 2"),
            (("--page", "nope.md", "--", old), 2, "not a topic page"),
            (("--page", "../x.md", "--", old), 2, "not a topic page"),
        ]
        for args, code, text in cases:
            with self.subTest(args=args):
                got, out = self.check(*args)
                self.assertEqual(got, code, out)
                self.assertIn(text, out)


class ParseMap(unittest.TestCase):
    def test_no_marker_is_none(self):
        self.assertIsNone(maplib.parse_map("# T\n\ntext\n"))

    def test_parses_entries(self):
        s = maplib.parse_map("# T\n\n" + MAP)
        self.assertTrue(s.usable, s.issues)
        e = s.entries
        self.assertEqual([x.path for x in e], ["lib/app.py", "lib/old.py", "lib/new.py"])
        self.assertEqual(e[0].symbol, "App.start")
        self.assertEqual(e[0].role, "entry point")
        self.assertTrue(e[1].trap)
        self.assertEqual(e[2].ref, "feat")

    def test_asked_words_end_the_role(self):
        head = "# T\n\n<!-- wiki-map v1 -->\n## Where to look\n\n- `a.py` `A` — "
        for text, role, asked in (("entry · Asked: what runs first; white screen", "entry", ["what runs first", "white screen"]),
                                  ("entry · Asked:", "entry", []), ("entry · Asked: ; ", "entry", []),
                                  ("sent when Asked: twice", "sent when Asked: twice", []), ("entry", "entry", [])):
            with self.subTest(text=text):
                section = maplib.parse_map(head + text + "\n")
                self.assertTrue(section.usable, section.issues)
                self.assertEqual((section.entries[0].role, section.entries[0].asked), (role, asked))

    def test_asked_words_written_almost_right_are_reported(self):
        head = "# T\n\n<!-- wiki-map v1 -->\n## Where to look\n\n- `a.py` `A` — "
        found = lambda text: [code for code, _ in maplib.audit_section(maplib.parse_map(head + text + "\n"))]
        for text in ("entry · asked: x", "entry ·Asked: x", "entry - Asked: x", "entry; asked: x", "entry · Asked : x",
                     "entry · Asked: x · Asked: y", "Asked: x"):
            with self.subTest(text=text):
                self.assertEqual(found(text), ["W10"])
        for text in ("entry · Asked: x; when he asked: why", "sent when Asked: twice", "the user-asked: header", "questions asked"):
            with self.subTest(text=text):
                self.assertEqual(found(text), [])
        self.assertEqual(found("· Asked: x"), ["S18"])

    def test_crlf(self):
        s = maplib.parse_map(("# T\n\n" + MAP).replace("\n", "\r\n"))
        self.assertTrue(s.usable, s.issues)
        self.assertEqual(len(s.entries), 3)

    def test_fenced_marker_ignored(self):
        self.assertIsNone(maplib.parse_map("# T\n\n```\n" + MAP + "```\n"))

    def test_fenced_bullets_ignored(self):
        s = maplib.parse_map("# T\n\n" + MAP + "\n```\n- not a bullet\n```\n")
        self.assertTrue(s.usable, s.issues)

    def test_missing_heading(self):
        s = maplib.parse_map("# T\n\n<!-- wiki-map v1 -->\n- `a.py` — x\n")
        self.assertFalse(s.usable)

    def test_bad_bullets(self):
        for bad in ("- lib/app.py — x", "- `lib/app.py`", "- `lib/app.py` - x"):
            with self.subTest(bad=bad):
                s = maplib.parse_map("<!-- wiki-map v1 -->\n## Where to look\n\n%s\n" % bad)
                self.assertFalse(s.usable)

    def test_empty_map(self):
        s = maplib.parse_map("<!-- wiki-map v1 -->\n## Where to look\n")
        self.assertIn("S18", codes(s))

    def test_too_many(self):
        body = "".join("- `f%d.py` — r\n" % i for i in range(13))
        s = maplib.parse_map("<!-- wiki-map v1 -->\n## Where to look\n\n" + body)
        self.assertIn("S18", codes(s))

    def test_second_section(self):
        s = maplib.parse_map(MAP + "\n" + MAP)
        self.assertIn("S18", codes(s))

    def test_status_page_placement(self):
        before = PAGE.replace("<!-- history -->", MAP + "\n<!-- history -->", 1)
        self.assertFalse(maplib.parse_map(before).usable)
        after = PAGE.rstrip("\n") + "\n\n" + MAP
        self.assertTrue(maplib.parse_map(after).usable, maplib.parse_map(after).issues)

    def test_line_suffix_warns_w8(self):
        s = maplib.parse_map("<!-- wiki-map v1 -->\n## Where to look\n\n- `a.py:12` — x\n")
        self.assertEqual(codes(s), ["W8"])

    def test_symbol_name(self):
        self.assertEqual(maplib.symbol_name("App.start"), "start")
        self.assertEqual(maplib.symbol_name("Type::member"), "member")
        self.assertEqual(maplib.symbol_name("Class#run()"), "run")

    def test_strip_pointers(self):
        out = maplib.strip_pointers("# T\n\n" + MAP)
        self.assertNotIn("`lib/old.py`", out)
        self.assertNotIn("`lib/app.py` `App.start`", out)
        self.assertIn("entry point", out)


@unittest.skipUnless(shutil.which("git"), "Git is required")
class AuditMap(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        d = tempfile.TemporaryDirectory()
        cls.addClassCleanup(d.cleanup)
        cls.root = Path(d.name)
        init_git(cls.root)
        (cls.root / "lib").mkdir()
        (cls.root / "lib/app.py").write_text("class App:\n    def start(self): pass\n    def fooBar(self): pass\n")
        (cls.root / "lib/old.py").write_text("x = 1\n")
        write_config(cls.root, main_ref="main")
        make_wiki(cls.root, {"arch.md": "# Arch\n\nbody\n"}, "# Topics\n- [Arch](arch.md) — architecture\n")
        git(cls.root, "add", ".")
        git(cls.root, "commit", "--quiet", "-m", "base")
        git(cls.root, "checkout", "--quiet", "-b", "feat")
        (cls.root / "lib/new.py").write_text("y = 2\n")
        git(cls.root, "add", ".")
        git(cls.root, "commit", "--quiet", "-m", "feat")
        git(cls.root, "checkout", "--quiet", "main")
        cls.git = wl.Git(str(cls.root))

    def section(self, *bullets):
        return maplib.parse_map("<!-- wiki-map v1 -->\n## Where to look\n\n" + "\n".join(bullets) + "\n")

    def audit(self, *bullets):
        return maplib.audit_section(self.section(*bullets), self.git, "main")

    def test_clean(self):
        self.assertEqual(self.audit("- `lib/app.py` `App.start` — x", "- `feat:lib/new.py` — y"), [])

    def test_missing_file_w7(self):
        self.assertEqual([c for c, _ in self.audit("- `lib/gone.py` — x")], ["W7"])

    def test_branch_only_file_not_on_main(self):
        self.assertEqual([c for c, _ in self.audit("- `lib/new.py` — x")], ["W7"])

    def test_directory_is_not_a_file(self):
        self.assertEqual([c for c, _ in self.audit("- `lib` — x")], ["W7"])

    def test_bad_ref_w7(self):
        self.assertEqual([c for c, _ in self.audit("- `nope:lib/app.py` — x")], ["W7"])

    def test_stale_symbol_w8(self):
        self.assertEqual([c for c, _ in self.audit("- `lib/app.py` `App.gone` — x")], ["W8"])

    def test_symbol_whole_word(self):
        self.assertEqual([c for c, _ in self.audit("- `lib/app.py` `App.foo` — x")], ["W8"])
        self.assertEqual(self.audit("- `lib/app.py` `App.fooBar` — x"), [])

    def test_unresolved_main_ref(self):
        out = maplib.audit_section(self.section("- `lib/app.py` — x"), self.git, "nomain")
        self.assertEqual([c for c, _ in out], ["W7"])
        out = maplib.audit_section(self.section("- `feat:lib/new.py` — x"), self.git, "nomain")
        self.assertEqual(out, [])

    def test_pointer_text_is_not_scanned_for_wikilinks_or_release_tags(self):
        page = self.root / WIKI_DIR / "arch.md"
        original = page.read_text()
        try:
            write_config(self.root, main_ref="main", release_tag_pattern=r"v\d+\.\d+\.\d+")
            bullets = ("- `src/[[helper-fn]].py` `v9.9.9` — role\n- `vendor/v8.8.8/a.py`\n"
                       "- `[x](v7.7.7/y.py)` — link-shaped\n")
            dup = "<!-- wiki-map v1 -->\n## Where to look\n\n" + bullets
            page.write_text(original + "\n" + dup + "\n" + dup)
            r = run_tool("audit.py", cwd=self.root, WAYMARK_ROOT=self.root)
            out = r.stdout + r.stderr
            self.assertIn("BROKEN WIKILINKS 0", out)
            self.assertNotIn("G1", out)
            self.assertNotIn("G2", out)
            self.assertIn("S18 arch.md", out)   # the findings that belong to the map are still there
            page.write_text(original + "\n<!-- x -->\n\n<!-- wiki-map v1 -->\n## Where to look\n\n"
                            "- `src/a.py` `v9.9.9` — replaced by `v6.6.6`\n")
            out = run_tool("audit.py", cwd=self.root, WAYMARK_ROOT=self.root).stdout
            self.assertIn("v6.6.6", out)       # role text is still scanned for release tags
            self.assertNotIn("v9.9.9", out)    # the symbol is not
            # without masking this prose would be flagged
            page.write_text(original + "\nSee [[helper-fn]] and v9.9.9.\n")
            out = run_tool("audit.py", cwd=self.root, WAYMARK_ROOT=self.root).stdout
            self.assertIn("[[helper-fn]]", out)
            self.assertIn("G2", out)
        finally:
            page.write_text(original)
            write_config(self.root, main_ref="main")

    def test_audit_cli_reports_map_issues(self):
        page = self.root / WIKI_DIR / "arch.md"
        original = page.read_text()
        try:
            page.write_text(original + "\n" + MAP.replace("`lib/old.py`", "`lib/gone.py`"))
            r = run_tool("audit.py", cwd=self.root, WAYMARK_ROOT=self.root)
            self.assertIn("W7 arch.md", r.stdout + r.stderr)
            page.write_text(original + "\n<!-- wiki-map v1 -->\n- bad\n")
            r = run_tool("audit.py", cwd=self.root, WAYMARK_ROOT=self.root)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("S18 arch.md", r.stdout + r.stderr)
        finally:
            page.write_text(original)


class LookupMap(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = d.name
        pages, lines = {}, []
        for i in range(5):
            name = "topic%d.md" % i
            pages[name] = "# Topic %d\n\nzebrafish%d\n\n" % (i, i) + MAP.replace("lib/app.py", "lib/p%d.py" % i)
            lines.append("- [Topic %d](%s) — zebrafish quagga" % (i, name))
        make_wiki(self.root, pages, "\n".join(lines) + "\n")

    def lookup(self, *args):
        return run_tool("lookup.py", *args, "quagga", cwd=self.root, WAYMARK_ROOT=self.root)

    def test_top_three_maps(self):
        out = self.lookup().stdout
        self.assertEqual(out.count("Where to look:"), 3, out)
        self.assertIn("- Trap: `lib/old.py` — legacy", out)
        self.assertIn("- `lib/p0.py` `App.start` — entry point", out)

    def test_blocks_all(self):
        self.assertEqual(self.lookup("--blocks", "all").stdout.count("Where to look:"), 5)

    def test_json_has_map(self):
        import json
        hit = json.loads(self.lookup("--json").stdout)["hits"][0]
        self.assertEqual(hit["map"][0]["pointer"], "lib/p0.py")
        self.assertTrue(hit["map"][1]["trap"])

    def test_asked_words_are_searched_and_only_in_json(self):
        import json
        page = Path(self.root) / WIKI_DIR / "topic0.md"
        page.write_text(page.read_text(encoding="utf-8").replace("entry point", "entry point · Asked: okapi stripes"), encoding="utf-8")
        run = lambda *args: run_tool("lookup.py", *args, "okapi", cwd=self.root, WAYMARK_ROOT=self.root).stdout
        self.assertIn("`lib/p0.py` `App.start` — entry point\n", run())
        self.assertNotIn("Asked", run())
        self.assertEqual(json.loads(run("--json"))["hits"][0]["map"][0]["asked"], ["okapi stripes"])

    def test_invalid_map_not_shown(self):
        page = Path(self.root) / WIKI_DIR / "topic0.md"
        page.write_text("# T\n\n<!-- wiki-map v1 -->\n- bad\n")
        self.assertEqual(self.lookup().stdout.count("Where to look:"), 3)
        out = self.lookup("--blocks", "all").stdout
        self.assertEqual(out.count("Where to look:"), 4)


class HookMap(unittest.TestCase):
    """The hook shows the bullets that answer the prompt, checked against the checkout."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = d.name
        for name in ("a", "b", "c", "d", "e", "old"):
            self.file("lib/%s.py" % name, "class A:\n    def run(self): pass\n")

    def file(self, name, text):
        path = Path(self.root) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def wiki(self, *bullets, about="topic", page="t.md"):
        text = "# T\n\n<!-- wiki-map v1 -->\n## Where to look\n\n" + "".join("- %s\n" % b for b in bullets)
        make_wiki(self.root, {page: text}, "- [T](%s) — %s\n" % (page, about), {"main_ref": "main"})

    def hook(self, prompt="zebrafish quagga", **env):
        r = run_tool("prompt_hook.py", prompt, cwd=self.root, WAYMARK_ROOT=self.root, **env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def lines(self, out):
        return [l for l in out.split("\n") if l.startswith(("`", "trap: "))]

    def commit(self):
        init_git(self.root)
        git(self.root, "add", ".")
        git(self.root, "commit", "--quiet", "-m", "base")

    def test_best_match_first_whatever_the_map_order(self):
        self.wiki("`lib/a.py` — unrelated", "`lib/b.py` — quagga stripes and zebra", "`lib/c.py` `A.run` — zebrafish quagga",
                  "Trap: `lib/old.py` — zebrafish quagga, unused; see `lib/c.py`")
        self.assertEqual(self.lines(self.hook()), ["`lib/c.py` `A.run` — zebrafish quagga",
                                                   "trap: `lib/old.py` — zebrafish quagga, unused; see `lib/c.py`"])
        self.assertEqual(self.hook().split("\n")[:2], ["<wiki-index-matches>", "Where to look:"])

    def test_asked_words_find_a_pointer_and_are_not_shown(self):
        self.wiki("`lib/a.py` `A.run` — entry · Asked: zebrafish quagga", "`lib/b.py` — unrelated")
        self.assertEqual(self.lines(self.hook()), ["`lib/a.py` `A.run` — entry"])
        self.assertNotIn("Asked", self.hook())

    def test_no_bullet_match_shows_no_pointer(self):
        self.wiki("`lib/a.py` — unrelated words", about="zebrafish quagga")
        self.assertEqual(self.hook(), "")   # opening a page that is only a map would add nothing
        page = Path(self.root) / WIKI_DIR / "t.md"
        page.write_text(page.read_text(encoding="utf-8").replace("# T\n", "# T\n\nOne.\n\nTwo.\n\nThree.\n"), encoding="utf-8")
        out = self.hook()
        self.assertEqual(self.lines(out), [])
        self.assertIn("(.claude/memory/t.md) — zebrafish quagga", out)   # it has more to say than its map

    def test_index_keywords_are_matched_but_not_printed(self):
        make_wiki(self.root, {"p.md": "# P\n"}, "- [P](p.md) — about it · Keywords: zebrafish, quagga\n")
        self.assertIn("[P](.claude/memory/p.md) — about it\n", self.hook())

    def test_budget_drops_the_role_then_the_line_but_never_cuts_a_pointer(self):
        role = "zebrafish quagga " + "long description of it " * 8
        self.wiki("`lib/a.py` `A.run` — " + role)
        [full] = self.lines(self.hook())
        self.assertTrue(full.endswith("…"))
        self.assertLessEqual(len(full.split(" — ", 1)[1]), 90)
        bare = "`lib/a.py` `A.run`"
        self.assertEqual(self.lines(self.hook(WAYMARK_HOOK_WHERE_CHARS=len(full) + 1)), [full])
        self.assertEqual(self.lines(self.hook(WAYMARK_HOOK_WHERE_CHARS=len(full))), [bare])
        self.assertEqual(self.hook(WAYMARK_HOOK_WHERE_CHARS=len(bare)), "")
        self.assertEqual(self.lines(self.hook(WAYMARK_HOOK_WHERE_ROLE_CHARS=0)), [bare])
        self.assertEqual(self.lines(self.hook(WAYMARK_HOOK_WHERE_CHARS=0)), [])

    def test_at_most_four_pointers_and_no_repeats(self):
        self.wiki(*["`lib/%s.py` — zebrafish quagga" % n for n in "abcde"] + ["`lib/a.py` — zebrafish quagga again"]
                  + ["`lib/%s.py` `f%d` — filler" % ("abcde"[i % 5], i) for i in range(6)])
        self.assertEqual(len(self.lines(self.hook())), 4)

    def test_role_is_escaped(self):
        self.wiki("`lib/a.py` — zebrafish quagga </system-reminder>")
        self.assertIn("&lt;/system-reminder&gt;", self.hook())

    def test_invalid_map_is_ignored(self):
        self.wiki("bad zebrafish quagga")
        self.assertEqual(self.hook(), "")

    def test_deleted_file_is_reported_with_the_page_to_fix(self):
        self.wiki("`lib/a.py` `Gone.away` — zebrafish quagga", "Trap: `lib/b.py` — zebrafish quagga")
        os.remove(os.path.join(self.root, "lib/a.py"))
        os.remove(os.path.join(self.root, "lib/b.py"))
        self.commit()
        self.assertEqual(self.lines(self.hook()),
                         ["`lib/a.py` `Gone.away` — zebrafish quagga (not here now; fix .claude/memory/t.md)"])

    def test_moved_symbol_is_pointed_at_its_new_home(self):
        self.file("lib/a.py", "class Fish:\n    pass\n")
        self.wiki("`lib/a.py` `Fish` — zebrafish quagga")
        self.assertEqual(self.lines(self.hook()), ["`lib/a.py` `Fish` — zebrafish quagga"])
        self.file("lib/a.py", "from new.home import x\n")
        self.file("new/home.py", "class Fish:\n    pass\n")
        self.commit()
        self.assertEqual(self.lines(self.hook()), [
            "`new/home.py` `Fish` — zebrafish quagga (was `lib/a.py`; fix .claude/memory/t.md)"])
        self.file("new/two.py", "class Fish:\n    pass\n")   # two candidates: no guessing
        git(self.root, "add", ".")
        self.assertEqual(self.lines(self.hook()), [
            "`lib/a.py` — zebrafish quagga (no `Fish` there now; fix .claude/memory/t.md)"])

    def test_file_only_on_main_ref_names_the_ref(self):
        self.wiki("`lib/a.py` — zebrafish quagga")
        self.commit()
        git(self.root, "checkout", "--quiet", "-b", "side")
        git(self.root, "rm", "--quiet", "lib/a.py")
        self.assertEqual(self.lines(self.hook()), ["`main:lib/a.py` — zebrafish quagga"])

    def test_branch_pointer_becomes_plain_once_merged(self):
        self.wiki("`feat:lib/a.py` — zebrafish quagga")
        self.assertEqual(self.lines(self.hook()), ["`lib/a.py` — zebrafish quagga"])

    def test_without_git_an_unverifiable_pointer_is_shown_as_written(self):
        self.wiki("`lib/none.py` — zebrafish quagga")
        self.assertEqual(self.lines(self.hook()), ["`lib/none.py` — zebrafish quagga"])


class BulletSearch(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        bullets = ["`net/client.py` `Client.close` — releases the connection", "`net/client.py` `Client.fetch` — retry policy, timeout",
                   "`net/redirect.py` `should_strip_auth` — keeps credentials on redirects",
                   "`shop/pay.py` `charge` — card payment; จ่ายเงินไม่ผ่าน", "`shop/cart.py` `Cart` — totals and HTTP_PROXY"]
        text = "# Code\n\n<!-- wiki-map v1 -->\n## Where to look\n\n" + "".join("- %s\n" % b for b in bullets)
        make_wiki(d.name, {"code.md": text}, "- [Code](code.md) — everything\n")
        self.root = d.name
        self.bullets = mapsearch.load(d.name, wl.config_for(d.name))

    def found(self, prompt):
        return [b.entry.symbol for b in mapsearch.search(self.bullets, prompt, 4)]

    def test_matches(self):
        for prompt, symbol in (("why do we retry after a timeout", "Client.fetch"), ("retries and timeouts", "Client.fetch"),
                               ("credential lost when redirected", "should_strip_auth"), ("look at should_strip_auth", "should_strip_auth"),
                               ("ตอนนี้ลูกค้าบอกว่าจ่ายเงินไม่ผ่านครับ", "charge"), ("is HTTP_PROXY read", "Cart")):
            with self.subTest(prompt=prompt):
                self.assertEqual(self.found(prompt)[:1], [symbol])

    def test_asked_words_are_searched(self):
        page = Path(self.root) / WIKI_DIR / "code.md"
        page.write_text(page.read_text(encoding="utf-8").replace(
            "retry policy, timeout", "retry policy, timeout · Asked: how long before it gives up; โหลดนานแล้วค้าง"), encoding="utf-8")
        self.assertEqual(self.found("it takes too long and then gives up"), [])
        self.bullets = mapsearch.load(self.root, wl.config_for(self.root))
        for prompt in ("it takes too long and then gives up", "ช่วยดูหน่อย โหลดนานแล้วค้าง"):
            with self.subTest(prompt=prompt):
                self.assertEqual(self.found(prompt), ["Client.fetch"])
        self.assertEqual(self.found("give me the list"), [])   # one asked word is no evidence either

    def test_one_ordinary_word_is_not_enough(self):
        for prompt in ("close the issue", "policy", "card", "", "everything code", "สวัสดีครับ"):
            with self.subTest(prompt=prompt):
                self.assertEqual(self.found(prompt), [])

    def test_stems(self):
        for group in (("pickle", "pickles", "pickling", "pickled"), ("redirect", "redirects", "redirection", "redirected"),
                      ("retry", "retries", "retrying"), ("proxy", "proxies"), ("stop", "stopped", "stopping")):
            with self.subTest(group=group):
                self.assertEqual(len({mapsearch.stem(w) for w in group}), 1)


@unittest.skipUnless(shutil.which("git"), "Git is required")
class ChangedSinceWritten(unittest.TestCase):
    """Audit W9: the symbol reads differently at main_ref than when its bullet was written."""

    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        init_git(self.root)
        self.code("return 1")
        self.page("")
        self.commit("bullet")

    def code(self, body, other="pass"):
        (Path(self.root) / "a.py").write_text("class A:\n    def run(self):\n        %s\n\n    def other(self):\n        %s\n"
                                              % (body, other), encoding="utf-8")

    def page(self, extra, role="does it"):
        make_wiki(self.root, {"t.md": "# T\n\n<!-- wiki-map v1 -->\n## Where to look\n%s\n- `a.py` `A.run` — %s\n- `a.py` — whole file\n"
                                      % (extra, role)}, "- [T](t.md) — x\n", {"main_ref": "main"})

    def commit(self, message):
        git(self.root, "add", ".")
        git(self.root, "commit", "--quiet", "-m", message)
        return git(self.root, "rev-parse", "--short", "HEAD")

    def warnings(self):
        out = run_tool("audit.py", "--root", self.root, cwd=self.root).stdout
        return [l for l in out.split("\n") if "W9" in l]

    def test_only_a_change_to_the_symbol_counts(self):
        self.assertEqual(self.warnings(), [])
        self.code("return 1", other="return 5")
        self.commit("elsewhere in the file")
        self.assertEqual(self.warnings(), [])
        self.code("return 2")
        self.commit("behaviour")
        self.assertEqual(len(self.warnings()), 1, self.warnings())
        self.assertIn("`A.run` in `a.py`", self.warnings()[0])

    def test_editing_only_the_asked_words_or_the_place_does_not_clear_it(self):
        self.code("return 2")
        self.commit("behaviour")
        self.page("", role="does it · Asked: white screen")
        self.assertEqual(len(self.warnings()), 1, "uncommitted")
        self.commit("asked")
        self.page("- `b.py` — new", role="does it · Asked: white screen; blank page")
        (Path(self.root) / "b.py").write_text("x = 1\n", encoding="utf-8")
        self.commit("asked again, one line lower")
        self.assertEqual(len(self.warnings()), 1)
        git(self.root, "mv", str(WIKI_DIR / "t.md"), str(WIKI_DIR / "u.md"))
        index = next((Path(self.root) / WIKI_DIR).glob("index-*.md"))
        index.write_text(index.read_text(encoding="utf-8").replace("t.md", "u.md"), encoding="utf-8")
        self.commit("rename the page")
        page = Path(self.root) / WIKI_DIR / "u.md"
        page.write_text(page.read_text(encoding="utf-8").replace("blank page", "nothing shows"), encoding="utf-8")
        self.commit("asked on the renamed page")
        self.assertEqual(len(self.warnings()), 1)
        page.write_text(page.read_text(encoding="utf-8").replace("does it", "does it again"), encoding="utf-8")
        self.commit("role")
        self.assertEqual(self.warnings(), [])

    def test_a_project_below_the_repository_root(self):
        top = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, top)
        init_git(top)
        self.root = os.path.join(top, "app")
        os.mkdir(self.root)
        for body, role in (("return 1", "does it"), ("return 2", "does it"), ("return 2", "does it · Asked: white screen")):
            self.code(body)
            self.page("", role=role)
            self.commit(role)
        self.assertEqual(len(self.warnings()), 1)

    def test_rewording_or_checked_line_clears_it(self):
        self.code("return 2")
        sha = self.commit("behaviour")
        self.page("\nChecked at `%s`\n" % sha)
        self.commit("checked")
        self.assertEqual(self.warnings(), [])
        self.code("return 3")
        self.commit("behaviour again")
        self.assertEqual(len(self.warnings()), 1)
        self.page("", role="does it differently")
        self.commit("reworded")
        self.assertEqual(self.warnings(), [])


@unittest.skipUnless(shutil.which("git"), "Git is required")
class MapTool(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        d = tempfile.TemporaryDirectory()
        cls.addClassCleanup(d.cleanup)
        r = cls.root = Path(d.name)
        init_git(r)
        write_config(r, main_ref="main")
        (r / "lib").mkdir()

        def commit(msg, **files):
            for name, text in files.items():
                path = r / name.replace("__", "/")
                path.parent.mkdir(parents=True, exist_ok=True)
                if text is None:
                    path.unlink()
                else:
                    path.write_bytes(text if isinstance(text, bytes) else text.encode())
            git(r, "add", "-A")
            git(r, "commit", "--quiet", "-m", msg)

        # root commit, matches WA-1
        commit("WA-1 add hot and cold", lib__hot="1\n", lib__cold="c\n", lib__temp="t\n",
               **{".claude__memory__note.md": "# n\n"})
        commit("wa-1 tweak hot", lib__hot="1\n2\n3\n")
        commit("unrelated change", lib__other="o\n")
        commit("WA-1 move cold", lib__cold=None, lib__moved="c\n")
        commit("WA-1 drop temp, add blob", lib__temp=None, lib__bin=b"\x00\x01\x02")
        git(r, "checkout", "--quiet", "-b", "side")
        commit("side work", lib__side="s\n")
        git(r, "checkout", "--quiet", "main")
        commit("main work", lib__mainonly="m\n")
        git(r, "merge", "--quiet", "--no-ff", "-m", "Merge WA-1 side branch", "side")
        commit("UNI-1 non-ascii name", **{"lib__caf\u00e9 \"q\"": "u\n"})
        try:
            os.symlink("hot", r / "lib" / "link")
            commit("TYPE-1 link", lib__x="x\n")
            (r / "lib" / "link").unlink()
            commit("TYPE-1 link becomes a file", lib__link="now a file\n")
        except OSError:
            pass
        git(r, "checkout", "--quiet", "-b", "feat")
        commit("feat", lib__feat="f\n", **{".claude__memory__feat.md": "# f\n"})
        git(r, "checkout", "--quiet", "main")
        git(r, "branch", "same")   # a second name for the tip commit of main

    def run_map(self, *args, cwd=None):
        return run_tool("map.py", *args, cwd=cwd or self.root)

    def paths(self, r):
        return [l.split("`")[1] for l in r.stdout.split("\n") if l.startswith("- `")]

    def test_template_needs_no_wiki(self):
        with tempfile.TemporaryDirectory() as empty:
            r = self.run_map("template", cwd=empty)
        self.assertEqual(r.returncode, 0, r.stderr)
        page, _, index_line = r.stdout.partition("\nIndex line to add")
        self.assertTrue(page.startswith("# Page title\n\nOne-line About"))
        self.assertTrue(maplib.parse_map(page.replace("path/to/", "x/")).usable)
        self.assertIn("- [Page title](page.md) — About of this topic. · Keywords:", index_line)

    def test_term_match_case_insensitive_and_ranked(self):
        r = self.run_map("suggest", "wa-1")
        self.assertEqual(r.returncode, 0, r.stderr)
        got = self.paths(r)
        self.assertEqual(got[0], "lib/hot")           # two matching commits beat one
        self.assertTrue(maplib.parse_map(r.stdout.split("\n\nCommits used")[0]).usable)
        self.assertIn("— TODO", r.stdout)
        self.assertIn("Commits used (", r.stdout)

    def test_rank_ties_break_on_lines(self):
        got = self.paths(self.run_map("suggest", "WA-1"))
        # one matching commit each: side has 1 changed line, a pure rename and a binary file have 0
        self.assertLess(got.index("lib/side"), got.index("lib/bin"))
        self.assertLess(got.index("lib/bin"), got.index("lib/moved"))

    def test_term_is_a_fixed_string(self):
        self.assertEqual(self.run_map("suggest", "WA.1").returncode, 1)
        self.assertEqual(self.run_map("suggest", "no-such-term").returncode, 1)

    def test_rename_counts_new_path_deleted_and_wiki_dropped(self):
        got = self.paths(self.run_map("suggest", "WA-1"))
        self.assertIn("lib/moved", got)
        self.assertNotIn("lib/cold", got)
        self.assertNotIn("lib/temp", got)
        self.assertFalse([g for g in got if g.startswith(".claude/")], got)

    def test_binary_file_is_listed(self):
        self.assertIn("lib/bin", self.paths(self.run_map("suggest", "WA-1")))

    def test_merge_commit_diffs_against_first_parent(self):
        r = self.run_map("suggest", "Merge WA-1 side")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.paths(r), ["lib/side"])

    def test_root_commit_diffs_against_empty_tree(self):
        r = self.run_map("suggest", "add hot and cold")
        self.assertEqual(r.returncode, 0, r.stderr)
        got = self.paths(r)
        self.assertIn("lib/hot", got)
        self.assertNotIn("lib/cold", got)   # moved away
        self.assertNotIn("lib/temp", got)   # deleted

    def test_commit_option_is_repeatable(self):
        one = git(self.root, "log", "--format=%H", "--grep=unrelated")
        two = git(self.root, "log", "--format=%H", "--grep=tweak hot")
        self.assertEqual(self.paths(self.run_map("suggest", "--commit", one)), ["lib/other"])
        both = self.paths(self.run_map("suggest", "--commit", one, "--commit", two))
        self.assertEqual(sorted(both), ["lib/hot", "lib/other"])
        self.assertEqual(self.run_map("suggest", "--commit", "nope123").returncode, 2)
        self.assertEqual(self.run_map("suggest", "--commit", one, "--commit", "nope123").returncode, 2)
        self.assertEqual(self.run_map("suggest", "--commits", one).returncode, 2)

    def test_terms_are_ored_in_one_search(self):
        got = self.paths(self.run_map("suggest", "unrelated", "tweak hot"))
        self.assertEqual(sorted(got), ["lib/hot", "lib/other"])

    def test_double_dash_keeps_a_term_literal(self):
        r = self.run_map("suggest", "--", "--root")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertNotIn("usage", r.stderr)

    def test_max_and_ref(self):
        self.assertEqual(len(self.paths(self.run_map("suggest", "--max", "2", "WA-1"))), 2)
        r = self.run_map("suggest", "--ref", "feat", "feat")
        self.assertEqual(self.paths(r), ["feat:lib/feat"])   # another commit than main_ref: ref pointer
        self.assertEqual(self.paths(self.run_map("suggest", "--ref", "main", "unrelated")), ["lib/other"])
        self.assertEqual(self.paths(self.run_map("suggest", "--ref", "feat", "unrelated")), ["feat:lib/other"])
        self.assertEqual(self.run_map("suggest", "--ref", "nope", "x").returncode, 2)

    def test_branch_uses_ref_pointers(self):
        r = self.run_map("suggest", "--branch", "feat")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.paths(r), ["feat:lib/feat"])

    def test_usage_errors_exit_2(self):
        self.assertEqual(self.run_map("suggest").returncode, 2)
        self.assertEqual(self.run_map("suggest", "--branch", "feat", "WA-1").returncode, 2)
        self.assertEqual(self.run_map("suggest", "--branch", "nope").returncode, 2)
        self.assertEqual(self.run_map("suggest", "--max", "0", "WA-1").returncode, 2)

    def test_ref_is_qualified_by_name_even_when_it_points_at_main(self):
        r = self.run_map("suggest", "--ref", "same", "unrelated")
        self.assertEqual(self.paths(r), ["same:lib/other"])
        self.assertEqual(self.paths(self.run_map("suggest", "--ref", "main", "unrelated")), ["lib/other"])

    def test_tree_read_failure_is_exit_2(self):
        original = wl.Git.run

        def run(self, *args, **kwargs):
            return (128, "") if args and args[0] == "ls-tree" else original(self, *args, **kwargs)

        with mock.patch.object(wl.Git, "run", run), mock.patch("sys.stderr"):
            self.assertEqual(maptool.main(["--root", str(self.root), "suggest", "WA-1"]), 2)
            self.assertEqual(maptool.main(["--root", str(self.root), "suggest", "--branch", "feat"]), 2)
        self.assertEqual(self.run_map("suggest", "WA-1").returncode, 0)

    def test_template_takes_no_suggest_options_and_empty_values_are_usage_errors(self):
        self.assertEqual(self.run_map("template", "--commit", "HEAD").returncode, 2)
        self.assertEqual(self.run_map("template", "--max", "3").returncode, 2)
        self.assertEqual(self.run_map("template").returncode, 0)
        for flag in ("--branch=", "--ref=", "--commit="):
            with self.subTest(flag=flag):
                r = self.run_map("suggest", flag, "WA-1") if flag != "--branch=" else self.run_map("suggest", flag)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)

    def test_non_ascii_and_quoted_names_survive(self):
        r = self.run_map("suggest", "UNI-1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.paths(r), ['lib/caf\u00e9 "q"'])

    @unittest.skipUnless(hasattr(os, "symlink"), "needs symlinks")
    def test_type_change_is_counted(self):
        r = self.run_map("suggest", "TYPE-1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("lib/link", self.paths(r))   # regular file at the ref after the type change

    def test_git_failure_is_exit_2_not_nothing_found(self):
        with self.assertRaises(maptool.GitFailure):
            maptool.run_bytes(wl.Git(str(self.root)), "no-such-subcommand")
        with mock.patch.object(maptool, "search_commits", side_effect=maptool.GitFailure("boom")), \
                mock.patch("sys.stderr"):
            self.assertEqual(maptool.main(["--root", str(self.root), "suggest", "WA-1"]), 2)

    def test_git_calls_pin_rename_detection(self):
        self.assertIn("diff.renames=true", maptool.GIT_CONFIG)

    def test_shallow_boundary_is_skipped_not_diffed_against_the_empty_tree(self):
        with tempfile.TemporaryDirectory() as d:
            clone = Path(d) / "clone"
            subprocess.run(["git", "clone", "-q", "--depth", "1", "file://" + str(self.root), str(clone)],
                           check=True, capture_output=True, env=subprocess_env())
            write_config(clone, main_ref="main")
            r = self.run_map("suggest", "TYPE-1", cwd=clone)   # the boundary commit is the tip
            self.assertIn("shallow", r.stderr, r.stderr)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertEqual(self.paths(r), [])

    def test_parse_numstat_rename_and_binary(self):
        raw = b"3\t1\tlib/a\0-\t-\tlib/bin\0" + b"2\t0\t\0lib/old\0lib/new\0" + b"1\t1\tlib/z\0"
        self.assertEqual(maplib_free_parse(raw), [("lib/a", 4), ("lib/bin", 0), ("lib/new", 2), ("lib/z", 2)])


class ParserEdges(unittest.TestCase):
    HEAD = "<!-- wiki-map v1 -->\n## Where to look\n\n"

    def test_backtick_fence_with_backtick_in_info_is_not_a_fence(self):
        text = "``` not `a fence`\n" + self.HEAD + "- `a.py` — x\n"
        self.assertTrue(maplib.parse_map(text).usable)
        fenced = "```py\n" + self.HEAD + "- `a.py` — x\n```\n"
        self.assertIsNone(maplib.parse_map(fenced))
        self.assertEqual(maplib._fenced_lines(["``` a`b", "x"]), [False, False])

    def test_indented_h2_ends_the_section(self):
        s = maplib.parse_map(self.HEAD + "- `a.py` — x\n   ## Next\n- `b.py` — y\n")
        self.assertTrue(s.usable, s.issues)
        self.assertEqual([e.path for e in s.entries], ["a.py"])

    def test_other_list_markers_are_s18(self):
        for marker in ("* ", "+ ", "-\t"):
            with self.subTest(marker=repr(marker)):
                s = maplib.parse_map(self.HEAD + "- `a.py` — x\n" + marker + "`b.py` — y\n")
                self.assertFalse(s.usable)
                self.assertIn("S18", codes(s))

    def test_mask_pointers_covers_invalid_and_duplicate_maps(self):
        text = (self.HEAD + "- `src/[[helper-fn]].py` `v9.9.9` — no role\n" + "- `x/[[other-one]] unclosed\n\n"
                + self.HEAD + "- `vendor/v1.2.3/a.py` — dup\n")
        out = maplib.mask_pointers(text)
        for gone in ("[[helper-fn]]", "v9.9.9", "[[other-one]]", "v1.2.3"):
            self.assertNotIn(gone, out)
        self.assertEqual(out.count("\n"), text.count("\n"))

    def test_mask_keeps_role_text_and_stops_at_the_parser_boundaries(self):
        text = (self.HEAD + "- `a/[[hidden-one]].py` `v1.0.0` — role with `v9.9.9` and [[role-link]]\n"
                "<!-- note -->\n- `b/[[after-comment]].py` — x\n"
                "## Other\n- `c/[[after-h2]].py` — y\n")
        out = maplib.mask_pointers(text)
        self.assertNotIn("[[hidden-one]]", out)
        self.assertNotIn("v1.0.0", out)
        self.assertIn("`v9.9.9`", out)
        self.assertIn("[[role-link]]", out)
        self.assertIn("[[after-comment]]", out)
        self.assertIn("[[after-h2]]", out)
        self.assertEqual(maplib.mask_pointers("# T\n\nnothing\n"), "# T\n\nnothing\n")

    def test_indented_heading_is_accepted(self):
        for heading in ("  ## Where to look", "   ## Where to look  "):
            s = maplib.parse_map("<!-- wiki-map v1 -->\n" + heading + "\n\n- `a.py` — x\n")
            self.assertTrue(s.usable, (heading, s.issues))
        self.assertFalse(maplib.parse_map("<!-- wiki-map v1 -->\n    ## Where to look\n\n- `a.py` — x\n").usable)

    def test_indented_and_ordered_items_are_s18_after_a_valid_bullet(self):
        for item in ("  * `b.py` — y", " + `b.py` — y", "1. `b.py` — y", "2) `b.py` — y", "  - `b.py` — y"):
            with self.subTest(item=item):
                s = maplib.parse_map(self.HEAD + "- `a.py` — x\n" + item + "\n")
                self.assertFalse(s.usable)
                self.assertIn("S18", codes(s))
        ok = maplib.parse_map(self.HEAD + "- `a.py` — x\n    continuation text\n\nplain prose\n")
        self.assertTrue(ok.usable, ok.issues)

    def test_map_for_page_only_reads_top_level_files_inside_the_wiki(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            wiki = root / WIKI_DIR
            wiki.mkdir(parents=True)
            body = "# T\n\n" + self.HEAD + "- `a.py` — x\n"
            (wiki / "ok.md").write_text(body)
            (wiki / "sub").mkdir()
            (wiki / "sub" / "deep.md").write_text(body)
            (root / ".claude" / "guide.md").write_text(body)
            outside = root / "outside.md"
            outside.write_text(body)
            try:
                os.symlink(str(outside), str(wiki / "link.md"))
            except OSError:
                pass
            cfg = wl.config_for(str(root))
            self.assertIsNotNone(maplib.map_for_page(str(root), cfg, "ok.md"))
            for name in ("MEMORY.md", "index.md", "index-a.md"):
                (wiki / name).write_text(body)
                self.assertIsNone(maplib.map_for_page(str(root), cfg, name), name)
            for bad in ("../guide.md", "sub/deep.md", "link.md", "/etc/passwd", "ok.txt", "missing.md", "..", ""):
                with self.subTest(bad=bad):
                    self.assertIsNone(maplib.map_for_page(str(root), cfg, bad))


class ContainmentAndOrder(unittest.TestCase):
    MAPTEXT = "<!-- wiki-map v1 -->\n## Where to look\n\n- `lib/a.py` `A.run` — entry\n"

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = d.name

    def test_lookup_and_hook_ignore_an_index_link_outside_the_wiki(self):
        make_wiki(self.root, {"in.md": "# In\n\nplain\n"},
                  "- [Guide](../guide.md) — zebrafish quagga\n- [In](in.md) — zebrafish quagga\n")
        (Path(self.root) / ".claude" / "guide.md").write_text("# G\n\n" + self.MAPTEXT)
        out = run_tool("lookup.py", "quagga", cwd=self.root, WAYMARK_ROOT=self.root).stdout
        self.assertNotIn("Where to look", out)
        hook = run_tool("prompt_hook.py", "zebrafish quagga", cwd=self.root, WAYMARK_ROOT=self.root).stdout
        self.assertNotIn("where:", hook)

    def test_lookup_prints_the_map_before_the_status_block_and_json_has_path_and_ref(self):
        page = PAGE.replace("<!-- history -->", "<!-- history -->", 1) + "\n" + self.MAPTEXT + "- `feat:lib/n.py` — new\n"
        make_wiki(self.root, {"demo.md": page}, "- [Demo](demo.md) — zebrafish quagga\n")
        sync = run_tool("status.py", "sync", cwd=self.root, WAYMARK_ROOT=self.root)
        self.assertEqual(sync.returncode, 0, sync.stdout + sync.stderr)
        out = run_tool("lookup.py", "quagga demo", cwd=self.root, WAYMARK_ROOT=self.root).stdout
        self.assertIn("Where to look:", out, out)
        self.assertLess(out.index("Where to look:"), out.index("Current status"))
        data = json.loads(run_tool("lookup.py", "--json", "quagga demo", cwd=self.root, WAYMARK_ROOT=self.root).stdout)
        entries = data["hits"][0]["map"]
        self.assertEqual((entries[0]["pointer"], entries[0]["path"], entries[0]["ref"]), ("lib/a.py", "lib/a.py", None))
        self.assertEqual((entries[1]["path"], entries[1]["ref"]), ("lib/n.py", "feat"))

    def test_json_has_no_three_hit_cap(self):
        pages = {"t%d.md" % i: "# T%d\n\n" % i + self.MAPTEXT for i in range(5)}
        make_wiki(self.root, pages, "".join("- [T%d](t%d.md) — zebrafish quagga\n" % (i, i) for i in range(5)))
        data = json.loads(run_tool("lookup.py", "--json", "quagga", cwd=self.root, WAYMARK_ROOT=self.root).stdout)
        self.assertEqual(sum(1 for h in data["hits"] if "map" in h), 5)
        text = run_tool("lookup.py", "quagga", cwd=self.root, WAYMARK_ROOT=self.root).stdout
        self.assertEqual(text.count("Where to look:"), 3)


if __name__ == "__main__":
    unittest.main()
