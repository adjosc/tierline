"""AI guardrails: retries, and model drafts that invent numbers or drop markers are discarded."""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tierline.config import settings  # noqa: E402
from tierline.guard import check_model_text  # noqa: E402
from tierline.llm import LLM, LLMError  # noqa: E402
from tierline.modules import load_sample, run_module  # noqa: E402

CFG = replace(settings, llm_provider="local", llm_retries=2)


class FakeLLM(LLM):
    """Returns a scripted reply (a string, or a function of the prompt)."""

    def __init__(self, reply):
        super().__init__(CFG, sleep=lambda s: None)
        self.reply = reply

    def _local(self, system, prompt, max_tokens):
        return self.reply(prompt) if callable(self.reply) else self.reply


def test_good_rewrite_is_used():
    llm = FakeLLM(lambda prompt: "Polished:\n" + prompt)
    r = run_module("eight_d", load_sample("eight_d"), CFG, llm)
    assert r.draft_source == "model" and r.draft.startswith("Polished:")


def test_invented_number_rejected():
    def reply(prompt):
        return prompt.replace("Suspect qty 1200", "Suspect qty 1200 and 37,500 parts reworked")
    r = run_module("eight_d", load_sample("eight_d"), CFG, FakeLLM(reply))
    assert r.draft_source == "template"
    msg = next(f["message"] for f in r.findings if f["code"] == "MODEL_DRAFT_REJECTED")
    assert "37500" in msg


def test_dropped_markers_rejected():
    r = run_module("eight_d", load_sample("eight_d"), CFG, FakeLLM(lambda p: p.replace("[to complete]", "N/A")))
    assert r.draft_source == "template"


def test_false_claim_rejected():
    r = run_module("edi_release", load_sample("edi_release"), CFG,
                   FakeLLM(lambda p: p + "\nThe ASN has been sent."))
    assert r.draft_source == "template"


def test_price_change_rejected_in_quote():
    def reply(prompt):
        return prompt.replace("$63.66", "$59.99")
    r = run_module("quoting", load_sample("quoting"), CFG, FakeLLM(reply))
    assert r.draft_source == "template" and "$63.66" in r.draft


def test_retries_then_succeeds():
    calls = []

    class Flaky(FakeLLM):
        def _local(self, system, prompt, max_tokens):
            calls.append(1)
            if len(calls) < 3:
                raise LLMError("busy", retryable=True)
            return prompt

    out = Flaky("x").complete("s", "hello 5")
    assert out == "hello 5" and len(calls) == 3


def test_non_retryable_fails_fast_and_rules_still_work():
    calls = []

    class Broken(FakeLLM):
        def _local(self, system, prompt, max_tokens):
            calls.append(1)
            raise LLMError("bad request")

    r = run_module("cert_check", load_sample("cert_check"), CFG, Broken("x"))
    assert len(calls) == 1 and r.draft_source == "template"
    assert r.outputs["verdict"] == "reject"
    assert "MODEL_UNAVAILABLE" in [f["code"] for f in r.findings]


def test_check_model_text_basics():
    t = "Qty 1,200 due 2026-12-28 [to confirm]"
    assert check_model_text("Quantity 1200, due 2026-12-28. [to confirm]", t) == []
    assert check_model_text("Quantity 1300, due 2026-12-28. [to confirm]", t)
