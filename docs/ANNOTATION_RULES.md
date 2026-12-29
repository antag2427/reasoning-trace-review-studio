# Annotation Rules and Labelling Guide Specification

## 1. Annotation target

The annotation target is one exact immutable trace revision: its problem, original generated output and structured ordered step list. A submitted label applies only to that revision. In Phase 2, the first successful draft save establishes the single annotation owner for that revision; Phase 4 introduces explicit reviewer-slot assignments for independent second review. A trace revision may have one assignment for single-review preparation or two distinct reviewer slots for a genuine independent pair. If step text or ordering changes, a new revision is created and requires fresh assignments, checker runs and annotations.

## 2. Primary decision

For each trace, identify the earliest step that contains a material mathematical or task-interpretation error. Do not select later steps merely because they inherit a wrong value from an earlier step.

Allowed submitted outcomes:
- `wrong_step`: one first incorrect step and exactly one primary error category.
- `no_error`: no incorrect step is found in the complete trace.

Non-final review dispositions:
- `unclear`: available content does not allow a reliable decision.
- `unannotatable`: the trace is malformed, truncated, unrelated or otherwise unsuitable for this labelling task.

`unclear` and `unannotatable` are not equivalent to `no_error`; they are excluded from agreement and checker ground-truth cohorts until resolved.

## 3. Error categories

### Arithmetic
A numerical operation or calculation is incorrect, assuming the quantities and operation are otherwise understood correctly.

Example: `5 × 3 = 18` (the product should be 15).

### Unit
A unit is omitted, mismatched, dimensionally incompatible or converted incorrectly.

Example: `2 hours = 200 minutes` (2 hours is 120 minutes).

### Logic
A mathematical inference, relationship or conclusion is invalid even when the arithmetic itself may be correct.

Example: From `x > 4`, the trace concludes `x < 4`.

### Misread
The trace misunderstands a material condition, quantity, relationship or requested output in the word problem.

Example: The question asks how many items remain, but the solution calculates how many were sold and reports that as the answer.

## 4. First-error examples

### Example A — arithmetic error with propagation

Problem: A shop has 20 apples. It sells 5 apples per day for 3 days. How many remain?

1. There are 20 apples initially. — Correct.
2. It sells 5 apples each day. — Correct.
3. It sells `5 × 3 = 18` apples. — First wrong step; Arithmetic.
4. Remaining apples are `20 − 18 = 2`. — Downstream consequence of Step 3; do not label as the first error.

Label: Step 3 / Arithmetic.

### Example B — unit conversion

1. The trip lasts 2 hours. — Correct.
2. One hour is 60 minutes. — Correct.
3. Therefore, 2 hours is 200 minutes. — First wrong step; Unit.

Label: Step 3 / Unit.

### Example C — logic

1. All squares have four sides. — Correct.
2. This shape has four sides. — Given.
3. Therefore, it must be a square. — Invalid inference; a four-sided shape need not be a square.

Label: Step 3 / Logic.

### Example D — misread

Problem: Ravi has 12 marbles and gives 5 away. How many does he have left?

1. The question gives 12 starting marbles. — Correct.
2. The solution interprets 5 as the number Ravi receives. — First wrong step; Misread.
3. It calculates `12 + 5 = 17`. — Consequence of the misread.

Label: Step 2 / Misread, provided Step 2 explicitly expresses the misunderstanding. If the trace first reveals the misread in the equation at Step 3, label Step 3.

### Example E — no error

1. There are 12 boxes.
2. Each contains 4 items.
3. Total is `12 × 4 = 48` items.

Label: `no_error`.

## 5. Choosing one primary category

Select the category that best describes the root cause at the first wrong step:
- Wrong computation: arithmetic.
- Wrong physical/measurement quantity or conversion: unit.
- Invalid inference: logic.
- Incorrect interpretation of the prompt: misread.

Do not assign multiple primary categories to one step in the first release. If two error types appear inseparable, record a review note and mark unclear or escalate for adjudication rather than inventing certainty.

## 6. Step boundary rules

Use the structured step sequence shown by the application. If splitting has placed two distinct reasoning actions in one step, the reviewer may request a new trace revision with a better split. Do not create sub-step labels that the schema cannot represent. If a single step contains several operations and the earliest incorrect operation cannot be identified within the step, label that step and explain the ambiguity in the note.

## 7. Revising submitted labels and adjudication freshness

An annotator may revise their own submitted label according to the application workflow. Each change creates a new annotation-history snapshot; earlier snapshots remain unchanged. Agreement and dashboard calculations use the latest submitted snapshot. If either source label changes after adjudication, the existing resolution is stale because it refers to earlier source snapshots. It must not be used as current human-reference ground truth until an authorised adjudicator records a new resolution-history snapshot against the current submitted annotation revisions.

## 8. Checker use

Checker warnings are evidence, not instructions. Reviewers must inspect the equation and problem context. A false positive should not be accepted merely because it is highlighted. A lack of warning does not prove a step is correct.

## 9. Keyboard shortcuts

The first-release bindings are: `1` arithmetic, `2` unit, `3` logic, `4` misread, `N` No Error, `ArrowUp`/`ArrowDown` step navigation, `Ctrl+S` save draft, `Ctrl+Enter` request submission (with confirmation), and `ArrowRight` next trace when there are no unsaved changes. Global shortcuts are disabled while an editable text control has focus. The UI, in-app guide and automated browser tests must use this exact mapping.

## 10. Submission checklist

Before submitting:
1. Read the complete problem.
2. Reveal and read the reference answer if available, without assuming it is infallible; it is collapsed by default to reduce accidental anchoring.
3. Inspect the full trace in order.
4. Identify the earliest material error.
5. Choose one primary category.
6. Check whether a later error is only propagated from an earlier one.
7. Use `no_error` only when the full trace is assessable and no error is present.
8. Use `unclear` or `unannotatable` rather than forcing a definitive label when necessary.


## 11. Phase 2 implementation details

- A draft may be incomplete, including a `wrong_step` outcome with no selected step or category yet. Such a draft is never a definitive label and cannot be submitted.
- Submission is accepted only for `wrong_step` with one step from the exact trace revision and one category, or `no_error` with no step/category.
- `unclear` and `unannotatable` are saveable draft dispositions, not submitted ground truth.
- The reviewer queue is assignment-scoped. A reviewer may read and mutate only their own assignment and annotation. Peer labels and notes are not returned in the reviewer workspace.
- Each successful draft save and submission appends a revision-numbered immutable snapshot. SQLite triggers prevent updates and deletes of annotation-history rows.
- Editing a submitted annotation changes the current annotation back to draft and the assignment to in-progress; the old submitted snapshot remains in history until a new submission is recorded.
