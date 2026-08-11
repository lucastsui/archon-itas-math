"""Archon layered inference-time architecture executor."""

from __future__ import annotations

import ast
import logging
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from typing import Any

from models import ModelClient
from prompts import (
    make_critic_prompt,
    make_fuser_prompt,
    make_ranker_prompt,
    make_unit_test_evaluator_prompt,
    make_unit_test_generator_prompt,
    make_verifier_reasoning_prompt,
    make_verifier_verdict_prompt,
)

log = logging.getLogger("archon.engine")


@dataclass
class Architecture:
    """Searchable Archon configuration (paper-style modular stack)."""

    generator_models: list[str]
    samples_per_model: int = 1
    use_critic: bool = False
    use_ranker: bool = False
    top_k: int = 5
    use_fuser: bool = True
    use_verifier: bool = False
    use_unit_tests: bool = False
    unit_test_cap: int = 5
    critic_model: str = "claude"
    ranker_model: str = "claude"
    fuser_model: str = "claude"
    verifier_model: str = "claude"
    unit_test_model: str = "claude"
    temperature: float = 0.7
    max_tokens: int = 4096
    name: str = "archon"

    def to_dict(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict) -> "Architecture":
        return Architecture(**{k: v for k, v in d.items() if k in Architecture.__dataclass_fields__})

    def describe(self) -> str:
        gens = "+".join(f"{m}x{self.samples_per_model}" for m in self.generator_models)
        parts = [f"gen[{gens}]"]
        if self.use_unit_tests:
            parts.append(f"utests({self.unit_test_model})")
        if self.use_critic:
            parts.append(f"critic({self.critic_model})")
        if self.use_ranker:
            parts.append(f"rank@top{self.top_k}({self.ranker_model})")
        if self.use_verifier:
            parts.append(f"verify({self.verifier_model})")
        if self.use_fuser:
            parts.append(f"fuse({self.fuser_model})")
        elif self.use_ranker:
            parts.append("pick_top1")
        return " -> ".join(parts)


@dataclass
class ArchonTrace:
    candidates: list[dict] = field(default_factory=list)
    critiques: list[str] = field(default_factory=list)
    ranked_order: list[int] = field(default_factory=list)
    unit_tests: list[str] = field(default_factory=list)
    unit_test_scores: list[int] = field(default_factory=list)
    verified: list[bool] = field(default_factory=list)
    final_text: str = ""
    final_model: str = ""


def _parse_rank_order(text: str, n: int) -> list[int]:
    """Parse '[4] > [2] > [1]' style ranking into 0-based indices."""
    order: list[int] = []
    for m in re.finditer(r"\[(\d+)\]", text):
        idx = int(m.group(1)) - 1
        if 0 <= idx < n and idx not in order:
            order.append(idx)
    # fill missing
    for i in range(n):
        if i not in order:
            order.append(i)
    return order


def _parse_unit_tests(text: str) -> list[str]:
    text = text.strip()
    # try python list
    try:
        start = text.find("[")
        end = text.rfind("]")
        if start >= 0 and end > start:
            obj = ast.literal_eval(text[start : end + 1])
            if isinstance(obj, list):
                return [str(x) for x in obj if str(x).strip()]
    except Exception:
        pass
    # numbered lines
    lines = []
    for ln in text.splitlines():
        ln = ln.strip().lstrip("-*").strip()
        ln = re.sub(r"^\d+[\).:\s]+", "", ln)
        if ln and not ln.lower().startswith("query"):
            lines.append(ln)
    return lines[:10] if lines else ["The answer is mathematically correct."]


def _count_passed(text: str) -> int:
    return len(re.findall(r"\[Passed\]", text, flags=re.I))


def _is_correct_verdict(text: str) -> bool:
    # last verdict wins
    corrects = list(re.finditer(r"\[Correct\]|\[Incorrect\]", text, flags=re.I))
    if not corrects:
        return True  # fail open if no verdict
    return corrects[-1].group(0).lower() == "[correct]"


class ArchonEngine:
    def __init__(
        self,
        clients: dict[str, ModelClient],
        system_prompt: str,
        max_workers: int = 3,
    ):
        self.clients = clients
        self.system_prompt = system_prompt
        self.max_workers = max_workers

    def _client(self, name: str) -> ModelClient:
        if name not in self.clients:
            raise KeyError(f"Unknown model {name}")
        return self.clients[name]

    def _gen_one(
        self, model: str, prompt: str, temperature: float, max_tokens: int, label: str
    ) -> dict:
        c = self._client(model)
        resp = c.generate(
            prompt,
            system=self.system_prompt,
            temperature=temperature,
            max_tokens=max_tokens,
            label=label,
        )
        return {
            "model": model,
            "text": resp.text,
            "latency_s": resp.latency_s,
            "error": resp.error,
        }

    def run(self, query: str, arch: Architecture, problem_id: str = "") -> ArchonTrace:
        trace = ArchonTrace()
        pid = problem_id or "q"

        # --- Layer 1: Generators (parallel) ---
        jobs = []
        for model in arch.generator_models:
            for s in range(arch.samples_per_model):
                jobs.append((model, s))

        candidates: list[dict] = []
        with ThreadPoolExecutor(max_workers=self.max_workers) as ex:
            futs = {
                ex.submit(
                    self._gen_one,
                    model,
                    query,
                    arch.temperature,
                    arch.max_tokens,
                    f"{pid}/gen/{model}/{s}",
                ): (model, s)
                for model, s in jobs
            }
            for fut in as_completed(futs):
                candidates.append(fut.result())

        # stable order by model list then sample
        def sort_key(c: dict) -> tuple:
            try:
                mi = arch.generator_models.index(c["model"])
            except ValueError:
                mi = 99
            return (mi, c.get("text", "")[:20])

        candidates = sorted(candidates, key=sort_key)
        trace.candidates = candidates
        texts = [c["text"] for c in candidates]

        if not texts:
            trace.final_text = ""
            return trace

        # Bare single path
        if (
            len(texts) == 1
            and not arch.use_critic
            and not arch.use_ranker
            and not arch.use_fuser
            and not arch.use_verifier
            and not arch.use_unit_tests
        ):
            trace.final_text = texts[0]
            trace.final_model = candidates[0]["model"]
            return trace

        critiques: list[str] | None = None

        # --- Unit tests (optional; score candidates) ---
        if arch.use_unit_tests and len(texts) > 1:
            ut_client = self._client(arch.unit_test_model)
            ut_prompt = make_unit_test_generator_prompt(query, arch.unit_test_cap)
            ut_resp = ut_client.generate(
                ut_prompt, temperature=0.3, max_tokens=1024, label=f"{pid}/ut_gen"
            )
            unit_tests = _parse_unit_tests(ut_resp.text)
            trace.unit_tests = unit_tests
            scores = []
            for i, t in enumerate(texts):
                ev = ut_client.generate(
                    make_unit_test_evaluator_prompt(query, t, unit_tests),
                    temperature=0.0,
                    max_tokens=1024,
                    label=f"{pid}/ut_eval/{i}",
                )
                scores.append(_count_passed(ev.text))
            trace.unit_test_scores = scores
            # sort candidates by score desc
            order = sorted(range(len(texts)), key=lambda i: scores[i], reverse=True)
            candidates = [candidates[i] for i in order]
            texts = [texts[i] for i in order]

        # --- Critic ---
        if arch.use_critic and len(texts) > 0:
            critic = self._client(arch.critic_model)
            crit_text = critic.generate(
                make_critic_prompt(query, texts),
                temperature=0.3,
                max_tokens=arch.max_tokens,
                label=f"{pid}/critic",
            ).text
            # split critiques roughly by [n]
            parts = re.split(r"\n(?=\[\d+\])", crit_text)
            critiques = []
            for i in range(len(texts)):
                matched = None
                for p in parts:
                    if p.strip().startswith(f"[{i + 1}]"):
                        matched = p.strip()
                        break
                critiques.append(matched or crit_text)
            trace.critiques = critiques

        # --- Ranker ---
        if arch.use_ranker and len(texts) > 1:
            ranker = self._client(arch.ranker_model)
            rank_text = ranker.generate(
                make_ranker_prompt(texts, query, critiques),
                temperature=0.2,
                max_tokens=1024,
                label=f"{pid}/ranker",
            ).text
            order = _parse_rank_order(rank_text, len(texts))
            trace.ranked_order = order
            k = max(1, min(arch.top_k, len(texts)))
            keep = order[:k]
            candidates = [candidates[i] for i in keep]
            texts = [texts[i] for i in keep]
            if critiques:
                critiques = [critiques[i] for i in keep]

        # --- Verifier (filter incorrect) ---
        if arch.use_verifier and texts:
            verifier = self._client(arch.verifier_model)
            kept_c, kept_t, kept_cr, verified = [], [], [], []
            for i, t in enumerate(texts):
                reasoning = verifier.generate(
                    make_verifier_reasoning_prompt(query, t),
                    temperature=0.2,
                    max_tokens=1024,
                    label=f"{pid}/verify_reason/{i}",
                ).text
                verdict = verifier.generate(
                    make_verifier_verdict_prompt(query, t, reasoning),
                    temperature=0.0,
                    max_tokens=512,
                    label=f"{pid}/verify_verdict/{i}",
                ).text
                ok = _is_correct_verdict(verdict)
                verified.append(ok)
                if ok:
                    kept_c.append(candidates[i])
                    kept_t.append(t)
                    if critiques:
                        kept_cr.append(critiques[i])
            trace.verified = verified
            if kept_t:
                candidates, texts = kept_c, kept_t
                critiques = kept_cr if critiques else None
            # if all failed, keep original top list

        # --- Fuser or pick top ---
        if arch.use_fuser and texts:
            fuser = self._client(arch.fuser_model)
            fuse_prompt = make_fuser_prompt(query, texts, critiques)
            # Ensure math boxing instruction survives fusion
            fuse_prompt += (
                "\n\nFor this mathematics problem, put the final answer in \\boxed{}."
            )
            out = fuser.generate(
                fuse_prompt,
                system=self.system_prompt,
                temperature=arch.temperature,
                max_tokens=arch.max_tokens,
                label=f"{pid}/fuser",
            )
            trace.final_text = out.text
            trace.final_model = arch.fuser_model
        else:
            trace.final_text = texts[0]
            trace.final_model = candidates[0]["model"]

        return trace


def bare_architecture(model: str) -> Architecture:
    return Architecture(
        generator_models=[model],
        samples_per_model=1,
        use_critic=False,
        use_ranker=False,
        use_fuser=False,
        use_verifier=False,
        use_unit_tests=False,
        name=f"bare_{model}",
    )
