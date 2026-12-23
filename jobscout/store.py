"""A folder on your computer: resume, preferences, job posts and reviews."""

import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from .agent import KeywordBrain, review_job
from .text import load_job, load_resume, redact

STATUSES = ("to review", "want to apply", "applied", "interview", "skipped")
RESUME_TYPES = (".pdf", ".txt", ".md")
JOB_TYPES = (".txt", ".html", ".htm", ".pdf", ".md")


@dataclass
class Workspace:
    root: Path

    @classmethod
    def create(cls, root: Path, resume: Path) -> "Workspace":
        if resume.suffix.lower() not in RESUME_TYPES:
            raise ValueError("the resume must be a PDF, .txt or .md file")
        if cls(root).resume_path:
            raise ValueError(f"{root} already has a resume")
        load_resume(resume)  # fail early if it cannot be read
        (root / "jobs").mkdir(parents=True, exist_ok=True)
        shutil.copyfile(resume, root / f"resume{resume.suffix.lower()}")
        prefs = root / "preferences.txt"
        if not prefs.exists():
            prefs.write_text("", encoding="utf-8")
        return cls(root)

    @property
    def resume_path(self) -> Path | None:
        paths = [self.root / f"resume{s}" for s in RESUME_TYPES]
        return next((p for p in paths if p.exists()), None)

    def resume(self) -> list[str]:
        if not self.resume_path:
            raise ValueError(f"{self.root} is not set up; run: jobscout init {self.root} --resume FILE")
        return redact(load_resume(self.resume_path))

    def jobs(self) -> list[Path]:
        return sorted(p for p in (self.root / "jobs").glob("*") if p.suffix.lower() in JOB_TYPES)

    def add(self, text: str, suffix: str = ".txt") -> str:
        if not text.strip():
            raise ValueError("the job post is empty")
        first = re.sub(r"<[^>]+>", " ", text).strip().splitlines()[0]
        slug = re.sub(r"[^a-z0-9]+", "-", first.lower()).strip("-")[:50] or "job"
        folder = self.root / "jobs"
        folder.mkdir(parents=True, exist_ok=True)
        name, n = slug, 2
        while any(p.stem == name for p in folder.iterdir()):
            name, n = f"{slug}-{n}", n + 1
        (folder / f"{name}{suffix}").write_text(text, encoding="utf-8")
        return name

    def reviews(self) -> dict[str, dict]:
        path = self.root / "reviews.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    def save(self, name: str, review: dict) -> None:
        reviews = self.reviews()
        review["status"] = review.get("status") or reviews.get(name, {}).get("status", STATUSES[0])
        reviews[name] = review
        temp = self.root / "reviews.json.tmp"
        temp.write_text(json.dumps(reviews, indent=2, ensure_ascii=False), encoding="utf-8")
        temp.replace(self.root / "reviews.json")

    def set_status(self, name: str, status: str) -> None:
        reviews = self.reviews()
        if name not in reviews or status not in STATUSES:
            raise ValueError("unknown job or status")
        self.save(name, reviews[name] | {"status": status})

    async def review(self, path: Path, brain=None, reader: str = "keywords") -> dict:
        job, hidden = load_job(path)
        if not job:
            raise ValueError(f"no text found in {path.name}")
        prefs = self.root / "preferences.txt"
        preferences = prefs.read_text(encoding="utf-8").strip() if prefs.exists() else ""
        review = await review_job(job, hidden, self.resume(), preferences, brain or KeywordBrain())
        review["reader"] = reader
        self.save(path.stem, review)
        return review
