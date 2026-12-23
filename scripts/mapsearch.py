"""Rank single "Where to look" bullets against a prompt. Used by prompt_hook.py.

A bullet is the unit of retrieval: a prompt gets the few pointers that answer it, not the first ones on
a page that happens to match. A bullet is found through its own words (symbol, role, file name) and, at
a lower weight, its page's title, summary and index keywords. Standard library only, Python 3.9+.
"""
import math
import os
import posixpath
import re
import sys
from functools import lru_cache

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import maplib  # noqa: E402
import wikilib as wl  # noqa: E402

MAX_SCAN_BYTES = 2000000
SYMBOL, ROLE, FILE, PAGE = 1.3, 1.0, 0.5, 0.4   # field weights
PREFIX = 0.6             # weight of `cert` against `certificate`
MIN_SCORE = 0.85         # in units of ln(1 + bullets): roughly one rare word plus one common one
KEEP = 0.6               # a bullet is shown when it scores at least this share of the best one

STOP = wl.STOP | set("""code file files function functions method methods class line lines wrong right fail
fails failed failing find look looks where show tell help problem issue bug error errors broken instead
even though passed pass value values default defaults wrong correct correctly properly really actually
write read create new first last way thing things something every same different please see handle handles
handled handling""".split())
_TOKEN = re.compile(r"[a-z]+|[0-9]{2,}")
_CAMEL = re.compile(r"([a-z0-9])([A-Z])|([A-Z]+)([A-Z][a-z])")
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:(?:\.|::|#)[A-Za-z_][A-Za-z0-9_]*)*")
# Runs of letters outside the Latin range, such as Thai or Japanese, which put no spaces between words.
_FOREIGN = re.compile(r"[^\W\d_a-zA-Z\u00c0-\u024f](?:[^\s,;.()`\"'/·|a-zA-Z0-9]*[^\s,;.()`\"'/·|a-zA-Z0-9])?")


@lru_cache(maxsize=None)
def stem(word):
    """A crude English stem, so `pickling`, `pickles` and `pickle` agree. Only equality matters."""
    if len(word) > 4 and word.endswith("ies"):
        word = word[:-3] + "y"
    elif len(word) > 3 and word.endswith("s") and word[-2] not in "su":
        word = word[:-1]
    for end in ("ing", "ed", "ion"):
        base = word[:-len(end)]
        if word.endswith(end) and len(base) >= 3 and re.search("[aeiouy]", base) and (end != "ion" or base[-1] in "st"):
            word = base[:-1] if len(base) > 3 and base[-1] == base[-2] and base[-1] not in "lsz" else base
            break
    if len(word) > 3 and word.endswith("e"):
        word = word[:-1]
    return word[:-1] + "i" if len(word) > 2 and word.endswith("y") else word


def split_words(text):
    return _CAMEL.sub(lambda m: (m[1] or m[3]) + " " + (m[2] or m[4]), text)


def terms(text):
    """Stems of the useful Latin words and numbers in the text."""
    return {stem(w) for w in _TOKEN.findall(wl.fold(split_words(text)))
            if (len(w) >= 3 or w.isdigit()) and w not in STOP}


def foreign(text):
    return {m for m in _FOREIGN.findall(text.lower()) if len(m) >= 3}


def exact_names(text):
    """Folded identifier-shaped tokens of the text: snake_case, camelCase, dotted and ALL_CAPS names."""
    out = set()
    for token in _IDENT.findall(text):
        for name in {token, re.split(r"\.|::|#", token)[-1]}:
            if len(name) >= 4 and ("_" in name.strip("_") or re.search(r"[a-z][A-Z]", name)):
                out.add(name.lower())
    return out


class Bullet(object):
    __slots__ = ("page", "entry", "weights", "own", "names", "phrases", "file", "score")

    def __init__(self, page, entry, page_terms, page_phrases):
        self.page, self.entry, self.score = page, entry, 0.0
        symbol = entry.symbol or ""
        self.weights = dict.fromkeys(page_terms, PAGE)
        own = {}
        for text, weight in ((posixpath.splitext(posixpath.basename(entry.path))[0], FILE),
                             (entry.role, ROLE), (symbol, SYMBOL)):
            for term in terms(text):
                own[term] = max(weight, own.get(term, 0))
        self.weights.update(own)
        self.own = frozenset(own)
        self.file = posixpath.basename(entry.path).lower()
        self.names = exact_names(symbol + " " + entry.role)
        self.phrases = foreign(entry.role) | page_phrases


def load(root, cfg):
    """Every bullet of every usable map in the wiki, bounded by MAX_SCAN_BYTES."""
    context = {}
    for entry in wl.load_entries(root, cfg):
        if entry.page and not entry.is_status:
            context.setdefault(entry.page, entry.line[wl.INDEX_LINE.match(entry.line).end():])
        elif entry.page:
            context.setdefault(entry.page, entry.line.partition("Keywords:")[2])
    bullets, left = [], MAX_SCAN_BYTES
    wiki = os.path.realpath(wl.wiki_dir(root, cfg))
    for path in wl.page_files(root, cfg):
        name = os.path.basename(path)
        real = os.path.realpath(path)
        if os.path.dirname(real) != wiki or not os.path.isfile(real):
            continue   # a link out of the wiki
        left -= os.path.getsize(path)
        if left < 0:
            break
        text = wl.read(path)
        section = maplib.parse_map(text) if maplib.MAP_MARKER in text else None
        if section is None or not section.usable:
            continue
        heading = re.search(r"^# (.+)$", text, re.M)
        about = (heading[1] if heading else name[:-3]) + " " + context.get(name, "").replace("Keywords:", " ")
        page_terms, page_phrases = terms(about), foreign(about)
        bullets += [Bullet(name, e, page_terms, page_phrases) for e in section.entries]
    return bullets


def search(bullets, prompt, limit):
    """The best bullets for the prompt, best first; empty when nothing matches well enough.

    A bullet needs two matching words, one of them its own, or one exact identifier, or one phrase in
    a script without word spaces. One ordinary word is never enough: `close the issue` is not about
    `Response.close`. Each pointer and symbol is returned once."""
    wanted = terms(prompt)
    names = exact_names(prompt)
    lowered = prompt.lower()
    files = set(re.findall(r"[\w-]+\.[a-z]{1,5}\b", lowered))
    if not bullets or limit <= 0 or len(prompt) > 200000:
        return []
    vocabulary = {}
    for b in bullets:
        for term in b.weights:
            vocabulary[term] = vocabulary.get(term, 0) + 1
    unit = math.log(1 + len(bullets))
    # Each prompt word stands for itself, else for indexed words it abbreviates or extends.
    forms = {}
    for term in sorted(wanted, key=lambda t: (-len(t), t))[:60]:
        if term in vocabulary:
            forms[term] = {term: 1.0}
        elif len(term) >= 4:
            near = {t: PREFIX for t in vocabulary
                    if len(t) >= 4 and not t.isdigit() and (t.startswith(term) or term.startswith(t))}
            if near:
                forms[term] = near
    found = []
    for b in bullets:
        score, matched, own = 0.0, 0, 0
        for options in forms.values():
            best = max(((b.weights[t] * w * math.log(1 + len(bullets) / vocabulary[t]), t)
                        for t, w in options.items() if t in b.weights), default=None)
            if best:
                score += best[0]
                matched += 1
                own += best[1] in b.own
        exact = len(names & b.names)
        phrases = sum(1 for p in b.phrases if p in lowered)
        score = score / unit + 1.5 * exact + 1.0 * phrases + (1.0 if b.file in files else 0)
        if exact or phrases or (matched >= 2 and own and score >= MIN_SCORE):
            b.score = score
            found.append(b)
    found.sort(key=lambda b: -b.score)
    out, seen = [], set()
    for b in found:
        key = (b.entry.ref, posixpath.normpath(b.entry.path), b.entry.symbol)
        if key in seen or b.score < KEEP * found[0].score:
            continue
        seen.add(key)
        out.append(b)
        if len(out) == limit:
            break
    return out
