#!/usr/bin/env bash
# Live dashboard for Archon Test pipeline. Ctrl-C to exit.
# Usage: ./scripts/live_status.sh [refresh_seconds]
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
INTERVAL="${1:-2}"
CFG="$ROOT/configs/run_config.json"

# Totals from config (safe defaults if python/config unavailable)
ITAS_TRIALS=10
VAL_SIZE=25
TEST_SIZE=200
if command -v python3 >/dev/null 2>&1 && [ -f "$CFG" ]; then
  ITAS_TRIALS="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("itas_trials",10))' "$CFG")"
  VAL_SIZE="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("itas_val_size",25))' "$CFG")"
  TEST_SIZE="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("test_size",200))' "$CFG")"
fi

bar() {
  # bar CURRENT TOTAL WIDTH [label]
  local cur="${1:-0}" tot="${2:-1}" width="${3:-28}" label="${4:-}"
  if [ "$tot" -lt 1 ]; then tot=1; fi
  if [ "$cur" -gt "$tot" ]; then cur=$tot; fi
  local filled=$(( cur * width / tot ))
  local empty=$(( width - filled ))
  local pct=$(( cur * 100 / tot ))
  printf "%s[" "$label"
  printf "%*s" "$filled" "" | tr ' ' '#'
  printf "%*s" "$empty" "" | tr ' ' '-'
  printf "] %3d%% (%s/%s)\n" "$pct" "$cur" "$tot"
}

pipeline_running() {
  pgrep -f "src/run_all.py" >/dev/null 2>&1
}

render() {
  clear 2>/dev/null || printf '\033[2J\033[H'
  local now
  now="$(date '+%Y-%m-%d %H:%M:%S')"
  echo "=============================================================="
  echo "  Archon Test — live status          refresh every ${INTERVAL}s"
  echo "  $now"
  echo "=============================================================="
  echo

  if pipeline_running; then
    local pid
    pid="$(pgrep -f "src/run_all.py" | head -1)"
    echo "[RUNNING] pipeline  pid=$pid"
  else
    if [ -f "$ROOT/results/summary.json" ]; then
      echo "[DONE]    pipeline finished"
    else
      echo "[IDLE]    run_all.py not running"
    fi
  fi
  echo

  # --- ITAS ---
  echo "-- ITAS (val n=${VAL_SIZE}, trials=${ITAS_TRIALS}) --"
  local completed=0
  local active_trial=-1
  local active_lines=0
  local i f n

  i=0
  while [ "$i" -lt "$ITAS_TRIALS" ]; do
    f="$ROOT/results/itas/trial_${i}_preds.jsonl"
    if [ -f "$f" ]; then
      n="$(wc -l < "$f" | tr -d ' ')"
      if [ "$n" -ge "$VAL_SIZE" ]; then
        completed=$((completed + 1))
      else
        active_trial=$i
        active_lines=$n
      fi
    fi
    i=$((i + 1))
  done

  bar "$completed" "$ITAS_TRIALS" 32 " trials "
  if [ "$active_trial" -ge 0 ]; then
    bar "$active_lines" "$VAL_SIZE" 32 " trial${active_trial} "
  elif [ "$completed" -lt "$ITAS_TRIALS" ] && pipeline_running; then
    bar 0 "$VAL_SIZE" 32 " trial? "
    echo "         (waiting for next trial preds file)"
  fi

  if [ -f "$ROOT/results/itas/itas_trials.jsonl" ]; then
    echo
    echo " completed trial scores:"
    python3 -c '
import json, sys
path = sys.argv[1]
for line in open(path):
    line = line.strip()
    if not line:
        continue
    r = json.loads(line)
    t = r.get("trial", "?")
    acc = r.get("val_accuracy", r.get("accuracy"))
    desc = r.get("describe", "")
    if acc is not None:
        print("   trial %s: %.1f%%  %s" % (t, float(acc) * 100.0, desc))
    else:
        print("   trial %s: %s" % (t, r))
' "$ROOT/results/itas/itas_trials.jsonl" 2>/dev/null || true
  fi

  if [ -f "$ROOT/results/itas/best_architecture.json" ]; then
    echo
    echo " BEST architecture:"
    python3 -m json.tool "$ROOT/results/itas/best_architecture.json" 2>/dev/null \
      | sed 's/^/   /' | head -40
  fi

  # --- Final / bare model preds ---
  echo
  echo "-- final / bare preds (test n=${TEST_SIZE}) --"
  local any_final=0
  local base
  # shellcheck disable=SC2045
  for f in "$ROOT"/results/*_preds.jsonl; do
    [ -f "$f" ] || continue
    any_final=1
    base="$(basename "$f")"
    n="$(wc -l < "$f" | tr -d ' ')"
    # pad label to ~18 chars for alignment
    bar "$n" "$TEST_SIZE" 32 " $(printf '%-18s' "$base") "
  done
  if [ "$any_final" -eq 0 ]; then
    echo "   (none yet — after ITAS finishes)"
  fi

  # --- API call counts ---
  echo
  echo "-- model call logs --"
  local total_calls=0
  for f in "$ROOT"/logs/calls_*.jsonl; do
    [ -f "$f" ] || continue
    n="$(wc -l < "$f" | tr -d ' ')"
    total_calls=$((total_calls + n))
    printf "   %-22s %6s\n" "$(basename "$f")" "$n"
  done
  printf "   %-22s %6s\n" "TOTAL" "$total_calls"

  # --- latest log ---
  echo
  echo "-- latest log --"
  if [ -f "$ROOT/logs/pipeline_stdout.log" ]; then
    tail -n 10 "$ROOT/logs/pipeline_stdout.log" | sed 's/^/   /'
  else
    echo "   (no pipeline_stdout.log)"
  fi

  # --- summary ---
  if [ -f "$ROOT/results/summary.json" ]; then
    echo
    echo "-- SUMMARY --"
    python3 -m json.tool "$ROOT/results/summary.json" 2>/dev/null | sed 's/^/   /' | head -50
  fi
  if [ -f "$ROOT/results/scores.png" ]; then
    echo
    echo "   Graph: $ROOT/results/scores.png"
  fi

  echo
  echo "Ctrl-C to quit"
}

trap 'echo; echo "stopped."; exit 0' INT TERM

while true; do
  render
  if [ -f "$ROOT/results/summary.json" ] && [ -f "$ROOT/results/scores.png" ]; then
    if ! pipeline_running; then
      echo
      echo "Pipeline complete. Exiting live view."
      exit 0
    fi
  fi
  sleep "$INTERVAL"
done
