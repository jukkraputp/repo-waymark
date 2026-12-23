#!/usr/bin/env python3
"""Does the prompt hook show the right pointer, and at what cost? No model is called.

    git clone https://github.com/psf/requests /tmp/requests
    python3 benchmarks/retrieval.py /tmp/requests [--hook PATH/prompt_hook.py] [--set dev|test] [--misses]

Writes the benchmark wiki into the clone's `.claude/memory` (use a throwaway clone) and runs the hook on:

- questions written for this benchmark, each with the pointers that answer it (`--set` picks the tuning or
  the held-out half);
- up to 200 real commit subjects from the clone's history, where the answer is any mapped function that
  the commit changed. Nobody wrote these for a benchmark, and many say nothing ("Use BytesIO for bytes.");
- everyday prompts that must print nothing.

Prints pointers shown, right pointer first, tokens (characters / 4) and false alarms. `--hook` compares
another version of the hook.
"""
import argparse
import ast
import os
import random
import re
import shutil
import subprocess
import sys
import warnings

import retrieval_data as data

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = "src/requests/"
POINTER = re.compile(r"`(?:[^`]*/)?([^/`]+)`(?: `([^`]+)`)?")
UNINFORMATIVE = re.compile(r"(?i)(v?\d|bump|release|merge|revert|update (version|copyright)|pep8|flake|style|typo)")


def split_bullet(line):
    head, role = line.split(" — ", 1)
    trap = head.startswith("Trap: ")
    name, _, symbol = (head[6:] if trap else head).partition(" ")
    return trap, name, symbol, role


def write_wiki(root):
    wiki = os.path.join(root, ".claude", "memory")
    shutil.rmtree(wiki, ignore_errors=True)
    os.makedirs(wiki)
    index = ["# Code", ""]
    for slug, (title, about, keywords, bullets) in data.WIKI.items():
        page = ["# " + title, "", about, "", "<!-- wiki-map v1 -->", "## Where to look", ""]
        for trap, name, symbol, role in map(split_bullet, bullets.strip().split("\n")):
            page.append("- %s`%s%s`%s — %s" % ("Trap: " if trap else "", SRC, name, " `%s`" % symbol if symbol else "", role))
        with open(os.path.join(wiki, slug + ".md"), "w", encoding="utf-8") as handle:
            handle.write("\n".join(page) + "\n")
        index.append("- [%s](%s.md) — %s · Keywords: %s" % (title, slug, about, keywords))
    with open(os.path.join(wiki, "index-code.md"), "w", encoding="utf-8") as handle:
        handle.write("\n".join(index) + "\n")
    with open(os.path.join(root, ".repo-waymark.json"), "w", encoding="utf-8") as handle:
        handle.write('{"main_ref": "HEAD"}\n')


def git(root, *args):
    return subprocess.run(["git", "-C", root, *args], stdout=subprocess.PIPE, encoding="utf-8", errors="replace").stdout


def commit_questions(root):
    """[(subject, ["file function", ...])] in a fixed random order."""
    mapped = {(name, symbol.split(".")[-1]) for page in data.WIKI.values()
              for _, name, symbol, _ in map(split_bullet, page[3].strip().split("\n")) if symbol}
    log = git(root, "log", "--no-merges", "--format=%x01%H%x02%s", "-U0", "-p", "--", SRC + "*.py", "requests/*.py")
    found = {}
    for commit in log.split("\x01")[1:]:
        head, _, diff = commit.partition("\n")
        sha, subject = head.split("\x02", 1)
        if len(subject.split()) < 4 or UNINFORMATIVE.match(subject) or subject in found:
            continue
        parts = [p for p in re.split(r"^diff --git ", diff, flags=re.M)[1:] if re.search(r"^\+\+\+ b/", p, re.M)]
        paths = [re.search(r"^\+\+\+ b/(\S+)$", p, re.M)[1] for p in parts]
        if not 1 <= len(paths) <= 2 or any("packages/" in p for p in paths):
            continue
        answers = set()
        for part, path in zip(parts, paths):
            spans = [(int(a), int(n or 1)) for a, n in re.findall(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@", part, re.M)]
            try:
                tree = ast.parse(git(root, "show", sha + ":" + path))
            except (SyntaxError, ValueError):
                continue
            name = path.split("requests/", 1)[-1]
            answers.update(name + " " + n.name for n in ast.walk(tree)
                           if isinstance(n, ast.FunctionDef) and (name, n.name) in mapped
                           and any(a <= n.end_lineno and a + max(k, 1) - 1 >= n.lineno for a, k in spans))
        if 1 <= len(answers) <= 2:
            found[subject] = sorted(answers)
    questions = sorted(found.items())
    random.Random(7).shuffle(questions)
    return questions[:200]


def ask(hook, root, prompt):
    return subprocess.run([sys.executable, hook, prompt], cwd=root, stdout=subprocess.PIPE, encoding="utf-8").stdout


def shown(output):
    out = []
    for line in output.split("\n"):
        match = POINTER.search(line) if line.lstrip().startswith(("`", "where:", "trap:")) else None
        if match:
            out.append(match[1] + " " + (match[2] or match[1][:-3]).split(".")[-1])
    return out


def score(label, hook, root, questions, misses):
    right = first = fired = size = 0
    for prompt, answers in questions:
        output = ask(hook, root, prompt)
        got = shown(output)
        ok = any(g in answers for g in got)
        right, first = right + ok, first + (bool(got) and got[0] in answers)
        fired, size = fired + bool(output), size + len(output)
        if misses and not ok:
            print("    miss: %s\n      want %s, got %s" % (prompt, answers, got))
    print("%-16s right pointer shown %3d/%d, first %3d, any output %3d, mean tokens %3.0f"
          % (label, right, len(questions), first, fired, size / 4 / max(len(questions), 1)))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("repo")
    parser.add_argument("--hook", default=os.path.join(HERE, "..", "scripts", "prompt_hook.py"))
    parser.add_argument("--set", choices=("dev", "test"), default="test")
    parser.add_argument("--misses", action="store_true")
    opts = parser.parse_args()
    warnings.simplefilter("ignore")   # old commits carry invalid escapes
    root, hook, dev = os.path.abspath(opts.repo), os.path.abspath(opts.hook), opts.set == "dev"
    commits = commit_questions(root)
    write_wiki(root)
    score("questions", hook, root, data.DEV if dev else data.TEST, opts.misses)
    score("commit subjects", hook, root, commits, opts.misses)
    silent = data.NEG_DEV if dev else data.NEG_TEST
    alarms = [p for p in silent if ask(hook, root, p)]
    print("%-16s %d/%d false alarms %s" % ("everyday prompts", len(alarms), len(silent), alarms or ""))


if __name__ == "__main__":
    main()
