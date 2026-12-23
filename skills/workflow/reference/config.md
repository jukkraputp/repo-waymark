# Project configuration

Add `.repo-waymark.json` at the project root when it needs to override the defaults. Omitted keys keep their defaults.

| Key | Default | Meaning |
| --- | --- | --- |
| `wiki_dir` | `.claude/memory` | Relative path within the project to the wiki directory. |
| `main_ref` | `origin/main` | Git reference used to verify mainline merge claims. |
| `extra_fields` | `{}` | Project-specific status fields keyed by the name used in the block. Each field has a nonempty `vocab` of single tokens, a `label` for the generated index, and an optional `omit_when` token. A configured field remains required in the block even if its current token omits it from the index. |
| `release_tag_pattern` | `null` | Python regular expression that matches complete release tag strings in topic text. A match without a Git tag raises `G2`. The default disables this scan. |
| `merged_label` | `main` | The `Merged` value that means "in `main_ref`". Lowercase, matching `[a-z0-9][a-z0-9._/-]{0,31}`, not ending in `.`, and not one of `no`, `integration`, `partial`, `n/a`, or `unknown`. With a non-default label, a block that writes `Merged: main` is invalid (`S3`) until it uses the label. |
| `learn` | `true` | Whether the Stop hook asks Claude to record pointers after a long search. See [below](#learning-from-long-searches). |

```json
{
  "wiki_dir": "docs/wiki",
  "main_ref": "origin/trunk",
  "extra_fields": {
    "Approval": {
      "vocab": ["pending", "granted", "unknown"],
      "label": "approval",
      "omit_when": "unknown"
    }
  },
  "release_tag_pattern": "\\bv[0-9]+\\.[0-9]+\\.[0-9]+\\b"
}
```

A team that merges into `staging` and releases to `main` later can name that stage instead of `main`:

```json
{
  "main_ref": "origin/staging",
  "merged_label": "staging"
}
```

Blocks then write ``- **Merged:** staging — in `origin/staging`, not in `origin/main` ``, and index lines, lookup output, and hook previews show `merged staging`. `status.py template` prints the vocabulary with the configured label.

The CLI resolves the project from `--root DIR`, then `WAYMARK_ROOT`. Without either, it walks up from `CLAUDE_PROJECT_DIR` or the working directory, stopping at a Git checkout boundary. Hooks start at the hook input's `cwd` instead, which follows Claude into a worktree, and fall back to `CLAUDE_PROJECT_DIR` when it has no wiki. Discovery looks for `.repo-waymark.json` or a default wiki with category indexes. Set `WAYMARK_GIT_ROOT` to use a separate local checkout for Git evidence, such as when working on an exported wiki.

The prompt hook supports `WAYMARK_HOOK_MIN_KEYWORDS` (default `2`), `WAYMARK_HOOK_MAX_DF` (`0.03`), `WAYMARK_HOOK_MAX_HITS` (`3`), `WAYMARK_HOOK_ENTRY_CHARS` (`160`), `WAYMARK_HOOK_STATUS_CHARS` (`220`), `WAYMARK_HOOK_WHERE_CHARS` (`480`: budget for the pointer lines; a line is kept whole, retried without its role, or dropped, and a pointer or symbol is never cut; `0` turns them off), and `WAYMARK_HOOK_WHERE_ROLE_CHARS` (`90`: roles are cut at a word boundary to this length, `0` for pointer and symbol only). These tune the hook's suggestions. A keyword on more than the `WAYMARK_HOOK_MAX_DF` share of index lines (and on more than 3 lines) is common: a word-only hook match also needs at least one keyword that is not common. CLI lookup can qualify a result with one matching keyword.

## Learning from long searches

`learn_hook.py` runs on `PostToolUse` and `Stop`. It counts a prompt's searches (`Grep`, `Glob`, and shell commands such as `rg`, `grep` and `find`) and file reads up to the first edit of a repository file, by an edit tool or by a shell command such as `sed -i`, `tee` or `cat >`. Reading or searching the wiki, files outside the repository, and reading on in a file already open do not count; subagent searches do. At `Stop` it continues the turn once, with instructions to record what would have shortened the search, when all of these hold:

- there were at least `WAYMARK_LEARN_MIN_CALLS` (default `6`) searches and reads, one of them a search;
- the prompt opened a file that exists at `main_ref` and was not already raised in this session;
- the session has had fewer than `WAYMARK_LEARN_MAX` (default `2`) such requests.

It stays silent in plan mode, when the answer ends with a question to the user, when `main_ref` does not resolve, and in `claude -p` and SDK sessions, where the extra turn would replace the answer. Those sessions are recognized by an environment variable Claude Code does not document, so set `WAYMARK_LEARN=0` in scripted runs and benchmarks. `WAYMARK_LEARN=1` forces the hook on, also over `"learn": false`.

The counts live in a private per-user folder in the temporary directory: tool kind, file paths and prompt ID, never search terms, commands or file contents. A shell command that cannot be read for certain, such as one with an unknown option or a subshell, is not counted. A prompt's counts are deleted when it ends. What an interrupted prompt left behind carries another prompt ID, so it is not counted, and it is deleted when the next prompt ends. A Claude Code version that sends hooks no prompt ID records nothing.
