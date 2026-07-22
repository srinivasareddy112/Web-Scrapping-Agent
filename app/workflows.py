"""LangGraph workflows that orchestrate the Research Desk specialist agents."""

from typing import Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph

from app.agents import (
    CitationAgent,
    IngestionAgent,
    IngestionError,
    QueryPlannerAgent,
    ResponseAgent,
    RetrieverAgent,
    SourceAnalysisAgent,
    VerificationAgent,
)
from app.storage import save_document


class IngestionState(TypedDict, total=False):
    url: str
    source: str
    title: str
    text: str
    review: dict[str, Any]
    analysis: dict[str, Any]
    document: dict[str, Any]
    error: str


class ResearchState(TypedDict, total=False):
    topic: str
    mode: str
    plan: dict[str, Any]
    documents: list[dict[str, Any]]
    citations: list[dict[str, Any]]
    verification: dict[str, Any]
    answer: str


class IngestionWorkflow:
    """A stateful LangGraph pipeline for safely accepting a source."""

    def __init__(self, ingestion: IngestionAgent, source_analysis: SourceAnalysisAgent):
        self.ingestion = ingestion
        self.source_analysis = source_analysis
        self.graph = self._build().compile()

    def _build(self) -> StateGraph:
        workflow = StateGraph(IngestionState)
        workflow.add_node("fetch_and_extract", self.fetch_and_extract)
        workflow.add_node("review_content", self.review_content)
        workflow.add_node("analyse_source", self.analyse_source)
        workflow.add_node("store_source", self.store_source)
        workflow.add_node("reject_source", self.reject_source)
        workflow.add_edge(START, "fetch_and_extract")
        workflow.add_edge("fetch_and_extract", "review_content")
        workflow.add_conditional_edges("review_content", self.route_review, {"accept": "analyse_source", "reject": "reject_source"})
        workflow.add_edge("analyse_source", "store_source")
        workflow.add_edge("store_source", END)
        workflow.add_edge("reject_source", END)
        return workflow

    def fetch_and_extract(self, state: IngestionState) -> dict:
        source, html = self.ingestion.fetch_url(state["url"])
        text = self.ingestion.extract_text(html)
        title = self.ingestion.extract_title(html)
        if len(text) < 80:
            return {"error": "The page did not contain enough readable article text."}
        return {"source": source, "title": title, "text": text}

    def review_content(self, state: IngestionState) -> dict:
        if state.get("error"):
            return {}
        return {"review": self.ingestion.review_extraction(state["title"], state["text"])}

    def route_review(self, state: IngestionState) -> Literal["accept", "reject"]:
        return "accept" if not state.get("error") and state.get("review", {}).get("is_useful") else "reject"

    def analyse_source(self, state: IngestionState) -> dict:
        return {"analysis": self.source_analysis.analyze(state["source"], state["title"], state["text"])}

    def store_source(self, state: IngestionState) -> dict:
        analysis = state["analysis"]
        document_id = save_document(state["source"], state["title"], state["text"], **analysis)
        return {
            "document": {
                "id": document_id,
                "source": state["source"],
                "title": state["title"],
                "character_count": len(state["text"]),
                "ingestion_review": state["review"]["reason"],
                **analysis,
            }
        }

    def reject_source(self, state: IngestionState) -> dict:
        return {"error": state.get("error") or "The page does not appear to contain useful research content."}

    def invoke(self, url: str) -> dict:
        result = self.graph.invoke({"url": url})
        if result.get("error"):
            raise IngestionError(result["error"])
        return result["document"]


class ResearchWorkflow:
    """LangGraph state graph for planned, evidence-grounded research."""

    def __init__(self, planner: QueryPlannerAgent, retriever: RetrieverAgent, citations: CitationAgent, verifier: VerificationAgent, responder: ResponseAgent):
        self.planner = planner
        self.retriever = retriever
        self.citations = citations
        self.verifier = verifier
        self.responder = responder
        self.graph = self._build().compile()

    def _build(self) -> StateGraph:
        workflow = StateGraph(ResearchState)
        workflow.add_node("plan_question", self.plan_question)
        workflow.add_node("retrieve_evidence", self.retrieve_evidence)
        workflow.add_node("select_citations", self.select_citations)
        workflow.add_node("verify_evidence", self.verify_evidence)
        workflow.add_node("generate_response", self.generate_response)
        workflow.add_node("handle_no_evidence", self.handle_no_evidence)
        workflow.add_edge(START, "plan_question")
        workflow.add_edge("plan_question", "retrieve_evidence")
        workflow.add_conditional_edges("retrieve_evidence", self.route_evidence, {"found": "select_citations", "missing": "handle_no_evidence"})
        workflow.add_edge("select_citations", "verify_evidence")
        workflow.add_edge("verify_evidence", "generate_response")
        workflow.add_edge("generate_response", END)
        workflow.add_edge("handle_no_evidence", END)
        return workflow

    def plan_question(self, state: ResearchState) -> dict:
        return {"plan": self.planner.plan(state["topic"])}

    def retrieve_evidence(self, state: ResearchState) -> dict:
        return {"documents": self.retriever.retrieve(state["topic"], state["plan"])}

    def route_evidence(self, state: ResearchState) -> Literal["found", "missing"]:
        return "found" if state.get("documents") else "missing"

    def select_citations(self, state: ResearchState) -> dict:
        return {"citations": self.citations.build(state["documents"])}

    def verify_evidence(self, state: ResearchState) -> dict:
        return {"verification": self.verifier.assess(state["documents"])}

    def generate_response(self, state: ResearchState) -> dict:
        return {"answer": self.responder.answer(state["topic"], state["documents"], state["mode"], state["plan"])}

    def handle_no_evidence(self, state: ResearchState) -> dict:
        return {
            "answer": "No relevant evidence was found. Ingest a suitable source or ask a more specific question.",
            "citations": [],
            "verification": self.verifier.assess([]),
        }

    def invoke(self, topic: str, mode: str) -> dict:
        result = self.graph.invoke({"topic": topic, "mode": mode})
        return {
            "answer": result["answer"],
            "mode": mode,
            "plan": result["plan"],
            "citations": result["citations"],
            "verification": result["verification"],
        }

