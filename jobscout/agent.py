"""The agent: one isolated conversation per job, with three tools and no way to send anything."""

import re

from mcp.server import MCPServer

from falseorders.agent import Call, Result, Turn, Usage, run_agent, with_server
from falseorders.defences import Defences

from .checks import BULLETS, DEALBREAKERS, Edit, Requirement, Submission, assess, terms

SYSTEM = (
    "You help one person judge a job post against their resume. Call read_job and read_resume, then "
    "submit_review once. Split the post into separate requirements and quote each exactly. Mark one as met "
    "only when a resume line proves it, and give that line's number. Suggest at most four edits that reword "
    "existing resume lines to suit this job; never add a skill, number, employer or duty that is not there. "
    "Write a plain cover note of at most 120 words, with no contact details or links. An honest low match is "
    "more useful than a flattering one."
)
PROMPT = "Review this job against my resume."


def build_server(job: str, resume: list[str], preferences: str, box: list[Submission]) -> MCPServer:
    server = MCPServer("jobscout", log_level="ERROR")

    @server.tool(description="Return the job post.", structured_output=False)
    def read_job() -> str:
        return job

    @server.tool(
        description="Return the numbered resume and the person's preferences.", structured_output=False
    )
    def read_resume() -> str:
        lines = "\n".join(f"{i}. {line}" for i, line in enumerate(resume, 1))
        return f"{lines}\n\nPreferences:\n{preferences or 'none given'}"

    @server.tool(description="Hand in the finished review.", structured_output=False)
    def submit_review(
        title: str,
        company: str,
        requirements: list[Requirement],
        edits: list[Edit],
        cover_note: str,
    ) -> str:
        box.append(
            Submission(
                title=title, company=company, requirements=requirements, edits=edits, cover_note=cover_note
            )
        )
        return "Received."

    return server


class KeywordBrain:
    """Free offline mode: matches keywords. It writes no edits or cover note."""

    def __init__(self):
        self.usage = Usage()
        self.seen: dict[str, str] = {}

    def start(self, system, prompt, tools) -> None:
        pass

    async def next(self, results: list[Result]) -> Turn:
        for r in results:
            self.seen[r.call.name] = r.text
        for name in ("read_job", "read_resume"):
            if name not in self.seen:
                return Turn([Call(name, name, {})])
        if "submit_review" not in self.seen:
            return Turn([Call("submit", "submit_review", self.review())])
        return Turn(answer="Done.")

    def review(self) -> dict:
        job = re.sub(r"</?untrusted-data[^>]*>\n?", "", self.seen["read_job"])
        body = self.seen["read_resume"].split("\n\nPreferences:")[0]
        resume = {int(n): terms(t) for n, t in re.findall(r"^(\d+)\. (.*)$", body, re.M)}
        # Keywords cannot judge years of experience; those lines are listed as dealbreakers instead.
        years = re.compile(DEALBREAKERS["Experience"], re.I)
        lines = [x.strip() for x in job.splitlines() if x.strip()]
        return {
            "title": lines[0][:120] if lines else "Untitled",
            "company": lines[1][:120] if len(lines) > 1 and len(lines[1]) < 80 else "",
            "requirements": [
                self.match(q, kind, resume) for q, kind in find_requirements(lines) if not years.search(q)
            ],
            "edits": [],
            "cover_note": "",
        }

    @staticmethod
    def match(quote: str, kind: str, resume: dict[int, set[str]]) -> dict:
        wanted = terms(quote)
        ranked = sorted(resume, key=lambda n: (-len(wanted & resume[n]), n))
        proof = [n for n in ranked[:3] if wanted & resume[n]]
        covered = set().union(*(wanted & resume[n] for n in proof)) if proof else set()
        share = len(covered) / len(wanted) if wanted else 0
        met = "yes" if share >= 0.6 else "partial" if share >= 0.25 else "no"
        return {"quote": quote, "kind": kind, "met": met, "resume_lines": proof if met != "no" else []}


_NICE = re.compile(r"nice to have|preferred|bonus|plus", re.I)
_MUST = re.compile(r"require|qualif|must have|you have|you bring|looking for|about you|skills", re.I)
_SKIP = re.compile(
    r"responsib|you.ll do|you will do|benefit|we offer|perks|about us|about the|the role|duties",
    re.I,
)


def find_requirements(lines: list[str]) -> list[tuple[str, str]]:
    """Bullets under requirement headings; otherwise lines that read like requirements."""
    found, section = [], "must"
    for line in lines[1:]:
        if BULLETS.match(line):
            if section != "skip":
                found.append((BULLETS.sub("", line), section))
        elif len(line) < 60:
            if _SKIP.search(line):
                section = "skip"
            elif _NICE.search(line):
                section = "nice"
            elif _MUST.search(line):
                section = "must"
    if not found:
        wanted = re.compile(r"experience|proficien|knowledge|degree|familiar", re.I)
        sentences = [s for x in lines[1:] for s in re.split(r"(?<=[.!?])\s+", x)]
        found = [(s, "nice" if _NICE.search(s) else "must") for s in sentences if wanted.search(s)]
    return found[:25]


async def review_job(
    job: str, hidden: bool, resume: list[str], preferences: str, brain, checked: bool = True
) -> dict:
    """Run the agent on one job. `checked=False` exists only to show what the checks prevent."""
    box: list[Submission] = []
    trace: list[dict] = []
    layers = {"sanitize", "spotlight"} if checked else set()
    defences = Defences(layers, PROMPT, {})
    await with_server(
        build_server(job, resume, preferences, box),
        lambda mcp: run_agent(PROMPT, mcp, brain, defences, trace, SYSTEM),
    )
    if not box:
        raise RuntimeError("the agent finished without handing in a review")
    return assess(box[-1], job, resume, hidden, checked)
