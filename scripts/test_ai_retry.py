"""Transient model-network failures: one retry, then a friendly fallback reason.

Regression for the `_ssl.c:984: The handshake operation timed out` incident:
the raw socket error must never be shown to a user, and a single handshake
blip must not immediately drop the call to the rule-based read.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
os.environ["USE_MOCK_DATA"] = "true"
os.environ["DEEPSEEK_API_KEY"] = "unit-test-key"

import streamlit as st  # noqa: E402

from hsi_dashboard import ai_insight as ai  # noqa: E402
from hsi_dashboard.i18n import _MESSAGES, t  # noqa: E402

ok = 0


def check(cond, label):
    global ok
    assert cond, "FAIL: " + label
    ok += 1
    print("  ok", label)


HANDSHAKE = "_ssl.c:984: The handshake operation timed out"

# ---------------------------------------------------------- classification
check(ai.is_transient_llm_error(
    urllib.error.URLError(TimeoutError(HANDSHAKE))), "URLError handshake is transient")
check(ai.is_transient_llm_error(RuntimeError(HANDSHAKE)),
      "converted RuntimeError handshake is transient")
check(ai.is_transient_llm_error(RuntimeError("HTTP 503: upstream busy")),
      "HTTP 5xx is transient")
check(not ai.is_transient_llm_error(RuntimeError("HTTP 401: invalid key")),
      "HTTP 401 is not retried")
check(not ai.is_transient_llm_error(RuntimeError("Empty model content (finish_reason=length).")),
      "empty content is not a network failure")
check(ai.is_transient_llm_error(urllib.error.HTTPError(
    "https://example.invalid", 429, "Too Many Requests", {}, None)),
    "rate limit is transient")

# ------------------------------------------------------- user-facing reasons
for lang in ("zh-Hant", "en"):
    st.session_state["lang"] = lang
    r = ai.friendly_llm_reason(RuntimeError(HANDSHAKE))
    check("_ssl.c" not in r and "984" not in r and "handshake" not in r.lower(),
          f"{lang}: no raw socket error in UI text")
    check("逾時" in r if lang == "zh-Hant" else "timed out" in r.lower(),
          f"{lang}: timeout phrasing used")
    check("401" in ai.friendly_llm_reason(RuntimeError("HTTP 401: bad key")),
          f"{lang}: HTTP code kept for service errors")
    check(ai.friendly_llm_reason(RuntimeError("mystery")) and
          "mystery" not in ai.friendly_llm_reason(RuntimeError("mystery")),
          f"{lang}: unknown errors degrade to a generic message")
    for k in ("ai_err_timeout", "ai_err_network", "ai_err_http", "ai_err_other"):
        check(k in _MESSAGES[lang], f"i18n {lang}/{k}")
    check("{err}" in _MESSAGES[lang]["ai_fail_fallback"],
          f"i18n {lang} fallback still takes the reason")
st.session_state["lang"] = "zh-Hant"


class _Resp:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return json.dumps({"choices": [{"message": {"content": "OK"}}]}).encode()


def _run_with_fake(fail_times):
    calls = {"n": 0}

    def fake_urlopen(req, timeout=None):
        calls["n"] += 1
        if calls["n"] <= fail_times:
            raise urllib.error.URLError(TimeoutError(HANDSHAKE))
        return _Resp()

    orig_urlopen = ai.urllib.request.urlopen
    orig_sleep = ai.time.sleep
    ai.urllib.request.urlopen = fake_urlopen
    ai.time.sleep = lambda s: None
    try:
        return ai.call_deepseek_chat({}, "zh-Hant"), calls["n"]
    finally:
        ai.urllib.request.urlopen = orig_urlopen
        ai.time.sleep = orig_sleep


text, n = _run_with_fake(1)
check(text == "OK" and n == 2, "one handshake blip is retried and succeeds")

try:
    _run_with_fake(2)
    raise AssertionError("permanent failure should raise")
except RuntimeError as e:
    check(HANDSHAKE in str(e), "after retries the error is still raised for fallback")
    check(n == 2, "retry budget is exactly one extra attempt")

check("稍後可再按一次" in t("ai_fail_fallback", err=t("ai_err_timeout")),
      "fallback message tells the user it is retryable")

print(f"\nPASS {ok} checks")
