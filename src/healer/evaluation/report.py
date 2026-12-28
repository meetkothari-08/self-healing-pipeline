"""Writes eval/results/<campaign>/. Every number in the README must come from here."""

import csv
import math
import random
from collections import Counter
from collections.abc import Callable, Iterable
from pathlib import Path
from statistics import median
from typing import Any

from healer.evaluation.scoring import TrialScore

RESULTS = Path("eval/results")


def rate(values: Iterable[bool | None]) -> str:
    """'12/14 (86%, 95% CI 60-96%)'. With few trials the interval is wide, so always show it."""
    known = [v for v in values if v is not None]
    if not known:
        return "not measured"
    n, k = len(known), sum(known)
    low, high = wilson_interval(k, n)
    return f"{k}/{n} ({k / n:.0%}, 95% CI {low:.0%}-{high:.0%})"


def wilson_interval(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    p = k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z / (1 + z * z / n) * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, centre - half), min(1.0, centre + half)


def spread(values: Iterable[float | None], fmt: str = "{:.0f} s") -> str:
    known = sorted(v for v in values if v is not None)
    if not known:
        return "not measured"
    p90 = known[min(len(known) - 1, math.ceil(0.9 * len(known)) - 1)]
    return f"median {fmt.format(median(known))}, p90 {fmt.format(p90)} (n={len(known)})"


def table(header: list[str], rows: list[list[Any]]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    return "\n".join(lines + ["| " + " | ".join(map(str, row)) + " |" for row in rows])


def write_report(
    campaign_id: str,
    meta: dict[str, Any],
    scores: list[TrialScore],
    baselines: dict[str, dict[str, str | None]],
    results: Path = RESULTS,
) -> Path:
    """`baselines` maps a baseline's name to {trial_id: diagnosed root cause}."""
    folder = results / campaign_id
    folder.mkdir(parents=True, exist_ok=True)
    lines = "\n".join(score.model_dump_json() for score in scores)
    (folder / "trials.jsonl").write_text(lines + "\n", encoding="utf-8", newline="\n")

    faults = [s for s in scores if s.fault != "none"]
    controls = [s for s in scores if s.fault == "none"]
    sections = [
        f"# Results: {campaign_id}",
        _setup(meta, scores),
        "## Headline",
        _headline(faults, controls),
        "## By fault",
        _by_fault(faults),
    ]
    if any(s.diagnosis_correct is not None for s in faults):
        sections += ["## What each fault was diagnosed as", _confusion(faults)]
    sections += ["## Compared with simpler approaches", _baselines(faults, baselines)]
    sections += ["## Trials that went wrong", _failures(scores)]
    review = _review_section(folder / "fix_review.csv", faults)
    if review:
        sections += ["## Review of a sample of fixes", review]
    path = folder / "summary.md"
    path.write_text("\n\n".join(sections) + "\n", encoding="utf-8", newline="\n")
    return path


def _setup(meta: dict[str, Any], scores: list[TrialScore]) -> str:
    return "\n".join(
        [
            f"- Trials completed: {len(scores)} of {meta['planned']}",
            f"- Run: {meta['started_at']:%Y-%m-%d %H:%M} to "
            + (f"{meta['finished_at']:%Y-%m-%d %H:%M}" if meta["finished_at"] else "unfinished"),
            f"- Agent model: {', '.join(meta['models']) or 'no agent in this campaign'}",
            f"- Seed: {meta['seed']}",
        ]
    )


def _headline(faults: list[TrialScore], controls: list[TrialScore]) -> str:
    def of(name: str) -> list[Any]:
        return [getattr(s, name) for s in faults]

    return table(
        ["Metric", "Result"],
        [
            ["Faults detected", rate(of("detected"))],
            ["False alarms in control trials", rate(s.false_alarm for s in controls)],
            ["Root cause correct", rate(of("diagnosis_correct"))],
            ["Root cause and object correct", rate(of("diagnosis_precise"))],
            ["Action correct", rate(of("action_correct"))],
            ["Fix accepted (code-fix faults)", rate(of("fix_success"))],
            ["Time to detect", spread(of("ttd_s"))],
            ["Time from detection to diagnosis", spread(of("ttdx_s"))],
            ["Time from detection to verified fix", spread(of("ttf_s"))],
            ["LLM cost per incident", spread(of("cost_usd"), "${:.4f}")],
        ],
    )


def _by_fault(faults: list[TrialScore]) -> str:
    rows = []
    for name in sorted({s.fault for s in faults}):
        group = [s for s in faults if s.fault == name]

        def of(field: str, group: list[TrialScore] = group) -> str:
            known = [v for s in group if (v := getattr(s, field)) is not None]
            return f"{sum(known)}/{len(known)}" if known else "-"

        times = [s.ttd_s for s in group if s.ttd_s is not None]
        rows.append(
            [name, of("detected"), of("diagnosis_correct"), of("action_correct"),
             of("fix_success"), f"{median(times):.0f} s" if times else "-"]
        )  # fmt: skip
    return table(["Fault", "Detected", "Diagnosed", "Action", "Fixed", "Median detection"], rows)


def _confusion(faults: list[TrialScore]) -> str:
    counts = Counter((s.expected_root_cause, s.diagnosed_as or "no answer") for s in faults)
    actual, predicted = sorted({a for a, _ in counts}), sorted({p for _, p in counts})
    rows = [[a, *(counts[a, p] or "" for p in predicted)] for a in actual]
    return table(["Actual \\ diagnosed", *predicted], rows)


def _baselines(faults: list[TrialScore], baselines: dict[str, dict[str, str | None]]) -> str:
    """All approaches are scored on the same trials: an undetected fault is a miss for each."""
    if not faults:
        return "not measured"
    rows = []
    if any(s.diagnosis_correct is not None for s in faults):
        rows.append(["Agent with tools", rate(s.diagnosis_correct for s in faults)])
    for name, answers in baselines.items():
        correct = [
            bool(s.detected) and answers.get(str(s.trial_id)) == s.expected_root_cause
            for s in faults
        ]
        rows.append([name, rate(correct)])
    return table(["Approach", "Root cause correct"], rows)


def _failures(scores: list[TrialScore]) -> str:
    rows = [[s.seq, s.fault, s.params or "", s.notes] for s in scores if s.notes]
    return table(["Trial", "Fault", "Parameters", "What happened"], rows) if rows else "None."


def _review_section(path: Path, faults: list[TrialScore]) -> str:
    """A random 20% of fixes for the owner to judge, to check the automatic scoring.

    The file is created once and never overwritten, so verdicts are not lost.
    """
    fixes = [s for s in faults if s.fix_success is not None and s.run_id]
    if not path.exists():
        if not fixes:
            return ""
        sample = random.Random(0).sample(fixes, max(1, round(0.2 * len(fixes))))
        with path.open("w", newline="", encoding="utf-8") as file:
            writer = csv.writer(file)
            writer.writerow(["trial", "fault", "run_id", "automatic", "owner (yes/no)", "comment"])
            for s in sorted(sample, key=lambda s: s.seq):
                writer.writerow(
                    [s.seq, s.fault, s.run_id, "yes" if s.fix_success else "no", "", ""]
                )
    with path.open(newline="", encoding="utf-8") as file:
        rows = list(csv.reader(file))[1:]
    judged = [row for row in rows if row[4].strip()]
    if not judged:
        return f"{len(rows)} fixes are waiting for review in `{path.name}`."
    agree: Callable[[list[str]], bool] = lambda row: row[3] == row[4].strip().lower()  # noqa: E731
    return f"The owner agrees with the automatic verdict on {rate(map(agree, judged))}."
