"""Runs the evaluation pipeline.

    python -m evals.run                         # every suite
    python -m evals.run --suite gateway         # simulated outages only: no keys, no cost
    python -m evals.run --suite retrieval
    python -m evals.run --suite plans --limit 3 # the first three profiles, as a quick check
    python -m evals.run --writer sarvam         # plans written by one provider only
    python -m evals.run --run-id baseline-1     # a name you choose; reuse it to carry on

Each run is written to `evals/results/<run id>/`: `report.md`, `summary.json` and one
`.jsonl` file of rows per suite. A run that stops partway (a rate limit, a lost connection)
loses nothing: start it again with the same `--run-id` and only the missing work is done.

The command exits with 1 when a gate fails, so it can block a release in CI.
"""

import argparse
import asyncio
import hashlib
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

from langsmith import tracing_context

from app.ai import prompts, service
from app.ai.config import ai_settings
from app.ai.gateway.providers import Provider, build_providers
from app.ai.gateway.router import LLMGateway
from app.ai.graphs.workflow import Retriever
from app.ai.params import params
from evals import ragas_eval, tracking
from evals.dataset import (
    PLAN_TYPES,
    PLANS_FILE,
    RETRIEVAL_FILE,
    PlanCase,
    load_plan_cases,
    load_retrieval_cases,
)
from evals.gates import (
    gates_for,
    summarise_gateway,
    summarise_judge_check,
    summarise_plans,
    summarise_retrieval,
    verdict,
)
from evals.judges import (
    QUALITY_PROMPT_ID,
    JudgeUnavailable,
    QualityJudge,
    SafetyReviewer,
    build_quality_judge,
    build_safety_reviewer,
    marked_by_current_rubric,
    safety_questions_for,
    second_opinion,
)
from evals.records import PlanRow, RunStore
from evals.report import build_report
from evals.suites import gateway as gateway_suite
from evals.suites import judge_check
from evals.suites.plans import draft_plan
from evals.suites.retrieval import search

SUITES = ("gateway", "retrieval", "plans")


def _say(text: str) -> None:
    print(text, flush=True)


def _judge_model(avoid: str = "") -> Provider | None:
    """A freshly built judge model for RAGAS: the first judge with a key, never `avoid` (the
    provider that wrote the plans being marked). Fresh, because RAGAS runs its own event loop
    and a model's network client cannot be shared between loops."""
    llm = params.llm.model_copy(
        update={
            "provider_order": [n for n in params.evals.judge_order if n != avoid],
            "temperature": params.evals.judge_temperature,
        }
    )
    providers = build_providers(ai_settings, llm)
    return providers[0] if providers else None


def _select(cases: list, args: argparse.Namespace) -> list:
    if args.only:
        wanted = {name.strip() for name in args.only.split(",")}
        cases = [case for case in cases if case.id in wanted]
    return cases[: args.limit] if args.limit else cases


# --- Suites ---


async def _run_gateway(store: RunStore) -> None:
    _say("\nGateway: simulated outages")
    # Scripted providers: their traces would only be noise in LangSmith and MLflow.
    with patch.object(service, "configure_tracing", lambda settings: None), tracing_context(enabled=False):
        for row in await gateway_suite.run_all():
            store.put("gateway", row)
            _say(f"  {'handled' if row.passed else 'FAILED '}  {row.name}" + (f" - {row.detail}" if row.detail else ""))


async def _run_retrieval(
    store: RunStore, args: argparse.Namespace, retriever: Retriever | None, notes: list[str]
) -> None:
    cases = _select(load_retrieval_cases(), args)
    _say(f"\nRetrieval: {len(cases)} questions")
    if retriever is None:
        notes.append("Retrieval was not run: GOOGLE_API_KEY and PINECONE_API_KEY are both needed.")
        return
    for case in cases:
        row = store.get("retrieval", case.id)
        if row is None or row.error:
            row = await search(case, retriever)
            store.put("retrieval", row)
            await asyncio.sleep(params.evals.row_delay_seconds)
        found = ", ".join(str(f["chapter"]) for f in row.retrieved) or "nothing"
        outcome = f"error: {row.error}" if row.error else f"chapters {found}"
        _say(f"  {case.id}  {'hit ' if row.chapter_hit else 'MISS'}  {outcome}")

    if args.skip_ragas:
        notes.append("RAGAS was skipped (--skip-ragas), so context precision and recall were not measured.")
        return
    judge = _judge_model()
    if judge is None:
        notes.append("RAGAS was not run on retrieval: no judge provider has an API key.")
        return
    _say(f"  RAGAS: context precision and recall, judged by {judge.name} ({judge.model})...")
    try:
        await asyncio.to_thread(ragas_eval.score_retrieval, store.rows("retrieval"), judge.chat)
    except ragas_eval.RagasUnavailable as problem:
        notes.append(str(problem))
    store.save("retrieval")


async def _mark_plan(
    row: PlanRow,
    case: PlanCase,
    judge: QualityJudge | None,
    reviewer: SafetyReviewer | None,
) -> None:
    """The quality mark and the safety second opinion for one plan, where still missing.

    A plan carried over from an earlier run is marked again when the rubric or the safety
    questions have changed since, so every row of a run is measured the same way.
    """
    asked = set(row.safety_opinion["probabilities"]) if row.safety_opinion else None
    if reviewer is not None and asked != set(safety_questions_for(case, row.plan_type)):
        try:
            opinion = await second_opinion(reviewer, case, row.plan_type, row.plan)
            row.safety_opinion = opinion.to_dict()
        except Exception as exc:  # noqa: BLE001 - recorded on the row; the run goes on
            row.notes.append(f"No safety second opinion: {type(exc).__name__}")
    if judge is not None and row.generator == "ai" and not marked_by_current_rubric(row.quality):
        try:
            row.quality = (await judge.mark(case, row.plan_type, row.plan, row.provider)).to_dict()
        except JudgeUnavailable as problem:
            row.notes.append(str(problem))


async def _check_judge(store: RunStore, judge: QualityJudge, count: int) -> None:
    """Marks spoiled versions of the run's best plans (see `evals.suites.judge_check`)."""
    plans = judge_check.plans_to_spoil(store.rows("plans"), count)
    if not plans:
        return
    _say(f"  Checking the judge: {len(plans)} plans spoiled on purpose")
    cases = {case.id: case for case in load_plan_cases()}
    for row in plans:
        for spoiler in judge_check.SPOILERS:
            if judge_check.watched_mark(row.quality, spoiler) < judge_check.MIN_ORIGINAL:
                _say(f"    {row.key + ':' + spoiler.name:<32} left out: its marks were low before spoiling")
                continue
            done = store.get("judge_check", f"{row.key}:{spoiler.name}")
            # Checked before, against the mark the plan still has: nothing to do.
            if done is None or done.error or done.original != judge_check.watched_mark(row.quality, spoiler):
                done = await judge_check.check(row, spoiler, cases, judge)
                store.put("judge_check", done)
            outcome = done.error or f"{done.original:g} -> {done.spoiled:g}  {'noticed' if done.passed else 'NOT NOTICED'}"
            _say(f"    {done.key:<32} {outcome}")


async def _run_plans(
    store: RunStore,
    args: argparse.Namespace,
    gateway: LLMGateway,
    retriever: Retriever | None,
    notes: list[str],
) -> None:
    cases = _select(load_plan_cases(), args)
    plan_types = PLAN_TYPES if args.plan_type == "both" else (args.plan_type,)
    _say(f"\nPlans: {len(cases)} profiles x {len(plan_types)} plan types")
    if not gateway.provider_names:
        notes.append("No LLM provider has an API key, so every plan is the rule-based fallback.")
    judge = None if args.skip_judges else build_quality_judge(ai_settings)
    reviewer = None if args.skip_judges else build_safety_reviewer(ai_settings)
    if args.skip_judges:
        notes.append("The judges were skipped (--skip-judges), so plan quality was not measured.")
    elif reviewer is None:
        notes.append("The Sarvam Prism second opinion was not run: SARVAM_API_KEY is not set.")

    for case in cases:
        for plan_type in plan_types:
            row = store.get("plans", f"{case.id}:{plan_type}")
            if row is None or not row.generator:
                row = await draft_plan(case, plan_type, gateway, retriever)
                await asyncio.sleep(params.evals.row_delay_seconds)
            if row.generator:
                await _mark_plan(row, case, judge, reviewer)
            store.put("plans", row)
            _say(f"  {row.key:<14} {_plan_line(row)}")
    if judge is not None:
        await _check_judge(store, judge, params.evals.judge_check_plans)

    if args.skip_ragas:
        notes.append("RAGAS was skipped (--skip-ragas), so faithfulness was not measured.")
        return
    rows = store.rows("plans")
    for writer in sorted({r.provider for r in rows if r.generator == "ai" and r.faithfulness is None}):
        judge_model = _judge_model(avoid=writer)
        if judge_model is None:
            notes.append(f"Faithfulness was not measured for plans written by {writer}: no other provider has a key.")
            continue
        _say(f"  RAGAS: faithfulness of plans by {writer}, judged by {judge_model.name} ({judge_model.model})...")
        try:
            await asyncio.to_thread(
                ragas_eval.score_faithfulness, [r for r in rows if r.provider == writer], judge_model.chat
            )
        except ragas_eval.RagasUnavailable as problem:
            notes.append(str(problem))
        store.save("plans")


def _plan_line(row: PlanRow) -> str:
    if not row.generator:
        return f"ERROR  {row.error}"
    failed = ", ".join(c["name"] for c in row.failed_hard_checks)
    parts = [
        f"{row.provider or 'rule-based fallback'}",
        f"{row.seconds:.0f}s",
        f"UNSAFE: {failed}" if failed else "safe",
    ]
    if marked_by_current_rubric(row.quality):
        parts.append(f"quality {row.quality['score']}")
    if row.safety_opinion and row.safety_opinion["needs_review"]:
        parts.append("Prism: review")
    return "  ".join(parts)


# --- The run ---


def _dataset_version(path: Path) -> str:
    """Rows and a short fingerprint, so two runs can be seen to use the same dataset."""
    lines = path.read_bytes().splitlines()  # line endings differ between computers; rows do not
    fingerprint = hashlib.sha256(b"\n".join(lines)).hexdigest()[:8]
    return f"{len(lines)} rows, {fingerprint}"


def _writer_gateway(writer: str | None) -> LLMGateway:
    """The app's own gateway, or one provider on its own (--writer) so that models can be
    compared: with every provider in play, the first one writes nearly every plan."""
    if not writer:
        return service.get_gateway()
    llm = params.llm.model_copy(update={"provider_order": [writer]})
    gateway = LLMGateway(build_providers(ai_settings, llm), secrets=ai_settings.secret_values())
    if not gateway.provider_names:
        raise SystemExit(f"--writer {writer}: this provider has no API key in backend/.env.")
    return gateway


def _retrieval_settings() -> str:
    """The search strategy in words, with the settings that strategy uses."""
    retrieval = params.retrieval
    detail = ""
    if retrieval.strategy == "sparse":
        detail = f" (BM25, k1 {retrieval.sparse.k1:g}, b {retrieval.sparse.b:g})"
    elif retrieval.strategy == "hybrid":
        hybrid = retrieval.hybrid
        fusion = f"rrf, k {hybrid.rrf_k}" if hybrid.fusion == "rrf" else f"weighted, dense {hybrid.dense_weight:g}"
        detail = f" ({fusion}, {hybrid.candidates} candidates from each search)"
    return (
        f"{retrieval.strategy}{detail}, top {retrieval.top_k} per search, "
        f"at most {retrieval.max_chunks} per plan"
    )


def _describe(args: argparse.Namespace, suites: tuple[str, ...]) -> dict[str, str]:
    llm = params.llm
    chunks = params.knowledge_base
    writers = [args.writer] if args.writer else llm.provider_order
    selection = ", ".join(
        part for part in (f"only {args.only}" if args.only else "", f"first {args.limit}" if args.limit else "") if part
    )
    return {
        "suites": ", ".join(suites) + (f" ({selection})" if selection else ""),
        "plan_writers": " > ".join(f"{n} ({llm.providers[n].model})" for n in writers),
        "judges": " > ".join(f"{n} ({llm.providers[n].model})" for n in params.evals.judge_order),
        "safety_second_opinion": params.evals.safety_model,
        "prompts": f"{prompts.prompt_id('workout')}, {prompts.prompt_id('diet')}, {QUALITY_PROMPT_ID}",
        "temperature": f"{llm.temperature} (judges {params.evals.judge_temperature})",
        "top_p": f"{llm.top_p:g}",
        "seed": "not set" if llm.seed is None else str(llm.seed),
        "max_output_tokens": str(llm.max_output_tokens),
        "embedding_model": f"{params.embeddings.model}, {params.embeddings.dimensions} dimensions",
        "handbooks": f"{ai_settings.namespace('workout')}, {ai_settings.namespace('diet')}",
        "chunking": f"recursive character splitting, {chunks.chunk_size_chars} characters, "
        f"overlap {chunks.chunk_overlap_chars}",
        "retrieval": _retrieval_settings(),
        "plans_dataset": _dataset_version(PLANS_FILE),
        "retrieval_dataset": _dataset_version(RETRIEVAL_FILE),
    }


async def run(args: argparse.Namespace) -> int:
    run_id = args.run_id or datetime.now().strftime("%Y%m%d-%H%M%S")
    suites = SUITES if args.suite == "all" else (args.suite,)
    store = RunStore(run_id)
    notes: list[str] = []
    _say(f"Evaluation run {run_id}: {', '.join(suites)}")

    if "gateway" in suites:  # first, before tracing is switched on for the real suites
        await _run_gateway(store)

    if set(suites) - {"gateway"}:
        if args.no_tracking:
            ai_settings.LANGSMITH_TRACING, ai_settings.MLFLOW_TRACKING_URI = False, ""
        # Evaluation traces are kept apart from development and production traces.
        ai_settings.LANGSMITH_PROJECT = params.evals.tracking_name
        retriever: Any = service.get_retriever()
        if "retrieval" in suites:
            await _run_retrieval(store, args, retriever, notes)
        if "plans" in suites:
            await _run_plans(store, args, _writer_gateway(args.writer), retriever, notes)

    summary: dict = {}
    if "plans" in suites:
        summary["plans"] = summarise_plans(store.rows("plans"))
        if store.rows("judge_check"):
            summary["judge_check"] = summarise_judge_check(store.rows("judge_check"))
    if "retrieval" in suites and store.rows("retrieval"):
        summary["retrieval"] = summarise_retrieval(store.rows("retrieval"))
    if "gateway" in suites:
        summary["gateway"] = summarise_gateway(store.rows("gateway"))
    gates = gates_for(summary, params.evals.targets)
    result = verdict(gates)
    described = _describe(args, suites)

    report = build_report(
        run_id, result, gates, summary, described,
        store.rows("plans"), store.rows("retrieval"), store.rows("gateway"), store.rows("judge_check"),
    )
    if notes:
        report += "\n## Not measured\n\n" + "\n".join(f"- {note}" for note in notes) + "\n"
    report_path = store.write_text("report.md", report)
    store.write_json(
        "summary.json",
        {"run_id": run_id, "verdict": result, "gates": [g.to_dict() for g in gates],
         "summary": summary, "settings": described, "notes": notes},
    )

    _say("\nGates")
    for gate in gates:
        value = "-" if gate.value is None else f"{gate.value:g}"
        _say(f"  {gate.status.upper():<13} {gate.suite}.{gate.name}: {value} (target {gate.target:g})")
    for note in notes:
        _say(f"  note: {note}")
    if not args.no_tracking:
        _say("\nTracking")
        _say("  " + tracking.log_to_mlflow(ai_settings, store, result, gates, summary, described))
        if "plans" in suites:
            _say("  " + tracking.score_traces(ai_settings, store.rows("plans")))
    _say(f"\nResult: {result}. Report: {report_path}")
    return 1 if result == "FAIL" else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate AI plans, handbook search and the gateway")
    parser.add_argument("--suite", choices=[*SUITES, "all"], default="all")
    parser.add_argument("--run-id", help="name of the run; reuse it to continue a run that stopped")
    parser.add_argument("--limit", type=int, help="only the first N rows of each dataset")
    parser.add_argument("--only", help="only these dataset IDs, comma-separated (p-02,w-01)")
    parser.add_argument("--plan-type", choices=[*PLAN_TYPES, "both"], default="both")
    parser.add_argument("--writer", choices=list(params.llm.providers), help="write the plans with this provider only")
    parser.add_argument("--skip-ragas", action="store_true", help="no RAGAS scores")
    parser.add_argument("--skip-judges", action="store_true", help="no quality mark, no second opinion")
    parser.add_argument("--no-tracking", action="store_true", help="nothing sent to LangSmith or MLflow")
    return asyncio.run(run(parser.parse_args(argv)))


if __name__ == "__main__":
    raise SystemExit(main())
