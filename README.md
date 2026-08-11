# Archon ITAS on MATH — Multi-Model Comparison

Replication-style experiment of **[Archon: An Architecture Search Framework for Inference-Time Techniques](https://arxiv.org/abs/2409.15254)** on the MATH benchmark.

We search inference-time architectures (generate / critic / rank / fuse / verify / unit tests) over a multi-model pool, then compare the ITAS winner against **bare single-model** baselines on a fixed held-out test set.

---

## What was tested

### Benchmark

| Setting | Value |
|---------|-------|
| Dataset | [MATH-500](https://huggingface.co/datasets/HuggingFaceH4/MATH-500) (competition math) |
| Split seed | `42` |
| ITAS validation size | **50** (v2) / 25 (v1) |
| Held-out test size | **200** |
| Grading (v2) | Sympy algebraic equivalence + boxed-answer extraction |
| Temperature | `0.7` |
| Max tokens | `4096` |

### Model pool (v2)

| Alias | Backend | Notes |
|-------|---------|-------|
| **grok** | `grok` CLI | `grok-4.5` |
| **claude** | `claude` CLI | Opus, **max effort** |
| **fable** | `claude` CLI | Fable, **max effort** |
| **deepseek** | OpenAI-compatible HTTP | DeepSeek V4 Flash via local/remote llama-server |

Configure the DeepSeek endpoint in `configs/run_config_v2.json` (`deepseek_base_url`). Do not commit private hostnames or IPs.

### Systems evaluated on the test set (v2)

1. **Archon_ITAS_v2_best** — architecture selected by Bayesian ITAS (Optuna TPE)
2. **bare_grok** — single sample, Grok only
3. **bare_claude_opus_max** — single sample, Claude Opus max effort
4. **bare_claude_fable_max** — single sample, Claude Fable max effort
5. **bare_deepseek_v4_flash** — single sample, DeepSeek V4 Flash

### ITAS search space (high level)

- Generator set (which models) and samples per model  
- Optional critic, ranker (top-k), fuser, verifier, unit tests  
- Which model runs each post-generation layer  
- **v2:** bare single-model arms are **enqueued** into the search  
- **v2:** parsimony tie-break (prefer fewer layers at equal val accuracy)

---

## Results (v2 — primary)

**Protocol:** val 50 · trials 20 · bare arms in search · sympy grading · models: grok, claude, fable, deepseek  

**ITAS winner:** `gen[grokx1]` (single-sample bare Grok)

| Rank | System | Accuracy | Correct/N |
|---:|---|---:|---:|
| 1 | Archon_ITAS_v2_best (`gen[grokx1]`) | **94.5%** | 189/200 |
| 1 | bare_grok | **94.5%** | 189/200 |
| 3 | bare_claude_opus_max | 91.5% | 183/200 |
| 4 | bare_claude_fable_max | 91.0% | 182/200 |
| 5 | bare_deepseek_v4_flash | 85.0% | 170/200 |

![v2 scores](results_v2/scores.png)

### Takeaways (v2)

- With bare models inside the search, ITAS selected **bare Grok**.  
- On this MATH slice, **bare Grok beat the other bare models** by 3–9.5 percentage points.  
- Extra ensemble layers (critic / rank / fuse) did **not** beat the strongest base model under this budget.  
- Claude Opus and Fable were close to each other; DeepSeek trailed.

Full table and notes: [`RESULTS_v2.md`](RESULTS_v2.md) · machine-readable: [`results_v2/summary.json`](results_v2/summary.json)

---

## Results (v1 — earlier run)

**Protocol:** val 25 · trials 10 · bare arms **not** in ITAS · models: grok, claude, deepseek  

**ITAS winner:** multi-model generate → critic → rank → fuse (Claude on post layers)

| Rank | System | Accuracy | Correct/N |
|---:|---|---:|---:|
| 1 | bare_grok | **93.5%** | 187/200 |
| 2 | bare_claude_opus_max | 91.5% | 183/200 |
| 3 | Archon_ITAS_best (fused stack) | 90.5% | 181/200 |
| 4 | bare_deepseek_v4_flash | 78.0% | 156/200 |

v1 showed that a fusion-heavy ITAS pick can **underperform** bare Grok when bare models are not search candidates. v2 fixed that misspecification; search then correctly recovered bare Grok.

Details: [`RESULTS.md`](RESULTS.md) · write-up PDF: [`When_Fusion_Hurts_Archon_ITAS_MATH_Paper.pdf`](When_Fusion_Hurts_Archon_ITAS_MATH_Paper.pdf)

---

## Repo layout

```
configs/           # run_config.json (v1), run_config_v2.json (v2)
src/               # ITAS, Archon engine, model clients, runners
data/              # MATH-500 cache + split ids
results/           # v1 predictions, scores, ITAS study
results_v2/        # v2 predictions, scores, ITAS study
logs/              # v1 answer + call logs
logs_v2/           # v2 answer + call logs
scripts/           # status helpers
RESULTS.md         # v1 score table
RESULTS_v2.md      # v2 score table
```

---

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Requires:

- `grok` CLI authenticated for Grok  
- `claude` CLI authenticated for Opus / Fable  
- OpenAI-compatible DeepSeek server (set `deepseek_base_url` in config)

---

## Run

### v2 (recommended)

```bash
python src/run_v2.py --config configs/run_config_v2.json
```

Useful flags:

```bash
python src/run_v2.py --config configs/run_config_v2.json --skip-smoke
python src/run_v2.py --config configs/run_config_v2.json --itas-trials 6 --val-size 15 --test-size 50
```

### v1

```bash
python src/run_all.py
python src/run_all.py --only-smoke
python src/run_all.py --skip-itas
```

---

## Artifacts per run

| Path | Contents |
|------|----------|
| `RESULTS_v2.md` / `RESULTS.md` | Ranked score tables |
| `results_v2/scores.png` | Accuracy bar chart |
| `results_v2/summary.json` | Machine-readable scores + architectures |
| `results_v2/*_preds.jsonl` | Per-problem predictions |
| `results_v2/answers_comparison.md` | Side-by-side answers |
| `results_v2/itas/` | Best architecture, trial log, Optuna DB |
| `logs_v2/answers_*.md` | Human-readable answer logs |
| `logs_v2/calls_*.jsonl` | Raw model call traces |

---

## Caveats

- Results are for **this seed, split sizes, CLI versions, and grading**. They are not a universal model ranking.  
- n=200 test problems: ranking is stable enough to order systems here, but small absolute gaps can move with re-sampling.  
- DeepSeek depends on your hosted llama-server availability and speed.  
- Private machine paths and hostnames should stay out of configs and docs; use relative paths and local env overrides.

## Citation

Archon paper:

```bibtex
@article{saadfalcon2024archon,
  title={Archon: An Architecture Search Framework for Inference-Time Techniques},
  author={Saad-Falcon, Jon and others},
  journal={arXiv preprint arXiv:2409.15254},
  year={2024}
}
```
