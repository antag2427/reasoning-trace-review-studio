# Automatic Checker Design

## 1. Purpose and limits

The checker pre-flags supported arithmetic and unit inconsistencies in individual steps. It is a deterministic assistant for human reviewers, not a general maths solver, semantic reasoner or final labeller.

It must be conservative: when extraction or interpretation is uncertain, return `inconclusive` or `no_candidate`, not an invented correction. Checker warnings never modify a human annotation.

## 2. Processing pipeline

For each immutable trace revision:

1. Load the exact ordered step text from one immutable trace revision.
2. Tokenise/normalise only supported mathematical glyphs and unit aliases while retaining the original candidate substring and source offsets.
3. Detect bounded, explicit expression/result candidates.
4. Classify candidates as unit-bearing or unit-free to avoid double-counting.
5. Parse only the supported grammar and allowlisted unit vocabulary.
6. Evaluate with bounded arithmetic and documented tolerances.
7. Emit one or more candidate results per step and checker type, including a `no_candidate` sentinel when no candidate is found.
8. Persist run version, configuration and outcomes.

Do not send trace text to an external service for checking.

## 3. Arithmetic checker

### 3.1 Supported first-release grammar

Use a restricted parser; a Python AST may be used only as a syntax tree that is recursively inspected against an explicit node allowlist. Never call `eval`, `exec`, `sympy.sympify` or unrestricted `parse_expr` on untrusted text.

Supported numeric grammar:

```text
expression := term (('+' | '-') term)*
term       := power (('*' | '/' | '×' | '·') power)*
power      := unary ( '^' | '**' power )?
unary      := ('+' | '-') unary | primary
primary    := NUMBER | '(' expression ')'
NUMBER     := integer | decimal
```

For initial release, consider a bounded integer exponent and maximum token/expression length. Division by zero, excessive exponent size, excessive nesting and overflow are explicit error/inconclusive states. Percentages, roots, variables, implicit multiplication and algebraic simplification are not assumed supported unless separately specified and tested.

Use exact rational arithmetic for integer/fraction-compatible expressions where practical and Decimal for decimal inputs. Preserve input strings. Apply a documented numeric comparison policy; avoid binary floating-point equality as the sole decision rule.

### 3.2 Candidate extraction

The requirement is to re-evaluate arithmetic expressions in steps, not only equations that use a literal equals sign. The first release should support a deliberately bounded set of explicit expression/result patterns:
- Equality: `5 × 3 = 15`, `12 * 4 = 50`, `(8 + 2) / 5 = 2`.
- Calculator markup: `<<48/2=24>>24` (including GSM8K-style annotations).
- Asserted result patterns with a clearly bounded expression and one adjacent numeric result, such as `5 × 3 gives 15`, `the result of 5 * 3 is 15`, or `5 times 3 equals 18`.

Do not infer arbitrary unstated calculations from prose. A result pattern is eligible only when the expression and asserted result can be extracted unambiguously using deterministic patterns. The extractor must:
- Preserve exact candidate text and original character offsets.
- Support common Unicode multiplication, division and minus characters.
- Avoid treating ordinary prose punctuation or question marks as equations.
- Avoid confusing a problem quantity elsewhere in the sentence with the result of an operation.
- Return `inconclusive` if the expression/result boundary or parse is ambiguous.
- Record every supported candidate; do not stop after the first candidate in a step.

The checker does not decide whether a calculation is relevant to the problem or whether the chosen operation is logically appropriate. Those remain human annotation decisions.

### 3.3 Result statuses

| Status | Meaning |
|---|---|
| `flagged` | A supported candidate was evaluated and the asserted result differs from the calculated result beyond tolerance |
| `clear` | One or more supported candidates were evaluated and all asserted results match |
| `no_candidate` | No supported candidate was extracted for this step/checker pair |
| `inconclusive` | At least one candidate was found but could not be safely or unambiguously evaluated |

Persist one sentinel `no_candidate` result per step/checker pair when no candidate exists. For multiple candidates, persist each result separately. At step level, aggregate to `flagged` if any candidate is flagged; otherwise `inconclusive` if any candidate is inconclusive; otherwise `clear` if at least one candidate is clear; otherwise `no_candidate`. A flagged result includes the original candidate, parsed expression, asserted/observed result, calculated result and concise explanation. Do not silently rewrite the source step.

## 4. Unit checker

### 4.1 First-release unit coverage

Use Pint with a deliberately limited documented vocabulary and aliases:
- Length: mm, cm, m, km.
- Time: s, sec, seconds, min, minutes, h, hr, hours.
- Mass: mg, g, kg.
- Volume: mL, ml, L, litre/liter.
- Same-currency denominations used in the selected school-level corpus: dollars/cents (and optionally pounds/pence only if present in the selected data), with fixed within-currency scale factors. Never perform foreign-exchange conversion.

Normalise common aliases but preserve source spelling. Do not add temperature, compound rates or arbitrary domain units without tests and an explicit scope decision. Count nouns such as apples and people are not physical Pint units in the initial checker. Parse user text through an explicit alias/token allowlist and map tokens to known Pint Unit objects; do not pass arbitrary imported unit strings directly to a dynamic evaluator.

### 4.2 Candidate extraction and evaluation

Focus on explicit unit-equivalence and asserted-conversion patterns containing a numeric quantity on both sides, such as `2 hours = 200 minutes`, `3 km = 3000 m`, or `2 hours is 200 minutes`. Only compare quantities when a clear equality/conversion assertion is present; a quantity merely mentioned in prose is not enough.

For each side:
1. Extract numeric magnitude and recognised unit.
2. Parse to a Pint quantity.
3. Confirm dimensional compatibility.
4. Convert to a canonical comparison unit or compare physical quantities.
5. Apply a documented tolerance.

### 4.3 Result statuses

Use the same `flagged`, `clear`, `no_candidate`, and `inconclusive` statuses.

- Incompatible dimensions should be flagged as a unit/dimension issue only when the expression clearly asserts equality between the two quantities.
- Unknown units and ambiguous abbreviations should be inconclusive.
- A quantity mentioned without a comparison cannot be verified as correct or incorrect from the step alone.

## 5. Avoiding double counting

If a candidate contains recognised unit tokens, route it to the unit checker and do not also count its magnitude mismatch as an arithmetic finding. A pure numeric expression/result candidate with no recognised unit tokens is eligible for the arithmetic checker. Unknown or ambiguous unit tokens must be `inconclusive` for the unit checker; do not silently strip them and run the remaining numbers through the arithmetic checker. A candidate may be recorded by both only where the implementation can establish distinct, non-overlapping findings; the default is one primary checker classification per candidate.

## 6. Persistence and provenance

Each checker execution creates a `checker_run` linked to one immutable `trace_revision`. Each candidate finding is linked to a step in that revision and stores; when no candidate exists, persist a sentinel status row so coverage can be measured. Each result stores:
- checker type and version;
- configuration/version;
- result status;
- candidate text and original offsets if available;
- observed and expected values as serialised exact strings;
- finding code;
- human-readable explanation;
- structured parser details.

Re-running after a checker update creates a new run; it does not overwrite historical results.

## 7. UI behaviour

Warnings must be visually distinct from human annotations. A reviewer can inspect the candidate and:
- accept the warning as useful evidence in their own judgement;
- reject/dismiss the warning for the current review;
- open technical details.

Accepting a warning must not automatically submit a label. The reviewer's selected label remains authoritative.

## 8. Safety and resource limits

- Maximum expression length and token count.
- Maximum parser nesting depth.
- Bounded exponent range.
- No name lookup, function calls, attribute access, imports or arbitrary code execution.
- File and trace length limits.
- Graceful handling of malformed Unicode and unexpected symbols.
- Test malicious strings such as `__import__('os').system(...)` and attribute/call expressions; they must never execute.

## 9. Checker performance measurement

Evaluate arithmetic and unit checkers separately against human-reference labels as defined in `AGREEMENT_AND_EVALUATION.md`. Report metrics alongside parser coverage and evaluated sample sizes. A step-level aggregate `flagged` status is a predicted positive; `clear`, `no_candidate` and `inconclusive` are no-warning outcomes for end-to-end step-level precision/recall, while `no_candidate` and `inconclusive` are separately reported as coverage limitations. A failed/not-run checker run is excluded from performance scoring and reported as a run failure. This ensures an unrecognised human-labelled arithmetic/unit error is not silently hidden from recall. Candidate-level diagnostic counts may also be displayed, but must not be mixed with step-level confusion counts.

## 10. Explicit limitations to disclose

- Natural-language equations may be missed.
- Implicit calculations and reasoning validity are not verified.
- Logic and misreading errors are outside automatic checker scope.
- Unknown units and ambiguous notation may be inconclusive.
- The first release supports only documented expression/result patterns and a limited unit vocabulary; it does not claim to interpret arbitrary prose or all school-maths notation.
- A syntactically correct equation can still be irrelevant to the question.
- Checker flags require human review.

## Phase 3 implementation note (0.1.0)

The first implementation uses a custom bounded recursive-descent parser over `Decimal`, not Python `eval` or unrestricted SymPy parsing. Its allowlisted grammar covers decimal/integer literals, parentheses, unary signs, `+`, `-`, `*`, `/`, `×`, `·`, `÷`, `^` and `**`, with a 160-character expression limit, 100-token limit, depth 20, exponent magnitude 12 and numeric result magnitude ceiling of 1e30. Division by zero, unsupported tokens, overflow and invalid exponents are inconclusive.

Unit conversions use a static allowlisted registry of dimension/scale pairs (length, time, mass, volume and USD denominations). This is intentionally not a dynamic unit parser. The planned Pint dependency could not be installed in the offline build environment; the implementation therefore uses explicit fixed Decimal scale factors and does not pass user text into a unit-expression evaluator. Adding further units requires an explicit registry entry and tests. Count nouns are not treated as physical units. Unknown unit-like tokens in explicit equalities are inconclusive and are not stripped before arithmetic evaluation.

The first release supports explicit `=` equations, GSM8K-style `<<expression=result>>result` markup and a bounded subset of prose result assertions. It does not infer implicit calculations, variables, roots, percentages, arbitrary functions, algebraic identities, compound rates, foreign exchange, or semantic/logical correctness. Candidate extraction is deliberately conservative and can miss natural-language calculations. A unit-bearing candidate is routed to the unit checker to avoid arithmetic double counting.

Persistence is append-only by execution: each run stores checker/config versions and a summary; result rows bind to exact step and revision IDs. This release has no update/delete API for checker evidence. The human annotation tables are untouched by checker execution.

## Reviewer interaction behaviour

The workspace panel supports expanding technical details, marking a finding considered, and dismissing a finding from the current rendered view. These are intentionally session-local presentation actions in this phase; they do not persist reviewer dispositions, modify checker results, or affect the human annotation. Re-running or reloading the workspace restores the stored checker findings.
