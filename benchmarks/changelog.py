#!/usr/bin/env python3
"""Does the prompt hook find code from a changelog entry somebody else wrote? No model is called.

    git clone https://github.com/pallets/click /tmp/click
    python3 benchmarks/changelog.py /tmp/click [--hook PATH/prompt_hook.py] [--plain] [--no-asked] [--misses]

A question is an entry that a change added to CHANGES.rst; its answers are the mapped functions the same
change touched. Entries often name the code, so `--plain` removes every ``literal`` and :role:`link`, which
leaves loosely worded prose. `--no-asked` drops the asked words from the wiki. Prints how often a right
pointer was shown, how often only wrong ones were, the tokens (characters / 4), and how many everyday prompts
that have nothing to do with the code printed something.
"""
import argparse
import ast
import os
import re
import tempfile

import click_data as data
import retrieval as r
import retrieval_data as noise

SRC = "src/click/"


def bullets():
    """(file, symbol, role, asked) of every bullet, by page."""
    for slug, page in data.WIKI.items():
        for line in page[3].strip().split("\n"):
            head, _, role = line.partition(" — ")
            name, _, symbol = head.partition(" ")
            role, _, asked = role.partition(" · Asked: ")
            yield slug, name, symbol, role, asked


def write_wiki(root, asked):
    wiki = os.path.join(root, ".claude", "memory")
    os.makedirs(wiki)
    pages, index = {}, ["# Code", ""]
    for slug, name, symbol, role, words in bullets():
        pages.setdefault(slug, []).append("- `%s%s` `%s` — %s%s" % (
            SRC, name, symbol, role, " · Asked: " + words if asked else ""))
    for slug, lines in pages.items():
        title, about, keywords, _ = data.WIKI[slug]
        with open(os.path.join(wiki, slug + ".md"), "w", encoding="utf-8") as handle:
            handle.write("\n".join(["# " + title, "", about, "", "<!-- wiki-map v1 -->", "## Where to look", ""] + lines) + "\n")
        index.append("- [%s](%s.md) — %s · Keywords: %s" % (title, slug, about, keywords))
    with open(os.path.join(wiki, "index-code.md"), "w", encoding="utf-8") as handle:
        handle.write("\n".join(index) + "\n")
    with open(os.path.join(root, ".repo-waymark.json"), "w", encoding="utf-8") as handle:
        handle.write('{"main_ref": "HEAD"}\n')


def entries(added):
    """The changelog entries among a diff's added lines, each as one line without its issue links."""
    for block in re.split(r"^-\s{1,3}", added, flags=re.M)[1:]:
        text = re.split(r"\n\s*\n|\n(?=\S)", block)[0]
        text = re.sub(r":(?:issue|pr|ghsa):`[^`]*`|``?#\d+``?_?|`#\d+`_|\(?#\d+\)?", " ", text)
        yield re.sub(r"[\s,]*$", "", re.sub(r"\s+", " ", text)).strip()


def plain(text):
    text = re.sub(r"``[^`]*``|:[\w:]+:`[^`]*`|`[^`]*`_?", " ", text)
    return re.sub(r"\s+([.,;:])", r"\1", re.sub(r"\s+", " ", text)).strip()


def questions(repo, strip):
    """[(entry, ["file method", ...])], oldest first. A change with several entries is left out: which
    entry belongs to which function would be a guess."""
    mapped = {(name, symbol.split(".")[-1].strip("_")) for _, name, symbol, _, _ in bullets()}
    out, seen = [], set()
    shas = r.git(repo, "log", "--first-parent", "--reverse", "--format=%H", "--", "CHANGES.rst").split()
    for sha in shas:
        diff = r.git(repo, "diff", "-U0", sha + "^1", sha, "--", "CHANGES.rst", "src/click/*.py", "click/*.py")
        parts = {re.search(r"^\+\+\+ b/(\S+)$", p, re.M)[1]: p for p in re.split(r"^diff --git ", diff, flags=re.M)[1:]
                 if re.search(r"^\+\+\+ b/", p, re.M)}
        log = parts.pop("CHANGES.rst", "")
        found = list(entries("\n".join(line[1:] for line in log.split("\n") if re.match(r"\+(?!\+\+ )", line))))
        if len(found) != 1 or not 1 <= len(parts) <= 3:
            continue
        answers = set()
        for path, part in parts.items():
            spans = [(int(a), int(n or 1)) for a, n in re.findall(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@", part, re.M)]
            try:
                tree = ast.parse(r.git(repo, "show", sha + ":" + path))
            except (SyntaxError, ValueError):
                continue
            name = path.split("click/")[-1]
            answers.update((name, full.split(".")[-1].strip("_")) for full, n in r.functions(tree)
                           if any(a <= n.end_lineno and a + max(k, 1) - 1 >= n.lineno for a, k in spans))
        answers &= mapped
        text = plain(found[0]) if strip else found[0]
        if 1 <= len(answers) <= 3 and len(re.findall(r"[A-Za-z]{2,}", text)) >= 5 and text not in seen:
            seen.add(text)
            out.append((text, sorted(answers)))
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("repo")
    parser.add_argument("--hook", default=os.path.join(r.HERE, "..", "scripts", "prompt_hook.py"))
    parser.add_argument("--plain", action="store_true")
    parser.add_argument("--no-asked", action="store_true")
    parser.add_argument("--misses", action="store_true")
    opts = parser.parse_args()
    repo, hook = os.path.abspath(opts.repo), os.path.abspath(opts.hook)
    right = first = wrong = size = 0
    asked = questions(repo, opts.plain)
    with tempfile.TemporaryDirectory() as root:
        write_wiki(root, not opts.no_asked)
        silent = noise.NEG_DEV + noise.NEG_TEST
        alarms = [p for p in silent if r.ask(hook, root, repo, p)]
        for prompt, answers in asked:
            output = r.ask(hook, root, repo, prompt)
            got = [(g.partition(" ")[0], g.split(".")[-1].split(" ")[-1].strip("_")) for g in r.shown(output)]
            hits = [g in answers for g in got]
            right, first, wrong = right + any(hits), first + hits[:1].count(True), wrong + (bool(got) and not any(hits))
            size += len(output)
            if opts.misses and not any(hits):
                print("miss: %s\n  want %s, got %s" % (prompt, answers, got))
    print("entries %d: right pointer shown %d, first %d, only wrong ones %d, nothing %d, mean tokens %.0f" % (
        len(asked), right, first, wrong, len(asked) - right - wrong, size / 4 / max(len(asked), 1)))
    print("everyday prompts that printed something: %d of %d %s" % (len(alarms), len(silent), alarms or ""))


if __name__ == "__main__":
    main()
