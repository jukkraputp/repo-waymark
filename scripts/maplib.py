"""The optional "Where to look" map of a topic page: parser and audit checks.

Used by audit.py, lookup.py, prompt_hook.py and map.py. Standard library only, Python 3.9+.
A map is a list of pointers into the code, written by a person or by Claude after a long search:

    <!-- wiki-map v1 -->
    ## Where to look

    - `lib/app.dart` `App.start` — entry point · Asked: what runs first; white screen at launch
    - Trap: `lib/old_client.dart` — the legacy client; use `lib/client.dart`
    - `feature/x:lib/new.dart` — unmerged change, on its branch only

Any topic page may carry one, with or without a status block. Nothing here edits a page.
"""
import os
import posixpath
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import definitions  # noqa: E402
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
_ASKED = re.compile(r"(?:^|\s+)·\s+Asked:(?:\s+|$)")
# Meant as the label above and not read as one: other case, spacing or dash, a second label, or no role before it.
_ASKED_TYPO = re.compile(r"(?:^|[·•|;–—]|\s-)\s*asked\s*:", re.I)
_LINE_SUFFIX = re.compile(r":\d+(?:-\d+)?$")
_SYMBOL_SPLIT = re.compile(r"\.|::|#")
_CHECKED = re.compile(r"^Checked at `([0-9a-f]{7,40})`")
MAX_MOVE_CANDIDATES = 60
MAX_MOVE_BYTES = 1500000   # and only when they can be read in about a second
MAX_REWORDINGS = 20   # how many edits of a bullet's asked words W9 looks behind
MAX_MOVE_SEARCHES = 4   # per prompt


class MapEntry(object):
    """One map bullet. `ref` is None for a pointer into `main_ref`. `asked` holds the everyday wordings after
    ` · Asked: `, which are searched and never shown."""
    __slots__ = ("pointer", "ref", "path", "symbol", "role", "asked", "trap", "lineno", "line_suffix")

    def __init__(self, pointer, ref, path, symbol, role, trap, lineno, line_suffix):
        self.pointer, self.ref, self.path, self.symbol = pointer, ref, path, symbol
        self.role, *asked = _ASKED.split(role, maxsplit=1)
        self.asked = [p.strip() for p in "".join(asked).split(";") if p.strip()]
        self.trap, self.lineno, self.line_suffix = trap, lineno, line_suffix

    @property
    def words(self):
        """Everything a search may match: the role and the asked wordings."""
        return "; ".join([self.role] + self.asked)

    @property
    def claim(self):
        """What the bullet says about the code: all of it but the asked wordings."""
        return self.pointer, self.symbol, self.role, self.trap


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
        entry = MapEntry(head.group("pointer"), ref, path, head.group("symbol"),
                         role.group("role").strip(), bool(head.group("trap")), j + 1, suffix)
        if not entry.role:
            section.issues.append("line %d: a bullet needs a role before ` · Asked: `" % (j + 1))
            continue
        section.entries.append(entry)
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


def definition(text, symbol, path):
    """The lines that define the symbol, or None when that is not certain: the language is unknown, there is
    no definition, or there are several that are not overloads of one name."""
    found = definitions.find(path, text, symbol)
    if not found or len({d[0] for d in found}) > 1:
        return None
    return [line.rstrip() for d in found for line in d[3].split("\n") if line.strip()]


def holds(path, text, symbol, strict=True):
    """Whether the text still has the symbol under the owner its name gives. The definition settles it. Failing
    that, the words do, since an inherited or generated member has no definition here. Strictly, to send
    someone to another place, every owner must be there. Loosely, to keep what a bullet says, only a
    definition under another owner while the named one is gone counts against it."""
    parts = definitions.name_parts(symbol or "")
    if not has_symbol(text, symbol):
        return False
    if len(parts) < 2 or definitions.find(path, text, symbol):
        return True
    around = set(re.split(r"[/.]", path)) | {"crate", "self", "this", "super"}
    owners = [p for p in parts[:-1] if p not in around]
    absent = [p for p in owners if not has_symbol(text, p)]
    if not strict:   # outer parts may name the package
        return not (owners and owners[-1] in absent and definitions.find(path, text, parts[-1]))
    return not absent and not (owners and definitions.find(path, text, parts[-1])
                               and definitions.find(path, text, owners[-1]) == [])


class Resolver(object):
    """Says where a bullet's pointer leads now. One per prompt: it opens Git only when a bullet does not
    hold in the checkout, asks each question once, and searches the repository a few times at most."""

    def __init__(self, code_root, wiki_path, main_ref):
        self.code_root, self.main_ref = code_root, main_ref
        self.real_root, self.real_wiki = os.path.realpath(code_root), os.path.realpath(wiki_path)
        self._git, self._moves, self.searches = None, {}, 0

    @property
    def git(self):
        if self._git is None:
            self._git = wl.Git(self.code_root)
        return self._git

    def file(self, path):
        """Absolute path of a regular file of the checkout, outside the wiki, or None."""
        real = os.path.realpath(os.path.join(self.code_root, path))
        inside = real.startswith(self.real_root + os.sep) and not real.startswith(self.real_wiki + os.sep)
        return real if inside and os.path.isfile(real) else None

    def text(self, path):
        real = self.file(path)
        return wl.read(real) if real and os.path.getsize(real) <= MAX_SYMBOL_FILE_BYTES else None

    def holds(self, path, symbol, strict=True):
        text = self.text(path) if symbol else ""
        return not strict if text is None else holds(path, text, symbol, strict)

    def renamed(self, path):
        """Where Git says the file went, staged or committed, or None."""
        for _ in range(3):
            rc, out = self.git.run("diff", "-M", "--name-status", "--diff-filter=R", "--relative", "-z", "HEAD")
            pairs = out.split("\0") if rc == 0 else []
            target = {pairs[k + 1]: pairs[k + 2] for k in range(0, len(pairs) - 2, 3)}.get(path)
            if target is None:
                rc, sha = self.git.run("log", "-1", "--no-renames", "--diff-filter=D", "--format=%H", "--", path)
                if rc != 0 or not sha.strip():
                    return None
                rc, out = self.git.run("diff-tree", "-r", "-M", "--root", "--no-commit-id", "--name-status", "--diff-filter=R",
                                       "--relative", "-z", sha.strip())
                pairs = out.split("\0") if rc == 0 else []
                target = {pairs[k + 1]: pairs[k + 2] for k in range(0, len(pairs) - 2, 3)}.get(path)
            if target is None or self.file(target):
                return target
            path = target
        return None

    def defined_in(self, symbol):
        """The one tracked source file that certainly defines the symbol, and only once, or None."""
        name = symbol_name(symbol)
        rc, out = self.git.run("grep", "-lzwF", "-e", name)
        paths = [p for p in out.split("\0") if p] if rc == 0 else []
        size = sum(os.path.getsize(real) for real in map(self.file, paths[:MAX_MOVE_CANDIDATES]) if real)
        if len(paths) > MAX_MOVE_CANDIDATES or size > MAX_MOVE_BYTES:
            return None
        found = set()
        for path in paths:
            if not os.path.islink(os.path.join(self.code_root, path)):
                found |= {(path, d[0]) for d in definitions.find(path, self.text(path) or "", symbol) or ()}
        return found.pop()[0] if len(found) == 1 else None

    def moved(self, entry, path):
        key = (path if self.file(path) is None else None, entry.symbol)
        if key not in self._moves:
            target = None
            if key[0]:
                target = self.renamed(path)
                target = target if target and self.holds(target, entry.symbol) else None
            if target is None and entry.symbol:
                target = self._defined(entry.symbol)
            self._moves[key] = target
        return self._moves[key]

    def _defined(self, symbol):
        key = ("defined", symbol)
        if key not in self._moves:
            self.searches += 1
            self._moves[key] = self.defined_in(symbol) if self.searches <= MAX_MOVE_SEARCHES else None
        return self._moves[key]

    def resolve(self, entry):
        """(state, pointer). `ok` holds. `moved`: the file or symbol is now at the returned path.
        `elsewhere`: the file only uses the symbol and the returned file defines it. `symbol`: the file is
        there, the symbol is not. `gone`: the file is not there, nor certainly anywhere else."""
        path = posixpath.normpath(entry.path)
        if path.startswith("../") or posixpath.isabs(path):
            return "gone", entry.pointer
        here = self.file(path) is not None and self.holds(path, entry.symbol, strict=entry.ref is not None)
        if entry.ref is not None:
            return self._resolve_ref(entry, path, here)
        if here:
            if entry.symbol and path.endswith(".py"):   # the one language where "not defined here" is certain
                text = self.text(path)
                name = re.escape(symbol_name(entry.symbol))
                if text and not re.search(r"^\s*(?:(?:async\s+)?def|class)\s+%s\b|\b%s\s*(?::[^=\n]+)?=(?!=)" % (name, name), text, re.M) \
                        and definitions.find(path, text, entry.symbol) == [] and self.git.ok:
                    target = self._defined(entry.symbol)
                    if target:
                        return "elsewhere", target
            return "ok", path
        if not self.git.ok:
            return ("symbol", path) if self.file(path) else ("ok", entry.pointer)   # nothing to check against
        target = self.moved(entry, path)
        if target:
            return "moved", target
        if self.file(path):
            return "symbol", path
        commit = self.git.commit(self.main_ref)
        oid = blob_at(self.git, commit, self.git.project_path(path)) if commit else None
        if oid:
            text = blob_text(self.git, oid) if entry.symbol else None
            return "ok" if text is None or holds(path, text, entry.symbol, strict=False) else "symbol", "%s:%s" % (self.main_ref, path)
        return ("gone", entry.pointer) if commit or self.git.commit("HEAD") else ("ok", entry.pointer)

    def _resolve_ref(self, entry, path, here):
        """A pointer that names its ref is judged there, and becomes a plain one once the checkout has it."""
        if not self.git.ok:
            return "ok", path if here else entry.pointer
        commit = self.git.commit(entry.ref)
        oid = blob_at(self.git, commit, self.git.project_path(path)) if commit else None
        if oid is None:
            return ("ok", path) if here else ("gone", entry.pointer)
        if here and self.git.is_ancestor(commit, "HEAD"):
            return "ok", path
        text = blob_text(self.git, oid) if entry.symbol else None
        return ("ok" if text is None or holds(path, text, entry.symbol, strict=False) else "symbol"), "%s:%s" % (entry.ref, path)


def _blame(git, page, rev=None):
    """{line number: (commit, the revision before it, the page's path there)}; the last two are None for the
    commit that added the page, and an uncommitted line has a commit of zeros."""
    rc, out = git.run("-c", "core.quotePath=false", "blame", "--line-porcelain", *([rev] if rev else []), "--", page)
    lines, sha, lineno, before = {}, None, 0, (None, None)
    for line in out.split("\n") if rc == 0 else ():
        head = re.match(r"([0-9a-f]{40,64}) \d+ (\d+)(?: \d+)?$", line)
        if head:
            sha, lineno, before = head[1], int(head[2]), (None, None)
        elif line.startswith("previous "):
            before = tuple(line.split(" ", 2)[1:])
        elif line.startswith("\t"):
            lines[lineno] = (sha,) + before
    return lines


def _written(section, git, page_rel):
    """{line number: commit} that last wrote each bullet. Commits that left its claim as it was, by editing
    only its asked words or its place on the page, are looked behind."""
    blames, claims = {None: _blame(git, page_rel)}, {}
    prefix = git.project_path(".")
    result = {}
    for entry in section.entries:
        found = blames[None].get(entry.lineno)
        for _ in range(MAX_REWORDINGS):
            if not found or not found[1]:
                break
            before = found[1:]
            if before not in claims:
                old = parse_map(git.show("%s:%s" % before) or "")
                claims[before] = {e.claim: e.lineno for e in old.entries} if old else {}
            lineno = claims[before].get(entry.claim)
            if lineno is None:
                break
            if before not in blames:
                blames[before] = _blame(git, posixpath.relpath(before[1], prefix), before[0])
            earlier = blames[before].get(lineno)
            if not earlier:
                break
            found = earlier
        if found:
            result[entry.lineno] = found[0]
    return result


def changed_since_written(section, git, main_ref, page_rel):
    """[(entry, short sha)] for bullets whose symbol reads differently at `main_ref` than when the bullet
    was last written. The baseline is the commit that last wrote the bullet, asked words aside, or the map's
    `Checked at` commit; matching either one is enough. Bullets without a symbol, and symbols whose
    definition is not clear, are not judged."""
    commit = git.commit(main_ref)
    if commit is None:
        return []
    written = _written(section, git, page_rel)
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
    """[(code, message)] for one parsed map: S18 format errors, W7 missing files, W8 stale symbols, W10
    asked words that are not read as such.

    Without `git` only S18, W10 and the line-suffix part of W8 run. W7 and W8 symbol checks resolve a
    plain pointer against `main_ref` and a `ref:path` pointer against its own ref."""
    out = [("S18", issue) for issue in section.issues]
    main_commit = None
    if git is not None:
        main_commit = git.commit(main_ref)
        if main_commit is None and any(e.ref is None for e in section.entries):
            out.append(("W7", "main_ref `%s` does not resolve; pointers without their own ref "
                              "were not verified" % main_ref))
    for entry in section.entries:
        if any(_ASKED_TYPO.search(text) for text in [entry.role] + entry.asked):
            out.append(("W10", "bullet `%s`: write the everyday words once, after ` · Asked: ` with these spaces and "
                               "this capital, or they are shown as part of the role" % entry.pointer))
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
