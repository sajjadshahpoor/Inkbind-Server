# Inkbind Server — backend

Backend for the frontend in [../web](../web). It exists for one reason: style-preserving text edits
that the client-side app can't do on its own. (Note: [Inkbind](https://github.com/sajjadshahpoor/Inkbind)
is a separate, purely client-side project and does not use this server — this backend pairs only with
the copy of the app under `../web` in this repo.)

## Why a server for this

Inkbind's PDF tools run entirely in the browser. That works well for merging, splitting, converting,
and adding new annotations. It falls short for one specific thing: **editing text that's already in
the PDF while keeping its exact font, weight, and style.** A browser can't reliably read the actual
embedded font program out of a PDF and reuse it — the best it can do is guess which of ~3 generic
fonts looks closest and redraw with that.

This server uses [PyMuPDF](https://pymupdf.readthedocs.io/) to:
1. Extract the real font (and, where embedded, the actual font file bytes) behind each run of text.
2. Redact the original glyphs (a true removal, not a whiteout rectangle).
3. Re-embed that same font and draw the replacement text with it.

If the new text needs a character that isn't in the original font's glyph subset (embedded fonts are
usually subsetted to only the characters the document actually uses), it falls back to the closest of
the 14 standard PDF fonts based on the run's detected weight/slant/serif — never silently drops glyphs.

Everything else (merge, split, convert, signatures, whiteout, drawings, forms) still runs client-side
and is untouched by this server.

## License note

This server depends on **PyMuPDF, which is AGPL-3.0** (or requires a paid commercial license from
Artifex for closed-source use). Keep that in mind before deploying this as part of a closed-source
product — see https://mupdf.com/licensing/ for details.

## API

- `GET /api/health`
- `POST /api/edit/extract-spans` — multipart `file` (PDF). Returns per-page text spans with bbox,
  text, detected font family, size, color, bold/italic.
- `POST /api/edit/apply-text-edits` — multipart `file` (the *original* PDF) + `edits` (JSON array of
  `{span_id, new_text, font_size?, color?, bold?, italic?}`). Returns the edited PDF.

Span ids from `extract-spans` are re-derived server-side from the uploaded PDF's own text content when
applying edits (not trusted from the client), so `apply-text-edits` must be called with the same
original file that was extracted from.

## Run locally

```bash
cd server
python -m venv .venv
.venv/Scripts/activate        # Windows
# source .venv/bin/activate   # macOS/Linux
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```

Server comes up at `http://localhost:8000`. Interactive API docs at `http://localhost:8000/docs`.

By default CORS is wide open (`*`) for local development. Set `INKBIND_CORS_ORIGINS` to a
comma-separated list of allowed origins before deploying anywhere public.

## Known limitations

- Redaction fills the original text's bounding box with white. Text on a non-white background will
  leave a visible white patch.
- Only straightforward left-to-right single-line spans are handled well; complex layouts (rotated
  text, vertical writing, heavy kerning/justification) may not re-flow perfectly.
- This is a dev scaffold: no auth, no rate limiting, no persistent storage (uploaded PDFs are only
  ever held in memory for the duration of a request).
