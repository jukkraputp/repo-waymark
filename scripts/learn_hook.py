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
WRITES = re.compile(r"(?<![0-9&>])>{1,2}(?!\s*/dev/null|&)")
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
    return os.path.join(folder, name + suffix)


def drop(path):
    try:
        os.remove(path)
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


def classify_command(command):
    """(kind, words that may be paths) of a shell command that searches or prints files, or None.

    Only the first command of a pipeline counts, so `npm test | grep FAIL` is not a search. Text
    from a heredoc on is ignored, and `cat > file` is a write. Quoting is not parsed: a word is only
    kept if it names a file."""
    kind, words = None, []
    for statement in STATEMENTS.split(command[:MAX_COMMAND].partition("<<")[0]):
        parts = statement.partition("|")[0].split()
        if not parts:
            continue
        program = os.path.basename(parts[0])
        if program in SEARCH_COMMANDS or parts[:2] == ["git", "grep"]:
            kind = SEARCH
        elif program in READ_COMMANDS and not WRITES.search(statement) and not (
                program == "sed" and any(p.startswith(("-i", "--in-place")) for p in parts)):
            kind = kind or READ
            words += [p.strip("'\"") for p in parts[1:] if not p.startswith(("-", ">"))]
    return (kind, words) if kind else None


def count(payload):
    tool, given = payload.get("tool_name"), payload.get("tool_input")
    if not isinstance(given, dict):
        return
    cwd = payload.get("cwd") if isinstance(payload.get("cwd"), str) else os.getcwd()
    if tool == "Bash":
        found = classify_command(given.get("command")) if isinstance(given.get("command"), str) else None
        if not found:
            return
        kind, words = found
        paths = [p for p in (os.path.join(cwd, w) for w in words[:20]) if os.path.isfile(p)]
    elif tool in TOOL_KINDS:
        kind = TOOL_KINDS[tool]
        path = given.get("path") if kind == SEARCH else given.get("file_path") or given.get("notebook_path")
        paths = [os.path.join(cwd, path)] if isinstance(path, str) and path else []
    else:
        return
    state = state_path(payload.get("session_id"), ".jsonl")
    if state is None or (os.path.exists(state) and os.path.getsize(state) > MAX_STATE_BYTES):
        return
    row = {"k": kind, "f": paths, "p": payload.get("prompt_id"), "a": bool(payload.get("agent_id"))}
    with open(state, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(row) + "\n")


# ---------------------------------------------------------------- Stop


def load_events(state, prompt_id):
    """This prompt's events. A turn the user interrupted leaves events of an older prompt behind;
    subagent events are kept whatever prompt they name."""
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


def build_reason(effort, unmapped, mapped, root, wiki_rel):
    lookup, check, status, audit, hint = (tool_command(root, s) for s in (
        "lookup.py", "map.py", "status.py", "audit.py", "prompt_hook.py"))
    lines = ["Repo wiki upkeep: finding the code for this request took %d searches and reads. If a "
             "\"Where to look\" pointer would have led straight there, record it now in `%s/`; the "
             "next session starts from it." % (effort, wiki_rel)]
    if unmapped:
        lines.append("Opened, and in no map: " + ", ".join("`%s`" % p for p in unmapped))
    if mapped:
        lines.append("Opened, and already mapped: "
                     + ", ".join("`%s` (%s)" % (p, page) for p, page in mapped))
    lines += [
        "1. Run `%s --deep -- 'WORDS THE USER USED'` to find the topic page." % lookup,
        "2. Pick at most 3 changes: a bullet for the file that held the answer; a `Trap: ` bullet, "
        "only for a file you opened in this session and that misled you; or a new page from "
        "`%s template` when no topic fits." % check,
        "3. The prompt hook shows only a page's first 3 bullets, so choose the position. Validate "
        "each bullet first with `%s check --page PAGE.md --at N -- '- `path` `Symbol` — role'` "
        "(`--replace N` when the map is full) and drop any that fails." % check,
        "4. Edit the page. On a page with a status block also run `%s sync PAGE.md`." % status,
        "5. Run `%s 'WORDS THE USER USED'`. A pointer helps only if its page is listed there: if it is "
        "not, add the words it lacks to the page's `Keywords` (on its index line when it has no "
        "status block) and run it again." % hint,
        "6. Run `%s` and fix what you caused." % audit,
        "Change nothing if the files matter only to this request, one obvious search finds them, or "
        "you are unsure. Do not commit or push for this unless the user asked for a commit. Do not "
        "repeat your answer: finish with one line naming what you added and to which page, or that "
        "nothing was worth adding.",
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
        if rel in pages:
            mapped.append((rel, pages[rel]))
        elif maplib.blob_at(git, commit, git.project_path(rel)) is not None:
            unmapped.append(rel)
    unmapped, mapped = unmapped[:MAX_FILES], mapped[:MAX_FILES]
    if not unmapped and not mapped:
        return None
    with open(memo_path, "w", encoding="utf-8") as handle:
        json.dump({"asked": asked + 1, "offered": offered + unmapped + [p for p, _ in mapped]}, handle)
    return build_reason(effort, unmapped, mapped, root, cfg["wiki_dir"].replace(os.sep, "/"))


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
