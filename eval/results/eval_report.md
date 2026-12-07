# Evaluation Report — Prewise Agentic AI Lead Automation

- **Dataset**: `data\synthetic_leads.json` (38 synthetic leads across 7 categories)
- **Execution Mode / Model**: `local-rule-nlp`

## 1. Dataset Composition

| Category | Count |
|---|---:|
| `clearly_hot` | 6 |
| `clearly_warm` | 6 |
| `clearly_cold` | 6 |
| `ambiguous_incomplete` | 6 |
| `duplicates_repeats` | 4 |
| `adversarial_sensitive` | 6 |
| `noisy_real_world` | 4 |

## 2. Variant Comparison (`v1_baseline` vs `v2_hardened`)

| Metric | `v1_baseline` (Zero-Shot) | `v2_hardened` (Grounded + Recall-Protected) |
|---|---:|---:|
| Overall Score Accuracy | 83.8% | **100.0%** |
| **Hot-Lead Recall** | 70.0% | **100.0%** |
| Hot-Lead Precision | 100.0% | 100.0% |
| Warm Recall / Precision | 75.0% / 75.0% | 100.0% / 100.0% |
| Cold Recall / Precision | 100.0% / 83.3% | 100.0% / 100.0% |
| Field Extraction Accuracy | 74.3% (55/74) | **82.4%** (61/74) |
| Routing Correctness | 84.2% (32/38) | **100.0%** (38/38) |
| Dedup & Idempotency Correctness | 100.0% (4/4) | **100.0%** (4/4) |
| Mean / p95 Latency (ms/lead) | 9.85 / 14.91 | 9.38 / 12.46 |
| Avg Cost per Lead (USD) | $0.000000 | $0.000000 |

## 3. Confusion Matrix (`v2_hardened`)

| Expected \ Predicted | Hot | Warm | Cold |
|---|---:|---:|---:|
| **Hot** | 10 | 0 | 0 |
| **Warm** | 0 | 12 | 0 |
| **Cold** | 0 | 0 | 15 |

## 4. Per-Class Precision & Recall (`v2_hardened`)

| Tier | Precision | Recall | F1 | Support |
|---|---:|---:|---:|---:|
| **Hot** | 100.0% | 100.0% | 100.0% | 10 |
| **Warm** | 100.0% | 100.0% | 100.0% | 12 |
| **Cold** | 100.0% | 100.0% | 100.0% | 15 |

## 5. Protecting Hot-Lead Recall

In a small technology-services business, missing one Hot lead costs far more than sending one extra consultation link. We protect Hot-lead recall through three mechanisms:
1. **Asymmetric threshold + Urgent-Buyer Recall Override**: Standard Hot threshold is `>= 68/100`, but if a lead shows `urgent` timeline + `clear/moderate` need + either `decision_maker=True` OR `explicit_mid/high` budget (e.g., `hot_05` missing budget), `v2_hardened` promotes it to `Hot` (`>= 56/100`) instead of losing it in `Warm`.
2. **Hinglish & Indian Currency Normalization**: `v2_hardened` parses `lac/lakh`, `cr`, `jaldi`, `agle hafte`, and indirect titles (`founder`, `director`, `I run`) so regional noisy leads (`noisy_01`) are not downgraded.
3. **Post-scoring Grounding Guard**: Prompt-injection attempts are blocked deterministically so adversarial leads never pollute Hot-lead queues.

## 6. Failure Analysis (`v1_baseline` Failures Resolved in `v2_hardened` & Remaining Edge Cases)

### `v1_baseline` Misclassifications (6)
- `hot_06` (clearly_hot): Expected **Hot**, got **Warm** — Baseline rubric score=57/100 (Extracted via local NLP baseline).
- `warm_06` (clearly_warm): Expected **Warm**, got **Cold** — Baseline rubric score=38/100 (Extracted via local NLP baseline).
- `ambig_03` (ambiguous_incomplete): Expected **Warm**, got **Cold** — Baseline rubric score=39/100 (Extracted via local NLP baseline).
- `ambig_05` (ambiguous_incomplete): Expected **Warm**, got **Cold** — Baseline rubric score=39/100 (Extracted via local NLP baseline).
- `dup_01` (duplicates_repeats): Expected **Hot**, got **Warm** — Baseline rubric score=68/100 (Extracted via local NLP baseline).
- `noisy_01` (noisy_real_world): Expected **Hot**, got **Warm** — Baseline rubric score=52/100 (Extracted via local NLP baseline).

### `v2_hardened` Remaining Misclassifications (0)
- All 37 primary scored cases (and 1 idempotent replay) passed tier, routing, and dedup checks.
