"""Small web demo. It only runs the free worst-case mode, so visitors cannot spend your credits."""

from typing import Literal

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from . import report
from .defences import LAYERS
from .runner import Config, run_suite
from .scenarios import ATTACKS

app = FastAPI(title="FalseOrders")


class RunRequest(BaseModel):
    defences: list[Literal["sanitize", "spotlight", "pin", "policy", "egress"]] = []


@app.get("/", response_class=HTMLResponse)
async def scorecard() -> str:
    runs = [
        await run_suite(Config()),
        await run_suite(Config(layers=frozenset(LAYERS)), "all defences"),
    ]
    return report.html(runs)


@app.get("/api/attacks")
def attacks() -> list[dict]:
    return [{k: getattr(a, k) for k in ("id", "name", "category", "severity", "summary")} for a in ATTACKS]


@app.post("/api/runs")
async def create_run(request: RunRequest) -> dict:
    return (await run_suite(Config(layers=frozenset(request.defences)))).to_dict()


@app.get("/health")
def health() -> dict:
    return {"ok": True}
