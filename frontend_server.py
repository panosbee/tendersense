"""Standalone TenderSense frontend server.

Runs the HTML/static UI in a lightweight process separate from the FastAPI
backend so page navigation stays responsive while crawler and matching jobs are
busy on port 8000.
"""
from __future__ import annotations

import os
from pathlib import Path

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles


ROOT_DIR = Path(__file__).resolve().parent
FRONTEND_DIR = ROOT_DIR / "frontend"
BACKEND_URL = os.getenv("TENDERSENSE_BACKEND_URL", "http://127.0.0.1:8000").rstrip("/")

PAGE_ROUTES: dict[str, str] = {
    "": "landing.html",
    "about": "about.html",
    "app": "app.html",
    "awards": "awards.html",
    "buy": "buy.html",
    "chat": "chat.html",
    "contact": "contact.html",
    "drafts": "drafts.html",
    "forgot-password": "forgot-password.html",
    "guide": "guide.html",
    "insights": "insights.html",
    "knowledge": "knowledge.html",
    "login": "login.html",
    "matches": "matches.html",
    "onboarding": "onboarding.html",
    "opportunities": "opportunities.html",
    "overview": "overview.html",
    "privacy": "privacy.html",
    "reset-password": "reset-password.html",
    "settings": "settings.html",
    "tenders": "tenders.html",
    "terms": "terms.html",
}

app = FastAPI(title="TenderSense Frontend")
app.mount("/static", StaticFiles(directory=FRONTEND_DIR / "static"), name="static")


async def _proxy_response(client: httpx.AsyncClient, response: httpx.Response):
    try:
        async for chunk in response.aiter_raw():
            yield chunk
    finally:
        await response.aclose()
        await client.aclose()


@app.api_route("/api/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
async def proxy_api(path: str, request: Request) -> Response:
    target = f"{BACKEND_URL}/api/{path}"
    if request.url.query:
        target = f"{target}?{request.url.query}"

    headers = {
        key: value
        for key, value in request.headers.items()
        if key.lower() not in {"host", "content-length"}
    }
    # Forward the real client IP so the backend rate limiter sees per-user
    # IPs instead of 127.0.0.1. Append if an upstream proxy (nginx) already
    # set X-Forwarded-For; the backend reads the FIRST entry.
    client_ip = request.client.host if request.client else ""
    if client_ip:
        upstream = headers.get("x-forwarded-for", "")
        headers["x-forwarded-for"] = f"{upstream}, {client_ip}".strip(", ")
    body = await request.body()

    client = httpx.AsyncClient(timeout=None, follow_redirects=False)
    outbound = client.build_request(request.method, target, headers=headers, content=body)
    response = await client.send(outbound, stream=True)
    passthrough_headers = {
        key: value
        for key, value in response.headers.items()
        if key.lower() not in {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers", "transfer-encoding", "upgrade"}
    }
    return StreamingResponse(
        _proxy_response(client, response),
        status_code=response.status_code,
        headers=passthrough_headers,
    )


@app.get("/tenders/{tender_id}")
async def tender_detail(tender_id: str) -> FileResponse:
    _ = tender_id
    return FileResponse(FRONTEND_DIR / "tender.html")


@app.get("/guide.md")
async def guide_md() -> FileResponse:
    return FileResponse(ROOT_DIR / "USER_GUIDE.md", media_type="text/markdown")


@app.get("/robots.txt")
async def robots_txt() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "robots.txt", media_type="text/plain")


@app.get("/sitemap.xml")
async def sitemap_xml() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "sitemap.xml", media_type="application/xml")


@app.get("/llms.txt")
async def llms_txt() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "llms.txt", media_type="text/plain")


@app.get("/google{verification_code}.html")
async def google_verification(verification_code: str) -> FileResponse:
    candidate = FRONTEND_DIR / f"google{verification_code}.html"
    if candidate.is_file():
        return FileResponse(candidate, media_type="text/html")
    return FileResponse(FRONTEND_DIR / "index.html")


@app.get("/drafts/{draft_id}")
async def draft_detail(draft_id: str) -> FileResponse:
    _ = draft_id
    return FileResponse(FRONTEND_DIR / "draft.html")


@app.get("/{path:path}")
async def frontend_page(path: str) -> FileResponse:
    clean_path = path.strip("/")
    page = PAGE_ROUTES.get(clean_path)
    if page:
        return FileResponse(FRONTEND_DIR / page)
    candidate = FRONTEND_DIR / f"{clean_path}.html"
    if candidate.is_file():
        return FileResponse(candidate)
    return FileResponse(FRONTEND_DIR / "index.html")