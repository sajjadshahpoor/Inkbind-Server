# Inkbind Server

Full-stack version of the Inkbind PDF toolkit: the client-side app plus the one backend feature it
needs — style-preserving edits to text that's already in a PDF.

- [`web/`](web/) — the app itself (merge, split, convert, compress, edit & sign). Static HTML/CSS/JS,
  no build step. Every tool runs entirely in the browser except editing existing text, which calls the
  backend below.
- [`server/`](server/) — FastAPI + PyMuPDF backend used only by the existing-text-editing feature. See
  [server/README.md](server/README.md) for why it exists and how it works.

## Run it

```bash
# backend
cd server
python -m venv .venv && .venv/Scripts/activate   # Windows; use source .venv/bin/activate elsewhere
pip install -r requirements.txt
uvicorn main:app --reload --port 8000

# frontend, in another terminal
cd web
python -m http.server 5500
```

Open `http://localhost:5500`. The editor talks to the backend at `http://localhost:8000` by default
(override via `window.INKBIND_SERVER_URL` before `edit.js` loads). If the backend isn't running,
existing-text editing still works, just without the exact-font-matching upgrade.
