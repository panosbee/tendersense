"""Fair split v4: train 2024H1+2025H1, calibrate 2024H2, test 2025H2/2026H1."""
from __future__ import annotations
import asyncio, json
from datetime import datetime, timezone
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from backend.core.graph.model import load_active_model, predict_many
from backend.db.mongo import get_db
from experiment_hierarchical_v3 import (
    PAIR_FEATURES, _dates, _frame, _labels, _metrics, _rates, _segments)

async def main():
    db=get_db(); active=await load_active_model(db)
    if not active: raise SystemExit("no active model")
    labels={y:await _labels(db,y) for y in (2024,2025,2026)}
    dates={y:await _dates(db,y) for y in (2024,2025,2026)}
    a24,c24,g24=_rates(labels[2024])
    a25,c25,g25=_rates(labels[2024]+labels[2025])
    f24h1=_frame(labels[2024],dates[2024],"h1",a24,c24,g24)
    f24h2=_frame(labels[2024],dates[2024],"h2",a24,c24,g24)
    f25h1=_frame(labels[2025],dates[2025],"h1",a24,c24,g24)
    f25h2=_frame(labels[2025],dates[2025],"h2",a24,c24,g24)
    f26=_frame(labels[2026],dates[2026],"h1",a25,c25,g25)
    train=__import__("pandas").concat([f24h1,f25h1],ignore_index=True)
    pair=make_pipeline(StandardScaler(),LogisticRegression(max_iter=2000,C=0.3,random_state=42))
    pair.fit(train[PAIR_FEATURES],train["y"])
    f24h2["pair"]=pair.predict_proba(f24h2[PAIR_FEATURES])[:,1]
    f25h2["pair"]=pair.predict_proba(f25h2[PAIR_FEATURES])[:,1]
    f26["pair"]=pair.predict_proba(f26[PAIR_FEATURES])[:,1]
    cal=LogisticRegression(max_iter=1000)
    cal.fit(f24h2[["pair"]],f24h2["y"])
    for frame in (f25h2,f26):
        frame["score"]=cal.predict_proba(frame[["pair"]])[:,1]
    out={"kind":"hierarchical_v4_experiment","model_version":active.get("version"),
         "train":"2024H1+2025H1","calibration":"2024H2","test":"2025H2+2026H1",
         "note":"Diagnostic only; no artifact/promotion change.","created_at":datetime.now(timezone.utc)}
    for name,frame in (("2025H2",f25h2),("2026H1",f26)):
        m=_metrics(frame["y"],frame["score"]); seg=_segments(frame,"score")
        out[name]={**m,"segments_checked":len(seg),
                   "segments_rank_failed":sum(1 for x in seg if not x["rank_gate"]),
                   "segments_brier_failed":sum(1 for x in seg if not x["brier_gate"])}
    print(json.dumps(out,ensure_ascii=False,indent=2,default=str))
    await db["graph_label_runs"].insert_one(out)
if __name__=="__main__": asyncio.run(main())
