import hashlib
import html
import logging
import os
import re
import time
from urllib.parse import urlparse, urlunparse, parse_qsl, urlencode, quote

import requests

log = logging.getLogger("techpresso")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")

session = requests.Session()
session.headers.update({"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})

TRACKING = {"utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
            "ref", "fbclid", "gclid", "mc_cid", "mc_eid", "guccounter", "src"}


def normalize_url(u: str) -> str:
    """Same article -> same string, whatever tracking params or trailing slash it has."""
    try:
        p = urlparse(u.strip())
        q = [(k, v) for k, v in parse_qsl(p.query) if k.lower() not in TRACKING]
        host = p.netloc.lower().removeprefix("www.")
        path = p.path.rstrip("/") or "/"
        return urlunparse(("https", host, path, "", urlencode(q), ""))
    except Exception:
        return u.strip()


def url_key(u: str) -> str:
    return hashlib.sha1(normalize_url(u).encode()).hexdigest()[:16]


def host_of(u: str) -> str:
    try:
        return urlparse(u).netloc.lower().removeprefix("www.")
    except Exception:
        return ""


def strip_tags(s: str) -> str:
    s = re.sub(r"<[^>]+>", " ", s or "")
    s = html.unescape(s)
    return re.sub(r"\s+", " ", s).strip()


def redact(s) -> str:
    """Remove keys/tokens from any text before it is shown to people (the notice channel is public)."""
    s = str(s or "")
    for k in ("TELEGRAM_BOT_TOKEN", "GEMINI_API_KEY", "ANTHROPIC_API_KEY", "YTDLP_COOKIES"):
        v = (os.environ.get(k) or "").strip()
        if len(v) >= 8:
            s = s.replace(v, "***").replace(quote(v, safe=""), "***")
    s = re.sub(r"([?&](?:key|token|api_key)=)[^&\s)'\"]+", r"\1***", s, flags=re.I)
    return re.sub(r"bot\d+:[\w-]+", "bot***", s)


def esc(s: str) -> str:
    """Escape text for Telegram HTML parse mode."""
    return html.escape(s or "", quote=False)


def get(url, timeout=25, retries=2, **kw):
    last = None
    for a in range(retries + 1):
        try:
            r = session.get(url, timeout=timeout, **kw)
            if r.status_code in (429, 500, 502, 503, 504):
                raise requests.HTTPError(f"HTTP {r.status_code}")
            return r
        except Exception as e:  # noqa
            last = e
            time.sleep(2 * (a + 1))
    raise last


def fa_digits(s: str) -> str:
    return s.translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))


# Some news sites sometimes block GitHub's servers. Then we fetch the same page through our
# own Cloudflare Worker (it only accepts a short list of news sites, see worker code).
FEED_PROXY = os.environ.get("FEED_PROXY", "https://techpresso-cron.talktosaeid.workers.dev/fetch?url=")


def get_via_proxy(url, timeout=40):
    r = session.get(FEED_PROXY + quote(url, safe=""), timeout=timeout)
    if r.status_code >= 400:
        raise RuntimeError(f"proxy HTTP {r.status_code}")
    return r


X_STATUS = re.compile(r"https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/([^/?#]+)/status/(\d+)", re.I)


_X_CACHE = {}


def x_status(url):
    """Read a post on X through the public FxTwitter API: text, author, videos (direct mp4) and photos."""
    m = X_STATUS.match(url or "")
    if not m:
        return None
    if m.group(2) in _X_CACHE:
        return _X_CACHE[m.group(2)]
    r = session.get(f"https://api.fxtwitter.com/{m.group(1)}/status/{m.group(2)}", timeout=20)
    if r.status_code != 200:
        raise RuntimeError(f"fxtwitter HTTP {r.status_code}")
    tw = (r.json() or {}).get("tweet")
    _X_CACHE[m.group(2)] = tw
    return tw


def get_with_fallback(url, timeout=15):
    """Direct first (short wait); if the site is blocked/down, try the Cloudflare route."""
    try:
        r = get(url, timeout=timeout, retries=1)
        if r.status_code < 400:
            return r, False
        err = f"HTTP {r.status_code}"
    except Exception as e:  # noqa
        err = str(e)[:120]
    log.info("direct fetch failed (%s), trying Cloudflare route: %s", err, url)
    return get_via_proxy(url), True
