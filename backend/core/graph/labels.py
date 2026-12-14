"""Temporal label builder for the contract-award prediction target."""
from __future__ import annotations

import math
import random
from datetime import datetime, timezone
from typing import Any

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import (
    average_precision_score,
    brier_score_loss,
    roc_auc_score,
)

TARGET = "company_authority_contract"
TRAIN_YEAR = 2024
TEST_YEAR = 2025
FEATURES = [
    "company_prior_contracts",
    "company_prior_value",
    "company_prior_authorities",
    "company_cpv_count",
    "company_recency_years",
    "authority_prior_contracts",
    "authority_prior_value",
    "authority_prior_companies",
    "authority_cpv_count",
    "pair_prior_contracts",
    "pair_prior_value",
    "pair_recency_years",
    "pair_share",
    "cpv_overlap_count",
    "cpv_jaccard",
    "is_new_pair",
]
LABELS_COLLECTION = "graph_labels"
RUNS_COLLECTION = "graph_label_runs"


def _dt(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        parsed = pd.to_datetime(value, utc=True)
        return parsed.to_pydatetime()
    except Exception:  # noqa: BLE001
        return None


def _cpv2(codes: Any) -> tuple[str, ...]:
    out = set()
    for code in codes or []:
        digits = "".join(ch for ch in str(code) if ch.isdigit())
        if len(digits) >= 2:
            out.add(digits[:2])
    return tuple(sorted(out))


def events_frame(rows: list[dict[str, Any]]) -> pd.DataFrame:
    data = []
    for row in rows:
        when = _dt(row.get("valid_from"))
        props = row.get("properties") or {}
        company = str(row.get("src") or "")
        authority = str(row.get("dst") or "")
        if not when or not company.startswith("company:") or not authority.startswith("authority:"):
            continue
        data.append({
            "company": company.split(":", 1)[1],
            "authority": authority.split(":", 1)[1],
            "year": when.year,
            "date": when,
            "value": float(props.get("value_eur") or 0),
            "cpv2": _cpv2(props.get("cpvs")),
            "adam": props.get("adam"),
        })
    if not data:
        return pd.DataFrame(columns=[
            "company", "authority", "year", "date", "value", "cpv2", "adam"])
    return pd.DataFrame(data)


def _sample(items: list[tuple[str, str]], n: int, rng: random.Random) -> list[tuple[str, str]]:
    if len(items) <= n:
        return items
    return rng.sample(items, n)


def build_candidates(
    events: pd.DataFrame, year: int, *, max_neg_per_authority: int = 200,
    seed: int = 42,
) -> pd.DataFrame:
    """Build positives plus hard/random negatives for one target year."""
    if events.empty:
        return pd.DataFrame(columns=[
            "company", "authority", "label", "candidate_type", "as_of_year"])
    target = events[events["year"] == year]
    if target.empty:
        return pd.DataFrame(columns=[
            "company", "authority", "label", "candidate_type", "as_of_year"])
    positives = target[["company", "authority"]].drop_duplicates()
    positive_pairs = set(map(tuple, positives.to_numpy()))
    authorities = sorted(set(target["authority"]))
    prior = events[(events["year"] >= year - 2) & (events["year"] < year)]
    prior_pairs = prior[["company", "authority"]].drop_duplicates()
    prior_pairs = prior_pairs[
        ~prior_pairs.apply(tuple, axis=1).isin(positive_pairs)]
    hard_by_authority = {
        authority: list(zip(g["company"], g["authority"]))
        for authority, g in prior_pairs.groupby("authority")
    }
    company_cpv_map: dict[str, set[str]] = {}
    authority_cpv_map: dict[str, set[str]] = {}
    cpv_companies: dict[str, list[str]] = {}
    for row in prior.itertuples(index=False):
        company_cpv_map.setdefault(row.company, set()).update(row.cpv2)
        authority_cpv_map.setdefault(row.authority, set()).update(row.cpv2)
        for div in row.cpv2:
            cpv_companies.setdefault(div, []).append(row.company)
    for div, companies in cpv_companies.items():
        cpv_companies[div] = sorted(set(companies))
    all_companies = sorted(set(events["company"]))
    rng = random.Random(seed + year)
    rows: dict[tuple[str, str], dict[str, Any]] = {}
    for company, authority in positive_pairs:
        rows[(company, authority)] = {
            "company": company, "authority": authority,
            "label": 1, "candidate_type": "positive",
            "as_of_year": year,
        }
    hard_cap = min(20, max_neg_per_authority)
    cpv_cap = max(1, max_neg_per_authority // 2)
    random_cap = max(1, max_neg_per_authority // 4)
    for authority in authorities:
        hard = [p for p in hard_by_authority.get(authority, [])
                if p not in positive_pairs]
        for company, auth in _sample(hard, hard_cap, rng):
            rows.setdefault((company, auth), {
                "company": company, "authority": auth,
                "label": 0, "candidate_type": "hard_negative",
                "as_of_year": year,
            })
        cpvs = sorted(authority_cpv_map.get(authority, set()))
        if cpvs:
            per_cpv = max(1, cpv_cap // len(cpvs))
            for div in cpvs:
                for company in _sample(cpv_companies.get(div, []), per_cpv, rng):
                    pair = (company, authority)
                    if pair in positive_pairs or pair in rows:
                        continue
                    rows[pair] = {
                        "company": company, "authority": authority,
                        "label": 0, "candidate_type": "cpv_negative",
                        "as_of_year": year,
                    }
        random_negatives = []
        attempts = 0
        while len(random_negatives) < random_cap and attempts < random_cap * 4:
            attempts += 1
            candidate = all_companies[rng.randrange(len(all_companies))]
            pair = (candidate, authority)
            if pair not in positive_pairs and pair not in rows:
                random_negatives.append(pair)
        for company, auth in random_negatives:
            rows.setdefault((company, auth), {
                "company": company, "authority": auth,
                "label": 0, "candidate_type": "random_negative",
                "as_of_year": year,
            })
    return pd.DataFrame(list(rows.values()))


def add_features(candidates: pd.DataFrame, events: pd.DataFrame,
                 year: int) -> pd.DataFrame:
    hist = events[events["year"] < year].copy()
    if hist.empty:
        out = candidates.copy()
        for f in FEATURES:
            out[f] = 0.0
        return out
    company_stats = hist.groupby("company").agg(
        company_prior_contracts=("value", "size"),
        company_prior_value=("value", "sum"),
        company_prior_authorities=("authority", "nunique"),
        company_last_year=("year", "max"),
    )
    authority_stats = hist.groupby("authority").agg(
        authority_prior_contracts=("value", "size"),
        authority_prior_value=("value", "sum"),
        authority_prior_companies=("company", "nunique"),
    )
    pair_stats = hist.groupby(["company", "authority"]).agg(
        pair_prior_contracts=("value", "size"),
        pair_prior_value=("value", "sum"),
        pair_last_year=("year", "max"),
    )
    company_cpv: dict[str, set[str]] = {}
    authority_cpv: dict[str, set[str]] = {}
    for row in hist.itertuples(index=False):
        company_cpv.setdefault(row.company, set()).update(row.cpv2)
        authority_cpv.setdefault(row.authority, set()).update(row.cpv2)
    out = candidates.merge(company_stats, left_on="company",
                           right_index=True, how="left")
    out = out.merge(authority_stats, left_on="authority",
                    right_index=True, how="left")
    out = out.merge(pair_stats, left_on=["company", "authority"],
                    right_index=True, how="left")
    out["company_cpv_count"] = out["company"].map(
        lambda c: len(company_cpv.get(c, set()))).astype(float)
    out["authority_cpv_count"] = out["authority"].map(
        lambda a: len(authority_cpv.get(a, set()))).astype(float)
    overlaps = []
    jaccards = []
    for company, authority in zip(out["company"], out["authority"]):
        c_cpv = company_cpv.get(company, set())
        a_cpv = authority_cpv.get(authority, set())
        overlap = len(c_cpv & a_cpv)
        union = len(c_cpv | a_cpv)
        overlaps.append(overlap)
        jaccards.append(overlap / union if union else 0.0)
    out["cpv_overlap_count"] = overlaps
    out["cpv_jaccard"] = jaccards
    out["company_recency_years"] = year - out["company_last_year"]
    out["pair_recency_years"] = year - out["pair_last_year"]
    out["pair_share"] = (
        out["pair_prior_contracts"] / out["authority_prior_contracts"])
    out["is_new_pair"] = (out["pair_prior_contracts"].fillna(0) == 0).astype(float)
    for f in FEATURES:
        out[f] = pd.to_numeric(out[f], errors="coerce").fillna(0.0)
    out.loc[out["company_recency_years"] <= 0, "company_recency_years"] = 99
    out.loc[out["pair_recency_years"] <= 0, "pair_recency_years"] = 99
    return out


def build_dataset(events: pd.DataFrame, *, years: tuple[int, ...] = (TRAIN_YEAR, TEST_YEAR),
                  max_neg_per_authority: int = 200) -> pd.DataFrame:
    frames = []
    for year in years:
        candidates = build_candidates(
            events, year, max_neg_per_authority=max_neg_per_authority)
        if candidates.empty:
            continue
        frames.append(add_features(candidates, events, year))
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def _metrics(y: np.ndarray, score: np.ndarray) -> dict[str, Any]:
    if len(y) == 0 or len(set(y.tolist())) < 2:
        return {"n": int(len(y)), "error": "single_class"}
    order = np.argsort(-score)
    k = max(1, int(len(y) * 0.10))
    top = y[order[:k]]
    prevalence = float(y.mean())
    top_mean = prevalence if float(np.ptp(score)) == 0.0 else float(top.mean())
    return {
        "n": int(len(y)),
        "prevalence": round(prevalence, 6),
        "pr_auc": round(float(average_precision_score(y, score)), 6),
        "roc_auc": round(float(roc_auc_score(y, score)), 6),
        "brier": round(float(brier_score_loss(y, np.clip(score, 0, 1))), 6),
        "precision_at_10pct": round(top_mean, 6),
        "lift_at_10pct": round(top_mean / prevalence, 3) if prevalence else None,
    }


def train_baseline(dataset: pd.DataFrame) -> dict[str, Any]:
    train = dataset[dataset["as_of_year"] == TRAIN_YEAR]
    test = dataset[dataset["as_of_year"] == TEST_YEAR]
    if train.empty or test.empty:
        return {"error": "missing_train_or_test", "train": len(train), "test": len(test)}
    x_train = train[FEATURES].astype(float)
    y_train = train["label"].astype(int).to_numpy()
    x_test = test[FEATURES].astype(float)
    y_test = test["label"].astype(int).to_numpy()
    rng = np.random.default_rng(42)
    order = rng.permutation(len(x_train))
    cut = int(len(order) * 0.8)
    fit_idx, cal_idx = order[:cut], order[cut:]
    base = HistGradientBoostingClassifier(
        max_iter=200, learning_rate=0.08, max_leaf_nodes=31,
        min_samples_leaf=40, random_state=42)
    base.fit(x_train.iloc[fit_idx], y_train[fit_idx])
    proba = base.predict_proba(x_test)[:, 1]
    calibrator = LogisticRegression(max_iter=1000)
    calibrator.fit(base.predict_proba(x_train.iloc[cal_idx])[:, 1].reshape(-1, 1),
                   y_train[cal_idx])
    proba_cal = calibrator.predict_proba(proba.reshape(-1, 1))[:, 1]
    logit = make_pipeline(
        StandardScaler(),
        LogisticRegression(max_iter=2000, C=0.5, random_state=42))
    logit.fit(x_train.iloc[fit_idx], y_train[fit_idx])
    proba_logit = logit.predict_proba(x_test)[:, 1]
    logit_calibrator = LogisticRegression(max_iter=1000)
    logit_calibrator.fit(
        logit.predict_proba(x_train.iloc[cal_idx])[:, 1].reshape(-1, 1),
        y_train[cal_idx])
    proba_logit_cal = logit_calibrator.predict_proba(
        proba_logit.reshape(-1, 1))[:, 1]
    rule = x_test["pair_prior_contracts"].to_numpy()
    random_score = np.full(len(y_test), float(y_train.mean()))
    new_mask = x_test["is_new_pair"].to_numpy() > 0.5
    repeat_mask = ~new_mask
    new_train_mask = x_train["is_new_pair"].to_numpy() > 0.5
    new_link_model = HistGradientBoostingClassifier(
        max_iter=200, learning_rate=0.08, max_leaf_nodes=31,
        min_samples_leaf=40, random_state=42)
    new_link_model.fit(x_train[new_train_mask], y_train[new_train_mask])
    new_proba = new_link_model.predict_proba(x_test[new_mask])[:, 1]
    result = {
        "target": TARGET,
        "train_year": TRAIN_YEAR,
        "test_year": TEST_YEAR,
        "features": FEATURES,
        "train": _metrics(y_train[fit_idx], base.predict_proba(x_train.iloc[fit_idx])[:, 1]),
        "test_model": _metrics(y_test, proba),
        "test_calibrated": _metrics(y_test, proba_cal),
        "test_logistic": _metrics(y_test, proba_logit),
        "test_logistic_calibrated": _metrics(y_test, proba_logit_cal),
        "calibration": {"method": "sigmoid", "holdout": 0.2,
                        "scope": "sampled_case_control"},
        "test_new_pairs": _metrics(y_test[new_mask], proba_cal[new_mask]),
        "test_new_link_model": _metrics(y_test[new_mask], new_proba),
        "test_new_link_logistic": _metrics(y_test[new_mask], proba_logit[new_mask]),
        "test_repeat_pairs": _metrics(y_test[repeat_mask], proba_cal[repeat_mask]),
        "test_prior_pair_rule": _metrics(y_test, rule),
        "test_prevalence_baseline": _metrics(y_test, random_score),
        "train_rows": int(len(train)),
        "test_rows": int(len(test)),
        "train_positive_rate": round(float(y_train.mean()), 6),
        "test_positive_rate": round(float(y_test.mean()), 6),
    }
    raw_brier = (result["test_model"].get("brier") or 1.0)
    cal_brier = (result["test_calibrated"].get("brier") or 1.0)
    base_brier = result["test_prevalence_baseline"].get("brier") or 0.0
    new_metrics = result["test_new_link_model"]
    logit_new = result["test_new_link_logistic"]
    better_new = (logit_new if (logit_new.get("pr_auc") or 0) >
                  (new_metrics.get("pr_auc") or 0) else new_metrics)
    new_prevalence = better_new.get("prevalence") or 0.0
    new_lift = better_new.get("lift_at_10pct") or 0.0
    result["new_link_ranking_gate"] = {
        "passed": bool(new_lift >= 1.5 and better_new.get("pr_auc", 0) > new_prevalence),
        "model": "logistic" if better_new is logit_new else "hist_gradient",
        "pr_auc": better_new.get("pr_auc"),
        "prevalence": new_prevalence,
        "lift_at_10pct": new_lift,
    }
    logit_brier = result["test_logistic"].get("brier") or 1.0
    logit_cal_brier = result["test_logistic_calibrated"].get("brier") or 1.0
    best_prob_brier = min(logit_brier, logit_cal_brier)
    result["probability_gate"] = {
        "passed": bool(best_prob_brier < raw_brier and best_prob_brier < base_brier),
        "model": "logistic_calibrated" if logit_cal_brier < logit_brier else "logistic",
        "logistic_brier": logit_brier,
        "logistic_calibrated_brier": logit_cal_brier,
        "raw_brier": raw_brier,
        "constant_brier": base_brier,
    }
    result["calibration_gate"] = {
        "passed": bool(cal_brier < raw_brier and cal_brier < base_brier),
        "raw_brier": raw_brier,
        "calibrated_brier": cal_brier,
        "constant_brier": base_brier,
    }
    result["decision_mode"] = "new_link_ranking"
    return result


def label_key(row: dict[str, Any]) -> str:
    import hashlib

    raw = f"{TARGET}|{row['as_of_year']}|{row['src']}|{row['dst']}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def to_docs(dataset: pd.DataFrame) -> list[dict[str, Any]]:
    docs = []
    for row in dataset.to_dict("records"):
        src = "company:" + str(row["company"])
        dst = "authority:" + str(row["authority"])
        doc = {
            "target": TARGET,
            "as_of_year": int(row["as_of_year"]),
            "src": src,
            "dst": dst,
            "label": int(row["label"]),
            "candidate_type": row["candidate_type"],
            "label_source": "kimdis_contracts",
            "features": {f: float(row[f]) for f in FEATURES},
            "split": "train" if int(row["as_of_year"]) == TRAIN_YEAR else "test",
            "dataset_version": "contract-labels-v1",
        }
        doc["label_key"] = label_key(doc)
        docs.append(doc)
    return docs
