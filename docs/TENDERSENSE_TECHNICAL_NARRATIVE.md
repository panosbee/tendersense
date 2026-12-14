# TenderSense: An Evidence-First Decision Intelligence Platform

**Technical narrative, architecture, and objective uniqueness**

Status date: **31 October 2026**  
Purpose: explain what TenderSense actually is, what is genuinely differentiated, what is still research, and exactly how the P(win) machinery works even though it is deliberately not exposed as a production probability.

---

## 1. The thesis

TenderSense is not a tender aggregator with a chatbot bolted on. It is an attempt to build something rarer: an **evidence-first decision layer for public procurement and company intelligence**, where every important claim can be traced back to a source, a time, a relationship and a human decision.

The core architectural bet is simple:

> **LLMs can propose, graph and rules can verify, and humans must decide.**

That sentence is easy to say and difficult to implement. Most AI products reverse it: the model decides, a citation is added afterwards, and the user is asked to trust a polished answer. TenderSense does the opposite. It starts from deterministic primary records — contracts, tenders, payments, company ownership, project stages — then builds a federation of evidence on top. LLMs are used where language is ambiguous, but they are fenced by evidence locks, status tiers, source tiers, confidence bands and human review.

The platform therefore has two identities:

1. **A procurement operating system** that crawls, indexes, matches, explains and monitors opportunities.
2. **A research-grade intelligence laboratory** that tests whether procurement history can support link prediction, winner propensity, cross-domain exposure and calibrated risk — while refusing to call an experiment a production answer.

The second identity is where most of the technical originality lives. The first identity is what customers can use today.

---

## 2. What the platform is — and what it is not

TenderSense is:

- a FastAPI application with a static frontend, MongoDB as source of truth, Qdrant for vector retrieval, a local AI sidecar for embedding/reranking/NER, and a hosted LLM for adjudication and synthesis;
- a multi-source ingestion system for iSupplies, Diavgeia, KIMDIS, ESIDIS, TED, funding calls, pre-tender signals, market data, GDELT events, GDELT GKG and other public signals;
- a matching engine that combines semantic retrieval, local reranking, CPV logic, keyword morphology and an LLM compatibility gate;
- a unified graph that federates contract, market, tender, ownership, project, semantic and signal edges;
- a model-governance environment with time-aware validation, segment gates, shadow ledgers and explicit production blockers;
- a human-in-the-loop agent environment with 89 tools, authority-mode restrictions and evidence-gated events;
- an Intel layer that separates deterministic evidence from research inference and labels the difference.

It is not:

- a graph database with Cypher or message-passing GNNs;
- a system that lets an LLM write facts directly into the graph;
- a production P(win) product;
- a system that makes automated bid, legal, credit or procurement decisions;
- a guarantee that a company will win a tender;
- a fully HA, multi-region platform. It is a single-host production system with backup and restore discipline, not a hyperscaler architecture.

The distinction matters. The most credible technical story is not “we have a magic model.” It is “we have built the evidence and governance substrate that makes models auditable — and we know exactly which models are not ready.”

---

## 3. System anatomy

### 3.1 Runtime topology

The platform is a collection of specialized processes around one durable data plane:

| Service | Role |
|---|---|
| `tendersense` | Main web/API pool, 3 workers |
| `tendersense-2` | Second web/API pool, 6 workers |
| `tendersense-scheduler` | Single scheduler owner for periodic jobs |
| `tendersense-collector` | Heavy analytics, graph, backfill and discovery work |
| `tendersense-matcher` | Continuous crawler/match queue drain |
| `tendersense-heavy` | Separate rematch/LLM lane |
| `tendersense-ai` | Local embeddings, reranker and NER on loopback |
| MongoDB | Source of truth, queues, leases, ledgers |
| Qdrant | Vector indexes for products, tenders, chunks, CPVs and pre-tender documents |

MongoDB is also the queue system. There is no Redis or Kafka. That is a deliberate trade-off: operational simplicity and a single durable source of truth, at the cost of needing careful claim/lease design. The platform implements per-row claims with TTLs, heartbeats, quarantine and startup recovery rather than pretending that a scheduler alone is a job queue.

### 3.2 The data plane

The ingestion surface is broader than a typical tender SaaS:

- iSupplies authority portals;
- Diavgeia decisions;
- KIMDIS notices, contracts, payments and auctions;
- ESIDIS notices;
- TED notices;
- funding calls;
- pre-tender signals;
- authority site-watch changes;
- market and company data;
- GDELT Events and GDELT GKG;
- Euro2day, XA announcements, Eurostat, Telegram and cyber sources;
- optional dark-signal collection, isolated from verified data.

Each source has a different temporal meaning. A contract is an event. A market graph is an aggregate. A company ownership record is a snapshot. A GDELT event is geo-temporal context. A semantic extraction is a claim. TenderSense models this explicitly rather than flattening everything into “records.”

The ingestion pipeline is intentionally two-phase:

```
crawl → upsert tender → index queue → match queue
```

The crawl does not perform expensive matching inline. It enqueues changed tenders, and a separate matcher drains the queue. This is why the platform can survive large KIMDIS or iSupplies sweeps without letting a 30-minute HTTP request become a 30-minute AI job.

### 3.3 The matching engine

The matching engine is a hybrid, not a single model:

1. **Retrieval**: multilingual E5 embeddings over catalog products and tenders.
2. **Local reranking**: BGE reranker over the top candidates.
3. **Deterministic scoring**: embedding similarity, rerank score, keyword score, CPV depth, calibrated AI confidence.
4. **LLM gate**: a compatibility judgment with a strict rejection threshold.
5. **Two-pass escalation**: ambiguous cases go to a review board.
6. **Deterministic persistence gate**: the AI cannot rescue a candidate whose deterministic ceiling is below the user threshold.

The scoring formula is transparent:

```text
final = 0.15*embed
      + 0.15*rerank
      + 0.20*keyword
      + 0.25*CPV
      + 0.25*calibrated_AI_confidence
```

When CPV is missing, the weights renormalize. A concept-overlap term is applied only when concept overlap exists. The minimum persisted score is 0.45. This is not a “magic relevance score”; it is an engineered ensemble with explicit weights and thresholds.

The important philosophical point is that the **LLM is not the final authority**. It can reject, and it can support, but it cannot by itself push a weak deterministic candidate over the line when `require_deterministic_support` is enabled.

---

## 4. The Unified Graph

### 4.1 A federation, not a replacement

The graph is the most misunderstood part of the platform. It is not a graph database and not a monolithic knowledge graph. It is an **additive, rebuildable federation index** over source collections:

- contracts;
- chain edges;
- market graph edges;
- tender graph edges;
- semantic extraction edges;
- ownership/group edges;
- dark and investment signal edges;
- project stage/document edges.

The source collections remain the systems of record. The unified graph is a lens over them, with a common schema and a common evidence vocabulary. If the graph is deleted, it can be rebuilt. That is a deliberate property: the graph is not allowed to become an un-auditable second database.

The latest documented full snapshot contains **1,271,176 edges**:

| Domain | Edges |
|---|---:|
| Procurement | 717,606 |
| Market | 222,920 |
| Tender | 177,888 |
| Project | 118,058 |
| Semantic | 30,931 |
| Ownership | 3,307 |
| Intel | 466 |

Of these, **1,271,159 are public** and **17 are org-scoped**. The graph has **0 missing endpoints**. The contract subgraph contains **652,443** valid `AWARDED_CONTRACT_TO` company-contract pairs, built from **633,042** contracts with at least one valid contractor, with **6,766** invalid contractor VAT rows quarantined and **1,890** duplicate contractor rows removed.

### 4.2 Nodes and edge grammar

Nodes are canonical strings, not separate documents:

- `company:<VAT>`
- `authority:<key>`
- `tender:<source>:<source_id>`
- `cpv:<digits>`
- `entity:<type>:<key>`
- `signal:<source>:<source_id>`
- `project:<key>`
- `group:<VAT or org:...>`

The edge record carries more than `src`/`dst`:

- relation and domain;
- source and source ID;
- source tier A/B/C/D;
- `valid_from` / `valid_to`;
- `observed_at`;
- temporal quality: event, aggregate, snapshot, extraction, unknown;
- granularity: event, aggregate, snapshot, claim;
- confidence;
- epistemic status: observed, inferred, predicted, hypothesis, human_verified, superseded;
- tenant scope and org ID;
- structured evidence;
- method, model, prompt version;
- identity and content hashes.

This is where the platform departs from ordinary “knowledge graph” marketing. The edge itself encodes **how it knows what it knows**. A contract edge is not the same kind of object as an LLM-extracted semantic edge, even if both connect a company to an authority. The graph refuses to flatten them into one truth.

### 4.3 Identity and temporal semantics

The schema computes four keys:

- `identity_key`: source-aware identity over domain, endpoints, relation, granularity, source, tenant and time bucket;
- `canonical_key`: cross-source identity without the source;
- `content_hash`: content hash excluding observation time;
- `edge_key`: identity plus content for events, identity alone for snapshots.

The consequence is important:

- **Snapshot and aggregate edges are stable**: a refresh replaces the current row.
- **Event edges are content-versioned**: a changed event creates a new edge.
- **Semantic evidence is not silently collapsed** into a generic canonical edge.

The temporal model is designed for as-of queries: current edges must have no `valid_to` and must not be superseded; historical queries can constrain observation and validity windows. The intent is bitemporal reasoning — when did we observe it, and when was it true?

### 4.4 Adapters and evidence tiers

Each source has a pure adapter:

| Adapter | What it means | Typical tier |
|---|---|---|
| `from_contract` | Exact KIMDIS contract award | A |
| `from_chain` | Materialized tender chain | A |
| `from_market` | Market graph aggregate | A |
| `from_tender` | CPV-aware tender similarity | A |
| `from_semantic` | LLM-extracted relation with quote | D |
| `from_group` | Verified or declared ownership | A/B |
| `from_dark` | OSINT mention | C |
| `from_invest_signal` | Investment signal linked to project | B/C |
| `from_project` | Project stage or document | A |

The strongest LLM-safety pattern is the semantic extractor. It only accepts a relation if:

1. endpoints are from the supplied entity list;
2. the relation is allowed;
3. endpoint types match the relation rules;
4. a verbatim quote exists in the normalized document text;
5. duplicates are removed.

That is a **deterministic evidence lock around a probabilistic extractor**. It is a meaningful architectural pattern, not a prompt trick.

### 4.5 What the graph does not do

The graph is not a GNN. It does not learn node embeddings through message passing. Its ML layer is **tabular link prediction over graph-derived pair features**. It has no per-edge human review lifecycle in the unified ledger; human review exists upstream for ownership, TED and project links. It does not fully enforce the relation endpoint ontology. It does not always set `valid_to` or `superseded_by`, because the unified builder overwrites snapshots and does not implement close-and-append for every relation.

Those are real gaps. The correct claim is not “we have solved knowledge graphs.” The correct claim is “we have built a disciplined federation index with better provenance than a typical graph product, and we know where its semantics are still incomplete.”

---

## 5. Graph ML: what the model actually predicts

### 5.1 The target

The active graph model does **not** predict “will this company win this tender.” It predicts a narrower, cleaner target:

> **Will a company have at least one public contract with an authority in a target year?**

The label table is built from exact `AWARDED_CONTRACT_TO` event edges. The target is `company_authority_contract`. A training row is a `(company, authority, year)` candidate with a binary label.

This distinction is essential. A company-authority link model can learn persistent procurement relationships: incumbency, CPV fit, authority concentration, prior contracts. It cannot, by itself, learn the conditional probability that a specific bid wins against a specific competitor set at a specific price.

### 5.2 Label construction

The label factory is one of the strongest parts of the platform.

For each target year:

- **Positives**: every company-authority pair with a contract in that year.
- **Hard negatives**: pairs with a prior contract in the previous two years but no contract in the target year, capped per authority.
- **CPV negatives**: companies with CPV overlap with the authority’s prior CPVs, but no target-year contract.
- **Random negatives**: random companies from the company universe.

The dataset is case-control by design. It is not natural prevalence. The latest documented label population is **929,939 rows**:

| Year | Positives | CPV negatives | Hard negatives | Random negatives | Total |
|---|---:|---:|---:|---:|---:|
| 2024 | 64,835 | 50,665 | 1,992 | 82,472 | 199,964 |
| 2025 | 124,034 | 148,241 | 16,107 | 88,424 | 376,806 |
| 2026 | 95,062 | 148,096 | 24,138 | 85,873 | 353,169 |

Because it is case-control, PR-AUC and lift are useful for ranking experiments, but they are not deployment prevalence. This is stated repeatedly in the model documentation, and it is the right way to present it.

### 5.3 Features

The model uses 16 features, all computed from records strictly before the target year:

- company prior contracts and value;
- company prior authorities;
- company CPV count;
- company recency;
- authority prior contracts and value;
- authority prior companies;
- authority CPV count;
- pair prior contracts and value;
- pair recency;
- pair share;
- CPV overlap count and Jaccard;
- new-pair indicator.

The feature set is deliberately interpretable. It encodes a hypothesis: procurement is relationship-heavy, CPV-constrained and recency-sensitive. There is no black-box embedding of the graph. That makes the model easier to audit and easier to challenge.

### 5.4 Training and gates

The baseline experiment trains on 2024, tests on 2025, and compares:

- HistGradientBoosting;
- logistic regression;
- a dedicated new-link model;
- prior-pair rule;
- constant prevalence.

The documented case-control results are:

| Model | PR-AUC | Lift@10% |
|---|---:|---:|
| HistGradient overall | 0.5034 | 1.77x |
| Logistic overall | 0.6455 | 2.47x |
| New-link logistic | 0.6046 | 2.80x |
| Prior-pair rule | 0.4648 | 2.14x |
| Prevalence baseline | 0.3292 | 1.00x |

The ranking gate passes. The probability gate fails. That is why the baseline decision mode is **rank-only**, not probability.

The active artifact uses a time-aware design:

- train 2024;
- calibrate 2025H1;
- test 2025H2 and 2026H1;
- Platt calibration;
- 2025H2 calibrated Brier 0.1209 vs constant 0.1271;
- 2026H1 calibrated Brier 0.1464 vs constant 0.1527;
- 2026H2 partial fails: 0.0874 calibrated vs 0.0745 constant.

The active model is `graph-link-20261028T172645Z`, status `validated_experimental`, **production_ready=false**.

### 5.5 The candidate model

The hierarchical candidate is a serious experiment, not a marketing claim:

- pair logistic model;
- authority prior rate;
- company prior rate;
- hierarchical calibration.

On 2026H1 it improves PR-AUC from 0.3848 to 0.4730, lift from 2.783 to 3.081, and Brier from 0.1464 to 0.1265. On 2025H2 it gives up a little ranking. Cluster bootstrap over authorities shows a 2026H1 PR-AUC improvement confidence interval of +0.071 to +0.108, with the candidate winning 100% of bootstrap samples. The candidate is not promoted because 2026H2 is incomplete and it still fails the constant-Brier baseline.

### 5.6 Segment validation: the most honest number in the platform

An overall metric can hide failure. The platform runs segment validation across 717 segments.

- **659 of 717 segments fail** the 2026H1 gate.
- High-prevalence authorities fail badly.
- Ministry of National Defence: prevalence 62.7%, Brier 0.345 vs constant 0.234, lift 1.01.
- Ministry of Culture: prevalence 59.8%, Brier 0.333 vs constant 0.240, lift 1.00.
- CPV division 33: prevalence 81.0%, Brier 0.509 vs constant 0.154, lift 1.04.
- New pairs: lift 3.73 but Brier 0.086 vs constant 0.078 — ranking signal, not calibrated probability.

This is the single most important technical honesty signal in the platform. A vendor would hide this table. TenderSense keeps it as a production blocker. It says: the global model can rank, but it does not calibrate across the segments that matter.

### 5.7 The P(win) question

There is no production P(win) model. That statement is precise, not rhetorical.

The platform contains **several different mechanisms** that are colloquially called “P(win).” They must not be conflated:

1. **Company-authority link propensity** — the active graph model. It ranks likely future authority relationships. It is not a bid-win probability.
2. **Bayesian CPV-family posterior** — `posterior_win_probability(wins, trials)` with a Beta(1,1) prior, used in opportunity value. It requires at least 5 real outcomes in the CPV family; currently the real outcome count is nowhere near that.
3. **Deterministic bid simulation formula** — `_p_win(players, price_pos, ...)` in `/api/simulate/bid`. It maps assumed player counts and price position to a probability using fixed base rates. It is a transparent scenario engine, not a learned model.
4. **Shadow participant ranking** — the active graph model applied to actual participant sets, evaluated top-1/top-3. It is a diagnostic, not a calibrated probability.
5. **Win Intelligence** — a rank-only list of likely historical winners for a tender, explicitly not personal P(win).
6. **Win Simulator** — holds P(win) constant while changing economics and eligibility, because price/technical effects on win probability are not calibrated.

This is the correct architecture. “P(win)” is not one number. It is a family of questions, each with a different validity condition.

---

## 6. P(win) in absolute detail

This section explains the mechanism even though it is not opened to production.

### 6.1 What a real P(win) would have to mean

A production P(win) is a conditional probability:

```text
P(win | bid submitted, tender, bidder, competitor set, price, technical score, time)
```

It is not:

```text
P(company has a contract with authority)
```

Those are different targets. The first is a bid-level outcome. The second is a relationship-level link. A model trained on the second can produce useful ranking features for the first, but it is not the first.

A real P(win) requires:

- a bid event, not just a contract event;
- the actual competitor set, including losing bidders;
- price and technical evaluation;
- eligibility and compliance;
- a time-aware split;
- calibration by segment;
- an abstention rule for low data;
- and a human decision layer.

### 6.2 Mechanism A: the Bayesian CPV-family posterior

This is the most statistically explicit mechanism in the product.

The platform stores real bid outcomes in `bid_outcomes`:

- user ID;
- match ID;
- tender ID;
- CPV6;
- authority;
- our price;
- winner price;
- won/lost;
- features;
- submission time;
- `demo` flag.

The benchmark query excludes the current user and excludes demo rows:

```python
{"cpv6": cpv6, "user_id": {"$ne": exclude_user}, "demo": {"$ne": True}}
```

If there are fewer than 5 outcomes in the CPV family, the benchmark returns `insufficient`. This is a **cold-start fence**.

If there are at least 5, the platform computes:

```text
alpha = 1 + wins
beta  = 1 + trials - wins
mean  = alpha / (alpha + beta)
CI    = Wilson interval around the posterior mean with effective n
```

The prior is Beta(1,1), an uninformative prior. The result is a shrunk win-rate estimate with a 95% interval, not a black-box score.

This posterior feeds an indicative expected value:

```text
EV = P(publication)
   × E[P(win | eligible)]
   × gross_profit
   − bid_cost
   − financing_cost
   − execution_risk
```

The platform refuses to compute EV if:

- publication probability is missing;
- eligibility is ineligible;
- eligibility is uncertain;
- the P(win) posterior is unavailable.

It also labels default economics explicitly when the user has not supplied margin, bid cost, financing rate or execution risk. That is a strong design choice: the model does not silently invent financial assumptions.

The limitation is severe: **1 real outcome, 252 demo outcomes**. Five outcomes per CPV family is a usability threshold, not a production calibration threshold. Fifty real outcomes per segment is the real governance threshold. The platform says so.

### 6.3 Mechanism B: deterministic bid simulation

`/api/simulate/bid` uses a transparent formula:

```text
base_p = {1: 0.80, 2: 0.60, 3: 0.45, 4: 0.35, 5: 0.28, 6: 0.23}
price_adjustment = clamp((price_position / 10) * 0.075, -0.15, +0.15)
p_win = clamp(base_p + price_adjustment, 0.03, 0.95)
```

It then computes EV, break-even, scenario cases and EV per preparation hour. It can use market discount benchmarks and a quantile ML discount model, but the P(win) mapping itself is a fixed assumption table.

This is not a learned P(win). It is a **scenario calculator**. It is useful for asking “what happens to EV if there are 6 players and I price 8% below estimate?” It is not evidence that the probability is true.

The code is honest about this: the P(win) is an assumption, not a prediction. The Win Simulator goes further and holds P(win) constant across price/certification/partner scenarios, because the effect of those levers on win probability is not calibrated.

### 6.4 Mechanism C: shadow participant ranking

The most interesting empirical P(win)-adjacent experiment is the shadow ledger.

The active company-authority model is applied to **actual participant sets** from `tender_participants`:

- group by tender;
- keep groups with at least one winner and at least one non-winner;
- require a non-numeric authority and an event date;
- build graph features as of the event year;
- score every participant with the active link model;
- rank them;
- compare the top-ranked participant to the actual winner.

Documented result:

- 51 clean/usable participant groups;
- top-1 accuracy 66.7%;
- top-3 accuracy 100%;
- top-5 accuracy 100%;
- 135 shadow candidate scores stored in `win_shadow_predictions`.

This is genuinely valuable as a diagnostic. It shows that graph relationship features carry signal about who is likely to win.

It is not a production P(win), for five reasons:

1. **The candidate set is actual participants.** Real bids include companies that chose not to bid. The model never sees the bid/no-bid decision.
2. **The target is winner ranking, not calibrated probability.** Top-1 accuracy is not a probability.
3. **The sample is tiny.** 51 groups. Some groups may have 2 participants; top-1 is easier.
4. **The active model was trained on company-authority contracts, not on losing bids.** It is being repurposed.
5. **Selection and survivorship bias**: published participants are not the full competitive set, and losing prices/technical scores are often missing.

The correct claim is: “the graph features rank actual winners well in a small diagnostic sample.” The incorrect claim is: “we can tell a customer their P(win).”

### 6.5 Mechanism D: Win Intelligence

`win_intel.py` provides a customer-facing, rank-only view:

- authority history;
- likely winners by contract count and value;
- competition facts;
- authority CPV profile;
- personal match status.

It explicitly returns:

```text
basis: ranking of likely winners, not personal P(win)
disclaimer: not a prediction, not a guarantee, not an automated decision
```

This is a good product pattern: give the customer useful evidence without pretending to know the future.

### 6.6 Mechanism E: graph research preview

`preview.py` ranks authorities for a company. It:

- loads the active graph model;
- gathers the company’s contract history and CPVs;
- gathers candidate authorities with overlapping CPVs in the last 24 months;
- computes pair features;
- scores candidates;
- returns rank, band, prior-pair flag, CPV overlap and reasons.

It returns `no_probability: true`. It does not return the calibrated score. It is gated by a preview allowlist.

This is the right way to expose a model whose probability gate has not passed: expose rank and reasons, not a false number.

### 6.7 Why the disclaimer is not enough for a production P(win)

A disclaimer can reduce legal exposure. It cannot make an uncalibrated number true.

If the product displays “72%,” the customer will anchor on 72%. If the model has 1 real outcome, 659 failing segments and a calibration gate that fails in the current period, the number is not a probability. It is a numeric artifact.

The strongest product position is therefore:

- **No numeric P(win) in production.**
- Rank-only evidence with bands and reasons.
- Explicit assumptions in simulations.
- Human decision.
- A research preview only where the user understands it is experimental.

That is not timidity. It is the difference between a decision-support product and a liability engine.

### 6.8 What it would take to productionize P(win)

If the business decides to productionize it later, the minimum architecture is:

1. **Define the unit**: bid, not company-authority pair.
2. **Collect real losing bids**: winner and losers, prices, technical scores, eligibility.
3. **Remove demo data** from every benchmark and training path.
4. **Build time-aware labels** with no post-award leakage.
5. **Stratify by CPV6, authority type and bid size**; require at least 50 real outcomes per segment.
6. **Train a base model** with graph, price, CPV, eligibility and competition features.
7. **Calibrate** with a held-out time period; report Brier, log loss, calibration curve and ECE.
8. **Validate segments**, not just global metrics.
9. **Add abstention** for low coverage and high distribution shift.
10. **Shadow-run** for at least one full procurement cycle.
11. **Human sign-off**, legal review and a kill switch.
12. **Display rank bands**, not a bare percentage, until calibration is proven.
13. **Monitor drift** by segment, source and time.
14. **Keep the label**: “Indicative, not a guarantee, not an automated decision.”

Even then, a disclaimer is the last layer, not the first.

---

## 7. Cross-domain reasoning

Cross-domain reasoning is the layer that asks a different question from matching:

> “If something changes in the world, what does it mean for this organization’s contracts, suppliers, authorities and financial exposure?”

The architecture is a pipeline, not a generic news summarizer.

### 7.1 Scenario taxonomy

The system defines a small number of scenarios:

- AI/tech capex correction;
- Poland institutional risk;
- civil preparedness / food-water;
- hybrid/cyber infrastructure risk.

Each scenario has:

- keywords;
- domains;
- CPV prefixes;
- a GDELT theme;
- optional country;
- static source citations.

This is a curated taxonomy. It is not learned. That is both a strength and a limitation: it is explainable and controllable, but it does not discover new scenario categories by itself.

### 7.2 Live spike detection

The spike engine scans:

- `invest_signals`;
- `pre_tender_signals`;
- `intel_watch_hits`.

It tokenizes Greek and English text, normalizes accents, applies a Greek stem-lite, removes stopwords/administrative noise, and counts terms once per document.

For each term:

```text
rate7 = count7 / 7
rate90 = max(count90 / 90, 1/90)
surge = rate7 / rate90
heat = log1p(count7) * log1p(sources^3)
```

The nominal thresholds are count7 >= 5, sources >= 2, surge >= 2.5. The actual hard filters are count7 >= 5, sources >= 2, and a generic-corpus rate filter. The surge is computed and displayed but not used as a hard gate. That is a documentation/implementation mismatch, and it should be fixed before claiming a strict “2.5x surge” rule.

The engine caches 80 candidates for an hour. The scheduler pre-warms it every 30 minutes. Cross-domain uses candidates, not only top spikes, so it scans a wider heat surface.

### 7.3 Entity linking

Given a matched sample, the system extracts capitalized phrases and looks up `market_companies` by name/alias prefix.

It accepts a candidate if:

- the normalized phrase is contained in a candidate name/alias, or vice versa; or
- at least 2 tokens overlap and the overlap ratio is at least 0.6.

It records:

- `link_confidence` = token overlap ratio;
- `link_method` = `exact_alias` or `token_overlap`;
- market value;
- financial basis;
- next award date and market lead days.

This is deterministic entity resolution, not a probabilistic entity linker. Its weakness is that the ratio is not a calibrated confidence and the first-token anchoring can miss aliases. Its strength is auditability: every accepted entity has a name, a method and a score.

### 7.4 Exposure mapping

Exposure is computed over `bi_contract_expiries`:

- group VATs or user VAT;
- scenario CPV prefixes;
- count contracts;
- sum gross value;
- top authorities;
- sample contracts.

If there is no exposure, the card is marked `monitor`, not `exposed`. That is a crucial honesty rule: the system refuses to fabricate direct exposure.

The limitation is that the current query does not filter expired or cancelled contracts. A more production-grade version would require:

- `computed_expiry >= now`;
- `cancelled != true`;
- amount sanity;
- contract-status filters;
- scenario-specific CPV relevance;
- per-trigger specificity.

### 7.5 Global context

GDELT Events and GDELT GKG provide global context:

- actor countries;
- event codes;
- Goldstein/quad class;
- mentions and sources;
- themes, organizations, locations, tone;
- exact company links where names match.

GKG is filtered to 20 watch countries before storage, with 180-day TTL. It is context, not proof of impact. The theme match is lexical. The platform labels it as context.

### 7.6 Card emission

A card is emitted only if a live spike matches a scenario keyword. The card contains:

- title and summary;
- domains;
- sources;
- trigger term, count, surge, source count, matched keyword and sample;
- signal entities;
- global context;
- exposure;
- status (`exposed` or `monitor`);
- action;
- confidence;
- card ID.

The confidence is a constant 0.7. That is not a calibrated probability. The UI should show it as “scenario confidence” or remove it, not label it “link probability.”

### 7.7 Why this is different

Most “cross-domain intelligence” products are news summarizers with a sector tag. TenderSense’s difference is the **last mile**:

- live spike, not a static article;
- exact entity resolution;
- deterministic contract exposure;
- explicit no-exposure state;
- financial basis;
- source observation time;
- market lead days when observable;
- tenant scope;
- research label;
- feedback and outcome capture.

The system does not claim causality. It says: “there is a live signal, here is who it may touch, here is the contract exposure, here is the evidence, here is what we do not know.”

That is a stronger product than a confident narrative.

---

## 8. Intel Brief

The Intel Brief is the customer-facing decision surface.

It is deterministic. It selects at most three items, with diversity-first ranking:

1. one finding;
2. one contract expiry;
3. one competition item;
4. then fill remaining slots from the globally ranked list.

Item types:

- finding (cash stress, conflict of interest, pre-tender);
- contract expiry (renewal);
- competition (participant evidence);
- external GDELT event (rarely visible because it ranks last).

Each item has evidence, source, severity, confidence and an action. The brief persists item metadata so feedback and outcomes can be reconciled later.

Reconciliation:

- competition items resolve against bid outcomes and participant rows;
- expiry items resolve against a later contract or a 90-day no-renewal window;
- finding/outcome reconciliation has a known source-name mismatch and should be fixed;
- GDELT items are not reconciled.

The brief is not a prediction. It is a deterministic answer to “what changed that matters to this organization, and what should a human look at today?”

---

## 9. The agentic environment

### 9.1 Kalchas

Kalchas is a domain-specific tool-calling agent, not an autonomous planner.

Runtime:

- SSE streaming;
- max 9 tool turns;
- 89 tool specs and 89 registry entries;
- last 12 history messages;
- tool results truncated to 16,000 chars;
- mandatory synthesis if no final text after 9 turns;
- surface-aware context: supplier, advisor, authority, InvestSense, Company BI, FundSense;
- authority mode uses a server-side read-only allowlist (24 resolvable tools, with 2 dead entries).

The tool inventory covers:

- tender discovery and lookup;
- matching and rematch;
- market/BI;
- project graph and future twins;
- company, sanctions, FDI and financials;
- InvestSense risk and intel;
- graph queries;
- UI rendering;
- memory;
- simulations;
- drafts and win plans.

### 9.2 Evidence gates

The most distinctive agent feature is **evidence-gated events**:

- `observation` requires an ADAM reference;
- `context` requires a URL;
- `hypothesis` requires a horizon and confidence.

Invalid events never reach the UI. This is enforced in code, not in a prompt. It is a real guardrail.

### 9.3 Typed actions and human approval

The platform has a Typed Action Protocol:

- proposed → approved/rejected/expired/executed;
- five sensitive actions always require approval;
- owner-only approval;
- hash-chained event ledger.

However, the chat agent does not use the typed-action path for all writes. Some chat tools can add projects, log time, create win plans, generate drafts, rematch and crawl without a confirmation gate. This is a real boundary weakness. The correct production direction is to route every write through typed actions and require approval for material changes.

### 9.4 What the agent can and cannot do

It can:

- reason over tools and evidence;
- retrieve and explain;
- run domain agents;
- produce drafts and reports;
- surface likely winners and competition;
- query the unified graph;
- create proposals and plans.

It cannot:

- write facts directly into the unified graph;
- override deterministic evidence;
- make procurement decisions;
- provide a production P(win);
- guarantee that its final prose is fully cited. There is no final-answer citation validator. That is an important gap.

The agent is best understood as a **natural-language interface to a governed evidence system**, not as the intelligence itself. The intelligence is in the crawlers, graph builders, gates, labels, reconciliations and domain engines.

---

## 10. Trust architecture

TenderSense’s most defensible asset is not any single model. It is the trust architecture:

1. **Source of truth is explicit.** Contracts, tenders and ownership records are primary; the graph is a federation index.
2. **LLM output is not fact.** Semantic edges require a verbatim quote and type constraints.
3. **Status is explicit.** Observed, inferred, predicted, hypothesis, human_verified, superseded.
4. **Source tier is explicit.** A/B/C/D, not a false equivalence.
5. **Temporal quality is explicit.** Event, aggregate, snapshot, extraction.
6. **Model gates are explicit.** Ranking can pass while probability fails.
7. **Production flags are explicit.** `production_ready=false` is not hidden.
8. **Research labels are explicit.** Intel and cross-domain are labelled Research/Evidence.
9. **Human approval exists.** Typed actions, review queues, findings, link hypotheses.
10. **Public evidence exists.** Coverage, status, data quality, model governance and replay metrics are exposed.

This is the part a high-tech company should respect. It is much harder to copy than a prompt or a model.

---

## 11. Objective uniqueness

### 11.1 What is genuinely differentiated

1. **A federated evidence ledger with source tiers, epistemic status and temporal quality.** Most procurement products have a database. Very few encode how each edge is known.
2. **A label factory built from exact contract events.** 929,939 temporal labels, hard/CPV/random negatives and strict time splits.
3. **A calibration gate that can fail the product.** Ranking can pass while probability fails, and the platform keeps the failure.
4. **Segment validation at 717 segments.** The platform reports 659 failures instead of hiding them.
5. **A research/production firewall.** Rank-only preview, no-probability flag, explicit production blockers.
6. **Cross-domain last-mile exposure.** Live spike → entity → contract exposure → financial basis → source time, with a no-exposure state.
7. **Evidence-locked semantic extraction.** LLM proposes, quote and type rules verify.
8. **Deterministic matching with an LLM gate that cannot rescue a weak candidate.**
9. **Agentic events with level-specific evidence requirements.**
10. **Tenant-aware graph and org-scoped Intel.**
11. **Public evidence and model governance.** The platform exposes its own limitations.
12. **A working production system with real data volumes.** 237,968 tenders, 635,742 contracts, 1.37M payments, 56,956 projects, 82,599 companies, 22,024 ledger events.

### 11.2 What is standard

- embeddings and vector search;
- RAG;
- LLM function calling;
- APScheduler;
- Mongo-backed queues;
- logistic regression, HistGradientBoosting, Platt calibration;
- PR-AUC, Brier, lift;
- case-control negative sampling;
- entity resolution by alias;
- webhooks and HMAC;
- JWT and rate limits.

None of those alone is a moat. The moat is the composition, the data semantics and the discipline.

### 11.3 What must not be claimed

- “Graph neural network” — false.
- “Production P(win)” — false.
- “Automated decisions” — false by policy.
- “Guaranteed winner prediction” — false.
- “Graph is a graph database” — false.
- “All edges are human-verified” — false.
- “All events are hash-chained” — not true for crawl runs, matches and AI-gate decisions.
- “Cross-domain is causal” — false; it is deterministic exposure mapping plus live signals.
- “GKG is semantically verified” — false; it is lexical context.
- “No backlog” — false; matching backlog has been degraded.
- “Fully HA” — false; single host and single Mongo/Qdrant.

### 11.4 The objective moat

The moat is not the model. The moat is:

- **proprietary outcome data** (especially losing bids) that only customers can create;
- **procurement ontology and graph hygiene** built over years;
- **evidence and governance infrastructure** that makes model output auditable;
- **workflow embedding** in daily supplier/advisor decisions;
- **feedback loops** that connect cards, briefs and outcomes;
- **a culture of refusing to ship uncalibrated numbers**.

That last one is a strategic asset. In a market full of confident AI claims, a platform that says “this is rank-only, this probability is not ready, here is the failing segment table” is more credible to sophisticated buyers.

---

## 12. What a high-technology company should hear

The right pitch is not “we predict who wins.”

The right pitch is:

> “We built the evidence layer for public procurement. We unify contracts, tenders, ownership, projects, market structure and global signals into a graph where every edge carries provenance, time, source quality and epistemic status. Our models are gated by calibration and segment validation, and we refuse to expose a probability until it is earned. Today we give you ranked evidence, contract exposure, cross-domain context and a human decision surface. Tomorrow, with enough real outcomes, the same substrate can support calibrated win propensity.”

That is a more defensible story than a demo of a confident percentage.

### 12.1 What to show

1. `/intel` — the Intel Brief, cross-domain cards, sources, empty states, research labels.
2. A card — trigger, sample, entity, contract exposure, source, `monitor` vs `exposed`.
3. The graph — a company-authority-contract path with edge status and tier.
4. Model governance — active model, validation history, 659/717 segment failures, production_ready=false.
5. The agent — ask for evidence; show tool calls and citations.
6. The P(win) fence — explain that the platform has the machinery but not the right to display a number yet.

### 12.2 What to say about P(win)

“We have three layers: a Bayesian CPV-family posterior that unlocks only with real outcomes; a deterministic scenario simulator that makes its assumptions explicit; and a graph-based shadow ranking that is diagnostic. We do not expose a personal P(win) because 252 of 253 outcomes are demo data, the active model fails 659 of 717 segments, and 2026H2 is incomplete. A disclaimer would not fix that. We would rather show rank and evidence than a false probability.”

That is the honest, technically sophisticated position.

### 12.3 Questions a sophisticated buyer should ask

- How many real outcomes do you have, not demo?
- What is the target: bid win, company-authority link, or authority ranking?
- What is the out-of-time calibration by segment?
- How do you prevent post-award leakage?
- How do you handle companies that did not bid?
- What happens when the model is wrong?
- Can the user see the source and timestamp?
- Is the graph a source of truth or a derived index?
- What is human-reviewed and what is inferred?
- What is the rollback and kill switch?

TenderSense has credible answers to most of these, and honest “not yet” answers to the rest.

---

## 13. Current limitations and production gaps

The platform is production-shaped, but not production-clean.

### 13.1 Matching backlog

The matching queue has repeatedly been in the hundreds of items with oldest ages measured in hours. The architecture now uses:

- fresh-priority selection (60% fresh / 40% oldest);
- grouped matcher calls;
- bounded concurrency;
- shorter claim TTLs;
- two local AI workers;
- health degradation when the oldest pending age exceeds 60 minutes.

The backlog is improving, but it is not yet proof of a stable SLO. The correct claim is “the bottleneck is understood and being drained,” not “matching is real-time.”

### 13.2 Intel and cross-domain quality

- Scenario taxonomy is hard-coded.
- Spike surge is not a hard filter.
- Card confidence is a constant 0.7.
- Static source citations are attached regardless of the triggering sample.
- Exposure does not filter expired/cancelled contracts.
- GKG is lexical and watch-country filtered, not semantically verified.
- `source_observed_at` can be null.
- Market lead days are often unobservable.
- Cross-domain outcomes are manual; no automatic reconciliation.
- Health checks ingestion freshness, not per-tenant card freshness.

These are fixable, but they define the current research label.

### 13.3 Graph and ML gaps

- The graph is not a graph database or GNN.
- Edge relation endpoint types are not fully enforced.
- Supersession is not implemented for all relations.
- Confidence is heuristic, not calibrated.
- Labels are case-control; PR-AUC is not deployment prevalence.
- The active model is not production-ready.
- 659/717 segments fail.
- The candidate hierarchical artifact is not runnable in the general prediction path.
- 2026H2 is incomplete.
- Real outcomes: 1/50 (or 1 real bid outcome; 252 demo).
- P(win) is closed.

### 13.4 Agentic gaps

- Chat write tools do not all pass through typed-action approval.
- There is no final-answer citation validator.
- Tool-level plan gates are incomplete.
- Review queues are not consistently admin-scoped.
- The unified graph tool uses first membership org rather than Host org.
- Some tools can be slow and have no per-tool timeout.
- The floating panel is less auditable than full chat.
- Prompt-injection surfaces remain in client history and external documents.

### 13.5 Operational gaps

- Single host, single Mongo, single Qdrant.
- No Prometheus/OpenTelemetry tracing.
- Public status and internal health use different queue thresholds.
- Job heartbeats are process-local.
- The watchdog does not restart a degraded-but-200 web process.
- Documentation drift: tool counts, test counts, JWT duration, rematch windows and ledger scope.
- The ledger verification default limit does not cover all 22,024 events in one pass.

---

## 14. Metrics appendix

### 14.1 Platform scale

| Metric | Value |
|---|---:|
| Tenders | 237,968 |
| KIMDIS contracts | 635,742 |
| KIMDIS payment records | 1,373,387 |
| Diavgeia awards | 24,336 |
| Projects | 56,956 |
| Event ledger entries | 22,024 |
| Market companies | 82,599 |
| Market graph edges | 230,303 |
| Tender participants | 3,869 |
| Qdrant tender vectors | 235,784 |
| Tests passing | 2,002 |

### 14.2 Unified graph

| Metric | Value |
|---|---:|
| Unified edges | 1,271,176 |
| Public edges | 1,271,159 |
| Org-scoped edges | 17 |
| Missing endpoints | 0 |
| Exact contract-company pairs | 652,443 |
| Invalid VAT rows quarantined | 6,766 |
| Duplicate contractor rows removed | 1,890 |
| Labels | 929,939 |
| Active model | `graph-link-20261028T172645Z` |
| Active status | `validated_experimental` |
| `production_ready` | `false` |
| Segment failures | 659 / 717 |
| Real bid outcomes | 1 |
| Demo bid outcomes | 252 |

### 14.3 Model metrics

| Period / model | PR-AUC | Lift@10% | Brier | Constant Brier |
|---|---:|---:|---:|---:|
| 2025H2 active | 0.2917 | 2.335 | 0.1209 | 0.1271 |
| 2026H1 active | 0.3848 | 2.783 | 0.1464 | 0.1527 |
| 2026H2 active | 0.1743 | 2.708 | 0.0874 | 0.0745 |
| 2026H1 hierarchical | 0.4730 | 3.081 | 0.1265 | 0.1527 |

### 14.4 Shadow P(win)-adjacent diagnostic

| Metric | Value |
|---|---:|
| Clean participant groups | 51 |
| Top-1 winner rank | 66.7% |
| Top-3 winner rank | 100% |
| Top-5 winner rank | 100% |
| Shadow candidate scores | 135 |

These are ranking diagnostics on a small, selected sample. They are not calibrated probabilities.

---

## 15. Source map

The core implementation lives in:

- `backend/core/graph/` — schema, adapters, builder, query, model, labels, preview, outcomes, health, win_intel.
- `backend/core/investsense/` — Intel Brief, cross-domain brief, spikes, GDELT, financials, findings, link hypotheses, risk.
- `backend/core/agent/` — Kalchas runtime, tools, context, events, typed actions, manifest, win simulator.
- `backend/core/matching/` — hybrid retrieval, scoring, AI gate, queue.
- `backend/core/crawler/` — sources, scheduler, pending queue.
- `backend/db/` — Mongo, Qdrant shim, indexes, repositories.
- `backend/api/` — Intel, graph, today/morning, simulate, health, public evidence.
- `frontend/` — `/intel`, Today/Morning, nav, evidence/status pages.
- `docs/UNIFIED_GRAPH_ML_WHITEPAPER.md`, `docs/PROJECT_MEMORY.md`, `docs/PRODUCTION_RUNBOOK.md`.
- `scripts/` — label building, calibration, model validation, shadow ledgers, experiments.

---

## 16. Closing

TenderSense is at its best when it behaves like an instrument, not an oracle.

It sees contracts, tenders, ownership, projects and global signals. It records how it knows each relationship. It ranks, explains and abstains. It labels research as research. It refuses to sell a probability before the probability is calibrated. It has built the hard substrate — labels, graph, gates, evidence, feedback — that a future P(win) would need, without pretending that future has arrived.

That is the objective uniqueness: not one model, but a **governed evidence machine** for procurement decisions.

The honest sentence for a high-tech audience is:

> “We are not claiming to predict winners. We are building the evidence, calibration and governance layer that would make a winner prediction defensible — and we are disciplined enough not to ship it before it is.”
