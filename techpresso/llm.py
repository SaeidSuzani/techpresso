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
            r = requests.get(f"{GEMINI}/models", params={"pageSize": 200, "pageToken": token},
                             headers={"x-goog-api-key": key}, timeout=30)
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


def resolve_all(prefs):
    """All usable models from the list, in order (the first is preferred, the rest are fallbacks)."""
    out = []
    for p in prefs:
        try:
            out.append(resolve([p]))
        except RuntimeError:
            pass
    if not out:
        resolve(prefs)  # raises a helpful error listing the available models
    return list(dict.fromkeys(out))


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


def ask_json(model, system, user, temperature=0.3, max_tokens=4096, images=None, rounds=3):
    """model can be one name or a list: if a model is overloaded or failing, the next one is used."""
    models = model if isinstance(model, list) else [model]
    last = temp = None
    for rnd in range(rounds):  # if every model is busy, wait a little and go round again
        if rnd:
            if not temp:
                break
            log.info("all models busy, waiting %ds before trying again", 30 * rnd)
            time.sleep(30 * rnd)
            temp = None
        r = _ask_round(models, system, user, temperature, max_tokens, images)
        if r[0] is not None:
            return r[0]
        last, temp = r[1], r[2] or None
    # if any model was just overloaded, report that (so the item waits and retries) rather than e.g. a 404
    raise temp or last


def _ask_round(models, system, user, temperature, max_tokens, images=None):
    last = temp = None
    for m in models:
        for attempt in range(3):
            try:
                if m.startswith("claude:"):
                    txt = _claude(m.split(":", 1)[1], system, user, temperature, max_tokens, images)
                else:
                    txt = _gemini(m, system, user, temperature, max_tokens, images)
                return _extract_json(txt), None, None
            except Exception as e:  # noqa
                last = e
                msg = str(e)
                log.warning("LLM %s attempt %d failed: %s", m, attempt + 1, msg[:200])
                if any(c in msg for c in ("HTTP 503", "HTTP 429", "HTTP 500", "overloaded", "high demand", "timed out")):
                    temp = e  # remember: at least one model was only temporarily unavailable
                if any(c in msg for c in ("HTTP 503", "HTTP 500", "HTTP 404", "Read timed out", "overloaded",
                                          "exceeded your current quota", "AI request timed out")):
                    break  # overloaded/unavailable -> go straight to the next model
                time.sleep(20 * (attempt + 1) if "429" in msg else 5)
    return None, last, temp


def _post_hard_limit(url, limit, **kw):
    """requests.post with a wall-clock limit: a server that keeps the connection open but never
    finishes the answer can no longer hold up a run (that is what stuck two runs before)."""
    import queue
    import threading
    box = queue.Queue(maxsize=1)

    def work():
        try:
            box.put(("ok", requests.post(url, **kw)))
        except Exception as e:  # noqa
            box.put(("err", e))

    threading.Thread(target=work, daemon=True).start()
    try:
        kind, val = box.get(timeout=limit)
    except queue.Empty:
        raise RuntimeError(f"AI request timed out after {limit}s (no complete answer)") from None
    if kind == "err":
        raise val
    return val


def _images_b64(images):
    import base64
    out = []
    for p in images or []:
        with open(p, "rb") as f:
            out.append(base64.b64encode(f.read()).decode())
    return out


def _gemini(model, system, user, temperature, max_tokens, images=None):
    parts = [{"text": user}] + [{"inline_data": {"mime_type": "image/jpeg", "data": d}} for d in _images_b64(images)]
    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens,
                             "responseMimeType": "application/json"},
    }
    r = _post_hard_limit(f"{GEMINI}/models/{model}:generateContent", 150,
                         headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]}, json=body, timeout=(15, 120))
    if r.status_code != 200:
        raise RuntimeError(f"Gemini HTTP {r.status_code}: {r.text[:300]}")
    js = r.json()
    parts = js["candidates"][0]["content"]["parts"]
    return "".join(p.get("text", "") for p in parts if not p.get("thought"))


def _claude(model, system, user, temperature, max_tokens, images=None):
    content = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": d}}
               for d in _images_b64(images)] + [{"type": "text", "text": user + "\n\nReply with JSON only."}]
    r = requests.post("https://api.anthropic.com/v1/messages", timeout=180, headers={
        "x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01",
        "content-type": "application/json"}, json={
        "model": model, "max_tokens": max_tokens, "temperature": temperature, "system": system,
        "messages": [{"role": "user", "content": content}]})
    if r.status_code != 200:
        raise RuntimeError(f"Claude HTTP {r.status_code}: {r.text[:300]}")
    return "".join(b.get("text", "") for b in r.json()["content"])
