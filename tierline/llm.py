"""One small client for the Claude API or a local OpenAI-compatible server.

Provider is chosen by TIERLINE_LLM_PROVIDER: "none", "anthropic" or "local".
"local" works with Ollama (http://localhost:11434/v1) and LM Studio
(http://localhost:1234/v1), both of which speak the OpenAI chat API.

Network errors, timeouts, 429 and 5xx responses are retried with backoff
(TIERLINE_LLM_RETRIES, default 2 retries). Anything else fails fast, and every
caller falls back to the rules-based output.
"""

from __future__ import annotations

import time

import httpx

from .config import Settings, settings as default_settings


class LLMError(RuntimeError):
    def __init__(self, message: str, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


class LLM:
    def __init__(self, cfg: Settings | None = None, sleep=time.sleep):
        self.cfg = cfg or default_settings
        self._sleep = sleep

    @property
    def enabled(self) -> bool:
        p = self.cfg.llm_provider
        return p == "local" or (p == "anthropic" and bool(self.cfg.anthropic_api_key))

    @property
    def label(self) -> str:
        if self.cfg.llm_provider == "anthropic":
            return f"Claude API ({self.cfg.anthropic_model})"
        if self.cfg.llm_provider == "local":
            return f"Local model ({self.cfg.local_model})"
        return "Rules only (no model)"

    def complete(self, system: str, prompt: str, max_tokens: int = 1500) -> str:
        if not self.enabled:
            raise LLMError("No LLM provider configured")
        call = self._anthropic if self.cfg.llm_provider == "anthropic" else self._local
        retries = max(0, int(getattr(self.cfg, "llm_retries", 2)))
        for attempt in range(retries + 1):
            try:
                return call(system, prompt, max_tokens)
            except LLMError as exc:
                if not exc.retryable or attempt == retries:
                    raise
                self._sleep(min(2 ** attempt, 8))
        raise LLMError("unreachable")  # pragma: no cover

    def _post(self, url: str, **kwargs) -> httpx.Response:
        try:
            r = httpx.post(url, timeout=self.cfg.llm_timeout_s, **kwargs)
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            raise LLMError(f"Model server not reachable at {url}: {exc}", retryable=True) from exc
        except httpx.HTTPError as exc:
            raise LLMError(f"Model request failed: {exc}") from exc
        if r.status_code == 429 or r.status_code >= 500:
            raise LLMError(f"Model server busy or failing ({r.status_code})", retryable=True)
        if r.status_code >= 400:
            raise LLMError(f"Model error {r.status_code}: {r.text[:300]}")
        return r

    def _anthropic(self, system: str, prompt: str, max_tokens: int) -> str:
        r = self._post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": self.cfg.anthropic_api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json={
                "model": self.cfg.anthropic_model,
                "max_tokens": max_tokens,
                "system": system,
                "messages": [{"role": "user", "content": prompt}],
            },
        )
        try:
            data = r.json()
            return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        except (ValueError, AttributeError) as exc:
            raise LLMError(f"Unexpected Claude API response: {exc}") from exc

    def _local(self, system: str, prompt: str, max_tokens: int) -> str:
        url = self.cfg.local_base_url.rstrip("/") + "/chat/completions"
        r = self._post(
            url,
            json={
                "model": self.cfg.local_model,
                "max_tokens": max_tokens,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": prompt},
                ],
            },
        )
        try:
            return r.json()["choices"][0]["message"]["content"] or ""
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMError(f"Unexpected local model response: {exc}") from exc
