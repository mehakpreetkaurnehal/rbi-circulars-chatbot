# LangChain for the RBI Circulars Chatbot — Research & Fit Study

**Date:** 21 December 2026  
**Scope:** research only. No code, config or data was changed.  
**Question answered:** Can LangChain help this project, where does it fit, and is it actually needed?

---

## 1. Current project snapshot (used as the basis of this study)

| Stage | Status today | Key implementation | Data / outputs |
| :--- | :--- | :--- | :--- |
| **1. Raw ingestion** | Implemented | `ingest_notifications.py`, `extract_withdrawn_circulars.py`, `scrape_circular_details.py`, `download_all_contents.py` | 605 active HTML+PDF; 10,800 withdrawn catalogue; 3,430 unique links; SQLite + CSV/JSON |
| **2. Preprocessing** | Implemented | `run_preprocessing.py` + `src/preprocessing/` | 694 Markdown/JSON packets, 43 images, 453 loaded tables, PostgreSQL pre-vector tables |
| **3. Chunking + embeddings + storage** | Implemented | `run_pipeline.py` + `src/pipeline/` | 689 docs, 3,510 chunks, 3,510 local `BAAI/bge-m3` 1024-d vectors, 15/15 verification PASS |
| **4. Retrieval + reranking** | Implemented (20 Dec 2026) | `run_retrieval.py` + `src/retrieval/` | Hybrid search (pgvector cosine + IDF-weighted PostgreSQL full-text + structured id/reference lookup) → RRF → local `BAAI/bge-reranker-base` rerank → ACTIVE-only, identity-checked evidence; 605 ACTIVE docs / 2,744 ACTIVE chunks |
| **5. Evaluation** | Starter harness implemented | `src/retrieval/evaluation.py`, `evaluation/qa_set.csv` | Recall@k, MRR@10, refusal rate; 5 starter questions (real set to be authored) |
| **6. Answer generation / chat UI** | **Not implemented** | — | — |
| **7. Multi-turn memory, auth, serving UI** | **Not implemented** | — | — |

**Key facts about the current design**

- LangChain is **not installed, imported or listed** in `requirements.txt` / `requirements-preprocess.txt`.
- Existing pipeline code is deliberately local and deterministic: no API keys are needed for ingestion, preprocessing, chunking, embeddings, storage, retrieval or reranking.
- Optional LLM code exists only for vision image descriptions (`src/pipeline/llm_client.py` using Gemini/OpenRouter keys) and Stage-2 optional agent hooks (`src/preprocessing/agent_router.py`).
- Retrieval follows custom agreed rules in `docs/RETRIEVAL_RULES.md`:
  - **ACTIVE-only** scope, withdrawn circulars never returned.
  - Hybrid candidates + **RRF fusion** + structured boost.
  - **Identity validation** between ACTIVE/WITHDRAWN twins.
  - Local reranker, diversity caps (max 2 chunks per circular), adjacent-chunk avoidance, relevance gate.
  - Output includes citations (`chunk_id`, `circular_id`, reference, title, section).
- `format_context(result)` already produces the exact text block intended for a future answer layer.
- Retrieval latency is dominated by local model work (embed + cross-encoder rerank), not by orchestration code.

---

## 2. What is LangChain?

**One-line definition:** LangChain is an open-source framework (Python and JavaScript) that provides reusable building blocks for applications that use Large Language Models (LLMs).

**What it is**

- A **library of abstractions** around prompts, LLM calls, retrieval, tools, memory, parsing and composition.
- An **integration layer** connecting many models (OpenAI, Gemini, Anthropic, Ollama, Hugging Face) and data stores (PostgreSQL/pgvector, FAISS, Chroma, etc.).
- A **composition toolkit** (LCEL / Runnables) to chain steps: input → prompt → model → parser → output.
- Part of a wider family:
  - `langchain-core` — base interfaces (messages, chat models, prompts, runnables, retrievers, documents).
  - `langchain` — higher-level chain/agent helpers.
  - Partner packages — provider/model integrations (`langchain-openai`, `langchain-google-genai`, `langchain-huggingface`, `langchain-postgres`, etc.).
  - `langchain-community` — community integrations.
  - **LangGraph** — graph-based orchestration for stateful agents/workflows (cycles, checkpointing, human-in-the-loop).
  - **LangSmith** — tracing, evaluation and monitoring platform (commercial/self-host options).

**What it is NOT**

- Not an LLM or embedding model.
- Not a database or vector store.
- Not a finished RBI chatbot or a retrieval-quality upgrade.
- Not a replacement for the project's existing scraping, table unfolding, chunking, embedding, storage or hybrid-retrieval logic.
- Not necessary to call an LLM API.

---

## 3. How LangChain works

### 3.1 Core building blocks

| Block | Simple explanation | Typical class / feature |
| :--- | :--- | :--- |
| **Chat model** | Standard wrapper to call an LLM provider (OpenAI, Gemini, Ollama, etc.). | `ChatOpenAI`, `ChatGoogleGenerativeAI`, `ChatOllama` |
| **Messages** | Roles: `system`, `user`, `assistant`, `tool`. | `SystemMessage`, `HumanMessage`, `AIMessage` |
| **Prompt template** | Reusable prompt with variables. | `ChatPromptTemplate`, `MessagesPlaceholder` |
| **Output parser** | Converts model text into structured Python data. | `JsonOutputParser`, `PydanticOutputParser`, `with_structured_output()` |
| **Retriever** | Interface that takes a query and returns documents. | `BaseRetriever`, `VectorStoreRetriever`, `EnsembleRetriever`, `ContextualCompressionRetriever` |
| **Document** | Text + metadata container. | `Document(page_content, metadata)` |
| **Vector store** | Wrapper for embedding storage/search. | `PGVector` (langchain-postgres), Chroma, FAISS |
| **Embeddings** | Wrapper for embedding models. | `HuggingFaceEmbeddings`, `HuggingFaceBgeEmbeddings` |
| **Text splitter** | Splits documents into chunks. | `RecursiveCharacterTextSplitter`, `TokenTextSplitter`, `MarkdownHeaderTextSplitter` |
| **Runnable / LCEL** | Composable chain using `|` pipe; supports `invoke`, `batch`, `stream`, async. | `Runnable`, `RunnablePassthrough`, `RunnableParallel` |
| **Memory** | Keeps conversation history (modern approach uses LangGraph state/persistence). | History objects, LangGraph checkpointers |
| **Tools / Agents** | LLM can choose external functions. | `@tool`, agent executors, LangGraph tool nodes |
| **Callbacks / tracing** | Hooks for logging, cost/latency, observability. | Callbacks, LangSmith integration |
| **Cache** | Avoid repeated identical LLM calls. | LLM cache |

### 3.2 Basic LCEL flow

```
User input
   -> Prompt template
   -> Chat model (LLM)
   -> Output parser (structured JSON / text)
   -> Answer + citations
```

Retrieval-augmented chain:

```
Question -> Retriever -> Documents -> Prompt (context + question) -> Chat model -> Parser -> Answer + citations
```

LangGraph flow (when multi-step behaviour and state are needed):

```
[start] -> classify -> retrieve -> score gate -> generate -> citation check -> return or refuse -> [end]
                                    \-> refuse (found=false / weak evidence)
```

### 3.3 How LangChain interacts with our current stack

- It can call the **same local models** (Hugging Face embeddings, sentence-transformers cross-encoder) through wrappers. It does not replace the models.
- It can call **the same PostgreSQL/pgvector database**. However, our custom table structure and retrieval SQL are not automatically reproduced by a generic vector-store wrapper.
- It can **wrap our own retrieval function** as a custom `Retriever`. This is the lowest-risk integration path because existing retrieval rules stay intact.
- It adds value mainly at the **LLM call, prompt, structured output, streaming, orchestration and observability** layers.

---

## 4. Where LangChain fits in our project (stage-by-stage)

| Project stage | Already implemented? | Where LangChain could be used | Fit / recommendation | Why |
| :--- | :--- | :--- | :--- | :--- |
| **Raw ingestion** | Yes: custom RBI/WAF-safe scripts | Document loaders (`WebBaseLoader`, `PyPDFLoader`) could fetch/parse pages | **Do not use** | RBI needs session cookies, POST-based year archive, HTML container stripping, `%PDF` validation, polite delays and SQLite checkpoints. Generic loaders do not do this. Replacing them adds risk for no gain. |
| **Preprocessing (images/tables/DOM)** | Yes: RBI-specific DOM cleaner, image extractor, table unfold, metadata cards | Generic HTML/PDF loaders; text splitters | **Do not use** | Our logic handles RBI layout tables, merged cells, anchors, watermark detection, withdrawn banners and image traceability. LangChain has no equivalent RBI-specific rules. |
| **Chunking** | Yes: `src/pipeline/chunking.py` | `RecursiveCharacterTextSplitter`, `MarkdownHeaderTextSplitter`, `TokenTextSplitter` | **Do not replace** | Current chunker uses exact BGE-M3 tokens, 800/140 split, preserves tables/formulas/images, repeats table headers and annotates image numbers. LangChain splitters would lose this structure unless heavily customised. |
| **Embedding** | Yes: local BGE-M3 via `sentence-transformers`, SQLite cache, provenance | `HuggingFaceEmbeddings` / `langchain-huggingface` wrapper | **Optional wrapper only** | Same model could be called through LangChain. It adds an extra abstraction but no quality gain. Existing caching, dimension guard and SQLite cache are already tailored. |
| **Vector storage** | Yes: `circular_chunks` with `vector(1024)`, HNSW, provenance, generated `tsv`, GIN index | `PGVector` from `langchain-postgres` | **Do not replace; optional read-only wrapper** | Existing schema has extra provenance columns, unique constraints, `tsv` full-text, and pipeline tables. Generic `PGVector` expects its own collection table layout; integrating with existing rows requires a custom store/retriever. |
| **Retrieval** | Yes: `RetrievalEngine` (vector + IDF-weight FTS + structured lookup + RRF + gates) | Custom `BaseRetriever` wrapping `RetrievalEngine`; `MultiQueryRetriever`; `EnsembleRetriever` | **Keep custom; optional wrapper for chains** | Current retrieval enforces business rules: ACTIVE-only, withdrawal identity checks, structured ID boost, provenance checks, diversity caps, relevance gates. LangChain's generic `EnsembleRetriever`/RRF does not know these rules. Worst case: wrap existing engine as a retriever so chains can consume it. |
| **Reranking** | Yes: local `BAAI/bge-reranker-base` cross-encoder | `ContextualCompressionRetriever` + HuggingFace cross-encoder wrapper | **Optional wrapper; keep existing** | Current reranker is local, offline, already calibrated into evidence selection. LangChain offers similar integration but would duplicate logic. |
| **Evaluation** | Starter harness implemented | LangSmith datasets/evaluators; `langchain.evaluation` helpers | **Optional, later** | Current harness directly measures retrieval recall/MRR/refusal using the project's exact output schema. LangSmith could complement answer-level evaluation and tracing if approved. |
| **Answer generation** | **Not implemented** | Chat models, prompts, LCEL chains, structured output, streaming, retries/fallbacks | **Best fit — recommended if adopting LangChain** | This layer needs LLM invocation, prompt with evidence, citation JSON, refusal handling and optional streaming. LangChain reduces boilerplate and gives provider flexibility. Direct SDK is also feasible. |
| **Multi-turn chat / state** | **Not implemented** | LangGraph state graph + checkpoints; message history | **Good fit if multi-turn is added** | LangGraph suits conversation state, follow-up rewriting and audit trails. For single-turn Q&A it may be overkill. |
| **Orchestration / guardrails** | Retrieval rules exist; no answer pipeline | LangGraph nodes: classify → retrieve → gate → generate → validate citations → refuse; retries/fallbacks | **Optional; useful when workflow grows** | Graph gives explicit steps, conditional refusal, retries and inspectable state. A simple Python function can do the same for one-shot Q&A. |
| **Observability** | Logs + reports exist for pipeline; no LLM tracing | LangSmith tracing or callbacks | **Optional** | Helpful for latency/token/cost traces. Must respect data-sensitivity policy; self-host or disable external upload if regulatory content must stay local. |

---

## 5. Why would we need LangChain at each stage?

### 5.1 Stages where it is **not** needed

- **Ingestion:** The hard part is RBI's WAF/session handling, link separation and polite downloading. LangChain does not solve this. Existing scripts are better.
- **Preprocessing:** The hard part is RBI DOM structure, merged tables, anchors, image noise and withdrawn banners. Already solved deterministically.
- **Chunking:** The hard part is exact token counting and structural integrity. Already implemented and verified at scale (3,510 chunks, 0 over 1,024 tokens).
- **Embedding + storage:** Already local, free, cached, versioned and verified (15/15 checks). Adding LangChain here would duplicate infrastructure.
- **Retrieval + reranking:** Already implemented with domain rules that generic frameworks do not provide out of the box. Rewriting would risk breaking the verified behaviour.

### 5.2 Stages where it could genuinely help

| Need | Why LangChain helps | Alternative without LangChain |
| :--- | :--- | :--- |
| **Calling different LLM providers** | One interface for Gemini, OpenAI, Anthropic, Ollama, etc. Change provider via config. | Direct SDK per provider, or LiteLLM. |
| **Prompt templates with evidence + rules** | `ChatPromptTemplate` makes system rules and context variables explicit. | Plain Python f-strings with strong validation. |
| **Structured answers with citations** | `with_structured_output()` / Pydantic parser returns typed JSON `{answer, citations, confidence}`. | Provider JSON mode + manual Pydantic validation. |
| **Streaming to a chat UI** | Runnables expose `stream`/`astream`; callbacks for events. | FastAPI SSE + SDK streaming. |
| **Retries / fallback models** | Built-in patterns to retry or fall back provider/model. | Custom retry logic (already done for vision keys in `llm_client.py`). |
| **Multi-step workflow** | LangGraph gives explicit state, branching, loops, human-in-the-loop. | Plain Python orchestrator; less visual but simpler. |
| **Tracing / answer evaluation** | LangSmith traces prompts, retrievals, latency and token cost. | Logs + custom reports (already used for retrieval). |
| **Future tool use** | Ready agent/tool framework (e.g., query structured circular metadata via SQL tool). | Direct function calling implementation. |

---

## 6. How LangChain could be integrated (without breaking the current design)

### 6.1 Three integration options

| Option | What changes | Risk | Effort | Verdict |
| :--- | :--- | :--- | :--- | :--- |
| **A — No LangChain** | Answer layer uses direct LLM SDK (Gemini/OpenAI/local) on top of existing retrieval JSON. | Low | Low–Medium | **Safe baseline.** Best if only one provider and single-turn Q&A. |
| **B — LangChain for answer layer only** | Keep stages 1–4 unchanged. Build a thin answer module using LangChain core + provider package + structured output, consuming `RetrievalEngine.retrieve()` result. | Low–Medium | Medium | **Recommended if adopting LangChain.** Gives main benefits without touching verified pipeline. |
| **C — LangChain/LangGraph for full orchestration** | Add answer + guardrail graph + memory + tracing on top of retrieval; still do not rewrite storage/retrieval. | Medium | Medium–High | **Good once multi-turn, tools, or complex guardrails are needed.** |
| **D — Rebuild ingestion/preprocessing/chunking/retrieval with LangChain** | Replace working custom modules with framework loaders, splitters, `PGVector`, generic retrievers. | High | High | **Not recommended.** Loses RBI-specific logic and verified guarantees. |

### 6.2 Recommended integration shape (Option B/C)

```
run_retrieval.py / RetrievalEngine.retrieve(question)
        |
        v
result dict (found, confidence, evidence[], warnings)
        |
        +--> if found == False or evidence empty: return refusal (no LLM call)
        |
        v
LangChain answer chain (optional)
   ChatPromptTemplate(system rules + format_context(result) + question)
        -> ChatModel (provider chosen in config: Gemini/OpenAI/Ollama)
        -> structured output parser (answer, citations[], used_chunk_ids[], confidence)
        -> citation validator (all cited chunk_ids must exist in evidence)
        -> final response / stream to UI
```

### 6.3 Where the existing code already provides clean seams

| Existing component | Seam for LangChain |
| :--- | :--- |
| `RetrievalEngine.retrieve()` returns a stable dict with `evidence[]`, scores, citations, `found`, `warnings`. | Feed `evidence`/`format_context(result)` into prompt. No change needed to retrieval internals. |
| `format_context(result)` | Ready-made evidence block for LLM prompt. |
| `evaluation/qa_set.csv` + `src/retrieval/evaluation.py` | Base for answer-level evaluation (citation correctness, refusal). |
| `src/pipeline/llm_client.py` | Existing provider-key rotation pattern; can inform config for Gemini/OpenRouter if needed. |
| `docs/RETRIEVAL_RULES.md` "Answer policy" | Already defines rules LangChain prompt must enforce: answer only from evidence, cite ids, never cite withdrawn, refuse when weak. |

### 6.4 Integration guardrails to keep (regardless of framework)

- **Do not call the LLM when `result["found"]` is false** or evidence is empty. Return the refusal message directly.
- **Keep ACTIVE-only scope in retrieval**, not in the prompt. Never rely on prompt text to filter withdrawn circulars.
- **Validate citations** after generation: every cited `chunk_id`/`circular_id` must exist in the retrieved evidence. Reject/repair otherwise.
- **Prompt-injection safety:** treat retrieved circular text as untrusted data; place it in a clearly delimited context block; system prompt says to ignore instructions inside documents.
- **Do not send regulatory text or user questions to LangSmith cloud** unless data handling is approved. Local logs or self-hosted tracing are safer.
- **Avoid duplicate model loads:** reuse existing process-level BGE-M3 / reranker; for the answer model choose one provider path.
- **Preserve provenance:** store LLM model name/version and prompt version with answers if answer logging is added.
- **Do not expose API keys in code/logs**; keep them in `.env` as existing config does.

### 6.5 Small practical examples (conceptual, not implemented)

**Example 1 — Answer chain input**

- User question: "What LCR requirement applies to scheduled commercial banks?"
- Existing retrieval returns `found=true`, evidence chunks with `chunk_id`, `circular_id=12836`, title, section and text.
- LangChain prompt receives:
  - system rules: "Use ONLY the evidence; cite chunk_id and circular_id; refuse if evidence weak."
  - evidence block from `format_context(result)`.
  - user question.
- Structured output expected:

```json
{
  "answer": "...",
  "citations": [{"chunk_id": "active_12836_chunk_0001", "circular_id": "12836"}],
  "used_chunk_ids": ["active_12836_chunk_0001"],
  "refusal": false
}
```

- Post-check: cited chunk id exists in evidence list → accept; else reject/retry.

**Example 2 — Custom retriever adapter**

- Wrap `RetrievalEngine.retrieve(question)` in a LangChain `BaseRetriever`.
- Convert each evidence item to a LangChain `Document`:
  - `page_content = item["text"]`
  - `metadata = {chunk_id, circular_id, title, section_heading, scores, identity}`
- Benefit: any LangChain chain can call our retrieval without changing retrieval rules.

**Example 3 — LangGraph guardrail flow (future)**

- Node 1: route question (explicit id/reference? general question?).
- Node 2: call `RetrievalEngine`.
- Node 3: gate on `found`, `strength`, evidence count.
- Node 4: call answer model.
- Node 5: validate citations and refusal correctness.
- Node 6: return response or refusal.
- Optional checkpointer for multi-turn conversation state.

**What NOT to do**

- Do not replace `circular_chunks` with a new LangChain `PGVector` collection and re-embed everything.
- Do not use `RecursiveCharacterTextSplitter` to regenerate chunks from Markdown; it would break table/image handling and token guarantees.
- Do not let an autonomous agent decide which tables to query or invent SQL for regulatory data; use explicit deterministic tools if ever needed.

---

## 7. Relevant LangChain components for this project

### 7.1 High relevance (answer layer / future chat)

| Component | Why relevant | Where it fits |
| :--- | :--- | :--- |
| **Chat model wrappers** | One interface for Gemini/OpenAI/Ollama/local models. | Answer generation. |
| **Prompt templates / messages** | Structured system rules + evidence + question. | Answer prompt, citation rules. |
| **Structured output / parsers** | Typed answer + citations JSON. | Output validation. |
| **Runnables / LCEL** | Simple chain composition, streaming, batching. | Orchestrating answer call. |
| **Custom `BaseRetriever`** | Wrap existing `RetrievalEngine` without rewriting rules. | Bridge old retrieval to chains. |
| **Callbacks / tracing** | Latency, token/cost logs; LangSmith optional. | Observability. |
| **LLM cache** | Avoid repeated identical answer calls. | Cost/latency saving later. |

### 7.2 Medium relevance (only if scope grows)

| Component | Possible use | Caution |
| :--- | :--- | :--- |
| **LangGraph** | Multi-step guardrails, multi-turn state, retries, human review. | Extra dependency/complexity; not needed for one-shot Q&A. |
| **ContextualCompressionRetriever + CrossEncoder wrapper** | Equivalent rerank layer. | Existing local reranker already works; only useful if unifying under chains. |
| **MultiQueryRetriever** | Generate query variations. | Extra LLM calls; may alter ACTIVE-only/eval baseline; test separately. |
| **Tools / function calling** | Structured metadata lookup tools (e.g., circular by number) in future. | Current structured lookup is deterministic and already implemented. |
| **Memory / history** | Multi-turn follow-ups. | Use only if a chat session is added; store conversation carefully. |
| **LangSmith evaluation** | Answer correctness/citation evaluation. | Data privacy; current eval harness is local. |

### 7.3 Low relevance (do not adopt here)

- Document loaders (`PyPDFLoader`, `WebBaseLoader`) — ingestion already specialized.
- Text splitters — chunking already specialized and verified.
- `PGVector` as primary store — existing schema and hybrid SQL go beyond it.
- Vector-store-only retrievers (`as_retriever`) — lose ACTIVE filter, IDF FTS, structured lookup, identity checks.
- Agents / autonomous tool use — adds unpredictability for regulatory answers.

---

## 8. Advantages of LangChain (for this project)

| Advantage | Practical benefit here |
| :--- | :--- |
| **Provider abstraction** | Switch answer LLM between Gemini API, OpenAI, local Ollama later via config. |
| **Less boilerplate** | Prompts, messages, structured output, streaming, retries in standard patterns. |
| **Structured outputs** | Easier to enforce answer + citations JSON schema. |
| **Composable chains** | Answer pipeline can be assembled from small steps. |
| **Large integration ecosystem** | Hugging Face embeddings/rerankers, PGVector, multiple chat providers. |
| **LangGraph** | Ready framework if the chatbot becomes stateful/multi-step with guardrails. |
| **Observability hooks** | Callbacks/tracing for evaluation and debugging. |
| **Community and examples** | Faster learning and prototyping for common RAG patterns. |

---

## 9. Limitations and risks (specifically for our project)

| Limitation / risk | Impact here | Mitigation |
| :--- | :--- | :--- |
| **Generic retrieval does not match custom rules** | `EnsembleRetriever`, `PGVector` retriever, default RRF may drop ACTIVE-only filtering, IDF FTS, structured id lookup, identity checks, diversity caps. | Keep `RetrievalEngine`; at most wrap it as a custom retriever. |
| **Schema mismatch with `PGVector`** | Existing `circular_chunks` has custom provenance, `tsv`, constraints, stages. Generic wrapper expects its own table/collection structure. | Do not swap store; use existing SQL for retrieval. |
| **Abstraction leak / debugging overhead** | Errors can be buried under framework layers; harder to reason about exact prompts/scores. | Only adopt in answer layer; log inputs/outputs; keep retrieval plain Python. |
| **Frequent version churn / package split** | LangChain ecosystem has many packages and API changes; imports can break across versions. | Pin versions, keep adapter isolated in one module, minimal package set. |
| **Extra dependencies** | Adds packages and upgrade burden to an already working local stack. | Use optional dependency group; keep stages 1–4 independent. |
| **Does not improve retrieval/model quality** | The hard part (RBI table/image/retrieval rules) is already solved. | Measure answer quality separately; do not expect framework magic. |
| **Hidden prompt/agent behaviour** | Autonomous agents may hallucinate or choose wrong tools. | Use explicit deterministic chain / graph; no free-roaming agents. |
| **Data privacy / LangSmith** | Sending circular text or user questions to a hosted tracing service may violate rules. | Disable remote tracing or self-host; local logs only by default. |
| **Duplicate model loading** | Loading BGE/reranker/LLM multiple times wastes RAM/CPU. | Reuse single instances; lazy-load. |
| **Cost if using paid LLMs** | Answer LLM calls can cost money; current pipeline is zero-API. | Keep answer layer optional; consider local Ollama model or budgeted API. |
| **Not necessary for core pipeline** | Adds maintenance for no benefit in ingestion/preprocessing/storage. | Limit adoption to answer/orchestration if needed. |

---

## 10. Alternatives to LangChain

| Alternative | What it is | Strengths | Weaknesses / why not chosen here |
| :--- | :--- | :--- | :--- |
| **Direct provider SDK / HTTP (no framework)** | Use `google-genai`, OpenAI SDK or plain `requests` + our own prompt/JSON handling. | Minimal dependencies, full control, easy debugging. Existing `llm_client.py` already uses this style. | More boilerplate for streaming, retries, provider switching, structured output. |
| **LiteLLM** | Unified Python client that maps many providers to an OpenAI-like interface. | Simple provider abstraction with small footprint; good if only LLM switching is needed. | Not a full chain/retriever/orchestration framework; less built-in RAG tooling. |
| **LlamaIndex** | RAG-focused framework (indexes, query engines, retrievers, agents). | Strong RAG abstractions, loaders, node parsers. | Would duplicate our custom ingestion/chunking/retrieval; another large dependency; same schema mismatch risk. Better if starting from scratch. |
| **Haystack** | Production-oriented pipeline/component framework. | Clear pipeline components, good retrieval/eval integration. | Also duplicates working custom pipeline; adoption overhead. |
| **DSPy** | Framework that optimises prompts/program pipelines automatically. | Prompt/program tuning could improve answer quality. | Research-heavy; changes prompt behaviour; not a direct fit for current deterministic retrieval. |
| **Semantic Kernel** | Microsoft SDK for LLM plugins/agents. | Strong in .NET/enterprise environments. | Python ecosystem smaller than LangChain for our needs; not needed. |
| **PydanticAI** | Lightweight typed agents with Pydantic outputs. | Simple typed output validation; less framework weight than LangChain. | Fewer ready RAG/retriever integrations and smaller ecosystem. |
| **Plain Python orchestrator + FastAPI/Streamlit** | Custom answer function + API/UI directly on `RetrievalEngine`. | Lowest risk; matches existing architecture; easiest to audit. | Rebuilds streaming/retry/provider abstraction manually; more code as features grow. |
| **Custom wrapper around existing retrieval** | `format_context(result)` + chosen LLM SDK + JSON schema validation. | Keeps all verified code; very transparent; minimal changes. | No LangGraph/tracing/agent features unless built manually. |

**Why choose LangChain over these?**

- If the goal is **fast, provider-flexible answer layer + future orchestration** (streaming, structured output, retries, LangGraph multi-step chat, tracing), LangChain offers the broadest ready ecosystem.
- If the goal is **just one LLM call over existing retrieval**, direct SDK or plain Python is simpler and probably better.
- If the goal is **RAG from scratch**, LlamaIndex could compete; here RAG ingestion/storage/retrieval is already built, so that advantage mostly disappears.

---

## 11. Is LangChain necessary?

### Short answer

**No — LangChain is not necessary for the pipeline that exists today.**  
It is **optional and potentially useful only for the not-yet-built answer generation and chat orchestration layers**.

### 11.1 Why it is not necessary for implemented stages

| Stage | Can achieve same result without LangChain? | Reason |
| :--- | :--- | :--- |
| Ingestion | Yes — already done | Custom WAF/session logic; framework loaders not suitable. |
| Preprocessing | Yes — already done | RBI-specific DOM/table/image rules are custom. |
| Chunking | Yes — already done | Exact BGE-M3 token chunking with table/image protection already better suited. |
| Embeddings/storage | Yes — already done | Local cache, provenance, pgvector schema and migrations already working. |
| Retrieval/rerank | Yes — already done | Hybrid SQL + RRF + BGE reranker + domain rules already implemented and evaluated. |
| Evaluation | Yes — already done (starter) | Custom recall/MRR/refusal harness matches our output format. |

### 11.2 Where it becomes a choice

For the upcoming **answer layer**, two viable paths exist:

| Path | What it needs | When to choose |
| :--- | :--- | :--- |
| **Direct SDK / plain Python** | Call one LLM provider, format prompt from `format_context(result)`, validate JSON citations, add refusal check. | Single provider, single-turn Q&A, minimal dependencies, maximum transparency. |
| **Minimal LangChain** | `langchain-core` + provider package + prompt/structured output + optional custom retriever wrapper. | Want easy provider switching, streaming, retries, standard structured output. |
| **LangChain + LangGraph** | Add graph orchestration, state, retries, human review, multi-turn memory. | Chatbot becomes multi-step/multi-turn or needs explicit auditable workflow states. |

### 11.3 Decision guide

| Situation | Recommendation |
| :--- | :--- |
| Only local LLM (e.g., Ollama) and simple single-turn answers | **Skip LangChain.** Direct call is simpler. |
| Want to switch between Gemini, OpenAI, local models quickly | **Consider minimal LangChain** or LiteLLM. |
| Need structured JSON with citations, streaming UI, fallbacks | **LangChain answer-only layer is reasonable.** |
| Need multi-turn conversation, guardrail graph, human review, tracing | **Consider LangChain + LangGraph**, still keeping existing retrieval untouched. |
| Tempted to replace existing ingestion/chunking/retrieval with LangChain | **Do not.** Risk outweighs benefit. |

---

## 12. Practical integration checklist (if adopted later)

- [ ] Keep `src/preprocessing/`, `src/pipeline/`, `src/retrieval/` unchanged.
- [ ] Add an **optional** answer module that imports `RetrievalEngine` / consumes its result dict.
- [ ] Reuse existing retrieval output and citation fields; do not re-query or re-rank independently.
- [ ] Enforce refusal **before** calling any LLM (`found=false` or no evidence).
- [ ] Use a strict output schema: `answer`, `citations[]`, `used_chunk_ids[]`, `refusal`, `confidence`.
- [ ] Validate every citation against returned evidence; reject/repair mismatches.
- [ ] Load only the minimal LangChain packages needed; pin versions.
- [ ] Keep provider/model config in `.env`; never hardcode keys.
- [ ] Disable external tracing by default; log locally or self-host if needed.
- [ ] Benchmark with existing `evaluation/qa_set.csv` first; add answer-level tests (citation correctness, refusal accuracy).
- [ ] Measure latency and cost before/after; retrieval latency remains dominant on CPU.

---

## 13. Final verdict

- **LangChain is a good fit for the future answer/chat layer**, not for the existing data pipeline.
- **Existing stages (ingestion → preprocessing → chunking → embeddings → storage → hybrid retrieval → reranking) should stay custom.** They already enforce RBI-specific rules, local models, zero API cost and verified quality.
- **Lowest-risk adoption:** use LangChain only for answer generation via a thin adapter over `RetrievalEngine.retrieve()` and `format_context(result)`.
- **Use LangGraph only if** the chatbot needs multi-step stateful workflows, tool use or multi-turn memory.
- **LangChain is not required.** The same core outcome (grounded answers with citations and refusal) can be built directly with the Google GenAI/OpenAI SDK or plain Python. Choose LangChain when its abstraction benefits (provider flexibility, streaming, structured output, orchestration, tracing) are worth the added dependency and learning curve.
