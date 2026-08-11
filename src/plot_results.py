"""Plot score comparison and write human-readable answer tables."""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


def load_summary(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def plot_scores(summary: dict, out_path: Path) -> None:
    systems = summary["systems"]
    names = [s["name"] for s in systems]
    scores = [100.0 * s["accuracy"] for s in systems]
    colors = []
    for n in names:
        if "itas" in n.lower() or "archon" in n.lower():
            colors.append("#2ca02c")
        elif "claude" in n.lower():
            colors.append("#ff7f0e")
        elif "grok" in n.lower():
            colors.append("#1f77b4")
        elif "deepseek" in n.lower():
            colors.append("#d62728")
        else:
            colors.append("#7f7f7f")

    fig, ax = plt.subplots(figsize=(10, 6))
    x = np.arange(len(names))
    bars = ax.bar(x, scores, color=colors, edgecolor="black", linewidth=0.6)
    ax.set_xticks(x)
    ax.set_xticklabels(names, rotation=20, ha="right")
    ax.set_ylabel("Accuracy (%)")
    ax.set_ylim(0, max(100, max(scores) * 1.15 if scores else 100))
    ax.set_title(
        f"MATH Benchmark — Archon ITAS vs Bare Models\n"
        f"(test n={summary.get('test_size', '?')}, seed={summary.get('seed', '?')})"
    )
    ax.axhline(y=0, color="black", linewidth=0.5)
    for bar, sc, s in zip(bars, scores, systems):
        ax.text(
            bar.get_x() + bar.get_width() / 2,
            bar.get_height() + 1,
            f"{sc:.1f}%\n({s['correct']}/{s['n']})",
            ha="center",
            va="bottom",
            fontsize=9,
        )
    ax.grid(axis="y", alpha=0.3)
    fig.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=160)
    fig.savefig(out_path.with_suffix(".pdf"))
    plt.close(fig)


def write_answer_comparison(all_results: dict[str, list[dict]], out_path: Path) -> None:
    """Side-by-side answers per problem."""
    # index by uid
    by_uid: dict[str, dict] = {}
    for sys_name, rows in all_results.items():
        for r in rows:
            by_uid.setdefault(r["uid"], {"problem": r["problem"], "gold": r["gold_answer"], "systems": {}})
            by_uid[r["uid"]]["systems"][sys_name] = {
                "extracted": r.get("extracted_answer"),
                "correct": r.get("correct"),
                "prediction_text": r.get("prediction_text"),
            }

    lines = ["# Per-problem answers comparison", ""]
    for uid, item in by_uid.items():
        lines.append(f"## {uid}")
        lines.append("")
        lines.append(f"**Gold:** `{item['gold']}`")
        lines.append("")
        lines.append("<details><summary>Problem</summary>")
        lines.append("")
        lines.append(item["problem"])
        lines.append("")
        lines.append("</details>")
        lines.append("")
        for sys_name, pred in item["systems"].items():
            mark = "✓" if pred["correct"] else "✗"
            lines.append(f"- **{sys_name}** {mark} extracted=`{pred['extracted']}`")
        lines.append("")
        for sys_name, pred in item["systems"].items():
            lines.append(f"### {sys_name} full answer")
            lines.append("")
            lines.append("```")
            lines.append((pred["prediction_text"] or "")[:8000])
            lines.append("```")
            lines.append("")

    out_path.write_text("\n".join(lines), encoding="utf-8")


def write_logs_index(results_dir: Path, logs_dir: Path) -> None:
    idx = [
        "# Archon Test — outputs index",
        "",
        "## Results",
        f"- Summary JSON: `{results_dir / 'summary.json'}`",
        f"- Score graph: `{results_dir / 'scores.png'}`",
        f"- Answer comparison: `{results_dir / 'answers_comparison.md'}`",
        "",
        "## Per-system prediction logs (jsonl)",
    ]
    for p in sorted(results_dir.glob("*_preds.jsonl")):
        idx.append(f"- `{p}`")
    idx.append("")
    idx.append("## Model call logs")
    for p in sorted(logs_dir.glob("*.jsonl")):
        idx.append(f"- `{p}`")
    idx.append("")
    idx.append("## ITAS")
    itas = results_dir / "itas"
    if itas.exists():
        idx.append(f"- Best architecture: `{itas / 'best_architecture.json'}`")
        idx.append(f"- Trial log: `{itas / 'itas_trials.jsonl'}`")
        idx.append(f"- Optuna DB: `{itas / 'itas_study.db'}`")
    (results_dir / "INDEX.md").write_text("\n".join(idx), encoding="utf-8")
