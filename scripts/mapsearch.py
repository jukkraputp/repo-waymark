"""Rank single "Where to look" bullets against a prompt. Used by prompt_hook.py.

A bullet is the unit of retrieval: a prompt gets the few pointers that answer it, not the first ones on
a page that happens to match. A bullet is found through its own words (symbol, role, asked words, file
name) and, at a lower weight, its page's title, summary and index keywords. Standard library only, Python 3.9+.
"""
import math
import os
import posixpath
import re
import sys
import unicodedata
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
MAX_FOREIGN_CHARS = 8000
MIN_PHRASE = 4            # shortest phrase that can equal a phrase of the prompt
MIN_INSIDE = 7           # shortest phrase that counts when one merely contains the other
# Polite and asking words around what a Thai prompt is about. Words that say what to do stay: adding a
# product is not deleting one.
_THAI_BEFORE = ("ช่วย", "รบกวน", "อยากให้", "อยาก", "ตอนนี้")
_THAI_DO = ("ดู", "แก้")   # these say what to do, so a phrase without them is a weaker one
WEAKER = 0.75
_THAI_AFTER = ("ครับ", "คับ", "ค่ะ", "คะ", "นะ", "จ้า", "หน่อย", "ด้วย", "ไหม", "มั้ย", "เลย", "ยังไง", "อย่างไร", "ตรงไหน", "ที่ไหน", "ทำ", "ให้")
# Talk about the repository itself. The words count only for bullets that use the same phrase.
_WORKFLOW = re.compile(r"\bpull\s+requests?\b|\bmerge\s+requests?\b(?!\s+(?!from\b|for\b|by\b|to\b|and\b|is\b|on\b|in\b|with\b|that\b"
                       r"|please\b|now\b)[a-z])|\bmerge\s+conflicts?\b|\bcommit\s+messages?\b|\brelease\s+notes?\b|\bcode\s+reviews?\b"
                       r"|\bgit\s+(?:add|commit|push|pull|merge|rebase|status|log|diff|stash|checkout|switch|tag)\b", re.I)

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
    """{phrase: weight} for scripts outside the Latin range, such as Thai, which put no spaces between words:
    each run of letters and their marks, as written and without the polite words around it."""
    if text.isascii():
        return {}
    runs, run = set(), []
    for char in text[:MAX_FOREIGN_CHARS] + " ":
        if char > "\u024f" and unicodedata.category(char)[0] in "LM":
            run.append(char.lower())
        elif run:
            runs.add("".join(run))
            run = []
    out = dict.fromkeys(runs, 1.0)
    for full in runs:
        short, last, weight = full, None, 1.0
        while short != last:
            last = short
            for word in _THAI_BEFORE:
                rest = short[len(word):]
                if short.startswith(word) and rest and unicodedata.category(rest[0])[0] == "L":   # not mid-letter
                    short = rest
            for word in _THAI_DO:
                rest = short[len(word):]
                if short.startswith(word) and len(rest) >= MIN_PHRASE and unicodedata.category(rest[0])[0] == "L":
                    out[short] = max(weight, out.get(short, 0))
                    short, weight = rest, WEAKER
            for word in _THAI_AFTER:
                if short.endswith(word):
                    short = short[:-len(word)]
        if len(short) < MIN_PHRASE:
            out.pop(full, None)   # nothing but politeness
        out[short] = max(weight, out.get(short, 0))
    return {p: w for p, w in out.items() if len(p) >= MIN_PHRASE}


def exact_names(text, symbol=False):
    """Identifier-shaped tokens of the text as tuples of folded parts: ("git", "run") for `Git.run`, and
    single snake_case, camelCase or ALL_CAPS names. `api.py` is a file name unless the text is a symbol."""
    out = set()
    for token in _IDENT.findall(text):
        parts = tuple(p.lower() for p in re.split(r"\.|::|#", token))
        name = re.split(r"\.|::|#", token)[-1]
        if len(parts) > 1 or (len(name) >= 4 and ("_" in name.strip("_") or re.search(r"[a-z][A-Z]", name))):
            if symbol or len(parts) == 1 or not wl.FILE_EXT.search(token):
                out.add((parts, "_" in name.strip("_") or bool(re.search(r"[a-z][A-Z]", name))))
    return out


def _same_name(asked, known):
    """Whether two names agree on every part both give. Owners that conflict do not match, and a plain last
    part, such as `run`, needs an owner on both sides."""
    (a, shaped), (b, _) = asked, known
    size = min(len(a), len(b))
    return a[-size:] == b[-size:] and (size > 1 or shaped)


def _typed_names(text):
    """Qualified names whose owners are all types, such as `Cart.total`: `cart.total` may be any variable."""
    out = []
    for token in _IDENT.findall(text):
        parts = re.split(r"\.|::|#", token)
        if len(parts) > 1 and all(p[0].isupper() for p in parts[:-1]):
            out.append((tuple(p.lower() for p in parts), True))
    return out


class Bullet(object):
    __slots__ = ("page", "entry", "weights", "own", "names", "phrases", "page_phrases", "file", "text", "typed",
                 "score")

    def __init__(self, page, entry, page_terms, page_phrases):
        self.page, self.entry, self.score = page, entry, 0.0
        symbol = entry.symbol or ""
        self.weights = dict.fromkeys(page_terms, PAGE)
        own = {}
        for text, weight in ((posixpath.splitext(posixpath.basename(entry.path))[0], FILE),
                             (entry.words, ROLE), (symbol, SYMBOL)):
            for term in terms(text):
                own[term] = max(weight, own.get(term, 0))
        self.weights.update(own)
        self.own = frozenset(own)
        self.file = posixpath.basename(entry.path).lower()
        self.names = exact_names(symbol, symbol=True) | exact_names(entry.words)
        self.typed = _typed_names(symbol)
        self.phrases, self.page_phrases = foreign(entry.words), page_phrases
        self.text = (symbol + " " + entry.words).lower()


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


def _said(phrases, asked):
    """How well a phrase of the prompt answers to one of the bullet's: 2 when equal, less without the
    word that says what to do or when one is only part of the other, 0 for a fragment too short to tell anything."""
    best = 0.0
    for p, p_weight in phrases.items():
        for q, q_weight in asked.items():
            short, long = sorted((p, q), key=len)
            if p == q:
                best = max(best, 2.0 * min(p_weight, q_weight))
            elif len(short) >= MIN_INSIDE + (q == short) and short in long:   # part of a role says less than a whole one
                best = max(best, 1.0 + len(short) / len(long) / 2)
    return best


def search(bullets, prompt, limit, usable=None):
    """The best bullets for the prompt, best first; empty when nothing matches well enough.

    A bullet needs two matching words, one of them its own, or one exact identifier, or one phrase in
    a script without word spaces. One ordinary word is never enough: `close the issue` is not about
    `Response.close`. Each pointer and symbol is returned once. `usable` may reject a bullet, best first,
    before the cutoff is taken from the best one left."""
    wanted = terms(prompt)
    talk = [m[0].lower() for m in _WORKFLOW.finditer(prompt)]
    about_repo = wanted - terms(_WORKFLOW.sub(" ", prompt)) if talk else set()
    names = exact_names(prompt, symbol=True)
    typed = _typed_names(prompt)
    phrases = foreign(prompt)
    files = set(re.findall(r"[\w-]+\.[a-z]{1,5}\b", prompt.lower()))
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
        plain = not talk or any(t in b.text for t in talk)
        for term, options in forms.items():
            if not plain and term in about_repo:
                continue
            best = max(((b.weights[t] * w * math.log(1 + len(bullets) / vocabulary[t]), t)
                        for t, w in options.items() if t in b.weights), default=None)
            if best:
                score += best[0]
                matched += 1
                own += best[1] in b.own
        exact = sum(1 for n in names if any(_same_name(n, known) for known in b.names))
        if not exact and any(a[0][-1] == k[0][-1] for a in typed for k in b.typed):
            continue   # the prompt names the same member of another type
        said = _said(b.phrases, phrases)
        score = (score / unit + 1.5 * exact + said + PAGE * bool(_said(b.page_phrases, phrases))
                 + (1.0 if b.file in files else 0))
        if exact or said or (matched >= 2 and own and score >= MIN_SCORE):
            b.score = score
            found.append(b)
    found.sort(key=lambda b: -b.score)
    out, seen = [], set()
    for b in found:
        key = (b.entry.ref, posixpath.normpath(b.entry.path), b.entry.symbol)
        if out and b.score < KEEP * out[0].score:
            break
        if key in seen or (usable and not usable(b)):
            continue
        seen.add(key)
        out.append(b)
        if len(out) == limit:
            break
    return out
