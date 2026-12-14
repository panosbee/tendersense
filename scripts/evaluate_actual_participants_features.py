"""Actual participant evaluation with computed graph features (not label rows)."""
from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from datetime import datetime, timezone

import numpy as np

from backend.core.graph.labels import FEATURES, TARGET
from backend.core.graph.model import load_active_model, predict_many
from backend.core.graph.schema import authority_node, company_node
from backend.db.mongo import get_db


def _dt(v):
    if isinstance(v, datetime):
        return v
    if v:
        try:
            return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def _features(maps, src, dst, cpv2, year):
    c_count, c_value, c_auths, c_cpvs, a_count, a_value, a_companies, a_cpvs, pair_count, pair_value, pair_last = maps
    cset = c_cpvs.get(src, set())
    aset = a_cpvs.get(dst, set())
    pair = pair_count.get((src, dst), 0)
    last = pair_last.get((src, dst))
    return {
        "company_prior_contracts": c_count.get(src, 0),
        "company_prior_value": c_value.get(src, 0.0),
        "company_prior_authorities": len(c_auths.get(src, set())),
        "company_cpv_count": len(cset),
        "company_recency_years": (year - last) if last else 5.0,
        "authority_prior_contracts": a_count.get(dst, 0),
        "authority_prior_value": a_value.get(dst, 0.0),
        "authority_prior_companies": len(a_companies.get(dst, set())),
        "authority_cpv_count": len(aset),
        "pair_prior_contracts": pair,
        "pair_prior_value": pair_value.get((src, dst), 0.0),
        "pair_recency_years": (year - last) if last else 5.0,
        "pair_share": pair / a_count.get(dst, 1) if a_count.get(dst) else 0.0,
        "cpv_overlap_count": len(cset & {cpv2}) if cpv2 else 0,
        "cpv_jaccard": len(cset & aset) / len(cset | aset) if (cset | aset) else 0.0,
        "is_new_pair": 1.0 if pair == 0 else 0.0,
    }


async def _maps(db, year):
    c_count=defaultdict(int); c_value=defaultdict(float); c_auths=defaultdict(set); c_cpvs=defaultdict(set)
    a_count=defaultdict(int); a_value=defaultdict(float); a_companies=defaultdict(set); a_cpvs=defaultdict(set)
    pair_count=defaultdict(int); pair_value=defaultdict(float); pair_last={}
    import datetime as _d
    cutoff=datetime(year,1,1,tzinfo=timezone.utc)
    async for e in db["graph_edges"].find(
        {"relation":"AWARDED_CONTRACT_TO","valid_from":{"$lt":cutoff}},
        {"src":1,"dst":1,"valid_from":1,"properties":1}):
        src,dst=e.get("src"),e.get("dst"); p=e.get("properties") or {}
        val=float(p.get("value_eur") or 0)
        c_count[src]+=1; c_value[src]+=val; a_count[dst]+=1; a_value[dst]+=val
        pair_count[(src,dst)]+=1; pair_value[(src,dst)]+=val
        c_auths[src].add(dst); a_companies[dst].add(src)
        cpvs=p.get("cpvs") or []
        if cpvs:
            c_cpvs[src].add(str(cpvs[0])[:2]); a_cpvs[dst].add(str(cpvs[0])[:2])
        when=_dt(e.get("valid_from"))
        if when: pair_last[(src,dst)]=max(pair_last.get((src,dst),0),when.year)
    return c_count,c_value,c_auths,c_cpvs,a_count,a_value,a_companies,a_cpvs,pair_count,pair_value,pair_last


def _topk(rows,k):
    out=[]
    for candidates in rows:
        ordered=sorted(candidates,key=lambda x:-x["score"])[:k]
        out.append(float(max(x["y"] for x in ordered)))
    return round(float(np.mean(out)),6) if out else 0.0


async def main():
    db=get_db(); active=await load_active_model(db)
    if not active: raise SystemExit("no active model")
    docs=[d async for d in db["tender_participants"].find({})]
    groups=defaultdict(list)
    for d in docs: groups[d.get("source_id")].append(d)
    year_maps={}
    rows=[]; groups_total=0
    from collections import Counter
    excluded=Counter()
    for g in groups.values():
        wins=[x for x in g if x.get("status")=="winner" and x.get("vat")]
        non=[x for x in g if x.get("status")!="winner" and x.get("vat")]
        wv={str(x.get("vat")).strip() for x in wins}
        nv={str(x.get("vat")).strip() for x in non}
        authority=str(g[0].get("authority") or "")
        event_at=g[0].get("event_at")
        if not wins or not non or not authority or authority.isdigit() or not event_at: continue
        if wv & nv: continue
        groups_total+=1
        year=getattr(event_at,"year",int(str(event_at)[:4]))
        if year not in year_maps: year_maps[year]=await _maps(db,year)
        maps=year_maps[year]; dst=authority_node(authority); cpv2=g[0].get("cpv2")
        candidates=[]
        for x in g:
            vat=str(x.get("vat") or "").strip()
            src=company_node(vat) if vat else None
            if not src: continue
            candidates.append({"y":1 if x.get("status")=="winner" else 0,
                               "score":predict_many(active["bundle"],[_features(maps,src,dst,cpv2,year)])[0]})
        if len(candidates) < 2:
            excluded["lt2_candidates"] += 1
        elif not any(x["y"] for x in candidates):
            excluded["no_winner_candidate"] += 1
        else:
            rows.append(candidates)
    out={"kind":"actual_participant_eval_features","model_version":active.get("version"),
         "groups_total":len(groups),"groups_clean":groups_total,"groups_usable":len(rows),
         "candidates":sum(len(x) for x in rows),
         "excluded": dict(excluded),
         "top1_event_accuracy":_topk(rows,1),"top3_event_accuracy":_topk(rows,3),
         "top5_event_accuracy":_topk(rows,5),
         "note":"Actual participant candidates; active link model; diagnostic only.",
         "created_at":datetime.now(timezone.utc)}
    print(json.dumps(out,ensure_ascii=False,indent=2,default=str))
    await db["graph_label_runs"].insert_one(out)

if __name__=="__main__": asyncio.run(main())
