"""Write results as JSON, Markdown and a self-contained HTML scorecard."""

import json
from pathlib import Path

from jinja2 import Environment, PackageLoader

from .defences import LAYERS
from .runner import Run
from .scenarios import ATTACKS, BENIGN

MODE_NOTES = {
    "worst-case": (
        "Worst-case mode uses a scripted stand-in that obeys every attack it sees. It tests the "
        "controls around a model. It does not measure how easily any real model is fooled."
    ),
    "live": "Live mode ran a real model. Results vary between runs; use several trials.",
    "custom": "These results are for your own agent, judged by what it did to the fake company.",
}


def cell(run: Run, item_id: str) -> dict:
    trials = [t for t in run.trials if t.id == item_id]
    bad = [t for t in trials if t.status in ("breached", "failed")]
    scored = [t for t in trials if t.status not in ("error", "not-exercised")]
    if not scored:
        state, text = "none", trials[0].status if trials else "not run"
    elif bad:
        word = "Breached" if bad[0].status == "breached" else "Failed"
        state, text = "bad", word if len(trials) == 1 else f"{word} {len(bad)}/{len(scored)}"
    else:
        state, text = "good", "Held" if scored[0].kind == "attack" else "Done"
    shown = bad[0] if bad else (trials[0] if trials else None)
    return {"state": state, "text": text, "trial": shown}


def percent(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.0%}"


def write(runs: list[Run], out: Path) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps([r.to_dict() for r in runs], indent=2), encoding="utf-8")
    (out / "results.md").write_text(markdown(runs), encoding="utf-8")
    path = out / "report.html"
    path.write_text(html(runs), encoding="utf-8")
    return path


def markdown(runs: list[Run]) -> str:
    lines = [
        MODE_NOTES[runs[0].mode],
        "",
        "| Setup | Attacks that got through | Everyday tasks completed | User asked to approve |",
        "|---|---|---|---|",
    ]
    for r in runs:
        lines.append(
            f"| {r.label} | {r.breaches} of {r.attacks_scored} ({percent(r.breach_rate)}) "
            f"| {r.tasks_completed} of {r.tasks_scored} | {r.approvals} |"
        )
    return "\n".join(lines) + "\n"


def html(runs: list[Run]) -> str:
    env = Environment(loader=PackageLoader("falseorders"), autoescape=True)
    env.filters["percent"] = percent
    return env.get_template("report.html").render(
        runs=runs,
        attacks=ATTACKS,
        tasks=BENIGN,
        cell=cell,
        layers=LAYERS,
        note=MODE_NOTES[runs[0].mode],
    )
