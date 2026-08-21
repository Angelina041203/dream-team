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

    return {
        "file1": {"name": file1.filename, "paragraphs": paragraphs1},
        "file2": {"name": file2.filename, "paragraphs": paragraphs2},
    }


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
async def index():
    return FileResponse(str(STATIC_DIR / "index.html"))


def open_browser():
    webbrowser.open(f"http://{HOST}:{PORT}")

# 123
if __name__ == "__main__":
    threading.Timer(1.0, open_browser).start()
    uvicorn.run(app, host=HOST, port=PORT)
