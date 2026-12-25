"""The web server: accounts, uploads, page pictures and questions."""
import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import answer, config, db, ingest, pdfs, search

COOKIE, DAYS = "panna_session", 30


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init()
    (config.DATA_DIR / "files").mkdir(parents=True, exist_ok=True)
    (config.DATA_DIR / "images").mkdir(parents=True, exist_ok=True)
    threading.Thread(target=search.models, daemon=True).start()  # load early, so the first question is quick
    ingest.resume()
    yield
    ingest.shutdown()


app = FastAPI(title="Panna", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def guard(request: Request, call_next):
    # Other websites cannot send this header, so they cannot act as a signed-in user.
    if request.method not in ("GET", "HEAD") and request.headers.get("x-panna") != "1":
        return JSONResponse({"detail": "Reload the page and try again."}, 403)
    size = request.headers.get("content-length", "")
    if not size.isdigit() and request.headers.get("transfer-encoding"):
        return JSONResponse({"detail": "The size of the upload is missing."}, 411)
    if size.isdigit() and int(size) > (config.MAX_FILE_MB + 1) * 1024 * 1024:
        return JSONResponse({"detail": f"That file is too big. The limit is {config.MAX_FILE_MB} MB."}, 413)
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    if request.url.path.startswith("/api/") and "cache-control" not in response.headers:
        response.headers["Cache-Control"] = "no-store"
    return response


# ---- limits ----
_hits: dict[str, deque] = defaultdict(deque)
_hits_lock = threading.Lock()


def limit(key: str, times: int, seconds: int) -> None:
    now = time.time()
    with _hits_lock:
        if len(_hits) > 20000:
            _hits.clear()
        q = _hits[key]
        while q and q[0] < now - seconds:
            q.popleft()
        if len(q) >= times:
            raise HTTPException(429, "Too many tries. Wait a few minutes and try again.")
        q.append(now)


# ---- accounts ----
class Login(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)
    code: str = Field("", max_length=100)


def _hash(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)


def _token_id(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _sign_in(response: Response, user_id: int) -> None:
    token = secrets.token_urlsafe(32)
    db.run("DELETE FROM sessions WHERE expires<?", time.time())
    db.run("INSERT INTO sessions VALUES (?,?,?)", _token_id(token), user_id, time.time() + DAYS * 86400)
    response.set_cookie(COOKIE, token, max_age=DAYS * 86400, httponly=True, samesite="lax", secure=config.HTTPS)


def user(request: Request):
    row = db.one("SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token=? AND s.expires>?", _token_id(request.cookies.get(COOKIE, "")), time.time())
    if not row:
        raise HTTPException(401, "Log in to continue.")
    return row


@app.get("/api/start")
def start(request: Request):
    try:
        user(request)
        signed_in = True
    except HTTPException:
        signed_in = False
    return {"code": bool(config.SIGNUP_CODE), "signed_in": signed_in}


def _ip(request: Request) -> str:
    if config.PROXY:  # the last address is the one Google's front end adds; earlier ones can be made up
        return request.headers.get("x-forwarded-for", "?").split(",")[-1].strip()
    return request.client.host if request.client else "?"


@app.post("/api/signup")
def signup(body: Login, request: Request, response: Response):
    limit(f"signup:{_ip(request)}", 10, 3600)
    email = body.email.strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise HTTPException(422, "Enter a full email address, like name@college.in.")
    if len(body.password) < 8:
        raise HTTPException(422, "Use at least 8 characters for the password.")
    if config.SIGNUP_CODE and not hmac.compare_digest(body.code.strip().encode(), config.SIGNUP_CODE.encode()):
        raise HTTPException(403, "That invite code is not right. Ask the person who runs this site.")
    if db.one("SELECT 1 FROM users WHERE email=?", email):
        raise HTTPException(409, "This email already has an account. Log in instead.")
    salt = secrets.token_bytes(16)
    db.run("INSERT INTO users(email, pw, created) VALUES (?,?,?)", email, f"{salt.hex()}:{_hash(body.password, salt).hex()}", time.time())
    _sign_in(response, db.one("SELECT id FROM users WHERE email=?", email)["id"])
    return {"ok": True}


@app.post("/api/login")
def login(body: Login, request: Request, response: Response):
    email = body.email.strip().lower()
    limit(f"login:{_ip(request)}", 30, 900)
    limit(f"login:{email}", 10, 900)
    row = db.one("SELECT * FROM users WHERE email=?", email)
    salt, good = row["pw"].split(":") if row else ("00" * 16, "00" * 64)
    if not hmac.compare_digest(_hash(body.password, bytes.fromhex(salt)), bytes.fromhex(good)) or not row:
        raise HTTPException(401, "The email or password is not right.")
    _sign_in(response, row["id"])
    return {"ok": True}


@app.post("/api/logout")
def logout(request: Request, response: Response):
    db.run("DELETE FROM sessions WHERE token=?", _token_id(request.cookies.get(COOKIE, "")))
    response.delete_cookie(COOKIE)
    return {"ok": True}


@app.get("/api/me")
def me(u=Depends(user)):
    return {"email": u["email"], "ai": bool(config.LLM_KEY), "ocr": bool(config.TESSERACT), "max_mb": config.MAX_FILE_MB, "max_pages": config.MAX_PAGES, "max_docs": config.MAX_DOCS}


# ---- PDFs ----
def _doc(doc_id: str, u):
    row = db.one("SELECT * FROM docs WHERE id=? AND user_id=?", doc_id, u["id"])
    if not row:
        raise HTTPException(404, "That PDF is not here any more.")
    return row


@app.get("/api/docs")
def docs(u=Depends(user)):
    return [{**{k: r[k] for k in ("id", "name", "size", "pages", "done", "status", "error")}, "flags": json.loads(r["flags"])}
            for r in db.all("SELECT * FROM docs WHERE user_id=? ORDER BY created DESC", u["id"])]


@app.post("/api/docs")
def upload(file: UploadFile = File(...), u=Depends(user)):
    limit(f"upload:{u['id']}", 60, 3600)
    if db.one("SELECT COUNT(*) n FROM docs WHERE user_id=?", u["id"])["n"] >= config.MAX_DOCS:
        raise HTTPException(409, f"You have {config.MAX_DOCS} PDFs, which is the limit. Delete one first.")
    doc_id, sha, size = secrets.token_hex(12), hashlib.sha256(), 0
    path = ingest.file_path(doc_id)
    try:
        with open(path, "wb") as out:
            while block := file.file.read(1 << 20):
                if not size and b"%PDF-" not in block[:1024]:
                    raise HTTPException(415, "That is not a PDF file.")
                size += len(block)
                if size > config.MAX_FILE_MB * 1024 * 1024:
                    raise HTTPException(413, f"That file is too big. The limit is {config.MAX_FILE_MB} MB.")
                sha.update(block)
                out.write(block)
        if not size:
            raise HTTPException(415, "That file is empty.")
        if db.one("SELECT 1 FROM docs WHERE user_id=? AND sha=?", u["id"], sha.hexdigest()):
            raise HTTPException(409, "You already uploaded this PDF.")
        try:
            pages = ingest.pdf_call(pdfs.inspect, str(path), config.MAX_PAGES)
        except pdfs.BadPdf as e:
            raise HTTPException(422, str(e)) from None
        name = re.sub(r"[\x00-\x1f\x7f/\\\u202a-\u202e\u2066-\u2069]", "", (file.filename or "").strip())[-150:] or "Untitled.pdf"
        db.run("INSERT INTO docs(id, user_id, name, sha, size, pages, status, created) VALUES (?,?,?,?,?,?,'reading',?)", doc_id, u["id"], name, sha.hexdigest(), size, pages, time.time())
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    ingest.add(doc_id)
    return {"id": doc_id}


def _remove_files(doc_id: str) -> None:
    for f in [ingest.file_path(doc_id), *(config.DATA_DIR / "images").glob(f"{doc_id}-*.webp")]:
        try:
            f.unlink(missing_ok=True)
        except PermissionError:  # Windows: a page is being drawn right now
            time.sleep(1)
            f.unlink(missing_ok=True)


@app.delete("/api/docs/{doc_id}")
def delete(doc_id: str, u=Depends(user)):
    _doc(doc_id, u)
    db.run("DELETE FROM docs WHERE id=?", doc_id)
    _remove_files(doc_id)
    return {"ok": True}


@app.get("/api/docs/{doc_id}/file")
def original(doc_id: str, u=Depends(user)):
    d = _doc(doc_id, u)
    return FileResponse(ingest.file_path(doc_id), media_type="application/pdf", filename=d["name"])


@app.get("/api/docs/{doc_id}/pages/{n}")
def page(doc_id: str, n: int, w: int = 1100, u=Depends(user)):
    d = _doc(doc_id, u)
    if not 1 <= n <= d["pages"]:
        raise HTTPException(404, "That page does not exist.")
    width = 1800 if w > 1100 else 1100
    cached = config.DATA_DIR / "images" / f"{doc_id}-{n}-{width}.webp"
    if not cached.exists():
        try:
            data = ingest.pdf_call(pdfs.render, str(ingest.file_path(doc_id)), n - 1, width)
        except pdfs.BadPdf as e:
            raise HTTPException(422, str(e)) from None
        part = cached.with_suffix(f".{secrets.token_hex(4)}")
        part.write_bytes(data)
        part.replace(cached)
    return FileResponse(cached, media_type="image/webp", headers={"Cache-Control": "private, max-age=86400"})


# ---- questions ----
class Question(BaseModel):
    question: str = Field(max_length=600)
    docs: list[str] = Field([], max_length=100)
    after: list[int] = Field([], max_length=20)


@app.post("/api/ask")
def ask(body: Question, u=Depends(user)):
    q = body.question.strip()
    if len(q) < 2:
        raise HTTPException(422, "Type a question first.")
    limit(f"ask:{u['id']}", 20, 60)
    today = time.strftime("%Y-%m-%d", time.gmtime())
    db.run("INSERT INTO usage VALUES (?,?,1) ON CONFLICT(user_id, day) DO UPDATE SET n=n+1", u["id"], today)
    if db.one("SELECT n FROM usage WHERE user_id=? AND day=?", u["id"], today)["n"] > config.DAILY_QUESTIONS:
        raise HTTPException(429, f"You have asked {config.DAILY_QUESTIONS} questions today, which is the limit. Try again tomorrow.")
    if not db.one("SELECT 1 FROM docs WHERE user_id=? AND status='ready'", u["id"]):
        raise HTTPException(409, "Upload a PDF and wait until it is ready, then ask.")
    earlier = []
    if body.after:
        marks = ",".join("?" * len(body.after))
        rows = db.all(f"SELECT question FROM asks WHERE user_id=? AND id IN ({marks}) ORDER BY id DESC LIMIT 2", u["id"], *body.after)
        earlier = [r["question"] for r in reversed(rows)]
    result = answer.ask(u["id"], q, body.docs or None, earlier)
    db.run("INSERT INTO asks(user_id, question, answer, created) VALUES (?,?,?,?)", u["id"], q, json.dumps(result, ensure_ascii=False), time.time())
    return {**result, "id": db.one("SELECT MAX(id) id FROM asks WHERE user_id=?", u["id"])["id"], "question": q}


@app.get("/api/history")
def history(u=Depends(user)):
    rows = db.all("SELECT * FROM asks WHERE user_id=? ORDER BY id DESC LIMIT 30", u["id"])
    return [{**json.loads(r["answer"]), "id": r["id"], "question": r["question"]} for r in reversed(rows)]


@app.delete("/api/history")
def clear_history(u=Depends(user)):
    db.run("DELETE FROM asks WHERE user_id=?", u["id"])
    return {"ok": True}


@app.post("/api/delete-account")
def delete_account(body: Login, response: Response, u=Depends(user)):
    limit(f"login:{u['email']}", 10, 900)
    salt, good = u["pw"].split(":")
    if not hmac.compare_digest(_hash(body.password, bytes.fromhex(salt)), bytes.fromhex(good)):
        raise HTTPException(401, "The password is not right.")
    ids = [r["id"] for r in db.all("SELECT id FROM docs WHERE user_id=?", u["id"])]
    db.run("DELETE FROM users WHERE id=?", u["id"])
    db.run("DELETE FROM usage WHERE user_id=?", u["id"])
    for i in ids:
        _remove_files(i)
    response.delete_cookie(COOKIE)
    return {"ok": True}


@app.get("/api/health")
def health():
    return {"ok": True}


app.mount("/", StaticFiles(directory=config.ROOT / "static", html=True))
