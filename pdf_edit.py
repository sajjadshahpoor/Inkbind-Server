"""Style-preserving PDF text editing built on PyMuPDF.

The core idea: when a user edits an existing run of text, we don't just paint a
box and draw new text in a guessed standard font (which is what pure
client-side pdf-lib editors have to do). Instead we:

1. Extract the exact font PyMuPDF sees for that text run, including, where the
   PDF embeds it, the actual font program bytes (`Document.extract_font`).
2. Redact (truly remove, not just cover) the original glyphs from the page.
3. Re-embed the original font and draw the new text with it, so weight,
   slant, and metrics match the source document almost exactly.

If the new text contains characters that aren't in the original font's glyph
subset (embedded fonts are usually subsetted to only the characters actually
used), we fall back to the closest of the 14 standard PDF fonts chosen from
the run's bold/italic/serif/monospace flags, rather than silently rendering
missing glyphs.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import pymupdf as fitz  # 'fitz' is the legacy import name; 'pymupdf' is preferred

# --- PyMuPDF span flag bits (see: pymupdf docs, "Text Extraction Flags") ---
FLAG_ITALIC = 1 << 1
FLAG_SERIFED = 1 << 2
FLAG_MONOSPACED = 1 << 3
FLAG_BOLD = 1 << 4

_BASE14 = {
    ("helvetica", False, False): "helv",
    ("helvetica", True, False): "hebo",
    ("helvetica", False, True): "heit",
    ("helvetica", True, True): "hebi",
    ("times", False, False): "tiro",
    ("times", True, False): "tibo",
    ("times", False, True): "tiit",
    ("times", True, True): "tibi",
    ("courier", False, False): "cour",
    ("courier", True, False): "cobo",
    ("courier", False, True): "coit",
    ("courier", True, True): "cobi",
}


def classify_family(font_name: str, flags: int) -> str:
    """Map a raw font name + PyMuPDF flags to one of helvetica/times/courier."""
    name = (font_name or "").lower()
    is_mono = bool(flags & FLAG_MONOSPACED) or any(
        k in name for k in ("courier", "mono", "consolas", "menlo", "conso")
    )
    is_serif = bool(flags & FLAG_SERIFED) or any(
        k in name for k in ("times", "georgia", "garamond", "cambria", "minion", "serif")
    )
    if is_mono:
        return "courier"
    if is_serif:
        return "times"
    return "helvetica"


def base14_fontname(family: str, bold: bool, italic: bool) -> str:
    return _BASE14[(family, bool(bold), bool(italic))]


def _color_int_to_rgb01(color: int) -> list[float]:
    r = (color >> 16) & 255
    g = (color >> 8) & 255
    b = color & 255
    return [r / 255.0, g / 255.0, b / 255.0]


def _color01_to_int_tuple(rgb: list[float]) -> tuple[float, float, float]:
    return (float(rgb[0]), float(rgb[1]), float(rgb[2]))


@dataclass
class ExtractedSpan:
    span_id: str
    page_index: int
    bbox: list[float]
    origin: list[float]
    text: str
    font_name: str
    family: str
    size: float
    color: list[float]
    bold: bool
    italic: bool


def extract_spans(pdf_bytes: bytes) -> dict[str, Any]:
    """Return per-page geometry and every text span with real style metadata."""
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        pages_out = []
        for page_index, page in enumerate(doc):
            page_dict = page.get_text("dict")
            spans_out = []
            span_counter = 0
            for block in page_dict.get("blocks", []):
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    for span in line.get("spans", []):
                        text = span.get("text", "")
                        if not text.strip():
                            continue
                        flags = span.get("flags", 0)
                        family = classify_family(span.get("font", ""), flags)
                        span_id = f"p{page_index}_s{span_counter}"
                        span_counter += 1
                        spans_out.append(
                            {
                                "id": span_id,
                                "bbox": list(span["bbox"]),
                                "origin": list(span["origin"]),
                                "text": text,
                                "font_name": span.get("font", ""),
                                "family": family,
                                "size": span.get("size", 0),
                                "color": _color_int_to_rgb01(span.get("color", 0)),
                                "bold": bool(flags & FLAG_BOLD),
                                "italic": bool(flags & FLAG_ITALIC),
                            }
                        )
            pages_out.append(
                {
                    "page_index": page_index,
                    "width": page.rect.width,
                    "height": page.rect.height,
                    "spans": spans_out,
                }
            )
        return {"page_count": len(doc), "pages": pages_out}
    finally:
        doc.close()


def _normalize_font_name(name: str) -> str:
    """Fold naming variants MuPDF surfaces for the *same* font in different
    code paths ("ArialMT" from text extraction vs "Arial Regular" from a
    freshly-built font resource) down to a comparable key.
    """
    if not name:
        return ""
    # strip a PDF subset tag prefix, e.g. "ABCDEF+Calibri"
    if len(name) > 7 and name[6] == "+" and name[:6].isupper() and name[:6].isalpha():
        name = name[7:]
    name = re.sub(r"[^a-z0-9]", "", name.lower())
    for suffix in ("regular", "mt", "ps", "std", "pro", "book"):
        if name.endswith(suffix) and len(name) > len(suffix):
            name = name[: -len(suffix)]
    return name


def _font_xref_map(page: "fitz.Page") -> tuple[dict[str, int], list[int]]:
    """Returns (normalized-name -> xref, list of all font xrefs on the page)."""
    m: dict[str, int] = {}
    all_xrefs: list[int] = []
    for f in page.get_fonts(full=True):
        xref = f[0]
        basefont = f[3] if len(f) > 3 else None
        name = f[4] if len(f) > 4 else None
        all_xrefs.append(xref)
        for candidate in (basefont, name):
            key = _normalize_font_name(candidate or "")
            if key:
                m.setdefault(key, xref)
    return m, all_xrefs


def _embedded_font_bytes(doc: "fitz.Document", xref: int) -> tuple[str, bytes] | None:
    try:
        info = doc.extract_font(xref)
    except Exception:
        return None
    if not info:
        return None
    basename, ext, subtype, content = info[0], info[1], info[2], info[3]
    if not content or ext in ("n/a", "", None):
        return None
    return ext, content


def _font_has_glyphs(font_bytes: bytes, text: str) -> bool:
    try:
        font = fitz.Font(fontbuffer=font_bytes)
    except Exception:
        return False
    for ch in text:
        if ch.isspace():
            continue
        try:
            if font.has_glyph(ord(ch)) == 0:
                return False
        except Exception:
            return False
    return True


@dataclass
class TextEditRequest:
    span_id: str
    new_text: str
    font_size: float | None = None
    color: list[float] | None = None
    bold: bool | None = None
    italic: bool | None = None


def apply_text_edits(pdf_bytes: bytes, edits: list[TextEditRequest]) -> bytes:
    """Re-extract spans from the original bytes (never trust client geometry),
    match each edit to its span by id, and rewrite it in place, reusing the
    original embedded font whenever the new text's glyphs are covered by it.
    """
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        edits_by_id = {e.span_id: e for e in edits}
        by_page: dict[int, list[dict]] = {}

        for page_index, page in enumerate(doc):
            page_dict = page.get_text("dict")
            span_counter = 0
            for block in page_dict.get("blocks", []):
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    for span in line.get("spans", []):
                        text = span.get("text", "")
                        if not text.strip():
                            span_id_candidate = None
                        else:
                            span_id_candidate = f"p{page_index}_s{span_counter}"
                            span_counter += 1
                        if span_id_candidate and span_id_candidate in edits_by_id:
                            by_page.setdefault(page_index, []).append(
                                {"span": span, "edit": edits_by_id[span_id_candidate]}
                            )

        for page_index, items in by_page.items():
            page = doc[page_index]
            xref_map, all_font_xrefs = _font_xref_map(page)

            for item in items:
                rect = fitz.Rect(item["span"]["bbox"])
                page.add_redact_annot(rect, fill=(1, 1, 1))
            page.apply_redactions()

            for item in items:
                span = item["span"]
                edit = item["edit"]
                flags = span.get("flags", 0)
                orig_bold = bool(flags & FLAG_BOLD)
                orig_italic = bool(flags & FLAG_ITALIC)
                want_bold = edit.bold if edit.bold is not None else orig_bold
                want_italic = edit.italic if edit.italic is not None else orig_italic
                fontsize = edit.font_size if edit.font_size is not None else span.get("size", 12)
                color = (
                    _color01_to_int_tuple(edit.color)
                    if edit.color is not None
                    else _color01_to_int_tuple(_color_int_to_rgb01(span.get("color", 0)))
                )
                origin = fitz.Point(span["origin"][0], span["origin"][1])

                fontname_used = None
                fontbuffer_used = None
                if want_bold == orig_bold and want_italic == orig_italic:
                    xref = xref_map.get(_normalize_font_name(span.get("font", "")))
                    if xref is None and len(all_font_xrefs) == 1:
                        # Only one font resource on the page: MuPDF's naming
                        # for it can differ between code paths, but there's
                        # nothing else it could be.
                        xref = all_font_xrefs[0]
                    if xref:
                        embedded = _embedded_font_bytes(doc, xref)
                        if embedded and _font_has_glyphs(embedded[1], edit.new_text):
                            fontbuffer_used = embedded[1]
                            fontname_used = f"F{item['edit'].span_id}"

                if fontname_used:
                    page.insert_font(fontname=fontname_used, fontbuffer=fontbuffer_used)
                else:
                    family = classify_family(span.get("font", ""), flags)
                    fontname_used = base14_fontname(family, want_bold, want_italic)

                page.insert_text(
                    origin,
                    edit.new_text,
                    fontsize=fontsize,
                    fontname=fontname_used,
                    color=color,
                    render_mode=0,
                )

        out = doc.tobytes(garbage=3, deflate=True)
        return out
    finally:
        doc.close()
