"""What definitions.py recognizes in each language. The cases come from comparing it with tree-sitter on
gin, gson, okio, ripgrep, zod, bloc, Alamofire and Newtonsoft.Json."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import definitions  # noqa: E402


def names(path, text):
    known = definitions.all_definitions(path, text)
    return None if known is None else {".".join(chain) for chain, *_ in known}


class Languages(unittest.TestCase):
    def test_go(self):
        text = ("type Skipper func(c *Context) bool\n\nfunc init() {\n}\n\nfunc (e *Engine) Run(addr ...string) (err error) {\n"
                "\tx := `raw \\`\n\treturn\n}\n\nfunc Map[T any](v T) {\n}\n")
        self.assertEqual(names("a.go", text), {"Skipper", "init", "Engine.Run", "Map"})

    def test_rust(self):
        text = ("pub struct Walk<'a> {\n    it: &'a str,\n}\n\nimpl<'a> Walk<'a> {\n    pub(crate) fn new<F>(f: F) -> Walk<'a>\n    where\n"
                "        F: FnMut(&str) -> bool,\n    {\n        let s = r\"{\\\";\n        let c = '{';\n    }\n}\n\n"
                "impl std::fmt::Display for Walk<'_> {\n    fn fmt(&self) {\n    }\n}\n")
        self.assertEqual(names("a.rs", text), {"Walk", "Walk.new", "Walk.fmt"})

    def test_a_block_that_adds_to_a_type_does_not_define_it(self):
        self.assertEqual(names("a.rs", "impl Serialize for Glob {\n    fn serialize(&self) {\n    }\n}\n"), {"Glob.serialize"})
        self.assertEqual(names("a.swift", "extension String.Encoding {\n    class func make() {\n    }\n}\n"), {"Encoding.make"})

    def test_nested_comments_are_not_judged(self):
        self.assertIsNone(names("a.rs", "/*! a/**/b\nlet x = 1; */\nfn run() {\n}\n"))

    def test_typescript(self):
        text = ("const P = /^P(?:(\\d+W)|{)$/;\nexport type Input<T> = T | null;\nexport default function () {\n}\n"
                "export function $make<T extends A>(x: T) {\n}\nclass Box {\n  get size() {\n    return 1;\n  }\n"
                "  refine<C extends (a: this) => unknown>(check: C) {\n  }\n}\n")
        self.assertEqual(names("a.ts", text) - {"Box.refine"}, {"P", "Input", "$make", "Box", "Box.size"})

    def test_kotlin(self):
        text = ("class ByteString\ninternal actual constructor(\n  val data: ByteArray,\n) {\n  fun hex(): String {\n    return \"\"\n  }\n}\n\n"
                "fun Sequence<Path>.collect(a: Int) {\n}\n\nval Suite by testSuite(1) {\n}\n")
        self.assertLessEqual(names("a.kt", text), {"ByteString", "ByteString.hex"})

    def test_csharp(self):
        text = ("#region License\n// don't\n#endregion\nnamespace A.B\n{\n    [TestFixture]\n    public class Reader : Base\n    {\n"
                "        private object Read(string s)\n        {\n            var p = @\"c:\\\";\n        }\n\n"
                "        object ICollection.SyncRoot\n        {\n            get { return this; }\n        }\n    }\n}\n")
        self.assertEqual(names("a.cs", text), {"B", "B.Reader", "B.Reader.Read"})

    def test_java_constants_with_a_body_start_at_their_own_line(self):
        text = "enum Policy {\n  FIRST() {\n    int go(int x) {\n    }\n  },\n\n  SECOND() {\n  };\n}\n"
        found = {".".join(chain): (start, end) for chain, start, end, _ in definitions.all_definitions("a.java", text)}
        self.assertEqual((found["Policy.SECOND"], found["Policy.FIRST"]), ((6, 8), (1, 5)))

    def test_languages_that_were_not_compared_are_not_judged(self):
        for ext in (".c", ".cpp", ".php", ".scala", ".rb"):
            self.assertIsNone(names("a" + ext, "class A {\n}\n"))


if __name__ == "__main__":
    unittest.main()
