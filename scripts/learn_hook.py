#!/usr/bin/env python3
"""Claude Code hook: after a long search, have Claude record where the answer was.

Registered for two events and dispatched on `hook_event_name`:

- `PostToolUse` counts. It appends one line per search, read or edit to a state file outside the
  repository: the kind, the file paths, and the prompt it belongs to. Search terms, commands and
  file contents are never stored. This path runs on every such tool call, so it imports nothing
  beyond the basics and never touches Git.
- `Stop` decides. When the prompt took at least WAYMARK_LEARN_MIN_CALLS searches and reads before
  its first edit, and it opened files at `main_ref`, it blocks the stop once with instructions to
  add the missing "Where to look" pointers. Claude makes the edits with its ordinary file tools, so
  the user's permission mode still applies and the change shows up in `git diff`.

This script never edits the wiki. It stays silent without a wiki, in plan mode, when already
continuing from a Stop hook, when the answer ends with a question to the user, in headless runs (where the extra turn would replace the answer),
after WAYMARK_LEARN_MAX requests in a session, and on any error. Turn it off with `"learn": false`
in `.repo-waymark.json` or WAYMARK_LEARN=0; WAYMARK_LEARN=1 forces it on. Always exits 0.
"""
import json
import os
import posixpath
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

SEARCH, READ, EDIT = "s", "r", "e"
TOOL_KINDS = {"Grep": SEARCH, "Glob": SEARCH, "Read": READ, "Edit": EDIT, "MultiEdit": EDIT,
              "Write": EDIT, "NotebookEdit": EDIT}


def _options(flags, values, long_flags="", long_values="", pattern="", pattern_given=""):
    """What a program's options mean: letters and names that stand alone, ones that take a value, ones whose
    value is the pattern or script, and ones that leave no pattern among the plain arguments."""
    return (set(flags), set(values), set(long_flags.split()), set(long_values.split()), set(pattern.split()),
            set(pattern_given.split()))


# A command with an option that is not listed here is not counted: its value could be taken for a file.
GREP = _options("abcEFGHhIiLlnoPqRrsvwxyzUZT0123456789", "efABCmdD",
                "recursive dereference-recursive ignore-case no-ignore-case line-number extended-regexp fixed-strings "
                "basic-regexp perl-regexp word-regexp line-regexp files-with-matches files-without-match count "
                "only-matching invert-match with-filename no-filename no-messages text quiet silent null color colour",
                "regexp file context after-context before-context max-count include exclude exclude-dir exclude-from label",
                "e f regexp file")
GIT_GREP = _options("abcEFGHhIiLlnoPqrvwWpz0123456789", "efABCm",
                    "cached untracked no-index recurse-submodules ignore-case line-number extended-regexp fixed-strings "
                    "perl-regexp basic-regexp word-regexp files-with-matches name-only files-without-match count only-matching "
                    "invert-match show-function function-context heading break color no-color text quiet full-name column",
                    "max-depth max-count threads context after-context before-context", "e f")
RG = _options("abcFHhIiLlNnoPpqSsUuvwxz0.", "efgtTABCmMjrEd",
              "files hidden no-hidden no-ignore no-ignore-vcs ignore-case smart-case case-sensitive fixed-strings word-regexp "
              "line-regexp line-number no-line-number heading no-heading files-with-matches files-without-match count "
              "count-matches only-matching multiline multiline-dotall pcre2 json vimgrep follow invert-match no-messages "
              "with-filename no-filename null stats trim text column no-config unrestricted pretty quiet",
              "regexp file glob iglob type type-not context after-context before-context max-count max-depth max-columns "
              "threads replace encoding sort sortr color colors engine ignore-file max-filesize", "e f regexp file", "files")
FD = _options("HIusgFaLlp0i1", "etdEcjS",
              "hidden no-ignore glob fixed-strings absolute-path follow full-path ignore-case case-sensitive print0",
              "extension type max-depth min-depth exclude color threads size")
SEARCH_OPTIONS = {"grep": GREP, "egrep": GREP, "fgrep": GREP, "rg": RG, "fd": FD}
READ_OPTIONS = {
    "cat": _options("AbeEnstTuv", ""),
    "nl": _options("p", "bdfhilnsvw"),
    "head": _options("qvz0123456789", "nc", "quiet silent verbose", "lines bytes"),
    "tail": _options("fFqrvz0123456789", "nc", "follow quiet silent verbose", "lines bytes"),
    "less": _options("NRSFXiIn", ""),
    "bat": _options("npA", "rlH", "number plain show-all", "line-range language style color paging highlight-line"),
    "sed": _options("nErsuz", "ef", "quiet silent regexp-extended separate null-data", "expression file", "e f expression file"),
}
MAX_COMMAND = 4000
MAX_STATE_BYTES = 1000000
STATE_AGE_S = 7 * 86400
MAX_FILES = 8


def env_int(name, default):
    try:
        return max(0, int(os.environ.get("WAYMARK_LEARN_" + name, default)))
    except ValueError:
        return default


# ---------------------------------------------------------------- state


def state_path(session_id, suffix):
    """Path of this session's state file in a private per-user directory, or None when unsafe."""
    name = "".join(c for c in str(session_id or "") if c.isalnum() or c in "-_")[:80]
    if not name:
        return None
    uid = os.getuid() if hasattr(os, "getuid") else 0
    base = os.environ.get("TMPDIR") or os.environ.get("TEMP") or "/tmp"
    folder = os.path.join(base, "waymark-learn-%d" % uid)
    try:
        os.mkdir(folder, 0o700)
    except FileExistsError:
        pass
    info = os.lstat(folder)   # a shared temp directory: refuse a link or another user's folder
    if os.path.islink(folder) or not os.path.isdir(folder) or (hasattr(os, "getuid") and info.st_uid != uid):
        return None
    if hasattr(os, "getuid") and info.st_mode & 0o077:
        os.chmod(folder, 0o700)
    return os.path.join(folder, name + suffix)


def drop(path):
    try:
        os.remove(path)
    except OSError:
        pass


def open_private(path, flags):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | flags, 0o600)
    if hasattr(os, "fchmod"):
        os.fchmod(fd, 0o600)   # an existing file keeps its old mode otherwise
    return os.fdopen(fd, "w", encoding="utf-8")


def drop_stale(folder, now):
    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        try:
            if now - os.lstat(path).st_mtime > STATE_AGE_S:
                os.remove(path)
        except OSError:
            continue


# ---------------------------------------------------------------- PostToolUse


_SHELL_TOKEN = re.compile(r"""(?P<space>(?:[ \t\r]|\\\n)+)
    | (?P<op>&&|\|\||;;|\|&|&>>?|\d*<<<|\d*<<-?|\d*>>|\d*>&|\d*<&|\d*>\||\d*<>|\d*>|\d*<|[;|&()\n])
    | (?P<comment>\#[^\n]*)
    | (?P<word>(?:'[^']*' | "(?:\\.|[^"\\])*" | \\[^\n] | \\\n | [^\s'"\\;|&()<>])+)""", re.X | re.S)
_WORD_PART = re.compile(r"""'([^']*)'|"((?:\\.|[^"\\])*)"|\\\n|\\(.)|([^'"\\]+)""", re.S)


def _word(raw):
    """The word after the shell removes its quotes, or None when it runs a command inside."""
    if re.search(r"`|\$\(|\$'", re.sub(r"'[^']*'", "", raw)):
        return None
    return "".join(m[1] or re.sub(r"\\\n|\\([$`\"\\])", r"\1", m[2] or "") or m[3] or m[4] or "" for m in _WORD_PART.finditer(raw))


def split_command(command):
    """The command as pipelines of word lists, with redirect targets apart: [[(words, targets), …], …], or
    None when it cannot be read for certain. Comments and heredoc bodies are left out."""
    pipelines, words, targets, take, heredocs, at = [[]], [], [], None, [], 0

    def close(new_pipeline):
        nonlocal words, targets
        if words or targets:
            pipelines[-1].append((words, targets))
        words, targets = [], []
        if new_pipeline:
            pipelines.append([])

    while at < len(command):
        match = _SHELL_TOKEN.match(command, at)
        if not match:
            return None   # an open quote
        at = match.end()
        op = match["op"]
        if match["word"]:
            word = _word(match["word"])
            if word is None:
                return None
            if take == "out":
                targets.append(word)
            elif take == "end":
                heredocs[-1] = (word, heredocs[-1][1])
            elif take is None:
                words.append(word)
            take = None
        elif op:
            if take or op in ("(", ")", ";;"):
                return None   # a subshell, a function, a process substitution or a broken redirect
            kind = op.lstrip("0123456789")
            if kind in ("|", "|&"):
                close(False)
            elif kind in ("<<", "<<-"):
                take = "end"
                heredocs.append((None, kind == "<<-"))
            elif kind in (">", ">>", ">|"):
                take = "out" if op[0] in ">1" else "skip"
            elif kind in ("<", "<<<", ">&", "<&", "&>", "&>>", "<>"):
                take = "skip"
            else:
                close(True)
            if op == "\n":
                for end, tabs in heredocs:
                    while at < len(command):
                        line, _, _ = command[at:].partition("\n")
                        at += len(line) + 1
                        if (line.lstrip("\t") if tabs else line) == end:
                            break
                heredocs = []
    if take:
        return None
    close(False)
    return [p for p in pipelines if p]


def _operands(args, options):
    """(plain arguments, whether an option already gave the pattern), or None for an option that is not known."""
    flags, values, long_flags, long_values, pattern, given_by = options
    plain, given, args = [], False, iter(args)
    for arg in args:
        if arg == "--":
            plain += args
        elif arg.startswith("--"):
            name, inline, _ = arg[2:].partition("=")
            if name not in long_flags and name not in long_values:
                return None
            given = given or name in pattern or name in given_by
            if name in long_values and not inline:
                next(args, None)
        elif arg.startswith("-") and len(arg) > 1:
            for i, letter in enumerate(arg[1:], 2):
                if letter in values:
                    given = given or letter in pattern
                    if i == len(arg):
                        next(args, None)
                    break
                if letter not in flags:
                    return None
        else:
            plain.append(arg)
    return plain, given


def _existing(words, cwd):
    paths = (os.path.normpath(os.path.join(cwd, w)) for w in words[:20])
    return [p for p in paths if os.path.exists(p)]


def _search_scope(program, args, cwd):
    """The existing paths a search command names, else the directory it runs in; None when that is not
    certain. A pattern or an option's value is never looked at, even when a file of that name exists."""
    if program == "find":
        while args and args[0] in ("-H", "-L", "-P"):
            args = args[1:]
        places = args[:next((i for i, a in enumerate(args) if a.startswith(("-", "(", "!"))), len(args))]
    else:
        if program == "git" and "--" in args:   # what stands before it may be a revision
            split = args.index("--")
            args, after = args[:split], args[split + 1:]
        else:
            after = None
        read = _operands(args, GIT_GREP if program == "git" else SEARCH_OPTIONS[program])
        if read is None:
            return None
        places = after if after is not None else read[0] if read[1] else read[0][1:]
    # An unexpanded pattern such as `src/*.py` searches below its fixed part.
    places = [re.split(r"[*?\[{]", p)[0].rpartition("/")[0] or "." if re.search(r"[*?\[{]", p) else p for p in places]
    return _existing(places, cwd) if places else [os.path.normpath(cwd)]


def _sed_files(args):
    """(files, whether sed changes them), or None when that is not certain."""
    in_place, rest = False, []
    for i, arg in enumerate(args):
        if arg.startswith(("-i", "--in-place")) and not in_place:
            in_place = True
            if arg == "-i" and args[i + 1:i + 2] == [""]:   # BSD sed takes the suffix as its own argument
                return _sed_files(["-i.bak"] + rest + args[i + 2:])
        else:
            rest.append(arg)
    read = _operands(rest, READ_OPTIONS["sed"])
    return None if read is None else (read[0] if read[1] else read[0][1:], in_place)


def classify_command(command, cwd="."):
    """[(kind, paths)] for what a shell command searches, prints or edits. What cannot be read for certain
    is left out: a missed search costs nothing, and a search term must not be stored as a path.

    Only the first command of a pipeline counts, so `npm test | grep FAIL` is not a search, except that
    `tee` writes anywhere in it. Only paths that exist are kept."""
    events = []
    for pipeline in (split_command(command) if len(command) <= MAX_COMMAND else None) or []:
        words, targets = pipeline[0]
        if not words:
            continue
        program, args = os.path.basename(words[0]), words[1:]
        if program == "cd":
            cwd = os.path.join(cwd, args[0]) if len(args) == 1 else ""
            if not os.path.isdir(cwd):
                break   # where the rest runs is not known
            continue
        written = [w for part, _ in pipeline if part and part[0] == "tee" for w in part[1:] if not w.startswith("-")]
        if program in READ_OPTIONS or program in ("echo", "printf"):
            written += [w for _, out in pipeline for w in out if w != "/dev/null"]
        files, sed = None, _sed_files(args) if program == "sed" else None
        if sed:
            files = sed[0]
            written += files if sed[1] else []
        elif program in READ_OPTIONS and program != "sed":
            files = (_operands(args, READ_OPTIONS[program]) or (None,))[0]
        if written:
            events.append((EDIT, _existing(written, cwd)))
        elif program in SEARCH_OPTIONS or program == "find" or words[:2] == ["git", "grep"]:
            scope = _search_scope(program, args[1:] if program == "git" else args, cwd)
            if scope:
                events.append((SEARCH, scope))
        elif files:
            events.append((READ, [p for p in _existing(files, cwd) if os.path.isfile(p)]))
    return events


def count(payload):
    tool, given = payload.get("tool_name"), payload.get("tool_input")
    if not isinstance(given, dict):
        return
    cwd = payload.get("cwd") if isinstance(payload.get("cwd"), str) else os.getcwd()
    if tool == "Bash":
        events = classify_command(given["command"], cwd) if isinstance(given.get("command"), str) else []
    elif tool in TOOL_KINDS:
        kind = TOOL_KINDS[tool]
        path = given.get("path") if kind == SEARCH else given.get("file_path") or given.get("notebook_path")
        found = os.path.join(cwd, path) if isinstance(path, str) and path else cwd if kind == SEARCH else None
        events = [(kind, [found] if found else [])]
    else:
        return
    # Without a prompt ID, an event cannot be told from one that an earlier turn left running.
    state = state_path(payload.get("session_id"), ".jsonl") if events and payload.get("prompt_id") else None
    if state is None or (os.path.exists(state) and os.path.getsize(state) > MAX_STATE_BYTES):
        return
    # One write per call keeps lines whole when tools run in parallel.
    with open_private(state, os.O_APPEND) as handle:
        handle.write("".join(json.dumps({"k": kind, "f": paths, "p": payload.get("prompt_id")}) + "\n"
                             for kind, paths in events))


# ---------------------------------------------------------------- Stop


def load_events(state, prompt_id):
    """This prompt's events, told apart by the ID each one carries. A turn the user interrupted, or a
    subagent still running from an earlier one, leaves events of another prompt behind."""
    events = []
    try:
        with open(state, encoding="utf-8") as handle:
            for line in handle:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if prompt_id and row.get("p") == prompt_id:
                    events.append(row)
    except OSError:
        pass
    return events


def relative(path, root):
    rel = os.path.relpath(os.path.realpath(path), os.path.realpath(root)).replace(os.sep, "/")
    return None if rel == ".." or rel.startswith("../") or os.path.isabs(rel) else rel


def survey(events, code_root, wiki):
    """(searches and reads before the first edit, searches among them, repository files opened).

    `wiki` is the wiki's directory: reading or searching it, or anything outside `code_root`, is not
    searching the code, and neither is reading on in a file that is already open. Files run from the
    likeliest answer down: edited files first, then reads, latest first."""
    effort = searches = 0
    edited, read, seen_edit = [], [], False
    for event in events:
        kind, paths = event.get("k"), event.get("f", [])
        code = [r for r in (relative(p, code_root) for p in paths if relative(p, wiki) is None) if r]
        if kind == EDIT:
            seen_edit = seen_edit or bool(code)
            edited += code
            continue
        if kind == SEARCH:
            if paths and not code:
                continue
            code = [r for r in code if os.path.isfile(os.path.join(code_root, r))]
        elif not set(code) - set(read):
            continue
        read += code
        if not seen_edit:
            effort += 1
            searches += kind == SEARCH
    return effort, searches, list(dict.fromkeys(edited + read[::-1]))


def tool_command(root, script):
    """`python3 <path>`, relative to the repository root when the script lies inside it."""
    import shlex
    path = os.path.join(HERE, script)
    rel = relative(path, root)
    return "python3 " + shlex.quote(rel or path)


def root_option(wl, root):
    """` --root DIR` when the tools, run by Claude, could find another wiki than `root` by themselves."""
    import shlex
    try:
        plain = os.path.realpath(wl.find_root()) == os.path.realpath(root) and not os.environ.get("WAYMARK_ROOT")
    except wl.ConfigError:
        plain = False
    return "" if plain else " --root " + shlex.quote(root)


def build_reason(effort, unmapped, mapped, root, wiki_rel, root_opt):
    """The request to Claude. It is paid for in tokens each time, so it says each thing once."""
    hint, tool = tool_command(root, "prompt_hook.py") + root_opt, tool_command(root, "map.py")
    wiki = os.path.join(root, wiki_rel) if root_opt else wiki_rel
    lines = ["Repo wiki: finding the code took %d searches and reads. Save the pointer that would have skipped them."
             % effort]
    if unmapped:
        lines.append("Opened, not in the wiki: " + ", ".join("`%s`" % p for p in unmapped))
    if mapped:
        lines.append("Opened, in the wiki: " + ", ".join("`%s` (%s)" % (p, page) for p, page in mapped))
    lines += [
        "1. `%s 'REQUEST IN THE WORDS OF THE USER'` prints what the next session will get. Stop if it already "
        "gives the answer." % hint,
        "2. Draft at most 3 bullets for the page of that topic in `%s/`: - `path` `Symbol` — role · Asked: "
        "words; words. The role says what it does, in search words, not prose. After `Asked:` put the user's words, in "
        "their language, and one or two other everyday ways to ask, without names from the code. Start with "
        "`Trap: ` only for a file you opened here and that misled you. No page fits: `%s template`." % (wiki, tool),
        "3. Run `%s%s check --page PAGE.md -- 'BULLET'` on each draft (`--replace N` to reword bullet N; without "
        "`--page` for a new page). Only if it prints OK, write it to the page." % (tool, root_opt),
        "4. Repeat step 1 once. If the answer is still missing, reword the bullet once and leave it at that.",
        "Skip it all if this was a one-off or you are unsure. Do not commit. Do not repeat your answer; end with "
        "one line: what you added, or that nothing was worth adding.",
    ]
    # Paths come from the repository: keep them from imitating harness tags.
    return "\n".join(lines).replace("<", "&lt;").replace(">", "&gt;")


def enabled(cfg):
    choice = os.environ.get("WAYMARK_LEARN", "").strip()
    if choice in ("0", "1"):
        return choice == "1"
    # Undocumented, so only a hint: Claude Code names SDK and `claude -p` sessions `sdk-…` here.
    return cfg["learn"] and not os.environ.get("CLAUDE_CODE_ENTRYPOINT", "").startswith("sdk")


def decide(payload):
    """The reason to continue the turn with, or None."""
    import time
    state = state_path(payload.get("session_id"), ".jsonl")
    if state is None:
        return None
    events = load_events(state, payload.get("prompt_id"))
    drop(state)
    drop_stale(os.path.dirname(state), time.time())
    if payload.get("stop_hook_active") or payload.get("permission_mode") == "plan":
        return None
    if str(payload.get("last_assistant_message") or "").rstrip(" \n*_`\"')").endswith(("?", "？")):
        return None   # the user has a question to answer; do not bury it
    if len(events) < env_int("MIN_CALLS", 6):
        return None
    sys.path.insert(0, HERE)
    import maplib
    import wikilib as wl
    root = wl.find_hook_root(payload.get("cwd"))
    cfg = wl.config_for(root)
    if not enabled(cfg):
        return None
    code_root = wl.git_root_for(root)
    effort, searches, files = survey(events, code_root, wl.wiki_dir(root, cfg))
    if effort < env_int("MIN_CALLS", 6) or not searches or not files:
        return None

    memo_path = state_path(payload.get("session_id"), ".json")
    try:
        with open(memo_path, encoding="utf-8") as handle:
            memo = json.load(handle)
        asked, offered = int(memo["asked"]), list(memo["offered"])
    except (OSError, ValueError, KeyError, TypeError):
        asked, offered = 0, []
    if asked >= env_int("MAX", 2):
        return None

    git = wl.Git(code_root)
    commit = git.commit(cfg["main_ref"]) if git.ok else None
    if commit is None:
        return None   # nothing could be checked, so nothing should be recorded
    pages = {}
    for path in wl.page_files(root, cfg):
        section = maplib.usable_map(path)
        for entry in section.entries if section else ():
            if entry.ref is None:
                pages.setdefault(posixpath.normpath(entry.path), os.path.basename(path))
    unmapped, mapped = [], []
    for rel in [f for f in files if f not in offered and "`" not in f and "\n" not in f][:40]:
        if maplib.blob_at(git, commit, git.project_path(rel)) is None:
            continue
        if rel in pages:
            mapped.append((rel, pages[rel]))
        else:
            unmapped.append(rel)
    unmapped, mapped = unmapped[:MAX_FILES], mapped[:MAX_FILES]
    if not unmapped and not mapped:
        return None
    with open_private(memo_path, os.O_TRUNC) as handle:
        json.dump({"asked": asked + 1, "offered": offered + unmapped + [p for p, _ in mapped]}, handle)
    return build_reason(effort, unmapped, mapped, root, cfg["wiki_dir"].replace(os.sep, "/"), root_option(wl, root))


def main():
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        if not isinstance(payload, dict):
            return 0
        event = payload.get("hook_event_name")
        if event == "PostToolUse":
            if os.environ.get("WAYMARK_LEARN", "").strip() != "0":
                count(payload)
        elif event == "Stop":
            reason = decide(payload)
            if reason:
                print(json.dumps({"decision": "block", "reason": reason}))
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
