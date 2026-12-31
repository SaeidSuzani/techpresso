"""Read the full article and list every video/image it contains."""
import json
import re
from urllib.parse import urljoin, urlparse, parse_qs

import trafilatura
from bs4 import BeautifulSoup

from .util import X_STATUS, get, get_with_fallback, host_of, log, strip_tags, x_status

# Official sources: if a news article links to one of these, we also read it
# (the original demo video is usually on the company's own page or X account).
PRIMARY_DOMAINS = (
    "openai.com", "deepmind.google", "blog.google", "ai.google.dev", "anthropic.com", "claude.com",
    "ai.meta.com", "about.fb.com", "mistral.ai", "x.ai", "spacexsi.com", "grok.com", "huggingface.co", "github.com",
    "qwenlm.github.io", "qwen.ai", "deepseek.com", "nvidia.com", "blogs.nvidia.com",
    "microsoft.com", "blogs.microsoft.com", "apple.com", "machinelearning.apple.com",
    "cursor.com", "perplexity.ai", "stability.ai", "runwayml.com", "lumalabs.ai",
    "elevenlabs.io", "midjourney.com", "arxiv.org", "amazon.science", "aws.amazon.com",
    "cohere.com", "allenai.org", "scale.com", "moonshot.ai", "z.ai", "minimax.io",
    "kimi.com", "tencent.com", "bytedance.com", "kling.ai", "alibabacloud.com", "modelscope.cn",
)
SOCIAL_VIDEO = re.compile(
    r"https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/\w+/status/\d+"
    r"|https?://(?:www\.)?youtube\.com/(?:watch\?v=|shorts/|embed/)[\w-]{6,}"
    r"|https?://youtu\.be/[\w-]{6,}"
    r"|https?://(?:player\.)?vimeo\.com/(?:video/)?\d+", re.I)
RAW_VIDEO = re.compile(r"https?://[^\s\"'<>\\]+?\.(?:mp4|webm|mov|m3u8)(?:\?[^\s\"'<>\\]*)?", re.I)
BAD_IMG = re.compile(r"(logo|icon|avatar|sprite|favicon|placeholder|blank|pixel|badge|emoji)", re.I)


def _abs(base, u):
    if not u:
        return ""
    u = u.strip().split(" ")[0]
    if u.startswith("data:"):
        return ""
    return urljoin(base, u)


def _yt_canonical(u):
    m = re.search(r"(?:embed/|shorts/|v=|youtu\.be/)([\w-]{6,})", u)
    return f"https://www.youtube.com/watch?v={m.group(1)}" if m else u


def _tweet_from_embed(u):
    q = parse_qs(urlparse(u).query)
    if "id" in q:
        return f"https://x.com/i/status/{q['id'][0]}"
    return u


def _srcset_best(srcset):
    """Largest picture in a srcset ("a.png 400w, b.png 1200w"). Commas inside URLs are kept."""
    best, best_w = "", -1
    for part in re.split(r",\s+", srcset or ""):
        bits = part.strip().split()
        if not bits:
            continue
        w = 0
        if len(bits) > 1 and re.fullmatch(r"\d+(w|x)", bits[1]):
            w = int(bits[1][:-1]) * (1000 if bits[1].endswith("x") else 1)
        if w >= best_w:
            best, best_w = bits[0], w
    return best


def _full_size(u):
    """Undo CDN resizing where it is safe (Ghost: /content/images/size/w600/format/webp/... -> original)."""
    return re.sub(r"/content/images/size/w\d+(?:h\d+)?/(?:format/\w+/)?", "/content/images/", u)


def _best_img(base, im):
    srcs = [im.get("srcset"), im.get("data-srcset")]
    pic = im.find_parent("picture")
    if pic:
        srcs += [s.get("srcset") for s in pic.find_all("source")]
    best = ""
    for s in srcs:
        if s:
            best = _srcset_best(s) or best
            if best:
                break
    best = best or im.get("data-src") or im.get("data-lazy-src") or im.get("data-original") or im.get("src") or ""
    return _full_size(_abs(base, best))


def fetch_page(url):
    r, proxied = get_with_fallback(url, timeout=25)
    return (url if proxied else r.url), r.text


def analyze(url, html):
    """Return {'text','description','media':[...],'primary_links':[...]}"""
    soup = BeautifulSoup(html, "lxml")

    def meta(*names):
        for n in names:
            t = soup.find("meta", attrs={"property": n}) or soup.find("meta", attrs={"name": n})
            if t and t.get("content"):
                return t["content"].strip()
        return ""

    text = trafilatura.extract(html, url=url, include_comments=False, include_tables=True,
                               favor_precision=True) or ""
    description = meta("og:description", "description", "twitter:description")
    if len(text) < 300:
        text = (text + "\n" + description).strip()

    # main content area (for links and inline media)
    main = soup.find("article") or soup.find("main") or soup.body or soup
    for junk in main.find_all(["nav", "footer", "header", "aside"]):
        junk.decompose()

    media, seen = [], set()

    def add(kind, u, origin, context=""):
        if not u or u in seen:
            return
        seen.add(u)
        media.append({"type": kind, "url": u, "origin": origin, "context": context[:160]})

    # 1) videos declared in meta tags
    for n in ("og:video:secure_url", "og:video:url", "og:video", "twitter:player:stream"):
        v = meta(n)
        if v:
            v = _abs(url, v)
            add("video", _yt_canonical(v) if "youtube" in v else v, "meta", meta("og:title"))

    # 2) <video> tags inside the article
    for vt in main.find_all("video"):
        cap = ""
        fig = vt.find_parent("figure")
        if fig and fig.find("figcaption"):
            cap = fig.find("figcaption").get_text(" ", strip=True)
        srcs = [vt.get("src"), vt.get("data-src")] + [s.get("src") or s.get("data-src") for s in vt.find_all("source")]
        for s in srcs:
            if s:
                add("video", _abs(url, s), "video-tag", cap or vt.get("aria-label", "") or vt.get("title", ""))
                break

    # 3) embedded players
    for fr in main.find_all("iframe"):
        s = _abs(url, fr.get("src") or fr.get("data-src") or "")
        if "youtube" in s or "youtu.be" in s:
            add("video", _yt_canonical(s), "youtube", fr.get("title", ""))
        elif "vimeo" in s:
            add("video", s, "vimeo", fr.get("title", ""))
        elif "twitter.com/embed" in s or "x.com/embed" in s:
            add("video", _tweet_from_embed(s), "x", "")

    # YouTube players that are not iframes (Google's own blogs, "lite" players) and the page's video data
    for el in main.find_all(lambda t: "youtube" in t.name or "youtube" in str(t.get("module-name", "")).lower()):
        vid = el.get("video-id") or el.get("videoid") or el.get("data-video-id") or ""
        if re.fullmatch(r"[\w-]{11}", vid):
            add("video", f"https://www.youtube.com/watch?v={vid}", "youtube",
                el.get("title") or el.get("thumbnail-alt") or el.get("playlabel") or "")
    for sc in main.find_all("script", type="application/ld+json"):
        for vid in re.findall(r"youtube\.com\\?/(?:embed\\?/|watch\?v=)([\w-]{11})", sc.get_text())[:4]:
            add("video", f"https://www.youtube.com/watch?v={vid}", "youtube", "")

    # 4) embedded tweets / links to videos in the article text
    for bq in main.find_all("blockquote"):
        for a in bq.find_all("a", href=True):
            if re.search(r"/status/\d+", a["href"]):
                add("video?", a["href"].split("?")[0], "x", bq.get_text(" ", strip=True))
    for a in main.find_all("a", href=True):
        if SOCIAL_VIDEO.match(a["href"]):
            h = a["href"]
            kind = "video?" if "/status/" in h else "video"
            add(kind, _yt_canonical(h) if "youtu" in h else h.split("?")[0],
                "link", a.get_text(" ", strip=True))

    # 5) video files hidden in scripts / JSON (JS players)
    for m in RAW_VIDEO.findall(html.replace("\\/", "/"))[:12]:
        add("video", m, "raw", "")

    # images: the main share image first, then large images in the article
    og = meta("og:image:secure_url", "og:image", "twitter:image", "twitter:image:src")
    if og:
        add("image", _abs(url, og), "og-image", meta("og:image:alt", "og:title"))
    for im in main.find_all("img"):
        s = _best_img(url, im)
        if not s or s.split("?")[0].endswith(".svg") or BAD_IMG.search(s):
            continue
        w = im.get("width") or ""
        if w.isdigit() and int(w) < 400 and not (im.get("srcset") or im.get("data-srcset")):
            continue
        cap = ""
        fig = im.find_parent("figure")
        if fig and fig.find("figcaption"):
            cap = fig.find("figcaption").get_text(" ", strip=True)
        add("image", s, "img", " | ".join(x for x in (im.get("alt", ""), cap) if x))

    # official sources linked from the article
    primary, host = [], host_of(url)
    for a in main.find_all("a", href=True):
        h = _abs(url, a["href"])
        hh = host_of(h)
        if not hh or hh == host or len(urlparse(h).path) < 4:
            continue
        if any(hh == d or hh.endswith("." + d) for d in PRIMARY_DOMAINS) and h not in primary:
            primary.append(h.split("#")[0])

    return {
        "title": meta("og:title") or (soup.title.get_text(strip=True) if soup.title else ""),
        "text": text[:15000],
        "description": description,
        "media": media[:40],
        "primary_links": primary[:8],
    }


def read_x_post(url):
    """A post on X as the source: its text, its official video/photos and the links it points to."""
    tw = x_status(url)
    if not tw:
        raise RuntimeError("post on X not found")
    texts = [tw.get("text") or ""]
    if tw.get("quote"):
        texts.append("Quoted post: " + (tw["quote"].get("text") or ""))
    text = "\n\n".join(t for t in texts if t)
    author = (tw.get("author") or {}).get("name") or ""
    media = []
    for src in (tw, tw.get("quote") or {}):
        for v in ((src.get("media") or {}).get("videos") or []):
            if v.get("url"):
                media.append({"type": "video", "url": v["url"], "origin": "raw",
                              "context": f"official video in the post ({int(v.get('duration') or 0)}s)"})
        for ph in ((src.get("media") or {}).get("photos") or []):
            if ph.get("url"):
                media.append({"type": "image", "url": ph["url"], "origin": "img", "context": "photo in the post"})
    links = []
    for u in re.findall(r"https?://[^\s)]+|(?<![@\w])[a-z0-9.-]+\.[a-z]{2,}/[^\s)]+", text, re.I):
        u = u if u.startswith("http") else "https://" + u
        if "t.co/" not in u and not X_STATUS.match(u) and u not in links:
            links.append(u.rstrip(".,"))
    card = (tw.get("card") or {}).get("url") or ""
    if card.startswith("http") and card not in links:
        links.append(card)
    log.info("post on X by %s: %d chars, %d media, %d links", author, len(text), len(media), len(links))
    return {"title": f"{author}: {text.splitlines()[0][:120]}" if text else author, "text": text,
            "description": "", "media": media, "primary_links": links[:4], "url": url, "is_x": True}


def qwen_page(url):
    """qwen.ai loads its articles with JavaScript, the page itself is nearly empty. The same article is readable here."""
    p = urlparse(url or "")
    name = (parse_qs(p.query).get("id") or [""])[0]
    if host_of(url) != "qwen.ai" or p.path.rstrip("/") != "/blog" or not name:
        return None
    try:
        r = get("https://qwen.ai/api/v2/article/", params={"language": "en-US", "path": name, "type": "qwen_ai"}, retries=1)
        page = ((r.json() or {}).get("data") or {}).get("content") or ""
        if len(page) > 500:
            # its share picture is sometimes an unfilled template ("<link or path of image ...>")
            return url, re.sub(r"<meta [^>]*%3Clink[^>]*>", "", page)
    except Exception as e:  # noqa
        log.info("Qwen article not readable (%s): %s", str(e)[:80], url)
    return None


def read_article(url):
    if X_STATUS.match(url or ""):
        return read_x_post(url)
    final, html = qwen_page(url) or fetch_page(url)
    data = analyze(final, html)
    data["url"] = final
    log.info("article %s: %d chars, %d media, %d primary links",
             host_of(final), len(data["text"]), len(data["media"]), len(data["primary_links"]))
    return data
