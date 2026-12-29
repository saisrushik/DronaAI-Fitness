# DronaAI.fit

A web application where **coaches** build personalized workout and diet plans for their **customers**, driven by deterministic health calculators.

Design docs: [High-Level Design](docs/HIGH_LEVEL_DESIGN.md) · [Business Requirements](docs/BUSINESS_REQUIREMENTS.md) · [AI Setup](AI_SETUP.md)

**Setting up for the first time? Follow [SETUP.md](SETUP.md).**

---

## What's built

### Authentication
- Sessions use **httpOnly cookies** that JavaScript can't read: a 15-minute access token and a refresh token. The refresh token is rotated on every use and only sent to `/auth/*`.
- **Keep me signed in** is a choice at login. Ticked: the sign-in lasts 7 days on that device, extended each time it is used. Not ticked: it ends when the browser is closed, and after 12 hours without use.
- Opening the login or sign-up page while signed in goes straight to your own pages.
- Every session is stored server-side, so logout takes effect immediately. **Log out on all devices** ends every session. Changing your password, email or role signs out your other devices.
- Replaying an already-used refresh token is treated as theft and ends that session.
- Passwords hashed with bcrypt; complexity enforced (8+ chars, uppercase, number, special).
- Signing up logs you straight in — the app sends no email.
- Two roles: **customer** and **coach**. Each gets its own profile table.
- First-time users are forced to complete their profile before anything else opens up.

### Consent & safety
- **Share codes** — a coach can only add a customer who gives them their code. There is no way to browse or discover other users.
- **Plan approval** — a plan the coach has sent stays hidden until the customer accepts it, along with a medical disclaimer. The API withholds the plan body, so this isn't just a UI gate.
- **Medical disclaimer** must be accepted at registration and is shown on every plan.
- **Safety rules** — safe mode for medical conditions, limits on how fast weight may change, injury handling by severity and recovery, and strict allergen filtering. Every intervention is logged. Full rules are in [BRD 7.7.1](docs/BUSINESS_REQUIREMENTS.md).
- **Health alerts** — the coach gets an in-app alert when a customer's injuries, allergies or medical conditions change.
- **Age limit** of 18–70 enforced at registration (BRD FR-7.6).

### Your data (GDPR, BRD FR-1.9 / FR-1.10)
- **Download my data** — profile, plans, measurements, medical history, progress logs, requests, notifications and sign-in sessions as one JSON file.
- **Delete account** — password-confirmed and permanent. The `users` row is deleted and foreign keys cascade to everything the user owns.
- When a coach deletes their account, their customers are released and notified. They keep their plans and request history.
- **Leave coach** — a customer can remove their coach's access at any time. Pending requests are closed and the coach is notified. To change coach, the customer then gives their share code to the new coach.

### Customer experience
- Sign-up collects name, email, password, date of birth, gender and country.
- First login opens a **step-by-step onboarding wizard** (BRD FR-1.5) covering body measurements, activity level, goal, diet (type, budget, restrictions), health (medical conditions, stress, injuries) and workout preferences (experience, gym or home, days per week), followed by a review step.
- Injuries are structured records (BRD 4.1.6): body part, severity, recovery status, optional date and notes.
- Choosing a medical condition shows a medical disclaimer and adds a doctor's-check note to every plan.
- `full_name` is derived from first + last name; **age is derived from date of birth**, so it never goes stale.
- After onboarding, everything can be edited on the profile page. If the customer has a coach, the coach is told about the change (FR-1.8).
- Read-only view of the plans their coach created for them; they can ask for meal swaps, workout changes, diet changes, report injuries or ask questions through **Requests**. The workout plan page shows the plan only; exercises are ticked off in the daily check-in.
- **My Stats** (FR-2.11): all 10 calculators on one page, current measurements, and a breakdown of the daily calorie target. Every result has a **"How this is calculated"** panel showing the formula with the customer's own numbers (FR-8.1).
- **Metric or imperial** (FR-2.12): a per-account setting. Weight in kg or lb, height in cm or feet and inches, circumferences in cm or inches, for both entry and display. Data is always stored in metric.

### Progress tracking & weekly reviews
- **Daily check-in**: tick off planned exercises, log other activity, mark each meal as followed / something else / skipped, and record mood, energy, soreness, sleep and weight.
- Dashboard with streak, workout and meal adherence, sleep, and weight and wellness charts. Body measurements are logged on the **Monitoring** page, which also shows their trends and history.
- **Weekly review** (FR-5.6), created automatically after each week with at least 3 logged days:
  - Summarises adherence, wellness and the weekly weight trend against the rate the goal expects.
  - Suggests a calorie change (FR-5.7) when weight is off track: ±50–200 kcal per review, ±500 kcal in total.
  - Flags losing more than 1 kg/week or gaining more than 0.5 kg/week.
  - Suggests no calorie change when fewer than 70% of meals followed the plan.
  - The coach applies or dismisses the suggestion.
  - Full rules are in [BRD 7.5.1](docs/BUSINESS_REQUIREMENTS.md).

### Coach experience
- Customer dashboard: roster with each customer's key metrics and plan counts.
- Adds customers by entering the share code the customer gave them.
- Customer detail page with the full profile, health and injury details, all health metrics, weekly reviews and plan generation.
- Reviews customer requests, approves meal swaps (adding nutrition for new foods) and edits meals directly.
- **Applies or dismisses** weekly-review calorie suggestions. Applying one changes the customer's calorie target straight away.
- A banner offers **Regenerate** when a plan is older than a profile change or an applied calorie adjustment.
- **Previous plans** are folded away: coach and customer see the current workout and diet plan, with older ones behind **Show previous workout plans** / **Show previous diet plans**.
- **Only coaches can generate plans**, and only for customers on their own roster.
- **Every plan starts as an AI draft:** **Generate workout plan** and **Generate diet plan** ask the AI layer for a draft. Only the coach sees it; they edit it, then choose **Approve and send**, or discard it.

### Health metrics (all 10 calculators from BRD section 5)

| Metric | Method |
|---|---|
| BMI | WHO and Asian/Indian classifications; the Asian one is shown first for customers in India |
| BMR | Mifflin-St Jeor |
| TDEE | BMR × activity multiplier |
| Calorie target | Adjusted for each of the 8 BRD goals (e.g. lean bulk +250, aggressive bulk +500, strength +150), plus any coach adjustment from weekly reviews, with safety floors (1500 kcal men / 1200 women) |
| Macros | Protein g/kg by goal (recomp highest at 2.4), fat 25% of calories (20% for endurance; min 0.8 g/kg), carbs remainder |
| Body fat % | US Navy method (waist, neck, + hip for women) |
| Lean body mass | Boer formula |
| Ideal weight | Devine formula |
| Healthy weight range | WHO and Asian BMI bands |
| Heart rate zones | Tanaka max HR, 5 zones |

### Plan generation
Every plan is drafted by the AI layer (see [AI plan drafts](#ai-plan-drafts)). The rules below still do three jobs: they set the numbers, they decide which exercises and foods the AI may choose from, and they produce the plan that is saved as the draft if the AI cannot produce a valid one. There is no button or API option that asks for a rule-based plan.

**Workout plans** are built from the customer's goal and preferences:
- Each of the 8 goals has its own sessions and rep range (e.g. strength 3–5 reps, endurance 15–20).
- Days per week (2–6) trims or repeats the sessions across the week.
- Experience sets the volume: beginners get one set fewer, advanced lifters one more. High stress removes one set.
- Home training swaps gym lifts for bodyweight and resistance-band exercises.
- Exercises that load an injured body part are removed, and the plan lists what was removed and why.

**Diet plans** are a full week: 7 days × 4 sessions (breakfast, lunch, snack, dinner).
- Menus rotate so no two consecutive days repeat.
- Portions scale to each session's calorie share, clamped to stay realistic.
- Respects diet type (vegetarian / eggetarian / non-vegetarian / vegan) and filters out allergens.
- Protein, carbs and fat shown **per item, per session, per day and per week**.
- UI is a nested accordion: click a weekday → see 4 sessions → click a session → see the menu.

### AI plan drafts
The only way to generate a plan, so plans cannot be generated until the AI layer is set up and `AI_ENABLED=true` (see [AI_SETUP.md](AI_SETUP.md)). The AI chooses and explains; code still decides every number and enforces every safety rule.

- **What the AI does:** picks exercises or meals from a list the app has already filtered for the customer's injuries, conditions, diet type and allergies, and writes a reason for each choice.
- **What code does:** training days, sets, reps, calorie and macro targets and portion sizes. It rejects any exercise or food that was not on the list, and any text that comments on the customer's body or measurements.
- **Knowledge handbooks:** two handbooks in [data/knowledge](data/knowledge/README.md) (workout and diet) are split into fixed-size chunks (recursive character splitting), embedded with Google `gemini-embedding-2` and stored in Pinecone. They are searched by meaning (dense), by exact words (sparse, BM25) or both (hybrid, fused by reciprocal rank fusion or weighted scores); the strategy is one line in `params.yaml`. The matching sections guide each draft and are listed on it. **Only chapters a coach has approved are used.**
- **LLM gateway:** tries Sarvam, then Groq, then Google Gemini, then OpenRouter. A failing provider is retried once, then skipped and paused.
- **Always a safe result:** a draft that breaks a rule gets one correction. If it still fails, or no provider answers, the rule-based plan is saved as the draft instead and the coach is told why.
- **Coach review:** every plan is stored as a draft. The customer sees nothing until the coach sends it, and is notified when they do.
- **Privacy:** providers receive only derived values (age band, goal, targets, diet type, allergen groups, injuries by body part, and a body fat estimate and waist-to-height ratio worked out from the waist, neck and hip measurements), and, when the customer has uploaded medical documents, the summaries and precautions the app keeps of them. Never names, emails, dates of birth or free-text notes.
- **Tracing:** every request is traced in LangSmith (and in MLflow on a developer's computer), and the trace ID is stored on the plan.
- **One place for model parameters:** models, provider order, temperature, top-p, seed, timeouts, retries, embedding and retrieval settings are all in [backend/params.yaml](backend/params.yaml). Keys and switches stay in `backend/.env`.
- **Evaluation pipeline:** `python -m evals.run` drafts plans for 60 invented customers and asks the handbooks 100 questions with real providers, then scores them: code checks for safety (must be 100%), RAGAS for faithfulness and retrieval, a judge model that audits each plan against a 20-point checklist, and Sarvam Prism as a safety second opinion. The judge is checked too: plans spoiled on purpose must be marked down. Runs are tracked in MLflow. It also replays 10 simulated provider outages. A failed gate exits with an error. See [AI_SETUP.md](AI_SETUP.md), section 10.
- Built with LangChain and LangGraph. Code is in `backend/app/ai` (gateway, plan workflow, chat agent), `backend/app/rag` (handbooks, Pinecone) and `backend/evals` (evaluation, never deployed).

### Chat assistant

Customers and coaches can ask questions on the **Chat Assistant** page. See [AI_SETUP.md](AI_SETUP.md), section 12.

- **An agent, not a prompt full of data:** the model is told only the user's first name. It calls tools to read the profile, the plans, recent progress, the coach, and the coach-approved handbooks, and each tool can read only what that user may see.
- **Mentions:** a coach types `@` to choose one of their own customers and ask about them; a customer types `@` to ask about their coach. The conversation remembers who it is about, so a follow-up such as "and his diet plan?" needs no second mention.
- **Answer language:** answers are in English unless another language is chosen. Typing `#` and a language (`#hindi`), or speaking in a language, switches the chat to one of the 23 languages Sarvam supports. An answer is written in one language and one script.
- **Safety:** a message that describes a possible emergency gets urgent-care advice from code, with no model involved; a message in another language is put into English first so the same screen reads it. Every other answer is checked by **Sarvam Prism** before the user sees any of it; a flagged answer is replaced. The assistant does not diagnose, advise on medicines or change a plan.
- **Streaming:** the checked answer is streamed to the page, which shows what the assistant is doing while it works. An answer can be stopped.
- **Sessions:** conversations are kept in a separate `chat` database schema. Each user sees their own sessions, can switch between them, rename and delete them. A new question is sent with the earlier messages of the same session.
- **Health metrics and measurements:** a customer can ask for their health metrics (BMI, calorie and macro targets, body fat and the other calculators) and can have a measurement logged ("log my weight, 84 kg"). Units are converted in code, and a number far from the last one is read back before it is saved.
- **Requests from the chat:** a customer can ask the assistant to send their coach a question, a workout change, a diet change or a meal change, and to say what became of earlier requests. A coach can list their customers' requests and have the assistant send their answer or decline one. Answers are always named: **AI answer** (the assistant's) and **Coach answer** (the coach's).
- **Injury alerts:** when a customer says they are hurt, their coach is alerted without being asked. The alert is an injury request on the coach's Requests page, shown as **AI answered** with the assistant's answer, and stays open for the coach's own response. Prism reads each message as a backstop, so the alert does not depend on the model alone.
- **Safety concerns:** a question about a dangerous practice, and a message that may describe an emergency, each raise a **safety concern** request with the coach, with what the customer was told beside it. An emergency never quotes the customer's words.
- **Phone calls to the coach:** for an injury, a dangerous-practice question or a possible emergency, a **Sarvam Voice Agents** agent phones the coach (if they gave a number and agreed to calls, between 05:00 and 22:00 India time), says what happened and what the assistant answered, and asks for a reply. The reply is read back and sent only after the coach says yes; it then shows as **Coach answer · by phone** and closes the request. If nobody picks up, the coach is phoned once more a minute later. Off until the Sarvam workspace is set up: [AI_SETUP.md](AI_SETUP.md), section 14.
- **Traced end to end:** each message is one LangSmith trace, `chat_turn`, with the agent's steps and both Prism checks inside it. Every use of a Sarvam product is a run tagged `sarvam`: the language model, Prism, Translate, Saaras, Bulbul, Document AI and Voice Agents. A recording, a medical report and a phone number are never copied there ([AI_SETUP.md](AI_SETUP.md), section 15).
- **Medical documents:** a customer attaches a medical report, a scan report or a prescription (PDF, PNG or JPG) in the chat or on the profile. **Sarvam Document AI** reads it and Sarvam's model analyses it; only the analysis is kept, as the customer's medical history. The customer can ask about it over several messages, their coach sees it, and it is used when plans are drafted. Body areas a document says to protect are left out of workout plans by code, not left to the model. The customer can delete a document at any time. See [AI_SETUP.md](AI_SETUP.md), section 13, and the samples in [testdata_medical_documents](testdata_medical_documents/README.md).
- **Translation:** any answer can be translated with **Sarvam Translate** into any supported language except the one it is already in.
- **Voice input:** the microphone records until the user stops speaking (30 seconds at most); **Sarvam Saaras** turns it into text in the message box and tells which language was spoken, and the answer comes in that language. Filler words ("um", a leading "So,") are taken out. The recording is not stored.
- **Read aloud:** **Sarvam Bulbul** reads an answer in the language it is shown in (its own, or the one it was translated into), in short parts so the sound starts within a few seconds. Available in 11 of the languages. The voice is that of Drona, an elderly teacher: deep, steady and unhurried.
- **Today and tomorrow:** the assistant knows the user's date, so "what is my workout tomorrow?" is answered for that one day, and a day without a session is a rest day.
- **Drona:** the assistant is shown as an Indian sage beside each answer.
- **Regenerate:** the latest answer can be written again, in place. An answer that sent or recorded something is not.
- **Health conditions:** asked what to take care of with a condition, the assistant gives the general precautions for training and eating from the coach-approved handbooks. It never names a medicine, a tablet or a dose.
- **Guardrails:** **NVIDIA NeMo Guardrails** runs a policy of rails around the assistant. On the message: prompt injection, questions about dangerous practices (steroids, fat burners, purging) and off-topic messages get a fixed reply. On the answer: leaks, medicines brought up, calories under the safety floor, Sarvam Prism's safety questions, and facts that nothing the assistant looked up contains. An answer that fails is written again once, then replaced by a short note. Phone, Aadhaar, PAN and card numbers and email addresses are masked before a message is stored.

---

## Tech stack

| Layer | Choice |
|---|---|
| Frontend | React 18, TypeScript, Vite, Tailwind CSS, React Router |
| Backend | Python 3.11, FastAPI, Pydantic v2 |
| Database | PostgreSQL 17 (Supabase free tier), SQLAlchemy 2 async, Alembic |
| Auth | PyJWT + bcrypt |
| AI layer | LangChain, LangGraph, LLM gateway (Sarvam, Groq, Gemini, OpenRouter), Google embeddings, Pinecone, LangSmith, MLflow, RAGAS, Sarvam Prism (chat safety check and evaluation), NVIDIA NeMo Guardrails (chat guardrails), Sarvam Document AI (medical documents), Sarvam Translate (chat answers), Sarvam Saaras (voice input), Sarvam Bulbul (read aloud) |
| Package manager | `uv` (backend), `npm` (frontend) |

---

## Project structure

```
.
├── backend/
│   ├── alembic/versions/       # Database migrations
│   ├── app/
│   │   ├── ai/                 # AI core: LLM gateway, plan workflow (LangGraph), prompts, tracing
│   │   ├── rag/                # Handbooks: chunking, embeddings, Pinecone, coach approval, PDFs
│   │   ├── api/
│   │   │   ├── deps.py         # Auth dependencies + role guards
│   │   │   └── routes/         # auth, coach, plans, progress, measurements, requests, notifications, health
│   │   ├── core/               # Config, JWT/password helpers, rate limits
│   │   ├── db/                 # Models and async session
│   │   ├── schemas/            # Pydantic request/response models
│   │   └── services/           # Calculators, plan generator, weekly review, sessions, data export
│   ├── evals/                  # Evaluation pipeline: datasets, scorers, RAGAS, judges, gates, report
│   ├── params.yaml             # Model parameters for the AI layer (no secrets)
│   └── scripts/                # seed.py, reset_data.py, create_app_role.py
├── data/knowledge/             # Workout and diet handbooks (Markdown source + PDF copies)
├── frontend/src/
│   ├── components/             # Navbar, plan views, metrics panel, onboarding wizard, unit inputs
│   ├── context/                # Auth and notification state
│   ├── lib/                    # API client (with token refresh), units, profile options
│   └── pages/                  # Landing, auth, profile, stats, plans, progress, coach pages
└── docs/
```

---

## Data model

```
users (auth)
  ├─ 1:1 → coaches
  └─ 1:1 → customers

coaches 1 ─── N customers        # one coach trains many customers
customers 1 ─── N workout_diet_plans, body_measurements, progress_logs,
                  customer_requests, weekly_reviews
```

| Table | Holds |
|---|---|
| `users` | email, password_hash, first_name, last_name, role, unit_system (metric/imperial), disclaimer_accepted_at |
| `auth_sessions` | One row per signed-in device: current/previous refresh token id, remember (keep me signed in), expires_at, revoked_at, `user_id` |
| `coaches` | specialization, years_experience, bio, phone_number and calls_agreed_at (for phone calls about customers; both empty until the coach chooses) |
| `customers` | share_code, date_of_birth, gender, country, height, weight, waist, neck, hip, activity_level, primary_goal, diet_type, budget_level, stress_level, training_experience, training_location, training_days_per_week, dietary_preferences (JSONB), medical_conditions (JSONB), injuries (JSONB: body_part, severity, recovery_status, date_of_injury, notes), profile_updated_at, calorie_adjustment (kcal/day from weekly reviews), `coach_id` |
| `workout_diet_plans` | plan_type, title, content (JSONB), approved_at, status (draft/sent/discarded), sent_at, generator (rules/ai), generation_meta (JSONB: model, prompt version, handbook sources, trace ID), `customer_id`, `coach_id` (cleared if the coach deletes their account) |
| `body_measurements` | recorded_at, weight, height, waist, neck, hip — one row per weigh-in or measurement |
| `medical_documents` | file_name, file_type, size, pages, source (profile/chat), analysis (JSONB: summary, findings, conditions, medicines, advice, precautions). The medical history; the file itself is not stored |
| `progress_logs` | One row per customer per day: workout (JSONB), meals (JSONB), mood, energy, soreness, sleep_hours, notes |
| `customer_requests` | request_type (meal/workout/diet/injury/query/safety), status, description, requested/approved meals (JSONB), coach_note (the coach answer), answered_by_phone, ai_answer (the chat assistant's answer) |
| `coach_calls` | One row per phone call to a coach about a request, or the reason it was not placed: reason, status, outcome, note, duration. Not what was said |
| `notifications` | message, kind (general/health/health_urgent), read_at, optional `request_id` and `customer_id` |
| `guardrail_events` | Safety audit log: source, rule, action (blocked/adjusted/warned), detail, `customer_id`, optional `plan_id` |
| `weekly_reviews` | period_start/end, stats (JSONB), summary, recommended_adjustment, status (open/applied/dismissed/superseded/none) |

---

## API

All routes are prefixed with `/api/v1`. Interactive docs at http://localhost:8000/docs.

| Method | Endpoint | Access |
|---|---|---|
| POST | `/auth/register` | Public — creates the account and starts a session |
| POST | `/auth/login` | Public — starts a session (access + refresh cookies) |
| POST | `/auth/refresh` | Refresh cookie — rotates it and issues a new access cookie |
| POST | `/auth/logout` | Public — ends this session and clears the cookies |
| POST | `/auth/logout-all` | Authenticated — ends every session for the account |
| GET | `/auth/me` | Authenticated |
| PUT | `/auth/me/account` | Authenticated — name, email, role, gender, date of birth, country |
| PUT | `/auth/me/password` | Authenticated — needs the current password; signs out other devices |
| PUT | `/auth/me/preferences` | Authenticated — metric or imperial units |
| GET | `/auth/me/export` | Authenticated — downloads all of the user's data as JSON |
| POST | `/auth/me/delete` | Authenticated — password-confirmed permanent deletion |
| PUT | `/auth/me/customer-profile` | Customer |
| PUT | `/auth/me/coach-profile` | Coach |
| GET | `/coach/customers` | Coach |
| POST | `/coach/customers/link` | Coach — add by share code |
| GET | `/coach/customers/{id}` | Coach — own customers only; includes weekly reviews |
| POST | `/coach/customers/{id}/remove` | Coach — ends coaching |
| POST | `/coach/customers/{id}/plans` | Coach — own customers only. Drafts the plan with AI and saves it as a draft only the coach can see |
| POST | `/coach/plans/{id}/send` | Coach — approve an AI draft and release it to the customer |
| POST | `/coach/plans/{id}/discard` | Coach — hide a draft the customer never saw |
| PUT, DELETE | `/coach/plans/{id}/meals` | Coach — edit or remove one meal of a diet plan |
| POST | `/coach/reviews/{id}/apply` | Coach — apply a weekly review's calorie suggestion |
| POST | `/coach/reviews/{id}/dismiss` | Coach — keep the current calorie target |
| GET | `/plans/mine` | Customer — sent plans only; content withheld until approved |
| POST | `/plans/{id}/approve` | Customer |
| GET | `/plans/my-coach` | Customer |
| POST | `/plans/my-coach/leave` | Customer — ends coaching |
| GET, POST | `/measurements` | Customer — measurement history / log a measurement |
| GET, POST | `/medical-documents` | Customer — medical history / upload a document (the file is the request body) |
| DELETE | `/medical-documents/{id}` | Customer — delete a document from the medical history |
| POST | `/chat/messages/{id}/translate` | Translate an answer into another language |
| POST | `/chat/messages/{id}/speech` | One part of an answer read aloud (MP3) |
| POST | `/chat/messages/{id}/regenerate` | The latest answer written again in place (streamed) |
| POST | `/chat/transcribe` | A voice recording (the request body) turned into text, with the language spoken |
| GET | `/progress` | Customer — daily check-ins |
| PUT | `/progress/{date}` | Customer — save a day's check-in |
| POST | `/progress/{date}/exercises` | Customer — tick a planned exercise on or off |
| GET | `/progress/reviews` | Customer — weekly reviews (creates this week's when due) |
| GET, POST | `/requests` | Coach or customer — list / customer raises a request |
| POST | `/requests/meal` | Customer — meal swap request |
| POST | `/requests/{id}/approve-meal`, `/resolve`, `/reject` | Coach |
| POST | `/coach-calls/result` | Sarvam Voice Agents — the result of a phone call to a coach. Accepted only with that call's secret |
| GET | `/notifications` | Authenticated |
| POST | `/notifications/{id}/read`, `/notifications/read-all` | Authenticated |
| GET | `/health`, `/ready` | Public |

Authorization is enforced server-side, not just hidden in the UI: customers get `403` on coach endpoints, and coaches get `403` on customers who aren't theirs.

The API accepts the access cookie or an `Authorization: Bearer` header carrying the same access token, so scripts and tests can still call it directly.

---

## Demo accounts

All seeded accounts use the password `Password123!`.

| Email | Role | Notes |
|---|---|---|
| `coach.maria@example.com` | Coach | 3 customers |
| `coach.raj@example.com` | Coach | 1 customer |
| `alex@example.com` | Customer | UK, lose fat, beginner, high stress, lower back injury, no dairy |
| `priya@example.com` | Customer | India, lean bulk, vegetarian, PCOS, peanut allergy |
| `diego@example.com` | Customer | Mexico, lose fat, trains at home, hypertension, recovered knee surgery |
| `lena@example.com` | Customer | India, endurance, vegan, advanced, 5 days a week |
| `sam@example.com` | Customer | No coach, sign-up details only — goes through the onboarding wizard |

Each seeded customer gets a workout plan (pre-approved) and a diet plan (left pending, so you can
see the approval step). Share codes are printed when you run the seed script.

---

## Production hardening

| Measure | Status |
|---|---|
| httpOnly cookie sessions | Done |
| Server-side session revocation, short-lived access tokens, rotating refresh tokens | Done |
| Password complexity | Done |
| Rate limiting (10 logins/min, 5 registrations/hour) | Done |
| Consent required before a coach sees customer data | Done |
| Customers can withdraw coach access themselves | Done |
| Data export and account deletion (GDPR) | Done |
| Plan contents withheld until the customer approves | Done |
| AI plans are drafts until the coach reviews and sends them | Done |
| No personal details sent to AI providers; AI output checked by the existing safety rules | Done |
| Medical disclaimer + 18–70 age limit | Done |
| Security headers (nosniff, DENY framing, HSTS in prod) | Done |
| API docs disabled in production | Done |
| Least-privilege database role | Done — run `python -m scripts.create_app_role`. It can delete only from `users`, for account deletion |
| Test suite (auth, sessions, account deletion, authorization, calculators, plan safety, onboarding, weekly reviews, production settings) | Done |
| CI on push and PR (tests, migrations on real Postgres, frontend build) | Done |
| Unsafe production settings stop the deploy | Done |

Still outstanding, and worth doing before a large launch:

| Area | Outstanding |
|---|---|
| Passwords | No reset flow for forgotten passwords (BRD FR-1.4) |
| Observability | No structured logging or error tracking (Sentry) |
| Scale | Coach customer lists are unpaginated; revoked/expired `auth_sessions` rows aren't pruned |

See [SETUP.md](SETUP.md#deploying) for the deployment guide.

---

## Everyday commands

```powershell
# Backend (from backend/)
.\.venv\Scripts\Activate.ps1
uvicorn app.main:app --reload --reload-dir app
pytest

python -m app.ai.check          # test every AI key with one small call
python -m app.rag.review status # which handbook chapters a coach has approved
python -m app.rag.ingest        # embed the handbooks into Pinecone
python -m evals.run             # evaluate AI plans and handbook search (needs requirements-ai-dev.txt)

python -m scripts.seed          # insert demo data (skips existing accounts)
python -m scripts.reset_data    # wipe all users, coaches, customers and plans

alembic revision --autogenerate -m "message"   # after changing a model
alembic upgrade head                            # apply migrations
alembic check                                   # models and migrations agree (CI runs this; run it before pushing a migration)

# Frontend (from frontend/)
npm run dev
npm run typecheck
npm run build
```

---

## Roadmap

Phases 1–3 of the HLD are partly delivered (see [BRD section 14](docs/BUSINESS_REQUIREMENTS.md) for the status of each requirement and [leftover_work.md](leftover_work.md) for what's left). Still to come:

- Indian food database and regional cuisine support (BRD section 6). Optional since 29 December 2026
- Password reset by email and the other account and security work
