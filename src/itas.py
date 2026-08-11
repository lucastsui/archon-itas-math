"""Inference-Time Architecture Search (ITAS) via Bayesian optimization (Optuna TPE).

v2 additions vs original Archon Test run:
  - Explicit bare single-model architectures are first-class search candidates
  - Grok-only multi-sample + Grok fusion is enqueued
  - Claude Fable is a full pool member when present in models
  - Tie-break prefers fewer layers / fewer generators (parsimony)
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Callable

import optuna
from optuna.samplers import TPESampler

from archon_engine import Architecture, ArchonEngine
from math_data import MathProblem, accuracy, grade_answer

log = logging.getLogger("archon.itas")
optuna.logging.set_verbosity(optuna.logging.WARNING)


def _bare_params(model: str, models: list[str]) -> dict:
    """Hyperparameter map for a pure single-sample bare model."""
    p = {f"gen_{m}": (m == model) for m in models}
    p.update(
        {
            "samples_per_model": 1,
            "use_critic": False,
            "use_ranker": False,
            "top_k": 1,
            "use_fuser": False,
            "use_verifier": False,
            "use_unit_tests": False,
            "critic_model": model,
            "ranker_model": model,
            "fuser_model": model,
            "verifier_model": model,
            "unit_test_model": model,
        }
    )
    return p


def _complexity(arch: Architecture) -> int:
    """Lower is simpler; used for parsimony tie-break on equal val accuracy."""
    n = len(arch.generator_models) * arch.samples_per_model
    n += int(arch.use_critic) + int(arch.use_ranker) + int(arch.use_fuser)
    n += int(arch.use_verifier) * 2 + int(arch.use_unit_tests) * 2
    return n


def sample_architecture(trial: optuna.Trial, models: list[str]) -> Architecture:
    """Sample a valid Archon architecture (includes bare single-model configs)."""
    use = {m: trial.suggest_categorical(f"gen_{m}", [True, False]) for m in models}
    if not any(use.values()):
        use[models[0]] = True
    generator_models = [m for m in models if use[m]]

    samples_per_model = trial.suggest_int("samples_per_model", 1, 3)
    use_critic = trial.suggest_categorical("use_critic", [True, False])
    use_ranker = trial.suggest_categorical("use_ranker", [True, False])
    use_fuser = trial.suggest_categorical("use_fuser", [True, False])
    use_verifier = trial.suggest_categorical("use_verifier", [True, False])
    use_unit_tests = trial.suggest_categorical("use_unit_tests", [True, False])
    top_k = trial.suggest_int("top_k", 1, 5)

    critic_model = trial.suggest_categorical("critic_model", models)
    ranker_model = trial.suggest_categorical("ranker_model", models)
    fuser_model = trial.suggest_categorical("fuser_model", models)
    verifier_model = trial.suggest_categorical("verifier_model", models)
    unit_test_model = trial.suggest_categorical("unit_test_model", models)

    n_cand = len(generator_models) * samples_per_model
    # Multi-candidate needs a reduction path
    if n_cand > 1 and not (use_ranker or use_fuser or use_unit_tests):
        use_fuser = True
    if use_critic and not (use_ranker or use_fuser):
        use_fuser = True

    return Architecture(
        generator_models=generator_models,
        samples_per_model=samples_per_model,
        use_critic=use_critic,
        use_ranker=use_ranker,
        top_k=top_k,
        use_fuser=use_fuser,
        use_verifier=use_verifier,
        use_unit_tests=use_unit_tests,
        critic_model=critic_model,
        ranker_model=ranker_model,
        fuser_model=fuser_model,
        verifier_model=verifier_model,
        unit_test_model=unit_test_model,
        name=f"itas_trial_{trial.number}",
    )


def evaluate_architecture(
    engine: ArchonEngine,
    arch: Architecture,
    problems: list[MathProblem],
    results_path: Path | None = None,
    progress_cb: Callable[[int, int, dict], None] | None = None,
) -> tuple[float, list[dict]]:
    results: list[dict] = []
    for i, p in enumerate(problems):
        t0 = time.time()
        try:
            trace = engine.run(p.problem, arch, problem_id=p.uid)
            final = trace.final_text
            correct, extracted = grade_answer(final, p.answer)
            row = {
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
            log.exception("Eval failed on %s", p.uid)
            row = {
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
        results.append(row)
        if progress_cb:
            progress_cb(i + 1, len(problems), row)
        if results_path:
            results_path.parent.mkdir(parents=True, exist_ok=True)
            with open(results_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return accuracy(results), results


def run_itas(
    engine: ArchonEngine,
    val_problems: list[MathProblem],
    models: list[str],
    n_trials: int,
    seed: int,
    study_dir: Path,
    study_name: str = "archon_itas_math_v2",
) -> tuple[Architecture, optuna.Study, list[dict]]:
    study_dir.mkdir(parents=True, exist_ok=True)
    storage = f"sqlite:///{study_dir / 'itas_study.db'}"
    study = optuna.create_study(
        direction="maximize",
        sampler=TPESampler(seed=seed, multivariate=True),
        study_name=study_name,
        storage=storage,
        load_if_exists=True,
    )

    trial_log: list[dict] = []

    def objective(trial: optuna.Trial) -> float:
        arch = sample_architecture(trial, models)
        log.info("Trial %s: %s", trial.number, arch.describe())
        out_path = study_dir / f"trial_{trial.number}_preds.jsonl"
        if out_path.exists():
            out_path.unlink()
        acc, rows = evaluate_architecture(
            engine, arch, val_problems, results_path=out_path
        )
        # Parsimony secondary objective encoded into a tiny epsilon so equal
        # accuracy prefers simpler stacks without changing ranking of clear winners.
        score = acc - 1e-4 * _complexity(arch)
        rec = {
            "trial": trial.number,
            "architecture": arch.to_dict(),
            "describe": arch.describe(),
            "val_accuracy": acc,
            "score": score,
            "complexity": _complexity(arch),
            "n": len(rows),
            "correct": sum(1 for r in rows if r["correct"]),
        }
        trial_log.append(rec)
        with open(study_dir / "itas_trials.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        log.info(
            "Trial %s accuracy=%.3f score=%.5f complexity=%s (%s)",
            trial.number,
            acc,
            score,
            _complexity(arch),
            arch.describe(),
        )
        trial.set_user_attr("describe", arch.describe())
        trial.set_user_attr("architecture", arch.to_dict())
        trial.set_user_attr("val_accuracy", acc)
        trial.set_user_attr("complexity", _complexity(arch))
        return score

    # Seed only on a fresh study (avoid double-enqueue on resume).
    if len(study.trials) == 0:
        log.info("Enqueueing bare models + strong seed architectures")
        for m in models:
            study.enqueue_trial(_bare_params(m, models))

        if "grok" in models:
            study.enqueue_trial(
                {
                    **{f"gen_{m}": (m == "grok") for m in models},
                    "samples_per_model": 3,
                    "use_critic": True,
                    "use_ranker": True,
                    "top_k": 3,
                    "use_fuser": True,
                    "use_verifier": False,
                    "use_unit_tests": False,
                    "critic_model": "grok",
                    "ranker_model": "grok",
                    "fuser_model": "grok",
                    "verifier_model": "grok",
                    "unit_test_model": "grok",
                }
            )

        if "fable" in models:
            study.enqueue_trial(
                {
                    **{f"gen_{m}": (m == "fable") for m in models},
                    "samples_per_model": 3,
                    "use_critic": True,
                    "use_ranker": True,
                    "top_k": 3,
                    "use_fuser": True,
                    "use_verifier": False,
                    "use_unit_tests": False,
                    "critic_model": "fable",
                    "ranker_model": "fable",
                    "fuser_model": "fable",
                    "verifier_model": "fable",
                    "unit_test_model": "fable",
                }
            )

        if "claude" in models:
            study.enqueue_trial(
                {
                    **{f"gen_{m}": (m == "claude") for m in models},
                    "samples_per_model": 3,
                    "use_critic": True,
                    "use_ranker": True,
                    "top_k": 3,
                    "use_fuser": True,
                    "use_verifier": False,
                    "use_unit_tests": False,
                    "critic_model": "claude",
                    "ranker_model": "claude",
                    "fuser_model": "claude",
                    "verifier_model": "claude",
                    "unit_test_model": "claude",
                }
            )

        role = (
            "fable"
            if "fable" in models
            else ("claude" if "claude" in models else models[0])
        )
        study.enqueue_trial(
            {
                **{f"gen_{m}": True for m in models},
                "samples_per_model": 1,
                "use_critic": True,
                "use_ranker": True,
                "top_k": 3,
                "use_fuser": True,
                "use_verifier": False,
                "use_unit_tests": False,
                "critic_model": role,
                "ranker_model": role,
                "fuser_model": role,
                "verifier_model": role,
                "unit_test_model": role,
            }
        )

        if "grok" in models and "fable" in models:
            study.enqueue_trial(
                {
                    **{f"gen_{m}": (m in ("grok", "fable")) for m in models},
                    "samples_per_model": 1,
                    "use_critic": True,
                    "use_ranker": True,
                    "top_k": 2,
                    "use_fuser": True,
                    "use_verifier": False,
                    "use_unit_tests": False,
                    "critic_model": "fable",
                    "ranker_model": "fable",
                    "fuser_model": "fable",
                    "verifier_model": "fable",
                    "unit_test_model": "fable",
                }
            )

    completed = len(
        [t for t in study.trials if t.state == optuna.trial.TrialState.COMPLETE]
    )
    remaining = max(0, n_trials - completed)
    log.info(
        "ITAS study=%s completed=%d waiting=%d will_run=%d target=%d",
        study_name,
        completed,
        len(study.trials) - completed,
        remaining,
        n_trials,
    )
    if remaining > 0:
        study.optimize(objective, n_trials=remaining, show_progress_bar=False)

    best = study.best_trial
    best_arch = Architecture.from_dict(best.user_attrs["architecture"])
    best_arch.name = "itas_best"
    with open(study_dir / "best_architecture.json", "w", encoding="utf-8") as f:
        json.dump(
            {
                "val_accuracy": best.user_attrs.get("val_accuracy", best.value),
                "score": best.value,
                "complexity": best.user_attrs.get("complexity"),
                "describe": best_arch.describe(),
                "architecture": best_arch.to_dict(),
                "trial": best.number,
            },
            f,
            indent=2,
        )
    return best_arch, study, trial_log
