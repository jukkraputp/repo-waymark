"""Regression tests for the third code review of 0.2.0. Each one failed on the reviewed commit."""
import os
from pathlib import Path
import unittest

from helpers import git
import definitions
import learn_hook
import maplib
import test_review_findings as first

ASK = "zebrafish quagga"
CART = "class Cart:\n    def total(self):\n        return 1\n"


class Definitions(unittest.TestCase):
    def none(self, path, text, symbol):
        self.assertFalse(definitions.find(path, text, symbol))

    def test_a_block_inside_a_class_header_is_not_the_body(self):
        self.none("a.js", "class Cart extends class Base { total() { return 1; } } {}\n", "Cart.total")
        self.none("a.ts", "class Cart<T = { total(): void }> {\n}\n", "Cart.total")
        self.none("a.js", "export default class extends Base {\n  total() {\n  }\n}\n", "extends.total")

    def test_a_file_name_is_an_owner_only_where_files_are_modules(self):
        self.none("Billing.java", "package shipping;\nclass Cart { void pay() {} }\n", "Billing.Cart.pay")
        self.none("Cart.ts", "function total() {\n}\n", "Cart.total")
        self.assertTrue(definitions.find("billing.py", CART, "billing.Cart.total"))

    def test_javascript_literals(self):
        for text in ("export default /; function phantom() {}/;\n",
                     "export default `start ${` ; function phantom() {} `} end`;\n",
                     "f(a) / 2; function phantom() {} / 3;\n",
                     "const a = b\n/* ` */; const t = `x ${ { a: '}' } } ; function phantom() {} `;\n"):
            with self.subTest(text=text):
                self.none("a.js", text, "phantom")
        text = "const half = size / 2; const url = `${a}/b`;\nconst re = /[/'`]{/;\nfunction real() {\n}\nconst el = <A b={x} />;\n"
        self.assertTrue(definitions.find("a.tsx", text, "real"))

    def test_aliases_inside_a_block_are_not_file_level(self):
        self.none("a.ts", "function outer() {\n  type Secret = string\n}\n", "Secret")
        self.none("a.rs", "trait Runner {\n    type Item;\n}\n", "Item")
        self.assertTrue(definitions.find("a.ts", "function f() {\n}\ntype Open = string\n", "Open"))

    def test_code_that_is_switched_off_is_not_a_definition(self):
        self.none("a.cs", "#if false\nclass Ghost { public static void Run() {} }\n#endif\n", "Ghost.Run")
        self.none("a.py", "if False:\n    def ghost(): pass\n", "ghost")

    def test_a_definition_ends_at_its_own_brace(self):
        before = "class Cart {\n  int total() {\n    return 1;\n  }}\n"
        after = "class Cart {\n  int total() {\n    return 1;\n  }\n  int tax() {\n    return 2;\n  }\n}\n"
        want = maplib.definition(before, "Cart.total", "Cart.java")
        self.assertTrue(want)
        self.assertEqual(want, maplib.definition(after, "Cart.total", "Cart.java"))


class Pointers(first.Repo):
    def one(self, prompt=ASK):
        lines = self.pointers(prompt)
        self.assertEqual(len(lines), 1, lines)
        return lines[0]

    def test_a_ref_is_kept_when_the_checkout_has_the_member_under_another_owner(self):
        self.file("cart.py", CART)
        self.commit()
        git(self.root, "checkout", "--quiet", "-b", "feat")
        self.file("cart.py", CART.replace("Cart", "Order"))
        self.wiki("`main:cart.py` `Cart.total` — zebrafish quagga")
        self.commit()
        self.assertEqual(self.one(), "`main:cart.py` `Cart.total` — zebrafish quagga")

    def test_a_plain_pointer_does_not_hold_under_another_owner(self):
        self.file("cart.py", CART.replace("Cart", "Order"))
        self.wiki("`cart.py` `Cart.total` — zebrafish quagga")
        self.commit()
        self.assertIn("no `Cart.total` there now", self.one())

    def test_inherited_and_package_qualified_members_still_hold(self):
        self.file("lib/cart.py", CART + "\nclass Small(Cart):\n    pass\n")
        for symbol in ("Small.total", "lib.cart.Cart.total", "shop.lib.Cart.total"):
            with self.subTest(symbol=symbol):
                self.wiki("`lib/cart.py` `%s` — zebrafish quagga" % symbol)
                self.assertEqual(self.one(), "`lib/cart.py` `%s` — zebrafish quagga" % symbol)

    def test_a_renamed_file_must_still_have_the_owner(self):
        self.file("cart.py", "".join("# preamble %d\n" % i for i in range(40)) + CART)
        self.wiki("`cart.py` `Cart.total` — zebrafish quagga")
        self.commit()
        git(self.root, "mv", "cart.py", "archive.py")
        text = Path(self.root, "archive.py").read_text(encoding="utf-8")
        self.file("archive.py", text.replace("class Cart", "class Order"))
        git(self.root, "add", "-A")
        self.assertNotIn("archive.py", self.one())

    def test_the_old_file_on_main_must_have_the_symbol(self):
        self.file("cart.py", CART)
        self.wiki("`cart.py` `Cart.missing` — zebrafish quagga")
        self.commit()
        git(self.root, "checkout", "--quiet", "-b", "feat")
        git(self.root, "rm", "--quiet", "cart.py")
        self.commit()
        self.assertIn("no `Cart.missing` there now", self.one())

    def test_two_owners_in_one_file_are_two_places(self):
        self.file("types.py", CART + CART.replace("Cart", "Order"))
        self.wiki("`old.py` `total` — zebrafish quagga")
        self.commit()
        self.assertNotIn("types.py", self.one())

    def test_a_search_that_was_cut_short_claims_nothing_about_the_symbol(self):
        self.file("real.py", CART)
        for i in range(60):
            self.file("n%d.py" % i, "# total\n")
        self.wiki("`old.py` `Cart.total` — zebrafish quagga")
        self.commit()
        self.assertEqual(self.one(), "`old.py` `Cart.total` — zebrafish quagga (not here now; fix .claude/memory/t.md)")

    def test_a_trap_that_is_not_here_is_dropped_whatever_its_ref(self):
        self.file("old.py", "def parse_map(): pass\n")
        self.file("live.py", "x = 1\n")
        self.wiki("Trap: `HEAD:old.py` `parse_map` — old", "`live.py` — parse map")
        self.commit()
        os.remove(os.path.join(self.root, "old.py"))
        self.assertEqual(self.pointers("parse_map"), ["`live.py` — parse map"])


class Searching(first.Search):
    def test_what_to_do_ranks_the_bullet_that_says_it_first(self):
        bullets = self.load("`a.py` `list_items` — สินค้า", "`b.py` `edit_items` — แก้สินค้า")
        self.assertEqual(self.found(bullets, "แก้สินค้า")[0], "edit_items")
        self.assertEqual(self.found(bullets, "สินค้า")[0], "list_items")

    def test_the_same_member_of_another_type_is_not_an_answer(self):
        bullets = self.load("`a.py` `Admin.PaymentClient.processPayment` — x")
        self.assertEqual(self.found(bullets, "Public.PaymentClient.processPayment"), [])
        self.assertEqual(self.found(bullets, "PaymentClient.processPayment"), ["Admin.PaymentClient.processPayment"])
        self.assertEqual(self.found(bullets, "client.processPayment payment"), ["Admin.PaymentClient.processPayment"])


class Commands(first.Learning):
    def setUp(self):
        super().setUp()
        for name in ("PRIVATE_PATTERN", "p", "src.py", "ignore.txt"):
            self.file(name, "x\n")

    def paths(self, command):
        return {os.path.basename(p) for _, paths in learn_hook.classify_command(command, self.root) for p in paths}

    def test_a_pattern_a_comment_or_a_script_is_never_a_path(self):
        for command in ("rg --ignore-file ignore.txt PRIVATE_PATTERN /outside", "git grep --max-depth 1 PRIVATE_PATTERN -- src.py",
                        "git grep PRIVATE_PATTERN HEAD -- src.py", "rg --some-new-option x PRIVATE_PATTERN src.py",
                        "grep --color PRIVATE_PATTERN src.py", "printf '%s\\n' '>' PRIVATE_PATTERN", "printf '%s\\n' \\> PRIVATE_PATTERN",
                        "cat <<'!'\ncat PRIVATE_PATTERN\n!\n", "cat <<-\"E O\"\ncat PRIVATE_PATTERN\n\tE O\ncat src.py",
                        "cat src.py # PRIVATE_PATTERN", "sed -n p src.py", "sed -n -e PRIVATE_PATTERN src.py", "sed -i '' p src.py",
                        "sed -i.bak p src.py", "head -n p src.py", "cat $(echo src.py; echo PRIVATE_PATTERN)",
                        "(cd /; cat PRIVATE_PATTERN)", "cd /nowhere; cat PRIVATE_PATTERN", "echo '; cat PRIVATE_PATTERN'"):
            with self.subTest(command=command):
                self.assertFalse(self.paths(command) & {"PRIVATE_PATTERN", "p"})

    def test_ordinary_commands_are_still_read(self):
        root = os.path.basename(self.root)
        for command, want in (("rg -n 'a b' src", [("s", {"src"})]), ("cd src && grep -rn x . | head -5", [("s", {"src"})]),
                              ("git grep -n x", [("s", {root})]), ("sed -n '1,40p' src.py", [("r", {"src.py"})]),
                              ("cat src.py 2>/dev/null; echo done", [("r", {"src.py"})]), ("sed -i 's/a/b/' src.py", [("e", {"src.py"})]),
                              ("cat > src.py <<'EOF'\nit's\nEOF\nrg x src", [("e", {"src.py"}), ("s", {"src"})]),
                              ("find . -name '*.py' | xargs cat", [("s", {root})]), ("head -40 src.py", [("r", {"src.py"})]),
                              ("rg x src && \\\n cat src.py", [("s", {"src"}), ("r", {"src.py"})])):
            with self.subTest(command=command):
                got = [(k, {os.path.basename(p) for p in paths}) for k, paths in learn_hook.classify_command(command, self.root)]
                self.assertEqual(got, want)

    def test_events_without_a_prompt_id_are_not_counted(self):
        for _ in range(6):
            self.tool("Grep", pattern="x", prompt_id=None)
        self.read(prompt_id=None)
        self.assertIsNone(self.stop(prompt_id="new"))
        for _ in range(6):
            self.tool("Grep", pattern="x", prompt_id=None)
        self.read(prompt_id=None)
        self.assertIsNone(self.stop(prompt_id=None))


# The helpers' own tests run in their own module.
for base in (first.Search, first.Learning):
    for name in [n for n in vars(base) if n.startswith("test_")]:
        for child in (Searching, Commands):
            if issubclass(child, base):
                setattr(child, name, None)

if __name__ == "__main__":
    unittest.main()
