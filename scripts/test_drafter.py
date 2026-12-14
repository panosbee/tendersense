import asyncio
from backend.db.mongo import close_client, get_db
from backend.core.agents.service import get_or_create_proposal_draft


async def main():
    try:
        db = get_db()
        t = await db.tenders.find_one({"source_id": "Λ2ΩΧ4690Β3-ΜΕ8"})
        if not t:
            print("NO TENDER FOUND")
            return
        print(f"Tender id: {t['_id']}")
        result = await get_or_create_proposal_draft(t["_id"], user_id=None, force=False)
        print("--- DRAFT REPORT ---")
        print("status:", result.get("status"))
        print("cached:", result.get("cached"))
        print("duration_seconds:", result.get("duration_seconds"))
        usage = result.get("usage") or {}
        print("cost_eur:", usage.get("cost_eur"))
        print("tokens:", usage.get("input_tokens"), "/", usage.get("output_tokens"))
        p = result.get("payload") or {}
        print()
        print("summary_gr:", p.get("summary_gr"))
        print("should_participate:", p.get("should_participate"), "| confidence:", p.get("confidence"))
        print("decision_rationale:", p.get("decision_rationale"))
        print("suggested_total_price_eur:", p.get("suggested_total_price_eur"))
        print("suggested_discount_pct:", p.get("suggested_discount_pct"))
        print("pricing_strategy:", p.get("pricing_strategy"))
        print("estimated_prep_hours:", p.get("estimated_prep_hours"))
        print()
        sections = p.get("sections", [])
        print(f"sections ({len(sections)}):")
        for s in sections:
            print(f"  - {s['key']}: {s['title']} ({len(s['body_md'])} chars)")
        gaps = p.get("gaps", [])
        print(f"gaps ({len(gaps)}):")
        for g in gaps[:5]:
            print(f"  - [{g['severity']}] {g['description'][:120]}")
        checklist = p.get("checklist", [])
        print(f"checklist ({len(checklist)}):")
        for c in checklist[:8]:
            print(f"  - {c['label']} (req={c['required']}, have={c.get('have_it')})")
        # Δείξε ένα πραγματικό body sample
        if sections:
            print()
            print("=== SAMPLE BODY (cover_letter ή πρώτο section) ===")
            chosen = next((s for s in sections if s["key"] == "cover_letter"), sections[0])
            print(chosen["body_md"][:1500])
    finally:
        await close_client()


asyncio.run(main())
