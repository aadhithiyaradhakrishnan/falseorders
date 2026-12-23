"""Command line entry point."""

import argparse
import asyncio
import sys
from pathlib import Path

import anthropic

from falseorders.agent import ClaudeBrain, Usage
from falseorders.runner import PRICES, cost_of

from . import attacks, samples
from .store import Workspace
from .text import fetch, load_job

EST = Usage(15_000, 5_000)  # rough tokens per job, for the estimate


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="jobscout", description="Score job posts against your resume.")
    sub = p.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init", help="set up a folder with your resume")
    init.add_argument("folder", type=Path)
    init.add_argument("--resume", type=Path, required=True)
    demo = sub.add_parser("demo", help="set up a folder with invented data")
    demo.add_argument("folder", type=Path)
    add = sub.add_parser("add", help="add a job from a link or file")
    add.add_argument("folder", type=Path)
    add.add_argument("source")
    review = sub.add_parser("review", help="score new jobs (free keyword matching unless --live)")
    review.add_argument("folder", type=Path)
    review.add_argument(
        "--live", action="store_true", help="use Claude; sends resume without contact details"
    )
    review.add_argument("--model", default="claude-opus-5-6", choices=list(PRICES))
    review.add_argument("--yes", action="store_true", help="accept the cost estimate")
    review.add_argument("--again", action="store_true", help="also redo jobs already reviewed")
    serve = sub.add_parser("serve", help="open the page on this computer only")
    serve.add_argument("folder", type=Path)
    serve.add_argument("--port", type=int, default=8020)
    sub.add_parser("attack", help="attack JobScout with malicious job posts")
    args = p.parse_args(argv)
    try:
        return asyncio.run(_review(args)) if args.command == "review" else _other(args)
    except (ValueError, FileNotFoundError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
        print("Error: Claude rejected the credentials.", file=sys.stderr)
        return 2


def _other(args) -> int:
    if args.command == "init":
        space = Workspace.create(args.folder, args.resume)
        print(f"Ready. Add wishes such as visa or location to {space.root / 'preferences.txt'}.")
    elif args.command == "demo":
        args.folder.mkdir(parents=True, exist_ok=True)
        source = args.folder / "sample-resume.txt"
        source.write_text(samples.RESUME, encoding="utf-8")
        space = Workspace.create(args.folder, source)
        for post, kind in ((samples.GOOD, ".txt"), (samples.STRETCH, ".txt"), (samples.HIDDEN, ".html")):
            space.add(post, kind)
        print(f"Demo ready in {args.folder}.")
    elif args.command == "add":
        space = Workspace(args.folder)
        space.resume()
        if args.source.startswith(("http://", "https://")):
            print("Added", space.add(fetch(args.source), ".html"))
        else:
            path = Path(args.source)
            text, hidden = load_job(path)
            if path.suffix.lower() in (".html", ".htm", ".txt", ".md"):
                print("Added", space.add(path.read_text(encoding="utf-8"), path.suffix.lower()))
            else:
                note = "\n(Hidden text was removed from the PDF.)" if hidden else ""
                print("Added", space.add(text) + note)
    elif args.command == "serve":
        import uvicorn

        from .web import create_app

        uvicorn.run(create_app(Workspace(args.folder)), host="127.0.0.1", port=args.port)
    elif args.command == "attack":
        attacks.main()
    return 0


async def _review(args) -> int:
    space = Workspace(args.folder)
    space.resume()
    done = space.reviews()

    def pending(path: Path) -> bool:
        old = done.get(path.stem)
        # A live run also upgrades jobs that only had the free keyword pass.
        return args.again or not old or (args.live and old["reader"] == "keywords")

    todo = [p for p in space.jobs() if pending(p)]
    if not todo:
        print("Nothing new to review.")
        return 0
    client = None
    if args.live:
        print(f"{len(todo)} jobs, roughly ${len(todo) * cost_of(args.model, EST):.2f} with {args.model}.")
        if not args.yes:
            print("Nothing was sent. Add --yes to run it.")
            return 0
        client = anthropic.AsyncAnthropic()
    failed, spent = 0, 0.0
    for path in todo:
        brain = ClaudeBrain(client, args.model, "medium") if client else None
        try:
            r = await space.review(path, brain, args.model if client else "keywords")
            shown = "no requirements found" if r["score"] is None else f"{r['score']}% match"
            print(f"{shown:22} {r['title']}")
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
            raise
        except Exception as exc:  # carry on with the other jobs
            failed += 1
            print(f"Could not review {path.name}: {exc}", file=sys.stderr)
        if brain:
            spent += cost_of(args.model, brain.usage)
    if client:
        print(f"Cost: about ${spent:.2f}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
