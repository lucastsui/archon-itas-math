#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
echo "=== Archon Test status ==="
echo "Time: $(date)"
pgrep -fl "src/run_all.py" || echo "run_all.py: not running"
echo
echo "--- latest log ---"
tail -n 12 "$ROOT/logs/pipeline_stdout.log" 2>/dev/null || true
echo
echo "--- ITAS preds ---"
for f in "$ROOT"/results/itas/trial_*_preds.jsonl; do
  [ -f "$f" ] || continue
  printf "%s: %s lines\n" "$(basename "$f")" "$(wc -l < "$f" | tr -d ' ')"
done
[ -f "$ROOT/results/itas/best_architecture.json" ] && echo "BEST:" && cat "$ROOT/results/itas/best_architecture.json"
echo
echo "--- final system preds ---"
for f in "$ROOT"/results/*_preds.jsonl; do
  [ -f "$f" ] || continue
  printf "%s: %s lines\n" "$(basename "$f")" "$(wc -l < "$f" | tr -d ' ')"
done
echo
echo "--- call log counts ---"
wc -l "$ROOT"/logs/calls_*.jsonl 2>/dev/null || true
[ -f "$ROOT/results/summary.json" ] && echo && echo "SUMMARY ready:" && cat "$ROOT/results/summary.json"
[ -f "$ROOT/results/scores.png" ] && echo "Graph: $ROOT/results/scores.png"
