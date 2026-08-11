#!/usr/bin/env python3
"""Resume bare DeepSeek MATH eval in parallel and regenerate final reports."""

from __future__ import annotations

import json
import logging
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

from archon_engine import bare_architecture, ArchonEngine  # noqa: E402
from math_data import (  # noqa: E402
    download_math500,
    grade_answer,
    load_math500,
    split_val_test,
)
from models import build_clients  # noqa: E402
from plot_results import plot_scores, write_answer_comparison, write_logs_index  # noqa: E402

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger("archon.rerun_deepseek")

PARALLEL = 4  # concurrent DeepSeek requests


def load_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text().splitlines() if l.strip()]


def eval_one(engine: ArchonEngine, arch, p) -> dict:
    t0 = time.time()
    try:
        trace = engine.run(p.problem, arch, problem_id=p.uid)
        final = trace.final_text
        correct, extracted = grade_answer(final, p.answer)
        return {
            "uid": p.uid,
            "subject": p.subject,
            "level": p.level,
            "problem": p.problem,
            "gold_answer": p.answer,
            "prediction_text": final,
            "extracted_answer": extracted,
            "correct": correct,
            "latency_s": time.time() - t0,
            "architecture": arch.describe(),
            "n_candidates": len(trace.candidates),
            "final_model": trace.final_model,
        }
    except Exception as e:
        log.exception("failed %s", p.uid)
        return {
            "uid": p.uid,
            "subject": p.subject,
            "level": p.level,
            "problem": p.problem,
            "gold_answer": p.answer,
            "prediction_text": f"[ERROR] {e}",
            "extracted_answer": "",
            "correct": False,
            "latency_s": time.time() - t0,
            "architecture": arch.describe(),
            "error": str(e),
        }


def main() -> int:
    cfg = json.loads((ROOT / "configs" / "run_config.json").read_text())
    # longer timeout for hard MATH items
    clients = build_clients(cfg, ROOT / "logs")
    clients["deepseek"].timeout_s = 600

    r = clients["deepseek"].generate(
        "Reply with exactly: OK", temperature=0, max_tokens=32, label="smoke_rerun3"
    )
    log.info("DeepSeek smoke: %r err=%s", (r.text or "")[:80], r.error)
    if r.error:
        log.error("DeepSeek not healthy; abort")
        return 1

    data_path = download_math500(cfg["math_source"], ROOT / "data" / "math500_test.jsonl")
    problems = load_math500(data_path)
    _val, test = split_val_test(
        problems, cfg["itas_val_size"], cfg["test_size"], cfg["seed"]
    )

    pred_path = ROOT / "results" / "bare_deepseek_v4_flash_preds.jsonl"
    existing = load_rows(pred_path)
    # drop error rows so they get retried
    existing = [
        row
        for row in existing
        if not str(row.get("prediction_text", "")).startswith("[ERROR]")
    ]
    done_uids = {row["uid"] for row in existing}
    remaining = [p for p in test if p.uid not in done_uids]
    log.info(
        "Already done: %d / %d; remaining: %d; parallel=%d",
        len(existing),
        len(test),
        len(remaining),
        PARALLEL,
    )

    arch = bare_architecture("deepseek")
    arch.name = "bare_deepseek_v4_flash"
    # slightly fewer tokens to speed up while keeping boxed answer room
    arch.max_tokens = 2048
    arch.temperature = 0.3
    engine = ArchonEngine(
        clients,
        system_prompt=cfg["math_system_prompt"],
        max_workers=PARALLEL,
    )

    t0 = time.time()
    new_rows: list[dict] = []
    if remaining:
        with ThreadPoolExecutor(max_workers=PARALLEL) as ex:
            futs = {ex.submit(eval_one, engine, arch, p): p for p in remaining}
            done_count = 0
            for fut in as_completed(futs):
                row = fut.result()
                new_rows.append(row)
                # append immediately for crash safety
                with open(pred_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")
                done_count += 1
                if done_count % 5 == 0 or done_count == len(remaining):
                    so_far = len(existing) + done_count
                    c = sum(1 for r in existing if r.get("correct")) + sum(
                        1 for r in new_rows if r.get("correct")
                    )
                    log.info(
                        "[bare_deepseek] %d/%d batch %d/%d running_acc=%.1f%% last=%s correct=%s",
                        so_far,
                        len(test),
                        done_count,
                        len(remaining),
                        100 * c / so_far if so_far else 0,
                        row.get("uid"),
                        row.get("correct"),
                    )
    elapsed = time.time() - t0

    all_ds = existing + new_rows
    test_uids = {p.uid for p in test}
    by_uid: dict[str, dict] = {}
    for row in all_ds:
        if row["uid"] in test_uids and row["uid"] not in by_uid:
            by_uid[row["uid"]] = row
    rows = [by_uid[p.uid] for p in test if p.uid in by_uid]
    with open(pred_path, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    correct = sum(1 for r in rows if r.get("correct"))
    acc = correct / len(rows) if rows else 0.0
    log.info(
        "bare_deepseek_v4_flash accuracy=%.3f (%d/%d); session elapsed=%.1fs",
        acc,
        correct,
        len(rows),
        elapsed,
    )

    ans_log = ROOT / "logs" / "answers_bare_deepseek_v4_flash.md"
    with open(ans_log, "w", encoding="utf-8") as f:
        f.write("# Answers: bare_deepseek_v4_flash\n\n")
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

    best = json.loads((ROOT / "results" / "itas" / "best_architecture.json").read_text())
    # get real elapsed from prior summary if available for other systems
    prior = {}
    prior_path = ROOT / "results" / "summary.json"
    if prior_path.exists():
        try:
            prior = {
                s["name"]: s for s in json.loads(prior_path.read_text()).get("systems", [])
            }
        except Exception:
            prior = {}

    elapsed_map = {
        "Archon_ITAS_best": prior.get("Archon_ITAS_best", {}).get("elapsed_s", 22425.3),
        "bare_claude_opus_max": prior.get("bare_claude_opus_max", {}).get(
            "elapsed_s", 3056.2
        ),
        "bare_grok": prior.get("bare_grok", {}).get("elapsed_s", 4980.7),
        "bare_deepseek_v4_flash": elapsed,
    }
    describe_map = {
        "Archon_ITAS_best": best["describe"],
        "bare_claude_opus_max": "gen[claudex1]",
        "bare_grok": "gen[grokx1]",
        "bare_deepseek_v4_flash": "gen[deepseekx1]",
    }
    arch_map = {
        "Archon_ITAS_best": best["architecture"],
        "bare_claude_opus_max": {
            "generator_models": ["claude"],
            "samples_per_model": 1,
            "use_critic": False,
            "use_ranker": False,
            "use_fuser": False,
            "name": "bare_claude_opus_max",
        },
        "bare_grok": {
            "generator_models": ["grok"],
            "samples_per_model": 1,
            "use_critic": False,
            "use_ranker": False,
            "use_fuser": False,
            "name": "bare_grok",
        },
        "bare_deepseek_v4_flash": arch.to_dict(),
    }

    all_results: dict[str, list[dict]] = {}
    summary_systems = []
    for name in [
        "Archon_ITAS_best",
        "bare_claude_opus_max",
        "bare_grok",
        "bare_deepseek_v4_flash",
    ]:
        fpath = ROOT / "results" / f"{name}_preds.jsonl"
        rrows = load_rows(fpath)
        all_results[name] = rrows
        c = sum(1 for r in rrows if r.get("correct"))
        a = c / len(rrows) if rrows else 0.0
        summary_systems.append(
            {
                "name": name,
                "accuracy": a,
                "correct": c,
                "n": len(rrows),
                "elapsed_s": elapsed_map[name],
                "architecture": arch_map[name],
                "describe": describe_map[name],
            }
        )
        log.info("%s: %.1f%% (%d/%d)", name, 100 * a, c, len(rrows))

    summary = {
        "seed": 42,
        "val_size": 25,
        "test_size": 200,
        "itas_trials": 10,
        "best_architecture": best["architecture"],
        "best_describe": best["describe"],
        "systems": summary_systems,
        "paper_ref": "https://arxiv.org/abs/2409.15254",
        "protocol_note": (
            "ITAS Bayesian search (Optuna TPE) on val split; final test matches "
            "Archon paper MATH protocol of evaluating a random sample of 200 "
            "problems (here from MATH-500 with fixed seed)."
        ),
    }
    (ROOT / "results" / "summary.json").write_text(
        json.dumps(summary, indent=2), encoding="utf-8"
    )

    plot_scores(summary, ROOT / "results" / "scores.png")
    write_answer_comparison(all_results, ROOT / "results" / "answers_comparison.md")
    write_logs_index(ROOT / "results", ROOT / "logs")

    ranked = sorted(summary_systems, key=lambda s: s["accuracy"], reverse=True)
    md = [
        "# Archon Test — MATH Results",
        "",
        "- Seed: `42`",
        "- Val (ITAS): `25`",
        "- Test: `200`",
        "- ITAS trials: `10`",
        f"- Best architecture: `{best['describe']}`",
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
        "## Best ITAS Architecture",
        "",
        f"`{best['describe']}`",
        "",
        "```json",
        json.dumps(best["architecture"], indent=2),
        "```",
        "",
        "## Artifacts",
        "",
        "- Graph: `results/scores.png`",
        "- Full answers: `results/answers_comparison.md`",
        "- Per-system logs: `logs/answers_*.md`",
        "- Call logs: `logs/calls_*.jsonl`",
        "",
        "## Notes",
        "",
        "- Protocol follows Archon paper (arXiv:2409.15254): Bayesian ITAS on a val split, then evaluate best config on a 200-problem MATH sample.",
        "- Models: Grok 4.5 (CLI), Claude Opus max effort (CLI), DeepSeek V4 Flash (OpenAI-compatible llama-server; URL from config).",
        "- Bare DeepSeek was re-run after the remote llama-server was restarted (it went down during the original bare baseline pass).",
        "",
    ]
    (ROOT / "RESULTS.md").write_text("\n".join(md), encoding="utf-8")
    log.info("Wrote RESULTS.md")
    print("FINAL RANKING:")
    for i, s in enumerate(ranked, 1):
        print(f"  {i}. {s['name']}: {100 * s['accuracy']:.1f}% ({s['correct']}/{s['n']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
