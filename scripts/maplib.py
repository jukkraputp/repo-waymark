"""The optional "Where to look" map of a topic page: parser and audit checks.

Used by audit.py, lookup.py, prompt_hook.py and map.py. Standard library only, Python 3.9+.
A map is a list of pointers into the code, written by a person or by Claude after a long search:

    <!-- wiki-map v1 -->
    ## Where to look

    - `lib/app.dart` `App.start` — entry point
    - Trap: `lib/old_client.dart` — the legacy client; use `lib/client.dart`
    - `feature/x:lib/new.dart` — unmerged change, on its branch only

Any topic page may carry one, with or without a status block. Nothing here edits a page.
"""
import os
import posixpath
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wikilib as wl  # noqa: E402

MAP_MARKER = "<!-- wiki-map v1 -->"
MAP_HEADING = "## Where to look"
MAX_ENTRIES = 12
MAX_SYMBOL_FILE_BYTES = 1000000
FILE_MODES = ("100644", "100755")

_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_BULLET_HEAD = re.compile(r"^- (?P<trap>Trap: )?`(?P<pointer>[^`]+)`(?: `(?P<symbol>[^`]+)`)?(?P<rest>.*)$")
_H2 = re.compile(r"^ {0,3}##(?: |\t|$)")
_HEADING = re.compile(r"^ {0,3}## Where to look[ \t]*$")
# Any list item up to three spaces in, in any marker style. Only `- ` at column 0 is a map bullet.
_LIST_ITEM = re.compile(r"^ {0,3}(?:[*+-]|\d{1,9}[.)])(?:[ \t]|$)")
# The pointer (closed, or an unclosed prefix to the end of the line) and the symbol of a list item.
_POINTER_SPAN = re.compile(r"^(?P<lead> {0,3}(?:[*+-]|\d{1,9}[.)])[ \t]+(?:Trap: )?)(?:`[^`]*`|`.*)(?: `[^`]*`)?")
_ROLE = re.compile(r"^ — (?P<role>\S.*)$")
_LINE_SUFFIX = re.compile(r":\d+(?:-\d+)?$")
_SYMBOL_SPLIT = re.compile(r"\.|::|#")
_CHECKED = re.compile(r"^Checked at `([0-9a-f]{7,40})`")
MAX_MOVE_CANDIDATES = 60

# Recognizing definitions line by line, for the common languages. `%s` is the escaped name.
_MODIFIERS = (r"(?:(?:export|default|declare|pub(?:\([^)]*\))?|public|private|protected|internal|static|final|abstract|async"
              r"|override|virtual|inline|extern|sealed|open|suspend|external|readonly|factory|late|unsafe|local|covariant)\s+)*")
_KEYWORDS = (r"(?:class|def|func|function\*?|fn|fun|interface|enum|struct|type|trait|mixin|extension|module|namespace|object"
             r"|record|typedef|const|let|var|val|get|set)")
_NOT_TYPES = (r"(?!(?:return|new|await|throw|else|case|yield|in|not|and|or|if|while|for|do|del|raise|assert|print|delete"
              r"|typeof|import|from|using|package|goto|defer|go|switch|match|with|echo|end|then)\b)")
_TYPE = _NOT_TYPES + r"[A-Za-z_][\w.]*(?:<[^()=]*>)?[\[\]?*&]*"
_DEFINITIONS = tuple(r"^\s*" + p for p in (
    _MODIFIERS + _KEYWORDS + r"\s+(?P<owner>(?:\w+[.:]+)*)%s(?!\w)",                  # def x, class X, function M.x
    r"func\s*\((?P<owner>[^)]*)\)\s*%s(?!\w)",                                      # func (c *Cart) X
    _MODIFIERS + _TYPE + r"\s+(?:(?:get|set)\s+|(?P<owner>(?:\w+::)+))?%s\s*(?:<[^()]*>)?(?:\(|=>|\{)",   # int x(, T Cart::x(
    _MODIFIERS + r"(?!(?:if|for|while|switch|catch|with|return)\b)%s\s*(?:<[^()]*>)?\([^;]*\)\s*(?::[^={;]+)?\{\s*$",   # x(a) {
))
_ASSIGNMENT = r"^(?:(?P<owner>(?:\w+[.:])+))?%s\s*(?::[^=]+)?=(?![=>])"                 # ROWS = {, M.x = function
_CONTAINER = r"\b(?:class|struct|interface|trait|mixin|extension|impl|enum|object|module|namespace|record|type)\b.*(?<!\w)%s(?!\w)"

class MapEntry(object):
    """One map bullet. `ref` is None for a pointer into `main_ref`."""
    __slots__ = ("pointer", "ref", "path", "symbol", "role", "trap", "lineno", "line_suffix")

    def __init__(self, pointer, ref, path, symbol, role, trap, lineno, line_suffix):
        self.pointer, self.ref, self.path, self.symbol = pointer, ref, path, symbol
        self.role, self.trap, self.lineno, self.line_suffix = role, trap, lineno, line_suffix


class MapSection(object):
    """A parsed map. `issues` are S18 problem texts; `start`/`end` are the section's line indexes
    (heading included, end exclusive) or None when the heading is missing."""

    def __init__(self):
        self.entries = []
        self.issues = []
        self.marker_idx = None
        self.start = None
        self.end = None
        self.checked = None   # commit of an optional "Checked at `sha`" line

    @property
    def usable(self):
        return not self.issues and bool(self.entries)


def _fenced_lines(lines):
    """Flags for lines inside (or opening or closing) a backtick or tilde code fence."""
    flags, fence = [], None
    for line in lines:
        m = _FENCE.match(line)
        if fence is None:
            if m and m.group(1)[0] == "`" and "`" in line[m.end():]:
                m = None   # CommonMark: a backtick fence's info string may not contain a backtick
            flags.append(bool(m))
            if m:
                fence = m.group(1)
        else:
            flags.append(True)
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) \
                    and not line.strip().strip(fence[0]):
                fence = None
    return flags


def _section_end(lines, fenced, start):
    """Index where the map section starting at line `start` stops: the next H2 or HTML comment line
    outside a fence, else the end of the text. The parser and `mask_pointers` both use this."""
    for j in range(start + 1, len(lines)):
        stripped = lines[j].strip()
        if not fenced[j] and (_H2.match(lines[j]) or (stripped.startswith("<!--") and stripped.endswith("-->"))):
            return j
    return len(lines)


def split_pointer(pointer):
    """(ref or None, path, line suffix or None) of a backticked pointer, or None when unusable."""
    suffix = None
    body = pointer
    m = _LINE_SUFFIX.search(pointer)
    if m:
        suffix = m.group(0)[1:]
        body = pointer[:m.start()]
    ref = None
    path = body
    if ":" in body:
        ref, _, path = body.partition(":")
        if not ref:
            return None
    if not path.strip():
        return None
    return ref, path, suffix


def parse_map(text):
    """Parse the map section of a page's text; None when the page has no map marker.

    Markers inside code fences are ignored. Parsing never rewrites text."""
    lines = text.replace("\r\n", "\n").split("\n")
    fenced = _fenced_lines(lines)
    markers = [i for i, line in enumerate(lines) if not fenced[i] and line.strip() == MAP_MARKER]
    if not markers:
        return None
    section = MapSection()
    section.marker_idx = markers[0]
    if len(markers) > 1:
        section.issues.append("a page may have only one map section; second `%s` on line %d"
                              % (MAP_MARKER, markers[1] + 1))
    status = next((i for i, line in enumerate(lines) if not fenced[i] and line.strip() == wl.MARKER), None)
    if status is not None:
        history = next((i for i in range(status + 1, len(lines))
                        if not fenced[i] and lines[i].strip() == wl.HISTORY_MARKER), None)
        if history is None or markers[0] < history:
            section.issues.append("on a status page the map must come after `%s`, because the status block "
                                  "ends there; move the section to the end of the page" % wl.HISTORY_MARKER)
    i = markers[0] + 1
    while i < len(lines) and not lines[i].strip():
        i += 1
    if i >= len(lines) or not _HEADING.match(lines[i]):
        section.issues.append("`%s` must be followed by the heading `%s`" % (MAP_MARKER, MAP_HEADING))
        return section
    section.start = i
    end = _section_end(lines, fenced, i)
    section.end = end
    count = 0
    for j in range(i + 1, end):
        line = lines[j].rstrip()
        if fenced[j]:
            continue
        if not line.startswith("- "):
            checked = _CHECKED.match(line)
            section.checked = checked[1] if checked else section.checked
            if _LIST_ITEM.match(line):
                section.issues.append("line %d: use `- ` at the start of the line for a map bullet (`*`, `+`, "
                                      "`-` plus a tab, numbered and indented items are not supported)" % (j + 1))
            continue
        count += 1
        head = _BULLET_HEAD.match(line)
        if not head:
            section.issues.append("line %d: a bullet must start with a backticked pointer" % (j + 1))
            continue
        role = _ROLE.match(head.group("rest"))
        if not role:
            section.issues.append("line %d: a bullet needs ` — ` and a role after the pointer" % (j + 1))
            continue
        split = split_pointer(head.group("pointer"))
        if split is None:
            section.issues.append("line %d: pointer `%s` has no path" % (j + 1, head.group("pointer")))
            continue
        ref, path, suffix = split
        section.entries.append(MapEntry(head.group("pointer"), ref, path, head.group("symbol"),
                                        role.group("role").strip(), bool(head.group("trap")), j + 1, suffix))
    if count == 0:
        section.issues.append("the map has no bullets (use 1 to %d)" % MAX_ENTRIES)
    elif count > MAX_ENTRIES:
        section.issues.append("the map has %d bullets (max %d)" % (count, MAX_ENTRIES))
    return section


def load_map(path):
    """The page's map section, or None when it has none or cannot be read. Never raises."""
    try:
        return parse_map(wl.read(path))
    except Exception:
        return None


def usable_map(path):
    """The page's map when it is valid and has entries, else None."""
    section = load_map(path)
    return section if section is not None and section.usable else None


def mask_pointers(text):
    """The text with the pointer and symbol of every map list item removed, valid map or not.

    Other scans (wikilinks, links, release tags) must not read pointer paths: `src/[[helper]].py`
    or a tag-like path is a path, not a link or a release. Role text stays visible. An unclosed
    pointer prefix is masked to the end of its line. Sections are bounded exactly as the parser
    bounds them, and line numbers are preserved."""
    lines = text.split("\n")
    fenced = _fenced_lines([l.rstrip("\r") for l in lines])
    markers = [i for i, l in enumerate(lines) if not fenced[i] and l.strip() == MAP_MARKER]
    if not markers:
        return text
    for m in markers:
        start = m
        k = m + 1
        while k < len(lines) and not lines[k].strip():
            k += 1
        if k < len(lines) and not fenced[k] and _HEADING.match(lines[k].rstrip("\r")):
            start = k
        for j in range(start + 1, _section_end(lines, fenced, start)):
            if not fenced[j]:
                lines[j] = _POINTER_SPAN.sub(lambda mo: mo.group("lead"), lines[j], count=1)
    return "\n".join(lines)


strip_pointers = mask_pointers


def _page_file(root, cfg, name):
    """Absolute path of a plain top-level topic file inside the wiki directory, else None."""
    if not isinstance(name, str) or not name.endswith(".md") or name != os.path.basename(name) \
            or name in (".md", "..md") or "\0" in name:
        return None
    wiki = os.path.realpath(wl.wiki_dir(root, cfg))
    path = os.path.join(wiki, name)
    real = os.path.realpath(path)
    if os.path.dirname(real) != wiki or not os.path.isfile(real):
        return None
    # Same eligibility as the wiki's topic inventory: no MEMORY.md, index.md or index-*.md.
    if name not in {os.path.basename(p) for p in wl.page_files(root, cfg)}:
        return None
    return path


def parsed_map_for_page(root, cfg, name):
    """The parsed map of a top-level topic page (valid or not), or None. Never reads outside the wiki."""
    path = _page_file(root, cfg, name)
    return load_map(path) if path else None


def map_for_page(root, cfg, name):
    """The valid, non-empty map of a top-level topic page, or None. Shared by lookup and the hook."""
    section = parsed_map_for_page(root, cfg, name)
    return section if section is not None and section.usable else None


def is_only_map(root, cfg, name):
    """Whether a topic page holds nothing beyond its title, a line or two about it, and a usable map."""
    path = _page_file(root, cfg, name)
    section = usable_map(path) if path else None
    if section is None:
        return False
    lines = wl.read(path).split("\n")
    rest = [l for l in lines[:section.marker_idx] + lines[section.end:] if l.strip() and not l.startswith("# ")]
    return len(rest) <= 2


class GitError(Exception):
    """A Git read failed (not "the file is absent"); only raised when blob_at is called strict."""


def blob_at(git, commit, tree_path, strict=False):
    """Object id of the regular file at `commit:tree_path`, else None.

    A directory, symlink or submodule is not a file. `tree_path` is relative to the Git top level
    (use `git.project_path`). With `strict`, a failing `git ls-tree` raises GitError instead of
    reading as "not a file"."""
    key = ("blob", commit, tree_path)
    if key not in git._cache:
        found = None
        rc, out = git.run("ls-tree", "--full-tree", "-z", commit, "--", tree_path)
        if rc != 0 and strict:
            raise GitError("git ls-tree failed (exit %d) for %s:%s" % (rc, commit[:12], tree_path))
        if rc != 0:
            return None     # a failure is not cached, so a later strict call still sees it
        for record in out.split("\0"):
            meta, _, name = record.partition("\t")
            if name == tree_path:
                parts = meta.split()
                if len(parts) == 3 and parts[1] == "blob" and parts[0] in FILE_MODES:
                    found = parts[2]
                break
        git._cache[key] = found
    return git._cache[key]


def blob_text(git, oid):
    """Text of a blob, or None when it is larger than MAX_SYMBOL_FILE_BYTES or unreadable."""
    key = ("text", oid)
    if key not in git._cache:
        text = None
        rc, out = git.run("cat-file", "-s", oid)
        if rc == 0 and out.strip().isdigit() and int(out.strip()) <= MAX_SYMBOL_FILE_BYTES:
            rc, body = git.run("cat-file", "blob", oid)
            if rc == 0:
                text = body
        git._cache[key] = text
    return git._cache[key]


def symbol_name(symbol):
    """The last segment of a symbol: `Type::member`, `Class#method`, `a.b()` give the member name."""
    head = symbol.partition("(")[0]
    parts = [p for p in _SYMBOL_SPLIT.split(head) if p.strip()]
    return parts[-1].strip() if parts else ""


def has_symbol(text, symbol):
    """Whether the symbol's last segment is a whole word in the text (true when there is no symbol)."""
    name = symbol_name(symbol) if symbol else ""
    return not name or bool(re.search(r"(?<!\w)%s(?!\w)" % re.escape(name), text))


def _indent(line):
    return len(line) - len(line.lstrip())


def _owned(lines, at, written, owner):
    """Whether the definition on line `at` belongs to `owner`: written next to the name, or enclosing it."""
    if re.search(r"(?<!\w)%s(?!\w)" % re.escape(owner), written or ""):
        return True
    depth = _indent(lines[at])
    for line in reversed(lines[:at]):
        if line.strip() and _indent(line) < depth:
            if re.search(_CONTAINER % re.escape(owner), line):
                return True
            depth = _indent(line)
            if depth == 0:
                break
    return False


def find_definitions(text, symbol, path=None):
    """Indexes of the lines that define the symbol. With an owner, as in `Cart.total`, only definitions of
    that owner count; an owner that is just the file's own name is ignored. Calls, imports and other
    mentions never count. Heuristic: an unusual declaration is missed, not guessed."""
    parts = [p.strip() for p in _SYMBOL_SPLIT.split(symbol.partition("(")[0]) if p.strip()]
    if not parts:
        return []
    name, owner = re.escape(parts[-1]), parts[-2] if len(parts) > 1 else None
    if owner and path and owner == posixpath.splitext(posixpath.basename(path))[0]:
        owner = None
    lines = text.replace("\r\n", "\n").split("\n")
    mentions = [i for i, line in enumerate(lines) if parts[-1] in line]
    for patterns in (_DEFINITIONS, (_ASSIGNMENT,)):
        found = []
        for i in mentions:
            match = next((m for m in (re.search(p % name, lines[i]) for p in patterns) if m), None)
            if match and (owner is None or _owned(lines, i, match.groupdict().get("owner"), owner)):
                found.append(i)
        if found:
            return found
    return []


def _span(lines, start):
    """The definition's lines from its decorators down to the next line that is not indented deeper."""
    depth = _indent(lines[start])
    end = start + 1
    while end < len(lines):
        body = lines[end].strip()
        if body and _indent(lines[end]) <= depth and body[0] not in "})]{":
            break
        end += 1
    while start > 0 and lines[start - 1].strip():
        above = start - 1
        while above > 0 and (_indent(lines[above]) > depth or lines[above].strip()[:1] in (")", "]")):
            above -= 1   # inside a decorator written over several lines
        if _indent(lines[above]) != depth or not lines[above].strip().startswith(("@", "#[")):
            break
        start = above
    return [line.rstrip() for line in lines[start:end] if line.strip()]


def definition(text, symbol, path=None):
    """The symbol's definition as a list of lines, or None when there is none or, without an owner to tell
    them apart, more than one."""
    starts = find_definitions(text, symbol, path)
    if not starts or (len(starts) > 1 and len(_SYMBOL_SPLIT.split(symbol.partition("(")[0])) < 2):
        return None
    lines = text.replace("\r\n", "\n").split("\n")
    return [line for start in starts for line in _span(lines, start)]


def _project_file(code_root, path):
    """Absolute path of a regular file inside the project, following links, or None."""
    real = os.path.realpath(os.path.join(code_root, path))
    return real if real.startswith(os.path.realpath(code_root) + os.sep) and os.path.isfile(real) else None


def _read_code(real):
    return wl.read(real) if os.path.getsize(real) <= MAX_SYMBOL_FILE_BYTES else None


def find_moved(git, entry, code_root, wiki_rel):
    """The one file of the checkout, outside the wiki, that defines the entry's symbol (or, without a
    symbol, carries its file name). None when there is none or no clear one."""
    base = posixpath.basename(entry.path)
    wiki = wiki_rel.replace(os.sep, "/").strip("/")
    names = [p.strip() for p in _SYMBOL_SPLIT.split((entry.symbol or "").partition("(")[0]) if p.strip()][-2:]
    if names:
        args = ["grep", "-lzwF", "--all-match"] + [a for n in names for a in ("-e", n)] + ["--", ".", ":(exclude)" + wiki]
        rc, out = git.run(*args)
        if rc != 0 and len(names) > 1:   # the owner may be the file itself, as in `client.connect`
            rc, out = git.run("grep", "-lzwF", "-e", names[-1], "--", ".", ":(exclude)" + wiki)
    else:
        rc, out = git.run("ls-files", "-z", "--", base, "*/" + base)
    paths = [p for p in out.split("\0") if p and p != posixpath.normpath(entry.path) and not p.startswith(wiki + "/")]
    if rc != 0 or len(paths) > MAX_MOVE_CANDIDATES:
        return None
    found = []
    for path in paths:
        real = _project_file(code_root, path)
        if real and (not names or find_definitions(_read_code(real) or "", entry.symbol, path)):
            found.append(path)
    same = [p for p in found if posixpath.basename(p) == base]
    found = same if len(same) == 1 else found
    return found[0] if len(found) == 1 else None


def resolve_entry(git_factory, entry, code_root, main_ref, wiki_rel):
    """(state, pointer) for showing a bullet now. The checkout is what the agent works in, so a plain
    pointer is read there first; `git_factory` is only called when the bullet does not plainly hold.

    `ok` holds. `moved`: the symbol or file is now at the returned path. `elsewhere`: the file mentions the
    symbol but the returned file defines it. `symbol`: the file is there, the symbol is not. `gone`: neither
    was found."""
    path = posixpath.normpath(entry.path)
    real = _project_file(code_root, path)
    if entry.ref is not None:
        git = git_factory()
        commit = git.commit(entry.ref) if git.ok else None
        oid = blob_at(git, commit, git.project_path(path)) if commit else None
        if oid:
            if real and git.is_ancestor(commit, "HEAD"):
                pass   # merged: the checkout has it, so judge it as a plain pointer
            else:
                text = blob_text(git, oid)
                return ("ok" if text is None or has_symbol(text, entry.symbol) else "symbol"), "%s:%s" % (entry.ref, path)
    if real:
        text = _read_code(real) if entry.symbol else None
        if text is None or find_definitions(text, entry.symbol, path):
            return "ok", path
        moved = find_moved(git_factory(), entry, code_root, wiki_rel)
        if has_symbol(text, entry.symbol):
            return ("elsewhere", moved) if moved else ("ok", path)
        return ("moved", moved) if moved else ("symbol", path)
    git = git_factory()
    if not git.ok:
        return "ok", entry.pointer   # nothing to check against
    moved = find_moved(git, entry, code_root, wiki_rel)
    if moved:
        return "moved", moved
    commit = git.commit(main_ref)
    if commit and not path.startswith("../") and blob_at(git, commit, git.project_path(path)):
        return "ok", "%s:%s" % (main_ref, path)
    return ("gone", entry.pointer) if commit or git.commit("HEAD") else ("ok", entry.pointer)


def changed_since_written(section, git, main_ref, page_rel):
    """[(entry, short sha)] for bullets whose symbol reads differently at `main_ref` than when the bullet
    was last written. The baseline is the commit `git blame` gives for the bullet's line, or the map's
    `Checked at` commit; matching either one is enough. Bullets without a symbol, and symbols whose
    definition is not clear, are not judged."""
    commit = git.commit(main_ref)
    rc, out = git.run("blame", "--line-porcelain", "--", page_rel)
    if commit is None or rc != 0:
        return []
    written = {int(m[2]): m[1] for m in re.finditer(r"^([0-9a-f]{40}) \d+ (\d+)(?: \d+)?$", out, re.M)}
    result = []
    for entry in section.entries:
        base = written.get(entry.lineno, "0" * 40)
        if entry.ref is not None or not entry.symbol or not symbol_name(entry.symbol) or not base.strip("0"):
            continue
        tree_path = git.project_path(entry.path)
        now = blob_at(git, commit, tree_path)
        if now is None:
            continue
        olds = [blob_at(git, sha, tree_path) for sha in
                [base] + ([git.commit(section.checked)] if section.checked else []) if sha]
        olds = [oid for oid in olds if oid]
        if not olds or now in olds:
            continue
        current = definition(blob_text(git, now) or "", entry.symbol, entry.path)
        before = [definition(blob_text(git, oid) or "", entry.symbol, entry.path) for oid in olds]
        if current is not None and any(before) and current not in before:
            result.append((entry, base[:9]))
    return result


def audit_section(section, git=None, main_ref=None):
    """[(code, message)] for one parsed map: S18 format errors, W7 missing files, W8 stale symbols.

    Without `git` only S18 and the line-suffix part of W8 run. W7 and W8 symbol checks resolve a
    plain pointer against `main_ref` and a `ref:path` pointer against its own ref."""
    out = [("S18", issue) for issue in section.issues]
    main_commit = None
    if git is not None:
        main_commit = git.commit(main_ref)
        if main_commit is None and any(e.ref is None for e in section.entries):
            out.append(("W7", "main_ref `%s` does not resolve; pointers without their own ref "
                              "were not verified" % main_ref))
    for entry in section.entries:
        if entry.line_suffix:
            out.append(("W8", "pointer `%s` carries a line number (:%s); line numbers go stale, "
                              "name a symbol instead" % (entry.pointer, entry.line_suffix)))
        if posixpath.normpath(entry.path).startswith("../") or posixpath.isabs(entry.path):
            out.append(("W7", "pointer `%s` leaves the project" % entry.pointer))
            continue
        if git is None:
            continue
        if entry.ref is not None:
            commit, where = git.commit(entry.ref), entry.ref
            if commit is None:
                out.append(("W7", "pointer `%s`: ref `%s` does not resolve" % (entry.pointer, entry.ref)))
                continue
        else:
            commit, where = main_commit, main_ref
            if commit is None:
                continue
        oid = blob_at(git, commit, git.project_path(entry.path))
        if oid is None:
            out.append(("W7", "pointer `%s` is not a file at `%s`" % (entry.pointer, where)))
            continue
        if entry.symbol:
            content = blob_text(git, oid)
            if content is not None and not has_symbol(content, entry.symbol):
                out.append(("W8", "symbol `%s` (looked for `%s`) was not found in `%s` at `%s`"
                                  % (entry.symbol, symbol_name(entry.symbol), entry.path, where)))
    return out
