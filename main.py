import difflib
import html
import os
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

HOST = os.environ.get("APP_HOST", "127.0.0.1")
PORT = int(os.environ.get("APP_PORT", "8000"))

app = FastAPI(title="Docx Compare")


def read_docx_paragraphs(path: Path) -> list[str]:
    document = Document(str(path))
    return [p.text for p in document.paragraphs if p.text.strip()]


def tokenize(text: str) -> list[str]:
    return re.findall(r"\s+|\S+", text)


def word_diff_html(old_text: str, new_text: str) -> tuple[str, str]:
    old_tokens = tokenize(old_text)
    new_tokens = tokenize(new_text)
    matcher = difflib.SequenceMatcher(None, old_tokens, new_tokens, autojunk=False)

    old_parts: list[str] = []
    new_parts: list[str] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            text = html.escape("".join(old_tokens[i1:i2]))
            old_parts.append(text)
            new_parts.append(text)
        elif tag == "delete":
            text = html.escape("".join(old_tokens[i1:i2]))
            old_parts.append(f'<span class="word-removed">{text}</span>')
        elif tag == "insert":
            text = html.escape("".join(new_tokens[j1:j2]))
            new_parts.append(f'<span class="word-added">{text}</span>')
        elif tag == "replace":
            old_seg = html.escape("".join(old_tokens[i1:i2]))
            new_seg = html.escape("".join(new_tokens[j1:j2]))
            old_parts.append(f'<span class="word-removed">{old_seg}</span>')
            new_parts.append(f'<span class="word-added">{new_seg}</span>')

    return "".join(old_parts), "".join(new_parts)


def build_diff_html(paragraphs_old: list[str], paragraphs_new: list[str]) -> tuple[str, str]:
    matcher = difflib.SequenceMatcher(None, paragraphs_old, paragraphs_new, autojunk=False)

    old_html: list[str] = []
    new_html: list[str] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for text in paragraphs_old[i1:i2]:
                escaped = html.escape(text)
                old_html.append(f"<p>{escaped}</p>")
                new_html.append(f"<p>{escaped}</p>")
        elif tag == "delete":
            for text in paragraphs_old[i1:i2]:
                old_html.append(f'<p class="para-removed">{html.escape(text)}</p>')
        elif tag == "insert":
            for text in paragraphs_new[j1:j2]:
                new_html.append(f'<p class="para-added">{html.escape(text)}</p>')
        elif tag == "replace":
            old_block = paragraphs_old[i1:i2]
            new_block = paragraphs_new[j1:j2]
            if len(old_block) == len(new_block):
                for old_text, new_text in zip(old_block, new_block):
                    old_para_html, new_para_html = word_diff_html(old_text, new_text)
                    old_html.append(f"<p>{old_para_html}</p>")
                    new_html.append(f"<p>{new_para_html}</p>")
            else:
                for text in old_block:
                    old_html.append(f'<p class="para-removed">{html.escape(text)}</p>')
                for text in new_block:
                    new_html.append(f'<p class="para-added">{html.escape(text)}</p>')

    return "".join(old_html), "".join(new_html)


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
        paragraphs_old = read_docx_paragraphs(path1)
        paragraphs_new = read_docx_paragraphs(path2)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Не удалось прочитать документ: {exc}")

    old_html, new_html = build_diff_html(paragraphs_old, paragraphs_new)

    return {
        "old": {"name": file1.filename, "html": old_html},
        "new": {"name": file2.filename, "html": new_html},
    }


@app.middleware("http")
async def no_cache_static(request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store"
    return response


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
async def index():
    response = FileResponse(str(STATIC_DIR / "index.html"))
    response.headers["Cache-Control"] = "no-store"
    return response


def open_browser():
    try:
        webbrowser.open(f"http://{HOST}:{PORT}")
    except Exception:
        pass


if __name__ == "__main__":
    if HOST in ("127.0.0.1", "localhost"):
        threading.Timer(1.0, open_browser).start()
    uvicorn.run(app, host=HOST, port=PORT)
