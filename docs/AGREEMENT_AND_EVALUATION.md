# Agreement Statistics and Checker Evaluation

## 1. Two distinct evaluation questions

The application measures two things separately:

1. **Human agreement:** Do two independent annotators identify the same first wrong step and category?
2. **Checker performance:** Do the arithmetic/unit checker warnings align with human-reference labels on steps whose correctness is known?

Do not combine these into one score.
See [the changelog](/CHANGELOG.md) for aggregate evaluation results. The detailed report and raw reviewer data are private.

## 2. Eligible annotation pairs

Only compare two submitted annotations for the same immutable `trace_revision_id`, from the two distinct reviewer slots assigned to that revision. Both reviewers may see the same deterministic checker findings; the resulting statistic measures independent reviewer decisions under shared checker assistance, not unaided human agreement. State this limitation in the findings report. Both must have a definitive outcome (`wrong_step` or `no_error`). Draft, withdrawn, unclear and unannotatable annotations are excluded from definitive agreement calculations and counted separately in workflow statistics.

Each trace contributes at most one current submitted annotation per assigned annotator. If an annotator edits a submitted label, the current annotation returns to draft and is excluded from agreement until re-submitted; the prior submitted snapshot remains in history. Agreement, resolution and dashboard queries must use explicit snapshot IDs so results can be reproduced.

## 3. Exact first-wrong-step agreement

For each eligible pair, define the first-error outcome label as:
- the stable `trace_step_id` selected by the reviewer; or
- a dedicated `NO_ERROR` category.

Exact agreement is:

`number of eligible pairs with identical outcome / number of eligible pairs`

Report the numerator and denominator. Step IDs are compared only within the same trace revision. For wrong-step labels, exact agreement requires the same step ID; category agreement is a separate measure.

## 4. Cohen's Kappa for first-error outcome

Treat the first-error position as a nominal classification label: `STEP_1`, `STEP_2`, and so on, plus a dedicated `NO_ERROR` category. For each eligible trace pair, map the selected step to its ordinal position within that trace revision. Use the same `STEP_n` category across traces; do not use each trace's UUID as part of the category, because that would create a different class for every item and invalidate the chance-agreement calculation. Exact first-step agreement still compares the actual step identity within each trace revision.

`kappa = (observed_agreement - expected_agreement) / (1 - expected_agreement)`.

Use a maintained statistical library only after verifying it against hand-computed fixtures. Report Kappa as unavailable when there are no eligible pairs or expected agreement makes the denominator zero. Do not silently replace undefined values with zero. Report the number of eligible pairs and the position-category distribution. Because `STEP_n` is a nominal position category across different traces, use unweighted Cohen's Kappa; exact same-step agreement remains the direct location metric. Do not interpret Kappa as a measure of how far apart two selected steps were.

## 5. Error-category agreement

Calculate category agreement only on eligible pairs where:
- both annotators submitted `wrong_step`; and
- both selected the same first wrong step.

Report exact category agreement and Cohen's Kappa on this subset. Show the subset count. Do not compare categories when reviewers selected different steps or when either selected No Error.

## 6. Disagreement classification

A pair disagrees if either:
- the first-error outcome differs (including No Error versus a selected step); or
- both selected the same wrong step but their primary error categories differ.

A pair that selects the same wrong step and same category agrees exactly. If the step matches but category differs, first-step agreement is true while full annotation agreement is false; show this distinction.

## 7. Resolution

An adjudicator reviews both submitted annotations and records a separate resolution. The resolution includes the final outcome, step/category where applicable, adjudicator identity, timestamp, rationale and the exact two `annotation_revision_id` values considered. Neither annotation row is modified. Corrections append a resolution-history snapshot. If either source annotation is later revised, the prior resolution is stale until re-adjudicated; stale resolutions are excluded from the default reference-label cohort.

## 8. Checker evaluation ground truth

Evaluate arithmetic and unit checker types separately. A checker positive prediction is the step-level aggregate `flagged` status for the relevant checker type. Aggregate multiple candidate rows exactly as defined in `CHECKER_DESIGN.md`. A step-level `clear`, `no_candidate` or `inconclusive` result is treated as no warning for end-to-end precision/recall; `no_candidate` and `inconclusive` must also be visible in checker coverage reporting. A failed/not-run checker run is excluded and counted as a run failure.

### 8.1 Reference-label cohorts

The dashboard must make the assignment's “candidate's labels” evaluation explicit rather than silently substituting another cohort. Provide named, separate cohorts:

1. **Candidate reviewer cohort:** the current definitive submitted labels of the reviewer designated as the candidate/primary reviewer in project settings. This is the direct checker evaluation against the candidate's own labels. It excludes drafts, withdrawn, unclear and unannotatable outcomes.
2. **Adjudicated/consensus cohort:** use a current, non-stale adjudicated resolution where present; otherwise use unanimous current definitive labels from both assigned reviewers (same first outcome and, for a wrong step, same category).
3. **Other single-review cohort:** optional exploratory results for a selected reviewer, visibly labelled with that reviewer/cohort and never merged silently with the candidate or consensus cohorts.

The dashboard must show the active cohort name, selected reviewer where relevant, number of eligible traces/steps, exclusions and evaluation timestamp. The candidate reviewer is explicitly selected in project settings; do not infer the candidate from account creation order or a hardcoded username.

### 8.2 Known step labels for a checker

For a given trace revision and checker type (arithmetic or unit), use the selected reference-label cohort and the latest submitted annotation snapshot (or current non-stale resolution):

- Steps before the first wrong step are known negative (correct).
- The first wrong step is positive only if its primary error category matches the checker type.
- If the first wrong step is a different category, that step is a known negative for this specific checker.
- For a No Error trace, all steps are known negative.
- Steps after a first wrong step are unknown because they may be propagated consequences; exclude them.

This is a primary-category evaluation policy. It assumes one primary label per first wrong step, as defined in `ANNOTATION_RULES.md`.

### 8.3 Confusion counts

For each eligible, known step in a current, non-stale reference cohort:
- TP: gold positive and checker flagged.
- FN: gold positive and checker did not flag.
- FP: gold negative and checker flagged.
- TN: gold negative and checker did not flag.

`Precision = TP / (TP + FP)`  
`Recall = TP / (TP + FN)`

If a denominator is zero, show “Not available” rather than 0% or 100%.

### 8.4 Coverage and status reporting

Alongside precision/recall, show:
- Number of eligible traces.
- Number of eligible steps.
- Number of assigned two-review pairs and one-review traces in the selected cohort.
- Number of checker-run failures/not-run steps excluded.
- Counts of flagged, clear, no-candidate and inconclusive results.
- Number of known positive steps with no supported candidate (these count as false negatives under end-to-end recall).

This prevents the checker from appearing strong merely because it handles only a small subset. Optionally show a secondary supported-expression metric, but clearly distinguish it from end-to-end step-level metrics.

## 9. Dashboard presentation

Always pair percentages with counts, for example `Precision 82% (41 TP / 9 FP)` and `Recall 68% (41 TP / 19 FN)`. Display cohort name, date/filter context and evaluation timestamp. Do not show a metric without its underlying sample count. When fewer than 30 eligible traces contribute to the cohort, display a low-sample caution; this is a conservative reporting cue, not a statistical-power guarantee.

## 10. Required test fixtures

Include these deterministic fixtures with independently verified expected results:

| Case | Annotator A | Annotator B | Expected result |
|---|---|---|---|
| Perfect agreement | `[STEP_1, STEP_2, NO_ERROR, STEP_1]` | `[STEP_1, STEP_2, NO_ERROR, STEP_1]` | Exact agreement `4/4 = 1.0`; unweighted Kappa `1.0` |
| Complete disagreement | `[STEP_1, STEP_2]` | `[STEP_2, STEP_1]` | Exact agreement `0/2 = 0.0`; Kappa `-1.0` |
| Partial agreement | `[STEP_1, STEP_1, STEP_2, NO_ERROR]` | `[STEP_1, STEP_2, STEP_2, NO_ERROR]` | Exact agreement `3/4 = 0.75`; expected agreement `0.3125`; Kappa `0.6363636...` |
| All No Error | `[NO_ERROR, NO_ERROR]` | `[NO_ERROR, NO_ERROR]` | Exact agreement `1.0`; Kappa unavailable because expected agreement is `1.0` and the denominator is zero |

Also test:
- Same step but different category: first-step agreement true; full annotation agreement false; category comparison includes the pair.
- Different first steps: first-step agreement false; category comparison excludes the pair.
- Unclear, unannotatable, withdrawn, draft and missing annotations are excluded from definitive agreement.
- One-slot assignments are excluded from pair agreement.
- The same step number in separate traces is represented by `STEP_n` for Kappa, while exact agreement compares step identity within each trace revision.
- A source annotation revision after adjudication makes that resolution stale.
- A source annotation is revised after a resolution, making the prior resolution stale until a new adjudication snapshot is created.
- One-slot assignment excluded from two-review agreement but available in a separately labelled single-review cohort.
- Arithmetic checker TP, FP, FN and TN.
- Unit checker TP, FP, FN and TN.
- Downstream steps excluded from gold labels.
- No-candidate positive treated as FN for end-to-end recall.
- Zero precision/recall denominators displayed as unavailable.
