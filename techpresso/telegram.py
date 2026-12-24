import html
import json
import os
import re
from datetime import datetime
import time

import requests

from .util import log, redact, session, url_key


class MaybeSent(Exception):
    """The connection broke after the post was handed over: it may already be in the channel."""


def _surely_not_sent(e):
    if isinstance(e, requests.exceptions.ConnectTimeout):
        return True
    return any(c in str(e) for c in ("Max retries exceeded", "NewConnectionError", "write operation timed out"))


def _api(method, data=None, files=None, once=False):
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    url = f"https://api.telegram.org/bot{token}/{method}"
    for attempt in range(4):
        opened = {}
        try:
            if files:
                opened = {k: open(v, "rb") for k, v in files.items() if v}
            r = requests.post(url, data=data, files=opened or None, timeout=(15, 180))
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
            if once and not _surely_not_sent(e):
                raise MaybeSent(redact(e)[:200]) from None
            if attempt == 3:  # short network drop: wait and try again
                raise RuntimeError(f"Telegram {method} connection failed: {redact(e)[:200]}") from None
            log.warning("Telegram %s connection problem (%s), retrying", method, redact(e)[:120])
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
        if once and r.status_code in (502, 504):
            raise MaybeSent(f"HTTP {r.status_code}")
        if r.status_code >= 500:
            time.sleep(5 * (attempt + 1))
            continue
        raise RuntimeError(f"Telegram {method} failed: {js.get('description') or r.text[:200]}")
    raise RuntimeError(f"Telegram {method} failed after retries")


def send_post(chat, caption_html, media, preview=True):
    if media and media["kind"] == "video":
        data = {"chat_id": chat, "caption": caption_html, "parse_mode": "HTML", "supports_streaming": "true",
                "width": media["width"], "height": media["height"], "duration": media["duration"]}
        return _api("sendVideo", data, {"video": media["path"], "thumbnail": media.get("thumb")}, once=True)
    if media and media["kind"] == "photo":
        data = {"chat_id": chat, "caption": caption_html, "parse_mode": "HTML"}
        return _api("sendPhoto", data, {"photo": media["path"]}, once=True)
    return _api("sendMessage", {"chat_id": chat, "text": caption_html, "parse_mode": "HTML",
                                "link_preview_options": '{"prefer_large_media": true}' if preview else '{"is_disabled": true}'}, once=True)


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
    res = _api("sendMediaGroup", {"chat_id": chat, "media": json.dumps(group, ensure_ascii=False)}, files, once=True)
    return res[0] if isinstance(res, list) and res else res


def channel_posts(chat):
    """The newest posts as they really stand in the public channel (also the ones the admins wrote or edited).
    [{"message_id", "ts", "title_fa", "text"}, ...]; empty when the page cannot be read."""
    out = []
    try:
        page = f"https://t.me/s/{chat.lstrip('@')}"
        url = page
        for _ in range(2):  # about 40 posts
            r = session.get(url, timeout=20)
            if r.status_code != 200:
                break
            got = []
            for b in re.split(r'(?=data-post="[^"/]+/\d+")', r.text)[1:]:
                mid = int(re.match(r'data-post="[^"/]+/(\d+)"', b).group(1))
                t = re.search(r'tgme_widget_message_text[^>]*>(.*?)</div>', b, re.S)
                d = re.search(r'<time[^>]*datetime="([^"]+)"', b)
                if not t or not d:
                    continue
                text = html.unescape(re.sub(r"<[^>]+>", "", re.sub(r"<br\s*/?>", "\n", t.group(1)))).replace("\u200f", "").strip()
                got.append({"message_id": mid, "ts": datetime.fromisoformat(d.group(1)).timestamp(), "text": text,
                            "title_fa": text.split("\n")[0].replace("📌", "").strip()})
            out += got
            if not got:
                break
            url = f"{page}?before={min(g['message_id'] for g in got)}"
    except Exception as e:  # noqa
        log.info("channel posts not readable: %s", redact(e)[:100])
    return out


def in_channel(chat, urls):
    """Look at the public channel page: is one of these story links already in a recent post?
    True / False, or None when the page cannot be read (then the bot's own memory decides)."""
    try:
        r = session.get(f"https://t.me/s/{chat.lstrip('@')}", timeout=20)
        if r.status_code != 200 or "tgme_widget_message_text" not in r.text:
            return None
        bodies = re.findall(r'tgme_widget_message_text.*?</div>', r.text, re.S)
        links = {url_key(html.unescape(u)) for b in bodies for u in re.findall(r'href="(https?://[^"]+)"', b)}
        return any(url_key(u) in links for u in urls if u and len(u.split("/", 3)[-1]) > 5)
    except Exception as e:  # noqa
        log.info("channel page not readable: %s", redact(e)[:100])
        return None


def notify(text, reply_to=None):
    """Short note to the admin (errors, daily report). Silent if ADMIN_CHAT_ID is not set."""
    chat = os.environ.get("ADMIN_CHAT_ID")
    if not chat:
        return
    try:
        data = {"chat_id": chat, "text": redact(text)[:4000], "disable_web_page_preview": "true"}
        if reply_to:  # hangs on the post it talks about, so the two are never mixed up
            data["reply_parameters"] = json.dumps({"message_id": reply_to, "allow_sending_without_reply": True})
        _api("sendMessage", data)
        return True
    except Exception as e:  # noqa
        log.warning("admin notify failed: %s", redact(e))
