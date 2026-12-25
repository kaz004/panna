"""Turns an uploaded PDF into searchable passages, in the background."""
import json
import logging
import multiprocessing as mp
import threading
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from concurrent.futures.process import BrokenProcessPool

import numpy as np

from . import config, db, pdfs, search

log = logging.getLogger("panna")
_queue = ThreadPoolExecutor(1, thread_name_prefix="ingest")
_lock = threading.Lock()
_pool: ProcessPoolExecutor | None = None


def file_path(doc_id: str):
    return config.DATA_DIR / "files" / f"{doc_id}.pdf"


def pdf_call(fn, *args, timeout: float = 45):
    """Run a function from pdfs.py in the worker process. A crash or a hang only costs that process."""
    global _pool
    with _lock:
        if _pool is None:
            _pool = ProcessPoolExecutor(2, mp_context=mp.get_context("spawn"))
        pool = _pool
    try:
        return pool.submit(fn, *args).result(timeout)
    except (BrokenProcessPool, TimeoutError):
        with _lock:
            if _pool is pool:
                _pool = None
        for p in list((pool._processes or {}).values()):
            p.kill()
        pool.shutdown(wait=False, cancel_futures=True)
        raise pdfs.BadPdf("This PDF took too long to read or is damaged.") from None


def shutdown() -> None:
    _queue.shutdown(wait=False, cancel_futures=True)
    if _pool:
        _pool.shutdown(wait=False, cancel_futures=True)


def add(doc_id: str) -> None:
    _queue.submit(_work, doc_id)


def resume() -> None:
    """Finish files that were being read when the app last stopped."""
    for r in db.all("SELECT id FROM docs WHERE status='reading'"):
        db.run("DELETE FROM chunks WHERE doc_id=?", r["id"])
        add(r["id"])


def _work(doc_id: str) -> None:
    doc = db.one("SELECT * FROM docs WHERE id=?", doc_id)
    if not doc:
        return
    flags: dict[str, list[int]] = {}
    batch: list[tuple] = []
    total = 0

    def save():
        nonlocal batch, total
        if not batch:
            return
        vecs = search.embed([f"{doc['name'].removesuffix('.pdf')}\n{text}" for _, text, _ in batch])
        rows = [(doc_id, doc["user_id"], page, text, lines, np.asarray(v, np.float16).tobytes()) for (page, text, lines), v in zip(batch, vecs)]
        db.many("INSERT INTO chunks(doc_id, user_id, page, text, lines, vec) VALUES (?,?,?,?,?,?)", rows)
        total += len(batch)
        batch = []

    try:
        for i in range(doc["pages"]):
            try:
                page = pdf_call(pdfs.read_page, str(file_path(doc_id)), i, config.TESSERACT, timeout=130 if config.TESSERACT else 45)
            except pdfs.BadPdf:
                page = {"flag": "bad", "lines": []}
            if page["flag"]:
                flags.setdefault(page["flag"], []).append(i + 1)
            for group in pdfs.chunks(page["lines"]):
                batch.append((i + 1, "\n".join(l["t"] for l in group), json.dumps(group, ensure_ascii=False)))
            if len(batch) >= 16:
                save()
            if not db.run("UPDATE docs SET done=?, flags=? WHERE id=?", i + 1, json.dumps(flags), doc_id):
                return  # deleted while reading
        save()
        if total:
            db.run("UPDATE docs SET status='ready' WHERE id=?", doc_id)
        else:
            why = ("The pages are pictures (a scan), so there is no text to search." if "scan" in flags else
                   "The Hindi text in this PDF is saved in an old or broken font (like Kruti Dev), so it can’t be searched." if "font" in flags else "No text was found in this PDF.")
            db.run("UPDATE docs SET status='failed', error=? WHERE id=?", why, doc_id)
    except Exception:
        log.exception("could not index %s", doc_id)
        db.run("UPDATE docs SET status='failed', error=? WHERE id=?", "Something went wrong while reading this PDF. Delete it and try again.", doc_id)
