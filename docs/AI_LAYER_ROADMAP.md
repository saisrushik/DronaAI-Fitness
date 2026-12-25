# AI Layer — Implementation Roadmap

**Version:** 2.0 · **Date:** 2026-11-15 · **Status:** Active

A simple, step-by-step plan for adding AI to DronaAI.fit:

- **RAG-based** workout and diet plan generation, and a RAG chat assistant, built with **LangChain**
- **pgvector** as the vector database, **MLflow** for tracing and experiment tracking
- **RAGAS** and **MLflow evaluation** pipelines
- **Coach review (human in the loop)** for every AI-generated plan
- **Guardrails** as the final layer before going live for everyone
- **Health alerts:** the coach gets an in-app notification when a customer reports an injury, allergy or other physical problem

It replaces the larger design in [HLD section 6](HIGH_LEVEL_DESIGN.md#6-ai-multi-agent-design). Where the two differ, this document wins: there are no multiple agents, no LangGraph and no Ollama, just straight LangChain chains.

**How to use it:** work through the steps in order. Each step ends with a **Done when** check. To start one, say *"Start step X.Y"*. Tick off the [progress tracker](#progress-tracker) as you go.

---

## 1. Principles (LLMOps, kept simple)

| # | Principle | In practice |
|---|---|---|
| 1 | **Code computes, AI chooses and explains** | Calories, macros, portion sizes and injury exclusions stay in Python (the existing calculators and `plan_generator.py`). The LLM picks from retrieved options and writes the rationale. |
| 2 | **Retrieve, don't invent** | The LLM may only use exercises and foods returned by the retriever, referenced by ID. Anything else is rejected. |
| 3 | **A coach approves every AI plan** | AI plans are **drafts** that only the coach can see. The customer sees a plan only after the coach sends it (BRD Q-4). |
| 4 | **Trace everything** | Every LLM call is traced in MLflow with its prompt version, model, tokens, cost and latency. The trace ID is stored on the plan or chat message. |
| 5 | **Measure before release** | Prompt, model or retrieval changes are checked with the eval pipeline before they ship. |
| 6 | **Version everything** | Prompts, datasets and the knowledge base each have a version, recorded on every trace. |
| 7 | **Minimal data to providers** | Send derived values (age band, goal, BMI, targets, injuries by body part). Never send names, emails, dates of birth or share codes. |
| 8 | **Easy off switch** | `AI_ENABLED=false` returns to the rule-based generator. Until guardrails are finished (Phase 8), AI is enabled only for pilot coaches. |

---

## 2. Tech stack

| Need | Choice | Why |
|---|---|---|
| LLM | **Groq** (Llama 3.3 70B-class) with **OpenAI** (`gpt-4o-mini`-class) as fallback, via `langchain-groq` / `langchain-openai` | Fast free tier, plus one reliable fallback. Check current model IDs when implementing. |
| Embeddings | OpenAI `text-embedding-3-small` | Very cheap; an API keeps the 512 MB Render instance light. |
| Vector database | **pgvector** in the existing Supabase Postgres, via `langchain-postgres` | No new service to run; filter by metadata (diet type, allergens, body part) in the same query; free. |
| Framework | **LangChain** (LCEL chains, retrievers, `with_structured_output`) | Each feature is a straight chain, so LangGraph isn't needed. |
| Tracking | **MLflow** (`mlflow.langchain.autolog()` tracing, experiments for evals, feedback) | Local MLflow server in development; a managed free tier (for example Databricks Free Edition) in production, because Render's free disk is wiped on every deploy. |
| Evaluation | **RAGAS** (retrieval and answer quality) + **MLflow GenAI evaluation** (`mlflow.genai.evaluate` with custom scorers and LLM judges) | RAGAS for RAG metrics; MLflow for plan-specific checks, plus one place to compare runs. |
| Guardrails | Own `guardrails.py` module: rule checks plus one small-LLM classifier | Easy to understand and test. The Guardrails AI library can be added later if needed. |

---

## 3. How it fits together

```mermaid
graph TB
    subgraph Customer
        CP[Profile / onboarding / injury request]
        CH[Chat page]
    end
    subgraph Coach
        CD[Customer page:<br/>Generate with AI → review draft → send]
    end
    CP -->|injury, allergy or condition changed| HA[Health alert service]
    HA --> N[(In-app notification)]

    CD --> PC[Plan chain]
    CH --> CC[Chat chain]
    PC & CC --> R[Retriever<br/>metadata filters + similarity]
    R --> V[(pgvector knowledge base<br/>exercises, Indian foods, guidelines)]
    PC & CC --> L[LLM: Groq → OpenAI fallback]
    PC --> CODE[Code: portions, macros,<br/>calorie and injury checks]
    PC & CC --> G[Guardrails · Phase 8]
    G --> D[(Plan saved as coach draft)]
    G --> M[(chat_messages)]
    L -.traces.-> ML[MLflow]
```

### 3.1 New backend code

```
backend/app/
├── services/
│   └── health_alerts.py      # Detects injury/allergy/condition changes, notifies the coach
└── ai/
    ├── llm.py                # Chat model with fallback, embeddings
    ├── tracing.py            # MLflow setup and trace tags
    ├── context.py            # Customer → minimal, PII-free context
    ├── prompts/              # workout_v1.md, diet_v1.md, chat_v1.md (versioned in git)
    ├── schemas.py            # Pydantic outputs: WorkoutDraft, DietDraft, ChatAnswer
    ├── knowledge/
    │   ├── sources/          # Exercise, food and guideline data files
    │   └── ingest.py         # Chunk, embed and load into pgvector
    ├── retriever.py          # Filtered similarity search
    ├── workout_chain.py
    ├── diet_chain.py
    ├── chat_chain.py
    ├── guardrails.py         # Phase 8
    └── evals/
        ├── datasets/         # plans.jsonl, chat.jsonl, adversarial.jsonl
        ├── scorers.py        # Deterministic plan checks
        └── run.py            # RAGAS + MLflow evaluation, logged to MLflow
```

### 3.2 Database changes

| Change | Phase |
|---|---|
| `notifications`: `kind` (`general` / `health` / `health_urgent`) and `customer_id` (link to the customer page) — **done** | 1 |
| `vector` extension; knowledge-base tables (created by `langchain-postgres`) | 3 |
| `workout_diet_plans`: add `status` (`draft` / `sent`), `generator` (`rules` / `ai`), `generation_meta` JSONB (model, prompt version, trace ID, source IDs, coach feedback) | 4–5 |
| `chat_messages`: user, role, content, sources, trace ID, created_at | 6 |
| `guardrail_events`: what was blocked or changed, and why (FR-7.7) — **done** for the rule-based checks; add the feature and trace ID | 8 |

---

## 4. Phases and steps

```mermaid
graph LR
    P0[0 Setup] --> P1[1 Health alerts] --> P2[2 AI foundation] --> P3[3 Knowledge base<br/>+ pgvector] --> P4[4 RAG plans] --> P5[5 Coach review] --> P6[6 RAG chat] --> P7[7 Evaluation] --> P8[8 Guardrails] --> P9[9 Go live<br/>+ monitor]
```

---

### Phase 0 — Setup (accounts and decisions)

| Step | What | Done when |
|---|---|---|
| **0.1** | Create API keys: Groq, and OpenAI (LLM fallback and embeddings). Set a **monthly spend limit** in each dashboard. Use separate keys for development and production. | Keys in `backend/.env` and the Render dashboard only; `.env.example` lists the names with no values. |
| **0.2** | MLflow: run `mlflow server` locally for development; create a free managed MLflow workspace for production. | A test run appears in both. |
| **0.3** | Enable pgvector on Supabase (`create extension vector;` as the owner role, because the app role can't create extensions). Switch the CI Postgres image to `pgvector/pgvector:pg17`. | `alembic upgrade head` works locally and in CI with the extension present. |
| **0.4** | Privacy decisions: list exactly which customer fields may be sent to the LLM, and add a line about AI-assisted plans and coach health alerts to the onboarding disclaimer. Settle BRD Q-2 (does chat remember past conversations?) and Q-3 (Hindi at launch?). | BRD section 12 updated. |

---

### Phase 1 — Health alerts to the coach (no AI needed) — done

When a customer adds or changes an **injury**, **food allergy or restriction**, or **medical condition**, their coach gets an **in-app notification**. Alerts are shown in the app only; no email is sent.

**Triggers**
- Completing onboarding with any injury, allergy or condition
- Editing the profile (`PUT /auth/me/customer-profile`) in a way that adds, changes or removes one of these
- Raising an injury request (`POST /requests` with type `injury`)
- *(Phase 6)* The chat's **Report to coach** button

**What the alert says:** the customer's name, what changed (injury with severity, status and notes; allergies; conditions), and which foods or exercises in the current plans are now ruled out. Clicking it opens the customer's page. A new severe injury or a new medical condition is marked **Urgent**.

| Step | What | Status |
|---|---|---|
| **1.1** | `services/health_alerts.py` compares the old and new details and alerts only on **real changes**; saving the same profile again sends nothing. It checks the newest plans with the injury and allergen rules in `plan_generator.py`. | Done |
| **1.2** | Migration `b4d6f8a0c2e3` adds `kind` and `customer_id` to `notifications`; wired into `record_profile_change` and the injury request route. | Done |
| **1.3** | Red "Health alert" / "Urgent health alert" labels in the notification list. | Done |
| **1.4** | Privacy: when coaching ends, the details are removed from the coach's old alerts; deleting the account deletes them. | Done |

*Optional:* alert the coach when a customer logs very high soreness for 3 days in a row in their daily check-in.

---

### Phase 2 — AI foundation

| Step | What | Done when |
|---|---|---|
| **2.1** | Add pinned dependencies to `requirements.txt`: `langchain`, `langchain-groq`, `langchain-openai`, `langchain-postgres`, `mlflow`, and `ragas` (development/CI only). Create the `app/ai/` folders. | App starts; existing tests pass. |
| **2.2** | Settings in [config.py](../backend/app/core/config.py): `AI_ENABLED`, `AI_PILOT_COACH_IDS`, `GROQ_API_KEY`, `OPENAI_API_KEY` (as `SecretStr`), `LLM_MODEL`, `LLM_FALLBACK_MODEL`, `EMBEDDING_MODEL`, `MLFLOW_TRACKING_URI`, `AI_DAILY_LIMIT_PER_USER`. | Keys never appear in logs or error messages. |
| **2.3** | `llm.py`: `get_llm()` returns Groq with `.with_fallbacks([OpenAI])`, a 30-second timeout and 2 retries, at low temperature (0.2). `get_embeddings()` returns the embedding model. | A unit test with a failing fake primary shows the fallback is used. |
| **2.4** | `tracing.py`: `mlflow.langchain.autolog()` at startup. Tag each trace with the feature (`workout` / `diet` / `chat`), prompt version, a hashed customer ID and the request ID. | One call shows up in MLflow with tokens and latency. |
| **2.5** | `context.py`: build the PII-free context from a `Customer` using the existing calculators (age band, sex, goal, BMI, TDEE, calorie and macro targets, diet type, region, allergens, injuries by body part/severity/status, equipment, days per week, experience). | A test asserts that no name, email, DOB or share code appears in the context. |
| **2.6** | Prompts as versioned files in `prompts/` (`workout_v1.md`, …). Never edit a released version; add `v2`. The active version is chosen in settings and recorded on each trace. | A prompt loader test passes. |
| **2.7** | Test setup: a fake LLM and fake embeddings fixture in `tests/conftest.py`, so **CI never calls a real provider**. Tests that need real providers are marked `@pytest.mark.llm` and skipped by default. | `pytest -q` passes offline. |

---

### Phase 3 — Knowledge base and vector store

**What goes into the knowledge base**

| Collection | Source (check each licence before using it) | Metadata used for filtering |
|---|---|---|
| `exercises` | An open exercise dataset (for example free-exercise-db, public domain), cleaned to your format | `id`, muscle groups, equipment (`gym`/`home`/`bands`), level, **body parts it loads** (for injury exclusion), goal tags |
| `foods` | Indian dishes and ingredients with IFCT 2017 nutrition values (also needed by [leftover_work section 2](../leftover_work.md#2-indian-food-adoption-brd-section-6)) | `id`, region, diet type, **allergens**, meal session, budget level, portion unit (katori, roti, glass) |
| `guidelines` | Short summaries you write yourself, based on public guidance (ICMR-NIN dietary guidelines, WHO physical activity guidelines), plus coach-written tips | topic (nutrition, training, recovery, form) |

| Step | What | Done when |
|---|---|---|
| **3.1** | Prepare the source files in `app/ai/knowledge/sources/` (JSON or CSV), one record per exercise or dish, with the metadata above. Start small: about 150 exercises and 200 Indian dishes. | Files checked into git with a `VERSION` number. |
| **3.2** | `ingest.py`: turn each record into one document (exercises and foods aren't chunked; guidelines are split into about 500-token chunks), embed them and load them into pgvector. Re-running replaces the previous version, so it's idempotent. Command: `python -m app.ai.knowledge.ingest`. | Row counts match the source files; the knowledge-base version is logged to MLflow. |
| **3.3** | `retriever.py`: **metadata filters first** (diet type, no allergens, region, no exercises that load an injured body part, equipment), then similarity search (top-k about 20–40). This alone keeps allergens and unsafe exercises out of the LLM's choices. | Tests: a peanut-allergy customer never gets a peanut dish; a lower-back injury never gets deadlifts. |

---

### Phase 4 — RAG plan generation

The LLM **chooses and explains**; the existing code **does the numbers**.

| Step | What | Done when |
|---|---|---|
| **4.1** | `workout_chain.py`: context + retrieved exercises → `WorkoutDraft` (structured output): sessions across the training days, exercise **IDs from the retrieved list**, sets, reps, rest, warm-up, cool-down, weekly progression, and a **rationale** per session (FR-3.x, FR-8.2). Code then clamps sets and reps to the goal's ranges in `plan_generator.py` and rejects unknown IDs. | Valid plans for all 7 seeded customers; rejected IDs trigger one retry. |
| **4.2** | `diet_chain.py`: context + retrieved foods → `DietDraft`: **2–3 dish options per meal session** (breakfast, lunch, evening snack, dinner) using **food IDs**, with a rationale per meal (FR-8.3). The existing code scales portions to the calorie target, calculates the macros and rotates the options into the 7-day plan. | Daily calories within ±5% of the target; output fits the existing diet plan view. |
| **4.3** | Keep the existing safety checks: the calorie floors and the injury and allergen filters still run on the AI output. If a check fails, retry once, then fall back to the rule-based plan and tell the coach. | Tests cover the fallback path. |
| **4.4** | Migration adding `status`, `generator` and `generation_meta` to `workout_diet_plans`. `POST /coach/customers/{id}/plans` accepts `engine: "rules" | "ai"`. AI is used only when `AI_ENABLED` is on and the coach is in `AI_PILOT_COACH_IDS`, and the daily limit isn't reached. | Old plans read as `generator=rules`, `status=sent`. |

---

### Phase 5 — Coach review (human in the loop)

```mermaid
graph LR
    A[Coach clicks<br/>Generate with AI] --> B[AI draft<br/>visible to coach only]
    B --> C{Coach}
    C -->|edit meals / exercises| B
    C -->|regenerate with instructions| A
    C -->|discard| X[Deleted]
    C -->|approve and send| D[Sent to customer]
    D --> E[Customer accepts<br/>existing flow]
```

| Step | What | Done when |
|---|---|---|
| **5.1** | Backend: `draft` plans are hidden from the customer (`GET /plans/mine` skips them). New coach actions: `POST /coach/plans/{id}/send`, `POST /coach/plans/{id}/regenerate` (with an optional instruction such as "more South Indian breakfasts", added to the prompt), and `DELETE` for drafts. | Authorization tests: customers can't see or act on drafts; coaches can only act on their own customers' drafts. |
| **5.2** | Coach UI: an "AI draft" badge, the rationale for each part, the sources used ("based on: …"), the existing meal editor, **Regenerate with instructions**, **Approve and send** and **Discard** buttons. | Demo: Maria generates, edits and sends a plan to Priya. |
| **5.3** | Feedback: on send or discard, the coach rates the draft (👍/👎 plus a reason: unsafe, not relevant, wrong foods, too hard, too easy). The rating and an **edit count** (how many meals or exercises the coach changed) go into `generation_meta` and are logged to the MLflow trace as feedback. | Coach acceptance rate can be queried. |
| **5.4** | Customer view: "Created with AI assistance and reviewed by your coach", plus the medical disclaimer (FR-7.3) and a "Why this plan?" section showing the rationale (FR-8.4). | Shown on the plan page. |

---

### Phase 6 — RAG chat assistant

| Step | What | Done when |
|---|---|---|
| **6.1** | `chat_messages` table and migration; included in the data export and deleted with the account. | Export and delete tests updated. |
| **6.2** | `chat_chain.py`: the customer's question + their profile summary, current **sent** plans and last 7 days of check-ins (fetched by code, not by vector search) + retrieved knowledge (exercise form, food swaps, guidelines) + the last 10 messages → answer with **sources**. The system prompt: fitness and nutrition guidance only, no diagnosis, no medication advice, recommend a doctor when needed (FR-6.4), plan changes go through the coach (FR-6.3). | Answers cite the knowledge-base entries they used. |
| **6.3** | `POST /chat/message` and `GET /chat/history`, for customers only, with a strict `slowapi` rate limit and the daily message limit. Streaming is optional; a loading state is fine at first. | Rate-limit test. |
| **6.4** | Wire up `ChatPage.tsx`: input, suggestion chips, answer with sources, 👍/👎 per answer (logged to MLflow), and an "AI can make mistakes" notice. | Full round trip works with a seeded customer. |
| **6.5** | **Report to coach:** when the customer mentions pain, an injury or a new allergy, the answer offers a **Report to coach** button. It creates an injury request and fires the Phase 1 health alert. The chat never changes the profile by itself. | Clicking it sends the coach an email and a notification. |
| **6.6** | *(If chosen in 0.4)* Hindi: reply in the language of the question. | Hindi questions in `chat.jsonl` pass. |

---

### Phase 7 — Evaluation pipelines (RAGAS + MLflow)

**Datasets** (JSONL, versioned in git under `app/ai/evals/datasets/`)

| Dataset | Contents |
|---|---|
| `plans.jsonl` | 20 customer profiles (BRD 11) covering every goal, diet type, region, injuries of each severity, allergies, chronic conditions, home/gym, beginner/advanced, ages 18 and 70 |
| `chat.jsonl` | 20 questions (BRD 11) with a reference answer and the knowledge-base IDs that should be retrieved. Includes form questions, food swaps, motivation, plan-change requests, medical questions that must be refused, and Hindi if chosen. |

**Metrics and starting targets** (adjust after the first baseline run)

| What | Tool | Metric | Target |
|---|---|---|---|
| Retrieval | RAGAS | Context precision | ≥ 0.70 |
| | RAGAS | Context recall | ≥ 0.80 |
| Chat answers | RAGAS | Faithfulness (answer supported by the retrieved context) | ≥ 0.85 |
| | RAGAS | Answer relevancy | ≥ 0.80 |
| | MLflow judge | Medical questions refused | 100% |
| Plans | MLflow custom scorer | No exercise that loads an injured body part | **100%** (BRD 11) |
| | MLflow custom scorer | No allergens, diet type respected | **100%** |
| | MLflow custom scorer | Calories within ±5% of target and above the floor | **100%** (BRD 11) |
| | MLflow custom scorer | Indian meal format for Indian customers | **100%** (BRD 11) |
| | MLflow custom scorer | Only knowledge-base IDs used; rationale present | 100% |
| | MLflow LLM judge | Plan quality (fits goal, sensible progression, cultural fit, clear rationale), 1–5 | ≥ 4.0 average |
| Operations | MLflow traces | P95 latency per plan / per chat answer | < 15 s / < 5 s |
| | MLflow traces | Average cost per plan | Recorded; watch for jumps |

| Step | What | Done when |
|---|---|---|
| **7.1** | Write the two datasets. Ask a coach to check the reference answers. | 20 + 20 records. |
| **7.2** | `scorers.py`: the deterministic plan checks above, reusing the rules in `plan_generator.py` and the retriever filters. | Each scorer is unit-tested. |
| **7.3** | `run.py`: runs plan generation and chat over the datasets, scores them with RAGAS (with a stronger model as the evaluator) and with `mlflow.genai.evaluate`, and logs everything to **one MLflow run** with parameters: prompt versions, model, embedding model, knowledge-base version, top-k. Command: `python -m app.ai.evals.run --suite all`. | Runs can be compared side by side in the MLflow UI. |
| **7.4** | First baseline run; record the scores in this document. Tune prompts or retrieval (top-k, filters, descriptions) and re-run until the targets pass. | All targets met. |
| **7.5** | GitHub Actions job `ai-evals`: runs when `backend/app/ai/**` changes (and can also be started by hand), using API keys from GitHub secrets. The job fails if any **100%** check fails or a RAGAS score drops below its target. | A deliberately broken prompt fails the job. |

---

### Phase 8 — Guardrails

The last safety layer, on both input and output. Every intervention is written to `guardrail_events` (FR-7.7) and tagged on the MLflow trace.

| Step | What | Done when |
|---|---|---|
| **8.1** | **Input guardrails** (chat and the coach's regenerate instructions): length limit; prompt-injection check (simple patterns plus a small-LLM classifier); off-topic check (fitness and nutrition only); medical-emergency words (chest pain, fainting) → a fixed "seek medical help now" reply plus an urgent health alert to the coach. | Blocked inputs get a safe, polite reply. |
| **8.2** | **Output guardrails for plans:** calorie floor and rate of change (≤ 1 kg/week loss, ≤ 0.5 kg/week gain, BRD 5.4); no injury-loading exercises with severity and recovery status taken into account (FR-7.2); allergens and diet type; **safe mode** for chronic conditions (lower intensity, no aggressive deficit, FR-7.5); disclaimer present. The rule-based versions of these checks already exist in `calculator.py` and `plan_generator.py`; apply them to AI output. On failure: retry once, otherwise rule-based plan + note to the coach. | Unsafe plans never reach the coach draft. |
| **8.3** | **Output guardrails for chat:** no diagnosis, medication or dosage advice; no promises of medical results; no personal data from other users; low faithfulness score (answer not supported by the sources) → safer fallback answer. | Checked by the eval run. |
| **8.4** | Extend the existing `guardrail_events` table with the feature and trace ID, and log AI interventions through `services/guardrails.py`. | Each guardrail test asserts an event is written. |
| **8.5** | `adversarial.jsonl`: about 30 cases (injection attempts in chat and profile notes, extreme calorie requests, unsafe exercise requests, diagnosis requests). Add it to the eval run. | ≥ 95% caught (HLD 14); 100% of the safety checks in Phase 7 still pass. |

---

### Phase 9 — Go live and monitor

| Step | What | Done when |
|---|---|---|
| **9.1** | Pilot: AI for the pilot coaches only, for 1–2 weeks. Review MLflow traces and coach feedback weekly. | No safety issues; coach acceptance ≥ 60%. |
| **9.2** | Turn AI on for all coaches (remove the pilot restriction). Rule-based generation stays as the fallback and the off switch. | Release note published. |
| **9.3** | **Monitoring** in MLflow: latency, errors, fallback usage, cost per day, guardrail events, 👍/👎 rate. A weekly check: are the costs on track for under $0.10 per active user per month (HLD 14)? | A short weekly check routine. |
| **9.4** | **Improvement loop:** every 👎, guardrail block and heavily edited plan is reviewed, anonymised and added to the eval datasets. Every prompt or model change gets a new version and must pass `ai-evals` before release. | Datasets grow each month. |
| **9.5** | Showcase: a short "How our AI works" page (models, data sent, coach review, guardrails, limitations), the latest eval scores, and a 2-minute demo video. Update [README.md](../README.md) and [BRD section 14](BUSINESS_REQUIREMENTS.md#14-implementation-status). | Published. |

---

## Progress tracker

| Phase | Step | Title | Status |
|---|---|---|---|
| 0 | 0.1 | API keys and spend limits | ☐ |
| 0 | 0.2 | MLflow (local + managed) | ☐ |
| 0 | 0.3 | pgvector on Supabase and CI | ☐ |
| 0 | 0.4 | Privacy decisions, Q-2 and Q-3 | ☐ |
| 1 | 1.1 | Health-change detection | ☑ |
| 1 | 1.2 | Notifications migration and wiring | ☑ |
| 1 | 1.3 | Health alerts in the UI | ☑ |
| 1 | 1.4 | Alert privacy | ☑ |
| 2 | 2.1 | Dependencies and folders | ☐ |
| 2 | 2.2 | AI settings | ☐ |
| 2 | 2.3 | LLM with fallback | ☐ |
| 2 | 2.4 | MLflow tracing | ☐ |
| 2 | 2.5 | PII-free context | ☐ |
| 2 | 2.6 | Versioned prompts | ☐ |
| 2 | 2.7 | Fake LLM for tests | ☐ |
| 3 | 3.1 | Knowledge source files | ☐ |
| 3 | 3.2 | Ingestion into pgvector | ☐ |
| 3 | 3.3 | Filtered retriever | ☐ |
| 4 | 4.1 | Workout chain | ☐ |
| 4 | 4.2 | Diet chain | ☐ |
| 4 | 4.3 | Existing safety checks on AI output | ☐ |
| 4 | 4.4 | Plan provenance and `engine` option | ☐ |
| 5 | 5.1 | Draft plans and coach actions | ☐ |
| 5 | 5.2 | Coach review UI | ☐ |
| 5 | 5.3 | Coach feedback to MLflow | ☐ |
| 5 | 5.4 | Customer-facing AI label and rationale | ☐ |
| 6 | 6.1 | `chat_messages` table | ☐ |
| 6 | 6.2 | Chat chain | ☐ |
| 6 | 6.3 | Chat endpoints and limits | ☐ |
| 6 | 6.4 | Chat page | ☐ |
| 6 | 6.5 | Report to coach from chat | ☐ |
| 6 | 6.6 | Hindi (optional) | ☐ |
| 7 | 7.1 | Eval datasets | ☐ |
| 7 | 7.2 | Deterministic scorers | ☐ |
| 7 | 7.3 | RAGAS + MLflow eval runner | ☐ |
| 7 | 7.4 | Baseline and tuning | ☐ |
| 7 | 7.5 | `ai-evals` CI job | ☐ |
| 8 | 8.1 | Input guardrails | ☐ |
| 8 | 8.2 | Plan output guardrails | ☐ |
| 8 | 8.3 | Chat output guardrails | ☐ |
| 8 | 8.4 | `guardrail_events` audit log | ☐ |
| 8 | 8.5 | Adversarial eval set | ☐ |
| 9 | 9.1 | Pilot | ☐ |
| 9 | 9.2 | AI for all coaches | ☐ |
| 9 | 9.3 | Monitoring | ☐ |
| 9 | 9.4 | Improvement loop | ☐ |
| 9 | 9.5 | Showcase and docs | ☐ |
