"""Compares two evaluation runs side by side.

    python -m evals.compare baseline-1 after-prompt-change

Reads each run's `summary.json` from `evals/results/` and prints every gate with both
values, so a change to a prompt, a model or the handbooks can be judged before it is released.
"""

import argparse
import json
from pathlib import Path

from evals.records import RESULTS


def _load(run_id: str, root: Path) -> dict:
    path = root / run_id / "summary.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise SystemExit(f"No finished run called '{run_id}' ({path} was not found).") from exc


def _value(gate: dict | None) -> str:
    if gate is None:
        return "not run"
    return "not measured" if gate["value"] is None else f"{gate['value']:g} ({gate['status']})"


def compare(first: dict, second: dict) -> list[str]:
    """One line per gate: both values and which way the score moved."""
    before = {(g["suite"], g["name"]): g for g in first["gates"]}
    after = {(g["suite"], g["name"]): g for g in second["gates"]}
    lines = [f"{'gate':<28} {first['run_id']:<26} {second['run_id']:<26} change"]
    for key in dict.fromkeys([*before, *after]):
        old, new = before.get(key), after.get(key)
        change = ""
        if old and new and old["value"] is not None and new["value"] is not None:
            difference = new["value"] - old["value"]
            better = difference > 0 if new["higher_is_better"] else difference < 0
            change = "same" if difference == 0 else f"{difference:+.3g} ({'better' if better else 'worse'})"
        lines.append(f"{'.'.join(key):<28} {_value(old):<26} {_value(new):<26} {change}")
    lines.append(f"{'result':<28} {first['verdict']:<26} {second['verdict']:<26}")
    return lines + _differences(first.get("settings", {}), second.get("settings", {}))


def _differences(before: dict[str, str], after: dict[str, str]) -> list[str]:
    """The settings that were not the same in both runs. A score only shows the effect of a
    change when everything else, above all the datasets and the judge, stayed the same."""
    changed = [name for name in dict.fromkeys([*before, *after]) if before.get(name) != after.get(name)]
    if not changed:
        return ["", "Both runs used the same settings and datasets."]
    lines = ["", "Settings that differ between the runs:"]
    for name in changed:
        lines.append(f"  {name}: {before.get(name, 'not recorded')}  ->  {after.get(name, 'not recorded')}")
    return lines


def main(argv: list[str] | None = None, root: Path = RESULTS) -> int:
    parser = argparse.ArgumentParser(description="Compare two evaluation runs")
    parser.add_argument("first", help="run ID of the earlier run")
    parser.add_argument("second", help="run ID of the later run")
    args = parser.parse_args(argv)
    print("\n".join(compare(_load(args.first, root), _load(args.second, root))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
