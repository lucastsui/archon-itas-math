# Archon Test — MATH Results

- Seed: `42`
- Val (ITAS): `25`
- Test: `200`
- ITAS trials: `10`
- Best architecture: `gen[grokx1+claudex1+deepseekx1] -> critic(claude) -> rank@top3(claude) -> fuse(claude)`

## Scores

| Rank | System | Accuracy | Correct/N | Time (s) |
|---:|---|---:|---:|---:|
| 1 | bare_grok | 93.5% | 187/200 | 4981 |
| 2 | bare_claude_opus_max | 91.5% | 183/200 | 3056 |
| 3 | Archon_ITAS_best | 90.5% | 181/200 | 22425 |
| 4 | bare_deepseek_v4_flash | 78.0% | 156/200 | 4697 |

## Best ITAS Architecture

`gen[grokx1+claudex1+deepseekx1] -> critic(claude) -> rank@top3(claude) -> fuse(claude)`

```json
{
  "generator_models": [
    "grok",
    "claude",
    "deepseek"
  ],
  "samples_per_model": 1,
  "use_critic": true,
  "use_ranker": true,
  "top_k": 3,
  "use_fuser": true,
  "use_verifier": false,
  "use_unit_tests": false,
  "unit_test_cap": 5,
  "critic_model": "claude",
  "ranker_model": "claude",
  "fuser_model": "claude",
  "verifier_model": "claude",
  "unit_test_model": "claude",
  "temperature": 0.7,
  "max_tokens": 4096,
  "name": "itas_best"
}
```

## Artifacts

- Graph: `results/scores.png`
- Full answers: `results/answers_comparison.md`
- Per-system logs: `logs/answers_*.md`
- Call logs: `logs/calls_*.jsonl`

## Notes

- Protocol follows Archon paper (arXiv:2409.15254): Bayesian ITAS on a val split, then evaluate best config on a 200-problem MATH sample.
- Models: Grok 4.5 (CLI), Claude Opus max effort (CLI), DeepSeek V4 Flash (OpenAI-compatible llama-server; URL from config).
- Bare DeepSeek was re-run after the llama-server was restarted (it went down during the original bare baseline pass).
