# Prospective strategy entry review (paper only)

Two independent predeclared observed-support alternatives are compared with
the unchanged production optimizer, alongside the confirmed resistance
retest experiment. Both extend the old strategy ceiling only to an actual
completed support entry, not a synthetic price at the cap.

| Strategy | Anchor | Narrow max extension | Wider max extension |
| --- | --- | ---: | ---: |
| 25MA pullback | latest or prior session low with completed recovery near MA25 | 0.25 ATR | 0.60 ATR |
| reacceleration | recent actual low, rising latest close | 0.50 ATR | 0.75 ATR |
| initial breakout | confirmed prior range retest low at/above range | 0.50 ATR | 0.75 ATR |
| volume initial | actual high-volume advance session low | 0.50 ATR | 0.75 ATR |

These are research assumptions, not optimized values. The wider experiment
is exploratory following the first retrospective replay; only future
pre-open frozen observations can justify changes. Original screen matching,
below-close, MA25 support, maximum 2 ATR depth, observed stop/nearest target,
0.75-1.50 ATR risk, RR1>=1.5, chart/sector/market/credit and all score caps
remain mandatory. No baseline plan is changed. The variant evaluates only
valid base searches (hard early rejects remain rejects).

The original v6 output includes independent shadow records with model
versions, plans, and evaluations. The private gate ledger freezes these
only during valid pre-open plan creation; old snapshots are never
reconstructed. Missing or invalid shadows remain unavailable. The existing
review merge preserves known shadow outcomes. Review 1/3/5-day horizons with
the existing conservative intraday ambiguity and gap-cancel handling.
For changed opportunities only, pair the exact same code/strategy/day:
a known skipped side = no order/zero; missing or ambiguous outcomes exclude
both. Keep price-gate research separate from full eligible decisions.
The rolling most recent 20 signal-session reports cover the four strategies
individually and the selected stock cohort without duplicate strategy hits.

Reassess after each five new closed signal sessions; the 3-day first-target
comparison is the primary review and other horizons/targets are diagnostics.
Require >=30 changed comparable pairs across >=5 sessions and >=10 fills in
each arm. Consider forward validation only when net opportunity mean improves
by >=0.05 percentage points (hypothetical 0.10% round-trip cost), stop rate
does not increase >5 pp and fill rate does not decrease >10 pp. These are
provisional guardrails, not statistical proof or a profitability guarantee.
Any candidate requires separate subsequent out-of-sample observations and
review; never automatically change the production score, policy, or execute
an actual order. With insufficient observations retain the baseline.

## Excursion diagnostics (MFE/MAE, paper only)

Record signed percent ranges from the simulated fill to the stop, target or
horizon mark, separately for target 1/2. MFE is nonnegative; MAE is nonpositive.
For example, a high on the day a stop is hit may occur after the exit, so it
only expands the possible MFE bound; it is not a confirmed profit. A high
before an intraday limit fill is likewise uncertain. For gap exits only the
opening execution price counts; later prices on that bar are excluded.
A fully held bar gives exact high/low, and mark close is known. Unfilled,
cancelled, ambiguous or missing paths do not get excursions. Already-frozen
resolved review records remain immutable, including when they predate this
diagnostic. Never infer real trade excursions from paper plans.

The new additive `excursions` aggregate in each target/cohort and paired
baseline/alternative arm reports resolved, known, exact, bounded and
unavailable counts, plus means of the lower/upper MFE and MAE bounds on the
same known subset. The fields with no evidence are null, not zero; intervals
are bounds, not a probability estimate. Keep entry-adjustment comparisons,
ATR/RR eligibility, publication gates and the minimum sample thresholds
unchanged. These paper-only results can help distinguish stop following
normal volatility from genuine trend failure; do not adjust orders automatically.

## CI integration

All validated trend fixtures now contain real (synthetic) date-aligned current
and previous MA25 values, and an internally consistent 18-sector snapshot. The
publication/export integration test checks valid, missing trend, wrong date,
empty provisional and preservation of prior official artifacts in a temporary
workspace. The public historical JSON predates the mandatory trend fields; do
not rewrite it or weaken the validator for CI. Run the complete regression and
research suites with dependency installation in the public read-only PR
workflow; no market data, private portfolio files, or generated output is
uploaded. Production source pin and daily private caller remain unchanged.


## After-target price-path diagnostics (paper only)

For a resolved simulated target exit, observe only the complete sessions
strictly following its exit date, through the original 1/3/5-session horizon.
The exit day's high/low is deliberately excluded, including gap-at-open
exits, for consistent comparison. Report the subsequent high, low, and
horizon close as signed percentage changes relative to the executed exit
price; a later high can be below the exit. Report the number of later
sessions, because early exits have longer observation windows. For target 1,
count subsequent target-2 touches only if target 2 was not already reached at
the simulated exit. A touch is descriptive price evidence, not proof that
holding to target 2 instead would have yielded that profit (e.g., a stop may
have been hit first). Target-2 exits have no further target-touch indicator.

Aggregate separately for each pre-existing cohort, horizon, target, and
paired arm. Count observed complete tails, no later session, missing later
bars, and unavailable legacy records; never interpret missing as zero or
include a one-day horizon target exit in the observed-tail denominator.
Preserve previously resolved events byte-for-byte at the event level; do not
reconstruct historical diagnostics. Do not modify target prices, stop prices,
scoring, ranking, or execution. No statistics-based changes before adequate
independent forward observations and a separate decision.

## Unfilled opportunity diagnostics (paper only)

An entry limit is valid on the first session only. If its low remains above
the frozen buy price, the simulated order is unfilled, even if later sessions
cross the buy. Record the first-session low-to-buy distance in percent and ATR
units, whether the selected target was touched and whether the market opened
at or above that target. Opening beyond the target is a separate descriptive
category, not an executable missed profit. Observe a target touch within the
full 1/3/5-session horizon only when all its bars pass the validation; a
missing later bar is not a non-touch. A touch is price evidence, not a fill,
profit, winning trade, or reason to raise a buy order.

Report separately per target/cohort/scope/horizon and frozen paired arm:
the count of unfilled opportunities, known/legacy-unknown observations, first
day target hits (opening at/above target and intraday subcounts), complete
horizon observations, missing horizon evidence, horizon hits, and mean entry
distance. The unfilled target-touch rates use only observed unfilled cases;
the all-opportunity missed-target rates divide the hits by assessed
opportunities minus unfilled cases with unknown respective observations.
Ambiguous entries and canceled gaps are not missed targets. Display coverage
alongside every rate; a zero denominator is null, not zero. On recorded
unfilled events do not backfill this new observation from later data.

For each frozen shallow/deep pair, separately count baseline unfilled
opportunities, alternative fills, targets, stops, horizon marks and net
positive/nonpositive fills using the predeclared 0.10% hypothetical cost.
The recovery rate denominator is paired baseline unfilled opportunities;
the mean net opportunity return assigns zero to an alternative no-fill or
cancellation. Missing and ambiguous pairs remain excluded from both arms.
Always show the existing all-pair and both-price-gates-passed splits, fill
rates, stop rates, and net opportunity returns together. No live order or
entry score changes; keep the existing sample gates and periodic review.

Original decisions must be one of eligible, watch, or skip. Report
`original_watch` separately from `original_eligible` and `original_skip`;
the three groups partition the all-candidate cohort. Watch is not a buy,
nor is it counted as skip. It may have a paper price but missing market or
credit evidence. The additive bucket does not change any actual order gate.

## Binary v6 entry and market-regime limit-depth research

Current v6 `entry_decision` is exactly eligible or skip (decision_policy
binary_entry_v1). A complete, valid strategy/price/rank is still required.
Incomplete otherwise promising cases are skip, with explicit entry_blockers;
research_reference preserves their descriptive paper-only cohort and cannot
grant a buy. Legacy watch is not a current action; existing historical review
metadata and outcomes are preserved. Older v3-v5 comparison results retain
their historical schema. In gate cohorts, original_watch remains historical;
data_blocked_reference is a subset of original_skip, not a third action.

Freeze two independent market-context bases before the strategy session open:
domestic9 (validated same-base-date MA25/advance breadth, 9 pts) and combined15
(only same-source fully verified market-internal + external, 15 pts). The
combined thresholds remain 12/9/6/3; domestic uses the proportionally scaled
integer thresholds 8/6/4/2. Labels strong/positive/neutral/weak/very_weak are
research strata, not additional scores or order permissions. Legacy,
unverified, partial, or unmatched observations are unknown, not neutral;
do not reconstruct them using the day's later market outcomes or external
data that was not in the pre-open plan. Combined cannot be derived from the
domestic proxy when the overseas evidence is missing.

On the most recent up to 20 signal sessions per strategy/horizon, compare
frozen baseline, +0.10 ATR shallower, -0.10 and -0.20 ATR deeper limits on
equal paired opportunities within each regime, separately for 1/3/5 sessions,
two targets, selected stock vs independent strategy, all research pairs,
both price gates passed, and both price gates passed + original buy-eligible.
Keep unknown-date counts, original no-buy counts, paired coverage/missing/
ambiguous, fills, wins, stop rates and net opportunity return after the
predeclared hypothetical 0.10% cost. No price backfill, optimistic fill, or
trend/score changes. Empty regime strata have no evidence.

Primary comparison: 3-session target1, both-price-gates-passed research
scope, at least 30 known pairs across 5 signal sessions and 10 resolved fills
per arm. Retain baseline unless the net opportunity delta is at least 0.05
percentage points, stop-rate increase <=5 pp and fill-rate decrease <=10 pp.
A qualifying best alternative is only candidate_for_forward_validation,
not a proven optimum or live order; complete a separate prospective
validation before any adjustment. Unknown regimes are never candidates.
