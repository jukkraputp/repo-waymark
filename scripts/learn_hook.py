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
SEARCH_COMMANDS = {"rg", "grep", "egrep", "fgrep", "find", "fd", "ag", "ack"}
READ_COMMANDS = {"cat", "head", "tail", "sed", "less", "bat", "nl"}
STATEMENTS = re.compile(r"&&|\|\||[;\n]")
REDIRECT = re.compile(r"(?<![0-9&>])>{1,2}\s*([^\s;|&<>]+)")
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
    return os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | flags, 0o600), "w", encoding="utf-8")


def start_prompt(session_id):
    """Forget the counts of an earlier prompt that never reached Stop, such as an interrupted one."""
    try:
        state = state_path(session_id, ".jsonl")
        if state:
            drop(state)
    except OSError:
        pass


def drop_stale(folder, now):
    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        try:
            if now - os.lstat(path).st_mtime > STATE_AGE_S:
                os.remove(path)
        except OSError:
            continue


# ---------------------------------------------------------------- PostToolUse


def _existing(words, cwd):
    paths = (os.path.join(cwd, w.strip("'\"")) for w in words[:20])
    return [p for p in paths if os.path.exists(p)]


def _search_scope(program, args, cwd):
    """The existing paths a search command names, else the directory it runs in. The first plain argument
    of a grep-like command is the pattern, so it is never looked at."""
    plain = [a for a in args if not a.startswith("-")]
    if program == "find":
        plain = args[:next((i for i, a in enumerate(args) if a.startswith(("-", "(", "!"))), len(args))]
    elif not any(a in ("-e", "-f", "--files") or a.startswith(("--regexp", "--file=")) for a in args):
        plain = plain[1:]
    return _existing(plain, cwd) or [cwd]


def classify_command(command, cwd="."):
    """[(kind, paths)] for what a shell command searches, prints or edits.

    Only the first command of a pipeline counts, so `npm test | grep FAIL` is not a search; `tee` counts
    anywhere. Text from a heredoc on is ignored. Quoting is not parsed: only words that name an existing
    path are kept, and never a search pattern."""
    events = []
    for statement in STATEMENTS.split(command[:MAX_COMMAND].partition("<<")[0]):
        pipeline = [part.split() for part in statement.split("|")]
        parts = pipeline[0]
        if not parts:
            continue
        program, args = os.path.basename(parts[0]), parts[1:]
        if program == "cd" and args:
            cwd = os.path.join(cwd, args[0].strip("'\""))
            continue
        written = [w for part in pipeline[1:] if part and part[0] == "tee" for w in part[1:] if not w.startswith("-")]
        if program in READ_COMMANDS or program in ("echo", "printf"):
            written += [w for w in REDIRECT.findall(statement) if w != "/dev/null"]
        if program == "sed" and any(a.startswith(("-i", "--in-place")) for a in args):
            written += [a for a in args if not a.startswith("-")]
        if written:
            events.append((EDIT, _existing(written, cwd)))
        elif program in SEARCH_COMMANDS:
            events.append((SEARCH, _search_scope(program, args, cwd)))
        elif parts[:2] == ["git", "grep"]:
            events.append((SEARCH, _search_scope("grep", args[1:], cwd)))
        elif program in READ_COMMANDS:
            events.append((READ, [p for p in _existing([a for a in args if not a.startswith(("-", ">"))], cwd)
                                  if os.path.isfile(p)]))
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
    state = state_path(payload.get("session_id"), ".jsonl") if events else None
    if state is None or (os.path.exists(state) and os.path.getsize(state) > MAX_STATE_BYTES):
        return
    # One write per call keeps lines whole when tools run in parallel.
    with open_private(state, os.O_APPEND) as handle:
        handle.write("".join(json.dumps({"k": kind, "f": paths, "p": payload.get("prompt_id"),
                                         "a": bool(payload.get("agent_id"))}) + "\n" for kind, paths in events))


# ---------------------------------------------------------------- Stop


def load_events(state, prompt_id):
    """This prompt's events. `start_prompt` clears what an interrupted turn left behind; without it, events
    of an older prompt are still told apart by ID, except a subagent's, whose ID may differ."""
    events = []
    try:
        with open(state, encoding="utf-8") as handle:
            for line in handle:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if row.get("a") or not prompt_id or row.get("p") in (None, prompt_id):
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
        "2. Draft at most 3 bullets for the page of that topic in `%s/`: - `path` `Symbol` — role. The role is "
        "search words, not prose: what it does, then the words the user used, in their language. Start with "
        "`Trap: ` only for a file you opened here and that misled you. No page fits: `%s template`." % (wiki, tool),
        "3. Run `%s%s check --page PAGE.md -- 'BULLET'` on each draft (`--replace N` to reword bullet N). Only if "
        "it prints OK, write it to the page." % (tool, root_opt),
        "4. Repeat step 1 once. If the answer is still missing, reword the role once and leave it at that.",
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
