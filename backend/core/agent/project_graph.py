"""Γ1 — Γράφος Έργου: ντετερμινιστικές συνδέσεις (Επίπεδο 1, confidence 1.0).

Ο resolver χτίζει την οντότητα `project` από τον πίνακα `document_identifiers`
(Γ0). Αλγόριθμος: union-find πάνω σε documents — δύο έγγραφα συνδέονται αν
μοιράζονται κωδικό ΟΠΣ/MIS ή ΣΑ/ΣΑΕ (απόλυτοι) ή αν ≥2 έγγραφα μοιράζονται
το ίδιο ΑΔΑ/ΑΔΑΜ/αριθμό διακήρυξης (σταυροειδείς αναφορές).

Κάθε document συνεισφέρει το στάδιό του (πηγή-εξαρτώμενο) και την
ημερομηνία — το project κρατάει stage_history. Αναδρομικό: όταν αργότερα
ένα νέο έγγραφο φέρει ήδη γνωστό κωδικό, ο γράφος κλείνει προς τα πίσω.

Καθόλου LLM εδώ. Ντετερμινιστικό, επαληθεύσιμο, δωρεάν.
"""
from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from loguru import logger

from backend.core.crawler.identifiers import COLLECTION as IDENT_COLLECTION
from backend.db.mongo import get_db

COLLECTION = "projects"

# Παγίδα υπερ-συγχώνευσης (§7): προσκλήσεις-κατάλογοι (ΠΠΑ/ΕΣΠΑ) αναφέρουν
# ΛΙΣΤΕΣ δεκάδων ΟΠΣ. Ένα έγγραφο με πολλούς κωδικούς ΔΕΝ δημιουργεί ακμές —
# οι κωδικοί του καταγράφονται ως mentions, όχι συνδέσεις. Όριο ανά τύπο.
MAX_ABS_CODES_PER_DOC = 5
MAX_REF_CODES_PER_DOC = 8

STAGE_RANK = [
    "funding_call", "included", "technical_sheet", "feasibility",
    "commitment", "programmatic", "budget_revision", "consultation",
    "tendered", "awarded", "contract", "payments",
]


def _rank(stage: str) -> int:
    try:
        return STAGE_RANK.index(stage)
    except ValueError:
        return len(STAGE_RANK)


def _stage_for_source(source: str, doc: dict[str, Any]) -> str | None:
    if source == "funding_calls":
        call_type = (doc.get("call_type") or "").lower()
        if "πρόσκληση" in call_type:
            return "funding_call"
        if "ένταξη" in call_type:
            return "included"
        if "τεχνικό" in call_type:
            return "technical_sheet"
        return "included"
    if source == "pre_tender_signals":
        signal = (doc.get("signal_type") or "").lower()
        if "σκοπιμότητα" in signal:
            return "feasibility"
        if "ανάληψη" in signal:
            return "commitment"
        if "προγραμματική" in signal:
            return "programmatic"
        if "τροποποίηση" in signal:
            return "budget_revision"
        return None
    if source == "tenders":
        return "tendered"
    if source == "kimdis_contracts":
        return "tendered"
    if source == "deliberations":
        return "consultation"
    if source == "awards":
        return "awarded"
    return None


def _date_for_source(doc: dict[str, Any]) -> datetime | None:
    for key in ("issue_date", "published_at", "pub_date", "created_at",
                "contract_signed_date"):
        v = doc.get(key)
        if isinstance(v, datetime):
            return v
        if isinstance(v, str):
            try:
                return datetime.fromisoformat(v.replace("Z", "+00:00"))
            except ValueError:
                continue
    return None


class _UnionFind:
    def __init__(self) -> None:
        self.parent: dict[str, str] = {}

    def find(self, x: str) -> str:
        self.parent.setdefault(x, x)
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


async def build_projects_from_identifiers() -> dict[str, Any]:
    """Χτίσε/ανανέωσε projects από τον document_identifiers. Idempotent."""
    db = get_db()
    now = datetime.now(timezone.utc)

    identifiers = await db[IDENT_COLLECTION].find({}).to_list(500_000)
    if not identifiers:
        return {"projects": 0, "documents": 0, "identifiers": 0}

    # doc meta cache: source+source_id → (title, authority, date, stage)
    doc_ids: set[tuple[str, str]] = set()
    for i in identifiers:
        doc_ids.add((i.get("source"), i.get("source_id")))
    doc_meta: dict[tuple[str, str], dict[str, Any]] = {}
    try:
        from backend.core.bi.entity_normalize import canonical_authority
    except Exception:  # noqa: BLE001
        canonical_authority = None  # type: ignore[assignment]

    def _canon_auth(v: Any) -> str:
        raw = str(v or "").strip()
        if not raw or canonical_authority is None:
            return raw
        return canonical_authority(raw) or raw

    # 🏢 v5: αν το doc δεν έχει πεδίο authority → το NER (market_entities!)
    _GENERIC_ORGS = {"κυβερνηση", "επιτελικο κρατος", "κρατος", "ελληνικη δημοκρατια",
                     "δημοσιο", "υπουργειο"}

    async def _entity_authority(source: str, sid: str) -> str:
        best = ""
        best_score = 0.0
        # ΤΟ doc_id = ObjectId (write: doc["_id"] χωρίς str()!) — δοκίμασε όλες
        # τις μορφές (ObjectId, string, ΑΔΑ/source_id!)
        ors: list[dict] = [{"source_id": str(sid)}, {"doc_id": str(sid)}]
        try:
            from bson import ObjectId

            ors.append({"doc_id": ObjectId(sid)})
        except Exception:  # noqa: BLE001 — αν δεν είναι ObjectId
            pass
        async for e in db["market_entities"].find(
                {"entity_type": "organization", "$or": ors},
                {"canonical_name": 1, "text": 1, "score": 1}).limit(20):
            name = str(e.get("canonical_name") or e.get("text") or "").strip()
            if not name:
                continue
            from backend.core.semantic.rules import normalize_entity
            if normalize_entity(name) in _GENERIC_ORGS:
                continue  # generic — όχι φορέας!
            score = float(e.get("score") or 0)
            if score > best_score:
                best, best_score = name, score
        return best if best_score >= 0.55 else ""

    for source, sid in doc_ids:
        d = await db[source].find_one({"_id": _oid_or_str(sid)}, {})
        if not d:
            continue
        title = d.get("subject") or d.get("title") or ""
        auth = _canon_auth(
            d.get("organization") or d.get("authority_name")
            or d.get("organization_name") or d.get("authority") or "")
        if not auth and sid and source in {"funding_calls", "pre_tender_signals"}:
            try:
                auth = _canon_auth(await _entity_authority(source, str(sid)))
            except Exception:  # noqa: BLE001
                auth = ""
        doc_meta[(source, sid)] = {
            "title": title[:300],
            "authority": auth,
            "date": _date_for_source(d),
            "stage": _stage_for_source(source, d),
            "awarded_at": d.get("awarded_at") if isinstance(
                d.get("awarded_at"), datetime) else None,
            "url": d.get("url") or "",
        }

    # group identifiers by (type, value) → list of (source, source_id)
    groups: dict[tuple[str, str], list[tuple[str, str]]] = defaultdict(list)
    for i in identifiers:
        key = (i.get("identifier_type"), i.get("value"))
        if i.get("source") and i.get("source_id"):
            groups[key].append((i["source"], i["source_id"]))

    # Έγγραφα-κατάλογοι: πάρα πολλοί κωδικοί = λίστα έργων, ΟΧΙ πράξη ενός έργου.
    # Δεν δημιουργούν ακμές — μόνο mentions.
    abs_count: dict[tuple[str, str], int] = defaultdict(int)
    for i in identifiers:
        if i.get("identifier_type") in {"ops", "sae"} and i.get("source") and i.get("source_id"):
            abs_count[(i["source"], i["source_id"])] += 1
    catalogue_docs = {k for k, n in abs_count.items() if n > MAX_ABS_CODES_PER_DOC}

    # «ΓΕΦΥΡΕΣ» (v2 fix!): ένας identifier που εμφανίζεται σε ΠΟΛΛΑ docs =
    # ΑΝΑΦΟΡΑ (mention!), όχι ταυτότητα έργου. Π.χ. «τροποποίηση της απόφασης
    # ΨΡΤΟ...» → το ΨΡΤΟ (228 docs!) κόλλαγε 167 φορείς σε ένα «τέρας».
    # → ΔΕΝ ενώνει! (Τα υγιή: 1 κωδικός = 1-3 docs.)
    GENERIC_MENTION_DOCS = 4
    generic_ids = {k for k, v in groups.items()
                   if len(set(v)) > GENERIC_MENTION_DOCS}
    if generic_ids:
        logger.info("project graph: {} generic bridge identifiers skipped "
                    "(mentions, not identities!)", len(generic_ids))

    uf = _UnionFind()
    # adam absolute: κάθε σύμβαση/διακήρυξη (>=100k€ για contracts) που
    # δεν συνδέεται με ΟΠΣ/ΣΑΕ γίνεται αυτόνομο έργο.
    absolute_types = {"ops", "sae", "adam"}
    for (itype, value), members in groups.items():
        if (itype, value) in generic_ids:
            continue  # γέφυρα-αναφορά: δεν ενώνει!
        unique_docs = list(dict.fromkeys(members))
        if len(unique_docs) < 2 and itype not in absolute_types:
            # μονή αναφορά ΑΔΑ/ΑΔΑΜ/διακήρυξης χωρίς κωδικό έργου — όχι έργο
            continue
        if itype in absolute_types:
            # docs-κατάλογοι ΔΕΝ ενώνουν μέσω κωδικών
            edge_docs = [m for m in unique_docs if m not in catalogue_docs]
            if len(edge_docs) >= 2:
                for k in range(1, len(edge_docs)):
                    uf.union(edge_docs[0], edge_docs[k])
            elif len(edge_docs) == 1 and len(unique_docs) == 1:
                # μοναχικό έγγραφο με κωδικό — έργο ενός σταδίου
                uf.union(edge_docs[0], edge_docs[0])
        elif len(unique_docs) >= 2:
            for k in range(1, len(unique_docs)):
                uf.union(unique_docs[0], unique_docs[k])

    components: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for doc_key in doc_meta:
        if doc_key in catalogue_docs:
            continue  # κατάλογοι έργων δεν είναι μέλη projects
        components[uf.find(doc_key)].append(doc_key)

    # κράτα μόνο components με τουλάχιστον έναν απόλυτο κωδικό (ops/sae)
    comp_ids: dict[str, set[str]] = defaultdict(set)
    for i in identifiers:
        if i.get("identifier_type") in absolute_types:
            comp_ids[uf.find((i["source"], i["source_id"]))].add(i["value"])

    upserted = 0
    seen_keys: set[str] = set()
    for root, members in components.items():
        abs_codes = comp_ids.get(root) or set()
        if not abs_codes:
            continue  # μόνο ΑΔΑ-συνδέσεις χωρίς κωδικό έργου — skip
        stages: list[dict[str, Any]] = []
        ada_list: set[str] = set()
        adam_list: set[str] = set()
        procl_list: set[str] = set()
        authorities: set[str] = set()
        titles: list[tuple[int, str]] = []
        latest: datetime | None = None
        for m in members:
            meta = doc_meta.get(m) or {}
            if meta.get("date"):
                if latest is None or meta["date"] > latest:
                    latest = meta["date"]
            if meta.get("stage"):
                stages.append({
                    "stage": meta["stage"],
                    "date": meta["date"],
                    "source": m[0],
                    "source_id": m[1],
                    "title": meta.get("title") or "",
                    "confidence": 1.0,
                })
                # 🏆 awarded stage για tenders με κατακύρωση (1.395+)
                if meta.get("awarded_at"):
                    stages.append({
                        "stage": "awarded",
                        "date": meta["awarded_at"],
                        "source": m[0],
                        "source_id": m[1],
                        "title": meta.get("title") or "",
                        "confidence": 1.0,
                    })
            if meta.get("authority"):
                authorities.add(meta["authority"])
            if meta.get("title"):
                titles.append((len(meta["title"]), meta["title"]))
        # αναγνωριστές του component
        for i in identifiers:
            key = (i["source"], i["source_id"])
            if uf.find(key) == root:
                if i["identifier_type"] == "ada":
                    ada_list.add(i["value"])
                elif i["identifier_type"] == "adam":
                    adam_list.add(i["value"])
                elif i["identifier_type"] == "proclamation":
                    procl_list.add(i["value"])

        titles.sort(reverse=True)
        canonical_title = titles[0][1] if titles else ""
        stages.sort(key=lambda s: (_rank(s["stage"]), s["date"] or datetime.min.replace(tzinfo=timezone.utc)))
        # 🔁 MERGE με το υπάρχον history — το `$set` ΔΕΝ πρέπει να σβήνει
        # στάδια που πρόσθεσαν άλλες ροές (link_uncoded_documents,
        # authority_feedback, παλιότερα sweeps). Dedupe by stage+source+id.
        existing = await db[COLLECTION].find_one(
            {"key": key}, {"stage_history": 1})
        if existing and existing.get("stage_history"):
            merged: dict[tuple, dict[str, Any]] = {}
            for s in (existing.get("stage_history") or []) + stages:
                sk = (s.get("stage"), s.get("source"), str(s.get("source_id")))
                merged[sk] = s
            stages = sorted(
                merged.values(),
                key=lambda s: (_rank(s["stage"]), s.get("date")
                               or datetime.min.replace(tzinfo=timezone.utc)))
            latest = max((s["date"] for s in stages if s.get("date")),
                         default=latest)
        current_stage = stages[-1]["stage"] if stages else None

        # project key: ops codes (ταξινομημένα) — σταθερό αναγνωριστικό
        mis = sorted(abs_codes)
        key = "ops:" + "|".join(mis)

        doc = {
            "key": key,
            "canonical_title": canonical_title,
            "authorities": sorted(authorities),
            "mis_codes": sorted({c for c in abs_codes}),
            "ada_refs": sorted(ada_list),
            "adam_refs": sorted(adam_list),
            "proclamations": sorted(procl_list),
            "current_stage": current_stage,
            "stage_history": stages,
            "documents_count": len(members),
            "first_seen": min((s["date"] for s in stages if s.get("date")), default=None),
            "last_seen": latest,
            "outcome": "tendered" if current_stage == "tendered" else "pending",
            "resolution_confidence": 1.0,
            "review_status": "auto",
            "updated_at": now,
        }
        await db[COLLECTION].update_one({"key": key}, {"$set": doc}, upsert=True)
        seen_keys.add(key)
        upserted += 1

    # Καθάρισε τα ΟΡΦΑΝΑ (παλιά keys που δεν παράγονται πια — π.χ. μετά το
    # generic-bridge fix: τα παλιά «τέρατα» keys έμειναν σαν σκουπίδια!)
    deleted = 0
    if seen_keys:
        try:
            res = await db[COLLECTION].delete_many(
                {"key": {"$nin": list(seen_keys)}})
            deleted = int(getattr(res, "deleted_count", 0) or 0)
        except Exception:  # noqa: BLE001 — τα test doubles δεν έχουν delete_many
            deleted = 0

    logger.info("G1 project graph: projects={} docs={} identifiers={} "
                "(orphans deleted={})",
                upserted, len(doc_meta), len(identifiers), deleted)
    return {"projects": upserted, "documents": len(doc_meta),
            "identifiers": len(identifiers), "orphans_deleted": deleted}


def _oid_or_str(v: Any) -> Any:
    try:
        from bson import ObjectId

        return ObjectId(v)
    except Exception:
        return v


# ── Γ2: πιθανοτικός resolver (Επίπεδο 2) ─────────────────────────────────

def _fold_authority(name: str) -> str:
    import unicodedata

    s = unicodedata.normalize("NFD", name or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.lower().replace(".", " ")
    for noise in ("η ", "ο ", "του ", "της ", "των ", "το "):
        s = s.replace(noise, " ")
    return " ".join(s.split())


def _title_tokens(title: str) -> set[str]:
    return {w.lower() for w in re.findall(r"[α-ωΑ-Ωa-zA-Z0-9]{3,}", title or "")}


def _title_sim(a: str, b: str) -> float:
    ta, tb = _title_tokens(a), _title_tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def _cpv_roots(cpvs: list[str]) -> set[str]:
    return {(c or "")[:2] for c in cpvs}


def _cpv_overlap(a: list[str], b: list[str]) -> float:
    ra, rb = _cpv_roots(a), _cpv_roots(b)
    if not ra or not rb:
        return 0.0
    return len(ra & rb) / len(ra | rb)


def _budget_proximity(x: float | None, y: float | None) -> float:
    if not x or not y:
        return 0.0
    x, y = float(x), float(y)
    ratio = abs(x - y) / max(x, y)
    return 1.0 if ratio <= 0.3 else 0.0


def _match_score(
    doc_title: str,
    doc_authority: str,
    doc_cpvs: list[str],
    doc_amount: float | None,
    doc_date: datetime | None,
    project: dict[str, Any],
) -> float:
    """Πιθανοτικό σκορ doc→project (0..1) — τα βάρη του σχεδίου §2."""
    title_cands = [_title_sim(doc_title, project.get("canonical_title") or "")]
    title_cands += [
        _title_sim(doc_title, s.get("title") or "")
        for s in (project.get("stage_history") or [])
    ]
    title = 0.35 * max(title_cands)
    authority = 0.25 * (1.0 if _fold_authority(doc_authority) in {
        _fold_authority(a) for a in project.get("authorities") or []
    } else 0.0)
    cpv = 0.20 * _cpv_overlap(doc_cpvs, project.get("cpv_all") or [])
    budget = 0.15 * _budget_proximity(doc_amount, project.get("budget_current"))
    temporal = 0.0
    if doc_date and project.get("first_seen"):
        fd = project["first_seen"]
        if isinstance(fd, str):
            try:
                fd = datetime.fromisoformat(fd.replace("Z", "+00:00"))
            except ValueError:
                fd = None
        if isinstance(fd, datetime) and fd.tzinfo is None:
            fd = fd.replace(tzinfo=timezone.utc)
        if fd and doc_date.tzinfo is not None and fd.tzinfo is not None \
                and doc_date >= fd - timedelta(days=60):
            temporal = 0.05
    return round(title + authority + cpv + budget + temporal, 3)


async def link_uncoded_documents() -> dict[str, Any]:
    """Συνδέει έγγραφα ΧΩΡΙΣ κωδικό με υπάρχοντα projects (Επίπεδο 2).

    - score > 0.80 → αυτόματη σύνδεση (στάδιο στο stage_history)
    - 0.60-0.80 → ουρά ανθρώπινου ελέγχου (project_review_queue)
    - < 0.60 → σιωπή (έγγραφο χωρίς κωδικό ΔΕΝ γίνεται νέο project)

    Χρονικό φίλτρο: το έγγραφο δεν προηγείται χρονικά του έργου.
    Έργο → πολλοί διαγωνισμοί: το project δέχεται πολλά «tendered».
    """
    db = get_db()
    now = datetime.now(timezone.utc)

    projects = await db[COLLECTION].find({}).to_list(5000)
    if not projects:
        return {"linked": 0, "queued": 0, "silent": 0}

    # φορείς των projects (folded) για blocking
    authority_projects: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for p in projects:
        for a in p.get("authorities") or []:
            authority_projects.setdefault(_fold_authority(a), []).append(p)

    linked = 0
    queued = 0
    silent = 0

    # Έγγραφα χωρίς κωδικό: tenders + signals με γνωστό φορέα
    for src, fields in (("tenders", {"title": "title", "auth": "authority_name",
                                     "cpv": "cpv_codes", "amt": "estimated_value_eur",
                                     "date": "published_at"}),
                        ("pre_tender_signals", {"title": "subject", "auth": "organization",
                                                "cpv": "cpv_codes", "amt": "amount_eur",
                                                "date": "issue_date"})):
        q = {
            "$or": [{"linked_to_project": {"$exists": False}}, {"linked_to_project": None}],
            fields["auth"]: {"$exists": True, "$ne": ""},
        }
        cursor = db[src].find(q)
        async for doc in cursor:
            auth = doc.get(fields["auth"]) or ""
            folded = _fold_authority(auth)
            candidates = authority_projects.get(folded) or []
            if not candidates:
                # αδύναμος φορέας — δοκίμασε token overlap στο authority
                for k, plist in authority_projects.items():
                    if k and (folded.startswith(k[:6]) or k.startswith(folded[:6])):
                        candidates.extend(plist)
                candidates = list({c["key"]: c for c in candidates}.values())
            if not candidates:
                continue
            doc_title = doc.get(fields["title"]) or ""
            doc_cpvs = doc.get(fields["cpv"]) or []
            doc_amt = doc.get(fields["amt"])
            doc_date = doc.get(fields["date"])
            if isinstance(doc_date, str):
                try:
                    doc_date = datetime.fromisoformat(doc_date.replace("Z", "+00:00"))
                except ValueError:
                    doc_date = None

            best: tuple[float, dict[str, Any]] | None = None
            for p in candidates:
                score = _match_score(doc_title, auth, doc_cpvs, doc_amt, doc_date, p)
                if best is None or score > best[0]:
                    best = (score, p)
            if best is None:
                silent += 1
                continue
            score, project = best
            stage = _stage_for_source(src, doc)
            if score > 0.80 and stage:
                await db[COLLECTION].update_one(
                    {"key": project["key"]},
                    {"$push": {"stage_history": {
                        "stage": stage, "date": doc_date, "source": src,
                        "source_id": str(doc.get("_id")),
                        "title": doc_title[:300], "confidence": round(score, 2),
                    }}, "$set": {"last_seen": now}},
                )
                await db[src].update_one(
                    {"_id": doc["_id"]},
                    {"$set": {"linked_to_project": project["key"], "link_confidence": round(score, 2)}},
                )
                linked += 1
            elif 0.60 <= score <= 0.80 and stage:
                await db["project_review_queue"].update_one(
                    {"source": src, "source_id": str(doc.get("_id")),
                     "project_key": project["key"]},
                    {"$set": {
                        "source": src,
                        "source_id": str(doc.get("_id")),
                        "project_key": project["key"],
                        "doc_title": doc_title[:300],
                        "project_title": (project.get("canonical_title") or "")[:300],
                        "score": score,
                        "stage": stage,
                        "status": "pending",
                        "created_at": now,
                    }}, upsert=True)
                await db[src].update_one(
                    {"_id": doc["_id"]},
                    {"$set": {"linked_to_project": "QUEUE", "link_confidence": round(score, 2)}},
                )
                queued += 1
            else:
                silent += 1

    logger.info("G2 uncoded links: linked={} queued={} silent={}", linked, queued, silent)
    return {"linked": linked, "queued": queued, "silent": silent,
            "queue_total": await db["project_review_queue"].count_documents({"status": "pending"})}


async def list_projects(
    *,
    limit: int = 50,
    stage: str | None = None,
    authority_name: str | None = None,
) -> dict[str, Any]:
    db = get_db()
    q: dict[str, Any] = {}
    if stage:
        q["current_stage"] = stage
    if authority_name and authority_name.strip():
        from backend.core.authority.resolver import \
            resolve_authority_variants

        # LLM-backed resolver: «Δήμος Αθηναίων» ↔ «δημοςαθηναιων» κ.λπ.
        variants = await resolve_authority_variants(authority_name.strip())
        if variants:
            q["authorities"] = {"$in": variants}
        else:
            # Fallback deterministic (αν το LLM δεν είναι διαθέσιμο)
            import re
            import unicodedata

            esc = re.escape(authority_name.strip())
            folded = unicodedata.normalize("NFD", authority_name.strip())
            folded = "".join(c for c in folded
                             if not unicodedata.combining(c)).lower()
            compact = "".join(folded.split())
            q["$or"] = [
                {"authorities": {"$elemMatch": {"$regex": f".*{esc}.*", "$options": "i"}}},
                {"authorities": {"$elemMatch": {"$regex": f".*{re.escape(folded)}.*", "$options": "i"}}},
                {"authorities": {"$elemMatch": {"$regex": f".*{re.escape(compact)}.*", "$options": "i"}}},
                {"organization_name": {"$regex": f".*{esc}.*", "$options": "i"}},
            ]
    cursor = db[COLLECTION].find(q).sort("last_seen", -1).limit(limit)
    items: list[dict[str, Any]] = []
    async for d in cursor:
        d.pop("_id", None)
        for k in ("first_seen", "last_seen", "updated_at", "post_tender_updated_at"):
            if isinstance(d.get(k), datetime):
                d[k] = d[k].isoformat()
        for s in d.get("stage_history") or []:
            if isinstance(s.get("date"), datetime):
                s["date"] = s["date"].isoformat()
        items.append(d)
    return {"items": items, "total": await db[COLLECTION].count_documents(q)}


async def list_lifecycle_projects(*, limit: int = 50) -> dict[str, Any]:
    """Έργα με ζωή ΜΕΤΑ την προκήρυξη (contracts) — ανεξάρτητα από το
    last_seen ranking, ώστε παλιά έργα με πρόσφατη σύμβαση να μη χάνονται."""
    db = get_db()
    # Φίλτρο «τεράτων»: τα over-merged components (π.χ. 66 MIS/167 φορείς =
    # δεκάδες έργα κολλημένα!) ΔΕΝ είναι ένα έργο — μην τα δείχνεις!
    q: dict = {"contracts.0": {"$exists": True},
               "mis_codes.8": {"$exists": False},
               "authorities.12": {"$exists": False}}
    cursor = (db[COLLECTION]
              .find(q)
              .sort("post_tender_updated_at", -1)
              .limit(limit))
    items: list[dict[str, Any]] = []
    async for d in cursor:
        d.pop("_id", None)
        for k in ("first_seen", "last_seen", "updated_at", "post_tender_updated_at"):
            if isinstance(d.get(k), datetime):
                d[k] = d[k].isoformat()
        for s in d.get("stage_history") or []:
            if isinstance(s.get("date"), datetime):
                s["date"] = s["date"].isoformat()
        items.append(d)
    return {"items": items, "total": await db[COLLECTION].count_documents(q)}


async def link_contract_lifecycle() -> dict[str, int]:
    """Συνδέει τα έργα του γράφου με τη ζωή ΜΕΤΑ την προκήρυξη.

    Public Project Digital Twin — το δεύτερο μισό του κύκλου:
    για κάθε project με ΑΔΑΜ (adam_refs από τον Γ0) βρίσκει τις συμβάσεις
    ΚΗΜΔΗΣ, τις πληρωμές τους (μέσω payment_adams), και γράφει στα έργα
    «contracts» + «payments» — idempotent $set, τρέχει ΜΕΤΑ το rebuild.

    ΕΠΙΠΛΕΟΝ: η ύπαρξη σύμβασης είναι ντετερμινιστική απόδειξη ότι το έργο
    ΠΡΟΚΗΡΥΧΘΗΚΕ — έργα με σύμβαση αλλά χωρίς «tendered» στάδιο στον γράφο
    αποκτούν το στάδιο (confidence 1.0) — κλείνουν ψεύτικες «μισές» αλυσίδες.
    """
    db = get_db()

    async def _ensure_tendered(p: dict[str, Any], adam: str, signed: Any) -> bool:
        if any(s.get("stage") == "tendered" for s in (p.get("stage_history") or [])):
            return False
        stage_date = signed if isinstance(signed, datetime) else None
        await db[COLLECTION].update_one(
            {"key": p["key"]},
            {"$push": {"stage_history": {
                "stage": "tendered",
                "date": stage_date,
                "source": "kimdis_contracts",
                "source_id": adam,
                "title": "Σύμβαση ΚΗΜΔΗΣ (απόδειξη προκήρυξης)",
                "confidence": 1.0,
            }}, "$set": {
                "current_stage": "tendered",
                "outcome": "tendered",
            }})
        return True

    cursor = db[COLLECTION].find({"adam_refs": {"$exists": True, "$ne": []}},
                                 {"key": 1, "adam_refs": 1, "stage_history": 1})
    linked = 0
    with_payments = 0
    async for p in cursor:
        adams = [str(a) for a in (p.get("adam_refs") or []) if a]
        if not adams:
            continue
        contracts = await db["kimdis_contracts"].find(
            {"$or": [
                {"adam": {"$in": adams}},
                {"refs.request_adam": {"$in": adams}},
                {"refs.auction_adam": {"$in": adams}},
                {"refs.notice_adam": {"$in": adams}},
                {"refs.next_adam": {"$in": adams}},
            ]},
            {"adam": 1, "title": 1, "contract_budget": 1, "total_cost_with_vat": 1,
             "total_cost_without_vat": 1, "contract_signed_date": 1,
             "start_date": 1, "end_date": 1, "computed_expiry": 1,
             "contractors": 1, "refs": 1},
        ).limit(50).to_list(50)
        if not contracts:
            continue

        contract_info: list[dict[str, Any]] = []
        all_pay_adams: list[str] = []
        for c in contracts:
            refs = c.get("refs") or {}
            pay_adams = [str(x) for x in (refs.get("payment_adams") or []) if x]
            all_pay_adams.extend(pay_adams)
            contractors = c.get("contractors") or []
            if isinstance(contractors, list):
                contractors = [
                    co.get("name") if isinstance(co, dict) else str(co)
                    for co in contractors[:5] if co
                ]
            contract_info.append({
                "adam": c.get("adam"),
                "title": (c.get("title") or "")[:160],
                "value_eur": c.get("contract_budget") or c.get("total_cost_without_vat"),
                "value_with_vat": c.get("total_cost_with_vat"),
                "signed_at": c.get("contract_signed_date"),
                "start": c.get("start_date"),
                "end": c.get("end_date"),
                "computed_expiry": c.get("computed_expiry"),
                "contractors": contractors,
                "next_adam": refs.get("next_adam"),
                "next_modified": refs.get("next_modified"),
                "next_extended": refs.get("next_extended"),
            })

        payments: dict[str, Any] | None = None
        if all_pay_adams:
            pdocs = await db["kimdis_payments"].find(
                {"adam": {"$in": all_pay_adams}},
                {"total_cost_with_vat": 1, "total_cost_without_vat": 1,
                 "submission_date": 1, "signed_date": 1},
            ).limit(5000).to_list(5000)
            total_paid = 0.0
            dates: list[datetime] = []
            for pd in pdocs:
                v = pd.get("total_cost_with_vat") or pd.get("total_cost_without_vat")
                if isinstance(v, (int, float)) and v > 0:
                    total_paid += float(v)
                d = pd.get("signed_date") or pd.get("submission_date")
                if isinstance(d, datetime):
                    dates.append(d)
            payments = {
                "count": len(pdocs),
                "total_paid_eur": round(total_paid, 2) if total_paid else None,
                "first_paid_at": min(dates) if dates else None,
                "last_paid_at": max(dates) if dates else None,
            }
            if pdocs:
                with_payments += 1

        await db[COLLECTION].update_one(
            {"key": p["key"]},
            {"$set": {
                "contracts": contract_info,
                "payments": payments,
                "post_tender_updated_at": datetime.now(timezone.utc),
            }})
        await _ensure_tendered(p, str(contract_info[0].get("adam") or ""),
                               contract_info[0].get("signed_at") or contract_info[0].get("start"))
        linked += 1

    logger.info("contract lifecycle link: projects_linked={} with_payments={}",
                linked, with_payments)

    # ── Probabilistic σύνδεση (τίμια) ───────────────────────────────────────
    # Έργα ΧΩΡΙΣ ΑΔΑΜ match: οργανισμός + ομοιότητα τίτλου (Jaccard σε
    # folded tokens). Υψηλό σκορ → αυτόματη σύνδεση (με confidence).
    # Μεσαίο σκορ → review queue (άνθρωπος αποφασίζει). Χαμηλό → τίποτα.
    auto_linked = 0
    queued = 0
    try:
        _TOKEN_RE = re.compile(r"[α-ωά-ώ0-9a-z]{4,}")

        def _tokens(text: str) -> set[str]:
            s = unicodedata.normalize("NFD", text or "")
            s = "".join(c for c in s if not unicodedata.combining(c)).lower()
            return set(_TOKEN_RE.findall(s))

        def _jaccard(a: str, b: str) -> float:
            ta, tb = _tokens(a), _tokens(b)
            if not ta or not tb:
                return 0.0
            return len(ta & tb) / len(ta | tb)

        unmatched = await db[COLLECTION].find(
            {"$and": [
                {"$or": [
                    {"contracts": {"$exists": False}},
                    {"contracts": []},
                ]},
                {"authorities.0": {"$exists": True}},
            ]},
            {"key": 1, "canonical_title": 1, "authorities": 1, "stage_history": 1},
        ).to_list(500)
        for p in unmatched:
            auths = p.get("authorities") or []
            if not auths:
                # authority από τα έγγραφα του έργου (stages)
                seen_auths: set[str] = set()
                for s in (p.get("stage_history") or []):
                    sid, src = s.get("source_id"), s.get("source")
                    if not sid or src not in ("funding_calls", "pre_tender_signals"):
                        continue
                    try:
                        d = await db[src].find_one(
                            {"_id": ObjectId(sid)}, {"organization": 1, "organization_name": 1})
                    except Exception:  # noqa: BLE001
                        d = None
                    if d:
                        v = d.get("organization") or d.get("organization_name")
                        if v:
                            seen_auths.add(str(v))
                auths = sorted(seen_auths)
            if not auths:
                continue
            auth = auths[0]
            auth_tokens = _tokens(auth)
            if not auth_tokens:
                continue
            # canonical format («νομγεννοσοκομειοκερκυρας» = 1 word!) — σπάσε
            # στα γνωστά stems ώστε τα AND-regex να πιάνουν και τα δύο formats!
            if len(auth_tokens) == 1 and len(next(iter(auth_tokens))) > 12:
                big = next(iter(auth_tokens))
                _STEMS = ("νοσοκομει", "πανεπιστημι", "δημος", "δημου",
                          "υπουργει", "περιφερει", "λιμενικ", "οργανισμ",
                          "κερκυρ", "πατρων", "ηρακλει", "θεσσαλονικ",
                          "ιωαννιν", "λαρισα", "βολου", "δραμας")
                rest = big
                extra: set[str] = set()
                for stem in _STEMS:
                    if stem in rest:
                        extra.add(stem)
                        rest = rest.replace(stem, "")
                if rest and len(rest) >= 5:
                    extra.add(rest)
                if extra:
                    # ΑΝΤΙΚΑΤΑΣΤΑΣΗ: το ενιαίο canonical word ΔΕΝ υπάρχει ποτέ
                    # ως έχει στα contracts («ΠΕΡ.ΓΕΝ. ΝΟΣΟΚΟΜΕΙΟ...»!) — μόνο
                    # τα stems πιάνουν!
                    auth_tokens = extra
            if not auth_tokens:
                continue
            # υποψήφιες συμβάσεις: οργανισμός που περιέχει ΟΛΑ τα tokens (2-4)
            top_tokens = sorted(auth_tokens, key=len, reverse=True)[:3]
            and_conds = [{"organization_name": {"$regex": f".*{re.escape(t)}.*",
                                                 "$options": "i"}}
                         for t in top_tokens]
            cands = await db["kimdis_contracts"].find(
                {"$and": and_conds},
                {"adam": 1, "title": 1, "contract_budget": 1,
                 "total_cost_without_vat": 1, "contract_signed_date": 1,
                 "start_date": 1, "end_date": 1, "computed_expiry": 1,
                 "contractors": 1, "refs": 1},
            ).limit(60).to_list(60)
            if not cands:
                continue
            def _pair_score(c: dict[str, Any]) -> float:
                # Φορέας-matched ΕΞ ΟΡΙΣΜΟΥ (το AND-regex!): 0.5
                s = 0.5
                # Τίτλος (Jaccard — αδύναμος για «Ένταξη» vs «ΣΥΜΒΑΣΗ 81086»!)
                s += 0.3 * _jaccard(p.get("canonical_title") or "",
                                    c.get("title") or "")
                # Χρονική συνέπεια (σύμβαση ΜΕΤΑ την ένταξη!): 0.2
                signed = c.get("contract_signed_date")
                first = p.get("first_seen")
                if signed and (not first or signed >= first):
                    s += 0.2
                return s

            best = max(((_pair_score(c), c) for c in cands),
                       key=lambda pair: pair[0])
            score, c = best
            if score < 0.6:
                continue
            title = (c.get("title") or "")[:160]
            if score >= 0.75:
                # auto-link: φορέας + χρόνος + τίτλος = βέβαιο!
                await db[COLLECTION].update_one(
                    {"key": p["key"]},
                    {"$set": {
                        "contracts": [{
                            "adam": c.get("adam"),
                            "title": title,
                            "value_eur": c.get("contract_budget") or c.get("total_cost_without_vat"),
                            "signed_at": c.get("contract_signed_date"),
                            "start": c.get("start_date"),
                            "end": c.get("end_date"),
                            "computed_expiry": c.get("computed_expiry"),
                            "contractors": [
                                co.get("name") if isinstance(co, dict) else str(co)
                                for co in (c.get("contractors") or [])[:5] if co
                            ],
                            "link_confidence": round(score, 2),
                            "link_method": "probabilistic_title",
                        }],
                        "post_tender_updated_at": datetime.now(timezone.utc),
                    }})
                await _ensure_tendered(p, str(c.get("adam") or ""),
                                       c.get("contract_signed_date") or c.get("start_date"))
                auto_linked += 1
            else:
                await db["project_review_queue"].update_one(
                    {"source": "contract_link", "source_id": str(c.get("adam") or ""),
                     "project_key": p["key"]},
                    {"$set": {
                        "source": "contract_link",
                        "source_id": str(c.get("adam") or ""),
                        "project_key": p["key"],
                        "doc_title": title,
                        "project_title": (p.get("canonical_title") or "")[:300],
                        "score": round(score, 2),
                        "stage": None,
                        "status": "pending",
                        "created_at": datetime.now(timezone.utc),
                    }}, upsert=True)
                queued += 1
    except Exception as exc:  # noqa: BLE001
        logger.warning("contract lifecycle probabilistic link failed: {}", exc)

    logger.info("contract lifecycle probabilistic: auto_linked={} queued={}",
                auto_linked, queued)
    return {"linked": linked, "with_payments": with_payments,
            "probabilistic_auto": auto_linked, "probabilistic_queued": queued}
