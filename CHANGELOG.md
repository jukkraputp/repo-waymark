# Changelog

## [0.3.0]

- A map bullet may end with ` · Asked: ` and everyday wordings separated by `;`. The prompt hook and lookup search them like the role and never show them; a prompt they match costs the tokens of the pointer it now gets. In a benchmark of 129 changelog entries with every code name removed, the right pointer was shown for 49 instead of 39. Bullets without asked words behave as before, and older versions read asked words as part of the role.
- The learning hook and `/repo-waymark:learn` write asked words with each new bullet, and the skill can add them to an existing wiki.
- `W9` looks behind edits that change only a bullet's asked words or its place on the page, so adding asked words to a wiki does not hide pointers to changed code.
- Audit `W10` and `map.py check` report asked words that are written almost right, such as `· asked:`, and `S18` a bullet with asked words and no role.
- `lookup.py --json` lists them as `asked`.
- Added `benchmarks/changelog.py`, which asks for code in the words of changelog entries.

## [0.2.0]

The goal of this release is that an agent gets the right pointer for the fewest tokens. Output and roles are written for agents, not for reading.

- The prompt hook now finds single "Where to look" bullets instead of pages. A bullet is ranked by its own symbol, role and file name, with its page's title and keywords as context, English word forms agree (`redirects`, `redirected`), and phrases in scripts without word spaces, such as Thai, match as written. It shows up to four bullets that answer the prompt, best first. Before, it matched index lines and printed a page's first three bullets whatever the question. See `scripts/mapsearch.py` and the README's retrieval benchmark.
- Pointers are checked against the checkout before they are shown. One whose file Git records as renamed, or whose symbol now has a single definition elsewhere, is shown at its new place; in Python, one whose file only uses the symbol names the file that defines it; one that is not there says so and names the page to fix. Python definitions are read with `ast`, and those in JavaScript, TypeScript, Dart, Go, Rust, Java, Kotlin, Swift, C# and Lua by their nested blocks (`scripts/definitions.py`), always with their owner, so `Cart.total` is never taken for `Order.total`. What cannot be judged for certain is left as it is.
- Audit `W9` reports a bullet whose symbol changed at `main_ref` since the bullet was written. Reword the bullet, or add ``Checked at `<sha>` `` to the map when it still holds.
- The plugin records pointers by itself. Two new hooks count the searches and reads a prompt needed before its first edit; after a long search the Stop hook continues the turn once and asks Claude to check and add what was missing. No script edits the wiki: Claude does, with its ordinary file tools, so the permission mode applies and the change is left uncommitted for review. Silent in plan mode and headless runs, at most twice per session, and never twice for the same file. Turn it off with `"learn": false` or `WAYMARK_LEARN=0`; tune it with `WAYMARK_LEARN_MIN_CALLS` and `WAYMARK_LEARN_MAX`.
- The plugin also runs `stop_check.py`, which until now had to be copied into each repository, and which now escapes page names in its message.
- Added `map.py check`, which tests one proposed bullet against a page's map without writing, and the `/repo-waymark:learn` skill to record pointers on request.
- Shorter hook output: no category, no keywords, no page line when its bullets are shown. The lines start with the pointer; `where:` is gone and `trap:` stays. `WAYMARK_HOOK_WHERE_CHARS` defaults to `480`.
- Lookup prints only the bullets of a map that match the query, with the number left out; `--blocks all` prints whole maps.

## [0.1.9]

- The `post_git.py` reminder and the workflow skill now say to commit a status edit with the work it describes and not to open a pull request or push a commit only to record a merge; `Merged` waits for the topic's next status change, and audit `W3` flags a stale `Merged: no`.

## [0.1.8]

- Match conservative plural forms in index queries as a fallback when the original word has no prefix match, counting singular and plural forms of the same keyword once. The prompt hook remains index-based.
- Lookup also searches non-trap map bullet roles, symbols and file basenames when index hits leave room, or with `--deep`, ranking matches by keyword rarity and listing them after index hits. Map scanning reads at most 2 MB of topic pages and skips incomplete pages.
- Clarified that index keywords should include the words people use when searching.

## [0.1.7]

- Added the optional "Where to look" map: a short list of pointers into the code at the end of any topic page, introduced by `<!-- wiki-map v1 -->` and `## Where to look` (one to twelve bullets: a backticked pointer, an optional backticked symbol, ` — role`, and a `Trap:` prefix for misleading files; `ref:path` for branch-only files). Lookup prints it for the top three hits (all with `--blocks all`, also in `--json`), and the prompt hook adds up to three indented lines under a hit in the map's own order (`  where: \`path\` \`Symbol\` — role`, or `  trap: \`path\` — role`), within one shared budget `WAYMARK_HOOK_WHERE_CHARS` (default `320`, `0` turns them off). A role is shortened to `WAYMARK_HOOK_WHERE_ROLE_CHARS` characters (default `90`, cut at a word boundary with `…`, `0` for none); a line that still does not fit is retried with the pointer and symbol only and then dropped. A pointer or symbol is never cut.
- Map pages are read only as top-level `.md` files inside the wiki directory (an index link such as `../guide.md` is ignored), and lookup prints the map before the status block; `--json` hits carry `path` and `ref` per entry for every hit with a valid map. The hook charges each line plus its newline against `WAYMARK_HOOK_WHERE_CHARS`.
- Audit checks maps with `S18` (malformed, including a map placed before `<!-- history -->` on a status page), `W7` (pointer is not a regular file at `main_ref` or its own ref) and `W8` (line number, or the symbol's last segment is not a whole word in the file). The pointer and symbol of every map list item, valid or not (an unclosed pointer prefix up to the end of the line; role text stays visible), are masked from the wikilink, link and `G2` release tag scans, and the map is skipped by the `S13` heading scan. The parser follows CommonMark for backtick fences and up to three spaces before `##`, and rejects `*`, `+` and `-` followed by a tab bullets with `S18`.
- Added `scripts/map.py` with `template` and `suggest`. `suggest TERM...` finds commits on `main_ref` (or `--ref`) whose message contains a term (fixed string, case-insensitive), diffs each against its first parent, ranks files by matching commits then lines changed, drops files that are not regular files at the ref or are in the wiki directory, and prints ready-to-paste bullets with a `TODO` role plus the commits used. `--commit SHA` (repeatable) replaces the search and `--branch REF` lists a branch's files as `REF:path`; with a `--ref` whose name is not `main_ref`, pointers are written `REF:path` too (even when both name the same commit). One `git log` ORs all terms (at most 200 commits), paths are read NUL-delimited, root commits come from the parent list, shallow-clone boundary commits are skipped with a note, and Git failures exit 2. `template` prints an H1, an About line, the map section and the index line to add. It prints text and never edits a file.

## [0.1.6]

- Added two vendorable project hooks under `scripts/repo_hooks/`, documented in the README with an exec-form `.claude/settings.json` example. `post_git.py` (`PostToolUse`, `Bash|PowerShell`) reminds Claude that a `git commit`, `git merge`, `git push`, `gh pr create`, or `gh pr merge` may have changed a topic's status. `stop_check.py` (`Stop`) blocks once when `status.py check` finds problems in wiki files with uncommitted changes in this checkout. Both read the wiki directory, `main_ref`, and `merged_label` from the project's configuration and print commands relative to the repository root.
- `post_git.py` sees through `command`, `sudo`, `env`, `time`, and `nohup` prefixes and gh's `-R/--repo` flag, skips `git push --dry-run`/`-n`, `git commit --dry-run`, and `git -C` into a directory outside the repository, and reads PowerShell command text.
- `stop_check.py` stays silent for drift that is already committed, when Git is unavailable, and when the check crashes.
- The prompt hook looks for the wiki from the hook input's `cwd` before `CLAUDE_PROJECT_DIR`, so inside a worktree it previews the same checkout the Stop hook checks. `--root` and `WAYMARK_ROOT` still take precedence.

## [0.1.5]

- The prompt hook escapes every `<` and `>` in page- and index-derived text, so wiki content can no longer close its wrapper or imitate harness tags such as `</system-reminder>`. Only the hook's own wrapper lines stay literal, and the 8000-character cap applies after escaping.
- Words inside a query identifier no longer also count as keywords: `PROJ-12` stops matching a page that only mentions `PROJ-123` through the leftover word `proj`, in both lookup and the hook.
- `status.py sync` writes the front-matter `description` as valid YAML, double-quoting values such as `Cache: invalidation` and escaping `\` and `"`. `check` compares the parsed value, so valid plain or quoted descriptions stay in sync while invalid, unquoted, or multi-line ones are reported and replaced as a whole.
- `audit.py --no-git` runs the format checks that need no Git: `Tested` child bullets with a date and `@`, a `Published` tag's date and evidence pointer, backticked `Merged` refs, the `Canonical copy` shape, and the `W2` void or stale marker.

## [0.1.4]

- Added the optional `merged_label` setting: the `Merged` value meaning "in `main_ref`" can be renamed (for example `staging`) so blocks, index lines, lookup output, and hook previews no longer say `merged main` for code that only reached another branch. With a label configured, a block that still writes `main` fails `status.py check` and audit `S3` with a fix hint, and audit `S6` checks the label against `main_ref`.

## [0.1.3]

- The prompt hook injects less text: a word-only match also needs a keyword that is not common across the index (`WAYMARK_HOOK_MAX_DF`), it shows 3 shorter previews by default, status previews list only informative fields, and the header is one short line.

## [0.1.2]

- The prompt hook ignores turns Claude Code starts itself (task notifications, subagent and session messages) instead of matching their boilerplate.

## [0.1.1]

- Recognize issue-tracker keys as exact identifiers; the prompt hook matches them through index lines, while lookup also searches page bodies.

## [0.1.0]

- Added a Claude Code plugin with prompt-time wiki matching and skills for wiki lookup, audits, and status synchronization.
- Added standalone Python commands to search the wiki, check status evidence against Git, and generate or sync status pages.
- Added per-project configuration, an example wiki, format and audit references, and an offline test suite.
