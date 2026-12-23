#!/usr/bin/env python3
"""Does the prompt hook show the right pointer, and at what cost? No model is called.

    git clone https://github.com/psf/requests /tmp/requests
    python3 benchmarks/retrieval.py /tmp/requests [--hook PATH/prompt_hook.py] [--set dev|test] [--misses]

The clone is only read: the benchmark wiki lives in a temporary directory. Runs the hook on:

- questions written for this benchmark, each with the pointers that answer it (`--set` picks the tuning or
  the held-out half);
- up to 200 real commit subjects from the clone's history, where the answer is any mapped function or
  method, by its full name, that the commit changed. Nobody wrote these for a benchmark, and many say nothing ("Use BytesIO for bytes.");
- everyday prompts that must print nothing.

Prints pointers shown, right pointer first, tokens (characters / 4) and false alarms. A trap, or a pointer
the hook marks as not there, does not count as right. `--hook` compares
another version of the hook.
"""
import argparse
import ast
import os
import random
import re
import subprocess
import sys
import tempfile
import warnings

import retrieval_data as data

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = "src/requests/"
POINTER = re.compile(r"`(?:[^`]*/)?([^/`]+)`(?: `([^`]+)`)?")
UNUSABLE = re.compile(r"\((?:gone|not here now|no `[^`]*` there now); fix ")
UNINFORMATIVE = re.compile(r"(?i)(v?\d|bump|release|merge|revert|update (version|copyright)|pep8|flake|style|typo)")


def split_bullet(line):
    head, role = line.split(" — ", 1)
    trap = head.startswith("Trap: ")
    name, _, symbol = (head[6:] if trap else head).partition(" ")
    return trap, name, symbol, role


def write_wiki(root):
    wiki = os.path.join(root, ".claude", "memory")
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


def functions(node, prefix=""):
    """(qualified name, node) of every function and method."""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.ClassDef)):
            if isinstance(child, ast.FunctionDef):
                yield prefix + child.name, child
            yield from functions(child, prefix + child.name + ".")


def mapped_symbols():
    """(file, symbol) of every bullet that can be an answer. A trap cannot."""
    return {(name, symbol) for page in data.WIKI.values()
            for trap, name, symbol, _ in map(split_bullet, page[3].strip().split("\n")) if symbol and not trap}


def commit_questions(root):
    """[(subject, ["file Class.method", ...])] in a fixed random order."""
    mapped = mapped_symbols()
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
            answers.update(name + " " + full for full, n in functions(tree)
                           if (name, full) in mapped
                           and any(a <= n.end_lineno and a + max(k, 1) - 1 >= n.lineno for a, k in spans))
        if 1 <= len(answers) <= 2:
            found[subject] = sorted(answers)
    questions = sorted(found.items())
    random.Random(7).shuffle(questions)
    return questions[:200]


def ask(hook, wiki_root, repo, prompt):
    env = {k: v for k, v in os.environ.items() if not k.startswith("WAYMARK_") and k != "CLAUDE_PROJECT_DIR"}
    env.update(WAYMARK_ROOT=wiki_root, WAYMARK_GIT_ROOT=repo)
    return subprocess.run([sys.executable, hook, prompt], cwd=wiki_root, env=env, stdout=subprocess.PIPE,
                          encoding="utf-8").stdout


def shown(output):
    """["file Symbol", ...] of the pointers an agent could follow."""
    out = []
    for line in output.split("\n"):
        match = POINTER.search(line) if line.lstrip().startswith(("`", "where:")) else None
        if match and not UNUSABLE.search(line):
            out.append(match[1] + " " + (match[2] or match[1][:-3]))
    return out


def answers_match(got, answers):
    """A question may name just the method, since the wiki maps only one of that name per file."""
    name, _, symbol = got.partition(" ")
    return got in answers or name + " " + symbol.split(".")[-1] in answers


def score(label, hook, wiki_root, repo, questions, misses):
    right = first = fired = size = 0
    for prompt, answers in questions:
        output = ask(hook, wiki_root, repo, prompt)
        got = shown(output)
        ok = any(answers_match(g, answers) for g in got)
        right, first = right + ok, first + (bool(got) and answers_match(got[0], answers))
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
    repo, hook, dev = os.path.abspath(opts.repo), os.path.abspath(opts.hook), opts.set == "dev"
    commits = commit_questions(repo)
    silent = data.NEG_DEV if dev else data.NEG_TEST
    with tempfile.TemporaryDirectory() as wiki_root:
        write_wiki(wiki_root)
        score("questions", hook, wiki_root, repo, data.DEV if dev else data.TEST, opts.misses)
        score("commit subjects", hook, wiki_root, repo, commits, opts.misses)
        alarms = [p for p in silent if ask(hook, wiki_root, repo, p)]
    print("%-16s %d/%d false alarms %s" % ("everyday prompts", len(alarms), len(silent), alarms or ""))


if __name__ == "__main__":
    main()
