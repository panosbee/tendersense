# TenderSense Unified Graph & Temporal Link Prediction

## Technical Whitepaper v1.0

**Date:** 2026-10-28  
**Status:** Internal technical report / Research Preview  
**Audience:** CTO, engineering, enterprise customers, investors, ML reviewers  
**Scope:** Greek public procurement, corporate ownership, market, intel and risk graphs

> **Scientific integrity statement**
>
> This document is not a peer-reviewed publication. It reports the system we built,
> the data we actually have, the validation we actually ran, and the claims we
> explicitly **cannot** make yet. The model is experimental. No calibrated
> probability is exposed to customers. Research Preview is rank-only.

---

## 1. Executive Summary

TenderSense started with several operational graphs:

- public procurement and contracts
- tender/CPV matching
- corporate ownership
- market relationships
- project lifecycle
- semantic relations
- dark/intel signals

Each graph answered a local question. None answered the customer question:

> «Τι σημαίνει αυτό για μένα, για την εταιρεία μου, για τον φορέα μου, για τον επόμενο διαγωνισμό;»

We built a **federated, temporal, evidence-first graph layer** over them:

- one canonical edge ledger
- one entity identity layer
- one temporal model
- one source-tier and epistemic-status model
- one prediction/validation pipeline
- one customer-facing evidence language

### Headline numbers (live, 2026-10-28)

| Metric | Value |
|---|---:|
| Unified edges | **1,271,176** raw / **1,271,159 public** |
| Org-scoped edges | **17** |
| Exact contract events | **652,443** |
| Temporal labels | **929,939** |
| 2024 labels | 199,964 |
| 2025 labels | 376,806 |
| 2026 labels | 353,169 |
| Tests | **1987 passed** |
| Health | **200** |

### Headline ML results

| Model / test | Result |
|---|---:|
| New-link logistic PR-AUC | **0.6046** |
| New-link lift@10% | **2.80x** |
| Overall logistic PR-AUC | **0.6455** |
| Overall logistic lift@10% | **2.47x** |
| Time-aware 2025H2 Brier | **0.1209** vs constant **0.1271** |
| 2026H1 validation Brier | **0.1464** vs constant **0.1527** |
| 2026H2 validation | **partial / fails** |
| Production-ready probability | **false** |

The system has a measurable ranking signal and a period-specific calibration path.
It does **not** yet have a production-grade, general-purpose calibrated
probability. That distinction is central to this document.

---

## 2. Problem Statement

### 2.1 The fragmentation problem

A Greek company appears in many places:

- VAT identity in GEMI
- contractor identity in KIMDIS
- awardee in Diavgeia/TED
- supplier in a tender
- owner/subsidiary in GEMI/GLEIF
- subject of a news or intel signal
- counterparty in a portfolio or credit exposure

Without a shared identity and temporal layer, each system creates its own
version of the same entity.

### 2.2 The customer problem

A match score, a graph visualization, or a list of contracts is not a decision.
The customer needs:

1. **Why** this item is relevant.
2. **What evidence** supports the relationship.
3. **What changed** and when.
4. **What is likely next** — only if the prediction has passed validation.
5. **What the system does not know** — abstention, not fabrication.

### 2.3 The scientific problem

The core scientific problem is **temporal, multi-relational link prediction under
partial observability**:

- entities are heterogeneous
- relations have different semantics
- data arrives with lag
- labels are sparse and delayed
- the base rate changes over time
- some graphs are exact, some are probabilistic, some are adversarial noise

A single static graph model is not enough. The system needs:

- temporal validity
- source reliability
- relation-specific semantics
- label provenance
- out-of-time evaluation
- explicit abstention

---

## 3. System Architecture

```text
Sources
  ├── iSupplies / Diavgeia / KIMDIS / KIMDIS OpenData / ESHDIS / TED
  ├── GEMI / GLEIF / FinancialFilings / XAA / Euro2day
  ├── FundSense / InvestSense / macro / sanctions
  └── Telegram / RSS / dark-adjacent OSINT
          │
          ▼
Source adapters + canonical identity
          │
          ▼
┌─────────────────────────────────────────────────────┐
│ Unified Graph Edge Ledger: graph_edges              │
│                                                     │
│ canonical endpoints                                 │
│ relation ontology                                   │
│ valid_from / valid_to / observed_at                 │
│ source_tier A/B/C/D                                 │
│ status observed/inferred/hypothesis/predicted       │
│ tenant_scope public/org                             │
└─────────────────────────────────────────────────────┘
          │
          ├── Graph APIs: edges / entity / path / quality
          ├── Evidence services: match / brief / module paths
          ├── Label builder: graph_labels
          ├── Model + calibrator: ml_models
          └── Feedback/outcome loop: graph_prediction_feedback
```

### 3.1 Design principle

**The graph is not the product. Evidence is the product.**

The graph is a substrate used to produce:

- evidence paths
- ranked candidates
- group-level explanations
- risk/ownership context
- intel/entity context

---

## 4. Data Layer

### 4.1 Live graph volume

| Domain | Edges |
|---|---:|
| Procurement | 717,606 |
| Market | 222,920 |
| Tender | 177,888 |
| Project | 118,058 |
| Semantic | 30,931 |
| Ownership | 3,307 |
| Intel | 466 |
| **Total** | **1,271,176** |

Public view: **1,271,159**. Org-scoped: **17**.

### 4.2 Temporal quality

| Temporal quality | Edges | Meaning |
|---|---:|---|
| Event | 861,296 | real source event date |
| Aggregate | 226,210 | period aggregate |
| Snapshot | 152,739 | current snapshot, not event time |
| Extraction | 30,931 | semantic extraction timestamp |
| **Total** | **1,271,176** | |

### 4.3 Contract graph

The contract graph is the strongest historical label source:

- **652,443** valid contract/company edges
- **633,042** source contracts with at least one contractor
- **6,766** invalid contractor VAT rows
- **6,745** unique quarantine records
- **1,890** duplicate contractor rows deduped
- **0** missing endpoints
- **0** duplicate `(contract, company)` current edges

Every valid contract edge carries:

- ADAM
- company VAT
- authority canonical ID
- CPV codes
- value
- contract signed date
- source tier A
- exact evidence

### 4.4 Data quality verification

`scripts/verify_graph_data.py` checks:

- full valid-pair match against source
- 2,000 sampled contract edges against KIMDIS
- 2,000 sampled label rows
- no recency leakage
- no invalid CPV negatives
- org isolation
- model artifact load / validation metadata / non-production status

**Latest result: `ok: true`.**

#### Bid-outcome integrity

The separate `bid_outcomes` collection was audited on 2026-10-29:
**253 rows total, 252 marked `demo: true`, 1 real outcome**. Demo rows are now
excluded from all win-rate benchmarks, supplier track records, monthly briefs
and playbook aggregates via `REAL_OUTCOMES_FILTER = {"demo": {"$ne": True}}`.
Consequence: a win/bid model is **not feasible** yet; the benchmark returns
`insufficient` and the health report raises `real_win_outcomes_below_threshold`.

Public participant extraction is the parallel path. On 2026-10-29:
**2,993 participant rows, 1,889 source groups, 343 multi-participant groups,
198 with a winner and 51 clean groups with named authority, winner VAT and
non-winner VAT.** After distinct-VAT dedupe, VAT-format/name repair and authority labels,
**51 clean groups** remain. Computing graph features directly gives **51 usable
groups**: diagnostic top-1 **66.7%**, top-3/top-5 **100%**. The agreed
actual-participant evaluation threshold is met; this remains diagnostic, not a
production probability. This is not a production claim; it is the
first actual-participant diagnostic. A shadow ledger (`win_shadow_predictions`)
now stores 135 candidate scores from these groups (top-1 66.7%, top-3 100%);
it is internal-only and not exposed as P(win).

### 4.5 Edge record schema

```text
graph_edges
├── edge_key            content-addressed identity
├── identity_key        source + canonical relation identity
├── canonical_key       cross-source canonical identity
├── src / dst           canonical entity IDs
├── src_type / dst_type
├── relation
├── domain              procurement | market | ownership | tender |
│                       project | semantic | intel
├── valid_from / valid_to
├── observed_at
├── temporal_quality    event | aggregate | snapshot | extraction
├── granularity         event | aggregate | snapshot | claim
├── source / source_id / source_url
├── source_tier         A | B | C | D
├── confidence
├── status              observed | inferred | hypothesis | predicted |
│                       human_verified | superseded
├── evidence[]
├── properties{}
├── tenant_scope        public | org
├── org_id
├── model / prompt_version
└── dataset_version
```

Snapshot/aggregate edges use a stable identity so content refresh replaces the
current row. Event edges retain content-versioned history. Semantic evidence
keeps its `source_id` so evidence is not silently collapsed.

---

## 5. Canonical Identity

### 5.1 Entity IDs

| Entity | Canonical key |
|---|---|
| Company | `company:<VAT>` |
| Authority | `authority:<canonical organization key>` |
| Tender | `tender:<source>:<source_id>` |
| Award | `award:<ADA>` |
| Contract | `contract:<ADAM>` |
| Project | `project:<key>` |
| Signal | `signal:<source>:<source_id>` |
| CPV | `cpv:<code>` |
| Organization | `entity:organization:<canonical_key>` |
| Person | `person:<key>` |

### 5.2 Relation ontology

Examples:

- Procurement: `PUBLISHED_BY`, `HAS_CPV`, `AWARDED_TO`, `FORMALIZED_BY`, `PAID_BY`
- Contract event: `AWARDED_CONTRACT_TO`
- Market: `SUPPLIED_TO`, `PARTNERED_WITH`, `CO_BID_WITH`
- Ownership: `SHAREHOLDER_OF`, `SUBSIDIARY_OF`, `CONTROLLED_BY`, `HAS_ROLE`
- Semantic: `PROCURES`, `SUPPLIES`, `FUNDED_BY`, `REGULATED_BY`, `LOCATED_IN`
- Intel: `MENTIONED_IN`, `SIGNAL_LINKED_TO_PROJECT`
- Project: `HAS_STAGE`, `HAS_DOCUMENT`

The ontology prevents the classic error of collapsing different meanings into
one generic `RELATED_TO` edge.

---

## 6. Temporal and Epistemic Model

### 6.1 Time

Every edge has:

- `valid_from`
- `valid_to`
- `observed_at`
- `temporal_quality`
- `granularity`

This allows:

- current-state queries
- as-of queries
- historical validation
- no future leakage
- correct 2024 → 2025 → 2026 splits

### 6.2 Epistemic status

| Status | Meaning |
|---|---|
| `observed` | source record exists |
| `inferred` | deterministic or semantic inference |
| `hypothesis` | unverified/LLM-assisted link |
| `human_verified` | human confirmed |
| `predicted` | model output |
| `superseded` | historical version |

Only `observed` and `human_verified` edges are valid for supervised labels.
LLM/OSINT output never becomes a fact silently.

---

## 7. Source Tiers

| Tier | Sources | Use |
|---|---|---|
| A | KIMDIS, Diavgeia, TED, GEMI, GLEIF, EU/UN/OFAC, Eurostat | exact/official evidence |
| B | structured commercial, financial filings, exchange data | strong structured evidence |
| C | media, Telegram, OSINT, dark-adjacent signals | weak signal / hypothesis |
| D | LLM-extracted semantic edges | candidate/evidence only |

This is why the system does not simply merge everything into one truth score.

---

## 8. Machine Learning Problem

### 8.1 Target

**Primary target:** `company → authority` future public contract award.

A pair `(company, authority, year)` is labeled:

- **1** if the company has at least one `AWARDED_CONTRACT_TO` edge to the authority in the target year
- **0** otherwise

This is a **link-prediction** target, not a generic company score.

### 8.2 Candidate generation

Positives:

- all company-authority pairs with a target-year contract

Negatives:

- **hard negatives:** prior relationship, no current contract
- **CPV negatives:** companies with CPV overlap with the authority, no current contract
- **random negatives:** background companies

The dataset is intentionally **case-control**, not a natural random sample.
This is stated explicitly because it changes how metrics must be interpreted.

### 8.3 Features (16)

- `company_prior_contracts`
- `company_prior_value`
- `company_prior_authorities`
- `company_cpv_count`
- `company_recency_years`
- `authority_prior_contracts`
- `authority_prior_value`
- `authority_prior_companies`
- `authority_cpv_count`
- `pair_prior_contracts`
- `pair_prior_value`
- `pair_recency_years`
- `pair_share`
- `cpv_overlap_count`
- `cpv_jaccard`
- `is_new_pair`

All features are computed from data **before** the target period.

### 8.4 Label volume

| Year | Positives | CPV negatives | Hard negatives | Random negatives |
|---|---:|---:|---:|---:|
| 2024 | 64,835 | 50,665 | 1,992 | 82,472 |
| 2025 | 124,034 | 148,241 | 16,107 | 88,424 |
| 2026 | 95,062 | 148,096 | 24,138 | 85,873 |

Total labels: **929,939**.

---

## 9. Models and Calibration

### 9.1 Models

We evaluated:

1. **HistGradientBoosting** — nonlinear baseline
2. **Regularized logistic regression** — stronger ranker and more stable
3. **Dedicated new-link logistic model** — separate model for `is_new_pair=1`

The calibrated artifact uses a logistic pipeline + a time-aware calibrator.

### 9.2 Evaluation protocol

- Train: 2024
- Calibration: 2025H1
- Test: 2025H2
- Next-period validation: 2026H1
- Partial next period: 2026H2

No random split. No future features. No post-hoc label leakage.

### 9.3 Metrics and leakage controls

Let \(y_i \in \{0,1\}\), \(p_i\) the predicted probability, and \(k\) the top
decile.

- Brier score: \( \frac{1}{N}\sum_i (p_i-y_i)^2 \)
- Precision@k: positive rate among the top \(k\) ranked candidates
- Lift@k: \( \text{Precision@k} / \text{prevalence} \)
- PR-AUC: area under the precision-recall curve
- Calibration: \( p_{cal} = \sigma(a \cdot \operatorname{logit}(p_{raw}) + b) \)

Leakage controls:

- features use only records with `valid_from < target_period_start`
- random splits are prohibited
- calibration is fit on 2025H1 and evaluated on 2025H2
- 2026H1 is a separate next-period validation
- target-year contract dates are never used as features
- no LLM-generated edge is used as a training label

### 9.4 Results

#### Ranking

| Model | PR-AUC | Lift@10% |
|---|---:|---:|
| HistGradient overall | 0.5034 | 1.77x |
| Logistic overall | **0.6455** | **2.47x** |
| Dedicated new-link logistic | **0.6046** | **2.80x** |
| Prior-pair rule | 0.4648 | 2.14x |
| Prevalence baseline | 0.3292 | 1.00x |

#### Calibration

| Period | Raw Brier | Calibrated Brier | Constant Brier | Gate |
|---|---:|---:|---:|---|
| 2025H2 | 0.3862 | **0.1209** | 0.1271 | PASS |
| 2026H1 | 0.4157 | **0.1464** | 0.1527 | PASS |
| 2026H2 partial | 0.4626 | 0.0874 | 0.0745 | FAIL / incomplete |

#### Segment validation (2026H1)

A read-only segment check (`scripts/segment_validate_graph.py`) evaluated the
same active artifact on 2026H1 without refitting. Overall H1 passes, but the
aggregate result hides material calibration failures: **717 segments checked,
659 failed the gate**. High-prevalence examples:

| Segment | n | Prevalence | Brier | Constant Brier | PR-AUC | Lift@10% | Gate |
|---|---:|---:|---:|---:|---:|---:|---|
| Ministry of National Defence | 3,339 | 62.7% | 0.345 | 0.234 | 0.628 | 1.01 | FAIL |
| Ministry of Culture | 1,768 | 59.8% | 0.333 | 0.240 | 0.593 | 1.00 | FAIL |
| Ministry of Citizen Protection | 1,295 | 68.5% | 0.377 | 0.216 | 0.692 | 1.09 | FAIL |
| CPV division 33 | 9,991 | 81.0% | 0.509 | 0.154 | 0.815 | 1.04 | FAIL |
| New pair | 270,419 | 8.5% | 0.086 | 0.078 | 0.253 | 3.73 | FAIL |
| Prior contracts 1–5 | 185,778 | 10.1% | 0.096 | 0.091 | 0.311 | 3.50 | FAIL |
| Prior contracts 6–20 | 72,719 | 19.2% | 0.144 | 0.155 | 0.422 | 2.92 | PASS |
| Prior contracts 0 | 26,933 | 30.2% | 0.203 | 0.211 | 0.462 | 1.79 | PASS |

Company-level segments (n=209–346) also failed the Brier gate. The pattern is
consistent: the calibrator was fitted on a lower-prevalence period and
under-predicts high-prevalence authorities/CPV divisions; within those
segments, lift is close to 1.0. The global H1 pass is dominated by the large
low-prevalence new-pair bucket.

This does **not** change the production decision. It strengthens it:

- rank-only preview remains the only allowed surface;
- no calibrated probability is exposed;
- segment-aware calibration (or segment-specific features) is required before
  any probability claim;
- the next validation must report overall **and** segment gates.

A follow-up diagnostic (`scripts/experiment_graph_repeat_rank.py`) tested
repeat-pair history as a within-authority ranking signal. On 2026H1, pair-prior
alone reached PR-AUC 0.504 / lift 3.45 (model: 0.385 / 2.78) and reduced
authority-segment failures from 609 to 529. But it was worse on the 2025H2
development period (PR-AUC 0.183 vs 0.292) and still failed calibration.
A fixed rank blend is therefore not stable enough to ship.

A second, stricter time-split experiment
(`scripts/experiment_hierarchical_rank.py`) trained a pair-level ranker on
2025H1 and combined it with prior authority/company rates:

| Period | Model | PR-AUC | Lift@10% | Rank-segment failures |
|---|---|---:|---:|---:|
| 2025H2 dev | active | 0.2917 | 2.335 | 240 / 683 |
| 2025H2 dev | hierarchical pair | 0.2590 | 2.041 | 244 / 683 |
| 2026H1 held-out | active | 0.3848 | 2.783 | 193 / 665 |
| 2026H1 held-out | hierarchical pair | **0.5851** | **3.56** | **3 / 665** |

The held-out gain is large, but the 2025H2 development period does **not**
confirm it. This is a promising signal, not a production model: the pair
ranker is rank-only, not probability-calibrated, and the period instability
must be resolved before promotion. No artifact was changed.

A fair split (`scripts/experiment_hierarchical_v3.py`: train 2024, calibrate
2025H1, test 2025H2 and 2026H1) gives a more credible read:

| Period | Candidate | PR-AUC | Lift@10% | Brier | Rank-segment failures | Brier-segment failures |
|---|---|---:|---:|---:|---:|---:|
| 2025H2 | active | 0.2917 | 2.335 | 0.1209 | 240 / 683 | 493 / 683 |
| 2025H2 | hierarchical | 0.2856 | 2.246 | **0.1199** | **211 / 683** | **435 / 683** |
| 2026H1 | active | 0.3848 | 2.783 | 0.1464 | 193 / 665 | 591 / 665 |
| 2026H1 | hierarchical | **0.4730** | **3.081** | **0.1265** | **98 / 665** | **363 / 665** |

The candidate improves calibration and segment breadth on both periods and
ranking on 2026H1, with a small 2025H2 ranking give-up. It is still not a
production model: 363/665 Brier segment gates fail and outcomes remain 0/50.

A cluster bootstrap over authorities confirms the period split:

| Period | PR-AUC diff (candidate − active), 95% CI | Candidate wins | Lift diff, 95% CI |
|---|---|---:|---:|
| 2025H2 | -0.012 to +0.002 | 7% | -0.169 to -0.020 |
| 2026H1 | **+0.071 to +0.108** | **100%** | **+0.215 to +0.408** |

The 2026H1 gain is robust in that period, but the 2025H2 result is not an
improvement. The candidate is stored but **not active**; another out-of-time
period (2026H2) and outcomes are required before promotion.

Segment-aware calibration was also tested
(`scripts/experiment_segment_calibration.py`): per-authority Platt calibrators
on 2025H1 improved 2026H1 Brier from 0.1464 to 0.1325, but **worsened 2025H2**
(0.1209 -> 0.1275), left 507/665 Brier segment failures, and lowered ranking
lift. A candidate-score + per-authority calibration variant was worse still
(2026H1 Brier 0.1380, 537/665 Brier failures). Neither is shipped.

A feature-redesign experiment (`scripts/experiment_feature_redesign.py`) added
within-authority pair rank/share, recency, tenure, activity and authority
concentration features. It did **not** improve ranking: 2026H1 PR-AUC 0.3726
vs active 0.3848, with 664/665 Brier segment failures and 184/665 rank
failures (active: 193/665). No artifact was changed. More feature layers on the
same target are not the answer.

A **public-data winner propensity** prototype
(`scripts/experiment_public_winner.py`) was built from contract events: one
winner and one negative company from the same CPV division per event, with
features from prior contracts. On a bounded 15% development sample:

| Period | PR-AUC | Brier | Top-1 event accuracy |
|---|---:|---:|---:|
| 2025H2 | 0.842 | 0.138 | 87.4% |
| 2026H1 | 0.825 | 0.170 | 85.9% |

This is a **proxy winner propensity** (winner versus a sampled same-CPV
company), not a personal bid-win probability. The 50/50 sampled prevalence
makes the Brier non-comparable to deployment prevalence, and negatives are not
real losing bidders. It is a promising signal, not a production artifact.

The full event-level batch (same methodology, no sampling) completed:

| Period | Events | PR-AUC | Brier | Top-1 event accuracy | Segments <60% | Segments <70% |
|---|---:|---:|---:|---:|---:|---:|
| 2025H2 | 334,138 | 0.8734 | 0.1321 | 90.6% | ? | ? |
| 2026H1 | 275,542 | 0.8618 | 0.1518 | **91.4%** | **0/582** | **1/582** |

The full batch confirms the prototype. It is still a **winner-vs-random-
same-CPV** proxy; the next validation must use realistic candidate sets
(all active suppliers for the CPV/authority), not one random negative, before
any customer-facing probability claim.

That realistic check was run (`scripts/experiment_public_winner_realistic.py`,
winner + 5 same-CPV candidates, 15% event sample):

| Period | Top-1 | Top-3 | Top-5 | PR-AUC | Segments <60% | Segments <70% |
|---|---:|---:|---:|---:|---:|---:|
| 2025H2 | 70.5% | 81.1% | 90.8% | 0.604 | ? | ? |
| 2026H1 | **61.8%** | **74.1%** | **88.2%** | 0.497 | **127/264** | **194/264** |

The 91% random-negative result does not survive realistic candidates. Top-5
is still useful for a rank-only shortlist, but top-1 is weak and segment
variance is high. Not a production model.

Adding **authority incumbents** to the candidate set (up to 3 prior winners,
then same-CPV companies) lowers it further:

| Period | Top-1 | Top-3 | Top-5 | PR-AUC | Segments <60% |
|---|---:|---:|---:|---:|---:|
| 2025H2 | 64.9% | 75.7% | 88.1% | 0.430 | ? |
| 2026H1 | **55.0%** | **67.4%** | **85.1%** | 0.248 | **192/264** |

This is the honest realistic number. A real bidder candidate set (actual
participants) is still missing; the model is not production-ready.

The partial 2026H2 readout (`scripts/evaluate_candidate_2026h2.py`, contracts
through the latest observation) does not change that:

| Model | PR-AUC | Lift@10% | Brier | Constant Brier | Rank failures | Brier failures |
|---|---:|---:|---:|---:|---:|---:|
| active | 0.1743 | 2.708 | 0.0874 | 0.0745 | 175/480 | 469/480 |
| hierarchical | 0.1752 | 2.572 | 0.0844 | 0.0745 | 184/480 | 420/480 |

The candidate is marginally better on PR-AUC/Brier breadth but still worse
than the constant Brier and slightly worse on rank-segment failures. H2 is
incomplete; no promotion.

#### Production gate

`production_ready = false`

Reasons:

- 2026H2 is incomplete because the period is not finished.
- Complete folds exist for 2025H2 (test) and 2026H1 (next-period validation),
  but the current decision period 2026H2 is incomplete.
- The policy requires a complete current period and consecutive validated passes.
- Segment calibration fails in high-prevalence authorities/CPV divisions;
  aggregate Brier alone is not sufficient.
- A partial period is never promoted.

---

## 10. What the Model Does Not Claim

The system does **not** claim:

- causal effect
- export restrictions
- future stock prices
- credit ratings
- legal outcomes
- that a ranked candidate will certainly become a contract
- that an LLM-generated edge is a fact

It claims a **ranked, evidence-backed candidate** with an explicit disclaimer.

---

## 11. Product Integration

### 11.1 `/graph`

Shows:

- unified edge quality
- entity neighbor evidence
- path finder
- Group Intelligence Brief
- Research Preview
- model status

The legacy project graph remains as a secondary view.

### 11.2 Group Intelligence Brief

Customer-facing evidence from the organization’s portfolio/group:

- company count
- public contract count/value
- observed contract period and yearly breakdown
- top authority concentration, presented as concentration risk
- shared CPV
- recent contract

**Scope and periods.** The brief aggregates only public-contract edges
(`AWARDED_CONTRACT_TO`) derived from ΚΗΜΔΗΣ/Διαύγεια records. It is not total
turnover, not private-sector activity and not a credit or investment assessment.
The live periods are wider than 2024–2026:

| Group | Companies | Public contracts | Public value | Observed period | Top authority | Share |
|---|---:|---:|---:|---|---|---:|
| Space Hellas | 5 | 680 | €1,511.8M | 2020-12-10 – 2026-10-23 | Ministry of Citizen Protection | 47.3% |
| Ideal Holdings | 7 | 334 | €473.1M | 2021-05-27 – 2026-10-24 | ΗΔΙΚΑ | 47.8% |

For the narrower 2024–2026 window:

- **Space Hellas:** 647 contracts, **€1,193.1M**.
- **Ideal Holdings:** 327 contracts, **€441.9M**.

So the correct customer statement for Ideal is: “**€473M είναι οι δημόσιες
συμβάσεις του ομίλου από το 2021 έως τον Οκτώβριο 2026, από ΚΗΜΔΗΣ/Διαύγεια·
€442M εξ αυτών αφορούν το 2024–2026. Δεν περιλαμβάνονται ιδιωτικές
δραστηριότητες (Attica, Μπάρμπα Στάθης) ούτε συνολικός τζίρος.**”

**Do not compare the raw totals as a size ranking.** Space Hellas is a
public-sector-heavy integrator; Ideal Holdings is diversified and most of its
revenue is private. The numbers measure different public footprints, not
overall company size. Present them as “public footprint and room to expand”,
not “Space is three times bigger”.

**Concentration is a risk finding, not a strength.** Ideal’s 47.8% and Space’s
47.3% mean that nearly half of the measured public value comes from one
authority. The brief labels this “Ρίσκο συγκέντρωσης” and states that it is
dependence on one buyer — a risk signal that also identifies where
diversification is possible.

### 11.3 Matches

`Unified Graph Evidence`:

- authority history
- same/related CPV
- prior incumbents
- values and dates
- exact-evidence disclaimer

### 11.4 Opportunities

Graph evidence line:

- authority contracts
- related CPV contracts
- top incumbent

### 11.5 Radar

Signal → project paths:

- `signal → SIGNAL_LINKED_TO_PROJECT → project`
- source tier and status

### 11.6 Risk

Monitored company paths:

- ownership path
- contract path
- public/book exposure context

### 11.7 Intel / Dark Room

- signal → entity (`MENTIONED_IN`)
- source tier C
- `observed` vs `hypothesis`
- no raw signal treated as verified fact
- **Competition evidence** card from `tender_participants`: participant
  count, winners, names and AΔA where a mapped public document exists.
  Read-only/evidence-locked; empty when no mapped group, never imputed.

### 11.8 Capabilities

`/capabilities` is now present in the Enterprise+ advisor TenderSense menu.
Verified on both Space and Ideal.

### 11.9 Research Preview

- only Space/Ideal by org allowlist
- rank-only
- no numeric probability
- disclaimer
- feedback capture
- shadow prediction ledger: top-10 preview candidates logged per company/
  authority/day with model version and rank; daily `graph_outcomes` resolves
  later contracts after grace/horizon
- ledger readiness is reported separately from user feedback
- kill switch
- `production_ready=false`

### 11.10 Kalchas / agent

Kalchas is the in-product assistant (panel and `/chat`). The unified graph is
part of its live tool surface, not prompt-only memory:

- Tool `unified_graph` with operations:
  `quality`, `entity`, `path`, `brief`, `model`, `outcomes`, `preview`.
- Read-only, user/org-scoped where applicable; no graph mutation or automated
  decision. Preview is additionally allowlist-gated.
- System prompt states the additive-federation semantics, Group Brief scope
  and period caveats, concentration-as-risk rule, `production_ready=false`,
  rank-only Research Preview and 0/50 outcome readiness.
- `system_manifest` exposes `/graph`, `/capabilities`, the new tool and the
  28–29/10 changelog, so Kalchas can answer “τι άλλαξε στο σύστημα;” from the
  live registry.
- `kalchas_snapshot` remains the entry point for daily reports/findings; the
  unified graph is the deeper evidence layer. If a path or evidence item does
  not exist, Kalchas must say so rather than infer it.

### 11.11 Internal model health

Admin-only `GET /api/graph/unified/model/health` and a weekly Monday 06:00
scheduler job produce a persisted `graph_model_health_reports` snapshot:
active and candidate versions, feedback/ledger readiness, real-vs-demo bid
outcomes, latest segment validation, candidate/bootstrap summaries and
explicit promotion blockers. The report is internal; it never exposes
artifact bytes or customer data. Live status is red while segment failures,
<50 resolved outcomes, only 1 real bid outcome and the incomplete 2026H2
block promotion.

### 11.12 Win Intelligence (tender tab)

Rank-only customer surface on tender detail:

- competition count/winners from public participant evidence,
- likely winners from authority history (contracts/value/last),
- authority CPV profile,
- personal match score/status where available,
- explicit disclaimer: no personal P(win), no guarantee, no automated decision.

This is live with the current system; it does not require the experimental
probability model.

### 11.13 InvestSense Public Exposure 360

Company drawer in InvestSense now includes public-contract exposure:

- contracts/value/authority count,
- top authorities and share,
- CPV families and yearly trend,
- concentration risk flag,
- explicit scope: public contracts only, not turnover/private activity.

The endpoint is `/api/investsense/companies/{key}/public-exposure`. It is
evidence-only and read-only; it does not claim personal win probability.

### 11.14 Risk Workspace public diagnostic

The Risk Workspace remains a **book-exposure ledger**. Ideal has zero
`invest_exposures`, so book KPIs/limits are correctly zero. A separate
`public_exposure` object is computed from the portfolio/group public contracts;
when book is empty, the Group?sector heatmap falls back to public CPV families
and is labelled diagnostic, not book exposure. Book exposure still requires
manual/CSV import.

---

## 12. Customer-Visible Difference

### Before

- a match score
- a project-only graph
- generic explanations
- no group-level evidence
- no cross-module evidence path
- no prediction surface

### Now

- **why** a match exists
- authority/CPV/incumbent evidence
- group-level contract footprint
- signal → project path
- ownership/contract path
- intel signal → entity path
- research-preview candidate ranking
- feedback/outcome capture

The user is not asked to interpret a node-link diagram. The user is given
evidence statements with dates, amounts, authorities, CPVs and sources.

---

## 13. Security, Privacy, Governance

- Tenant isolation by `org_id`; public vs org-scoped edges.
- 17 org-scoped edges excluded from public graph queries.
- No raw dark-web data exposed to tenant users.
- Source tiers prevent OSINT from becoming fact.
- Human approval remains mandatory for high-impact actions.
- Prediction artifact stored in Mongo with `production_ready=false`.
- Model status endpoint returns metadata only, never artifact bytes.
- Research Preview is allowlisted and can be disabled globally.
- No automated legal, sanctions or investment decision.

---

## 14. Threats to Validity

### 14.1 Construct validity

`company → authority` contract award is not the same as “economic success” or
“creditworthiness.” It is a public-procurement relationship target.

### 14.2 Internal validity

- Case-control sampling changes prevalence.
- Candidate generation choices affect measured lift.
- CPV division fallback can introduce related-but-not-identical evidence.
- Entity resolution errors can create false links.

### 14.3 External validity

- Greek public procurement is not the whole economy.
- 2024 → 2026 is a short window.
- Source coverage changes over time.
- The model is trained on public contracts, not private financials.

### 14.4 Temporal validity

- 2026H2 is incomplete.
- A period-specific calibrator does not automatically transfer to a new regime.
- `production_ready` stays false until a full subsequent period passes.

### 14.5 Causal validity

Link prediction is not causal inference. A ranked edge is not evidence that one
event caused another.

---

## 15. Reproducibility

### 15.1 Build graph

```bash
python scripts/build_unified_graph.py --dry-run --limit 3
python scripts/build_unified_graph.py --rebuild
```

### 15.2 Build labels

```bash
python scripts/build_graph_labels.py --write --build-only --years 2024,2025,2026
```

`--reset` drops only the derived `graph_labels` collection; source graphs are
not modified.

### 15.3 Train and calibrate

```bash
python scripts/train_graph_labels.py --write
python scripts/calibrate_graph_time.py
python scripts/validate_graph_model.py
python scripts/segment_validate_graph.py
python scripts/experiment_graph_repeat_rank.py
python scripts/experiment_hierarchical_rank.py
python scripts/experiment_hierarchical_v2.py
python scripts/experiment_hierarchical_v3.py --save-candidate
python scripts/bootstrap_hierarchical_candidate.py
python scripts/evaluate_candidate_2026h2.py
python scripts/experiment_segment_calibration.py
python scripts/experiment_candidate_segment_cal.py
python scripts/experiment_feature_redesign.py
python scripts/experiment_public_winner.py
python scripts/experiment_public_winner_realistic.py
python scripts/experiment_public_winner_realistic.py --incumbents
```

### 15.4 Verify data

```bash
python scripts/verify_graph_data.py
python -m pytest -q
```

### 15.5 Artifact

- Collection: `ml_models`
- Version: `graph-link-20261028T172645Z`
- Status: `validated_experimental`
- `production_ready: false`
- Features: 16
- Validation history: 2026H1 PASS
- Segment validation: overall PASS; high-prevalence authority/CPV segments FAIL
- Production gate: false — 2026H2 incomplete + segment calibration
- Candidate artifact: `graph-hier-20261029T133808Z`
  (`kind=graph_contract_link_hierarchical`, `active=false`,
  `status=candidate_experimental`, `production_ready=false`)
- Candidate validation: 2025H2 and 2026H1 time-split; not promoted

---

## 16. Roadmap

1. Collect Research Preview feedback from Space/Ideal.
2. Resolve outcomes after grace/horizon:
   - 30-day grace
   - 180-day horizon
   - `hit` / `miss` only from real future contracts.
   - Daily scheduler job `graph_outcomes` runs `resolve()` and logs readiness;
     admin `POST /outcomes/resolve` remains the manual fallback.
3. Reach n≥50 resolved outcomes.
4. Recalibrate with segment-aware calibration or segment-specific features;
   require overall and per-authority/per-CPV/per-company gates.
5. Validate on a complete 2026H2.
6. Require a second consecutive validation pass.
7. Manual promotion of `production_ready`.
8. Integrate evidence into deeper Opportunities/Radar/Risk workflows.
9. Add macro/politics datasets only after the baseline calibration gate passes:
   - GDELT
   - Harvard Atlas / trade data
   - WITS/WTO/Global Trade Alert
   - MITRE ATT&CK with assessed, not factual, country attribution.

---

## 17. Scientific Contribution

The contribution is not “another graph dashboard.”

It is a reproducible pattern for **evidence-first multi-relational prediction**:

1. Preserve domain semantics instead of merging everything into one generic edge.
2. Make time and provenance first-class.
3. Use source tiers and epistemic status.
4. Build labels from exact observed events, not LLM text.
5. Evaluate out-of-time, not randomly.
6. Separate ranking quality from probability calibration.
7. Gate production promotion on a future period and explicit abstention.
8. Expose evidence paths to the customer, not graph spaghetti.

The empirical finding is equally important:

> A strong ranking signal can coexist with a failed calendar-year probability
> gate. That is not a failure of the graph; it is a failure of naive calibration.
> Time-aware calibration can pass, but only with rolling validation.

---

## 18. Appendix A — API Surface

| Endpoint | Purpose |
|---|---|
| `GET /api/graph/unified/edges` | current/as-of edges |
| `GET /api/graph/unified/entity/{id}` | entity neighbors |
| `GET /api/graph/unified/path` | path between entities |
| `GET /api/graph/unified/quality` | cached quality stats |
| `GET /api/graph/unified/brief` | group intelligence brief |
| `GET /api/graph/unified/model` | model status |
| `GET /api/graph/unified/model/health` | admin-only weekly model-health snapshot |
| `GET /api/graph/unified/preview` | research-preview ranking |
| `POST /api/graph/unified/preview/feedback` | preview feedback |
| `POST /api/graph/unified/evidence/feedback` | evidence feedback |
| `GET /api/graph/unified/outcomes/readiness` | outcome readiness |
| `POST /api/graph/unified/outcomes/resolve` | admin-only manual outcome resolution; daily `graph_outcomes` scheduler job also runs it |

---

## 19. Appendix B — Commands and Tests

- Full suite: **1987 passed**
- Health: **200**
- Live trial checks: Space/Ideal `/graph` 200, unified quality, Group Brief, preview, 0 page errors
- Data verification: `ok: true`
- 652,443 valid contract pairs exact
- 2,000 sampled edges exact
- 2,000 label samples exact
- 0 recency leakage
- 0 bad CPV negatives
- 17 org edges isolated

---

## 20. Appendix C — Glossary

- **Edge ledger:** federated, rebuildable store of graph relationships.
- **Event edge:** relationship with a real source event date.
- **Aggregate edge:** summarized relationship, not a single event.
- **Snapshot edge:** current-state relationship, not historical event time.
- **Source tier:** reliability classification A–D.
- **Epistemic status:** observed/inferred/hypothesis/predicted/human_verified.
- **Case-control:** positives plus sampled negatives; not natural prevalence.
- **PR-AUC:** precision-recall area under curve; useful for rare positives.
- **Lift@10%:** precision in top decile divided by prevalence.
- **Brier:** mean squared error of probabilities; lower is better.
- **Production gate:** policy that blocks promotion until complete future validation.
- **Research Preview:** rank-only, disclaimed, non-production customer surface.

---

## 21. Final Statement

The system now has:

- a real unified graph
- a real temporal evidence layer
- real labels from exact public contracts
- a measurable ranking signal
- a time-aware calibrated path
- a next-period validation gate
- live customer evidence in Matches, Opportunities, Radar, Risk, Intel and Graph
- a feedback/outcome loop

It does **not** yet have a general production calibrated probability.

That is the honest boundary:

> **Evidence is live. Ranking is live. Calibration is period-specific. Production probability is not claimed.**

This is the difference the customer can see today: not a graph, not a black-box
score, but a traceable answer to **“why does this matter, and what supports it?”**
