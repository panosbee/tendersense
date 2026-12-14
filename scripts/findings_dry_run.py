"""Read-only findings dry run against a Mongo database.

Usage:
    PROD_MONGO_URI=... python scripts/findings_dry_run.py --afm 094149709
    python scripts/findings_dry_run.py --uri ... --afm 094149709 094029552

This script only calls the deterministic collect/build functions. It never
writes intel_findings and never calls the LLM.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

from motor.motor_asyncio import AsyncIOMotorClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bson import ObjectId  # noqa: E402

from backend.core.investsense.findings.engines.cash_stress import (  # noqa: E402
    build_cash_stress_finding,
    collect_cash_stress_inputs,
)
from backend.core.investsense.findings.engines.conflict_of_interest import (  # noqa: E402
    build_conflict_finding,
    collect_conflict_inputs,
)
from backend.core.investsense.findings.engines.pre_tender import (  # noqa: E402
    build_pre_tender_from_candidates,
    collect_pre_tender_inputs,
)


def _summary(finding: dict | None, *, kind: str, afm: str) -> dict:
    if not finding:
        return {"afm": afm, "type": kind, "status": "no_finding"}
    return {
        "afm": afm,
        "type": kind,
        "status": "finding",
        "severity": finding.get("severity"),
        "title": finding.get("title"),
        "summary": finding.get("summary"),
        "materiality": finding.get("materiality"),
        "confidence": (finding.get("confidence") or {}).get("score"),
        "evidence_n": len(finding.get("evidence") or []),
        "actions": [
            a.get("action") for a in (finding.get("actions") or [])[:2]
        ],
    }


async def _run(db, afm: str, types: set[str], org: ObjectId) -> list[dict]:
    out: list[dict] = []
    if "cash_stress" in types:
        data = await collect_cash_stress_inputs(db, afm)
        finding = None
        if data:
            finding = build_cash_stress_finding(
                org_id=org,
                vat=data["vat"],
                company=data["company"],
                edges=data["edges"],
                financial=data["financial"],
                profile=data["profile"],
                incidents=data["incidents"],
            )
        out.append(_summary(finding, kind="cash_stress", afm=afm))
    if "conflict_of_interest" in types:
        data = await collect_conflict_inputs(db, afm)
        finding = None
        if data:
            finding = build_conflict_finding(
                org_id=org,
                vat=data["vat"],
                company=data["company"],
                related=data["related"],
                related_by_vat=data["related_by_vat"],
                edges=data["edges"],
                authorities=data["authorities"],
            )
        out.append(_summary(finding, kind="conflict_of_interest", afm=afm))
    if "pre_tender" in types:
        data = await collect_pre_tender_inputs(db, afm)
        finding = None
        if data:
            finding = build_pre_tender_from_candidates(
                org_id=org,
                vat=data["vat"],
                company=data["company"],
                candidates=data.get("candidates") or [],
            )
        out.append(_summary(finding, kind="pre_tender", afm=afm))
    return out


async def main_async(args: argparse.Namespace) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")
    uri = args.uri or os.environ.get("PROD_MONGO_URI", "")
    if not uri:
        print("missing --uri or PROD_MONGO_URI", file=sys.stderr)
        return 2
    client = AsyncIOMotorClient(uri, serverSelectionTimeoutMS=8000)
    try:
        db = client[args.db]
        org = ObjectId()
        rows: list[dict] = []
        for afm in args.afm:
            rows.extend(await _run(db, afm, set(args.types), org))
        print(json.dumps(rows, ensure_ascii=False, indent=2, default=str))
        found = sum(1 for r in rows if r["status"] == "finding")
        print(f"\nfindings={found} checked={len(rows)}", file=sys.stderr)
        return 0
    finally:
        client.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--uri", default="")
    parser.add_argument("--db", default="tendersense")
    parser.add_argument("--afm", nargs="+", required=True)
    parser.add_argument(
        "--types", nargs="+",
        default=["cash_stress", "conflict_of_interest", "pre_tender"],
        choices=["cash_stress", "conflict_of_interest", "pre_tender"],
    )
    return asyncio.run(main_async(parser.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
