"""Reads PDFs. Runs in a separate worker process, so a broken file cannot take the server down."""
import ctypes
import functools
import io
import re
import subprocess
import unicodedata

import pypdfium2 as pdfium
import pypdfium2.raw as raw

GRID = 10000  # page coordinates are stored as 0..1, measured on this grid
# Pre-Unicode Hindi fonts: the PDF looks right but its text is English letters.
OLD_FONTS = re.compile(r"kruti|devlys|chanakya|shusha|walkman|shivaji|aps-?dv|dv-?tt|4c ?gandhi|bhaskar|agra ?thin|krishna", re.I)


class BadPdf(Exception):
    """The message is shown to the user."""


def _open(path: str) -> pdfium.PdfDocument:
    try:
        return pdfium.PdfDocument(path)
    except pdfium.PdfiumError as e:
        if "password" in str(e).lower():
            raise BadPdf("This PDF has a password. Remove the password and upload it again.") from None
        raise BadPdf("This file could not be read as a PDF. It may be damaged.") from None


def clean(text: str) -> str:
    text = unicodedata.normalize("NFC", text.replace("\u00ad", ""))
    text = "".join(c for c in text if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cs", "Co"))
    return re.sub(r"[ \t\u00a0]+", " ", text).strip()


# ---- Hindi from "Microsoft Print to PDF" ----
# Such PDFs store a joined letter as its number in the font (361, which reads as ũ, for त्र), and letters in the order
# they are drawn. The font inside the PDF says which letters it joins, so the text can be put right without guessing.
REPH = "\ue000"  # the small र् above a letter, until it is moved to its place
HINDI = f"[{REPH}\u0900-\u097f]"
_LETTER = "[\u0915-\u0939\u0958-\u095f\u0978-\u097f]\u093c?"
_CLUSTER = f"(?:{_LETTER}\u094d)*{_LETTER}"
_SIGNS = "[\u0900-\u0903\u093a\u093b\u093e-\u094c\u094e\u094f\u0955-\u0957\u0962\u0963]*"


@functools.lru_cache(maxsize=8)
def _font(data: bytes) -> tuple[dict[int, str], dict[int, float], set[int]]:
    """By number: the letters that each joined letter of a font stands for, and the width of every letter. Then the letters it has."""
    from fontTools.ttLib import TTFont  # slow to load, and only these PDFs need it

    font = TTFont(io.BytesIO(data), lazy=True)
    plain: dict[str, str] = {}
    codes = font.getBestCmap() or {}
    for code, glyph in codes.items():
        plain.setdefault(glyph, chr(code))
    # The font in a PDF lists only letters that are used on their own. Fill the gaps: ञ lies right between झ and ट.
    known = [(c, font.getGlyphID(codes[c])) for c in sorted(codes) if 0x904 <= c <= 0x94D]
    for (a, first), (b, last) in zip(known, known[1:]):
        if last - first == b - a:
            for c in range(a + 1, b):
                plain.setdefault(font.getGlyphName(first + c - a), chr(c))
    rules = font["GSUB"].table
    rephs = {i for f in rules.FeatureList.FeatureRecord if f.FeatureTag == "rphf" for i in f.Feature.LookupListIndex}
    made: dict[str, list] = {}
    done: dict[str, str] = {}
    for i, lookup in enumerate(rules.LookupList.Lookup):
        for table in lookup.SubTable:
            table = table.ExtSubTable if table.LookupType == 7 else table
            if table.LookupType == 4:  # several letters become one
                for first, joins in table.ligatures.items():
                    for j in joins:
                        made.setdefault(j.LigGlyph, []).append([first, *j.Component])
                        if i in rephs:
                            done[j.LigGlyph] = REPH
            elif table.LookupType == 1:  # another shape of the same letter
                for one, other in table.mapping.items():
                    made.setdefault(other, []).append([one])
    done.update(plain)

    def letters(glyph: str) -> str:
        if glyph not in done:
            done[glyph] = ""  # stops circles
            for parts in made.get(glyph, []):
                found = [letters(p) for p in parts]
                if all(found) and len(text := "".join(found)) <= 12:
                    done[glyph] = text
                    break
        return done[glyph]

    joined = {n: letters(g) for n, g in enumerate(font.getGlyphOrder()) if g in made and g not in plain and letters(g)}
    size = font["head"].unitsPerEm
    glyphs = {**{n: font.getGlyphName(n) for n in joined}, **codes}
    return joined, {n: font["hmtx"][g][0] / size for n, g in glyphs.items()}, set(codes)


def _font_of(tp, i: int, seen: dict) -> tuple[dict[int, str], dict[int, float], set[int]]:
    """The font that letter i is written in."""
    font = raw.FPDFTextObj_GetFont(raw.FPDFText_GetTextObject(tp, i))
    key = ctypes.cast(font, ctypes.c_void_p).value
    if key not in seen:
        seen[key] = {}, {}, set()
        size = ctypes.c_size_t()
        if key and raw.FPDFFont_GetFontData(font, None, 0, size) and size.value:
            data = (ctypes.c_uint8 * size.value)()
            raw.FPDFFont_GetFontData(font, data, size.value, size)
            try:
                seen[key] = _font(bytes(data))
            except Exception:  # an unusual or damaged font: the page is reported as not readable
                pass
    return seen[key]


def _odd(code: int) -> bool:
    """Neither Hindi nor plain English: in a damaged PDF this can be the number of a joined letter."""
    return 0xA1 <= code < 0x2000 and code != 0xAD and not 0x900 <= code <= 0x97F


def _restore(tp, chars: list[int], text: list[str]) -> bool:
    """Turns the numbers of joined letters in `text` back into letters. False when this page has none."""
    hindi = [0x900 <= c <= 0x97F for c in chars] + [False]
    odd = [i for i, c in enumerate(chars) if _odd(c)]
    if not any(chars[i] >= 0x100 and (hindi[i - 1] or hindi[i + 1]) for i in odd):
        return False
    fonts: dict = {}
    for i in odd:
        if chars[i] >= 0x100 or hindi[i - 1] or hindi[i + 1]:  # é or ½ on its own is just that
            letters, _, own = _font_of(tp, i, fonts)
            found = letters.get(chars[i], "")
            if re.search(HINDI, found) and not (chars[i] > 0x97F and chars[i] in own):  # a real Bengali letter stays
                text[i] = found
    # These PDFs often leave out the spaces, so compare where each letter starts with where the one before it ended.
    x, y, m, pen = ctypes.c_double(), ctypes.c_double(), raw.FS_MATRIX(), None
    for i, c in enumerate(chars):
        made_up = raw.FPDFText_IsGenerated(tp, i) == 1
        if c in (10, 13):
            pen = None
        if c in (10, 13) or made_up:
            continue
        raw.FPDFText_GetCharOrigin(tp, i, x, y)
        raw.FPDFText_GetMatrix(tp, i, m)
        size, wide = raw.FPDFText_GetFontSize(tp, i) * abs(m.a), _font_of(tp, i, fonts)[1].get(c)
        if pen is not None and size and i and re.search(HINDI, text[i]):
            apart = (x.value - pen) / size > 0.15
            if chars[i - 1] != 32 and apart:
                text[i] = " " + text[i]
            elif chars[i - 1] == 32 and raw.FPDFText_IsGenerated(tp, i - 1) == 1 and not apart:
                text[i - 1] = ""
        if wide is None or not size:
            pen = None
        elif wide > 0.02 or pen is None:  # signs above and below a letter take no room
            pen = x.value + wide * size
    return True


def _as_drawn(text: str) -> bool:
    """True when ि stands where it is drawn, before its letter. In healthy text it always follows a letter."""
    signs = re.findall("(.?)\u093f", text, re.S)
    return sum(not re.fullmatch("[\u0915-\u0939\u093c\u0958-\u095f\u0978-\u097f]", before) for before in signs) > 0.15 * len(signs)


def _in_order(text: str, drawn: bool) -> str:
    """From the order in which letters are drawn to the order in which they are written."""
    if drawn:
        text = re.sub(f"\u093f({REPH}?\u0902?)({_CLUSTER})", lambda m: m[2] + "\u093f" + m[1], text)
    text = re.sub(f"({_CLUSTER}{_SIGNS}) ?{REPH}", lambda m: "\u0930\u094d" + m[1], text)  # the small र् is drawn after its letter
    text = re.sub(" +(?=[\u0900-\u0903\u093a-\u094d])", "", text)  # no word begins with one of these signs
    return text.replace(REPH, "\u0930\u094d")


def _lines(page, tp) -> tuple[list[dict], float]:
    """Text lines with their boxes: {'t': text, 'b': [[left, top, right, bottom], ...]}, and the share of broken letters."""
    n = max(raw.FPDFText_CountChars(tp), 0)
    chars = [raw.FPDFText_GetUnicode(tp, i) for i in range(n)]
    text = [chr(c) if 0 < c < 0x110000 else "" for c in chars]
    restored = _restore(tp, chars, text)
    hindi = [bool(re.search(HINDI, t)) for t in text]
    # Hindi PDFs often have small gaps inside words, which PDFium turns into made-up spaces.
    edge = [ctypes.c_double() for _ in range(4)]

    def side(i, which):
        raw.FPDFText_GetCharBox(tp, i, *edge)
        return edge[which].value

    for i in range(1, 0 if restored else n - 1):
        if chars[i] == 32 and hindi[i - 1] and hindi[i + 1] and raw.FPDFText_IsGenerated(tp, i) == 1:
            gap = side(i + 1, 0) - side(i - 1, 1)
            if 0 <= gap < 0.1 * raw.FPDFText_GetFontSize(tp, i - 1):
                text[i] = ""
    drawn = restored or _as_drawn("".join(text))
    out, start = [], 0
    x, y = ctypes.c_int(), ctypes.c_int()

    def at(px, py):
        raw.FPDF_PageToDevice(page, 0, 0, GRID, GRID, 0, px, py, x, y)
        return x.value / GRID, y.value / GRID

    def flush(end):
        line = clean(_in_order("".join(text[start:end]).replace("\u00ad", ""), drawn))
        if not line:
            return
        boxes = []
        for i in range(max(raw.FPDFText_CountRects(tp, start, end - start), 0)):
            l, t, r, b = (ctypes.c_double() for _ in range(4))
            if raw.FPDFText_GetRect(tp, i, l, t, r, b):
                (x0, y0), (x1, y1) = at(l.value, t.value), at(r.value, b.value)
                box = [round(min(x0, x1), 4), round(min(y0, y1), 4), round(max(x0, x1), 4), round(max(y0, y1), 4)]
                if box[2] > box[0] and box[3] > box[1]:
                    boxes.append(box)
        out.append({"t": line, "b": _merge(boxes)})

    for i, c in enumerate(chars):
        if c in (10, 13):
            if i > start:
                flush(i)
            start = i + 1
    if n > start:
        flush(n)
    solid = [c for c in chars if c not in (9, 10, 13, 32, 0xA0, 0xAD, 2)]
    broken = sum(c < 32 or c >= 0xFFFD or 0x7F <= c < 0xA0 or 0xD800 <= c < 0xF900 for c in solid)
    broken += sum(c >= 0x100 and _odd(c) and text[i] == chr(c) and any(hindi[max(i - 1, 0):i + 2]) for i, c in enumerate(chars))  # joined letters that stayed a number
    return out, broken / max(len(solid), 1)


def _merge(boxes: list) -> list:
    """Join boxes that sit on the same line, so a highlight is one bar instead of many bits."""
    done = []
    for b in sorted(boxes, key=lambda b: (round((b[1] + b[3]) / 2, 2), b[0])):
        for d in done:
            overlap = min(d[3], b[3]) - max(d[1], b[1])
            if overlap > 0.4 * min(d[3] - d[1], b[3] - b[1]) and b[0] - d[2] < 0.06:
                d[:] = [min(d[0], b[0]), min(d[1], b[1]), max(d[2], b[2]), max(d[3], b[3])]
                break
        else:
            done.append(list(b))
    # The marks above and below a Hindi letter come as small boxes of their own: make them part of their line.
    for mark in sorted(done, key=lambda b: b[3] - b[1]):
        for d in done:
            if (mark[3] - mark[1] < 0.6 * (d[3] - d[1]) and mark[0] > d[0] - 0.005 and mark[2] < d[2] + 0.005
                    and mark[1] < d[3] + 0.004 and mark[3] > d[1] - 0.004):
                d[:] = [min(d[0], mark[0]), min(d[1], mark[1]), max(d[2], mark[2]), max(d[3], mark[3])]
                done.remove(mark)
                break
    # Boxes that grew until they touch would show as a darker patch: join them too.
    line: list = []
    for b in sorted(done):
        for d in line:
            if min(d[3], b[3]) - max(d[1], b[1]) > 0.4 * min(d[3] - d[1], b[3] - b[1]) and b[0] <= d[2]:
                d[:] = [d[0], min(d[1], b[1]), max(d[2], b[2]), max(d[3], b[3])]
                break
        else:
            line.append(b)
    return sorted(line, key=lambda b: (b[1], b[0]))


def _old_font(tp) -> bool:
    n, hits, seen = max(raw.FPDFText_CountChars(tp), 0), 0, 0
    buf, flags = ctypes.create_string_buffer(256), ctypes.c_int()
    for i in range(0, n, max(n // 40, 1)):
        size = raw.FPDFText_GetFontInfo(tp, i, buf, 256, flags)
        if size:
            seen += 1
            hits += bool(OLD_FONTS.search(buf.raw[: min(size, 256)].decode("utf-8", "ignore")))
    return seen > 0 and hits / seen > 0.3


def _ocr(page, tesseract: str) -> list[dict]:
    img = page.render(scale=200 / 72).to_pil().convert("L")
    data = io.BytesIO()
    img.save(data, "PNG")
    for langs in ("hin+eng", "eng"):
        run = subprocess.run([tesseract, "stdin", "stdout", "-l", langs, "tsv"], input=data.getvalue(), capture_output=True, timeout=60)
        if run.returncode == 0:
            break
    else:
        return []
    rows: dict = {}
    for row in run.stdout.decode("utf-8", "ignore").splitlines()[1:]:
        f = row.split("\t")
        if len(f) == 12 and f[11].strip() and float(f[10]) > 35:
            rows.setdefault(tuple(f[1:5]), []).append((f[11], *map(int, f[6:10])))
    out = []
    for words in rows.values():
        l, t = min(w[1] for w in words), min(w[2] for w in words)
        r, b = max(w[1] + w[3] for w in words), max(w[2] + w[4] for w in words)
        out.append({"t": clean(" ".join(w[0] for w in words)), "b": [[l / img.width, t / img.height, r / img.width, b / img.height]]})
    return [o for o in out if o["t"]]


def inspect(path: str, max_pages: int) -> int:
    with _open(path) as pdf:
        n = len(pdf)
    if not n:
        raise BadPdf("This PDF has no pages.")
    if n > max_pages:
        raise BadPdf(f"This PDF has {n} pages. The limit is {max_pages}.")
    return n


def read_page(path: str, index: int, tesseract: str = "") -> dict:
    """flag: '' readable, 'scan' picture only, 'font' old Hindi font, 'blank', 'ocr' read by OCR."""
    with _open(path) as pdf:
        page = pdf[index]
        textpage = page.get_textpage()
        lines, broken = _lines(page.raw, textpage.raw)
        text = "".join(l["t"] for l in lines)
        flag = ""
        if len(text) < 20:
            has_picture = any(o.type in (raw.FPDF_PAGEOBJ_IMAGE, raw.FPDF_PAGEOBJ_PATH) for o in page.get_objects(max_depth=3))
            flag = "scan" if has_picture else ("" if text else "blank")
        elif _old_font(textpage.raw) or broken > 0.03:
            flag = "font"
        if flag in ("scan", "font"):
            lines = _ocr(page, tesseract) if tesseract else []
            flag = "ocr" if lines else flag
        return {"flag": flag, "lines": lines}


def render(path: str, index: int, width: int) -> bytes:
    with _open(path) as pdf:
        page = pdf[index]
        w, h = page.get_size()
        scale = min(width / max(w, 1), 4, 4000 / max(h, 1))
        out = io.BytesIO()
        page.render(scale=scale).to_pil().convert("RGB").save(out, "WEBP", quality=82, method=1)
        return out.getvalue()


def chunks(lines: list[dict], size: int = 520, overlap: int = 2) -> list[list[dict]]:
    """Groups of neighbouring lines, about `size` characters, sharing a couple of lines."""
    out, cur, total = [], [], 0
    for line in lines:
        if cur and total + len(line["t"]) > size:
            out.append(cur)
            cur = cur[-overlap:] if sum(len(l["t"]) for l in cur[-overlap:]) < size / 2 else cur[-1:] if len(cur[-1]["t"]) < size / 2 else []
            total = sum(len(l["t"]) for l in cur)
        cur = cur + [line]
        total += len(line["t"])
    if cur:
        out.append(cur)
    return out
