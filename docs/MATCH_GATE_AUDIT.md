# Match gate audit — 23/10/2026

## Question

Why did the AI compatibility gate reject all newly queued candidates?

## Method

- Live queue snapshot: `crawler_pending_tenders`, `pending_match_tenders`.
- Sampled the 500 newest queued tenders, joined them to `tenders`, and compared
  their CPV roots with the active catalog CPVs.
- Reviewed matcher/gate logs for the 13:14–13:17 batch.
- Used the accepted 12:33 software match as a positive control.

## What the data says

| Signal | Result |
|---|---|
| Queue | ~5,800 index + ~1,770 match items |
| 500 newest tenders | 125 share at least a broad 2-digit CPV root with a catalog |
| Latest 5 sent to gate | electronic components, transport services, sewage/tools — **outside the ICT catalog** |
| Gate decisions | `incompatible`, confidence 0.90–0.98 |
| Positive control | 12:33 software licence tender accepted by the gate (`compatible`, 0.90) |
| Deterministic pre-filter | frequently `0/32`; those candidates never reach the gate |

## Conclusion

The gate is **not universally rejecting relevant candidates**. The recent burst is
mostly non-ICT public procurement (fuel, transport, medical consumables, sewage,
furniture, cleaning, insurance). Rejecting those is correct behavior.

The real bottlenecks are:

1. **Source relevance:** KIMDIS/Diavgeia notices are broad; most of the latest
   batch is unrelated to the catalog.
2. **Retrieval pre-filter:** many candidates are dropped before the LLM because
   their maximum possible deterministic score is below the persist threshold.
3. **Queue volume:** the index queue grew after the KIMDIS notice sync; this
   delays the few relevant tenders.

## What not to do

Do **not** lower `MATCH_AI_GATE_MIN_CONFIDENCE` or disable the gate just to
increase match volume. At 0.72 the positive control still passes; the rejected
off-domain pairs are not close to the boundary.

## Next steps

- Scope/prioritize ingestion or matching by catalog CPV/domain, instead of
  indexing every notice before matching.
- Review a sample of CPV-overlap candidates (e.g. CPV `72xx`/`48xx`) for actual
  false negatives before changing thresholds.
- Use user feedback (thumbs/dismissals) as labeled data for gate calibration.
- Re-run this audit after the queue drains; expected result is stable gate
  behavior, not `compatible` for unrelated tenders.
