"""Tiny client for Gemini (and optionally Claude) that returns parsed JSON."""
import json
import os
import re
import time

import requests

from .util import log

GEMINI = "https://generativelanguage.googleapis.com/v1beta"
_available = None


def _gemini_models():
    global _available
    if _available is None:
        key = os.environ["GEMINI_API_KEY"]
        names, token = [], ""
        for _ in range(5):
            r = requests.get(f"{GEMINI}/models", params={"key": key, "pageSize": 200, "pageToken": token}, timeout=30)
            r.raise_for_status()
            js = r.json()
            names += [m["name"].removeprefix("models/") for m in js.get("models", [])
                      if "generateContent" in m.get("supportedGenerationMethods", [])]
            token = js.get("nextPageToken", "")
            if not token:
                break
        _available = names
    return _available


def resolve(prefs):
    """Pick the first model from the config list that this API key can actually use."""
    for p in prefs:
        if p.startswith("claude:"):
            if os.environ.get("ANTHROPIC_API_KEY"):
                return p
            continue
        if not os.environ.get("GEMINI_API_KEY"):
            continue
        avail = _gemini_models()
        if p in avail:
            return p
        # accept close names, e.g. "gemini-4-hydrogen" -> "gemini-4-hydrogen-preview-12-2026"
        close = sorted([a for a in avail if a.startswith(p)], key=len)
        if close:
            return close[0]
    raise RuntimeError(f"None of these models are available: {prefs}. "
                       f"Available: {', '.join(_gemini_models()) if os.environ.get('GEMINI_API_KEY') else '-'}")


def _extract_json(text):
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"[\[{].*[\]}]", text, re.S)
        if m:
            return json.loads(m.group(0))
        raise


def ask_json(model, system, user, temperature=0.3, max_tokens=4096):
    last = None
    for attempt in range(4):
        try:
            if model.startswith("claude:"):
                txt = _claude(model.split(":", 1)[1], system, user, temperature, max_tokens)
            else:
                txt = _gemini(model, system, user, temperature, max_tokens)
            return _extract_json(txt)
        except Exception as e:  # noqa
            last = e
            wait = 20 * (attempt + 1) if "429" in str(e) else 5 * (attempt + 1)
            log.warning("LLM %s attempt %d failed: %s (retry in %ss)", model, attempt + 1, str(e)[:200], wait)
            time.sleep(wait)
    raise last


def _gemini(model, system, user, temperature, max_tokens):
    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": user}]}],
        "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens,
                             "responseMimeType": "application/json"},
    }
    r = requests.post(f"{GEMINI}/models/{model}:generateContent",
                      params={"key": os.environ["GEMINI_API_KEY"]}, json=body, timeout=180)
    if r.status_code != 200:
        raise RuntimeError(f"Gemini HTTP {r.status_code}: {r.text[:300]}")
    js = r.json()
    parts = js["candidates"][0]["content"]["parts"]
    return "".join(p.get("text", "") for p in parts if not p.get("thought"))


def _claude(model, system, user, temperature, max_tokens):
    r = requests.post("https://api.anthropic.com/v1/messages", timeout=180, headers={
        "x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01",
        "content-type": "application/json"}, json={
        "model": model, "max_tokens": max_tokens, "temperature": temperature, "system": system,
        "messages": [{"role": "user", "content": user + "\n\nReply with JSON only."}]})
    if r.status_code != 200:
        raise RuntimeError(f"Claude HTTP {r.status_code}: {r.text[:300]}")
    return "".join(b.get("text", "") for b in r.json()["content"])
