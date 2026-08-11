#!/usr/bin/env python3
"""Full Archon ITAS pipeline for MATH + bare model baselines.

Steps:
  1. Load MATH-500, split val (ITAS) / test (paper-style 200)
  2. Run Bayesian ITAS to find optimal architecture
  3. Evaluate best Archon architecture on test set
  4. Evaluate bare Claude Opus (max effort), bare Grok, bare DeepSeek V4 Flash
  5. Write scores graph, answer comparison, and logs under the project results/ and logs/ dirs
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

from archon_engine import Architecture, ArchonEngine, bare_architecture
from itas import evaluate_architecture, run_itas
from math_data import download_math500, load_math500, split_val_test
from models import build_clients
from plot_results import plot_scores, write_answer_comparison, write_logs_index

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(ROOT / "logs" / "pipeline.log"),
    ],
)
log = logging.getLogger("archon.run_all")


def load_config(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def smoke_test_models(clients: dict) -> dict:
    results = {}
    for name, client in clients.items():
        log.info("Smoke test: %s", name)
        r = client.generate(
            "Reply with exactly: OK",
            temperature=0.0,
            max_tokens=32,
            label="smoke",
        )
        ok = "OK" in (r.text or "").upper() and not r.error
        results[name] = {
            "ok": ok,
            "latency_s": r.latency_s,
            "preview": (r.text or "")[:200],
            "error": r.error,
        }
        log.info("  %s ok=%s latency=%.1fs preview=%r", name, ok, r.latency_s, results[name]["preview"])
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Archon ITAS MATH full pipeline")
    parser.add_argument(
        "--config",
        type=Path,
        default=ROOT / "configs" / "run_config.json",
    )
    parser.add_argument("--skip-itas", action="store_true", help="Skip search; use configs/forced_arch.json if present")
    parser.add_argument("--skip-smoke", action="store_true")
    parser.add_argument("--itas-trials", type=int, default=None)
    parser.add_argument("--val-size", type=int, default=None)
    parser.add_argument("--test-size", type=int, default=None)
    parser.add_argument("--only-smoke", action="store_true")
    args = parser.parse_args()

    (ROOT / "logs").mkdir(parents=True, exist_ok=True)
    (ROOT / "results").mkdir(parents=True, exist_ok=True)
    (ROOT / "data").mkdir(parents=True, exist_ok=True)

    cfg = load_config(args.config)
    if args.itas_trials is not None:
        cfg["itas_trials"] = args.itas_trials
    if args.val_size is not None:
        cfg["itas_val_size"] = args.val_size
    if args.test_size is not None:
        cfg["test_size"] = args.test_size

    clients = build_clients(cfg, ROOT / "logs")
    if not args.skip_smoke:
        smoke = smoke_test_models(clients)
        with open(ROOT / "results" / "smoke_test.json", "w", encoding="utf-8") as f:
            json.dump(smoke, f, indent=2)
        if args.only_smoke:
            return 0 if all(v["ok"] for v in smoke.values()) else 1
        if not all(v["ok"] for v in smoke.values()):
            log.warning("Some smoke tests failed; continuing anyway: %s", smoke)

    data_path = download_math500(cfg["math_source"], ROOT / "data" / "math500_test.jsonl")
    problems = load_math500(data_path)
    val, test = split_val_test(
        problems,
        val_size=cfg["itas_val_size"],
        test_size=cfg["test_size"],
        seed=cfg["seed"],
    )
    with open(ROOT / "data" / "split_ids.json", "w", encoding="utf-8") as f:
        json.dump(
            {
                "seed": cfg["seed"],
                "val_uids": [p.uid for p in val],
                "test_uids": [p.uid for p in test],
            },
            f,
            indent=2,
        )
    log.info("Split: val=%d test=%d", len(val), len(test))

    engine = ArchonEngine(
        clients,
        system_prompt=cfg["math_system_prompt"],
        max_workers=cfg.get("max_workers", 3),
    )

    # ---- ITAS ----
    itas_dir = ROOT / "results" / "itas"
    if args.skip_itas and (ROOT / "configs" / "forced_arch.json").exists():
        with open(ROOT / "configs" / "forced_arch.json", encoding="utf-8") as f:
            best_arch = Architecture.from_dict(json.load(f))
        log.info("Using forced architecture: %s", best_arch.describe())
    elif args.skip_itas and (itas_dir / "best_architecture.json").exists():
        with open(itas_dir / "best_architecture.json", encoding="utf-8") as f:
            best_arch = Architecture.from_dict(json.load(f)["architecture"])
        log.info("Reusing previous best architecture: %s", best_arch.describe())
    else:
        log.info("Starting ITAS with %d trials on val n=%d", cfg["itas_trials"], len(val))
        best_arch, study, trial_log = run_itas(
            engine,
            val,
            models=cfg["models"],
            n_trials=cfg["itas_trials"],
            seed=cfg["seed"],
            study_dir=itas_dir,
        )
        log.info(
            "ITAS complete. Best val acc=%.3f arch=%s",
            study.best_value,
            best_arch.describe(),
        )

    # ---- Final systems ----
    systems: list[tuple[str, Architecture]] = [
        ("Archon_ITAS_best", best_arch),
        ("bare_claude_opus_max", bare_architecture("claude")),
        ("bare_grok", bare_architecture("grok")),
        ("bare_deepseek_v4_flash", bare_architecture("deepseek")),
    ]

    all_results: dict[str, list[dict]] = {}
    summary_systems = []

    for name, arch in systems:
        log.info("=== Evaluating %s on test n=%d ===", name, len(test))
        arch.name = name
        pred_path = ROOT / "results" / f"{name}_preds.jsonl"
        if pred_path.exists():
            pred_path.unlink()

        def progress(done, total, row, _name=name):
            if done % 5 == 0 or done == total:
                log.info(
                    "[%s] %d/%d correct_so_far=%s last=%s",
                    _name,
                    done,
                    total,
                    "?",
                    row.get("correct"),
                )

        t0 = time.time()
        acc, rows = evaluate_architecture(
            engine, arch, test, results_path=pred_path, progress_cb=progress
        )
        elapsed = time.time() - t0
        correct = sum(1 for r in rows if r["correct"])
        all_results[name] = rows
        summary_systems.append(
            {
                "name": name,
                "accuracy": acc,
                "correct": correct,
                "n": len(rows),
                "elapsed_s": elapsed,
                "architecture": arch.to_dict(),
                "describe": arch.describe(),
            }
        )
        log.info("%s accuracy=%.3f (%d/%d) in %.1fs", name, acc, correct, len(rows), elapsed)

        # Also write a human-readable answer log
        ans_log = ROOT / "logs" / f"answers_{name}.md"
        with open(ans_log, "w", encoding="utf-8") as f:
            f.write(f"# Answers: {name}\n\n")
            f.write(f"Architecture: `{arch.describe()}`\n\n")
            f.write(f"Accuracy: {correct}/{len(rows)} = {acc:.3%}\n\n")
            for r in rows:
                mark = "CORRECT" if r["correct"] else "WRONG"
                f.write(f"## {r['uid']} — {mark}\n\n")
                f.write(f"Gold: `{r['gold_answer']}` | Extracted: `{r.get('extracted_answer')}`\n\n")
                f.write("### Problem\n\n")
                f.write(r["problem"] + "\n\n")
                f.write("### Model answer\n\n```\n")
                f.write((r.get("prediction_text") or "")[:12000])
                f.write("\n```\n\n")

    summary = {
        "seed": cfg["seed"],
        "val_size": len(val),
        "test_size": len(test),
        "itas_trials": cfg["itas_trials"],
        "best_architecture": best_arch.to_dict(),
        "best_describe": best_arch.describe(),
        "systems": summary_systems,
        "paper_ref": "https://arxiv.org/abs/2409.15254",
        "protocol_note": (
            "ITAS Bayesian search (Optuna TPE) on val split; final test matches "
            "Archon paper MATH protocol of evaluating a random sample of 200 "
            "problems (here from MATH-500 with fixed seed)."
        ),
    }
    with open(ROOT / "results" / "summary.json", "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)

    plot_scores(summary, ROOT / "results" / "scores.png")
    write_answer_comparison(all_results, ROOT / "results" / "answers_comparison.md")
    write_logs_index(ROOT / "results", ROOT / "logs")

    # Rank table markdown
    ranked = sorted(summary_systems, key=lambda s: s["accuracy"], reverse=True)
    md = [
        "# Archon Test — MATH Results",
        "",
        f"- Seed: `{cfg['seed']}`",
        f"- Val (ITAS): `{len(val)}`",
        f"- Test: `{len(test)}`",
        f"- ITAS trials: `{cfg['itas_trials']}`",
        f"- Best architecture: `{best_arch.describe()}`",
        "",
        "## Scores",
        "",
        "| Rank | System | Accuracy | Correct/N | Time (s) |",
        "|---:|---|---:|---:|---:|",
    ]
    for i, s in enumerate(ranked, 1):
        md.append(
            f"| {i} | {s['name']} | {100*s['accuracy']:.1f}% | {s['correct']}/{s['n']} | {s['elapsed_s']:.0f} |"
        )
    md += [
        "",
        "## Artifacts",
        "",
        "- Graph: `results/scores.png`",
        "- Full answers: `results/answers_comparison.md`",
        "- Per-system logs: `logs/answers_*.md`",
        "- Call logs: `logs/calls_*.jsonl`",
        "",
    ]
    (ROOT / "RESULTS.md").write_text("\n".join(md), encoding="utf-8")
    log.info("Done. See %s", ROOT / "RESULTS.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
