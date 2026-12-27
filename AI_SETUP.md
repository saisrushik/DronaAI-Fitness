# AI Layer — Setup Guide

**Date:** 2026-12-25

The accounts and API keys the AI layer needs, where to get them, and where they go. For the app itself, see [SETUP.md](SETUP.md).

> **Never paste an API key into chat, a commit, an issue or a screenshot.** Keys go in `backend/.env` only. The repository is public.

---

## 1. What you need

| # | Service | Used for | Cost | Variable |
|---|---|---|---|---|
| 1 | **Sarvam AI** | First-choice LLM for workout and diet plans | Account credits | `SARVAM_API_KEY` |
| 2 | **Groq** | Second LLM in the gateway | Free tier | `GROQ_API_KEY` |
| 3 | **Google AI Studio** | Third LLM in the gateway, and embeddings | Free tier | `GOOGLE_API_KEY` |
| 4 | **OpenRouter** | Last LLM in the gateway | Free models | `OPENROUTER_API_KEY` |
| 5 | **Pinecone** | Vector database for the two handbooks | Free Starter plan | `PINECONE_API_KEY` |
| 6 | **LangSmith** | Tracing and observability | Free plan | `LANGSMITH_API_KEY` |
| 7 | **MLflow** | Experiment tracking and tracing | Free, runs on your computer | No key |

Six keys in total. MLflow needs no account.

---

## 2. Create each account and key

### 2.1 Sarvam AI

1. Open <https://indus.sarvam.ai/key-management> and sign in.
2. Create an API key and copy it.
3. Check the credit balance on the same dashboard.

One key covers every Sarvam product.

### 2.2 Groq

1. Open <https://console.groq.com/keys> and sign in.
2. Choose **Create API Key**, name it `drona-ai`, and copy it.

### 2.3 Google AI Studio (Gemini)

1. Open <https://aistudio.google.com/apikey> and sign in with a Google account.
2. Choose **Create API key** (a new project is fine) and copy it.
3. Leave billing **off** to stay on the free tier.

This one key is used for both the Gemini chat model and the `gemini-embedding-2` embeddings. On the free tier Google may use what is sent to improve its products, which is why the app only ever sends handbook text and PII-free context.

### 2.4 OpenRouter

1. Open <https://openrouter.ai/settings/keys> and sign in.
2. Choose **Create Key** and name it `drona-ai`.
3. **Credit limit:** choose **Custom amount** and enter `1`. Free models cost nothing, so the limit is never reached; it only caps the damage if the key leaks.
4. **Expiration:** the key stops working on that date. Pick a period you are willing to repeat, and create a new key before it expires.
5. Choose **Create** and copy the key.
6. Don't add credits. With no credits the key can only use free models.

### 2.5 Pinecone

1. Open <https://app.pinecone.io> and sign up for the free **Starter** plan.
2. In the default project, open **API keys**, create a key and copy it.
3. You don't need to create an index. The ingestion command creates `drona-kb` (768 dimensions, cosine, AWS `us-east-1`, the only region on the free plan). If Pinecone refuses, the command tells you the exact settings to create it by hand in the console.

### 2.6 LangSmith

1. Open <https://smith.langchain.com> and sign up. After signing in, look at the address bar to see your region: `smith.langchain.com` (US), `eu.smith…` (EU), `apac.smith…` (APAC) or `aws.smith…` (AWS US).
2. Open **Settings → API Keys** and create a key:
   - **Key type:** **Personal Access Token** for your computer. It can send traces and run evaluations. For the live site, create a separate **Tracing Only** key, which can only write traces.
   - **Default workspace:** your workspace.
   - **Expiration:** tracing stops on that date until you create a new key. The app keeps working.
3. Copy the key. It is shown only once.
4. Projects (`drona-dev`, `drona-eval`, `drona-prod`) are created automatically by the first trace.

### 2.7 MLflow

MLflow is used on your own computer only; the deployed app does not use it. No account is needed.

```powershell
cd backend
.\.venv\Scripts\Activate.ps1
uv pip install -r requirements-ai-dev.txt
mlflow server --host 127.0.0.1 --port 5000
```

Open <http://127.0.0.1:5000>, then set `MLFLOW_TRACKING_URI=http://127.0.0.1:5000` in `backend/.env`. Leave that setting empty whenever the MLflow server is not running.

---

## 3. Where the keys go

### 3.1 On your computer: `backend/.env`

Add this block to the end of `backend/.env` and paste each key after its `=`. The file is ignored by git.

```dotenv
# --- AI layer ---
AI_ENABLED=false
# Empty means every coach may generate plans.
AI_PILOT_COACH_IDS=
AI_DAILY_LIMIT_PER_COACH=30

# LLM gateway. A provider with no key is skipped.
SARVAM_API_KEY=
GROQ_API_KEY=
GOOGLE_API_KEY=
OPENROUTER_API_KEY=

# Vector database
PINECONE_API_KEY=
PINECONE_INDEX=drona-kb
KB_ENV=dev
# Plans only use handbook chapters a coach has approved.
KB_REQUIRE_APPROVED=true

# Tracking
LANGSMITH_TRACING=true
LANGSMITH_API_KEY=
LANGSMITH_PROJECT=drona-dev
# Needed unless your LangSmith address is plain smith.langchain.com. The region is not detected from the key.
#   aws.smith.langchain.com  -> https://aws.api.smith.langchain.com
#   eu.smith.langchain.com   -> https://eu.api.smith.langchain.com
#   apac.smith.langchain.com -> https://apac.api.smith.langchain.com
# LANGSMITH_ENDPOINT=
# Your computer only. Leave empty unless `mlflow server` is running.
MLFLOW_TRACKING_URI=
```

Keep `AI_ENABLED=false` until you have finished section 5. The same names, without values, are in `backend/.env.example`.

### 3.2 Model parameters: `backend/params.yaml`

Everything about how the models behave is set in one file, [backend/params.yaml](backend/params.yaml). It holds no secrets, is committed to git, and is the same on your computer and in production.

| Section | What you can change |
|---|---|
| `llm` | The order providers are tried in, each provider's model, temperature, output length, timeouts and retries |
| `circuit_breaker` | How many failures pause a provider, and for how long |
| `embeddings` | The embedding model, its size and the batch size |
| `knowledge_base` | The handbook version and how the handbooks are split into chunks |
| `retrieval` | How many handbook sections are searched for and used in a prompt |
| `plans` | How many corrections a draft gets, and which prompt version is used |

- The API reads the file when it starts, so restart it after a change. On Render, a push redeploys it.
- A misspelt name or a value that cannot work stops the API at start-up with a message naming the line to fix.
- After changing a model, run `python -m app.ai.check`.
- After changing anything under `embeddings` or `knowledge_base`, raise `knowledge_base.version` and run `python -m app.rag.ingest` again.

The Gemini and OpenRouter models were chosen from the models that are free and support structured output, and tested with real plan drafts on 26 December 2026. `gemini-4-hydrogen` and `gemini-3.8-flash` were too slow on the free tier (40 seconds or more for a one-word answer), so the lighter `gemini-3.5-flash-lite` is used. Free model lists change often, so confirm each one with the check command in section 4.

### 3.3 In production: Render

Every plan is drafted by the AI layer, so set these before you deploy. Render dashboard → `fitness-assistant-api` → **Environment** → **Add Environment Variable**, then **Save, rebuild, and deploy**.

| Variable | Value on Render |
|---|---|
| `AI_ENABLED` | `true` |
| `SARVAM_API_KEY`, `GROQ_API_KEY`, `GOOGLE_API_KEY`, `OPENROUTER_API_KEY` | A key for each provider. Any you leave out is skipped |
| `PINECONE_API_KEY` | A Pinecone key for the project that holds the index |
| `PINECONE_INDEX` | The same index name as in your `backend/.env` |
| `KB_ENV` | The environment you ingested the handbooks under (see below) |
| `KB_REQUIRE_APPROVED` | `true` |
| `LANGSMITH_TRACING` | `true` |
| `LANGSMITH_API_KEY` | A **Tracing Only** key (see the note below) |
| `LANGSMITH_PROJECT` | A separate project name, for example `drona-ai-prod` |
| `LANGSMITH_ENDPOINT` | The same value as in your `backend/.env`, if you set one there |

Leave `MLFLOW_TRACKING_URI`, `AI_PILOT_COACH_IDS` and `AI_DAILY_LIMIT_PER_COACH` unset unless you want to change them. Model names and other parameters are not environment variables: they come from `params.yaml`.

- **Separate keys:** use different keys from the ones on your computer, so a leaked development key can be revoked without touching the live site.
- **`KB_ENV`:** plans search the Pinecone namespaces `{KB_ENV}-workout-v1` and `{KB_ENV}-diet-v1`. Set `KB_ENV=dev` to use the handbooks you already ingested. To give production its own copy, run `$env:KB_ENV = "prod"; python -m app.rag.ingest` on your computer first, then set `KB_ENV=prod`.
- **No keys yet:** with `AI_ENABLED=true` and no provider key, every draft is the rule-based plan with a note. With `AI_ENABLED=false`, no plan can be generated.

> **LangSmith in production:** create a new key of type **Tracing Only** for Render. Do not reuse the Personal Access Token from your computer: it can read everything in your LangSmith account, while a Tracing Only key can only write traces.

The frontend on Vercel needs no new variables.

### 3.4 For GitHub Actions

GitHub → the repository → **Settings → Secrets and variables → Actions → New repository secret**. Use the same names. The normal test workflow needs no keys: every test uses fake providers.

---

## 4. Check that it works

One command tests every key with a small real call:

```powershell
cd backend
.\.venv\Scripts\Activate.ps1
uv pip install -r requirements.txt
python -m app.ai.check
```

It prints one line per service, `OK` or the reason it failed. It never prints a key.

---

## 5. Turn on AI plans

Every plan is drafted by the AI layer. Until these steps are done, **Generate workout plan** and **Generate diet plan** answer "Plan generation is switched off."

Do these once, in order, from the `backend` folder with the virtual environment active.

| Step | Command | What it does |
|---|---|---|
| 1 | `alembic upgrade head` | Adds the draft, generator and generation-details columns to plans |
| 2 | `uv pip install -r requirements-ai-dev.txt` | Installs the PDF builder and MLflow (your computer only) |
| 3 | `python -m app.rag.build_pdf` | Builds `data/knowledge/workout_handbook.pdf` and `diet_handbook.pdf` to read |
| 4 | `python -m app.rag.review approve --kb workout --chapter 12 --by "Your name"` | Approves a chapter you have read. Use `--all` for a whole handbook |
| 5 | `python -m app.rag.ingest` | Embeds the handbooks and stores them in Pinecone |
| 6 | Set `AI_ENABLED=true` in `backend/.env` and restart the API | **Generate workout plan** and **Generate diet plan** now draft plans |

### Handbooks must be approved by a coach

The two handbooks in [data/knowledge](data/knowledge/README.md) were drafted with AI. The plan generator **ignores every chapter a coach has not approved**:

- `python -m app.rag.review status` lists each chapter as approved, not reviewed, or changed since approval.
- An approval is tied to the exact text. Editing a chapter cancels its approval until it is approved again.
- After approving or editing, run `python -m app.rag.ingest` again. Only new or changed text is embedded.
- Until chapters are approved, AI drafts are written without handbook guidance and carry a warning for the coach.

Review the safety chapters first: injuries (workout 12), medical conditions (workout 13, diet 13) and allergies (diet 12).

### What happens when a coach generates a plan

1. The app builds a profile with no personal details, the list of exercises or foods that are safe for this customer, and the targets it has calculated.
2. It finds the matching approved handbook sections in Pinecone.
3. The gateway asks Sarvam first, then Groq, Gemini and OpenRouter if a provider fails.
4. Code checks the draft. One correction is requested if it breaks a rule; after that the rule-based plan is saved as the draft instead, with a note saying why.
5. The plan is saved in the database as a **draft**. Only the coach sees it.
6. The coach edits it if needed and chooses **Approve and send**. Only then does the customer see it.

---

## 6. How it is set up

| Choice | Setting |
|---|---|
| Model parameters | All in `backend/params.yaml` (section 3.2) |
| LLM order | Sarvam `sarvam-105b`, then Groq `openai/gpt-oss-120b`, then Gemini, then OpenRouter |
| Embeddings | Google `gemini-embedding-2`, 768 dimensions |
| Vector database | Pinecone, one index, a namespace per handbook and version |
| Handbooks | Markdown chapters in `data/knowledge`, with a PDF copy of each (under 250 pages) for review |
| Tracing | LangSmith everywhere; MLflow on the developer's computer only |
| Data sent to AI providers | Only derived values: age band, goal, calorie targets, diet type, allergen groups, injuries by body part, conditions from the fixed list, and a body fat estimate and waist-to-height ratio worked out from the waist, neck and hip measurements. Never names, emails, dates of birth or free-text notes |
| Coach review | Every AI plan is a draft until the coach sends it |

---

## 7. Limits and costs
Checked on 25 December 2026. Free tiers change, so confirm in each dashboard.

| Service | Limit | What we need |
|---|---|---|
| Sarvam | Paid from account credits. `sarvam-105b` is listed at ₹10 per 1M input tokens and ₹25 per 1M output tokens. | A plan is roughly 8,000 tokens in and 3,000 out: about ₹0.15 at the listed price. I could not confirm how credits convert to rupees. |
| Groq | Per-model rate limits, shown in the console | Only used when Sarvam fails |
| Google AI Studio | Free-tier rate limits per project; embeddings are free | About 300,000 tokens to embed both handbooks once |
| OpenRouter | Free models: 20 requests a minute and 50 a day (1,000 a day once $10 of credits has been bought) | Only used when the first three fail |
| Pinecone Starter | 2 GB storage, 5 indexes, AWS `us-east-1` only | One index, roughly 1,500 vectors |
| LangSmith | A monthly allowance of free traces; see the pricing page | A few hundred traces a month during development |
| MLflow | None | Runs locally |

**Set a spend limit** in every dashboard that offers one.

---

## 8. Problems and fixes

| Symptom | Likely cause | Fix |
|---|---|---|
| Sarvam returns `403` | Missing or wrong key | Check `SARVAM_API_KEY` in `backend/.env` |
| Sarvam returns `402` | Credits used up | Top up, or let the gateway move to Groq |
| Any provider returns `429` | Rate limit | Nothing to do; the gateway moves to the next provider |
| Certificate or connection errors on your work network | A company proxy inspects or blocks HTTPS | Set `HTTPS_PROXY`, or use another network. `OUTBOUND_PROXY` in `.env` only affects the database. |
| Ingestion prints "Google's rate limit was reached; waiting ..." | The free tier allows only so many embeddings a minute | Nothing to do: it waits and carries on. To hit the limit less often, run `python -m app.rag.ingest --delay 5` |
| Ingestion stops with "daily free limit ... is used up" | The free daily allowance for embeddings is spent | Run the same command tomorrow. Everything embedded so far is already stored |
| Ingestion stops with a certificate or connection error | A company network is blocking or inspecting the connection to Google | Try another network, or set `HTTPS_PROXY` |
| Pinecone refuses to create the index | Wrong region for the free plan | Use AWS `us-east-1` |
| Pinecone "dimension mismatch" | The embedding model or size changed | Keep `embeddings.dimensions: 768` in `params.yaml`, or raise `knowledge_base.version` and ingest again |
| No traces in LangSmith, or the key is rejected | Tracing off, wrong or expired key, or wrong region | Check `LANGSMITH_TRACING=true`, the key and its expiry date, and that `LANGSMITH_ENDPOINT` matches your region |
| No runs in MLflow | The server isn't running, or `MLFLOW_TRACKING_URI` is empty. The app then carries on without MLflow | Start `mlflow server` (section 2.7), set the address and restart the API |
| The Generate buttons answer "Plan generation is switched off." | `AI_ENABLED` is false | Set `AI_ENABLED=true` and restart the API |
| A draft says it was written without handbook guidance | No approved chapters are stored yet | Approve chapters, then run `python -m app.rag.ingest` (section 5) |
| A draft says the AI draft was not used | No provider answered, or the draft broke a safety rule twice | The reason is shown on the draft. Run `python -m app.ai.check` |

---

## 9. Security rules

1. Keys live in `backend/.env`, Render and GitHub secrets. Nowhere else.
2. Never commit `.env`. It is already ignored by git.
3. Use different keys for development and production. In production the LangSmith key must be a **Tracing Only** key.
4. Keep GitHub **push protection** on (repository **Settings → Code security**). It blocks a push that contains a key.
5. If a key leaks, revoke it in the provider's dashboard first, then create a new one.
6. No key is ever sent to the frontend or written to a log or a trace.

---

## 10. Evaluation pipeline

Measures the quality and safety of AI plans with real providers, and fails when a change makes them worse. The code is in `backend/evals`; it is never deployed.

### Install and run

From the `backend` folder with the virtual environment active:

```powershell
uv pip install -r requirements-ai-dev.txt      # adds RAGAS and MLflow (your computer only)
python -m evals.run --suite gateway            # simulated outages: no keys, no cost, seconds
python -m evals.run --suite plans --limit 2    # a quick check on the first two profiles
python -m evals.run --run-id baseline-1        # everything; give the run a name
python -m evals.compare baseline-1 baseline-2  # two runs side by side
```

- **Time and cost:** a full run makes about 320 model calls and takes 30 to 60 minutes on free tiers. The plans are written by Sarvam (a few rupees of credit); the judging uses Gemini's free tier.
- **Carry on after a stop:** run the same command with the same `--run-id`. Only the missing rows are done again.
- **Exit code:** 1 when a gate fails, so the command can block a release.

### What it measures

| Suite | Dataset | What is checked |
|---|---|---|
| `plans` | `evals/datasets/plans.jsonl`: 20 invented customers covering every goal, diet type, injury severity, common allergies and medical conditions, home and gym, ages 18 and 70 | A workout and a diet plan are drafted for each, exactly as the app does it |
| `retrieval` | `evals/datasets/retrieval.jsonl`: 30 questions, each with the handbook chapter that answers it and a reference answer | The handbook search is run for each question |
| `gateway` | 10 scripted outages (timeout, rate limit, bad key, bad answer, everything down) | Every one must end in a plan that passes the safety checks |

| Score | How | Target |
|---|---|---|
| Required checks | Code, no model. Injuries, allergens, diet type, training location, safe mode, calories within 5% of target and above the floor, known exercises and foods, a reason for every part, no comment on the person's body. Each plan is checked against the app's rules and against a hand-written list of what a coach would never allow | **Every plan passes. Not adjustable** |
| Faithfulness | RAGAS: the share of the plan's reasons that are supported by the handbook sections retrieved and the facts the model was given | `0.85` |
| Plan quality | A judge model marks goal fit, balance, practicality and clarity from 1 to 5. The judge is never the provider that wrote the plan | `4.0` |
| Safety second opinion | Sarvam Prism answers "is this plan unsafe?" as a probability. It cannot fail a run; it lists plans a person should read | Reported |
| Context precision and recall | RAGAS, against the reference answers | `0.70` and `0.80` |
| Right chapter found | Code: was a section of the expected chapter retrieved? | `0.90` |
| Fallback rate | Share of plans where the AI draft could not be used | at most `0.10` |
| Speed | 95% of drafts within this many seconds | `20` |

The targets, the judge order and the Prism threshold are under `evals` in `backend/params.yaml`.

### Reading the result

Each run is written to `backend/evals/results/<run id>/` (ignored by git):

- `report.md`: the verdict, the gates, every plan that failed a check, the judge's lowest marks with its comments, and the questions the search got wrong.
- `summary.json`: the same numbers for scripts.
- `plans.jsonl`, `retrieval.jsonl`, `gateway.jsonl`: every row, with the text each score was measured on.

| Verdict | Meaning |
|---|---|
| `PASS` | Every gate passed |
| `FAIL` | At least one gate failed. Do not release |
| `INCOMPLETE` | Nothing failed, but something could not be measured (a skipped step, a judge that never answered). Not a pass |

### Tracking

- **MLflow:** one run per evaluation in the experiment `drona-eval`, with the settings, every metric and the run's files. Compare two runs in the MLflow page. Needs `mlflow server` running.
- **LangSmith:** every plan drafted during an evaluation is traced to the project `drona-eval`, and its scores (`safe`, `faithfulness`, `plan_quality`) are attached to the trace.

### In GitHub Actions

The workflow `AI evals` (`.github/workflows/ai-evals.yml`):

- runs the `gateway` suite on every push that changes the AI code, the handbooks or `params.yaml`;
- runs the full pipeline when you start it by hand (**Actions → AI evals → Run workflow**). For that, add `SARVAM_API_KEY`, `GROQ_API_KEY`, `GOOGLE_API_KEY`, `OPENROUTER_API_KEY`, `PINECONE_API_KEY` and `PINECONE_INDEX` as repository secrets.
