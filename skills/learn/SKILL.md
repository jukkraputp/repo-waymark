---
name: learn
description: Record where something was found in the code, as "Where to look" pointers in the repository's Repo Waymark wiki.
argument-hint: "[what was hard to find]"
disable-model-invocation: true
---

# Record where the answer was

The plugin's Stop hook asks for this by itself after a long search. Use this skill to do it on request, for what `$ARGUMENTS` names or, without arguments, for the longest search in this session.

1. See what the next session will get for the same request, in the words the user used. Stop if it already gives the answer.

   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/prompt_hook.py" 'how long is the request timeout'
   ```

2. Draft at most three bullets for the page of that topic in the wiki directory: ``- `path` `Symbol` — role``. Always name a symbol when there is one. Write the role as search words, not prose: what it does, then the words the user used, in their language. The first 90 characters are shown; the rest is still searched. Start with `Trap: ` only for a file that was opened and misled you in this session. When no page fits, `map.py template` prints a new one with its index line.
3. Check each draft, with `--replace N` to reword bullet N or when the map is full, and without `--page` for a page that does not exist yet. Only if it prints `OK`, write it to the page.

   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/map.py" check --page network.md -- '- `src/client.py` `Client.timeout` — request timeout seconds, main backend'
   ```

4. Repeat step 1 once. If the answer is still missing, reword the role once and leave it at that: a request of one ordinary word never matches.

Record nothing that matters only to this request. Do not commit or push unless the user asked for a commit. Finish with one line: what was added, or that nothing was worth adding.
