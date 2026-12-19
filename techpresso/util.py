import hashlib
import html
import logging
import re
import time
from urllib.parse import urlparse, urlunparse, parse_qsl, urlencode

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
