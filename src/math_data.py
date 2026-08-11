"""MATH benchmark loading, answer extraction, and grading."""

from __future__ import annotations

import json
import logging
import random
import re
import urllib.request
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("archon.math_data")


@dataclass
class MathProblem:
    uid: str
    problem: str
    solution: str
    answer: str
    level: str = ""
    subject: str = ""
    unique_id: str = ""


def download_math500(url: str, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.stat().st_size > 0:
        log.info("Using cached MATH data at %s", dest)
        return dest
    log.info("Downloading MATH from %s", url)
    urllib.request.urlretrieve(url, dest)
    return dest


def load_math500(path: Path) -> list[MathProblem]:
    problems: list[MathProblem] = []
    with open(path, encoding="utf-8") as f:
        for i, line in enumerate(f):
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            # MATH-500 fields: problem, solution, answer, subject, level, unique_id
            ans = row.get("answer") or extract_boxed(row.get("solution", "")) or ""
            problems.append(
                MathProblem(
                    uid=str(row.get("unique_id") or row.get("id") or i),
                    problem=row["problem"],
                    solution=row.get("solution", ""),
                    answer=str(ans).strip(),
                    level=str(row.get("level", "")),
                    subject=str(row.get("subject", "")),
                    unique_id=str(row.get("unique_id", "")),
                )
            )
    log.info("Loaded %d MATH problems from %s", len(problems), path)
    return problems


def split_val_test(
    problems: list[MathProblem],
    val_size: int,
    test_size: int,
    seed: int = 42,
) -> tuple[list[MathProblem], list[MathProblem]]:
    """Paper-style random sample; non-overlapping val and test."""
    rng = random.Random(seed)
    idxs = list(range(len(problems)))
    rng.shuffle(idxs)
    if val_size + test_size > len(problems):
        raise ValueError(
            f"val_size+test_size={val_size + test_size} > n={len(problems)}"
        )
    val_idx = idxs[:val_size]
    test_idx = idxs[val_size : val_size + test_size]
    val = [problems[i] for i in val_idx]
    test = [problems[i] for i in test_idx]
    return val, test


# --- Answer extraction / normalization (Hendrycks MATH style) ---

def extract_boxed(text: str) -> str | None:
    if not text:
        return None
    # Prefer last \boxed{...} with nested brace matching
    key = r"\boxed"
    if key not in text and "\\boxed" not in text:
        # fallback: last "answer is" pattern
        m = re.search(
            r"(?:final answer|answer)\s*(?:is|:)\s*\$?([^.\n$]+)\$?",
            text,
            flags=re.I,
        )
        return m.group(1).strip() if m else None

    idx = text.rfind("\\boxed")
    if idx < 0:
        return None
    i = idx + len("\\boxed")
    while i < len(text) and text[i].isspace():
        i += 1
    if i >= len(text):
        return None
    if text[i] == "{":
        depth = 0
        start = i + 1
        for j in range(i, len(text)):
            if text[j] == "{":
                depth += 1
            elif text[j] == "}":
                depth -= 1
                if depth == 0:
                    return text[start:j].strip()
        return None
    # \boxed 42
    m = re.match(r"([^\s$]+)", text[i:])
    return m.group(1) if m else None


def _strip_string(s: str) -> str:
    s = s.replace("\n", "")
    s = s.replace("\\!", "")
    s = s.replace("\\\\", "\\")
    s = s.replace("tfrac", "frac")
    s = s.replace("dfrac", "frac")
    s = s.replace("\\left", "")
    s = s.replace("\\right", "")
    s = s.replace("^{\\circ}", "")
    s = s.replace("^\\circ", "")
    s = s.replace("\\$", "")
    s = s.replace("\\%", "")
    s = s.replace("%", "")
    s = s.replace(" .", ".")
    s = s.replace(". ", ".")
    if s.startswith("."):
        s = "0" + s
    if s and s[-1] == ".":
        s = s[:-1]
    s = s.replace(" ", "")
    s = s.replace("{,}", "")
    s = s.replace(",", "")
    # remove \text{...}
    s = re.sub(r"\\text\{([^}]*)\}", r"\1", s)
    s = re.sub(r"\\mathrm\{([^}]*)\}", r"\1", s)
    s = s.replace("\\infty", "infty")
    # frac normalization: \frac{a}{b} -> a/b for simple cases handled later
    return s


def normalize_answer(ans: str | None) -> str:
    if ans is None:
        return ""
    ans = str(ans).strip()
    # remove outer $
    if ans.startswith("$") and ans.endswith("$"):
        ans = ans[1:-1]
    ans = _strip_string(ans)
    # simple frac: \frac{a}{b}
    m = re.fullmatch(r"\\frac\{([^{}]+)\}\{([^{}]+)\}", ans)
    if m:
        ans = f"{m.group(1)}/{m.group(2)}"
    return ans.lower()


def _sympy_equal(a: str, b: str) -> bool:
    """True if sympy can prove a and b are algebraically equal."""
    try:
        import sympy
        from sympy.parsing.sympy_parser import (
            implicit_multiplication_application,
            parse_expr,
            standard_transformations,
        )

        transforms = standard_transformations + (implicit_multiplication_application,)

        def prep(s: str) -> str:
            s = s.replace("^", "**")
            s = re.sub(r"\\frac\{([^{}]+)\}\{([^{}]+)\}", r"(\1)/(\2)", s)
            s = s.replace("\\pi", "pi").replace("\\cdot", "*").replace("\\times", "*")
            s = s.replace("{", "(").replace("}", ")")
            s = re.sub(r"\\sqrt\{([^{}]+)\}", r"sqrt(\1)", s)
            s = s.replace("\\", "")
            return s

        ea = parse_expr(prep(a), transformations=transforms, evaluate=True)
        eb = parse_expr(prep(b), transformations=transforms, evaluate=True)
        diff = sympy.simplify(ea - eb)
        return diff == 0
    except Exception:
        return False


def grade_answer(pred_text: str, gold: str) -> tuple[bool, str]:
    pred = extract_boxed(pred_text)
    if pred is None:
        # last-line heuristic
        lines = [ln.strip() for ln in pred_text.strip().splitlines() if ln.strip()]
        pred = lines[-1] if lines else ""
    p_n = normalize_answer(pred)
    g_n = normalize_answer(gold)
    if not p_n and not g_n:
        return False, pred or ""
    if p_n == g_n:
        return True, pred or ""
    # numeric fuzzy
    try:
        if abs(float(p_n) - float(g_n)) < 1e-6:
            return True, pred or ""
    except Exception:
        pass
    # fraction a/b vs float
    try:
        if "/" in p_n:
            a, b = p_n.split("/", 1)
            if abs(float(a) / float(b) - float(g_n)) < 1e-6:
                return True, pred or ""
        if "/" in g_n:
            a, b = g_n.split("/", 1)
            if abs(float(p_n) - float(a) / float(b)) < 1e-6:
                return True, pred or ""
    except Exception:
        pass
    # symbolic equivalence (catches equivalent algebraic forms)
    if _sympy_equal(p_n, g_n) or _sympy_equal(str(pred), str(gold)):
        return True, pred or ""
    return False, pred or ""


def accuracy(results: list[dict]) -> float:
    if not results:
        return 0.0
    return sum(1 for r in results if r.get("correct")) / len(results)
