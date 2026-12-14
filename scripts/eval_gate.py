"""Benchmark ποιότητας του AI gate — η ΑΠΟΔΕΙΞΗ ότι το matching γαμάει.

Δύο εντολές:
  python -m scripts.eval_gate build   # φτιάχνει storage/eval/eval_set.json
  python -m scripts.eval_gate run     # τρέχει το ΠΡΑΓΜΑΤΙΚΟ gate στο set

build:
  - Προϊόντα: αντιπροσωπευτικός κατάλογος 16 ειδών (ιατρικά, IT, καθαριότητα,
    catering, οχήματα, φάρμακα) με πραγματικούς CPV.
  - Tenders: ΠΡΑΓΜΑΤΙΚΕΣ ενεργές προκηρύξεις από το kimdis_notices.
  - Labels: CPV consensus (κοινό 8ψήφιο CPV → match, ασύνδετα 2ψήφια roots →
    no_match, αμφίσημα αποκλείονται). Αυτόματο σαν αρχική βάση — ο άνθρωπος
    μπορεί να διορθώσει τα labels στο JSON αργότερα.

run:
  - Καλεί evaluate_match_gate (thinking enabled — την παραγωγική ρύθμιση)
    με πραγματικό prompt και μετράει precision / recall / F1 / confusion /
    κόστος / χρόνο. Με --no-thinking τρέχει A/B με thinking disabled.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from loguru import logger

from backend.core.ai import match_gate
from backend.core.ai.match_gate import evaluate_match_gate
from backend.db.mongo import close_client, get_db
from backend.models.catalog import CatalogProduct
from backend.models.match import ScoreBreakdown
from backend.models.tender import Tender

EVAL_PATH = Path("storage/eval")
EVAL_FILE = EVAL_PATH / "eval_set.json"

PRODUCTS = [
    {
        "sku": "GLV-NIT-100", "name": "Γάντια εξέτασης νιτριλίου χωρίς πούδρα (100 τμχ)",
        "category": "Ιατρικά αναλώσιμα",
        "description": "Γάντια νιτριλίου μίας χρήσης, χωρίς πούδρα, EN 455, μεγέθη S–XL, συσκευασία 100 τεμαχίων, νοσοκομειακή χρήση.",
        "cpvs": ["33141420-9"],
    },
    {
        "sku": "SYR-INS-005", "name": "Σύριγγες ινσουλίνης 1ml U-100 με βελόνα",
        "category": "Ιατρικά αναλώσιμα",
        "description": "Σύριγγες ινσουλίνης μιας χρήσης 1 ml, κλίμακα U-100, με ενσωματωμένη βελόνα 29G, αποστειρωμένες.",
        "cpvs": ["33141320-9"],
    },
    {
        "sku": "LAB-REAG-01", "name": "Αντιδραστήρια αιματολογικού αναλυτή",
        "category": "Εργαστηριακά",
        "description": "Αντιδραστήρια για αιματολογικό αναλυτή (γενική αίματος), συμβατά με αναλυτές τύπου Sysmex, φιαλίδια 20L.",
        "cpvs": ["33696500-0"],
    },
    {
        "sku": "HOSP-BED-01", "name": "Νοσοκομειακή κλίνη ηλεκτρική 4 τμημάτων",
        "category": "Ιατρικός εξοπλισμός",
        "description": "Ηλεκτρική κλίνη 4 τμημάτων με τροχούς, χειριστήριο νοσηλεύτριας, ανοξείδωτα κιγκλιδώματα, IEC 60601.",
        "cpvs": ["33192120-9"],
    },
    {
        "sku": "MON-VIT-01", "name": "Monitor ζωτικών σημείων 5 παραμέτρων",
        "category": "Ιατρικός εξοπλισμός",
        "description": "Monitor ασθενούς 5 παραμέτρων (SpO2, NIBP, HR, TEMP, ECG) με έγχρωμη οθόνη 12\", δυνατότητα δικτύωσης.",
        "cpvs": ["33195110-7"],
    },
    {
        "sku": "PHAR-PARA-01", "name": "Παρακεταμόλη 500mg δισκία (blister)",
        "category": "Φάρμακα",
        "description": "Παρακεταμόλη 500 mg, δισκία σε blister, συσκευασία 20 δισκίων, ελληνική άδεια κυκλοφορίας.",
        "cpvs": ["33651100-1"],
    },
    {
        "sku": "SRV-DELL-01", "name": "Εξυπηρετητής rack 2U (server)",
        "category": "IT εξοπλισμός",
        "description": "Server 2U, 2x Xeon Silver, 128GB RAM, 4x 1.92TB SSD, διπλό PSU, iDRAC Enterprise, 5ετής εγγύηση.",
        "cpvs": ["48822000-6"],
    },
    {
        "sku": "NET-SW-24", "name": "Μεταγωγέας δικτύου 24 θυρών Gigabit",
        "category": "IT εξοπλισμός",
        "description": "Managed switch 24x 1GbE + 4x SFP+, Layer 2/3, PoE+ 370W, τοποθέτηση rack.",
        "cpvs": ["32420000-3"],
    },
    {
        "sku": "SW-LIC-WIN", "name": "Άδειες Microsoft Windows Server",
        "category": "Λογισμικό",
        "description": "Άδειες Windows Server Datacenter 16-core + CALs, ετήσια συντήρηση/updates.",
        "cpvs": ["48211000-0"],
    },
    {
        "sku": "CLN-DET-05", "name": "Απορρυπαντικά επαγγελματικής καθαριότητας",
        "category": "Καθαριότητα",
        "description": "Υγρά απορρυπαντικά δαπέδων, απολυμαντικά επιφανειών, 5L δοχεία, βιοδιασπώμενα.",
        "cpvs": ["39830000-9"],
    },
    {
        "sku": "CLN-SRV-01", "name": "Υπηρεσίες καθαριότητας κτιρίων",
        "category": "Υπηρεσίες",
        "description": "Παροχή υπηρεσιών καθαριότητας δημόσιων κτιρίων με προσωπικό και εξοπλισμό.",
        "cpvs": ["90911200-8"],
    },
    {
        "sku": "SEC-GRD-01", "name": "Υπηρεσίες φύλαξης κτιρίων",
        "category": "Υπηρεσίες",
        "description": "Φύλαξη εγκαταστάσεων με προσωπικό security 24/7, βάρδιες, συμβάσεις ετήσιες.",
        "cpvs": ["79710000-4"],
    },
    {
        "sku": "CAT-FOOD-01", "name": "Υπηρεσίες σίτισης / catering",
        "category": "Υπηρεσίες",
        "description": "Παροχή γευμάτων (catering) σε νοσοκομεία/σχολεία, ημερήσιο μενού, HACCP.",
        "cpvs": ["55520000-1"],
    },
    {
        "sku": "VEH-VAN-01", "name": "Επαγγελματικά οχήματα (van)",
        "category": "Οχήματα",
        "description": "Ελαφρά επαγγελματικά οχήματα diesel, ωφέλιμο φορτίο 1.2t, 4ετής εγγύηση.",
        "cpvs": ["34136000-9"],
    },
    {
        "sku": "ELEC-CAB-01", "name": "Καλώδια χαμηλής τάσης",
        "category": "Ηλεκτρολογικά",
        "description": "Καλώδια χαλκού NYY/J1VV-R, διατομές 3x1.5 – 4x35mm², 300/500V, CE.",
        "cpvs": ["31321300-4"],
    },
    {
        "sku": "HVAC-AC-01", "name": "Κλιματιστικά μονάδες split",
        "category": "Κλιματισμός",
        "description": "Κλιματιστικά inverter 9.000–24.000 BTU, ψύξη/θέρμανση, A+++.",
        "cpvs": ["42512510-6"],
    },
]


def _roots(cpvs: list[str]) -> set[str]:
    return {c[:2] for c in cpvs}


async def build(n_pairs: int = 60) -> int:
    db = get_db()
    notices = await db.kimdis_notices.find(
        {"cancelled": False, "is_amendment": False, "objects.0": {"$exists": True}},
        {"adam": 1, "title": 1, "organization_name": 1,
         "final_submission_date": 1, "total_cost_without_vat": 1,
         "objects": 1, "digital_platform": 1},
    ).limit(1500).to_list(None)
    random.shuffle(notices)

    matches: list[dict] = []
    no_matches: list[dict] = []
    for n in notices:
        tcpvs = {c for o in n.get("objects") or [] for c in o.get("cpvs") or []}
        if not tcpvs:
            continue
        troots = _roots(tcpvs)
        for p in PRODUCTS:
            pcpvs = set(p["cpvs"])
            shared = tcpvs & pcpvs
            if shared:
                matches.append({"product_sku": p["sku"], "notice_adam": n["adam"], "label": "match"})
            elif troots.isdisjoint(_roots(pcpvs)):
                no_matches.append({"product_sku": p["sku"], "notice_adam": n["adam"], "label": "no_match"})
    random.shuffle(matches)
    random.shuffle(no_matches)
    per = n_pairs // 2
    pairs = (matches[:per] + no_matches[:per])
    random.shuffle(pairs)

    # Φόρτωση των notices που χρησιμοποιήθηκαν
    adams = {p["notice_adam"] for p in pairs}
    notice_docs = {d["adam"]: d for d in await db.kimdis_notices.find(
        {"adam": {"$in": list(adams)}}).to_list(None)}

    eval_set = {
        "built_at": datetime.now(UTC).isoformat(),
        "products": PRODUCTS,
        "pairs": [
            {
                "id": i,
                "product_sku": pr["product_sku"],
                "label": pr["label"],
                "label_source": "cpv_consensus",
                "tender": {
                    "adam": pr["notice_adam"],
                    "title": notice_docs[pr["notice_adam"]].get("title"),
                    "authority": notice_docs[pr["notice_adam"]].get("organization_name"),
                    "deadline": str(notice_docs[pr["notice_adam"]].get("final_submission_date")),
                    "value": notice_docs[pr["notice_adam"]].get("total_cost_without_vat"),
                    "platform": (notice_docs[pr["notice_adam"]].get("digital_platform") or {}).get("value"),
                    "objects": [
                        {
                            "description": o.get("short_description"),
                            "cpvs": o.get("cpvs"),
                            "cpv_labels": [
                                (o.get("cpv_descriptions") or {}).get(c, "") for c in o.get("cpvs") or []
                            ],
                        }
                        for o in notice_docs[pr["notice_adam"]].get("objects") or []
                    ],
                },
            }
            for i, pr in enumerate(pairs)
        ],
    }
    EVAL_PATH.mkdir(parents=True, exist_ok=True)
    EVAL_FILE.write_text(json.dumps(eval_set, ensure_ascii=False, indent=1), encoding="utf-8")
    await close_client()
    print(f"eval set: {len(eval_set['pairs'])} ζεύγη → {EVAL_FILE}")
    return 0


def _make_product(p: dict) -> CatalogProduct:
    from bson import ObjectId

    return CatalogProduct(
        user_id=ObjectId("000000000000000000000000"),
        sku=p["sku"],
        name=p["name"],
        category=p.get("category"),
        description=p.get("description", ""),
        ai_generated_cpv=p.get("cpvs", []),
    )


def _make_tender(t: dict) -> Tender:
    items = []
    desc_parts = []
    for o in t.get("objects") or []:
        desc = o.get("description") or ""
        desc_parts.append(desc)
        cpvs = o.get("cpvs") or []
        labels = o.get("cpv_labels") or []
        labeled = []
        for i, c in enumerate(cpvs):
            lab = labels[i] if i < len(labels) else ""
            labeled.append(f"{c} — {lab}" if lab else c)
        if labeled:
            desc_parts.append("CPV: " + ", ".join(labeled))
    return Tender(
        source="kimdis",
        source_id=t["adam"],
        authority_name=t.get("authority") or "Άγνωστος φορέας",
        title=t.get("title") or "",
        description=" ".join(desc_parts),
        cpv_codes=[c for o in t.get("objects") or [] for c in o.get("cpvs") or []],
        items=items,
        estimated_value_eur=t.get("value"),
        deadline=None,
        status="active",
    )


def _breakdown(t: dict, p: dict) -> ScoreBreakdown:
    tcpvs = {c for o in t.get("objects") or [] for c in o.get("cpvs") or []}
    pcpvs = set(p.get("cpvs", []))
    shared = sorted(tcpvs & pcpvs)
    cpv_score = 1.0 if shared else 0.0
    return ScoreBreakdown(
        cpv=cpv_score,
        matched_cpv_codes=shared,
        semantic=0.6,
        embed=0.6,
        rerank=0.6,
        keyword=cpv_score,
        ai_confidence=0.5,
    )


async def run(*, no_thinking: bool = False) -> int:
    if not EVAL_FILE.exists():
        print("Δεν υπάρχει eval set — τρέξε πρώτα: python -m scripts.eval_gate build")
        return 1
    if no_thinking:
        match_gate.THINKING_ENABLED = {"thinking": {"type": "disabled"}}
        print("A/B: thinking DISABLED")
    else:
        print("A/B: thinking ENABLED (παραγωγική ρύθμιση)")

    eval_set = json.loads(EVAL_FILE.read_text(encoding="utf-8"))
    products = {p["sku"]: p for p in eval_set["products"]}

    tp = fn = fp = tn = 0
    total_cost = 0.0
    total_time = 0.0
    started = time.perf_counter()
    errors = 0
    for i, pair in enumerate(eval_set["pairs"], 1):
        product = _make_product(products[pair["product_sku"]])
        tender = _make_tender(pair["tender"])
        breakdown = _breakdown(pair["tender"], products[pair["product_sku"]])
        try:
            result = await evaluate_match_gate(
                product=product, tender=tender, breakdown=breakdown,
            )
            predicted_positive = result.decision != "incompatible"
            label = pair["label"] == "match"
            if label and predicted_positive:
                tp += 1
            elif label and not predicted_positive:
                fn += 1
            elif not label and predicted_positive:
                fp += 1
            else:
                tn += 1
            total_cost += result.cost_eur
            total_time += result.duration_ms / 1000
            print(
                f"  [{i}/{len(eval_set['pairs'])}] {pair['product_sku']} x {pair['tender']['adam']} "
                f"label={pair['label']:>8} → {result.decision:>20} {result.confidence:.2f} "
                f"({'✓' if label == predicted_positive else '✗ MISMATCH'})"
            )
        except Exception as exc:  # noqa: BLE001
            errors += 1
            print(f"  [{i}/{len(eval_set['pairs'])}] ERROR {pair['product_sku']}: {type(exc).__name__}: {str(exc)[:120]}")

    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
    print("\n=== GATE BENCHMARK ===")
    print(f"pairs={len(eval_set['pairs'])} errors={errors}")
    print(f"confusion: TP={tp} FN={fn} FP={fp} TN={tn}")
    print(f"precision={precision:.3f}  recall={recall:.3f}  F1={f1:.3f}")
    print(f"κόστος=€{total_cost:.4f}  χρόνος={total_time:.0f}s (wall {time.perf_counter()-started:.0f}s)")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("build")
    pr = sub.add_parser("run")
    pr.add_argument("--no-thinking", action="store_true")
    args = parser.parse_args()
    if args.cmd == "build":
        return asyncio.run(build())
    return asyncio.run(run(no_thinking=args.no_thinking))


if __name__ == "__main__":
    sys.exit(main())
