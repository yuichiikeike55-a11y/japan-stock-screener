# Fixed stop/first target feasibility (research only)

This additive diagnostic does not change the v3 search, v5/v6 evaluation,
selected strategy, order price, ATR/RR gates, or publication permissions.
All results remain paper-only. It is not a new order recommendation.

For a fixed stop S, first target T and verified ATR A, the existing long
price conditions require a buy B in the inclusive continuous interval:

    S + 0.75*A <= B <= min(S + 1.5*A, (T + 1.5*S)/2.5)

The necessary span is T - S >= 1.875*A. A negative interval means changing
only the buy cannot fix this pair. Do not promote T or lower S just to make
the interval nonempty. The exact theoretical bounds use rational arithmetic.
The tick ranges use the optimizer's existing conservative grid, not a new
exchange tick-size policy. Intersect with the original entry ceiling,
distance floor, breakout MA25 floor, and the fixed stop anchor for a
narrower theoretical range. A tick in that range does NOT prove the buy is
anchored or that the first resistance is still T at the new buy.

Every v3-priced plan carries `price_feasibility`, inherited by the v5/v6
paper plans. No-match v5 rows have no v3 plan. Main diagnostic statuses:

- `price_gate_pass`: the selected anchored entry passes the original price
  gates; other entry/score/trend checks remain mandatory.
- `all_examined_pairs_incompatible`: none of the observed stop/first-target
  pairs examined by the original search has sufficient continuous room.
  This is limited to the original enumerated support and target pairs.
- `selected_pair_fixed_levels_incompatible`: selected fixed levels have
  insufficient room; other examined pairs may still have theoretical room.
- `selected_pair_no_supported_tick` or `selected_pair_outside_entry_bounds`:
  continuous room exists but no price on the supported grid, or none within
  the price/distance/stop-anchor bounds, respectively.
- `no_eligible_anchored_entry`: selected pair has theoretical tick room but
  existing enumerated price candidates did not pass.
- `no_anchored_plan`: no complete original plan; sequential stage counts
  distinguish missing entry anchors, T1, T2, stop or maximum-risk failures.
- `not_evaluated`: original early validation blocked search.
- `unavailable`: diagnostic inputs failed; never replace the original plan.

Stage counts represent entry/stop variants, not unique stocks. Pair counters
deduplicate (stop,T1) observed before the max-ATR filter, after the original
T1/T2 and stop anchor checks. They are not a search of all possible prices.
For an alternative buy, rerun the actual support, target and safety checks.
Do not use a theoretical interval as a live order.

The payload is available on the generated private paper plan; old frozen
snapshots are not rewritten. Do not compare a retrospective reconstruction as
a prospectively observed trade. A future deployment must preserve the
private workflow pin until tested and explicitly switched.
