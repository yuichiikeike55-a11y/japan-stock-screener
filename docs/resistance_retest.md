# Resistance-to-support research (shadow only)

The existing optimizer already excludes resistance below the proposed buy.
Do not globally mark a reclaimed strong level as non-blocking: an unattended
limit below that level would buy after support had failed. Instead add new
support-anchored entries in a separate paper comparison, keeping the original
combinations, ranking, scores, gates and publication permissions intact.

Evidence, from the same validated 20 completed daily sessions and ATR14:
- Strong confirmed pivot high: its two confirming bars must predate breakout.
- Strong estimated volume band: at least two separated actual pre-breakout
  candle rejections are required; volume profile alone does not suffice.
- Latest uninterrupted run of closes > level + 0.10 ATR starts with at least
  two completed breakout closes.
- Retest AFTER those two closes: low within +/- 0.15 ATR of level, with a
  subsequent completed close at least as high as retest close. No later low
  below level - 0.15 ATR and no close below breakout margin.
- Place trial entry on the existing price grid at or above max(old level,
  retest low), within the retest band. Keep existing strategy basis, depth,
  below-close and breakout MA25 constraints. Never add a limit beneath the
  new support.
- Stop from the observed lower of old support level / retest low, below that
  anchor or the pre-existing 0.5% buffered support policy. Do not widen a
  stop without evidence or reuse the unrelated deeper stop for the new entry.
- First target is still the nearest original blocking overhead resistance;
  no change to T1/T2, 0.75-1.5 ATR risk and RR1 >= 1.5 gates or chart, trend,
  credit and market scoring. A synthetic test demonstrates a newly viable
  anchored combination; real replay is required before adoption.

The v6 paper result includes `role_reversal_research` with each matched
strategy's baseline and trial price eligibility, decision, plan, evaluation
and evidence. This is NOT the selected strategy, official result, or order.
The original v6 evaluation and selection remain exactly unchanged. When
prices are unchanged the trial reuses the original evaluation. When changed,
it preserves the same resolved market score and credit status. The paper
snapshot captures the shadow result only if emitted before its strategy day;
historic frozen plans are not overwritten.

This experiment is deliberately strict and the thresholds are research
assumptions, not validated optimum values. No production source pin change,
no launch/merge until integration validation and forward observations.
Do not infer win-rate improvement from a synthetic or retrospective example.
