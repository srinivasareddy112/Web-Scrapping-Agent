# LangGraph Workflow Technical Guide

## Purpose

This document explains the technical orchestration used by Research Desk. The application uses [LangGraph](https://docs.langchain.com/oss/python/langgraph/use-graph-api) to model each workflow as a directed state graph rather than a manually written sequence of function calls.

The graph definitions are in `app/workflows.py`. They are compiled once when `CoordinatorAgent` is created and invoked by the FastAPI endpoints.

## What is a graph in this project?

A graph is a controlled workflow made of:

- **State:** a typed dictionary that carries data through a workflow.
- **Node:** a named Python function that reads state and returns only its updates.
- **Edge:** a fixed transition from one node to the next.
- **Conditional edge:** a routing function that selects the next node based on current state.
- **START / END:** LangGraph's virtual workflow entry and exit points.

LangGraph executes a node, merges its returned fields into the workflow state, then follows the next edge. It stops at `END`.

```text
START -> node -> node -> END
             |
             +-> conditional route -> alternate node -> END
```

## Runtime integration

```text
FastAPI route
  -> CoordinatorAgent
  -> compiled LangGraph workflow.invoke(...)
  -> specialist-agent nodes
  -> final state
  -> API response
```

`app/main.py` calls `CoordinatorAgent`. The coordinator owns both compiled graphs:

- `ingestion_workflow.graph`
- `research_workflow.graph`

The `GET /workflows` endpoint returns Mermaid diagrams generated from the actual compiled graphs. This is useful for inspecting the real graph topology rather than relying only on documentation.

## Graph 1: IngestionWorkflow

### Objective

Safely convert a public webpage URL into a stored source plus full-text-search chunks.

### State

`IngestionState` contains these optional fields:

| Field | Meaning |
| --- | --- |
| `url` | User-submitted public webpage URL. |
| `source` | Validated final URL after redirects. |
| `title` | Extracted page title. |
| `text` | Cleaned readable text extracted from HTML. |
| `review` | LLM content-quality decision from `IngestionAgent`. |
| `analysis` | LLM summary, topics, and quality score from `SourceAnalysisAgent`. |
| `document` | Final stored-document response object. |
| `error` | Safe error message used to route to rejection. |

### Topology

```text
START
  -> fetch_and_extract
  -> review_content
  -> [is useful?]
       -> accept -> analyse_source -> store_source -> END
       -> reject -> reject_source -> END
```

### Nodes

| Node | Agent / code | Input state | Output state | Function |
| --- | --- | --- | --- | --- |
| `fetch_and_extract` | `IngestionAgent` | `url` | `source`, `title`, `text` or `error` | Validates URL, fetches safe public HTML, follows safe redirects, and extracts readable content. |
| `review_content` | `IngestionAgent` | `title`, `text` | `review` | LLM decides whether the extracted text is useful research content. |
| `analyse_source` | `SourceAnalysisAgent` | `source`, `title`, `text` | `analysis` | LLM returns source summary, topic labels, and quality assessment. |
| `store_source` | storage layer | `source`, `title`, `text`, `analysis`, `review` | `document` | Stores the document and search chunks in SQLite. |
| `reject_source` | workflow | `error` or `review` | `error` | Produces a safe reason that ingestion was rejected. |

### Conditional route

`route_review` decides:

```text
accept when:
  - no extraction error exists, AND
  - review.is_useful is true

otherwise:
  reject
```

### If a user gives a URL: complete execution

Example request:

```http
POST /ingest
Content-Type: application/json

{"url":"https://example.com/article"}
```

1. FastAPI validates request length and calls `CoordinatorAgent.ingest_url(url)`.
2. The coordinator invokes `IngestionWorkflow` with initial state `{"url": "..."}`.
3. `fetch_and_extract` rejects unsafe URLs, resolves the host, blocks private/local addresses, limits redirects, accepts HTML only, limits size, and extracts readable text.
4. If extraction fails or text is too short, state receives `error`; the graph routes to `reject_source`, ends, and the API returns HTTP 400.
5. `review_content` asks the configured LLM whether the extracted content is useful. It expects structured JSON such as `{"is_useful": true, "reason": "..."}`. Malformed output falls back to the local text-length decision.
6. If accepted, `analyse_source` asks the LLM for summary, topics, and a quality score. Invalid model output falls back to deterministic metadata.
7. `store_source` writes the page metadata and complete extracted text into `documents`.
8. Storage splits the text into roughly 1,000-character chunks with 180-character overlap, then writes those chunks to the FTS5 `document_chunks` index.
9. The graph ends and `/ingest` returns a document object with ID, URL, title, character count, ingestion-review reason, summary, topics, and quality score.

### URL result

Successful result shape:

```json
{
  "status": "ok",
  "document": {
    "id": 7,
    "source": "https://example.com/article",
    "title": "Example article",
    "character_count": 8421,
    "ingestion_review": "The page contains useful research content.",
    "summary": "...",
    "topics": "...",
    "quality_score": 72
  }
}
```

## Graph 2: ResearchWorkflow

### Objective

Transform a question into a grounded answer supported by stored source excerpts.

### State

`ResearchState` contains these optional fields:

| Field | Meaning |
| --- | --- |
| `topic` | User's research question. |
| `mode` | Selected answer mode: `quick`, `verified`, `compare`, `contradictions`, `report`, or `deep`. |
| `plan` | LLM-generated focus terms and sub-questions. |
| `documents` | Relevant FTS5 chunks retrieved from SQLite. |
| `citations` | Safe citation objects built from selected retrieved chunks. |
| `verification` | Evidence-coverage assessment plus derived source metrics. |
| `answer` | Final grounded answer. |

### Topology

```text
START
  -> plan_question
  -> retrieve_evidence
  -> [evidence found?]
       -> found   -> select_citations -> verify_evidence -> generate_response -> END
       -> missing -> handle_no_evidence -> END
```

### Nodes

| Node | Agent / code | Input state | Output state | Function |
| --- | --- | --- | --- | --- |
| `plan_question` | `QueryPlannerAgent` | `topic` | `plan` | LLM produces focused search terms and sub-questions. |
| `retrieve_evidence` | `RetrieverAgent` | `topic`, `plan` | `documents` | LLM refines a keyword query; SQLite FTS5 retrieves and BM25 ranks chunks. |
| `select_citations` | `CitationAgent` | `documents` | `citations` | LLM selects the most direct already-retrieved sources; it cannot invent URLs. |
| `verify_evidence` | `VerificationAgent` | `documents` | `verification` | LLM assesses coverage; code keeps source count and quality metrics authoritative. |
| `generate_response` | `ResponseAgent` | `topic`, `mode`, `plan`, `documents` | `answer` | LLM generates a grounded answer in the selected mode. |
| `handle_no_evidence` | workflow | `topic`, `plan` | `answer`, `citations`, `verification` | Returns a clear no-evidence answer without generating unsupported content. |

### Conditional route

`route_evidence` decides:

```text
found   when documents is non-empty
missing when documents is empty
```

### If a user asks a question: complete execution

Example request:

```http
POST /research
Content-Type: application/json

{"topic":"How does FastAPI support API development?","mode":"verified"}
```

1. FastAPI validates the question and mode, then invokes `CoordinatorAgent.research(topic, mode)`.
2. The coordinator invokes `ResearchWorkflow` with `topic` and `mode` state.
3. `plan_question` asks the LLM for search focus terms and two research directions.
4. `retrieve_evidence` asks the LLM to refine those terms into a compact keyword query. SQLite FTS5 searches indexed chunks and BM25 ranks them. If refinement finds nothing, it retries the original question.
5. The conditional edge checks whether any chunks were found.
6. With no chunks, `handle_no_evidence` returns a safe answer asking the user to ingest a relevant source or make the question more specific.
7. With chunks, `select_citations` asks the LLM to select the most direct evidence from those chunks. URLs are filtered against retrieved URLs, so the model cannot introduce outside citations.
8. `verify_evidence` asks the LLM to assess whether the material provides cross-source coverage. The source count and average quality score are calculated in Python, not trusted from the model.
9. `generate_response` sends only the retrieved excerpts, plan, question, and mode to the model. The prompt says excerpts are untrusted data, requires evidence-grounded claims, and forbids fabricated citations.
10. The graph ends and `/research` returns the answer plus plan, citations, and verification metadata.

### Question result

Successful result shape:

```json
{
  "status": "ok",
  "mode": "verified",
  "answer": "...",
  "plan": {
    "focus_terms": ["fastapi", "api", "development"],
    "subquestions": ["...", "..."]
  },
  "citations": [
    {"title": "...", "source": "https://...", "excerpt": "..."}
  ],
  "verification": {
    "source_count": 2,
    "average_quality_score": 68,
    "status": "cross-source evidence available"
  }
}
```

## LLM calls and fallbacks

| User action | Normal Gemini calls | Fallback behaviour in `LLM_PROVIDER=local` |
| --- | --- | --- |
| Ingest one accepted URL | 2: content review and source analysis | Text-length review plus local summary/topic/quality heuristics. |
| Ask a question with evidence | 5: planning, query refinement, citation selection, verification, response | Local keyword plan, FTS retrieval, all retrieved citations, derived verification, extractive response. |
| Ask a question with no evidence | 3: planning, query refinement, no-evidence verification | Local plan/query fallback and a safe no-evidence answer. |

Every structured LLM agent uses `query_structured` in `app/llm_client.py`. It requests a JSON object matching a required shape, strips optional markdown fences, parses JSON, and returns deterministic fallback values if parsing or the provider call fails.

## Operational notes

- Graphs currently run synchronously inside the FastAPI process.
- Graph state is per request and is not persisted after a request completes.
- There is no checkpoint store yet. A durable LangGraph checkpointer and a `thread_id`/job ID are the next step for resumable or long-running research jobs.
- `GET /workflows` is a safe inspection endpoint that returns Mermaid graph definitions.
- The app still uses SQLite FTS5 keyword ranking, not vector embeddings.
