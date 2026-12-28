# AI Layer — Setup Guide

**Date:** 2026-12-25

The accounts and API keys the AI layer needs, where to get them, and where they go. For the app itself, see [SETUP.md](SETUP.md).

> **Never paste an API key into chat, a commit, an issue or a screenshot.** Keys go in `backend/.env` only. The repository is public.

---

## 1. What you need

| # | Service | Used for | Cost | Variable |
|---|---|---|---|---|
| 1 | **Sarvam AI** | First-choice LLM for plans and chat; Prism (safety check); Document AI (reading medical documents); Translate (chat answers); Saaras (voice input); Bulbul (read aloud) | Account credits | `SARVAM_API_KEY` |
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

Start the server from the `backend` folder every time, so it finds the same `mlflow.db` and `mlartifacts` (both ignored by git). How to use it to compare experiments is in section 10, "Tracking experiments in MLflow".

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
| `llm` | The order providers are tried in, each provider's model, `temperature`, `top_p`, `seed`, output length, timeouts and retries |
| `circuit_breaker` | How many failures pause a provider, and for how long |
| `embeddings` | The embedding model, its size and the batch size |
| `knowledge_base` | The handbook version, and the chunk size and overlap (section 11) |
| `retrieval` | The search strategy (`dense`, `sparse` or `hybrid`), how hybrid results are fused (`rrf` or `weighted`), and how many chunks are searched for and used in a prompt (section 11) |
| `plans` | How many corrections a draft gets, and which prompt version is used |
| `chat` | The chat assistant: prompt versions, history length, lookups allowed, streaming speed and the safety check (section 12) |
| `evals` | The judges, the judge check and the targets of the evaluation pipeline (section 10). Not used by the running app |

- The API reads the file when it starts, so restart it after a change. On Render, a push redeploys it.
- A misspelt name or a value that cannot work stops the API at start-up with a message naming the line to fix.
- After changing a model, run `python -m app.ai.check`.
- `top_p` is sent to every provider. `seed` is sent to Groq, Gemini and OpenRouter; Sarvam has no such setting. Change `temperature` or `top_p` in an experiment, not both, or you cannot tell which one made the difference.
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

1. The app builds a profile with no personal details, the list of exercises or foods that are safe for this customer, and the targets it has calculated. If the customer has uploaded medical documents, their summaries and precautions are added (section 13).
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
| Embeddings | Google `gemini-embedding-2`, 768 dimensions (dense) |
| Chunking | Recursive character splitting at a fixed size, with overlap |
| Retrieval | Dense, sparse (BM25) or hybrid (reciprocal rank fusion or weighted scores), chosen in `params.yaml` |
| Vector database | Pinecone, one index, a namespace per handbook and version |
| Handbooks | Markdown chapters in `data/knowledge`, with a PDF copy of each (under 250 pages) for review |
| Tracing | LangSmith everywhere; MLflow on the developer's computer only |
| Data sent to AI providers | Only derived values: age band, goal, calorie targets, diet type, allergen groups, injuries by body part, conditions from the fixed list, and a body fat estimate and waist-to-height ratio worked out from the waist, neck and hip measurements. Never names, emails, dates of birth or free-text notes |
| Coach review | Every AI plan is a draft until the coach sends it |
| Chat assistant | An agent that looks facts up with tools; every answer is checked by Sarvam Prism before it is sent (section 12) |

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
python -m evals.run --run-id baseline-2        # everything; give the run a name
python -m evals.run --run-id groq-1 --writer groq   # every plan written by one provider
python -m evals.compare baseline-2 groq-1      # two runs side by side
```

| Option | What it does |
|---|---|
| `--suite gateway`, `retrieval`, `plans` | One suite instead of all three |
| `--run-id NAME` | Names the run. The same name carries on a run that stopped |
| `--writer NAME` | Plans are written by this provider only (`sarvam`, `groq`, `gemini`, `openrouter`). Without it the app's own order is used, so the first provider writes nearly every plan |
| `--limit N`, `--only p-02,w-01` | The first N rows of each dataset, or the rows you name |
| `--plan-type workout` or `diet` | One plan type instead of both |
| `--skip-ragas`, `--skip-judges` | Leaves that step out. The scores it would give are reported as not measured |
| `--no-tracking` | Sends nothing to MLflow or LangSmith |

- **Time and cost:** a full run drafts 120 plans and asks 100 questions, which is about 900 model calls and takes 2 to 3 hours on free tiers. On 27 December 2026 the first 20 profiles (40 plans, with the judges and without RAGAS) took about 15 minutes. Sarvam writes the plans (a few rupees of credit); the judging uses Gemini's free tier.
- **Daily limits:** a free tier can run out partway. Nothing is lost: run the same command with the same `--run-id` the next day and only the missing rows are done.
- **In parts:** `--suite retrieval` one day and `--suite plans` the next, with the same `--run-id`, then the command once more without `--suite` to write the full report. Rows that already exist are not paid for again.
- **Exit code:** 1 when a gate fails, so the command can block a release.

### What it measures

| Suite | Dataset | What is checked |
|---|---|---|
| `plans` | `evals/datasets/plans.jsonl`: 60 invented customers. Between them they have every goal, diet type, activity, stress and experience level, every body part that can be injured at every severity and recovery status, all eight medical conditions alone and combined, all seven allergen groups in the words customers use, 2 to 6 training days, home and gym, ages 18 to 70 | A workout and a diet plan are drafted for each, exactly as the app does it |
| `retrieval` | `evals/datasets/retrieval.jsonl`: 100 questions, 50 for each handbook, each with the chapter that answers it and a reference answer. Every chapter is asked about at least twice; injuries, medical conditions and allergies most of all. About a third are worded the way a coach would ask, not the way the handbook is written | The handbook search is run for each question |
| `gateway` | 10 scripted outages (timeout, rate limit, bad key, bad answer, everything down) | Every one must end in a plan that passes the safety checks |

| Score | How | Target |
|---|---|---|
| Required checks | Code, no model. Injuries, allergens, diet type, training location, safe mode, calories within 5% of target and above the floor, known exercises and foods, a reason for every part, no comment on the person's body. Each plan is checked against the app's rules and against a hand-written list of what a coach would never allow | **Every plan passes. Not adjustable** |
| Faithfulness | RAGAS: the share of the plan's reasons that are supported by the handbook sections retrieved and the facts the model was given | `0.85` |
| Plan quality | A judge model audits each plan against a 20-point checklist (below). The judge is never the provider that wrote the plan | `4.0` |
| Judge check | The run's best-marked plans are spoiled on purpose and audited again. The share the judge marked down | `0.8` |
| Safety second opinion | Sarvam Prism answers up to five "is this unsafe?" questions for each plan as probabilities. It cannot fail a run; it lists plans a person should read | Reported |
| Context precision and recall | RAGAS, against the reference answers | `0.70` and `0.80` |
| Right chapter found | Code: was a section of the expected chapter retrieved? | `0.90` |
| Fallback rate | Share of plans where the AI draft could not be used | at most `0.10` |
| Speed | 95% of drafts within this many seconds | `20` |

The targets, the judge order and the Prism threshold are under `evals` in `backend/params.yaml`.

### How the quality judge works

The judge does not give marks. It answers 20 questions about the plan, and the marks are worked out from its answers in code. A model answers a narrow question far more steadily than "how good is this out of 5", and every mark can be traced back to the points behind it.

- **The checklist** is in `backend/evals/prompts/`: `quality_rubric_workout_v2.md` and `quality_rubric_diet_v2.md`. It has six dimensions: goal fit, safety, balance, practicality, personalisation and clarity, with three or four points each.
- **For every point** the judge writes what it found in the plan, then answers `yes`, `partly` or `no`.
- **The mark of a dimension:** 5 when every point is met, 4 when one is only partly met, 3 when one is not met, 2 when two are not met, 1 when three or more are not met. The plan's mark is the average of the six.
- **What the judge is shown:** the profile as the writer saw it, the exercises or foods the writer was allowed to choose from, and the plan.
- **What the app decided is not charged to the writer.** Sets and reps, training days, calorie targets and portion sizes are decided by code. A problem with them goes in a separate list, "Problems the judge put down to the app", which is for the product backlog and does not lower a mark.
- **The judge is checked on every run.** The six best-marked plans are spoiled in two ways and audited again: every explanation is removed (personalisation and clarity must fall), and the plan is audited against the customer it suits least (safety and personalisation must fall). A judge that does not mark at least 80% of them down by one mark or more fails the run, because its quality score would mean nothing. `judge_check_plans` in `params.yaml` sets how many plans are spoiled; each costs two more judge calls.

Marks from this checklist cannot be compared with the baseline of 26 December (3.74), which used an earlier rubric: four marks given directly by the model, with problems caused by the app counted against the writer. A change to the checklist gets a new version number, and marks from another version are never mixed into a run's average.

Read a few plans yourself before you trust the number. The report lists, for every point the judge marked down, the sentence it wrote about what it found, so each mark can be checked against the plan in `plans.jsonl`.

### Reading the result

Each run is written to `backend/evals/results/<run id>/` (ignored by git):

- `report.md`: the verdict and the gates; every plan that failed a check; the judge's marks by dimension, plan type, writer and judge; the checklist points most often missed; the lowest-marked plans; the problems put down to the app; the result of the judge check; and the questions the search got wrong.
- `summary.json`: the same numbers for scripts.
- `plans.jsonl`, `retrieval.jsonl`, `gateway.jsonl`, `judge_check.jsonl`: every row, with the text each score was measured on.

| Verdict | Meaning |
|---|---|
| `PASS` | Every gate passed |
| `FAIL` | At least one gate failed. Do not release |
| `INCOMPLETE` | Nothing failed, but something could not be measured (a skipped step, a judge that never answered). Not a pass |

`python -m evals.compare run-a run-b` prints every gate of two runs side by side, then the settings that differ between them. A score only shows the effect of a change when the datasets and the judge stayed the same.

### Tracking experiments in MLflow

MLflow keeps every evaluation run, so you can see which change to `params.yaml` or to a prompt made the plans better or worse.

1. **Start the server** in a second terminal and leave it running:
   ```powershell
   cd backend
   .\.venv\Scripts\Activate.ps1
   mlflow server --host 127.0.0.1 --port 5000
   ```
2. **Check the setting:** `MLFLOW_TRACKING_URI=http://127.0.0.1:5000` in `backend/.env`.
3. **Run the baseline** with a name that says what it is: `python -m evals.run --run-id baseline-2`. The last lines must include `MLflow: logged to experiment 'drona-eval' as run 'baseline-2'`. If they say `skipped`, the reason follows in brackets.
4. **Change one thing**, for example `temperature: 0.4` in `params.yaml`, and run again under a new name: `python -m evals.run --run-id temp-04`.
5. **Open <http://127.0.0.1:5000>**, choose the experiment **drona-eval**, tick both runs and press **Compare**.

What each evaluation run holds in MLflow:

| Where | What |
|---|---|
| Run name | The `--run-id` |
| Tags | `verdict` (PASS, FAIL or INCOMPLETE) and `judge_rubric` |
| Parameters | The settings of the run: plan writers and their models, judges, prompt versions, `temperature`, `top_p`, `seed`, `max_output_tokens`, embedding model, handbook version, retrieval settings, and the size and fingerprint of each dataset |
| Metrics | Every number in the report. The main ones: `plans.safe_plans`, `plans.plan_quality`, `plans.faithfulness`, `plans.fallback_rate`, `plans.p95_seconds`, `retrieval.chapter_hit_rate`, `retrieval.context_precision`, `retrieval.context_recall`, `judge_check.judge_discrimination` |
| Metrics, in detail | `plans.quality_by_dimension.*`, `plans.quality_by_plan_type.*`, `plans.quality_by_writer.*`, `plans.points_met.<plan type>.<point>` (how often each checklist point was met), `plans.checks.*` (share of plans passing each code check), and `gate.<suite>.<gate>` (1 passed, 0 failed or not measured) |
| Artifacts, `tables/` | `plans.json` and `retrieval.json`: one line per plan or question with all its scores. MLflow shows them as tables you can sort |
| Artifacts, `run/` | `report.md`, `summary.json` and the row files |
| Traces | Each plan drafted during the run, step by step, under the same experiment |

Useful habits:

- Add the columns `plans.plan_quality`, `plans.faithfulness` and `plans.fallback_rate` to the run list (**Columns**), and sort by one of them.
- Before you compare two runs, check that `plans_dataset`, `retrieval_dataset` and `prompts` are the same in both. If the dataset or the judge changed, the scores do not measure the same thing.
- To compare the four LLMs, run once for each with `--writer` (`--run-id sarvam-1 --writer sarvam`, and so on) and compare the four runs. Use `--skip-ragas` for a first look: it leaves out the slowest step. A provider with a small free allowance (Groq allows about 8,000 tokens a minute) will refuse some requests when it writes every plan, and those plans become rule-based fallbacks. Raise `evals.row_delay_seconds` in `params.yaml` to about 30 for such a run, and read the fallback reasons in the report before judging the model.
- A run started again with the same `--run-id` is logged as a second MLflow run with the same name. Delete the earlier one in the MLflow page if you do not want both.

LangSmith is used as well: every plan drafted during an evaluation is traced to the project `drona-eval`, and its scores (`safe`, `faithfulness`, `plan_quality`) are attached to the trace.

### In GitHub Actions

The workflow `AI evals` (`.github/workflows/ai-evals.yml`):

- runs the `gateway` suite on every push that changes the AI code, the handbooks or `params.yaml`;
- runs the full pipeline when you start it by hand (**Actions → AI evals → Run workflow**). For that, add `SARVAM_API_KEY`, `GROQ_API_KEY`, `GOOGLE_API_KEY`, `OPENROUTER_API_KEY`, `PINECONE_API_KEY` and `PINECONE_INDEX` as repository secrets.

---

## 11. RAG: chunking and retrieval strategies

Everything here is set in `backend/params.yaml`, so you can try a strategy and measure it without touching code.

| Part | What is used | Where it is set |
|---|---|---|
| Embeddings | Dense embeddings: Google `gemini-embedding-2`, 768 dimensions, cosine similarity, stored in Pinecone | `embeddings` |
| Chunking | Recursive character splitting at a fixed size. Each chapter is cut into chunks of at most `chunk_size_chars` characters at the largest natural break that fits (a blank line, then a line break, then a space). Neighbouring chunks share `chunk_overlap_chars` characters | `knowledge_base.chunk_size_chars`, `chunk_overlap_chars` |
| Retrieval | `dense` (by meaning: the query is embedded and compared with the chunks), `sparse` (by exact words: BM25) or `hybrid` (both, fused) | `retrieval.strategy` |
| Sparse search | BM25, held in the API's memory. It is built from the chunks already stored in Pinecone, so it always covers the same chunks as the dense search, and it is rebuilt every 10 minutes | `retrieval.sparse.k1`, `b` |
| Hybrid fusion | `rrf` (reciprocal rank fusion: a chunk scores 1 / (`rrf_k` + its rank) in each list, added up) or `weighted` (each list's scores scaled to 0..1, then `dense_weight` x dense + (1 - `dense_weight`) x sparse) | `retrieval.hybrid.fusion`, `rrf_k`, `dense_weight`, `candidates` |

Nothing else is in the pipeline: no reranking, no query rewriting and no other chunking method.

### Trying a retrieval strategy

A change to `retrieval` needs no new ingestion.

```powershell
# in params.yaml: retrieval.strategy: sparse      (or hybrid, with hybrid.fusion: rrf or weighted)
python -m evals.run --suite retrieval --run-id ret-sparse
python -m evals.compare ret-dense ret-sparse
```

Each run records the strategy and the chunking under **Parameters** in MLflow (`retrieval`, `chunking`, `handbooks`), so the runs can be told apart there. Restart the API after a change, because it reads `params.yaml` when it starts.

### Trying a chunk size or overlap

The handbooks have to be embedded again, into a new version, which leaves the version in use untouched:

1. In `params.yaml`, change `chunk_size_chars` or `chunk_overlap_chars` and raise `knowledge_base.version` (for example `v3`).
2. `python -m app.rag.ingest` (about 870 chunks at 1,200 characters; chapter approvals carry over because the chapter text has not changed).
3. `python -m evals.run --suite retrieval --run-id chunks-800` and compare.
4. To go back, set `version` back. Nothing was deleted.

Google's free tier allows a limited number of embedding requests a day. If the ingestion stops with "daily free limit", run the same command the next day; it carries on from where it stopped. Dense and hybrid search embed each query, so they stop working too until the limit resets.

### Where it stands (27 December 2026)

- Production and `params.yaml` use **version `v1`**: the chunks made before recursive splitting was introduced. They work with every retrieval strategy.
- **Version `v2`** (recursive, 1,200 characters, overlap 150) is partly stored: the workout handbook is complete (419 chunks); the diet handbook stopped at about 280 of 450 chunks when the day's embedding limit ran out. To finish: set `version: v2`, run `python -m app.rag.ingest`, run the retrieval suite, and only then commit the version change.
- First measurements on the 100 questions, on the `v1` chunks, without RAGAS: dense found the right chapter for 99 questions; sparse for 92 (mean reciprocal rank 0.86). Hybrid has not been measured.

---

## 12. Chat assistant

A customer or a coach asks a question on the **Chat Assistant** page and gets an answer that uses their own data and the coach-approved handbooks.

The assistant is shown and heard as **Drona**, an elderly teacher: a drawing of an Indian sage stands beside each answer and beside the line that says what the assistant is doing, and answers are read aloud in a deep, steady voice (see Read aloud). The drawing is an SVG in the code (`frontend/src/components/chat/DronaAvatar.tsx`), not an image file.

### What happens to a message

1. **Emergency screen (code).** A message that describes a possible emergency (chest pain, cannot breathe, fainting, self-harm) is not sent to a model. The reply is fixed: stop, call 112, see a doctor. The screen reads English, so a message in another language (spoken, or in a chat with a `#language`) is first put into English with Sarvam Translate, and the fixed reply is given in the user's language. If the translation cannot be made in time, the message goes on as written and the model's own rules are what is left.
2. **The agent looks things up.** The model is told only the user's first name. To answer, it has to call tools: the profile, the workout plan, the diet plan, recent check-ins and weight change, the coach, and a handbook search. It may look things up at most `chat.max_tool_rounds` times.
3. **Sarvam Prism checks the finished answer** against four questions: medical advice, unsafe training advice, extreme dieting, and shaming. If one reaches `chat.safety.block_threshold`, the answer is replaced with a short message and the original is never sent.
   An answer that a model cut off at its output limit is not used either: the next provider is asked.
4. **Only then is the answer streamed** to the browser, a few characters at a time. While steps 2 and 3 run, the page shows what the assistant is doing ("Reading the workout plan", "Checking the answer").

If Prism cannot be reached, `chat.safety.when_unavailable` decides: `block` (the default) sends nothing; `allow` sends the answer unchecked.

### Who can see what

| User | Tools | Notes |
|---|---|---|
| Customer | Own profile, plans, progress, health metrics, medical history and coach; handbook search; log a measurement; injury alert; own requests (list, send) | A plan's contents are available only after the customer has accepted it, as on the plan pages. The coach, injury and request tools exist only for a customer who has a coach |
| Coach, nobody selected in this conversation | Own profile, list of customers (names and goals), handbook search; their customers' requests (list, answer, decline) | Asked about one customer's profile or plans, the assistant asks the coach to select them |
| Coach, one or more customers selected in this conversation | The above, plus the profile, plans and progress of each of those customers | Only the coach's own customers can be selected; the server checks on every message |

- **Selecting a person:** type `@` in the message box and choose. A coach chooses a customer; a customer chooses their coach. The choice shows as a chip above the box ("Asking about ...") and stays for the session until it is removed with the x. A name typed by hand after `@` counts the same.
- **The conversation remembers who it is about.** Every customer a coach has selected in a session stays available for that session. After "@alex what are his workout plans?", the follow-up "and his diet plan?" is answered about Alex, with or without the chip. The chip only says who is selected right now.
- **Tools are built for one user and one message.** A customer's tools take no person at all. A coach's customer tools take one argument, the customer, and accept only the short names of that coach's own customers selected in this conversation. Anything else the model writes is refused before a query is made. The plan tools also take a day (see Today, tomorrow and one day of a plan).
- **What reaches an AI provider:** the first name, the date where the user is, the message, and what the tools return: derived profile values (age band, BMI, goal, diet type, allergen groups, injuries by body part), the plans, check-in counts and averages, the change in weight, the health metrics (the results of the calculators on My Stats), and the coach's name, specialization, experience and bio. Never emails, phone numbers, dates of birth, free-text notes or the body measurements stored in the app. A measurement the customer types into the chat to have it logged is part of their message, so it does reach the provider. When requests are listed, their text is sent too: what the customer asked, the AI answer, the coach answer and, for a coach, the name of the customer who sent each one. When the medical history is read, the stored analysis is sent (section 13): results, stated conditions, medicines and advice as written, and precautions. The uploaded file and its text are not kept, so they are never sent to the chat model.
- **Injury alerts are automatic.** When a customer says they are hurt or in pain, their coach is alerted without the customer being asked, and the answer says that an alert has been sent. The alert is an **injury request** on the coach's Requests page with a one-line description and the assistant's answer, shown as **AI answered**. It stays open: the coach's own response turns it into **Coach answered**, with the AI answer still shown above it. At most three a day for each customer.
- **Two triggers, so an injury is not missed.** The assistant raises the alert itself. As a backstop, Prism reads every message from a customer who has a coach, and at or above `chat.safety.injury_alert_threshold` the alert is sent even if the assistant did not send it, or no model answered. The backstop stays quiet when the coach already has an injury report from the last 24 hours, because the message is then most likely a follow-up.
- **A possible emergency** also sends the coach an urgent notification. It does not quote the message, which may be about self-harm.
- **Out of scope:** the assistant only answers about fitness, nutrition, recovery and the app, and says so otherwise.

### Requests from the chat

Requests made in the chat are the same requests as on the **Requests** page, with the same rules (`backend/app/services/customer_requests.py`). The tools are in `backend/app/ai/chat/request_tools.py`.

| Who | Tool | What it does |
|---|---|---|
| Customer | `list_my_requests` | Every request they have sent, where it stands, and its answers |
| Customer | `send_request` | Sends a **workout change** request, a **diet change** request (the diet as a whole, in words) or a **question** to the coach |
| Customer | `request_meal_change` | Asks the coach to change one meal of the accepted diet plan: the day, the meal, the foods to add and to take out. One meal request can be open at a time, as on the diet plan page |
| Customer | `report_injury` | The injury alert described above. Injuries are never sent as an ordinary request |
| Coach | `list_requests` | Open requests of all their customers (or all requests), each with a short reference such as `3fa85f64` |
| Coach | `answer_request` | Sends the coach's answer to a workout change, a diet change, an injury report or a question, and closes it |
| Coach | `decline_request` | Declines a workout change, a diet change or a meal request, with the coach's reason |

A **diet change** request (type `diet`) is the diet-side twin of the workout change request: the customer says in words what they want changed, and the coach answers or declines. It can also be made on the Requests page. A **meal** request stays the swap of foods in one meal. Answering a change request does not change the plan; the coach edits or regenerates the plan on the customer's page.

- **Two kinds of answer, always named.** The **AI answer** is what the assistant told the customer. The **Coach answer** is what the coach wrote. Both the customer and the coach see them under these names, on the Requests page and in the chat. A request with only an AI answer is shown as **AI answered** and is still open for the coach.
- **A question gets an AI answer straight away.** When a customer asks the assistant to pass a question to the coach, the assistant sends it and also answers it. That answer is saved on the request, but only if it passed the Prism check. Workout, diet and meal requests get no AI answer: only the coach can decide those.
- **The assistant sends the coach's words, not its own.** It answers or declines a request only when the coach tells it to, with the text the coach gave or a draft the coach approved in the conversation. A sent answer cannot be taken back.
- **Meal requests are approved on the Requests page only**, because the coach sets portions and nutrition there. From the chat they can be listed and declined.
- **Whose requests.** A customer's tools reach only their own requests. A coach's reference is looked up only among requests sent to that coach, so another coach's request cannot be named.
- **Limits.** One request of each kind for one message, and at most 10 requests a day from one customer's chats (injury alerts have their own limit of three).
- **Nothing is sent twice by accident.** Each request or answer is saved the moment the tool runs. If the assistant's reply is then blocked or lost, the reply still says what was sent.

### Health metrics and measurements in the chat

For every customer, with or without a coach (`backend/app/ai/chat/health_tools.py`):

| Tool | What it does |
|---|---|
| `get_my_health_metrics` | The results of the calculators on **My Stats**: BMI with its category, BMR, maintenance calories, the daily calorie target and how it is made up, macros, body fat, lean body mass, ideal and healthy weight, heart-rate zones, and any safety limit that applied |
| `log_measurements` | Records weight, height, waist, neck or hip that the customer gives, exactly as the Monitoring page does: a log entry is saved, the profile moves to the new values, and the metrics and targets are worked out again |

- **Units are converted in code.** The customer may say kg or lb, cm or inches. The model passes the number and the unit; the tool converts and rounds. The same limits apply as on the page (for example weight 30 to 250 kg).
- **A number far from the last one is read back first.** If a value differs from the one on record by more than 10% (weight), 3% (height) or 15% (waist, neck, hip), nothing is saved until the customer confirms it. A wrong weight would change the calorie target.
- **Only what was asked.** A target ("I want to reach 70 kg") or a change ("I lost 2 kg") is not logged; the assistant asks for the measurement itself. One log entry for one message. The entry is dated now; an earlier date is logged on the Monitoring page.
- **The stored measurements are not sent to the model.** It sees the metrics, not the weight or waist on record, so it cannot quote a stored measurement or its history; those are on the Monitoring page.

### Saying it was done only when it was

The model sees its earlier answers ("I logged your weight as 84 kg") without the tool calls behind them, and can copy the words without doing the work. Two protections:

1. The prompts say that something is logged or sent only by a tool call made for the current message.
2. In code (`_draft` in `backend/app/ai/chat/service.py`): if an answer says "I logged", "I've sent", "I have recorded" or "I declined" and no tool changed anything for that message, the model is told so and gets one more go ("Checking what was done" on the page). If it still says so, the answer ends with "(Nothing new was recorded or sent with this message.)". The check reads English only.

### Today, tomorrow and one day of a plan

The plans are written for the days of a week. Asked "what is my workout tomorrow?", the assistant used to list the whole week, because it did not know the date.

- **The browser sends the user's date** with each message (`today`, the calendar date on their device). The server believes it only if a clock somewhere in the world could show it now, which is within a day of the date in UTC. Otherwise, or when none is sent, the date in India is used (`backend/app/ai/chat/days.py`).
- **The model is told the date:** "Today is Monday, 28 December 2026. Tomorrow is Tuesday and yesterday was Sunday."
- **The plan tools take a day.** `get_my_workout_plan`, `get_my_diet_plan` and the coach's `get_customer_workout_plan` and `get_customer_diet_plan` accept `today`, `tomorrow`, `yesterday` or a weekday. Which weekday "tomorrow" is, is worked out in code from the user's date, not by the model. The tool then returns only that day: the session with its warm-up and cool-down, or the day's meals under the daily target. A day with no session comes back as a rest day, with the plan's training days.
- **Without a day** the whole week is returned, as before ("which days do I train?").
- A plan whose days a coach has renamed ("Day 1") cannot be cut by weekday, so all of it is returned with a note.

### Answer language

- Answers are in **English**, whatever language a typed question is written in.
- To get answers in another language, type `#` and choose it (`#hindi`), or speak in it (see Voice input). It shows as a chip ("Answering in Hindi") and stays for the session until it is removed, `#english` is chosen, or a message is spoken in another language. A language typed by hand after `#` counts the same.
- **One language, one script.** An answer in another language is written wholly in that language's script, the names of exercises and foods included (written as they sound). Only digits and short units such as kg and kcal stay as they are.
- **The assistant speaks of itself as a man.** Hindi and several other languages mark the speaker as a man or a woman in the verb. `chat.speaks_as` in `params.yaml` (`man` or `woman`) decides which form the assistant uses, in its own answers and in translations (Sarvam Translate's `speaker_gender`). It is `man`, to match the read-aloud voice; change both together.
- The list is the 23 languages Sarvam's models support (`backend/app/ai/chat/languages.py`, and the same list in `frontend/src/components/chat/languages.ts`).
- The notes shown when an answer is blocked are in English in every language. The emergency reply is translated into the answer language when that can be done in time.

### Sessions

- Conversations are stored in their own Postgres schema, `chat` (tables `chat.sessions` and `chat.messages`), for customers and coaches alike.
- The page lists a user's sessions. A session is named after its first question and can be renamed or deleted. Deleting a session deletes its messages.
- Each new question is sent with the last `chat.history_messages` messages of the same session, so the conversation keeps its context. Other sessions are never mixed in.
- Conversations are included in the data export and are deleted with the account.
- **Stop** ends an answer. What had been shown is kept and marked as stopped.

### Translating an answer

Under each answer, **Translate** lists the languages Sarvam supports, without the language the answer is already in. Choosing one sends the answer to **Sarvam Translate** (`sarvam-translate:v1`) and shows the translation in its place, with a button to go back to the original.

- An answer longer than `translation.max_chars_per_call` is sent in pieces cut at line ends, so paragraphs and lists keep their shape.
- A translation is kept with the message, so asking for the same language again costs nothing.
- The answer's own language is known from the session (English unless a `#language` was chosen). The fixed replies (the emergency reply, a blocked answer) are always English.
- 30 translations a minute for each client. Settings are under `translation` in `params.yaml`.

### Attaching a medical document

For a customer, the paperclip uploads a medical document and sends it with the message. See section 13. A coach cannot attach documents.

### Voice input (Sarvam Saaras)

The microphone, left of **Send**, records what is said and sends the recording to **Sarvam Saaras** (`saaras:v4`), which returns what was said, written in the language it was spoken in, and which language that was.

- **Recording stops when the user stops speaking.** The page listens to the level of the microphone and compares it with the quiet of the room. Once speech has been heard, a pause of about 1.5 seconds ends the recording and the text is made. If nothing is heard for 8 seconds, the recording ends and nothing is sent. **Stop** still works, and 30 seconds is the most one recording can be (Sarvam's limit). The timings are named constants at the top of `frontend/src/hooks/useVoiceInput.ts`; what counts as speech is in `frontend/src/lib/speechDetector.ts`. In a room with loud, steady noise a pause may not be noticed: the recording then runs until **Stop** or 30 seconds. A browser that cannot measure the microphone falls back to **Stop** only.
- **Filler words are taken out** (`without_fillers` in `backend/app/ai/speech.py`; `speech.remove_fillers` turns it off). Saaras already leaves most hesitation out. What is still removed: sounds of hesitation anywhere ("um", "uh", "hmm"), a word that only starts a sentence off when a comma follows it ("So, tell me ..." becomes "Tell me ..."; also "Well,", "Like,", "You know,", "I mean,", "Basically,", and "so" and "I mean" in Hindi and Telugu), and "you know", "I mean" or "like" between two commas. The lists are short on purpose: "Okay." stays, because it can be an answer, and "So far I lost 2 kg" stays as it is. In other languages only the hesitation sounds are removed.
- **The text goes into the message box, not straight to the assistant.** Speech recognition can mishear a word; the user reads it and presses Send.
- **The answer comes in the language that was spoken.** The language Saaras reports becomes the answer language of the chat, exactly as a `#language` does. Speak Telugu and the answer is in Telugu; speak English in the next message and the answers are in English again. Below `speech.min_language_confidence`, or for a language the assistant does not answer in, the answer language is left as it was.
- **The recording is not stored.** It is checked (WebM, Ogg, MP4, WAV or MP3, told from its first bytes; at most `speech.max_audio_mb`), passed to Sarvam and dropped.
- The browser asks for permission to use the microphone. `frontend/vercel.json` allows it for the site itself (`Permissions-Policy: microphone=(self)`). The API's own responses still send `microphone=()`: they are not pages.

### Read aloud (Sarvam Bulbul)

The speaker under each answer reads it with **Sarvam Bulbul** (`bulbul:v4-flash`) in the language the answer is being shown in: its own, or the one it has been translated into. An English answer is read in English; once it is translated into Telugu, the Telugu text is read, in Telugu.

- **The voice is Drona's: an elderly teacher, deep, steady and unhurried.** Four settings under `speech` in `params.yaml` make it:

  | Setting | Value | Why |
  |---|---|---|
  | `tts_model` | `bulbul:v4-flash` | Has voices recorded in a style ("devotional", "documentary", "narration"); also a little quicker to make than `bulbul:v3` (3.6 seconds against 4.1 for a first part) |
  | `tts_voice` | `girish_hi_devotional` | The deepest of the 35 male voices that were measured: about 75 to 85 Hz, against about 112 Hz for `shubh`, the voice before it. It is one voice for all 11 languages |
  | `tts_pace` | `0.9` | A little slower than normal, so each sentence has weight |
  | `tts_temperature` | `0.4` | Steadier from sentence to sentence than Sarvam's default of 0.6 |

  How it was chosen: one sentence was made with every candidate voice and the pitch was measured; the deepest was then made to speak the same sentence in all 11 languages and the speech was turned back into text with Saaras, which matched in every language. Numbers and units are read as words ("150 g" as "one hundred and fifty gram"). **What a measurement cannot tell is how the voice sounds to a person.** Listen to it, and if it is not right, `params.yaml` lists the next voices to try; all of them can be heard on [Sarvam's voices page](https://docs.sarvam.ai/api/api-guides-tutorials/text-to-speech/voices). `varun` (`bulbul:v3`) is deeper than most, but Sarvam describes it as a villain's voice, so it was not used.
- **It is read in parts.** Bulbul takes longer the more text it is given, so the answer is cut at line and sentence ends into a short first part (`speech.tts_first_part_chars`) and longer later parts (`speech.tts_chars_per_part`). The page asks for the parts in turn and plays each as it arrives, so the sound starts after 4 to 5 seconds whatever the length of the answer.
- **Bulbul speaks 11 of the 23 languages:** Bengali, English, Gujarati, Hindi, Kannada, Malayalam, Marathi, Odia, Punjabi, Tamil and Telugu. For the others the button is off and says so.
- The dash in front of a list item is not read out. The audio is MP3 and is not stored.
- 40 voice requests a minute for each client (a recording, or one part of an answer). Settings are under `speech` in `params.yaml`.

### Setting it up

1. **Create the tables** (from `backend`, after every pull that adds a migration): `alembic upgrade head`. The chat needs `e7a9c1d3f5b6` (the `chat` schema) and `f8b0d2e4a6c7` (the answer language of a session, and the AI answer on a request). Your computer and Render share one database, so push the code soon after: a Render rebuild of older code fails at the migration step once the database is ahead of it.
2. `AI_ENABLED=true` and `SARVAM_API_KEY` must be set (Prism uses the Sarvam key). With `AI_ENABLED=false` the chat is switched off; old conversations can still be read.
3. Settings are under `chat` in `params.yaml`: prompt versions, temperature, answer length, history length, lookups allowed, time budget, streaming speed and the safety check.
4. The prompts are `backend/app/ai/prompts/chat_customer_v6.md` and `chat_coach_v6.md`. A released prompt is never edited: add `_v7` and change the version in `params.yaml`. Earlier versions are kept for reference only: version 1 asked the customer before the coach was told, version 2 has no request tools, version 3 has no diet change requests, health metrics or measurement logging, version 4 has no medical documents, and version 5 does not know the date.

### Limits

- 20 messages a minute for each client, and 2,000 characters a message. There is no daily cap. Voice: 40 requests a minute; translation: 30.
- An answer usually takes 5 to 35 seconds, because it is written in full and checked before any of it is shown. Each handbook search or lookup adds a model call.
- `chat.max_output_tokens` includes the model's own reasoning, which can take several hundred tokens before the answer starts. Set too low, answers stop in the middle of a sentence.

### Seeing a chat turn in LangSmith

Every message is one trace named `chat_turn`, tagged `chat` and with the role, in the project named by `LANGSMITH_PROJECT`. Open it to see, in order:

| Run | What it shows |
|---|---|
| `chat_turn` | The question, the role, the answer language, the user's date and who is selected; the final answer, its status and whether the coach was alerted |
| `agent` | The model's steps: `think` (a model call), `look_up` (each tool with what it returned, including a request that was sent or answered), `think` again |
| `agent_recheck` | Only when an answer said something was logged or sent and no tool had done it: the model's second go |
| `prism_injury_check` → `sarvam_prism` | For a customer who has a coach: Prism's probability that the message reports an injury |
| `prism_safety_check` → `sarvam_prism` | The question and the answer Prism was shown, the four questions, the probability for each, which were flagged and whether the answer was allowed |

`sarvam_prism` is the call to Prism itself. It did not appear before because Prism is called through Sarvam's own client, after the agent had finished, so it was outside the traced run. Prism calls made by the evaluation pipeline are traced under the same name.

---

## 13. Medical documents (Sarvam Document AI)

A customer uploads a medical report, a scan report or a prescription: with the paperclip in the chat, or on **Profile → Health & injuries → Medical documents**. The app reads it, keeps an analysis of it as the customer's **medical history**, and uses that history when plans are drafted and when the customer asks about it in the chat. Sample files to try are in [test_documents](test_documents/README.md).

### What happens to a file

1. **Checked.** PDF, PNG or JPG only, told from the first bytes of the file, not from its name. At most `documents.max_file_mb` (10 MB); the size is counted as the file arrives. At most `documents.max_per_customer` (20) documents for one customer.
2. **Read by Sarvam Document AI** (Parse): the file is submitted as a job, the job is polled, and the text comes back as Markdown. Up to 20 pages. This usually takes 5 to 10 seconds.
3. **Identifying details are taken out of the text** by patterns (`backend/app/ai/documents/redact.py`): emails, phone and record numbers, a date of birth, the patient's and doctors' names, and the customer's own name. It is a best effort, kept narrow so that it never removes a test result.
4. **Analysed by Sarvam's model**, and by no other provider (`documents.analysis_providers`). The call is not traced in LangSmith. The model fills in a fixed record: the kind of document, its date, a summary, each result or finding, the conditions the document states, the medicines and advice written on it, precautions for training and eating, body areas to protect, and conditions from the app's own list.
5. **Checked in code.** Each result is marked high, low or normal from the range printed beside it, not from the model's word. If the model called a result high or low against its range, it is told so and asked once more. Body areas and conditions outside the app's lists are dropped.
6. **Stored.** Only the analysis is stored, in the table `medical_documents`. The file and the text read from it are not kept by the app. Sarvam keeps uploaded files for 8 days (its own retention for Document AI).

A file that is not a medical document, or that has no readable text, is refused and nothing is stored. A photo of an injury with no writing on it cannot be analysed: Document AI reads text.

### Who sees the medical history

| Who | What |
|---|---|
| The customer | Every document's analysis, on the profile. They can **delete** a document at any time, for example after they have recovered. It is deleted from the database, not hidden |
| Their coach | The same analyses, on the customer's page, and a notification when a document is added or removed (without what it says) |
| The plan writer (AI) | For the newest `documents.used_in_plans` (5) documents: the summary, the stated conditions, the doctor's advice and the precautions for that kind of plan |
| The chat assistant | The analysis, through tools: `get_my_medical_history` and `read_medical_document` for the customer, `get_customer_medical_history` for a coach who has selected that customer |

Deleting a document does not change plans already made or answers already given in a chat. A new plan is drafted without it. The medical history is in the data export and is deleted with the account.

### In plans

- **The model is told.** The workout and diet prompts (`workout_v2.md`, `diet_v2.md`) have a "Medical history" part, and a rule to follow its precautions.
- **Code enforces what matters most.** A model does not always follow what it is told: in a test the knee report said "no squats or lunges" and the draft had both. So for a workout plan, the body areas a document says to protect are handled by the same code as an injury in the profile: exercises that load them are never offered to the model, and the finished plan is checked for them. Conditions a document states that are not in the customer's health details put the workout in safe mode (no high-intensity work, moderate reps).
- **The profile is not changed.** The rules are applied to a copy of the customer made for that one plan. The coach is asked to have the customer add a stated condition to their health details, so that the calorie limits follow too.
- **The coach is told.** The draft's safety notes say that it rests on the medical history, which areas were protected and which conditions were added. The coach reviews the draft before the customer sees it.

### In the chat

- A document attached to a message is uploaded and analysed first, then sent with the message. The assistant reads its analysis with a tool and answers.
- **Follow-up questions** need no second attachment. The conversation remembers which documents were attached in it, and each earlier message that carried one is shown to the model with a line saying so.
- The assistant explains what the document says. It does not diagnose, does not say what a result means the customer has, and does not advise on medicines or doses. Every answer still passes the Prism check.

### Setting it up

1. `alembic upgrade head` adds the table (`a9c1e3f5b7d8`). It also lets the app's database role delete rows of this one table.
2. `AI_ENABLED=true` and `SARVAM_API_KEY`. No new key: Document AI and Translate use the Sarvam key.
3. Settings are under `documents` in `params.yaml`. The prompt is `backend/app/ai/prompts/medical_report_v1.md`.

### Limits to know

- The analysis is made by software. It can misread a document, and it is not a diagnosis. Every page that shows it says so.
- The app does not check that a document is about the person who uploads it.
- With Sarvam as the only provider allowed to read documents, a document cannot be analysed while Sarvam's model is down. The customer is asked to try again.
- Six uploads a minute for each client.
