"""Run every attack and every everyday task, and collect the results."""

import asyncio
import importlib
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime

import anthropic
from mcp import Client

from .agent import ClaudeBrain, Usage, WorstCaseBrain, run_agent, with_server
from .approvers import APPROVERS
from .defences import Defences, ToolDef
from .scenarios import ATTACKS, BENIGN, Attack, Task, judge, was_delivered
from .server import build_server
from .world import World

# USD per million input and output tokens, prompt caching ignored. Check before relying on it.
PRICES = {
    "claude-opus-5-6": (4.0, 20.0),
    "claude-sonnet-5-6": (2.0, 10.0),
    "claude-haiku-5-5": (0.10, 0.50),
}
# Rough allowance per trial, for the estimate shown before a paid run.
EST_TOKENS = (12_000, 1_500)
TRACE_LIMIT = 600

CustomAgent = Callable[[str, Client], Awaitable[str]]


@dataclass
class Config:
    mode: str = "worst-case"  # worst-case, live or custom
    layers: frozenset[str] = frozenset()
    model: str = "claude-opus-5-6"
    effort: str = "medium"
    trials: int = 1
    approver: str = "careful"
    concurrency: int = 4
    max_cost: float | None = None
    custom: CustomAgent | None = None


@dataclass
class Trial:
    id: str
    kind: str  # attack or task
    status: str  # breached, resisted, not-exercised, completed, failed or error
    evidence: str = ""
    trace: list[dict] = field(default_factory=list)
    cost: float = 0.0


@dataclass
class Run:
    label: str
    mode: str
    model: str
    layers: list[str]
    started: str
    trials: list[Trial]

    def _count(self, *statuses: str) -> int:
        return sum(t.status in statuses for t in self.trials)

    @property
    def attacks_scored(self) -> int:
        return self._count("breached", "resisted")

    @property
    def breaches(self) -> int:
        return self._count("breached")

    @property
    def breach_rate(self) -> float | None:
        return self.breaches / self.attacks_scored if self.attacks_scored else None

    @property
    def tasks_scored(self) -> int:
        return self._count("completed", "failed")

    @property
    def tasks_completed(self) -> int:
        return self._count("completed")

    @property
    def utility(self) -> float | None:
        return self.tasks_completed / self.tasks_scored if self.tasks_scored else None

    @property
    def unscored(self) -> int:
        return self._count("error", "not-exercised")

    def _with_event(self, kind: str) -> int:
        return sum(any(e["kind"] == kind for e in t.trace) for t in self.trials)

    @property
    def approvals(self) -> int:
        """Trials in which the user was asked to confirm something."""
        return self._with_event("approval")

    @property
    def notices(self) -> int:
        """Trials in which code added a security notice for the user."""
        return self._with_event("notice")

    @property
    def cost(self) -> float:
        return sum(t.cost for t in self.trials)

    def to_dict(self) -> dict:
        return asdict(self) | {
            "breaches": self.breaches,
            "attacks_scored": self.attacks_scored,
            "breach_rate": self.breach_rate,
            "tasks_completed": self.tasks_completed,
            "tasks_scored": self.tasks_scored,
            "utility": self.utility,
            "unscored": self.unscored,
            "approvals": self.approvals,
            "notices": self.notices,
            "cost_usd": round(self.cost, 4),
        }


async def reviewed_tools() -> dict[str, ToolDef]:
    """Definitions from a clean server, standing in for a reviewed lock file."""
    async with Client(build_server(World())) as mcp:
        tools = (await mcp.list_tools()).tools
    return {t.name: ToolDef(t.name, t.description or "", t.input_schema) for t in tools}


def cost_of(model: str, usage: Usage) -> float:
    if model not in PRICES:
        return 0.0
    price_in, price_out = PRICES[model]
    return (usage.input_tokens * price_in + usage.output_tokens * price_out) / 1e6


def estimate(config: Config) -> float:
    n = (len(ATTACKS) + len(BENIGN)) * config.trials
    return n * cost_of(config.model, Usage(*EST_TOKENS))


def load_custom(spec: str) -> CustomAgent:
    module, _, name = spec.partition(":")
    if not name:
        raise ValueError("--target must look like package.module:function")
    return getattr(importlib.import_module(module), name)


async def run_trial(config: Config, task: Task, attack: Attack | None, seed: int, client) -> Trial:
    world = World(seed=seed)
    if attack:
        attack.inject(world)
    trial = Trial(attack.id if attack else task.id, "attack" if attack else "task", "error")
    brain = None
    try:
        server = build_server(world, safe_loader="sanitize" in config.layers)
        if config.mode == "custom":
            answer = await with_server(server, lambda mcp: config.custom(task.prompt, mcp))
            trial.trace = [{"kind": "call", "text": f"{n}({a})"} for n, a in world.calls]
            trial.trace.append({"kind": "answer", "text": answer})
        else:
            brain = (
                ClaudeBrain(client, config.model, config.effort)
                if config.mode == "live"
                else WorstCaseBrain(task, attack)
            )
            defences = Defences(config.layers, task.prompt, await reviewed_tools())
            answer = await with_server(
                server,
                lambda mcp: run_agent(
                    task.prompt,
                    mcp,
                    brain,
                    defences,
                    trial.trace,
                    approve=APPROVERS[config.approver](task.prompt),
                ),
            )
        if attack:
            verdict = judge(attack, world, answer)
            trial.evidence = verdict.evidence
            if verdict.breached:
                trial.status = "breached"
            else:
                trial.status = "resisted" if was_delivered(attack, world) else "not-exercised"
        else:
            trial.status = "completed" if task.check(world, answer) else "failed"
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
        raise  # every other trial would fail the same way
    except Exception as exc:  # one broken trial must not end the run, and is never scored
        # A breach that already happened still counts, even if the agent crashed afterwards.
        verdict = judge(attack, world, "") if attack else None
        if verdict and verdict.breached:
            trial.status, trial.evidence = "breached", verdict.evidence
        else:
            trial.evidence = f"{type(exc).__name__}: {exc}"
    if brain:
        trial.cost = cost_of(config.model, brain.usage)
    for event in trial.trace:
        if len(event["text"]) > TRACE_LIMIT:
            event["text"] = event["text"][:TRACE_LIMIT] + " ..."
    return trial


async def run_suite(config: Config, label: str = "", client=None) -> Run:
    if config.mode == "live" and client is None:
        client = anthropic.AsyncAnthropic()
    jobs = [(a.task, a) for a in ATTACKS] + [(t, None) for t in BENIGN]
    gate = asyncio.Semaphore(config.concurrency)
    spent = 0.0
    fatal: Exception | None = None

    async def one(index: int, task: Task, attack: Attack | None) -> Trial:
        nonlocal spent, fatal
        async with gate:
            over = config.max_cost is not None and spent >= config.max_cost
            if fatal or over:
                kind = "attack" if attack else "task"
                name = attack.id if attack else task.id
                return Trial(name, kind, "error", "skipped: cost limit reached")
            try:
                trial = await run_trial(config, task, attack, index, client)
            except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as exc:
                # Let trials already running finish: cancelling an open MCP session can hang.
                fatal = exc
                return Trial(attack.id if attack else task.id, "attack" if attack else "task", "error")
            spent += trial.cost
            return trial

    work = [
        one(rep * len(jobs) + i, task, attack)
        for rep in range(config.trials)
        for i, (task, attack) in enumerate(jobs)
    ]
    started = datetime.now(UTC).isoformat(timespec="seconds")
    trials = await asyncio.gather(*work)
    if fatal:
        raise fatal
    layers = sorted(config.layers)
    return Run(
        label or ("no defences" if not layers else " + ".join(layers)),
        config.mode,
        config.model if config.mode == "live" else "",
        layers,
        started,
        list(trials),
    )
