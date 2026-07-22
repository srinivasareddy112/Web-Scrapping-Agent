# Research Desk

Research Desk is a local, source-grounded research workspace. Ingest public HTML pages, keep them in a local SQLite knowledge base, and ask questions against the relevant evidence.

## Features

- Public-page ingestion with SSRF protections, redirect limits, HTML-only checks, and response-size limits
- Readable-text extraction and SQLite full-text search over overlapping source chunks
- Gemini answers with source-grounding instructions, or a deterministic offline `local` mode
- Query planning, source summaries and quality signals, citations, evidence checks, comparisons, contradiction analysis, and report modes
- LangGraph state graphs for ingestion and research, with explicit conditional routing when evidence is missing
- Local source management through a responsive FastAPI UI

## Setup

```bash
python -m venv .venv
.venv\Scripts\activate  # Windows
pip install -r requirements.txt
```

Create `.env` with either Gemini access or local mode:

```env
GEMINI_API_KEY=your_key
GEMINI_MODEL=gemini-2.5-flash
# Or: LLM_PROVIDER=local
```

Run the app:

```bash
uvicorn app.main:app --reload
```

Open `http://127.0.0.1:8000`.

## API

- `POST /ingest` with `{"url": "https://..."}`
- `POST /research` with `{"topic": "...", "mode": "quick"}`. Modes: `quick`, `verified`, `compare`, `contradictions`, `report`, and `deep`.
- `POST /plan` previews the deterministic question plan.
- `GET /workflows` returns Mermaid diagrams of the compiled LangGraph workflows.
- `GET /documents`, `DELETE /documents/{id}`, `POST /reset`, and `GET /health`

## Tests

```bash
python -m unittest discover -s tests -v
```

## Deployment note

This project is designed for one trusted local user. Before exposing it publicly, add authentication and authorization for source deletion/reset, persistent rate limiting, monitoring, and a production database strategy.

## Agent workflow

The app uses focused LLM-assisted agents coordinated by LangGraph state graphs: ingestion, source analysis, query planning, retrieval, citation/verification, and response. Each agent validates structured LLM output against a deterministic fallback, which also enables fully local mode. Live web discovery is intentionally left disabled until a trusted search API is configured.
