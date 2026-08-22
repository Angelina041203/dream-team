import difflib
import re
import threading
import webbrowser
from pathlib import Path

import uvicorn
from docx import Document
from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
UPLOAD_DIR = BASE_DIR / "uploads"
UPLOAD_DIR.mkdir(exist_ok=True)

HOST = "127.0.0.1"
PORT = 8000

app = FastAPI(title="Docx Compare")


def read_docx_paragraphs(path: Path) -> list[str]:
    document = Document(str(path))
    return [p.text for p in document.paragraphs if p.text.strip()]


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
    matcher = difflib.SequenceMatcher(a=paragraphs1, b=paragraphs2, autojunk=False)
    rows: list[dict] = []

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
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

    return rows


def save_upload(file: UploadFile) -> Path:
    if not file.filename.lower().endswith(".docx"):
        raise HTTPException(status_code=400, detail=f"Файл '{file.filename}' не является .docx")

    dest = UPLOAD_DIR / file.filename
    with open(dest, "wb") as out:
        out.write(file.file.read())
    return dest


@app.post("/api/upload")
async def upload_documents(file1: UploadFile = File(...), file2: UploadFile = File(...)):
    path1 = save_upload(file1)
    path2 = save_upload(file2)

    try:
        paragraphs1 = read_docx_paragraphs(path1)
        paragraphs2 = read_docx_paragraphs(path2)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Не удалось прочитать документ: {exc}")

    rows = diff_documents(paragraphs1, paragraphs2)
    stats = {
        "removed": sum(1 for r in rows if r["type"] == "removed"),
        "added": sum(1 for r in rows if r["type"] == "added"),
        "modified": sum(1 for r in rows if r["type"] == "modified"),
    }

    return {
        "file1": {"name": file1.filename},
        "file2": {"name": file2.filename},
        "diff": rows,
        "stats": stats,
    }


@app.middleware("http")
async def no_cache_frontend(request, call_next):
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
    webbrowser.open(f"http://{HOST}:{PORT}")


if __name__ == "__main__":
    threading.Timer(1.0, open_browser).start()
    uvicorn.run(app, host=HOST, port=PORT)
