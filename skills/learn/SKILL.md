---
name: learn
description: Use after a long search for code in a repository with a Repo Waymark wiki, or when the user asks to record where something was found, to add the missing "Where to look" pointers.
argument-hint: "[what was hard to find]"
---

# Record where the answer was

The plugin's Stop hook asks for this by itself after a long search. Use this skill to do it on request, for what `$ARGUMENTS` names or, without arguments, for the longest search in this session.

1. Work out from this session what was asked, which files were opened first and turned out wrong, and which file held the answer.
2. Look up the request in the words the user used.

   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/lookup.py" --deep -- 'request timeout'
   ```

3. Choose at most three changes.

   | What happened | Change |
   | --- | --- |
   | The file that held the answer is in no map | A bullet on the topic's page |
   | A file opened in this session looked right and was wrong | A `Trap: ` bullet that names the right file |
   | A map has the file, but the page was not suggested for this request | Only the missing words in the page's `Keywords` (step 6) |
   | A map has the file below its first three bullets | Move the bullet up |
   | No page covers the topic | A new page from `map.py template`, with its index line |
   | The file matters only to this request, or one obvious search finds it | Nothing |

4. Validate each bullet at its position. The prompt hook shows a page's first three bullets, so place the most useful ones there. Drop a bullet that fails.

   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/map.py" check --page network.md --at 1 -- '- `src/client.py` `Client.timeout` — request timeout for the main backend'
   ```

5. Edit the page. On a page with a status block, also run `status.py sync` on it.
6. Preview the prompt hook with the same words. A pointer helps only if its page is listed: if it is not, add the words it lacks to the page's `Keywords` field, or to its index line when it has no status block, and preview again.

   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/prompt_hook.py" 'how long is the request timeout'
   ```

7. Run `audit.py` and fix what the edit caused.

Write a trap only for a file that was opened and misled this session; a guess from reading the code does not qualify. Keep a role under about 90 characters. Do not commit or push unless the user asked for a commit. Finish with one line naming what was added and to which page, or say that nothing was worth adding.
