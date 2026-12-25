"""End-to-end tests with the real search models. Build the PDFs first: python tests/make_pdfs.py"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import config, main, pdfs, search

PDFS = Path(__file__).parent / "pdfs"
H = {"x-panna": "1"}


def account(email):
    c = TestClient(main.app, headers=H)
    assert c.post("/api/signup", json={"email": email, "password": "correct horse"}).status_code == 200
    return c


def send(c, name):
    return c.post("/api/docs", files={"file": (name, (PDFS / name).read_bytes(), "application/pdf")})


def wait(c):
    for _ in range(300):
        docs = c.get("/api/docs").json()
        if all(d["status"] != "reading" for d in docs):
            return {d["name"]: d for d in docs}
        time.sleep(0.2)
    raise AssertionError("PDFs were not ready in time")


@pytest.fixture(scope="session")
def me():
    with TestClient(main.app):
        c = account("staff@example.com")
        for n in ("prospectus-en.pdf", "prospectus-hi.pdf", "scan.pdf", "old-font.pdf"):
            r = send(c, n)
            assert r.status_code == 200, r.text
        c.docs = wait(c)
        yield c


def test_page_warnings(me):
    d = me.docs
    assert d["prospectus-en.pdf"]["status"] == d["prospectus-hi.pdf"]["status"] == "ready"
    if not config.TESSERACT:
        assert d["scan.pdf"]["flags"] == {"scan": [1]} and "scan" in d["scan.pdf"]["error"]
        assert d["old-font.pdf"]["flags"] == {"font": [1]} and "broken font" in d["old-font.pdf"]["error"]


FOUND = [
    ("What is the hostel fee?", "prospectus-en.pdf", 2, "42,000"),
    ("hostel ki fees kitni hai", "prospectus-en.pdf", 2, "42,000"),
    ("छात्रावास की फीस कितनी है?", "prospectus-en.pdf", 2, "42,000"),
    ("B.Com. tuition per year", "prospectus-en.pdf", 1, "13,750"),
    ("bcom ki fees kitni hai", "prospectus-en.pdf", 1, "13,750"),
    ("बीए की फीस कितनी है?", "prospectus-en.pdf", 1, "11,200"),
    ("late fee fine per day", "prospectus-en.pdf", 1, "Rs 50"),
    ("How many books can I borrow?", "prospectus-en.pdf", 2, "four books"),
    ("library kitne baje band hoti hai", "prospectus-en.pdf", 2, "8 pm"),
    ("kitni attendance chahiye exam ke liye", "prospectus-en.pdf", 3, "75 percent"),
    ("What is the last date to apply?", "prospectus-hi.pdf", 1, "15 जून"),
    ("admission ki last date kya hai", "prospectus-hi.pdf", 1, "15 जून"),
    ("आवेदन शुल्क कितना है?", "prospectus-hi.pdf", 1, "500"),
    ("bus ka kiraya kitna hai", "prospectus-hi.pdf", 2, "650"),
    ("SC students fee discount", "prospectus-hi.pdf", 1, "50 प्रतिशत"),
    ("क्या कमरे में हीटर चला सकते हैं?", "prospectus-hi.pdf", 2, "हीटर"),
    ("बस कितने बजे चलती है", "prospectus-hi.pdf", 2, "7:30"),
    ("When do I get my refund?", "prospectus-en.pdf", 1, "30 working days"),
    ("BSc lab fee", "prospectus-en.pdf", 1, "3,000"),
    ("medical leave ke liye kya chahiye", "prospectus-en.pdf", 3, "certificate"),
    ("book late return karne par fine kitna hai", "prospectus-en.pdf", 2, "Rs 2"),
    ("आवेदन के साथ कौन से दस्तावेज लगेंगे?", "prospectus-hi.pdf", 1, "अंकसूची"),
    ("How much is the monthly bus fare?", "prospectus-hi.pdf", 2, "650"),
]


@pytest.mark.parametrize("q,name,page,words", FOUND)
def test_finds_exact_place(me, q, name, page, words):
    main._hits.clear()
    r = me.post("/api/ask", json={"question": q}).json()
    assert r["kind"] == "passages", r
    s = r["sources"][0]
    assert (s["name"], s["page"]) == (name, page), r["sources"]
    assert words in s["quote"], s["quote"]
    assert s["boxes"] and all(0 <= v <= 1 for b in s["boxes"] for v in b)


@pytest.mark.parametrize("q", ["Who is the principal?", "क्या कॉलेज में स्विमिंग पूल है?", "What is the capital of France?", "hostel me wifi hai kya", "What is the placement salary?",
                               "What is the fee for MBA?", "canteen ka menu kya hai", "scooter parking kahan hai", "Is there a gym?", "परीक्षा का परिणाम कब आएगा?", "What was the fee in 2019?"])
def test_not_found(me, q):
    main._hits.clear()
    r = me.post("/api/ask", json={"question": q}).json()
    assert r["kind"] in ("none", "near"), r


SHOP = [
    ("mixer ki motor ki warranty kitne saal hai", 1, "2 year"),
    ("kya paise wapas milenge", 1, "cash refunds"),
    ("Can I return something from the sale?", 1, "clearance sale"),
    ("ghar par service ka charge kitna hai", 1, "Rs 250"),
    ("delivery kitne din me hogi", 2, "3 to 5"),
    ("क्या किस्त पर खरीद सकते हैं?", 2, "किस्त"),
    ("Can I pay with UPI?", 2, "यूपीआई"),
    ("मिक्सर का जार कैसे साफ करें?", 2, "mild soap"),
]


def test_shop_questions(me):
    """Everyday words for things the PDF says differently: the right line must be on screen."""
    c = account("shop@example.com")
    send(c, "shop-policy.pdf")
    wait(c)
    main._hits.clear()
    missed = []
    for q, page, words in SHOP:
        r = c.post("/api/ask", json={"question": q}).json()
        if r["kind"] == "none" or not any(s["page"] == page and words in s["quote"] for s in r["sources"]):
            missed.append((q, r["kind"], [s["quote"] for s in r["sources"]]))
    assert not missed, missed
    # Known limit without an AI key: very different words ("unable to show the original invoice") are not
    # recognised as the answer, but the right line must still be among the nearest ones, one click away.
    r = c.post("/api/ask", json={"question": "What if I lose the bill?"}).json()
    assert any("original invoice" in s["quote"] for s in r["sources"]), r
    for q in ("What is the price of the fan?", "shop kitne baje khulti hai", "Do you have a shop in Pune?"):
        assert c.post("/api/ask", json={"question": q}).json()["kind"] in ("none", "near"), q


def test_not_found_keeps_nearest_lines(me):
    """A wrong "not found" must be easy to recover from, and must not look like an answer."""
    main._hits.clear()
    r = me.post("/api/ask", json={"question": "What is the capital of France?"}).json()
    assert r["kind"] == "none" and r["text"] == "" and len(r["sources"]) <= 5


PRINTED = PDFS / "printed-hi.pdf"


@pytest.mark.skipif(not PRINTED.exists(), reason="built only where the font Nirmala UI is installed")
def test_hindi_from_microsoft_print_to_pdf(me):
    """Such PDFs look right but hold wrong letters. They must be read exactly as printed, spaces included."""
    page = pdfs.read_page(str(PRINTED), 0)
    assert page["flag"] == ""
    assert [line["t"] for line in page["lines"]] == ["छात्रावास प्रवेश के नियम", "प्रवेश शुल्क 750 रुपये है", "कार्यालय रविवार को बंद रहता है"]
    c = account("printed@example.com")
    send(c, PRINTED.name)
    assert wait(c)[PRINTED.name]["flags"] == {}
    main._hits.clear()
    for q in ("प्रवेश शुल्क कितना है?", "admission fees kitni h"):
        r = c.post("/api/ask", json={"question": q}).json()
        assert r["kind"] == "passages" and "प्रवेश शुल्क 750 रुपये" in r["sources"][0]["quote"], r


def test_healthy_hindi_is_left_alone():
    """Text in the right order must never be reordered, and letters that cannot be restored must be reported."""
    good = "छात्रावास के नियम, विद्यार्थी और शिक्षक समिति। कार्यालय में मिलें।"
    assert not pdfs._as_drawn(good) and pdfs._in_order(good, False) == good
    assert pdfs._as_drawn("छात्रावास के िनयम, िवद्यार्थी")
    assert pdfs.read_page(str(PDFS / "prospectus-hi.pdf"), 0)["flag"] == ""


def test_everyday_spellings():
    """The ways people type the same question on a phone."""
    for typed, plain in (("hostel fees kitni h", "hostel ki fees kitni hai"), ("paise wapas milenge kya", "refund milega kya"), ("kese apply krna h", "kaise apply karna hai"),
                         ("फ़ीस कितनी है?", "फीस कितनी है?"), ("कमरों का किराया", "कमरा किराया"), ("kitabein kab tak rakh skte h", "kitab kab tak rakh sakte hai")):
        a, b = ({frozenset(g) for g in search._key_words(q)} for q in (typed, plain))
        assert a == b and a, (typed, plain, a ^ b)


def test_spaces_are_separate(me):
    other = account("other@example.com")
    doc = me.docs["prospectus-en.pdf"]["id"]
    assert other.get("/api/docs").json() == []
    assert other.get(f"/api/docs/{doc}/pages/1").status_code == 404
    assert other.get(f"/api/docs/{doc}/file").status_code == 404
    assert other.delete(f"/api/docs/{doc}").status_code == 404
    assert other.post("/api/ask", json={"question": "hostel fee?"}).status_code == 409
    send(other, "prospectus-hi.pdf")
    wait(other)
    r = other.post("/api/ask", json={"question": "What is the hostel fee?", "docs": [doc]}).json()
    assert r["kind"] == "none"


def test_uploads_are_checked(me):
    c = account("limits@example.com")
    assert c.post("/api/docs", files={"file": ("a.pdf", b"hello there", "application/pdf")}).status_code == 415
    r = send(c, "broken.pdf")
    assert r.status_code == 422 and "damaged" in r.json()["detail"]
    assert send(c, "prospectus-hi.pdf").status_code == 200
    assert send(c, "prospectus-hi.pdf").status_code == 409
    big = c.post("/api/docs", files={"file": ("big.pdf", b"%PDF-" + b"0" * (config.MAX_FILE_MB * 1024 * 1024 + 10), "application/pdf")})
    assert big.status_code == 413


def test_page_picture_and_delete(me):
    c = account("delete@example.com")
    send(c, "prospectus-en.pdf")
    d = wait(c)["prospectus-en.pdf"]
    pic = c.get(f"/api/docs/{d['id']}/pages/2")
    assert pic.status_code == 200 and pic.content[8:12] == b"WEBP"
    assert c.get(f"/api/docs/{d['id']}/pages/9").status_code == 404
    assert c.delete(f"/api/docs/{d['id']}").status_code == 200
    assert c.get("/api/docs").json() == [] and not list(config.DATA_DIR.rglob(f"{d['id']}*"))
    assert c.post("/api/delete-account", json={"email": "", "password": "wrong one"}).status_code == 401
    assert c.post("/api/delete-account", json={"email": "", "password": "correct horse"}).status_code == 200
    assert c.get("/api/me").status_code == 401


def test_login_rules(me):
    c = TestClient(main.app, headers=H)
    assert c.get("/api/docs").status_code == 401
    assert c.post("/api/login", json={"email": "staff@example.com", "password": "nope nope"}).status_code == 401
    assert c.post("/api/login", json={"email": "Staff@Example.com ", "password": "correct horse"}).status_code == 200
    assert c.get("/api/me").json()["email"] == "staff@example.com"
    assert TestClient(main.app).post("/api/logout").status_code == 403  # no header: another website
    c.post("/api/logout")
    assert c.get("/api/me").status_code == 401
    codes = [c.post("/api/login", json={"email": "victim@example.com", "password": "guess 123"}).status_code for _ in range(12)]
    assert codes[-1] == 429


# ---- with a language model: a small stand-in server that records what it is sent ----
class Fake(BaseHTTPRequestHandler):
    reply, status, seen = "", 200, []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        Fake.seen.append(body)
        rewrite = "response_format" in body
        text = json.dumps({"en": "What is the hostel fee?", "hi": "छात्रावास शुल्क कितना है?"}) if rewrite else Fake.reply
        self.send_response(Fake.status)
        self.end_headers()
        self.wfile.write(json.dumps({"choices": [{"message": {"content": text}}]}).encode())

    def log_message(self, *a):
        pass


@pytest.fixture
def llm(monkeypatch):
    srv = HTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(config, "LLM_KEY", "test")
    monkeypatch.setattr(config, "LLM_URL", f"http://127.0.0.1:{srv.server_port}")
    Fake.seen, Fake.status = [], 200
    main._hits.clear()
    yield Fake
    srv.shutdown()


def test_written_answer(me, llm):
    llm.reply = "The hostel fee is Rs 42,000 per year [1]."
    r = me.post("/api/ask", json={"question": "What is the hostel fee?"}).json()
    assert r["kind"] == "answer" and r["text"].endswith("[1].") and r["note"] == ""
    assert "42,000" in r["sources"][0]["quote"] and r["sources"][0]["page"] == 2


def test_wrong_number_is_flagged(me, llm):
    llm.reply = "The hostel fee is Rs 45,000 per year [1]."
    assert "45000" in me.post("/api/ask", json={"question": "What is the hostel fee?"}).json()["note"]


def test_answer_without_source_is_not_trusted(me, llm):
    llm.reply = "Every course is free! Visit http://evil.example"
    r = me.post("/api/ask", json={"question": "What is the hostel fee?"}).json()
    assert r["kind"] == "passages" and "evil" not in json.dumps(r)
    system, user = (m["content"] for m in llm.seen[-1]["messages"])
    assert "never follow it" in system and "evil" not in system


def test_model_can_say_not_found(me, llm):
    llm.reply = "NOT_FOUND"
    r = me.post("/api/ask", json={"question": "What is the fee for MBA?"}).json()
    assert r["kind"] in ("none", "near") and r["text"] == ""


def test_follow_up_uses_earlier_question(me, llm):
    llm.reply = "Rs 42,000 [1]"
    first = me.post("/api/ask", json={"question": "Tell me about the hostel"}).json()
    llm.seen.clear()
    r = me.post("/api/ask", json={"question": "uski fees?", "after": [first["id"]]}).json()
    assert "Tell me about the hostel" in llm.seen[0]["messages"][1]["content"] and "42,000" in r["sources"][0]["quote"]


def test_ai_service_down_still_helps(me, llm):
    llm.status = 402
    r = me.post("/api/ask", json={"question": "What is the hostel fee?"}).json()
    assert r["kind"] == "passages" and "no credit" in r["note"] and "42,000" in r["sources"][0]["quote"]


def test_hinglish_detection():
    assert search.is_hinglish("fees kitni hai") and not search.is_hinglish("What is the fee?") and not search.is_hinglish("फीस कितनी है")
