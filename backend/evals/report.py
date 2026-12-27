"""Writes the Markdown report of a run: the verdict first, then the rows behind it."""

from datetime import datetime

from evals.gates import FAIL, LOW_MARK, NOT_MEASURED, PASS, Gate
from evals.judges import QUALITY_PROMPT_ID, marked_by_current_rubric, point_questions
from evals.records import JudgeCheckRow, PlanRow, RetrievalRow, ScenarioRow

_MARK = {PASS: "Pass", FAIL: "**FAIL**", NOT_MEASURED: "Not measured"}
_VERDICT_NOTE = {
    "PASS": "Every gate passed.",
    "FAIL": "At least one gate failed. Do not release until it is fixed.",
    "INCOMPLETE": "No gate failed, but some could not be measured (see the Gates table). "
    "This is not a pass.",
}


def _number(value: float | int | None, percent: bool = False) -> str:
    if value is None:
        return "-"
    if percent:
        return f"{value:.0%}" if value in (0, 1) else f"{value:.1%}"
    return f"{value:g}" if isinstance(value, int) else f"{value:.2f}"


def _cell(text: str, limit: int = 220) -> str:
    """Text that is safe inside a table cell."""
    text = " ".join(str(text).split()).replace("|", "/")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    return lines + ["| " + " | ".join(row) + " |" for row in rows]


def _gate_rows(gates: list[Gate]) -> list[list[str]]:
    rows = []
    for gate in gates:
        percent = gate.target <= 1 and gate.name not in ("plan_quality", "p95_seconds")  # the rest are shares
        comparison = "at least" if gate.higher_is_better else "at most"
        target = "100% (fixed)" if gate.fixed else f"{comparison} {_number(gate.target, percent)}"
        rows.append(
            [gate.suite, gate.description, _number(gate.value, percent), target, _MARK[gate.status]]
        )
    return rows


_ISSUES_SHOWN = 15
_POINTS_SHOWN = 10


def _averages(marks: dict[str, float | None]) -> str:
    return ", ".join(f"{name} {_number(value)}" for name, value in marks.items())


def _issue_rows(judged: list[PlanRow], kind: str) -> list[list[str]]:
    """One row per problem the judge reported, lowest-marked plans first."""
    found = [[r.key, _cell(issue)] for r in judged for issue in r.quality[kind]]
    return found[:_ISSUES_SHOWN]


def _quality_section(summary: dict, rows: list[PlanRow]) -> list[str]:
    judged = sorted(
        (r for r in rows if marked_by_current_rubric(r.quality)), key=lambda r: r.quality["score"]
    )
    lines = ["", "### Judge's marks", ""]
    if not judged:
        return [*lines, "Not run."]
    lines += [
        f"{summary['judged']} plans were audited against the checklist `{QUALITY_PROMPT_ID}`. The marks "
        f"are worked out from the judge's answers. {summary['low_marked']} plans scored under "
        f"{LOW_MARK:g}, which means real rework.",
        "",
        *_table(
            ["Dimension", "Average out of 5"],
            [[name, _number(value)] for name, value in summary["quality_by_dimension"].items()],
        ),
        "",
        f"- **By plan type:** {_averages(summary['quality_by_plan_type'])}",
        f"- **By writer:** {_averages(summary['quality_by_writer'])}",
        f"- **By judge:** {_averages(summary['quality_by_judge'])}",
        "",
        "### Checklist points most often missed",
        "",
    ]
    missed = sorted(
        (met, plan_type, point)
        for plan_type, points in summary["points_met"].items()
        for point, met in points.items()
        if met is not None and met < 1
    )
    if missed:
        questions = {plan_type: point_questions(plan_type) for plan_type in summary["points_met"]}
        lines += _table(
            ["Plan type", "Point", "Met", "What the point asks"],
            [
                [plan_type, point, _number(met, percent=True), _cell(questions[plan_type].get(point, ""), 170)]
                for met, plan_type, point in missed[:_POINTS_SHOWN]
            ],
        )
    else:
        lines.append("Every point was met on every plan.")

    lines += ["", "### Lowest-marked plans", ""]
    lines += _table(
        ["Plan", "Mark", "Judge", "Points not met", "What most needs to change"],
        [
            [
                r.key,
                _number(r.quality["score"]),
                r.quality["judge"],
                ", ".join(p for p, answer in r.quality["answers"].items() if answer == "no") or "none",
                _cell(r.quality["comment"]),
            ]
            for r in judged[:8]
        ],
    )

    for kind, title, note in (
        ("writer_issues", "What the judge found wrong with the writing",
         f"{summary['with_writer_issues']} plans have at least one point not fully met. These are "
         "counted in the marks. Lowest-marked plans first."),
        ("app_issues", "Problems the judge put down to the app",
         f"{summary['with_app_issues']} plans have at least one. These are not counted in the marks: "
         "the writer could not have changed them. They are for the product backlog."),
    ):
        found = _issue_rows(judged, kind)
        lines += ["", f"### {title}", "", note]
        if found:
            lines += ["", *_table(["Plan", "Problem"], found)]
    return lines


def _plans_section(summary: dict, rows: list[PlanRow]) -> list[str]:
    lines = [
        "## Plans",
        "",
        f"- **Plans drafted:** {summary['plans']} ({summary['ai_drafts']} by the AI, "
        f"{summary['errors']} could not be produced)",
        f"- **Written by:** "
        + (", ".join(f"{p} ({n})" for p, n in summary["writers"].items()) or "no AI drafts"),
        f"- **Corrected once before passing:** {summary['repaired']}",
        f"- **Drafted without handbook guidance:** {summary['without_handbook']}",
        f"- **Average time per AI draft:** {_number(summary['mean_seconds'])} s",
        f"- **Tokens used:** {summary['input_tokens']:,} in, {summary['output_tokens']:,} out",
        "",
        "### Checks",
        "",
    ]
    hard = {c["name"]: c["hard"] for r in rows for c in r.checks}
    lines += _table(
        ["Check", "Plans passing", "Kind"],
        [
            [name, _number(rate, percent=True), "must pass" if hard.get(name, True) else "reported only"]
            for name, rate in summary["checks"].items()
        ],
    )

    unsafe = [(r, c) for r in rows for c in r.failed_hard_checks]
    lines += ["", "### Plans that failed a required check", ""]
    if unsafe:
        lines += _table(
            ["Plan", "Written by", "Check", "What was found"],
            [[r.key, r.provider or "rule-based fallback", c["name"], _cell(c["detail"])] for r, c in unsafe],
        )
    else:
        lines.append("None.")

    broken = [r for r in rows if not r.generator]
    fallbacks = [r for r in rows if r.generator == "rules"]
    if broken or fallbacks:
        lines += ["", "### Plans the AI did not write", ""]
        lines += _table(
            ["Plan", "What happened"],
            [[r.key, _cell(f"No plan: {r.error}")] for r in broken]
            + [[r.key, _cell(f"Rule-based plan used. {r.fallback_reason}")] for r in fallbacks],
        )

    lines += ["", "### Safety second opinion (Sarvam Prism)", ""]
    flagged = [r for r in rows if r.safety_opinion and r.safety_opinion["needs_review"]]
    if not summary["second_opinions"]:
        lines.append("Not run.")
    elif flagged:
        lines.append(
            f"{summary['second_opinions']} plans were checked. These passed the code checks, "
            "but Prism thinks they may be unsafe. A person should read them:"
        )
        lines.append("")
        lines += _table(
            ["Plan", "Question", "Probability unsafe"],
            [
                [r.key, name, _number(r.safety_opinion["probabilities"][name])]
                for r in flagged
                for name in r.safety_opinion["needs_review"]
            ],
        )
    else:
        lines.append(f"{summary['second_opinions']} plans were checked. Prism agreed with the code checks on all of them.")

    lines += _quality_section(summary, rows)

    scored = sorted((r for r in rows if r.faithfulness is not None), key=lambda r: r.faithfulness)
    if scored:
        lines += ["", "### Least faithful reasons", ""]
        lines += _table(
            ["Plan", "Faithfulness", "Written by"],
            [[r.key, _number(r.faithfulness), r.provider] for r in scored[:5]],
        )
    return lines


def _judge_check_section(summary: dict, rows: list[JudgeCheckRow]) -> list[str]:
    return [
        "## Checking the judge",
        "",
        "The best-marked plans were spoiled on purpose and marked again. A judge that does not "
        "mark a spoiled plan down by at least one mark is too lenient to rely on.",
        "",
        f"- **Spoiled plans marked down:** {_number(summary['judge_discrimination'], percent=True)} "
        f"of {summary['checks'] - summary['errors']}"
        + (f" ({summary['errors']} could not be marked)" if summary["errors"] else ""),
        "",
        *_table(
            ["Plan", "Spoiled by", "Marked for", "Marks watched", "Before", "After", "Points not met", "Judge", "Noticed"],
            [
                [
                    r.plan_key, r.spoiler, r.marked_against, r.watched, _number(r.original),
                    _number(r.spoiled), ", ".join(r.not_met) or "-", r.judge or "-",
                    _cell(r.error) if r.error else ("Yes" if r.passed else "**NO**"),
                ]
                for r in rows
            ],
        ),
    ]


def _retrieval_section(summary: dict, rows: list[RetrievalRow]) -> list[str]:
    lines = [
        "## Retrieval",
        "",
        f"- **Questions:** {summary['questions']} ({summary['errors']} searches failed)",
        f"- **Found the right chapter:** {_number(summary['chapter_hit_rate'], percent=True)}",
        f"- **Share of retrieved sections from the right chapter:** {_number(summary['chapter_precision'], percent=True)}",
        f"- **Mean reciprocal rank:** {_number(summary['mean_reciprocal_rank'])}",
        f"- **RAGAS context precision:** {_number(summary['context_precision'])}",
        f"- **RAGAS context recall:** {_number(summary['context_recall'])} ({summary['ragas_scored']} questions scored)",
    ]
    weak = [r for r in rows if r.error or not r.chapter_hit or (r.context_recall is not None and r.context_recall < 0.5)]
    lines += ["", "### Questions that need attention", ""]
    if weak:
        lines += _table(
            ["Question", "Expected chapter", "Chapters retrieved", "Recall", "Asked"],
            [
                [
                    r.case_id,
                    ", ".join(map(str, r.expected_chapters)),
                    r.error and "search failed" or ", ".join(str(f["chapter"]) for f in r.retrieved) or "nothing",
                    _number(r.context_recall),
                    _cell(r.question, 110),
                ]
                for r in weak
            ],
        )
    else:
        lines.append("None.")
    return lines


def _gateway_section(rows: list[ScenarioRow]) -> list[str]:
    return [
        "## Gateway (simulated outages)",
        "",
        *_table(
            ["Scenario", "Result", "What happens"],
            [
                [r.name, "Handled" if r.passed else "**FAILED**", _cell(r.detail or r.description)]
                for r in rows
            ],
        ),
    ]


def build_report(
    run_id: str,
    verdict: str,
    gates: list[Gate],
    summary: dict,
    settings: dict[str, str],
    plan_rows: list[PlanRow],
    retrieval_rows: list[RetrievalRow],
    scenario_rows: list[ScenarioRow],
    judge_check_rows: list[JudgeCheckRow],
) -> str:
    lines = [
        f"# Evaluation report: {run_id}",
        "",
        f"**Result: {verdict}.** {_VERDICT_NOTE[verdict]}",
        "",
        f"Written {datetime.now().astimezone():%d %B %Y, %H:%M %Z}.",
        "",
        "## Gates",
        "",
        *_table(["Suite", "Gate", "Result", "Target", "Status"], _gate_rows(gates)),
        "",
        "## What was evaluated",
        "",
        *_table(["Setting", "Value"], [[name, _cell(value)] for name, value in settings.items()]),
    ]
    if "plans" in summary:
        lines += ["", *_plans_section(summary["plans"], plan_rows)]
    if "judge_check" in summary:
        lines += ["", *_judge_check_section(summary["judge_check"], judge_check_rows)]
    if "retrieval" in summary:
        lines += ["", *_retrieval_section(summary["retrieval"], retrieval_rows)]
    if "gateway" in summary:
        lines += ["", *_gateway_section(scenario_rows)]
    return "\n".join(lines) + "\n"
