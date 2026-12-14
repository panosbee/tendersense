"""Integration test — ΠΛΗΡΗΣ αλυσίδα: signal → project → twin → capability →
action → resolution. Ένα μονοπάτι με ground truth (spec §17 integration)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone


def _dt(s):
    return datetime.fromisoformat(s)


class FakeCursor:
    def __init__(self, docs):
        self._docs = docs

    def limit(self, n):
        self._docs = self._docs[:n]
        return self

    def sort(self, key, direction=-1):
        self._docs = sorted(self._docs, key=lambda d: d.get(key, ""), reverse=(direction < 0))
        return self

    async def to_list(self, n=None):
        return self._docs[:n] if n is not None else self._docs

    def __aiter__(self):
        self._i = 0
        return self

    async def __anext__(self):
        if self._i >= len(self._docs):
            raise StopAsyncIteration
        d = self._docs[self._i]
        self._i += 1
        return d


class FakeColl:
    def __init__(self, docs=None):
        self.docs = list(docs or [])

    def find(self, q=None, sort=None, limit=None, *extra):
        docs = [d for d in self.docs if _match(d, q or {})]
        if sort and isinstance(sort, list):
            key, direction = sort[0]
            docs = sorted(docs, key=lambda d: d.get(key, ""), reverse=(direction < 0))
        return FakeCursor(docs)

    async def find_one(self, q, sort=None):
        docs = [d for d in self.docs if _match(d, q or {})]
        if sort and isinstance(sort, list):
            key, direction = sort[0]
            docs = sorted(docs, key=lambda d: d.get(key, ""), reverse=(direction < 0))
        return docs[0] if docs else None

    async def update_one(self, q, upd, upsert=False):
        for d in self.docs:
            if _match(d, q):
                d.update(upd.get("$set") or {})
                return
        if upsert:
            new = dict(q)
            new.update(upd.get("$set") or {})
            self.docs.append(new)

    async def insert_one(self, doc):
        self.docs.append(doc)

    async def delete_many(self, q):
        before = len(self.docs)
        self.docs = [d for d in self.docs if not _match(d, q)]
        deleted = before - len(self.docs)
        return type("Res", (), {"deleted_count": deleted})()

    async def count_documents(self, q=None):
        return len(self.docs) if q is None else len([d for d in self.docs if _match(d, q)])


class FakeDB:
    def __init__(self, colls):
        self.colls = colls

    def __getitem__(self, name):
        if name not in self.colls:
            self.colls[name] = FakeColl()
        return self.colls[name]


def _match(d, q):
    if "$or" in q:
        return any(_match(d, sub) for sub in q["$or"])
    for k, v in q.items():
        if k in ("$or",):
            continue
        if d.get(k) != v:
            return False
    return True


def _make_world() -> FakeDB:
    """Κλειστός κόσμος: 1 έργο με 10+ κλειστές αλυσίδες άλλων (n>=10)."""
    projects = []
    for i in range(12):
        projects.append({
            "key": f"ops:h{i}",
            "canonical_title": f"Ιστορικό {i}",
            "authorities": ["Δήμος Χ"],
            "stage_history": [
                {"stage": "included", "date": _dt("2024-01-01T00:00:00+00:00"),
                 "source": "funding_calls", "source_id": f"fh{i}"},
                {"stage": "tendered",
                 "date": _dt(f"2025-0{i % 9 + 1}-01T00:00:00+00:00"),
                 "source": "tenders", "source_id": f"th{i}"},
            ],
        })
    target = {
        "key": "ops:target",
        "canonical_title": "Ψηφιακός μετασχηματισμός",
        "authorities": ["Δήμος Χ"],
        "stage_history": [
            {"stage": "included", "date": _dt("2026-06-01T00:00:00+00:00"),
             "source": "funding_calls", "source_id": "ft"},
        ],
    }
    funding = [{"_id": "ft", "subject": "Ένταξη ΟΠΣ", "amount_eur": 420_000,
                "cpv_codes": ["72260000"], "organization": "Δήμος Χ"}]
    transitions = [
        {"project_key": f"ops:h{i}", "from_stage": "included",
         "to_stage": "tendered", "days_elapsed": 200 + i * 20}
        for i in range(12)
    ]
    return FakeDB({
        "projects": FakeColl(projects + [target]),
        "funding_calls": FakeColl(funding),
        "pre_tender_signals": FakeColl(),
        "tenders": FakeColl(),
        "project_transitions": FakeColl(transitions),
        "future_twins": FakeColl(),
        "forecast_snapshots": FakeColl(),
        "agent_reports": FakeColl(),
        "catalogs": FakeColl([{"user_id": "u1", "active": True, "deleted_at": None,
                               "ai_generated_cpv": ["72260000"], "name": "ERP"}]),
        "supplier_twins": FakeColl([{"user_id": "u1", "track_record": {"wins": 3, "bids": 10}}]),
        "competitors": FakeColl(),
        "capability_analyses": FakeColl(),
        "agent_actions": FakeColl(),
    })


def test_full_chain(monkeypatch):
    from backend.core.agent.future_twin.service import generate_twin
    from backend.core.agent.future_twin.capability import analyze_twin_for_user
    from backend.core.agent.future_twin.actions import build_action_plan

    db = _make_world()

    import backend.core.agent.future_twin.service as svc
    import backend.core.agent.future_twin.capability as cap
    import backend.core.agent.future_twin.actions as act

    monkeypatch.setattr(svc, "get_db", lambda: db)
    monkeypatch.setattr(cap, "get_db", lambda: db)
    monkeypatch.setattr(act, "get_db", lambda: db)

    # 1. Twin — n=12 ≥ 10 → ΟΧΙ αποχή σε window
    twin = asyncio.run(generate_twin("ops:target"))
    assert twin["fields"]["publication_window"]["abstained"] is False
    assert twin["fields"]["budget"]["value"]["last"] == 420_000
    assert "72" in twin["fields"]["cpv_families"]["value"]
    # 2. Snapshot
    assert len(db["forecast_snapshots"].docs) == 1
    # 3. Capability — ο κατάλογος καλύπτει CPV 72 → LOW gap, όχι HIGH
    a = asyncio.run(analyze_twin_for_user("ops:target", "u1"))
    assert not any(g["gap_severity"] == "HIGH" and g["category"] == "PRODUCT_PORTFOLIO"
                   for g in a["gaps"])
    # 4. Actions — για gaps μη-UNKNOWN
    r = asyncio.run(build_action_plan("u1", "ops:target"))
    assert r["proposed"] >= 1
    for d in db["agent_actions"].docs:
        assert d["status"] == "proposed"
        assert d["due_at"] is not None
    # 5. Versioning — δεύτερη γενιά μεγαλώνει version, snapshot ιστορικό μένει
    asyncio.run(generate_twin("ops:target"))
    t2 = db["future_twins"].docs[0]
    assert t2["version"] == 2
    assert len(db["forecast_snapshots"].docs) == 2
