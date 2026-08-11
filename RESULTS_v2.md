# Archon Test v2 — MATH Results (with Fable + bare-in-search)

- Seed: `42`
- Val (ITAS): `50`
- Test: `200`
- ITAS trials: `20`
- Models: `grok, claude, fable, deepseek`
- Best architecture: `gen[grokx1]`

## Scores

| Rank | System | Accuracy | Correct/N | Time (s) |
|---:|---|---:|---:|---:|
| 1 | Archon_ITAS_v2_best | 94.5% | 189/200 | 5022 |
| 2 | bare_grok | 94.5% | 189/200 | 5374 |
| 3 | bare_claude_opus_max | 91.5% | 183/200 | 2971 |
| 4 | bare_claude_fable_max | 91.0% | 182/200 | 3679 |
| 5 | bare_deepseek_v4_flash | 85.0% | 170/200 | 12871 |

## v2 design changes vs v1

- Bare single-model architectures are enqueued in ITAS
- Val size 50 (was 25); trials 20 (was 10)
- Parsimony tie-break (prefer fewer layers at equal accuracy)
- Sympy algebraic equivalence grading
- Added Claude Fable max effort to the model pool

## Artifacts

- Graph: `results_v2/scores.png`
- Summary: `results_v2/summary.json`
- Answers: `results_v2/answers_comparison.md`
- ITAS: `results_v2/itas`
