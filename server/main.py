"""Inkbind Server — FastAPI backend for style-preserving PDF text editing.

Endpoints:
  GET  /api/health
  POST /api/edit/extract-spans   (multipart: file=<pdf>)                 -> span metadata JSON
  POST /api/edit/apply-text-edits (multipart: file=<pdf>, edits=<json>)  -> edited PDF bytes

See pdf_edit.py for the actual PyMuPDF-based editing logic.
"""
import json
import os

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from pydantic import BaseModel, Field

from pdf_edit import TextEditRequest, apply_text_edits, extract_spans

MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MB

app = FastAPI(title="Inkbind Server", version="0.1.0")

_cors_origins = os.environ.get("INKBIND_CORS_ORIGINS", "*")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"] if _cors_origins == "*" else _cors_origins.split(","),
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


class TextEditIn(BaseModel):
    span_id: str
    new_text: str
    font_size: float | None = None
    color: list[float] | None = Field(default=None, min_length=3, max_length=3)
    bold: bool | None = None
    italic: bool | None = None


async def _read_pdf_upload(file: UploadFile) -> bytes:
    if file.content_type not in ("application/pdf", "application/octet-stream"):
        raise HTTPException(status_code=400, detail="File must be a PDF")
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Empty file")
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File too large (max 50MB)")
    if not data.startswith(b"%PDF-"):
        raise HTTPException(status_code=400, detail="Not a valid PDF file")
    return data


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.post("/api/edit/extract-spans")
async def extract_spans_endpoint(file: UploadFile = File(...)):
    data = await _read_pdf_upload(file)
    try:
        return extract_spans(data)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=f"Could not parse PDF: {exc}") from exc


@app.post("/api/edit/apply-text-edits")
async def apply_text_edits_endpoint(
    file: UploadFile = File(...),
    edits: str = Form(...),
):
    data = await _read_pdf_upload(file)
    try:
        raw_edits = json.loads(edits)
        parsed = [TextEditRequest(**e) for e in raw_edits]
    except (json.JSONDecodeError, TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=f"Invalid edits payload: {exc}") from exc

    if not parsed:
        raise HTTPException(status_code=400, detail="No edits provided")

    try:
        result = apply_text_edits(data, parsed)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=f"Could not apply edits: {exc}") from exc

    return Response(content=result, media_type="application/pdf")
