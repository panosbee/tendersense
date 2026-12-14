"""🔌 Public API v1 + MCP — για AI agents (X-API-Key + credits).

Ίδια δεδομένα με το προϊόν: γράφος ΚΗΜΔΗΣ, ΓΕΜΗ, οικονομικά, ΧΑΑ.
MCP (JSON-RPC 2.0) με 3 tools. Fail-closed: χωρίς key 401, χωρίς
credits 402. ΠΟΤΕ εικασίες — ό,τι λείπει λέγεται ρητά.
"""
from __future__ import annotations

import logging
import re
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request, status
from fastapi.responses import JSONResponse, PlainTextResponse, Response

logger = logging.getLogger(__name__)

router = APIRouter(tags=["public-v1"])

_MCP_TOOLS = [
    {
        "name": "search_companies",
        "description": ("Αναζήτηση ελληνικών εταιρειών στον γράφο ΚΗΜΔΗΣ "
                        "(όνομα/ΑΦΜ). Επιστρέφει ΑΦΜ, όνομα, συμβάσεις, €."),
        "inputSchema": {"type": "object", "properties": {
            "query": {"type": "string", "description": "Όνομα ή 9ψήφιο ΑΦΜ"},
            "limit": {"type": "integer", "default": 10},
        }, "required": ["query"]},
    },
    {
        "name": "get_company",
        "description": ("Πλήρες προφίλ εταιρείας: ταυτότητα, οικονομικά "
                        "(ΓΕΜΗ), διοίκηση/μέτοχοι, συνδεδεμένες, δημόσιες "
                        "συμβάσεις, ΧΑΑ, κυρώσεις."),
        "inputSchema": {"type": "object", "properties": {
            "vat": {"type": "string", "description": "9ψήφιο ΑΦΜ"},
        }, "required": ["vat"]},
    },
    {
        "name": "get_company_llm",
        "description": ("Το ίδιο προφίλ σε markdown (μία κλήση, ~12KB) — "
                        "βελτιστοποιημένο για LLM context."),
        "inputSchema": {"type": "object", "properties": {
            "vat": {"type": "string", "description": "9ψήφιο ΑΦΜ"},
        }, "required": ["vat"]},
    },
]


async def _auth(raw: str | None, *, spend: bool = True):
    """X-API-Key → credits (atomic). 401/402 — fail-closed."""
    from backend.core.investsense.api_keys import peek_key
    from backend.core.investsense.api_keys import spend as _spend
    from backend.db.mongo import get_db

    db = get_db()
    if not raw:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED,
                            "X-API-Key header required")
    if not spend:
        ctx = await peek_key(db, raw)
        if not ctx:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED,
                                "Invalid API key")
        return ctx, db
    ctx = await _spend(db, raw)
    if not ctx.get("ok"):
        if ctx.get("error") == "no_credits":
            raise HTTPException(status.HTTP_402_PAYMENT_REQUIRED,
                                "No API credits left — top up at /account")
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid API key")
    return ctx, db


@router.get("/api/v1/user")
async def api_user(
        x_api_key: str | None = Header(None, alias="X-API-Key"),
) -> dict[str, Any]:
    """Στοιχεία key + υπόλοιπο credits (ΔΕΝ χρεώνει)."""
    ctx, _db = await _auth(x_api_key, spend=False)
    return {"ok": True, "name": ctx["key"].get("name"),
            "prefix": ctx["key"].get("prefix"), "credits": ctx["credits"]}


@router.get("/api/v1/search")
async def api_search(
        q: str = "", limit: int = 10,
        x_api_key: str | None = Header(None, alias="X-API-Key"),
) -> dict[str, Any]:
    """Αναζήτηση εταιρειών (όνομα/ΑΦΜ) — 1 credit."""
    from backend.core.market_graph.companies import normalize_vat

    ctx, db = await _auth(x_api_key)
    qq = (q or "").strip()
    if len(qq) < 2:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "q: τουλάχιστον 2 χαρακτήρες")
    vat = normalize_vat(qq)
    if vat.isdigit() and len(vat) == 9:
        filt: dict[str, Any] = {"vat": vat}
    else:
        rx = re.escape(qq[:60])
        filt = {"$or": [{"name": {"$regex": rx, "$options": "i"}},
                        {"aliases": {"$regex": rx, "$options": "i"}}]}
    n = max(1, min(int(limit or 10), 50))
    rows = await db["market_companies"].find(
        filt, {"_id": 0, "vat": 1, "name": 1, "n_contracts": 1,
               "total_eur": 1, "decayed_eur": 1, "cpv2_name": 1},
    ).sort("decayed_eur", -1).limit(n).to_list(n)
    return {"results": rows, "total": len(rows),
            "credits_left": ctx["credits"]}


@router.get("/api/v1/companies/{afm}")
async def api_company(
        afm: str,
        x_api_key: str | None = Header(None, alias="X-API-Key"),
) -> dict[str, Any]:
    """Πλήρες προφίλ εταιρείας — 1 credit."""
    from backend.core.market.public_docs import build_company_payload

    ctx, db = await _auth(x_api_key)
    out = await build_company_payload(db, afm)
    if not out:
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            "Δεν βρέθηκε εταιρεία με αυτό το ΑΦΜ")
    return {**out, "credits_left": ctx["credits"]}


@router.get("/api/v1/companies/{afm}/llm",
            response_class=PlainTextResponse)
async def api_company_llm(
        afm: str,
        x_api_key: str | None = Header(None, alias="X-API-Key"),
) -> Any:
    """LLM-ready markdown (~12KB, 1 κλήση) — 1 credit."""
    from backend.core.market.public_docs import build_llm_markdown

    _ctx, db = await _auth(x_api_key)
    md = await build_llm_markdown(db, afm)
    if not md:
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            "Δεν βρέθηκε εταιρεία με αυτό το ΑΦΜ")
    return PlainTextResponse(md, media_type="text/plain; charset=utf-8")


# ── MCP (Model Context Protocol — JSON-RPC 2.0) ──────────────────────────
def _rpc(rid: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def _rpc_err(rid: Any, code: int, msg: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": rid,
            "error": {"code": code, "message": msg}}


@router.post("/mcp")
async def mcp_endpoint(request: Request) -> Any:
    """MCP streamable-HTTP (tools: search_companies/get_company/llm)."""
    raw = request.headers.get("x-api-key")
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return JSONResponse(_rpc_err(None, -32700, "Parse error"), 400)
    method = str(body.get("method") or "")
    rid = body.get("id")

    if method == "initialize":
        params = body.get("params") or {}
        return _rpc(rid, {
            "protocolVersion": params.get("protocolVersion")
            or "2025-03-26",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "tendersense", "version": "1.0.0"},
        })
    if method in ("notifications/initialized", "notifications/cancelled"):
        return Response(status_code=202)
    if method == "ping":
        return _rpc(rid, {})

    try:
        ctx, db = await _auth(raw)
    except HTTPException as exc:
        return JSONResponse(_rpc_err(rid, -32000, str(exc.detail)),
                            exc.status_code)

    if method == "tools/list":
        return _rpc(rid, {"tools": _MCP_TOOLS})
    if method != "tools/call":
        return _rpc_err(rid, -32601, f"Method not found: {method}")

    params = body.get("params") or {}
    tool = str(params.get("name") or "")
    args = params.get("arguments") or {}

    def _text(t: str) -> dict[str, Any]:
        return {"content": [{"type": "text", "text": t}]}

    try:
        if tool == "search_companies":
            import json

            from backend.core.market_graph.companies import normalize_vat

            qq = str(args.get("query") or "").strip()
            vat = normalize_vat(qq)
            if vat.isdigit() and len(vat) == 9:
                filt: dict[str, Any] = {"vat": vat}
            elif len(qq) >= 2:
                rx = re.escape(qq[:60])
                filt = {"$or": [{"name": {"$regex": rx, "$options": "i"}},
                                {"aliases": {"$regex": rx, "$options": "i"}}]}
            else:
                return _rpc(rid, _text("Δώστε query (όνομα ή ΑΦΜ)."))
            rows = await db["market_companies"].find(
                filt, {"_id": 0, "vat": 1, "name": 1, "n_contracts": 1,
                       "total_eur": 1}).sort("decayed_eur", -1).limit(
                max(1, min(int(args.get("limit") or 10), 50))).to_list(50)
            return _rpc(rid, _text(json.dumps(rows, ensure_ascii=False, default=str)))
        if tool == "get_company":
            import json

            from backend.core.market.public_docs import (
                build_company_payload,
            )

            out = await build_company_payload(db, str(args.get("vat") or ""))
            return _rpc(rid, _text(
                json.dumps(out, ensure_ascii=False, default=str)
                if out else "Δεν βρέθηκε εταιρεία."))
        if tool == "get_company_llm":
            from backend.core.market.public_docs import build_llm_markdown

            md = await build_llm_markdown(db, str(args.get("vat") or ""))
            return _rpc(rid, _text(md or "Δεν βρέθηκε εταιρεία."))
        return _rpc_err(rid, -32602, f"Unknown tool: {tool}")
    except Exception as exc:  # noqa: BLE001
        logger.warning("mcp tool %s failed: %s", tool, exc)
        return _rpc_err(rid, -32603, str(exc)[:200])


# ── Discovery (host-aware: κάθε org subdomain δηλώνει το δικό του URL) ────
def _public_base(request: Request) -> str:
    """Δημόσιο base URL από το Host (πίσω από nginx/proxy)."""
    host = (request.headers.get("host") or "").split(",")[0].strip()
    proto = (request.headers.get("x-forwarded-proto")
             or request.url.scheme or "https").split(",")[0].strip()
    return f"{proto}://{host}" if host else "https://tendersense.gr"


@router.get("/.well-known/mcp/server-card.json")
async def mcp_server_card(request: Request) -> dict[str, Any]:
    """MCP server card — default για ΚΑΘΕ οργανισμό (host-aware)."""
    from backend.core.tenancy import resolve_org_by_host

    base = _public_base(request)
    org = await resolve_org_by_host(request.headers.get("host"))
    info: dict[str, Any] = {"name": "tendersense", "version": "1.0.0"}
    if org:
        info["organization"] = org.get("name") or ""
    return {
        "serverInfo": info,
        "transport": {"type": "http", "url": f"{base}/mcp"},
        "authentication": {"type": "apiKey", "header": "X-API-Key"},
        "tools": [{"name": t["name"], "description": t["description"]}
                  for t in _MCP_TOOLS],
        "representativeQueries": [
            "look up a Greek company by VAT",
            "who are the shareholders of a Greek company",
            "public contracts of a Greek company",
        ],
    }


@router.get("/.well-known/ai-catalog.json")
async def ai_catalog(request: Request) -> dict[str, Any]:
    """AI catalog — host-aware DID + URLs."""
    base = _public_base(request)
    host = base.split("://", 1)[-1]
    from backend.core.tenancy import resolve_org_by_host

    org = await resolve_org_by_host(request.headers.get("host"))
    display = (org or {}).get("name") or "TenderSense"
    return {
        "specVersion": "1.0",
        "host": {"displayName": display,
                 "identifier": f"did:web:{host}"},
        "entries": [
            {"identifier": f"urn:air:{host}:server:mcp",
             "displayName": f"{display} MCP server",
             "type": "application/mcp-server-card+json",
             "url": f"{base}/.well-known/mcp/server-card.json",
             "representativeQueries": [
                 "look up a Greek company by VAT",
                 "who are the shareholders of a Greek company",
                 "public contracts of a Greek company",
             ]},
            {"identifier": f"urn:air:{host}:api:rest",
             "displayName": f"{display} REST API",
             "type": "text/html",
             "url": f"{base}/api/v1/user",
             "representativeQueries": [
                 "Greek company intelligence API",
             ]},
        ],
    }
