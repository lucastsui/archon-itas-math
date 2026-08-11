"""Multi-model clients: Grok CLI, Claude CLI (Opus max effort), DeepSeek V4 Flash HTTP."""

from __future__ import annotations

import json
import logging
import os
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import requests

log = logging.getLogger("archon.models")

# Serialize CLI clients that are not safe for heavy concurrent process spam
_claude_lock = threading.Lock()
_grok_lock = threading.Lock()


@dataclass
class ModelResponse:
    model: str
    text: str
    latency_s: float
    raw: Any = None
    error: str | None = None


@dataclass
class ModelClient:
    name: str
    call_log: list[dict] = field(default_factory=list)
    log_path: Path | None = None

    def generate(
        self,
        prompt: str,
        *,
        system: str | None = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        label: str = "",
    ) -> ModelResponse:
        raise NotImplementedError

    def _record(self, entry: dict) -> None:
        self.call_log.append(entry)
        if self.log_path:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")


class ClaudeClient(ModelClient):
    """Claude via Claude Code CLI (Opus / Fable / etc.) with configurable effort."""

    def __init__(
        self,
        model: str = "opus",
        effort: str = "max",
        name: str | None = None,
        log_path: Path | None = None,
        timeout_s: int = 600,
    ):
        # name is the Archon pool key (e.g. "claude", "fable"); model is the CLI id
        super().__init__(name=name or "claude", log_path=log_path)
        self.model = model
        self.effort = effort
        self.timeout_s = timeout_s

    def generate(
        self,
        prompt: str,
        *,
        system: str | None = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        label: str = "",
    ) -> ModelResponse:
        full = prompt if not system else f"{system}\n\n{prompt}"
        # Do not use --bare: it ignores OAuth session and requires ANTHROPIC_API_KEY only.
        # Disable tools so MATH prompts stay pure text completions.
        cmd = [
            "claude",
            "-p",
            full,
            "--output-format",
            "text",
            "--model",
            self.model,
            "--effort",
            self.effort,
            "--dangerously-skip-permissions",
            "--disallowedTools",
            "Bash,Edit,Write,Read,Glob,Grep,WebSearch,WebFetch,NotebookEdit,Agent,Task",
        ]
        t0 = time.time()
        try:
            with _claude_lock:
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=self.timeout_s,
                    env=os.environ.copy(),
                )
            latency = time.time() - t0
            text = (proc.stdout or "").strip()
            err = None
            if proc.returncode != 0 and not text:
                err = (proc.stderr or f"exit {proc.returncode}")[:2000]
                text = f"[ERROR] {err}"
            resp = ModelResponse(model=self.name, text=text, latency_s=latency, error=err)
        except Exception as e:
            latency = time.time() - t0
            resp = ModelResponse(
                model=self.name, text=f"[ERROR] {e}", latency_s=latency, error=str(e)
            )
        self._record(
            {
                "ts": time.time(),
                "model": self.name,
                "label": label,
                "latency_s": resp.latency_s,
                "error": resp.error,
                "prompt_preview": full[:500],
                "response_preview": resp.text[:1000],
                "response_len": len(resp.text),
            }
        )
        return resp


class GrokClient(ModelClient):
    """Grok via Grok CLI."""

    def __init__(
        self,
        model: str = "grok-4.5",
        log_path: Path | None = None,
        timeout_s: int = 600,
    ):
        super().__init__(name="grok", log_path=log_path)
        self.model = model
        self.timeout_s = timeout_s

    def generate(
        self,
        prompt: str,
        *,
        system: str | None = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        label: str = "",
    ) -> ModelResponse:
        full = prompt if not system else f"{system}\n\n{prompt}"
        cmd = ["grok", "-p", full, "-m", self.model]
        t0 = time.time()
        try:
            with _grok_lock:
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=self.timeout_s,
                )
            latency = time.time() - t0
            text = (proc.stdout or "").strip()
            # grok CLI may print status noise; keep full stdout
            err = None
            if proc.returncode != 0 and not text:
                err = (proc.stderr or f"exit {proc.returncode}")[:2000]
                text = f"[ERROR] {err}"
            resp = ModelResponse(model=self.name, text=text, latency_s=latency, error=err)
        except Exception as e:
            latency = time.time() - t0
            resp = ModelResponse(
                model=self.name, text=f"[ERROR] {e}", latency_s=latency, error=str(e)
            )
        self._record(
            {
                "ts": time.time(),
                "model": self.name,
                "label": label,
                "latency_s": resp.latency_s,
                "error": resp.error,
                "prompt_preview": full[:500],
                "response_preview": resp.text[:1000],
                "response_len": len(resp.text),
            }
        )
        return resp


class DeepSeekClient(ModelClient):
    """DeepSeek V4 Flash via OpenAI-compatible llama-server (direct HTTP)."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8080/v1",
        model: str = "deepseek-v4-flash",
        log_path: Path | None = None,
        timeout_s: int = 300,
    ):
        super().__init__(name="deepseek", log_path=log_path)
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_s = timeout_s
        self.session = requests.Session()

    def generate(
        self,
        prompt: str,
        *,
        system: str | None = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        label: str = "",
    ) -> ModelResponse:
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        t0 = time.time()
        try:
            r = self.session.post(
                f"{self.base_url}/chat/completions",
                json=payload,
                timeout=self.timeout_s,
            )
            latency = time.time() - t0
            r.raise_for_status()
            data = r.json()
            msg = data["choices"][0]["message"]
            content = (msg.get("content") or "").strip()
            reasoning = (msg.get("reasoning_content") or "").strip()
            # DeepSeek-V4-Flash often puts chain-of-thought in reasoning_content
            # and the final answer in content (or only reasoning if truncated).
            if content and reasoning:
                text = reasoning + "\n\n" + content
            else:
                text = content or reasoning
            resp = ModelResponse(
                model=self.name, text=text.strip(), latency_s=latency, raw=data
            )
        except Exception as e:
            latency = time.time() - t0
            resp = ModelResponse(
                model=self.name, text=f"[ERROR] {e}", latency_s=latency, error=str(e)
            )
        self._record(
            {
                "ts": time.time(),
                "model": self.name,
                "label": label,
                "latency_s": resp.latency_s,
                "error": resp.error,
                "prompt_preview": prompt[:500],
                "response_preview": resp.text[:1000],
                "response_len": len(resp.text),
            }
        )
        return resp


def build_clients(cfg: dict, logs_dir: Path) -> dict[str, ModelClient]:
    """Build clients for every name in cfg['models'] (and known aliases)."""
    clients: dict[str, ModelClient] = {}
    pool = list(cfg.get("models") or ["grok", "claude", "deepseek"])

    # Always available builders
    builders = {
        "claude": lambda: ClaudeClient(
            name="claude",
            model=cfg.get("claude_model", "opus"),
            effort=cfg.get("claude_effort", "max"),
            log_path=logs_dir / "calls_claude.jsonl",
        ),
        "fable": lambda: ClaudeClient(
            name="fable",
            model=cfg.get("fable_model", "fable"),
            effort=cfg.get("fable_effort", "max"),
            log_path=logs_dir / "calls_fable.jsonl",
        ),
        "grok": lambda: GrokClient(
            model=cfg.get("grok_model", "grok-4.5"),
            log_path=logs_dir / "calls_grok.jsonl",
        ),
        "deepseek": lambda: DeepSeekClient(
            base_url=cfg.get("deepseek_base_url", "http://127.0.0.1:8080/v1"),
            model=cfg.get("deepseek_model", "deepseek-v4-flash"),
            log_path=logs_dir / "calls_deepseek.jsonl",
            timeout_s=int(cfg.get("deepseek_timeout_s", 600)),
        ),
    }

    for name in pool:
        if name not in builders:
            raise KeyError(f"Unknown model key {name!r}; known={list(builders)}")
        clients[name] = builders[name]()

    # Ensure deepseek timeout is generous for MATH
    if "deepseek" in clients:
        clients["deepseek"].timeout_s = int(cfg.get("deepseek_timeout_s", 600))

    return clients
