#!/usr/bin/env python3
"""Archon ITAS v2 — future-work run.

Changes vs v1:
  - Model pool: grok, claude (Opus max), fable (Fable max), deepseek
  - Bare single-model architectures are ITAS search candidates
  - Larger val (50), more trials (20), parsimony tie-break
  - Sympy-aware answer grading
  - Writes to results_v2/ and logs_v2/ (does not overwrite v1)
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

log = logging.getLogger("archon.run_v2")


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
            label="smoke_v2",
        )
        ok = "OK" in (r.text or "").upper() and not r.error
        results[name] = {
            "ok": ok,
            "latency_s": r.latency_s,
            "preview": (r.text or "")[:200],
            "error": r.error,
        }
        log.info(
            "  %s ok=%s latency=%.1fs preview=%r",
            name,
            ok,
            r.latency_s,
            results[name]["preview"],
        )
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Archon ITAS MATH v2 pipeline")
    parser.add_argument(
        "--config",
        type=Path,
        default=ROOT / "configs" / "run_config_v2.json",
    )
    parser.add_argument("--skip-itas", action="store_true")
    parser.add_argument("--skip-smoke", action="store_true")
    parser.add_argument("--itas-trials", type=int, default=None)
    parser.add_argument("--val-size", type=int, default=None)
    parser.add_argument("--test-size", type=int, default=None)
    parser.add_argument("--only-smoke", action="store_true")
    parser.add_argument(
        "--reuse-v1-bare",
        action="store_true",
        help="Reuse v1 bare_grok/claude/deepseek test preds if same test uids",
    )
    args = parser.parse_args()

    cfg = load_config(args.config)
    if args.itas_trials is not None:
        cfg["itas_trials"] = args.itas_trials
    if args.val_size is not None:
        cfg["itas_val_size"] = args.val_size
    if args.test_size is not None:
        cfg["test_size"] = args.test_size

    results_dir = ROOT / cfg.get("results_subdir", "results_v2")
    logs_dir = ROOT / cfg.get("logs_subdir", "logs_v2")
    results_dir.mkdir(parents=True, exist_ok=True)
    logs_dir.mkdir(parents=True, exist_ok=True)
    (ROOT / "data").mkdir(parents=True, exist_ok=True)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[
            logging.StreamHandler(sys.stdout),
            logging.FileHandler(logs_dir / "pipeline_v2.log"),
        ],
        force=True,
    )

    clients = build_clients(cfg, logs_dir)
    if not args.skip_smoke:
        smoke = smoke_test_models(clients)
        with open(results_dir / "smoke_test.json", "w", encoding="utf-8") as f:
            json.dump(smoke, f, indent=2)
        if args.only_smoke:
            return 0 if all(v["ok"] for v in smoke.values()) else 1
        if not all(v["ok"] for v in smoke.values()):
            log.warning("Some smoke tests failed; continuing: %s", smoke)

    data_path = download_math500(
        cfg["math_source"], ROOT / "data" / "math500_test.jsonl"
    )
    problems = load_math500(data_path)
    val, test = split_val_test(
        problems,
        val_size=cfg["itas_val_size"],
        test_size=cfg["test_size"],
        seed=cfg["seed"],
    )
    with open(results_dir / "split_ids.json", "w", encoding="utf-8") as f:
        json.dump(
            {
                "seed": cfg["seed"],
                "val_uids": [p.uid for p in val],
                "test_uids": [p.uid for p in test],
                "models": cfg["models"],
            },
            f,
            indent=2,
        )
    log.info(
        "Split: val=%d test=%d models=%s",
        len(val),
        len(test),
        cfg["models"],
    )

    engine = ArchonEngine(
        clients,
        system_prompt=cfg["math_system_prompt"],
        max_workers=cfg.get("max_workers", 3),
    )

    itas_dir = results_dir / "itas"
    if args.skip_itas and (itas_dir / "best_architecture.json").exists():
        with open(itas_dir / "best_architecture.json", encoding="utf-8") as f:
            best_arch = Architecture.from_dict(json.load(f)["architecture"])
        log.info("Reusing best architecture: %s", best_arch.describe())
    else:
        log.info(
            "Starting ITAS v2: %d trials, val n=%d, pool=%s",
            cfg["itas_trials"],
            len(val),
            cfg["models"],
        )
        best_arch, study, _trial_log = run_itas(
            engine,
            val,
            models=cfg["models"],
            n_trials=cfg["itas_trials"],
            seed=cfg["seed"],
            study_dir=itas_dir,
            study_name=cfg.get("study_name", "archon_itas_math_v2"),
        )
        log.info(
            "ITAS complete. Best score=%.5f val_acc=%s arch=%s",
            study.best_value,
            study.best_trial.user_attrs.get("val_accuracy"),
            best_arch.describe(),
        )

    # Final systems: ITAS best + bare each pool model
    systems: list[tuple[str, Architecture]] = [
        ("Archon_ITAS_v2_best", best_arch),
    ]
    bare_name = {
        "claude": "bare_claude_opus_max",
        "fable": "bare_claude_fable_max",
        "grok": "bare_grok",
        "deepseek": "bare_deepseek_v4_flash",
    }
    for m in cfg["models"]:
        systems.append((bare_name.get(m, f"bare_{m}"), bare_architecture(m)))

    # Optional: reuse v1 bare preds when test uids match
    v1_map = {
        "bare_grok": ROOT / "results" / "bare_grok_preds.jsonl",
        "bare_claude_opus_max": ROOT / "results" / "bare_claude_opus_max_preds.jsonl",
        "bare_deepseek_v4_flash": ROOT
        / "results"
        / "bare_deepseek_v4_flash_preds.jsonl",
    }
    test_uids = {p.uid for p in test}

    all_results: dict[str, list[dict]] = {}
    summary_systems = []

    for name, arch in systems:
        pred_path = results_dir / f"{name}_preds.jsonl"
        reused = False
        if (
            args.reuse_v1_bare
            and name in v1_map
            and v1_map[name].exists()
            and name != "Archon_ITAS_v2_best"
        ):
            rows = [
                json.loads(l)
                for l in v1_map[name].read_text().splitlines()
                if l.strip()
            ]
            rows = [r for r in rows if r.get("uid") in test_uids]
            if len(rows) == len(test):
                # re-grade with sympy grader
                from math_data import grade_answer as ga

                for r in rows:
                    ok, ext = ga(r.get("prediction_text") or "", r.get("gold_answer") or "")
                    r["correct"] = ok
                    r["extracted_answer"] = ext
                with open(pred_path, "w", encoding="utf-8") as f:
                    for r in rows:
                        f.write(json.dumps(r, ensure_ascii=False) + "\n")
                acc = sum(1 for r in rows if r["correct"]) / len(rows)
                elapsed = 0.0
                reused = True
                log.info("Reused+regraded v1 preds for %s: %.3f", name, acc)

        if not reused:
            log.info("=== Evaluating %s on test n=%d ===", name, len(test))
            arch.name = name
            if pred_path.exists():
                pred_path.unlink()

            def progress(done, total, row, _name=name):
                if done % 5 == 0 or done == total:
                    log.info(
                        "[%s] %d/%d last=%s",
                        _name,
                        done,
                        total,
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
        log.info(
            "%s accuracy=%.3f (%d/%d) in %.1fs",
            name,
            acc,
            correct,
            len(rows),
            elapsed,
        )

        ans_log = logs_dir / f"answers_{name}.md"
        with open(ans_log, "w", encoding="utf-8") as f:
            f.write(f"# Answers: {name}\n\n")
            f.write(f"Architecture: `{arch.describe()}`\n\n")
            f.write(f"Accuracy: {correct}/{len(rows)} = {acc:.3%}\n\n")
            for r in rows:
                mark = "CORRECT" if r["correct"] else "WRONG"
                f.write(f"## {r['uid']} — {mark}\n\n")
                f.write(
                    f"Gold: `{r['gold_answer']}` | Extracted: `{r.get('extracted_answer')}`\n\n"
                )
                f.write("### Problem\n\n")
                f.write(r["problem"] + "\n\n")
                f.write("### Model answer\n\n```\n")
                f.write((r.get("prediction_text") or "")[:12000])
                f.write("\n```\n\n")

    summary = {
        "version": "v2",
        "seed": cfg["seed"],
        "val_size": len(val),
        "test_size": len(test),
        "itas_trials": cfg["itas_trials"],
        "models": cfg["models"],
        "best_architecture": best_arch.to_dict(),
        "best_describe": best_arch.describe(),
        "systems": summary_systems,
        "paper_ref": "https://arxiv.org/abs/2409.15254",
        "protocol_note": cfg.get("protocol_note", ""),
    }
    with open(results_dir / "summary.json", "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)

    plot_scores(summary, results_dir / "scores.png")
    write_answer_comparison(all_results, results_dir / "answers_comparison.md")
    write_logs_index(results_dir, logs_dir)

    ranked = sorted(summary_systems, key=lambda s: s["accuracy"], reverse=True)
    md = [
        "# Archon Test v2 — MATH Results (with Fable + bare-in-search)",
        "",
        f"- Seed: `{cfg['seed']}`",
        f"- Val (ITAS): `{len(val)}`",
        f"- Test: `{len(test)}`",
        f"- ITAS trials: `{cfg['itas_trials']}`",
        f"- Models: `{', '.join(cfg['models'])}`",
        f"- Best architecture: `{best_arch.describe()}`",
        "",
        "## Scores",
        "",
        "| Rank | System | Accuracy | Correct/N | Time (s) |",
        "|---:|---|---:|---:|---:|",
    ]
    for i, s in enumerate(ranked, 1):
        md.append(
            f"| {i} | {s['name']} | {100 * s['accuracy']:.1f}% | {s['correct']}/{s['n']} | {s['elapsed_s']:.0f} |"
        )
    md += [
        "",
        "## v2 design changes vs v1",
        "",
        "- Bare single-model architectures are enqueued in ITAS",
        "- Val size 50 (was 25); trials 20 (was 10)",
        "- Parsimony tie-break (prefer fewer layers at equal accuracy)",
        "- Sympy algebraic equivalence grading",
        "- Added Claude Fable 5 max effort to the model pool",
        "",
        "## Artifacts",
        "",
        f"- Graph: `{results_dir / 'scores.png'}`",
        f"- Summary: `{results_dir / 'summary.json'}`",
        f"- Answers: `{results_dir / 'answers_comparison.md'}`",
        f"- ITAS: `{itas_dir}`",
        "",
    ]
    (ROOT / "RESULTS_v2.md").write_text("\n".join(md), encoding="utf-8")
    log.info("Done. See %s", ROOT / "RESULTS_v2.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
