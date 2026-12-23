import calendar
import re
import time

import feedparser

from .util import get_via_proxy, get_with_fallback, log, normalize_url, strip_tags, url_key


HEALTH = {}  # feed name -> "" (fine) | "error" | "no news for N days"


def fetch_all(feeds, max_age_hours):
    now = time.time()
    items = []
    for f in feeds:
        try:
            r, proxied = get_with_fallback(f["url"])
            parsed = feedparser.parse(r.content)
            if not parsed.entries and not proxied:  # a block page instead of the feed
                parsed = feedparser.parse(get_via_proxy(f["url"]).content)
        except Exception as e:
            HEALTH[f["name"]] = "error"
            log.warning("feed failed %s (direct and Cloudflare route): %s", f["name"], e)
            continue
        n = 0
        # some feeds are not in date order -> sort newest first before taking the top 30
        def _ts(e):
            for k in ("published_parsed", "updated_parsed"):
                if e.get(k):
                    return calendar.timegm(e[k])
            return now
        age = (now - max(map(_ts, parsed.entries))) / 86400 if parsed.entries else None
        HEALTH[f["name"]] = "error" if age is None else (f"no news for {age:.0f} days" if age > 45 else "")
        for e in sorted(parsed.entries, key=_ts, reverse=True)[:30]:
            link = e.get("link") or e.get("id") or ""
            if not link.startswith("http"):
                continue
            ts = None
            for k in ("published_parsed", "updated_parsed"):
                if e.get(k):
                    ts = calendar.timegm(e[k])
                    break
            if ts and now - ts > max_age_hours * 3600:
                continue
            summary = strip_tags(e.get("summary") or e.get("description") or "")[:600]
            if f.get("only"):  # a general feed: keep only the stories about our subject
                about = " ".join([e.get("title", ""), summary] + [t.get("term") or "" for t in e.get("tags") or []])
                if not re.search(f["only"], about):
                    continue
            items.append({
                "key": url_key(link),
                "url": normalize_url(link),
                "raw_url": link,
                "title": strip_tags(e.get("title", "")),
                "snippet": summary,
                "source": f["name"],
                "kind": f.get("kind", "news"),
                "ts": ts or now,
            })
            n += 1
        log.info("feed %-16s %d fresh", f["name"], n)
    # newest first, drop exact duplicates
    seen, out = set(), []
    for it in sorted(items, key=lambda x: -x["ts"]):
        if it["key"] in seen:
            continue
        seen.add(it["key"])
        out.append(it)
    return out


# ---------- free pre-filter (no AI) ----------
DEALS = ["promo code", "coupon", "percent off", "% off", "discount", "best deals", "deals:",
         "on sale", "prime day", "black friday", "cyber monday", "buying guide", "gift guide",
         "lowest price"]


def junk_reason(title, url):
    t, u = title.lower(), url.lower()
    if "/sounds/play/" in u or "/iplayer/" in u or "/podcast" in u:
        return "podcast/audio"
    if re.search(r"(child|children|kid|kids|minor|minors|schoolgirl|schoolboy|teen|underage|csam)", t) \
            and re.search(r"(nude|nudes|nudif|undress|sexual|explicit|porn|abuse|exploit)", t):
        return "child safety"
    if re.search(r"^(rocket report|daily brief|this week in|the week in|week in review)", t):
        return "roundup column"
    if re.search(r"\b(three|four|five|six|seven|ten|\d+)\s+(things|takeaways|lessons|reasons|ways)\b", t):
        return "listicle"
    if re.search(r"^\d+\s+best\b", t) or re.search(r"\btop\s+\d+\b", t):
        return "listicle"
    if re.search(r"^(it'?s time to|why i |i think|opinion:|editorial:|here'?s why you)", t):
        return "opinion"
    if any(k in t for k in DEALS):
        return "deal/coupon"
    return ""
