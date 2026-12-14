"""Live system manifest for Kalchas — pages, tools, features, routes, changelog.

This is deliberately read-only and generated from the running application and
the repository. It gives Kalchas a stable answer to «τι υπάρχει στο σύστημα;»
without baking a second hand-maintained catalogue into the prompt.

Changelog sources, in order:
1. `docs/SYSTEM_CHANGELOG.json` (curated release notes shipped with the app).
2. Local git history, when the repo is available.
3. A small fallback list so the endpoint never returns an empty changelog.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
CHANGELOG_PATH = ROOT / "docs" / "SYSTEM_CHANGELOG.json"
BUILD = "2026.10.29"
_CACHE_TTL = 300
_changelog_cache: tuple[float, list[dict[str, Any]]] = (0.0, [])

PAGES: list[dict[str, Any]] = [
    {"path": "/today", "label": "Σήμερα",
     "what": "Supplier briefing: urgent deadlines, matches, intel, reports."},
    {"path": "/morning", "label": "Morning",
     "what": "Advisor/Enterprise+ cross-module briefing."},
    {"path": "/cases", "label": "Cases & CPV Reports",
     "what": "Unified cases, CPV categories, 3 Word reports."},
    {"path": "/darkroom?tab=intel", "label": "Intel Room",
     "what": "Findings, link hypotheses, Intel Watch profiles/hits."},
    {"path": "/investsense", "label": "InvestSense",
     "what": "Company 360, risk, financials, portfolio."},
    {"path": "/chat", "label": "Κάλχας Chat",
     "what": "Full-page graph-backed assistant."},
    {"path": "/company-bi", "label": "Company BI",
     "what": "Funnel, win rate, pipeline and evidence-locked BI."},
    {"path": "/opportunities", "label": "Opportunities",
     "what": "Legacy pipeline view (kept during Cases migration)."},
    {"path": "/matches", "label": "Matches",
     "what": "Catalog-product matches and AI gate evidence."},
    {"path": "/tenders", "label": "Διαγωνισμοί",
     "what": "All tenders list and export."},
    {"path": "/radar", "label": "Radar",
     "what": "Pre-tender signals, TED, twins and future opportunities."},
    {"path": "/graph", "label": "Unified Graph",
     "what": ("Additive cross-graph evidence: quality, entity neighbors, "
              "paths, Group Brief, Research Preview and model status.")},
    {"path": "/capabilities", "label": "Capabilities",
     "what": "Enterprise+ services, certifications, references and partners."},
]

FALLBACK_CHANGES: list[dict[str, Any]] = [
    {"at": "2026-10-29",
     "change": ("Unified cross-graph layer: 1.271.176 edges, entity/path/quality "
                "APIs and /graph Unified panel."),
     "paths": ["/graph"]},
    {"at": "2026-10-29",
     "change": ("Group Brief with public-contract period/scope, concentration "
                "risk, Matches Graph evidence modal and first-25 Opportunities evidence."),
     "paths": ["/graph", "/matches", "/opportunities"]},
    {"at": "2026-10-29",
     "change": ("Research Preview rank-only for Space/Ideal; model "
                "validated_experimental with production_ready=false."),
     "paths": ["/graph"]},
    {"at": "2026-10-29",
     "change": "Kalchas unified_graph tool for live graph quality, entity, path, brief, model, outcomes and preview.",
     "paths": ["/chat", "/graph"]},
    {"at": "2026-10-26",
     "change": "Cases & CPV Reports live: /cases, org-scoped CPV categories.",
     "paths": ["/cases"]},
    {"at": "2026-10-26",
     "change": ("Three Word reports per category: tenders, deliberations, "
                "Greek TED — via /api/reports/profiles/{id}/docx?kind=..."),
     "paths": ["/cases"]},
    {"at": "2026-10-26",
     "change": "Persistent graph-backed Kalchas panel on all app pages.",
     "paths": ["/today", "/morning", "/cases"]},
]


def page_manifest() -> list[dict[str, Any]]:
    return [dict(page) for page in PAGES]


def tool_manifest() -> list[dict[str, Any]]:
    """Generated from TOOL_SPECS so new tools are visible automatically."""
    try:
        from backend.core.agent.tools import TOOL_SPECS

        out: list[dict[str, Any]] = []
        for spec in TOOL_SPECS:
            fn = (spec or {}).get("function") or {}
            name = fn.get("name")
            if not name:
                continue
            out.append({
                "name": name,
                "description": (fn.get("description") or "")[:240],
                "parameters": sorted(((fn.get("parameters") or {}).get("properties") or {}).keys()),
            })
        return out
    except Exception:  # noqa: BLE001
        return []


def feature_manifest() -> list[dict[str, Any]]:
    """Generated from the billing plan registry, not a duplicate list."""
    try:
        from backend.core.billing.plans import FEATURE_KEYS, PLANS

        out = []
        for key in FEATURE_KEYS:
            plans = [
                name for name, plan in PLANS.items()
                if key in (plan.get("features") or set())
            ]
            out.append({"key": key, "plans": plans})
        return out
    except Exception:  # noqa: BLE001
        return []


def _app() -> Any:
    main = sys.modules.get("backend.main")
    return getattr(main, "app", None) if main else None


def _walk_routes(routes: Any, seen: set[int] | None = None) -> Any:
    """FastAPI wraps included routers; walk both direct and included routes."""
    seen = seen if seen is not None else set()
    for route in routes or []:
        if id(route) in seen:
            continue
        seen.add(id(route))
        if getattr(route, "path", None):
            yield route
        for attr in ("original_router", "router"):
            inner = getattr(route, attr, None)
            if inner is not None and getattr(inner, "routes", None):
                yield from _walk_routes(inner.routes, seen)


def api_manifest() -> dict[str, Any]:
    """Generated from the live FastAPI route table (no hand-maintained list)."""
    app = _app()
    if app is None:
        return {"available": False, "count": 0, "groups": [], "routes": []}
    routes: list[dict[str, Any]] = []
    groups: dict[str, int] = {}
    for route in _walk_routes(getattr(app, "routes", [])):
        path = getattr(route, "path", "") or ""
        if not path.startswith("/api"):
            continue
        if path in {"/api/openapi.json", "/api/docs", "/api/redoc"}:
            continue
        methods = sorted(
            m for m in (getattr(route, "methods", set()) or set())
            if m not in {"HEAD", "OPTIONS"}
        )
        if not methods:
            continue
        parts = path.strip("/").split("/")
        prefix = "/" + "/".join(parts[:2]) if len(parts) > 1 else "/" + parts[0]
        groups[prefix] = groups.get(prefix, 0) + 1
        routes.append({"path": path, "methods": methods})
    return {
        "available": True,
        "count": len(routes),
        "groups": [
            {"prefix": k, "routes": v}
            for k, v in sorted(groups.items(), key=lambda item: (-item[1], item[0]))
        ],
        "routes": routes,
    }


def _normalise_entry(raw: dict[str, Any], source: str) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    change = str(raw.get("change") or raw.get("title") or "").strip()
    if not change:
        return None
    paths = raw.get("paths")
    if not isinstance(paths, list):
        paths = []
    return {
        "at": str(raw.get("at") or raw.get("date") or "")[:10],
        "change": change[:240],
        "paths": [str(p) for p in paths][:6],
        "source": raw.get("source") or source,
    }


def _json_entries() -> list[dict[str, Any]]:
    try:
        data = json.loads(CHANGELOG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return []
    if not isinstance(data, list):
        return []
    return [
        entry for entry in (_normalise_entry(row, "changelog") for row in data)
        if entry
    ]


def _git_entries(days: int = 30) -> list[dict[str, Any]]:
    if not (ROOT / ".git").exists():
        return []
    try:
        proc = subprocess.run(
            ["git", "-C", str(ROOT), "log", "--no-merges",
             f"--since={days} days ago", "--date=short",
             "--pretty=format:%ad|%h|%s"],
            capture_output=True, text=True, encoding="utf-8", timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0:
        return []
    out = []
    for line in (proc.stdout or "").splitlines():
        parts = line.split("|", 2)
        if len(parts) != 3:
            continue
        at, _sha, subject = parts
        if subject.startswith(("memory:", "docs:")):
            continue
        entry = _normalise_entry(
            {"at": at, "change": subject, "paths": [], "source": "git"},
            "git",
        )
        if entry:
            out.append(entry)
    return out


def recent_changes(limit: int = 8, days: int = 30, *, refresh: bool = False) -> list[dict[str, Any]]:
    """Merged curated + git changelog, newest first."""
    global _changelog_cache
    now = time.monotonic()
    cached_at, cached = _changelog_cache
    if not refresh and cached and now - cached_at < _CACHE_TTL:
        return [dict(row) for row in cached[:limit]]
    entries: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in _json_entries() + _git_entries(days):
        key = entry["change"].casefold()
        if key in seen:
            continue
        seen.add(key)
        entries.append(entry)
    if not entries:
        entries = [dict(row, source="fallback") for row in FALLBACK_CHANGES]
    entries.sort(key=lambda row: row.get("at") or "", reverse=True)
    _changelog_cache = (now, entries)
    return [dict(row) for row in entries[:limit]]


def _version() -> str:
    app = _app()
    return str(getattr(app, "version", "0.3.0")) if app is not None else "0.3.0"


def summary_manifest() -> dict[str, Any]:
    pages = page_manifest()
    tools = tool_manifest()
    features = feature_manifest()
    api = api_manifest()
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "build": BUILD,
        "version": _version(),
        "counts": {
            "pages": len(pages),
            "tools": len(tools),
            "features": len(features),
            "api_routes": api.get("count") or 0,
        },
        "pages": pages,
        "api_groups": (api.get("groups") or [])[:24],
        "changelog": recent_changes(limit=6),
        "note": ("Generated live from the app registry, billing plans, tool "
                 "specs and FastAPI routes. Not a second memory."),
    }


def system_manifest(section: str = "summary") -> dict[str, Any]:
    """Return a manifest section. Safe for chat tools and the API."""
    section = (section or "summary").lower()
    if section == "full":
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "build": BUILD,
            "version": _version(),
            "pages": page_manifest(),
            "tools": tool_manifest(),
            "features": feature_manifest(),
            "api": api_manifest(),
            "changelog": recent_changes(limit=12),
        }
    if section == "pages":
        return {"generated_at": datetime.now(timezone.utc).isoformat(), "pages": page_manifest()}
    if section == "tools":
        return {"generated_at": datetime.now(timezone.utc).isoformat(), "tools": tool_manifest()}
    if section == "features":
        return {"generated_at": datetime.now(timezone.utc).isoformat(), "features": feature_manifest()}
    if section == "api":
        return {"generated_at": datetime.now(timezone.utc).isoformat(), "api": api_manifest()}
    if section == "changelog":
        return {"generated_at": datetime.now(timezone.utc).isoformat(), "changelog": recent_changes(limit=12)}
    return summary_manifest()


__all__ = [
    "BUILD", "CHANGELOG_PATH", "PAGES", "api_manifest", "feature_manifest",
    "page_manifest", "recent_changes", "summary_manifest", "system_manifest",
    "tool_manifest",
]
