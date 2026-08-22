import difflib
import logging
import re
import threading
import time
import uuid
import webbrowser
from pathlib import Path

import uvicorn
from docx import Document
from fastapi import FastAPI, Request, UploadFile, File, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("docx_compare")

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
UPLOAD_DIR = BASE_DIR / "uploads"

logger.info("BASE_DIR = %s", BASE_DIR)
logger.info("STATIC_DIR = %s", STATIC_DIR)
logger.info("UPLOAD_DIR = %s", UPLOAD_DIR)

try:
    UPLOAD_DIR.mkdir(exist_ok=True)
    # Verify the upload folder is actually usable (exists, is a directory,
    # and we can write to it) rather than silently discovering it later
    # mid-request, when the user has already picked their files.
    probe_file = UPLOAD_DIR / f".write_test_{uuid.uuid4().hex}"
    probe_file.write_text("ok", encoding="utf-8")
    probe_file.unlink()
    logger.info("UPLOAD_DIR is writable: OK")
except OSError:
    logger.exception("UPLOAD_DIR is NOT writable — uploads will fail: %s", UPLOAD_DIR)

HOST = "127.0.0.1"
PORT = 8000

app = FastAPI(title="Docx Compare")


def read_docx_paragraphs(path: Path) -> list[str]:
    logger.info("Читаю документ: %s (%d байт)", path, path.stat().st_size)
    document = Document(str(path))
    paragraphs = [p.text for p in document.paragraphs if p.text.strip()]
    logger.info("Прочитано %d непустых абзацев из %s", len(paragraphs), path.name)
    return paragraphs


_TOKEN_RE = re.compile(r"\s+|\S+")


def _split_words(text: str) -> list[str]:
    """Split text into words and whitespace runs, preserving both as tokens."""
    return _TOKEN_RE.findall(text)


def _word_diff(old_text: str, new_text: str) -> tuple[list[dict], list[dict]]:
    """Word-level diff between two paragraph strings.

    Returns (left_segments, right_segments), where each segment is
    {"text": str, "tag": "equal" | "removed" | "added"}.
    """
    old_words = _split_words(old_text)
    new_words = _split_words(new_text)
    matcher = difflib.SequenceMatcher(a=old_words, b=new_words, autojunk=False)

    left_segments: list[dict] = []
    right_segments: list[dict] = []

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            text = "".join(old_words[i1:i2])
            left_segments.append({"text": text, "tag": "equal"})
            right_segments.append({"text": text, "tag": "equal"})
        elif tag == "delete":
            text = "".join(old_words[i1:i2])
            left_segments.append({"text": text, "tag": "removed"})
        elif tag == "insert":
            text = "".join(new_words[j1:j2])
            right_segments.append({"text": text, "tag": "added"})
        elif tag == "replace":
            old_chunk = "".join(old_words[i1:i2])
            new_chunk = "".join(new_words[j1:j2])
            left_segments.append({"text": old_chunk, "tag": "removed"})
            right_segments.append({"text": new_chunk, "tag": "added"})

    return left_segments, right_segments


def diff_documents(paragraphs1: list[str], paragraphs2: list[str]) -> list[dict]:
    """Align paragraphs from both documents and produce per-row diff data.

    Each row has a "type" (equal / removed / added / modified) and "left" /
    "right" lists of text segments tagged for highlighting.
    """
    logger.info(
        "Сравниваю документы: %d абзацев (старый) vs %d абзацев (новый)",
        len(paragraphs1), len(paragraphs2),
    )
    matcher = difflib.SequenceMatcher(a=paragraphs1, b=paragraphs2, autojunk=False)
    rows: list[dict] = []

    opcodes = matcher.get_opcodes()
    logger.debug("Опкоды diff (tag, i1, i2, j1, j2): %s", opcodes)

    for tag, i1, i2, j1, j2 in opcodes:
        if tag == "equal":
            for k in range(i2 - i1):
                text = paragraphs1[i1 + k]
                rows.append({
                    "type": "equal",
                    "left": [{"text": text, "tag": "equal"}],
                    "right": [{"text": text, "tag": "equal"}],
                })
        elif tag == "delete":
            for k in range(i1, i2):
                rows.append({
                    "type": "removed",
                    "left": [{"text": paragraphs1[k], "tag": "removed"}],
                    "right": [],
                })
        elif tag == "insert":
            for k in range(j1, j2):
                rows.append({
                    "type": "added",
                    "left": [],
                    "right": [{"text": paragraphs2[k], "tag": "added"}],
                })
        elif tag == "replace":
            old_chunk = paragraphs1[i1:i2]
            new_chunk = paragraphs2[j1:j2]
            n = max(len(old_chunk), len(new_chunk))
            for k in range(n):
                old_p = old_chunk[k] if k < len(old_chunk) else None
                new_p = new_chunk[k] if k < len(new_chunk) else None
                if old_p is not None and new_p is not None:
                    left_segments, right_segments = _word_diff(old_p, new_p)
                    rows.append({"type": "modified", "left": left_segments, "right": right_segments})
                elif old_p is not None:
                    rows.append({
                        "type": "removed",
                        "left": [{"text": old_p, "tag": "removed"}],
                        "right": [],
                    })
                else:
                    rows.append({
                        "type": "added",
                        "left": [],
                        "right": [{"text": new_p, "tag": "added"}],
                    })

    logger.info("Diff построен: %d строк", len(rows))
    return rows


def save_upload(file: UploadFile, slot: str) -> Path:
    logger.info("[%s] Получен файл: filename=%r content_type=%r", slot, file.filename, file.content_type)

    if not file.filename or not file.filename.lower().endswith(".docx"):
        logger.warning("[%s] Отклонён файл с неверным расширением: %r", slot, file.filename)
        raise HTTPException(status_code=400, detail=f"Файл '{file.filename}' не является .docx")

    # Prefix with a unique token + slot so that:
    #  - two uploaded files with the same original filename never collide
    #    on disk and silently overwrite each other before both are read;
    #  - concurrent requests don't clobber each other's temp files.
    safe_name = f"{uuid.uuid4().hex}_{slot}_{file.filename}"
    dest = UPLOAD_DIR / safe_name
    logger.info("[%s] Сохраняю во временный файл: %s", slot, dest)

    try:
        content = file.file.read()
        with open(dest, "wb") as out:
            out.write(content)
    except OSError:
        logger.exception("[%s] Не удалось сохранить файл в %s", slot, dest)
        raise HTTPException(
            status_code=500,
            detail=f"Не удалось сохранить файл '{file.filename}' на сервере (папка uploads: {UPLOAD_DIR})",
        )

    logger.info("[%s] Файл сохранён: %s (%d байт)", slot, dest, dest.stat().st_size)
    return dest


@app.post("/api/upload")
async def upload_documents(file1: UploadFile = File(...), file2: UploadFile = File(...)):
    request_id = uuid.uuid4().hex[:8]
    started = time.perf_counter()
    logger.info("=== [%s] Новый запрос /api/upload: '%s' vs '%s' ===", request_id, file1.filename, file2.filename)

    path1 = path2 = None
    try:
        logger.info("[%s] Шаг 1/4: сохранение загруженных файлов", request_id)
        path1 = save_upload(file1, "file1")
        path2 = save_upload(file2, "file2")

        logger.info("[%s] Шаг 2/4: чтение содержимого документов", request_id)
        try:
            paragraphs1 = read_docx_paragraphs(path1)
            paragraphs2 = read_docx_paragraphs(path2)
        except Exception as exc:
            logger.exception("[%s] Не удалось прочитать один из документов", request_id)
            raise HTTPException(status_code=400, detail=f"Не удалось прочитать документ: {exc}")

        logger.info("[%s] Шаг 3/4: построение diff", request_id)
        rows = diff_documents(paragraphs1, paragraphs2)
        stats = {
            "removed": sum(1 for r in rows if r["type"] == "removed"),
            "added": sum(1 for r in rows if r["type"] == "added"),
            "modified": sum(1 for r in rows if r["type"] == "modified"),
        }
        logger.info("[%s] Статистика: %s", request_id, stats)

        logger.info("[%s] Шаг 4/4: формирование ответа", request_id)
        response = {
            "file1": {"name": file1.filename},
            "file2": {"name": file2.filename},
            "diff": rows,
            "stats": stats,
        }

        elapsed_ms = (time.perf_counter() - started) * 1000
        logger.info("=== [%s] Готово за %.1f мс ===", request_id, elapsed_ms)
        return response
    finally:
        # Uploaded files are only needed for the duration of this request;
        # clean them up so the uploads folder doesn't grow unbounded.
        for path in (path1, path2):
            if path is not None:
                try:
                    path.unlink(missing_ok=True)
                    logger.info("[%s] Временный файл удалён: %s", request_id, path)
                except OSError:
                    logger.exception("[%s] Не удалось удалить временный файл: %s", request_id, path)


@app.middleware("http")
async def log_requests(request: Request, call_next):
    started = time.perf_counter()
    response = await call_next(request)
    elapsed_ms = (time.perf_counter() - started) * 1000
    logger.info("%s %s -> %d (%.1f мс)", request.method, request.url.path, response.status_code, elapsed_ms)
    return response


@app.middleware("http")
async def no_cache_frontend(request: Request, call_next):
    response = await call_next(request)
    # Force revalidation so a freshly edited/updated app never serves stale
    # cached HTML/JS/CSS from the browser's HTTP cache.
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
async def index():
    return FileResponse(str(STATIC_DIR / "index.html"))


def open_browser():
    url = f"http://{HOST}:{PORT}"
    logger.info("Открываю браузер: %s", url)
    webbrowser.open(url)


if __name__ == "__main__":
    logger.info("Запуск сервера на http://%s:%s", HOST, PORT)
    threading.Timer(1.0, open_browser).start()
    uvicorn.run(app, host=HOST, port=PORT)
