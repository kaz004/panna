"""Finds the passages that answer a question, in Hindi, English or Hinglish."""
import json
import math
import re
import threading
import unicodedata
from collections import Counter, defaultdict

import numpy as np

from . import config, db
from .language import (DEGREES, HINDI, RELATED, STOP, _GROUP, _base, _hindi, _key_words, _letters, _plain, _say, _sound,
                       is_hinglish, spaced, variants, words)

EMBED = "Xenova/multilingual-e5-small"
RERANK = "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"
# Limits for a passage's score, set on 295 questions over eleven real and sample PDFs (97 had no answer in them).
FOUND = 0.5    # a match: 4 of the 97 reached this, and about 150 of the other 198 with the right line first
NEAR = -3.0    # from here to FOUND: no clear answer, but the right line is often among the nearest
WEAK = -8.0    # lower than this is not worth showing at all

_lock = threading.Lock()
_models: dict = {}
_vectors: dict[int, tuple] = {}
_TIMED = {"time", "day", "week", "month", "year"}
_PRICED = {"fee", "price", "money", "fare", "fine", "salary"}


def models():
    with _lock:
        if not _models:
            from fastembed import TextEmbedding
            from fastembed.common.model_description import ModelSource, PoolingType
            from fastembed.rerank.cross_encoder import TextCrossEncoder
            TextEmbedding.add_custom_model(model="panna-embed", pooling=PoolingType.MEAN, normalization=True, sources=ModelSource(hf=EMBED), dim=384, model_file="onnx/model_quantized.onnx")
            TextCrossEncoder.add_custom_model(model="panna-judge", model_file="onnx/model_quint8_avx2.onnx", sources=ModelSource(hf=RERANK))

            def load(cls, name):
                try:  # use the saved copy first, so the app also starts without internet
                    return cls(name, cache_dir=str(config.MODEL_DIR), threads=4, local_files_only=True)
                except Exception:
                    return cls(name, cache_dir=str(config.MODEL_DIR), threads=4)
            _models["embed"] = load(TextEmbedding, "panna-embed")
            _models["judge"] = load(TextCrossEncoder, "panna-judge")
    return _models


def embed(texts: list[str], kind: str = "passage") -> np.ndarray:
    return np.array(list(models()["embed"].embed([f"{kind}: {t}" for t in texts], batch_size=8)), dtype=np.float32)


def judge(pairs: list[tuple[str, str]]) -> list[float]:
    return [float(s) for s in models()["judge"].rerank_pairs(pairs, batch_size=16)] if pairs else []


class _Vocabulary:
    """The words in a user's PDFs. It lets a question use the PDFs' own words and spellings."""

    def __init__(self, texts: list[str]):
        self.count = Counter(_plain(w) for t in texts for w in words(t))
        self.same: dict[tuple, str] = {}  # how a word sounds -> the most common word that sounds so
        self.forms: dict[str, list[str]] = defaultdict(list)  # कमरा -> कमरों
        for w, _ in self.count.most_common():
            if len(w) > 2 and not w[0].isdigit():
                for key in (_say, _sound):
                    self.same.setdefault((_hindi(w), key, key(w)), w)
                if (base := _base(w)) != w:
                    self.forms[base].append(w)

    def twin(self, word: str, typed: bool) -> str:
        """The word in the other script that sounds the same: warden gives वार्डन. Short words count only in typed Hindi."""
        for key, least in ((_say, 2 if typed else 4), (_sound, 3)):
            if len(key(word)) >= least and (found := self.same.get((not _hindi(word), key, key(word)))):
                return found
        return ""

    def reword(self, text: str, hindi: bool, typed: bool) -> str:
        """The question in the PDFs' own words: गाड़ी becomes वाहन when only that is in there."""
        def swap(m: re.Match) -> str:
            word = _plain(m[0].lower())
            if word in STOP or word[0].isdigit() or _hindi(word) == hindi and word in self.count:
                return m[0]
            known = sorted(w for w in map(_plain, _GROUP.get(_base(word), ())) if _hindi(w) == hindi and w in self.count)
            return max(known, key=self.count.get) if known else _hindi(word) != hindi and self.twin(word, typed) or m[0]
        return re.sub(r"[^\W_][\w\u0900-\u0963\u0966-\u097f]*", swap, text)

    def terms(self, group: set[str]) -> list[str]:
        """What to look up in the word search for a key word: its spellings, its forms in these PDFs, and "ए सी" for ए.सी."""
        return sorted({t for w in group for t in (w, spaced(w), *self.forms.get(_plain(w), ())) if t})


def _matrix(user_id: int):
    """The user's passages: ids, PDFs, whether the text is Hindi, vectors, and all their words. Rebuilt when the list of ready PDFs changes."""
    ready = tuple(r["id"] for r in db.all("SELECT id FROM docs WHERE user_id=? AND status='ready' ORDER BY id", user_id))
    cached = _vectors.get(user_id)
    if not cached or cached[0] != ready:
        rows = db.all("SELECT c.id, c.doc_id, c.text, c.vec FROM chunks c JOIN docs d ON d.id=c.doc_id WHERE c.user_id=? AND d.status='ready' ORDER BY c.id", user_id)
        vecs = np.frombuffer(b"".join(r["vec"] for r in rows), dtype=np.float16).reshape(-1, 384).astype(np.float32) if rows else np.zeros((0, 384), np.float32)
        cached = (ready, np.array([r["id"] for r in rows], dtype=np.int64), np.array([r["doc_id"] for r in rows]), np.array([bool(HINDI.search(r["text"])) for r in rows], dtype=bool), vecs, _Vocabulary([r["text"] for r in rows]))
        while len(_vectors) >= 10:  # keep only recent users in memory
            _vectors.pop(next(iter(_vectors)), None)
        _vectors[user_id] = cached
    return cached[1:]


class _Group:
    """One key word with its other spellings and languages, ready for quick checks."""

    def __init__(self, group: set[str]):
        group = {_plain(g) for g in group}
        self.words = group
        self.hindi = [g for g in group if len(g) > 3 and _hindi(g)]
        self.sounds = _sounds(group)
        self.starts = tuple(g[:max(5, len(g) - 2)] for g in group if len(g) > 4)  # fee and fees, admit and admission


def _sounds(group: set[str]) -> tuple[set[str], set[str]]:
    """How the longer words sound: those in English letters, then those in Hindi letters."""
    return tuple({x for g in group if len(g) > 3 and _hindi(g) == hindi and len(x := _sound(g)) > 2} for hindi in (False, True))


_MONEY = re.compile(r"(₹|\brs\b\.?|रु\.?|रुपये)\s*\d|\d\s*(/-|rupees|रुपये|रु)", re.I)


_SPAN = re.compile(r"\d[\s-]*(?:working\s+)?(?:seconds?|minutes?|hours?|hrs?|days?|weeks?|months?|years?|मिनट|घंट|दिन|सप्ताह|हफ्त|माह|महीन|वर्ष|साल)", re.I)
# What a "how much" or "how many" question needs in the lines: a number, or a word that stands for one.
_AMOUNT = re.compile(r"\d|\b(?:one|two|three|four|five|six|seven|eight|nine|ten|twelve|fifteen|twenty|thirty|hundred|thousand|half|once|twice|single|free|nil|none|no|not)\b"
                     r"|(?<!\S)(?:एक|दो|तीन|चार|पांच|पाँच|छह|छः|सात|आठ|नौ|दस|बीस|मुफ्त|निःशुल्क|निशुल्क|नहीं)(?!\S)", re.I)
_PHONE = re.compile(r"\d(?:[\s-]?\d){5,}")
_NOT_AMOUNT = re.compile(r"\b(?:19|20)\d\d(?:\s*[-–/]\s*\d{2,4})?\b|\d{6,}")  # a year or a phone number does not say how many
_OFTEN = re.compile(r"\b(?:daily|weekly|monthly|yearly|annual\w*|every|each|per|once|twice|times?|never|no|not)\b|साप्ताहिक|दैनिक|प्रतिदिन|रोज|मासिक|वार्षिक|प्रति |प्रत्येक|हर |बार|नहीं", re.I)
_WHEN = re.compile(r"\d|\b(?:day|week|month|year|semester|session|morning|evening|night|noon|before|after|until|till|end|start|begin|\w+day)s?\b"
                   r"|दिन|सप्ताह|माह|महीन|वर्ष|साल|सुबह|प्रातः|शाम|सायं|रात|दोपहर|पहले|बाद|तक|सत्र|सेमेस्टर|अंत|शुरू|प्रारंभ|वार", re.I)
_WHERE = re.compile(r"\b(?:at|near|opposite|behind|outside|inside|located|situated|office|counter|desk|room|floor|building|block|gate|bank|portal|website|online|branch|address|road|street|campus|hall|cent(?:re|er)|shop|store)\b|www|http|@"
                    r"|कार्यालय|काउंटर|कक्ष|कमर|मंजिल|तल|भवन|ब्लॉक|गेट|द्वार|बैंक|पोर्टल|वेबसाइट|ऑनलाइन|शाखा|पता|पते|सड़क|मार्ग|रोड|परिसर|हॉल|केंद्र|केन्द्र|दुकान|पास|नजदीक|निकट|बाहर|अंदर|भीतर|स्थित|सामने|पीछे", re.I)
# What the answer must hold, by what is asked, and how much a passage loses when it does not.
_WANTS = [(re.compile(r"\b(?:phone|mobile|contact|helpline|whatsapp|toll.?free|customer care|support)\s+(?:ka\s+)?(?:number|nambar|no)\b|(?:फोन|मोबाइल|संपर्क|हेल्पलाइन|कस्टमर केयर)\s+(?:का\s+)?(?:नंबर|नम्बर)"), _PHONE, 6),
          (re.compile(r"\bhow often\b|\bhow many times\b|\bk[ie]tni\s+(baar|bar)\b|कितनी\s+बार"), _OFTEN, 2),
          (re.compile(r"\bhow (much|many)\b|\bk[ie]tn[aie]\b|कितन"), _AMOUNT, 2),
          (re.compile(r"\bwhen\b|\bhow long\b|\bwhat time\b|\bkab\b|\bkb\b|(?<!\S)कब(?!\S)"), _WHEN, 2),
          (re.compile(r"\bwhere\b|\bkahaa?n?\b|\bkha\b|(?<!\S)कहा[ँं](?!\S)"), _WHERE, 2)]


class _Text:
    """A piece of a page, ready for word checks."""

    def __init__(self, text: str):
        self.text = text
        self.span = bool(_SPAN.search(text))
        self.words = {form for w in words(text) for form in (_plain(w), _base(w))}  # कमरों counts as कमरा too
        self.words |= {_plain(a + b) for a, b in re.findall(r"(\w+)-([\w\u0900-\u097f]+)", text.lower())}  # and e-mail as email
        self.long = [w for w in self.words if len(w) > 4]
        self.sounds = _sounds(self.words)
        self.joined = re.sub(r"[^\u0900-\u093b\u093d-\u097f]+", "", unicodedata.normalize("NFC", text))  # some PDFs have stray spaces inside Hindi words
        self.money = bool(_MONEY.search(text))

    def has(self, group: _Group) -> bool:
        return (not group.words.isdisjoint(self.words) or any(g in self.joined for g in group.hindi)
                or not group.sounds[1].isdisjoint(self.sounds[0]) or not group.sounds[0].isdisjoint(self.sounds[1])  # the same name in the other script
                or bool(group.starts) and any(w.startswith(group.starts) for w in self.long))


_DEGREES = {w for d in DEGREES for w in _GROUP[d]}


def _wanted(question: str) -> tuple:
    return next(((wanted, loss) for asked, wanted, loss in _WANTS if asked.search(question.lower())), (None, 0))


class _Question:
    """What to look for: the key words of each wording, and names that must match (B.Com, MBA, 2019)."""

    def __init__(self, user_id: int, wordings: list[str], total: int):
        ready: dict[frozenset, tuple] = {}
        self.keys = []
        for q in dict.fromkeys(wordings):
            for g in (groups := _key_words(q)):
                if frozenset(g) not in ready:
                    ready[frozenset(g)] = (_Group(g), self._weight(user_id, g, total), _Group(self._related(g)))
            self.keys.append([ready[frozenset(g)] for g in groups])
        first = wordings[0]
        names = {words(n)[0] for n in re.findall(r"\b(?:[A-Z]\.?){2,6}(?![a-z])|\b\d{3,4}\b", first) if words(n)} if not first.isupper() else set()
        names |= {w for q in wordings for w in words(q) if w in DEGREES or not DEGREES.isdisjoint(_GROUP.get(w, ()))}
        self.names = {w for n in names for w in _GROUP.get(n, {n, _letters(n)} - {""})}
        self.degree = bool(self.names & _DEGREES)
        self.wants, self.loss = _wanted(first)
        self.missing = -1.0 if self.names and self._count(user_id, self.names) else -4.0

    @staticmethod
    def _related(group: set[str]) -> set[str]:
        return set().union(*(_GROUP[b] for pair in RELATED for a, b in (pair, pair[::-1]) if a in group))

    @staticmethod
    def _count(user_id: int, group: set[str]) -> int:
        match = " OR ".join(f'"{t}"' for t in _matrix(user_id)[-1].terms(group))
        return db.one("SELECT COUNT(*) n FROM words JOIN chunks c ON c.id=words.rowid WHERE words MATCH ? AND c.user_id=?", match, user_id)["n"]

    def _weight(self, user_id: int, group: set[str], total: int) -> float:
        """A word on most pages, like "college", says little about where the answer is."""
        n = self._count(user_id, group)
        return min(1.0, math.log(1 + total / n) / math.log(11)) if n else 1.0

    def evidence(self, line: _Text, passage: _Text) -> float:
        """From +5, when all key words are in the line itself, down to -3 for none. The rest of the passage
        counts for a bit more than half, because headings often name the topic."""
        best, phone = -3.0, self.wants is _PHONE and _PHONE.search(line.text)
        for keys in self.keys:
            if keys:
                got = sum(w * (1 if line.has(g) or phone and "phone" in g.words else 0.8 if line.has(o) else 0.6 if passage.has(g) or (line.money and g.words & _PRICED) or (line.span and g.words & _TIMED) else 0) for g, w, o in keys)
                share = got / sum(w for _, w, _ in keys)
                best = max(best, 5.0 if share > 0.99 else 6 * share - 3)
        if self.wants and not self.wants.search(_NOT_AMOUNT.sub(" ", line.text) if self.wants is _AMOUNT else line.text):
            best -= self.loss
        if self.names and not self.names & line.words:  # a line about B.A. must not answer a question about B.Sc.
            best += -5 if self.degree and line.words & _DEGREES else self.missing
        return best


def _page_number(line: dict) -> bool:
    """A number alone at the very top or bottom of a page. It must not pass for an amount."""
    return bool(line["b"]) and (line["b"][0][3] < 0.1 or line["b"][0][1] > 0.9) and bool(re.fullmatch(r"\W*(?:page|पृष्ठ)?\s*\d{1,4}(?:\s*(?:of|/)\s*\d{1,4})?\W*", line["t"], re.I))


def _table_rows(lines: list[dict]) -> list[list[int]]:
    """Short lines that stand side by side on the page but are stored apart, like "Warden" and a phone number in a table."""
    place = [[f(b[k] for b in l["b"]) for k, f in enumerate((min, min, max, max))] if l["b"] and len(l["t"]) < 60 else None for l in lines]
    rows = []
    for a in place:
        row = [i for i, b in enumerate(place) if a and b and min(a[3], b[3]) - max(a[1], b[1]) > 0.6 * min(a[3] - a[1], b[3] - b[1])]
        if len(row) > 1 and row not in rows:
            rows.append(row)
    return [sorted(row, key=lambda i: place[i][0]) for row in rows if row != [row[0], row[0] + 1]]


def _is_links(text: str) -> bool:
    """Page headers and footers are often little more than web addresses."""
    return sum(map(len, re.findall(r"https?://\S+", text))) > 0.4 * len(text)


def _candidates(user_id: int, queries: list[str], doc_ids: list[str] | None) -> tuple[list, int]:
    """The 20 most promising passages from meaning search and word search, best first, and how many there were in all."""
    ids, docs, hindi, vecs, vocabulary = _matrix(user_id)
    if doc_ids:
        keep = np.isin(docs, doc_ids)
        ids, hindi, vecs = ids[keep], hindi[keep], vecs[keep]
    if not len(ids):
        return [], 0
    where = {int(id): i for i, id in enumerate(ids)}
    rank, votes = np.zeros(len(ids)), np.zeros(len(ids))
    wordings = list(dict.fromkeys(queries))
    for q, vec in zip(wordings, embed(wordings, "query")):
        # a translation only has a say about passages in its own language
        mine = np.arange(len(ids)) if q == queries[0] else np.flatnonzero(hindi == (q == queries[2]))
        votes[mine] += 1
        for place, i in enumerate(mine[np.argsort(-(vecs[mine] @ vec))[:20]]):
            rank[i] += 1 / (30 + place)
    terms = list(dict.fromkeys(w for q in wordings for group in _key_words(q) for w in vocabulary.terms(group)))[:90]
    if terms:
        match = " OR ".join(f'"{t}"' for t in terms)
        rows = db.all("SELECT words.rowid AS id FROM words JOIN chunks c ON c.id=words.rowid WHERE words MATCH ? AND c.user_id=? ORDER BY bm25(words) LIMIT 60", match, user_id)
        for place, i in enumerate([where[r["id"]] for r in rows if r["id"] in where][:20]):
            rank[i] += votes[i] / (30 + place)
        if _wanted(queries[0])[0] is _PHONE:  # whose number: passages that name them and hold a phone number come first
            whose = " OR ".join(f'"{t}"' for q in wordings for g in _key_words(q) if "phone" not in g for t in vocabulary.terms(g))
            rows = db.all("SELECT words.rowid AS id, c.text FROM words JOIN chunks c ON c.id=words.rowid WHERE words MATCH ? AND c.user_id=? ORDER BY bm25(words) LIMIT 400", whose, user_id) if whose else []
            for place, i in enumerate([where[r["id"]] for r in rows if r["id"] in where and _PHONE.search(r["text"])][:8]):
                rank[i] += 3 / (30 + place)
    best = [int(ids[i]) for i in np.argsort(-rank, kind="stable")[:20] if rank[i]]
    rows = db.all(f"SELECT c.id, c.doc_id, c.page, c.text, c.lines, d.name FROM chunks c JOIN docs d ON d.id=c.doc_id WHERE c.id IN ({','.join('?' * len(best))})", *best)
    return sorted(rows, key=lambda r: best.index(r["id"])), len(ids)


def _wordings(queries: list[str], text: str) -> list[str]:
    """The question as typed, plus its wording in the language of the text. For Hindi text, typed Hindi is
    left out: the models know real Hindi better. For English text it helps, since it often has English words."""
    hindi = bool(HINDI.search(text))
    return [queries[2]] if hindi and is_hinglish(queries[0]) else list(dict.fromkeys([queries[0], queries[2 if hindi else 1]]))


def find(user_id: int, queries: list[str], doc_ids: list[str] | None = None, top: int = 8) -> list[dict]:
    """The best passages for a question. The judge model scores small groups of lines,
    so each result carries a 'score' and the lines to highlight ('quote', 'boxes')."""
    vocabulary, typed = _matrix(user_id)[-1], is_hinglish(queries[0])
    queries = [queries[0], vocabulary.reword(queries[1], False, typed), vocabulary.reword(queries[2], True, typed)]
    rows, total = _candidates(user_id, queries, doc_ids)
    if not rows:
        return []
    asked = _Question(user_id, queries, total)
    lines = [[l for l in ls if not _page_number(l)] or ls for ls in (json.loads(r["lines"]) for r in rows)]
    whole = [_Text(f"{r['name']} {r['text']}") for r in rows]
    # Every pair of neighbouring lines, and every table row (numbered -1, -2, ...), with how well its words fit the question.
    groups = {(i, a): [a, a + 1][:len(ls)] for i, ls in enumerate(lines) for a in range(max(len(ls) - 1, 1))}
    groups |= {(i, -n): row for i, ls in enumerate(lines) for n, row in enumerate(_table_rows(ls), 1)}
    texts = {p: " ".join(lines[p[0]][k]["t"] for k in group) for p, group in groups.items()}
    fit = {p: asked.evidence(_Text(t), whole[p[0]]) - 1.5 * _is_links(t) for p, t in texts.items()}
    span: dict[tuple, float] = {}

    def look(places: list[tuple]) -> None:
        pairs = [(p, (q, texts[p])) for p in dict.fromkeys(places) if p in texts and p not in span for q in _wordings(queries, texts[p])]
        pairs.sort(key=lambda x: len(x[1][1]))  # similar lengths together: much faster
        for (p, _), s in zip(pairs, judge([pair for _, pair in pairs])):
            span[p] = max(span.get(p, -99.0), s + fit[p])

    # The judge model is the slow part, so it reads every second pair in the 8 best passages, the
    # best-fitting pairs anywhere, and then the neighbours of the leaders.
    look([p for p in texts if p[0] < 8 and p[1] >= 0 and p[1] % 2 == 0] + sorted(fit, key=lambda p: -fit[p])[:32])
    look([(i, a + d) for i, a in sorted(span, key=lambda p: -span[p])[:6] for d in (-1, 1) if a >= 0 and a + d >= 0])
    top_span: dict[int, tuple] = {}
    for (i, a), s in span.items():
        if i not in top_span or s > top_span[i][0]:
            top_span[i] = (s, lines[i], groups[i, a])
    ranked = sorted(top_span.items(), key=lambda x: -x[1][0])
    out: list[dict] = []
    for i, (s, all_lines, group) in ranked:
        if group[-1] + 1 < len(all_lines) and all_lines[group[-1]]["t"].rstrip().endswith(":"):
            group = [*group, group[-1] + 1]  # "Started by:" is followed by the name
        r, chosen = rows[i], [all_lines[k] for k in group]
        if any(o["doc"] == r["doc_id"] and o["page"] == r["page"] and any(l in o["chosen"] for l in chosen) for o in out):
            continue  # neighbouring passages share lines: the better one is already in
        out.append({"doc": r["doc_id"], "name": r["name"], "page": r["page"], "text": r["text"], "score": s, "lines": all_lines})
        _mark(out[-1], chosen)
    return out[:top]


def _mark(passage: dict, chosen: list[dict]) -> None:
    passage.update(chosen=chosen, quote=" ".join(l["t"] for l in chosen), boxes=[box for l in chosen for box in l["b"]])


def numbers(text: str) -> set[str]:
    text = text.translate(str.maketrans("०१२३४५६७८९", "0123456789"))
    return {n.replace(",", "").rstrip(".") for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text)}


def back_up(passage: dict, claim: str) -> None:
    """Move the highlight to the lines that best support a sentence of the written answer."""
    wanted, keys, lines = numbers(claim), [_Group(g) for g in _key_words(claim)], passage["lines"]

    def points(a: int) -> float:
        text = " ".join(l["t"] for l in lines[a:a + 2])
        found = _Text(text)
        return 2 * len(wanted & numbers(text)) + sum(found.has(k) for k in keys) + 0.5 * (lines[a] is passage["chosen"][0])

    best = max(range(max(len(lines) - 1, 1)), key=points)
    _mark(passage, lines[best:best + 2])
