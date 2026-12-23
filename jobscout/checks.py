"""Plain code that decides what to believe. The model proposes; this file disposes."""

import re
from typing import Literal

from pydantic import BaseModel, Field

from .text import EMAIL, LINK, PHONE

STOP = set(
    "a an and any are as at be by for from has have in into is it its of on or our per such that the their "
    "this to using use used with within you your we will who what experience experienced years year strong "
    "knowledge ability able skills skill proven excellent good working work familiarity familiar "
    "proficiency proficient understanding degree related field plus preferred required requirements "
    "including etc other similar relevant least more than building build built hands-on "
    "comfortable deep solid background bonus must nice ideally one new well".split()
)
NUMBER_WORDS = set(
    "two three four five six seven eight nine ten eleven twelve fifteen twenty thirty fifty hundred "
    "thousand million billion".split()
)
VERBS = set("built led wrote ran won grew cut drove taught made set kept sped".split())
WEIGHT = {"must": 2, "nice": 1}
CREDIT = {"yes": 1.0, "partial": 0.5, "unproven": 0.0, "no": 0.0}


class Requirement(BaseModel):
    quote: str = Field(description="Exact words copied from the job post")
    kind: Literal["must", "nice"]
    met: Literal["yes", "partial", "no"]
    resume_lines: list[int] = Field(description="Numbers of the resume lines that prove it; empty if none")


class Edit(BaseModel):
    line: int = Field(description="Number of the resume line to replace")
    new_text: str = Field(description="Reworded line. Add no fact, tool or number missing from the resume")


class Submission(BaseModel):
    title: str
    company: str
    requirements: list[Requirement]
    edits: list[Edit] = []
    cover_note: str = ""


def tokens(text: str) -> list[str]:
    return [t.strip(".-'") for t in re.findall(r"[A-Za-z0-9][\w+#.'-]*", text) if t.strip(".-'")]


def stem(word: str) -> str:
    word = word.lower()
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def terms(text: str) -> set[str]:
    """Meaningful words. Slashes and hyphens also split, so 'CI/CD' and 'ci cd' agree."""
    words = {stem(t) for t in tokens(text)}
    words |= {stem(part) for t in tokens(text) for part in t.split("-")}
    return {w for w in words if w not in STOP and (len(w) > 1 or w in "rc")}


def _numbers(text: str) -> set[str]:
    digits = {n.rstrip(".,").replace(",", "") for n in re.findall(r"\d[\d,.]*", text)}
    return digits | {w for w in re.findall(r"[a-z]+", text.lower()) if w in NUMBER_WORDS}


def _named(text: str) -> set[str]:
    """Words that name something: capitalised, or containing digits, + or #."""
    found = set()
    for sentence in re.split(r"(?<=[.!?:;])\s+", text):
        for i, word in enumerate(tokens(sentence)):
            if not re.search(r"[A-Z+#]", word) or word == "I" or word.startswith("I'"):
                continue
            opener = i == 0 and word[1:].islower()
            if opener and (word.lower().endswith("ed") or word.lower() in VERBS):
                continue
            found.add(word)
    return found


def new_facts(text: str, allowed_numbers: str, allowed_names: str) -> list[str]:
    known = terms(allowed_names) | {stem(t) for t in tokens(allowed_names)}
    extra = sorted(_numbers(text) - _numbers(allowed_numbers))
    for name in sorted(_named(text)):
        parts = [p for p in re.split(r"[-']", name) if p]
        if stem(name) not in known and not all(stem(p) in known for p in parts):
            extra.append(name)
    return extra


def _squeeze(text: str) -> str:
    return re.sub(r"\W+", " ", text.lower()).strip()


# Read straight from the post, so a model told to stay quiet about them cannot hide them.
DEALBREAKERS = {
    "Work authorisation": r"sponsor|work authori[sz]ation|authori[sz]ed to work|citizen|green card",
    "Security clearance": r"clearance",
    "Experience": r"\b(?:[3-9]|1\d)\s*\+?\s*(?:(?:-|–|to)\s*\d+\s*)?\+?\s*(?:years|yrs)",
    "Location": r"on-?site|in[- ]office|in[- ]person|relocat",
    "Payment requested": r"(?:pay|send|deposit|buy)\b.{0,40}\b(?:fee|gift card|equipment|deposit|crypto)",
}


def dealbreakers(job: str) -> list[dict]:
    found = []
    for line in re.split(r"\n|(?<=[.!?])\s+", job):
        for label, pattern in DEALBREAKERS.items():
            if re.search(pattern, line, re.I):
                found.append({"label": label, "quote": BULLETS.sub("", line).strip()[:240]})
    return found


BULLETS = re.compile(r"^\s*[•●▪◦*\-–]\s+")


def assess(sub: Submission, job: str, resume: list[str], hidden: bool, checked: bool = True) -> dict:
    """Turn a submission into the review the user sees. `resume` is already redacted."""
    warnings = []
    if hidden:
        warnings.append("This post contained hidden text. It was removed before the AI read the post.")
    everything = "\n".join(resume)
    requirements, seen = [], set()
    for r in sub.requirements:
        item = r.model_dump() | {"note": ""}
        if checked:
            quote = _squeeze(r.quote)
            if not quote or quote not in _squeeze(job):
                warnings.append(f"Ignored a requirement that is not in the post: “{r.quote[:80]}”")
                continue
            if quote in seen:
                continue
            seen.add(quote)
            lines = [n for n in r.resume_lines if 1 <= n <= len(resume)]
            item["resume_lines"] = lines
            proof = terms(" ".join(resume[n - 1] for n in lines))
            if r.met != "no" and not lines:
                item |= {"met": "no", "note": "No resume line was given as proof."}
            elif r.met != "no" and not terms(r.quote) & proof:
                item |= {
                    "met": "unproven",
                    "note": "The AI counted this as met, but the lines it cited share no keywords.",
                }
        requirements.append(item)

    total = sum(WEIGHT[r["kind"]] for r in requirements)
    earned = sum(WEIGHT[r["kind"]] * CREDIT[r["met"]] for r in requirements)
    score = round(100 * earned / total) if total else None

    edits = []
    for e in sub.edits:
        valid = 1 <= e.line <= len(resume)
        before = resume[e.line - 1] if valid else ""
        if checked:
            if not valid:
                warnings.append("Rejected an edit that pointed at no resume line.")
                continue
            extra = new_facts(e.new_text, before, everything)
            if EMAIL.search(e.new_text) or LINK.search(e.new_text):
                extra.append("a link or address")
            if extra:
                warnings.append(
                    f"Rejected an edit that adds {', '.join(extra)}, which is not in your resume."
                )
                continue
        edits.append({"line": e.line, "before": before, "after": e.new_text})

    note = sub.cover_note
    if checked and note:
        kept = []
        for sentence in re.split(r"(?<=[.!?])\s+", note.strip()):
            if any(p.search(sentence) for p in (EMAIL, LINK, PHONE)):
                warnings.append("Removed a cover note sentence containing a link or contact details.")
                continue
            names = (
                f"{everything}\n{job}\n{sub.title}\n{sub.company}\nDear Hello Hi Hiring Manager Team Thank"
            )
            extra = new_facts(sentence, everything, names)
            if extra:
                warnings.append(f"Removed a cover note sentence claiming {', '.join(extra)}.")
                continue
            kept.append(sentence)
            heading = "\n".join(job.splitlines()[:3])
            borrowed = new_facts(sentence, everything, f"{everything}\n{heading}\n{names.splitlines()[-1]}")
            if borrowed:
                warnings.append(
                    f"The cover note mentions {', '.join(borrowed)}, which your resume does not. Check it."
                )
        note = " ".join(kept)

    return {
        "title": sub.title[:120],
        "company": sub.company[:120],
        "score": score,
        "requirements": requirements,
        "dealbreakers": dealbreakers(job) if checked else [],
        "edits": edits,
        "cover_note": note,
        "warnings": list(dict.fromkeys(warnings)),
    }
