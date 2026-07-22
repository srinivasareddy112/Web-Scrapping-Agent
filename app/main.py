import logging
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.agents import CoordinatorAgent, IngestionError
from app.llm_client import LLMClientError
from app.storage import clear_documents, delete_document, get_document_summaries, init_db

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
app = FastAPI(title="Research Desk", version="1.0.0")
init_db()
coordinator = CoordinatorAgent()
static_dir = Path(__file__).resolve().parent / "static"
app.mount("/static", StaticFiles(directory=static_dir), name="static")


class IngestRequest(BaseModel):
    url: str = Field(min_length=8, max_length=2_048)


class ResearchRequest(BaseModel):
    topic: str = Field(min_length=3, max_length=500)
    mode: str = Field(default="quick", max_length=30)


RESEARCH_MODES = {"quick", "verified", "compare", "contradictions", "report", "deep"}


@app.get("/", response_class=HTMLResponse)
def root():
    return HTMLResponse((static_dir / "index.html").read_text(encoding="utf-8"))


@app.get("/health")
def health():
    return {"status": "ok", "message": "Research Desk is ready."}


@app.get("/documents")
def documents():
    return {"status": "ok", "documents": get_document_summaries()}


@app.get("/agents")
def agents():
    return {"status": "ok", "agents": coordinator.agent_list()}


@app.get("/workflows")
def workflows():
    return {"status": "ok", "framework": "LangGraph", "diagrams": coordinator.workflow_diagrams()}


@app.post("/plan")
def plan(request: ResearchRequest):
    return {"status": "ok", "plan": coordinator.planner.plan(request.topic.strip())}


@app.get("/discover")
def discover():
    raise HTTPException(
        status_code=501,
        detail="Web discovery is ready for a search-provider integration. Configure a trusted search API before enabling it.",
    )


@app.delete("/documents/{document_id}")
def remove_document(document_id: int):
    if not delete_document(document_id):
        raise HTTPException(status_code=404, detail="Document not found")
    return {"status": "ok", "message": "Source removed."}


@app.post("/ingest")
def ingest(request: IngestRequest):
    try:
        return {"status": "ok", "document": coordinator.ingest_url(request.url)}
    except IngestionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception:
        logger.exception("Unexpected ingestion failure")
        raise HTTPException(status_code=502, detail="The source could not be ingested. Please try another public page.")


@app.post("/research")
def research(request: ResearchRequest):
    mode = request.mode.lower().strip()
    if mode not in RESEARCH_MODES:
        raise HTTPException(status_code=422, detail="Unsupported research mode.")
    try:
        return {"status": "ok", **coordinator.research(request.topic.strip(), mode)}
    except LLMClientError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception:
        logger.exception("Unexpected research failure")
        raise HTTPException(status_code=500, detail="Research could not be completed. Please try again.")


@app.post("/reset")
def reset():
    clear_documents()
    return {"status": "ok", "message": "Knowledge base has been cleared."}
