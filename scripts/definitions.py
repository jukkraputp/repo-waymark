"""Where a symbol is defined in a source file. Used by maplib.py. Standard library only, Python 3.9+.

Python is read with `ast`. Brace languages are split into nested scopes after comments and strings are
blanked out, and Lua is read by its `function … end` lines. Only definitions at file level or directly in
types count. Every name carries its owner chain, so `Cart.total` never means another type's `total`. A
wrong answer sends an agent to the wrong place, so what is not recognized for certain is left out.
"""
import ast
import posixpath
import re
from functools import lru_cache

# Languages whose results were compared with tree-sitter on real projects. Others are not judged.
BRACES = {".dart", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".java", ".kt", ".kts", ".go", ".rs", ".swift", ".cs"}
SCRIPT = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"}
FUNCTION_KEYWORD = {".go", ".rs", ".kt", ".kts", ".swift"}   # a function always says func, fn or fun
LUA = {".lua", ".luau"}
_SEPARATOR = re.compile(r"\.|::|#|:")

_COMMENT = r"//[^\n]*|/\*.*?(?:\*/|\Z)"
_STRING = r"|\"\"\".*?(?:\"\"\"|\Z)|\"(?:\\.|[^\"\\\n])*\""
_CHARACTER = r"|'(?:\\[^'\n]+|[^'\\\n]|\\')'"   # 'a' is a character, and <'a> is not
_SCRIPT_NOISE = re.compile(_COMMENT + _STRING + r"|'''.*?(?:'''|\Z)|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*(?:`|\Z)", re.S)
_GO_NOISE = re.compile(_COMMENT + _STRING + _CHARACTER + r"|`[^`]*(?:`|\Z)", re.S)
_DIRECTIVE_NOISE = re.compile(
    _COMMENT + r"|@\"(?:\"\"|[^\"])*\"|^[ \t]*#(?:if|elif|elseif|else|endif|region|endregion|pragma|nullable|define)\b[^\n]*"
    + _STRING + _CHARACTER, re.S | re.M)
_RUST_NOISE = re.compile(_COMMENT + r"|\bb?r(#*)\".*?\"\1|\"(?:\\.|[^\"\\])*\"" + _CHARACTER, re.S)
_CHARACTER_NOISE = re.compile(_COMMENT + _STRING + _CHARACTER, re.S)
_JS_REGEX = re.compile(r"(?<=[=(,:\[!&|?;{}>\n])[ \t]*/(?![/*])(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\n\[])+/[a-z]*")
_LUA_NOISE = re.compile(r"--\[(=*)\[.*?(?:\]\1\]|\Z)|--[^\n]*|\[(=*)\[.*?(?:\]\2\]|\Z)|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'", re.S)
_ANNOTATION = re.compile(r"\s*(?:@[\w.]+(?:\s*\((?:[^()]|\([^()]*\))*\))?|#?!?\[[^\]]*\])")
_CONTAINER = re.compile(r"^(?:[\w()]+\s+)*?(?:class|struct|interface|trait|mixin|enum|object|module|namespace|record"
                        r"|extension(?:\s+type)?)\s+(?!(?:on|class|func|fun|var|let|val)\b)(?:\w+\.)*([\w$]+)")
_ALIAS = re.compile(r"^(?:export\s+|declare\s+|pub(?:\([^)]*\))?\s+|public\s+|internal\s+)*(?:type|typealias|typedef)\s+([\w$]+)", re.M)
_GO_TYPE = re.compile(r"^type\s+(\w+)\b")
_IMPL = re.compile(r"^(?:unsafe\s+)?impl\b(?:.*\bfor\s+|\s*(?:<.*?>\s+)?(?!.*\bfor\b))&?(?:'\w+\s+)?(?:mut\s+)?(?:\w+::)*(\w+)\s*(?:<|$)", re.S)
_GO_METHOD = re.compile(r"^func\s*\(\s*(?:\w+\s+)?\*?\s*(\w+)(?:\[[^\]]*\])?\s*\)\s*(\w+)")
_KEYWORD_FUNCTION = re.compile(r"^(?:[\w()]+\s+)*?(?:function\*?|func|fn|fun|def)\s+(?:<[^>]*>\s*)?([\w$]+)\s*(?=[<(\[])(?!<[^()]*>\s*\.)")
_GETTER = re.compile(r"^(?:[\w<>,\[\]?]+\s+)*?get\s+(\w+)\s*(?:\(\s*\))?\s*(?::[^=]*)?$")
_ASSIGNED = re.compile(r"^(?:[\w<>,\[\]?.]+\s+)*?([\w$]+)\s*(?::[^=]*)?=(?![=>])", re.S)
_CALLABLE = re.compile(r"^(?P<before>[^()=]*?)(?P<name>[\w$]+(?:::\w+)*)\s*(?:<[^()]*>)?\s*\(", re.S)
_NOT_DECLARED = {"return", "new", "await", "throw", "else", "case", "yield", "in", "not", "if", "while", "for", "do",
                 "delete", "typeof", "import", "from", "using", "goto", "defer", "go", "switch", "match", "with", "catch",
                 "try", "assert", "print", "guard", "when", "foreach", "lock", "synchronized", "super", "this"}
_NOT_NAMES = _NOT_DECLARED | {"function", "func", "fun", "fn", "extends", "implements", "where"}


def _blank(match):
    return re.sub(r"[^\n]", " ", match[0])


def _last_declaration(header):
    """(offset, text) of the declaration that ends the header. Without semicolons, earlier statements come
    first: a line break outside brackets starts a new one, except after or before a line that continues."""
    depth, start = 0, 0
    for i, char in enumerate(header):
        if char in "([<":
            depth += 1
        elif char in ")]" or (char == ">" and header[i - 1:i] not in ("=", "-")):
            depth = max(0, depth - 1)
        elif char == "\n" and depth == 0 and header[start:i].strip():
            after = header[i:].lstrip()
            annotated = _ANNOTATION.sub("", header[start:i]).strip() == ""
            joined = re.search(r"(?:[=+|&,.?:]|->|\b(?:where|extends|implements|with))\s*$", header[start:i])
            if after and not annotated and not joined and not re.match(r"[{:,.)]|->|=>|(?:where|throws|extends|implements|with|on)\b", after) \
                    and not re.search(r"\bwhere\b", header[start:i]):
                start = i + 1
    return start, header[start:]


def _declared(header, in_type, ext):
    """(chain, kind) for the text in front of a block, an arrow or a semicolon, or None. The kind is "type",
    "member", or "extends" for a block that adds to a type which is defined elsewhere."""
    text = header.lstrip(", \t\n")
    while True:
        match = _ANNOTATION.match(text)
        if not match or not match[0].strip():
            break
        text = text[match.end():]
    text = re.split(r"\bwhere\b", text)[0].strip()   # Rust, Swift and C# constraints
    if re.match(r"(?:unsafe\s+)?impl\b", text):
        match = _IMPL.match(text)
        return ((match[1],), "extends") if match else None
    if not text or text.count("(") != text.count(")"):
        return None
    match = _GO_METHOD.match(text)
    if match:
        return (match[1], match[2]), "member"
    first = re.match(r"\w+", text)
    if first and first[0] in _NOT_DECLARED:
        return None
    for pattern in (_GO_TYPE, _CONTAINER):
        match = pattern.match(text)
        if match and not (ext == ".cs" and re.search(r"\bobject\s", match[0])):   # `object` is a return type in C#
            return (match[1],), "extends" if ext == ".swift" and "extension" in match[0].split() else "type"
    match = _KEYWORD_FUNCTION.match(text)
    if match:
        return (match[1],), "member"
    for pattern in (_GETTER, _ASSIGNED):
        match = pattern.match(text)
        if match and match[1] not in _NOT_NAMES:
            return (match[1],), "member"
    if ext in FUNCTION_KEYWORD:
        return None
    match = _CALLABLE.match(text)
    if not match or match["name"] in _NOT_NAMES or match["before"].rstrip().endswith((".", "!", "?.")) \
            or match["before"].count("<") != match["before"].count(">"):
        return None
    if not match["before"].strip() and not in_type and "::" not in match["name"]:
        return None   # `run(x) {` outside a type is a call with a block
    return tuple(match["name"].split("::")), "member"


def _brace_definitions(text, ext):
    noise = {".go": _GO_NOISE, ".rs": _RUST_NOISE, ".cs": _DIRECTIVE_NOISE, ".swift": _DIRECTIVE_NOISE}.get(
        ext, _SCRIPT_NOISE if ext in SCRIPT or ext == ".dart" else _CHARACTER_NOISE)
    if ext in (".rs", ".kt", ".kts", ".swift") and any(m[0].startswith("/*") and "/*" in m[0][2:] for m in noise.finditer(text)):
        raise ValueError("comments nest in this language, and this file does it")
    clean = noise.sub(_blank, text)
    if ext in SCRIPT:
        clean = _JS_REGEX.sub(_blank, clean)
    found, scopes, start, parens = [], [], 0, 0

    def chain():
        """Names of the enclosing types, or None inside a function or an unknown block."""
        names = ()
        for scope in scopes:
            if scope["names"] is None:
                return None
            names += scope["names"]
        return names

    def declare(end):
        outer = chain()
        if outer is None:
            return None
        offset, header = _last_declaration(clean[start:end])
        declared = _declared(header, bool(outer), ext)
        if declared is None:
            return None
        return outer + declared[0], declared[1], start + offset + len(header) - len(header.lstrip(", \t\n"))

    for match in re.finditer(r"[{}();]", clean):
        char, at = match[0], match.start()
        if char == "(":
            parens += 1
        elif char == ")":
            parens = max(0, parens - 1)
        elif char == "{":
            made = declare(at) if parens == 0 else None
            scopes.append({"names": (made[0][len(chain()):] if made and made[1] != "member" else None), "made": made,
                           "start": start, "parens": parens})
            start, parens = at + 1, 0
        elif char == "}":
            if not scopes:
                return []   # unbalanced: nothing here can be trusted
            scope = scopes.pop()
            if scope["made"] and scope["made"][1] != "extends":
                found.append((scope["made"][0], scope["made"][2], at + 1))
            parens = scope["parens"]
            start = scope["start"] if parens else at + 1
        elif parens == 0:
            segment = clean[start:at]
            arrow = segment.find("=>")
            made = declare(start + arrow) if arrow >= 0 else declare(at) if "=" in segment else None
            if made and made[1] == "member":
                found.append((made[0], made[2], at + 1))
            start = at + 1
    if scopes:
        return []
    known = {names for names, _, _ in found}
    found += [((m[1],), m.start(), m.end()) for m in _ALIAS.finditer(clean) if (m[1],) not in known]
    return [(names, text.count("\n", 0, a), text.count("\n", 0, b - 1) + 1) for names, a, b in found]


def _lua_definitions(text):
    lines = _LUA_NOISE.sub(_blank, text).split("\n")
    found = []
    for i, line in enumerate(lines):
        match = re.match(r"(?:local\s+)?function\s+([\w.:]+)\s*[(<]|(?:local\s+)?([\w.]+)\s*(?::[^=]*)?=\s*function\b", line)
        if match:
            end = i if re.search(r"\bend\b\W*$", line) else next(
                (j for j in range(i + 1, len(lines)) if re.match(r"end\b", lines[j])), None)
            if end is not None:
                found.append((tuple(_SEPARATOR.split(match[1] or match[2])), i, end + 1))
    return found


def _python_definitions(text):
    found = []

    def visit(body, chain):
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                first = min([node.lineno] + [d.lineno for d in node.decorator_list])
                found.append((chain + (node.name,), first - 1, node.end_lineno))
                if isinstance(node, ast.ClassDef):
                    visit(node.body, chain + (node.name,))
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                    if isinstance(target, ast.Name):
                        found.append((chain + (target.id,), node.lineno - 1, node.end_lineno))
            elif isinstance(node, (ast.If, ast.Try)):   # such as a fallback import or a version check
                for part in [node.body, node.orelse] + [h.body for h in getattr(node, "handlers", [])]:
                    visit(part, chain)

    visit(ast.parse(text).body, ())
    return found


@lru_cache(maxsize=64)
def all_definitions(path, text):
    """((owner, …, name), first line index, end line index) of each definition, or None when the language is
    not supported or the file does not parse."""
    ext = posixpath.splitext(path)[1].lower()
    try:
        if ext in (".py", ".pyi"):
            return _python_definitions(text)
        if ext in LUA:
            return _lua_definitions(text)
        return _brace_definitions(text, ext) if ext in BRACES else None
    except (SyntaxError, ValueError, RecursionError):
        return None


def find(path, text, symbol):
    """The definitions of the symbol, or None when the file cannot be judged. `Cart.total` needs `Cart` as
    the direct owner. A first part that is the file's own name stands for the file: `client.connect` is
    `connect` at the top level of `client.py`."""
    parts = tuple(p for p in _SEPARATOR.split(symbol.partition("(")[0].strip()) if p.strip())
    known = all_definitions(path, text.replace("\r\n", "\n"))
    if known is None or not parts:
        return None
    found = [d for d in known if d[0][-len(parts):] == parts]
    if not found and len(parts) > 1 and parts[0] == posixpath.splitext(posixpath.basename(path))[0]:
        found = [d for d in known if d[0] == parts[1:]]
    return found
