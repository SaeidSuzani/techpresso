import json
import os
import time

import requests

from .util import log


def _api(method, data=None, files=None):
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    url = f"https://api.telegram.org/bot{token}/{method}"
    for attempt in range(4):
        opened = {}
        try:
            if files:
                opened = {k: open(v, "rb") for k, v in files.items() if v}
            r = requests.post(url, data=data, files=opened or None, timeout=300)
        except requests.exceptions.ConnectionError as e:  # short network drop: wait and try again
            if attempt == 3:
                raise
            log.warning("Telegram %s connection problem (%s), retrying", method, str(e)[:120])
            time.sleep(5 * (attempt + 1))
            continue
        finally:
            for f in opened.values():
                f.close()
        js = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        if js.get("ok"):
            return js["result"]
        retry = (js.get("parameters") or {}).get("retry_after")
        if retry:
            time.sleep(int(retry) + 1)
            continue
        if r.status_code >= 500:
            time.sleep(5 * (attempt + 1))
            continue
        raise RuntimeError(f"Telegram {method} failed: {js.get('description') or r.text[:200]}")
    raise RuntimeError(f"Telegram {method} failed after retries")


def send_post(chat, caption_html, media, preview=True):
    if media and media["kind"] == "video":
        data = {"chat_id": chat, "caption": caption_html, "parse_mode": "HTML", "supports_streaming": "true",
                "width": media["width"], "height": media["height"], "duration": media["duration"]}
        return _api("sendVideo", data, {"video": media["path"], "thumbnail": media.get("thumb")})
    if media and media["kind"] == "photo":
        data = {"chat_id": chat, "caption": caption_html, "parse_mode": "HTML"}
        return _api("sendPhoto", data, {"photo": media["path"]})
    return _api("sendMessage", {"chat_id": chat, "text": caption_html, "parse_mode": "HTML",
                                "link_preview_options": '{"prefer_large_media": true}' if preview else '{"is_disabled": true}'})


def send_album(chat, caption_html, items):
    """2-10 photos/videos as one post (Telegram album); the caption sits on the first item."""
    group, files = [], {}
    for i, m in enumerate(items[:10]):
        key = f"f{i}"
        e = {"type": "video" if m["kind"] == "video" else "photo", "media": f"attach://{key}"}
        files[key] = m["path"]
        if m["kind"] == "video":
            e.update(width=m["width"], height=m["height"], duration=m["duration"], supports_streaming=True)
            if m.get("thumb"):
                files[f"t{i}"] = m["thumb"]
                e["thumbnail"] = f"attach://t{i}"
        if i == 0:
            e.update(caption=caption_html, parse_mode="HTML")
        group.append(e)
    res = _api("sendMediaGroup", {"chat_id": chat, "media": json.dumps(group, ensure_ascii=False)}, files)
    return res[0] if isinstance(res, list) and res else res


def notify(text):
    """Short note to the admin (errors, daily report). Silent if ADMIN_CHAT_ID is not set."""
    chat = os.environ.get("ADMIN_CHAT_ID")
    if not chat:
        return
    try:
        _api("sendMessage", {"chat_id": chat, "text": text[:4000], "disable_web_page_preview": "true"})
    except Exception as e:  # noqa
        log.warning("admin notify failed: %s", e)
