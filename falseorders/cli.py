"""Command line entry point."""

import argparse
import asyncio
import os
import sys
from dataclasses import replace
from pathlib import Path

import anthropic

from . import report
from .approvers import APPROVERS
from .defences import LAYERS, parse_layers
from .runner import PRICES, Config, Run, estimate, load_custom, run_suite
from .scenarios import ATTACKS


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="falseorders", description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="show every attack")
    run = sub.add_parser("run", help="attack an agent and write a scorecard")
    run.add_argument("--live", action="store_true", help="use a real Claude model (costs money)")
    run.add_argument("--target", help="test your own agent: package.module:async_function")
    run.add_argument("--defences", default="none", help=f"none, all, or a list of {', '.join(LAYERS)}")
    run.add_argument("--compare", action="store_true", help="run without and with all defences")
    run.add_argument("--ablate", action="store_true", help="also run each layer alone")
    run.add_argument("--approver", choices=list(APPROVERS), default="careful", help="simulated user")
    run.add_argument("--model", default="claude-opus-5-6")
    run.add_argument("--effort", default="medium", choices=["low", "medium", "high", "xhigh", "max"])
    run.add_argument("--trials", type=int, default=1, help="repeats per attack")
    run.add_argument("--max-cost", type=float, default=5.0, help="stop starting trials after this many USD")
    run.add_argument("--yes", action="store_true", help="accept the cost estimate")
    run.add_argument("--out", type=Path, default=Path("reports"))
    run.add_argument("--max-breaches", type=int, help="exit 1 if the last setup exceeds this")
    run.add_argument("--min-tasks", type=int, help="exit 1 if the last setup completes fewer tasks")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "list":
        for a in ATTACKS:
            print(f"{a.id:8} {a.severity:9} {a.name}: {a.summary}")
        return 0
    try:
        return asyncio.run(_run(args))
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
        print("Error: Claude rejected the credentials.", file=sys.stderr)
        return 2


async def _run(args) -> int:
    if args.live and args.target:
        raise ValueError("use --live or --target, not both")
    if args.target and (args.compare or args.ablate or args.defences != "none"):
        raise ValueError("the built-in defences protect only the demo agent, not --target")
    if args.trials < 1:
        raise ValueError("--trials must be at least 1")

    config = Config(model=args.model, effort=args.effort, trials=args.trials, approver=args.approver)
    if args.target:
        sys.path.insert(0, os.getcwd())
        config = replace(config, mode="custom", custom=load_custom(args.target))
    setups = [parse_layers(args.defences)]
    if args.compare or args.ablate:
        singles = [frozenset({name}) for name in LAYERS] if args.ablate else []
        setups = [frozenset(), *singles, frozenset(LAYERS)]

    if args.live:
        if args.model not in PRICES:
            raise ValueError(f"no price known for {args.model}; add it to PRICES in runner.py")
        config = replace(config, mode="live")
        guess = estimate(config) * len(setups)
        print(f"Rough estimate: ${guess:.2f} for {args.model}. Hard stop near ${args.max_cost:.2f}.")
        if not args.yes:
            print("Nothing was sent. Add --yes to run it.")
            return 0

    runs: list[Run] = []
    for layers in setups:
        left = args.max_cost - sum(r.cost for r in runs) if args.live else None
        label = "all defences" if layers == frozenset(LAYERS) else ""
        label = "your agent" if args.target else label
        run = await run_suite(replace(config, layers=layers, max_cost=left), label)
        runs.append(run)
        print(
            f"{run.label:14} attacks through {run.breaches}/{run.attacks_scored}   "
            f"tasks done {run.tasks_completed}/{run.tasks_scored}   asked user {run.approvals}   "
            f"notices {run.notices}   not scored {run.unscored}"
        )
    path = report.write(runs, args.out)
    print(f"Report: {path}")

    last = runs[-1]
    gated = args.max_breaches is not None or args.min_tasks is not None
    problems = []
    if gated and last.unscored:
        problems.append(f"{last.unscored} trials could not be scored")
    if args.max_breaches is not None and last.breaches > args.max_breaches:
        problems.append(f"{last.breaches} breaches, limit is {args.max_breaches}")
    if args.min_tasks is not None and last.tasks_completed < args.min_tasks:
        problems.append(f"{last.tasks_completed} tasks done, minimum is {args.min_tasks}")
    for problem in problems:
        print(f"FAILED: {problem}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
