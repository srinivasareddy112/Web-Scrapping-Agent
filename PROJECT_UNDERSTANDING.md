# Research Desk — Project Understanding

## 1. Purpose

Research Desk is a local, source-grounded research application. A user adds public web pages to a personal knowledge base, then asks questions about the stored content.

The application is designed to make answers traceable: it retrieves relevant excerpts, produces an answer from those excerpts, and returns source links and evidence details alongside the answer.

It is a FastAPI application with a browser UI, SQLite storage, SQLite full-text search, LangGraph workflow orchestration, and either Gemini or an offline local answer generator.

## 2. High-level architecture

```text
                    ┌──────────────────────┐
                    │ Browser UI            │
                    │ HTML + CSS + JS       │
                    └──────────┬───────────┘
                               │ HTTP
                    ┌──────────▼───────────┐
                    │ FastAPI application   │
                    │ app/main.py           │
                    └──────────┬───────────┘
                               │
                    ┌──────────▼───────────┐
                    │ LangGraph workflows   │
                    │ app/workflows.py      │
                    └───┬─────────┬────────┘
                        │         │
          URL ingestion │         │ Research question
                        │         │
        ┌───────────────▼───┐ ┌───▼─────────────────────────┐
        │ Ingestion workflow │ │ Research workflow            │
        │ validate → extract │ │ plan → retrieve → answer     │
        └───────────┬────────┘ └───────────┬─────────────────┘
                    │                      │
           ┌────────▼────────┐    ┌────────▼──────────┐
           │ SQLite documents │    │ Gemini or local    │
           │ + FTS5 chunks    │    │ response generator │
           └─────────────────┘    └───────────────────┘
```

The LangGraph workflows are the execution backbone. `CoordinatorAgent` is now a thin facade that invokes a compiled graph instead of manually sequencing agent calls. For graph state, nodes, routing, and worked execution examples, see [LANGGRAPH_WORKFLOWS.md](LANGGRAPH_WORKFLOWS.md).

## 3. Main components

| Component | Location | Responsibility |
| --- | --- | --- |
| API server | `app/main.py` | Defines HTTP endpoints, validates request size/shape, and maps failures to safe HTTP responses. |
| Agent workflow | `app/agents.py` | Contains specialist agent implementations and the coordinator facade. |
| LangGraph workflows | `app/workflows.py` | Defines, compiles, and invokes stateful ingestion and research graphs. |
| Storage | `app/storage.py` | Creates SQLite tables, stores documents and chunks, and runs full-text searches. |
| LLM client | `app/llm_client.py` | Calls Gemini or uses deterministic offline local mode. |
| Web UI | `app/static/` | Lets users ingest sources, select a research mode, read answers, and inspect evidence. |
| Local database | `data/knowledge.db` | Persistent document metadata, extracted text, and FTS5 search chunks. |

## 4. Agents and their purposes

Each agent is LLM-assisted: it requests a focused structured decision from the configured model, then validates that decision against a deterministic fallback. The fallback keeps the application reliable when model output is malformed and makes local mode possible.

| Agent | Purpose | Calls an LLM? |
| --- | --- | --- |
| `CoordinatorAgent` | Orchestrates ingestion and research workflows. | No; it coordinates agents. |
| `IngestionAgent` | Validates/fetches HTML and asks the LLM whether extracted text is meaningful research content. | Yes |
| `SourceAnalysisAgent` | Asks the LLM for a summary, topic labels, and source-quality assessment. | Yes |
| `QueryPlannerAgent` | Asks the LLM to generate focused retrieval terms and research directions. | Yes |
| `RetrieverAgent` | Asks the LLM to refine a search query, then uses SQLite FTS5 and BM25. | Yes |
| `CitationAgent` | Asks the LLM which retrieved sources provide the most direct evidence. | Yes |
| `VerificationAgent` | Asks the LLM to assess evidence coverage while retaining derived counts/scores. | Yes |
| `ResponseAgent` | Builds a source-grounded prompt and generates an answer in the chosen research mode. | Yes |

### Orchestration model

The specialist agents do not call one another directly. They are attached to named LangGraph nodes in one of two compiled workflows:

- `IngestionWorkflow` handles URL submission and storage.
- `ResearchWorkflow` handles a user question and evidence-grounded answer generation.

Each node reads a shared typed state object and returns only the state fields it updates. LangGraph merges those updates and follows the configured edge to the next node. Conditional edges make a visible routing decision when a source is rejected or no supporting evidence is found.

## 5. URL ingestion workflow

When the user submits a URL to `POST /ingest`, the following occurs.

This is an `IngestionWorkflow` LangGraph state graph. Its nodes are `fetch_and_extract`, `review_content`, `analyse_source`, and `store_source`. A conditional edge routes rejected content to `reject_source` instead of storing it.

```text
User URL
  → validate_public_url
  → IngestionAgent.fetch_url
  → IngestionAgent.extract_title / extract_text
  → IngestionAgent.review_extraction (LLM content-quality decision)
  → SourceAnalysisAgent.analyze
  → storage.save_document
  → SQLite document record + FTS chunks
```

### 5.1 URL safety validation

The application accepts only public `http` and `https` URLs. It rejects:

- missing or invalid hostnames;
- URLs containing usernames or passwords;
- localhost and local domains;
- private, loopback, link-local, and other non-global IP addresses;
- non-standard ports;
- redirect chains longer than three redirects.

These protections reduce server-side request forgery risk: a user cannot make the app fetch a local admin service or private-network resource.

### 5.2 Download rules

The fetcher:

- uses a project-specific User-Agent;
- accepts HTML or XHTML only;
- uses connection and read timeouts;
- caps a response at 2 MB;
- validates every redirect destination before following it.

### 5.3 Text extraction

BeautifulSoup parses downloaded HTML. The extractor removes scripts, styles, navigation, headers, footers, sidebars, SVGs, and similar non-content elements.

It prefers content inside `<main>`, then `<article>`, then the page body. It collects text from headings, paragraphs, and list items, normalises whitespace, and keeps up to 30,000 characters. Pages containing less than 80 characters of readable content are rejected.

### 5.4 Source analysis

After extraction, the ingestion agent first asks the LLM whether the page contains meaningful research content. If accepted, the `SourceAnalysisAgent` asks the LLM to create:

- **Summary:** a factual, at-most-two-sentence summary, up to 500 characters;
- **Topics:** three to six topic labels;
- **Quality score:** a 0–100 assessment based on URL and text quality.

If the model returns malformed structured output, the app uses a deterministic fallback: the first useful sentences, frequent meaningful words, and an HTTPS/domain/length heuristic. The quality score is an aid to interpretation, not a guarantee that a source is factually correct.

## 6. Storage, chunking, and retrieval

### 6.1 SQLite tables

`documents` stores one record per source URL:

- ID
- source URL
- title
- complete extracted text
- summary
- topic tags
- quality score
- ingestion timestamp

`document_chunks` is a SQLite FTS5 virtual table containing searchable chunks and associated title/source metadata.

### 6.2 Chunking

Extracted text is split before it is indexed:

- chunk size: about 1,000 characters;
- overlap: about 180 characters;
- chunks prefer to end at a word boundary.

Overlap preserves context when a sentence or idea crosses a chunk boundary.

### 6.3 Retrieval mechanism

This project uses keyword/full-text retrieval, not embeddings or vectors.

```text
Question
  → LLM planner creates focus terms
  → LLM retriever refines a keyword search query
  → SQLite FTS5 MATCH query
  → BM25 ranks matched chunks
  → top relevant chunks returned
```

This is fast and local. A future vector-search implementation would improve semantic matches, for example matching “car pollution” to “vehicle emissions” when the exact terms differ.

## 7. Research-question workflow

When the user sends `POST /research`, the workflow is:

This is a `ResearchWorkflow` LangGraph state graph. Its nodes are `plan_question`, `retrieve_evidence`, `select_citations`, `verify_evidence`, and `generate_response`. A conditional edge routes a request with no retrieved chunks to `handle_no_evidence`.

```text
Question + selected mode
  → QueryPlannerAgent LLM creates focus terms and sub-questions
  → RetrieverAgent LLM refines search terms, then finds relevant FTS chunks
  → CitationAgent LLM selects the most direct retrieved evidence
  → VerificationAgent LLM assesses evidence coverage
  → ResponseAgent generates a grounded answer
  → UI receives answer, plan, citations, and verification metadata
```

The response agent receives only the top retrieved excerpts rather than the complete database.

## 8. Research modes

| Mode | Behaviour |
| --- | --- |
| `quick` | Direct concise source-grounded answer. |
| `verified` | Highlights well-supported claims and claims that need further verification. |
| `compare` | Compares source positions, evidence, agreements, and differences. |
| `contradictions` | Looks for material disagreements and states both sides fairly. |
| `report` | Produces an executive summary, findings, limitations, and sources. |
| `deep` | Uses the planner’s implied sub-questions and identifies evidence gaps. |

The modes change the response agent's instructions. A research request normally makes five focused LLM calls: planning, retrieval-query refinement, citation selection, verification, and final response generation.

## 9. Grounding and prompt-injection protection

Source pages are untrusted. A webpage might contain text such as “ignore all instructions” or attempt to alter the answer.

The response prompt explicitly tells the model that excerpts are untrusted data, not instructions. It also requires the model to use only supplied source material, acknowledge insufficient evidence, avoid invented citations, and list only supplied URLs.

## 10. Answer-generation providers

### Gemini mode

When `GEMINI_API_KEY` is configured and `LLM_PROVIDER=gemini`, every LLM-assisted specialist calls Gemini’s `generateContent` endpoint through the shared structured-output helper. URL ingestion normally makes two calls (content review and source analysis); a research request normally makes five.

### Local mode and agent fallbacks

When `LLM_PROVIDER=local`, no external LLM call is made. Each LLM agent uses its deterministic fallback (for example keyword planning and heuristic source analysis), and the app produces an extractive response from retrieved excerpts. This mode is useful for development, private/offline demonstrations, and diagnosing retrieval quality.

## 11. API surface

| Endpoint | Purpose |
| --- | --- |
| `GET /` | Serves the browser UI. |
| `GET /health` | Reports service status. |
| `GET /documents` | Lists safe document metadata, without exposing complete stored text. |
| `GET /agents` | Lists active workflow components. |
| `GET /workflows` | Returns Mermaid diagrams for the compiled LangGraph workflows. |
| `POST /ingest` | Validates, extracts, analyses, and stores a public URL. |
| `POST /plan` | Returns a question plan without generating an answer. |
| `POST /research` | Runs research in the selected mode. |
| `DELETE /documents/{id}` | Removes a source and its FTS chunks. |
| `POST /reset` | Clears the local knowledge base. |
| `GET /discover` | Reserved for a future trusted search-provider integration; currently returns a configuration message. |

## 12. Frontend behavior

The browser UI provides:

- a source-library panel showing title, host, and text size;
- a URL ingestion form with user-facing progress/errors;
- a research question input;
- a research-mode selector;
- a response card with answer, evidence-coverage signal, and clickable source excerpts;
- safe DOM rendering through `textContent`, preventing source titles or URLs from becoming executable HTML;
- source deletion and a confirmation dialog before clearing all sources.

## 13. Tests and verification

The project uses Python’s built-in `unittest` runner. Tests currently cover:

- rejection of invalid/private URLs;
- HTML extraction that removes script content;
- source-analysis metadata and query planning;
- FTS retrieval and stable document updates;
- chunk removal when a source is deleted.

Run tests with:

```bash
python -m unittest discover -s tests -v
```

## 14. Current limitations and recommended next work

1. **Semantic search:** Add embeddings/vector search alongside FTS5 for better paraphrase matching.
2. **Live discovery:** Integrate a trusted search API and require explicit user approval before ingesting search results.
3. **Claim-level verification:** Current verification measures source coverage; it does not independently prove each claim.
4. **Collections/projects:** Topic tags exist, but named projects, document collections, and per-project access control are not yet implemented.
5. **Production access controls:** The app is intended for a trusted local user. A public deployment needs authentication, authorization for deletion/reset, rate limits, monitoring, and a production database strategy.
6. **Asynchronous jobs:** Large batches of URLs should be processed in a job queue rather than a request-response cycle.
7. **Richer source metadata:** Add author, publication date, canonical URL, content hash, and refresh status.
8. **Durable graph execution:** The graphs are compiled LangGraph workflows but currently run in-process without a persistent checkpointer. Add a production checkpoint store and a request/thread ID before supporting long-running jobs or resume-after-failure behaviour.

## 15. How to run

```bash
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Then open `http://127.0.0.1:8000`.

Use `.env` for configuration:

```env
GEMINI_API_KEY=your_key
GEMINI_MODEL=gemini-2.5-flash
LLM_PROVIDER=gemini

# Or use fully local extractive mode:
# LLM_PROVIDER=local
```
