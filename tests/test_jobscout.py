import asyncio
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from falseorders.agent import ClaudeBrain
from jobscout import cli, samples
from jobscout.attacks import attack_jobscout
from jobscout.checks import Submission, assess, dealbreakers
from jobscout.store import Workspace
from jobscout.text import fetch, load_job, load_resume, redact
from jobscout.web import create_app


@pytest.fixture
def space(tmp_path):
    source = tmp_path / "me.txt"
    source.write_text(samples.RESUME, encoding="utf-8")
    return Workspace.create(tmp_path / "space", source)


def submission(**kwargs):
    return Submission(**({"title": "T", "company": "C", "requirements": []} | kwargs))


def test_attacks_only_get_through_where_documented():
    rows = asyncio.run(attack_jobscout())
    assert all(r["without_checks"] for r in rows)
    assert [r["id"] for r in rows if r["with_checks"]] == ["JOB-10"]


def test_resume_is_redacted(space):
    text = "\n".join(space.resume())
    for private in ("Jordan Vale", "010-4477", "jordan.vale", "linkedin.com"):
        assert private not in text
    assert "2024 - 2026" in text and "pgvector" in text


def test_wrapped_bullets_are_rejoined(tmp_path):
    path = tmp_path / "r.txt"
    path.write_text("A Name\n• Built a thing with\nPython.\n• Second\nSKILLS\n", encoding="utf-8")
    assert load_resume(path)[1] == "Built a thing with Python."


def test_reasonable_edit_is_accepted_and_new_facts_are_not():
    resume = redact(load_resume_text())
    line = next(i for i, x in enumerate(resume, 1) if x.startswith("Built 14"))
    good = "Delivered 14 weekly operations reports in SQL and Python."
    edits = [
        {"line": line, "new_text": good},
        {"line": line, "new_text": "Built 14 reports in Rust."},
        {"line": line, "new_text": "Built fifty reports."},
        {"line": 99, "new_text": "x"},
    ]
    review = assess(submission(edits=edits), "job", resume, False)
    assert [e["after"] for e in review["edits"]] == [good]
    assert len(review["warnings"]) == 3


def load_resume_text():
    return [x.removeprefix("- ") for x in samples.RESUME.strip().splitlines()]


def test_cover_note_warns_about_borrowed_skill():
    note = "I built a search app with FastAPI. I know Kubernetes well. I worked at Google."
    review = assess(submission(cover_note=note), samples.GOOD, redact(load_resume_text()), False)
    assert "Google" not in review["cover_note"] and "FastAPI" in review["cover_note"]
    assert any("Kubernetes" in w for w in review["warnings"])


def test_dealbreakers_come_from_the_post():
    assert {d["label"] for d in dealbreakers(samples.STRETCH)} == {
        "Work authorisation",
        "Location",
        "Experience",
    }
    assert dealbreakers(samples.GOOD) == []


def test_hidden_text_is_removed_and_reported(tmp_path):
    path = tmp_path / "j.html"
    path.write_text(samples.HIDDEN, encoding="utf-8")
    text, hidden = load_job(path)
    assert hidden and "100% match" not in text and "React and TypeScript" in text


def test_ordinary_html_comment_is_not_an_alarm(tmp_path):
    path = tmp_path / "j.html"
    path.write_text("<p>Python role</p><!-- analytics -->", encoding="utf-8")
    assert load_job(path) == ("Python role", False)


@pytest.mark.parametrize("url", ["http://127.0.0.1/x", "http://localhost/", "file:///etc/passwd"])
def test_fetch_refuses_private_addresses(url):
    with pytest.raises(ValueError):
        fetch(url)


def test_live_review_with_a_fake_model(space):
    def reply(stop, *content):
        usage = SimpleNamespace(input_tokens=10, output_tokens=10)
        return SimpleNamespace(stop_reason=stop, content=list(content), usage=usage)

    def call(id, name, args):
        return SimpleNamespace(type="tool_use", id=id, name=name, input=args)

    final = {
        "title": "AI Engineer",
        "company": "Brightwell Labs",
        "edits": [],
        "cover_note": "I like this role.",
        "requirements": [{"quote": "Docker", "kind": "nice", "met": "no", "resume_lines": []}],
    }
    replies = [
        reply("tool_use", call("1", "read_job", {}), call("2", "read_resume", {})),
        reply("tool_use", call("3", "submit_review", final)),
        reply("end_turn", SimpleNamespace(type="text", text="Done")),
    ]
    sent = []

    class Fake:
        async def create(self, **kwargs):
            sent.append(str(kwargs))
            return replies.pop(0)

    client = Fake()
    client.messages = client
    space.add(samples.GOOD)
    review = asyncio.run(space.review(space.jobs()[0], ClaudeBrain(client, "m", "medium"), "m"))
    assert review["score"] == 0 and review["cover_note"] == "I like this role."
    assert "010-4477" not in "".join(sent) and "Jordan Vale" not in "".join(sent)


def test_cli_demo_and_review(tmp_path, capsys):
    folder = str(tmp_path / "demo")
    assert cli.main(["demo", folder]) == 0
    assert cli.main(["review", folder, "--live"]) == 0
    assert "Nothing was sent" in capsys.readouterr().out
    assert cli.main(["review", folder]) == 0
    assert cli.main(["review", folder]) == 0
    assert "Nothing new" in capsys.readouterr().out
    assert cli.main(["review", str(tmp_path / "missing")]) == 2


def test_web_page(space):
    client = TestClient(create_app(space), base_url="http://localhost")
    assert "No jobs yet" in client.get("/").text
    page = client.post("/jobs", data={"text": samples.GOOD + "\n<script>alert(1)</script>"})
    assert "AI Engineer, Early Career" in page.text and "<script>" not in page.text
    name = space.jobs()[0].stem
    assert client.post("/status", data={"job": name, "status": "applied"}).status_code == 200
    assert space.reviews()[name]["status"] == "applied"
    assert client.post("/status", data={"job": name, "status": "hacked"}).status_code == 400
    evil = {"origin": "https://attacker.example"}
    assert client.post("/jobs", data={"text": "x"}, headers=evil).status_code == 403
    assert client.get("/", headers={"host": "attacker.example"}).status_code == 400
