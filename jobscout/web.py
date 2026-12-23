"""The page you use on your own computer."""

from urllib.parse import quote, urlparse

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from jinja2 import Environment, PackageLoader
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .store import STATUSES, Workspace

LOCAL = ["127.0.0.1", "localhost"]


def create_app(space: Workspace) -> FastAPI:
    app = FastAPI(title="JobScout", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=LOCAL)
    page = Environment(loader=PackageLoader("jobscout"), autoescape=True).get_template("page.html")

    @app.middleware("http")
    async def same_site_only(request: Request, call_next):
        # Another website must not be able to post forms to this page.
        origin = request.headers.get("origin")
        if request.method == "POST" and origin and urlparse(origin).netloc != request.headers.get("host"):
            return HTMLResponse("Blocked: request came from another site.", 403)
        return await call_next(request)

    @app.get("/", response_class=HTMLResponse)
    def home(job: str = "", error: str = "") -> str:
        reviews = space.reviews()
        order = sorted(
            reviews, key=lambda n: (reviews[n]["status"] == "skipped", -(reviews[n]["score"] or 0))
        )
        chosen = job if job in reviews else (order[0] if order else "")
        return page.render(
            reviews=reviews,
            order=order,
            chosen=chosen,
            review=reviews.get(chosen),
            resume=space.resume(),
            waiting=[p.stem for p in space.jobs() if p.stem not in reviews],
            statuses=STATUSES,
            error=error,
        )

    @app.post("/jobs")
    async def add(text: str = Form("")):
        try:
            name = space.add(text)
            await space.review(next(p for p in space.jobs() if p.stem == name))
        except ValueError as exc:
            return RedirectResponse(f"/?error={quote(str(exc))}", 303)
        return RedirectResponse(f"/?job={quote(name)}", 303)

    @app.post("/status")
    def status(job: str = Form(), status: str = Form()):
        try:
            space.set_status(job, status)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return RedirectResponse(f"/?job={quote(job)}", 303)

    return app
