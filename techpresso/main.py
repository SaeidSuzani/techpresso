"""Tech Presso pipeline: feeds -> filter -> AI triage -> full article -> AI writer -> one video/image -> Telegram."""
import logging
import os
import re
import signal
import sys
import time
import tomllib
import traceback
from datetime import datetime, timezone

from . import cover, editor, extract, media, telegram
from .feeds import HEALTH, fetch_all, junk_reason
from .llm import resolve_all
from .state import State
from .util import X_STATUS, host_of, log, normalize_url, redact, session, url_key, x_status

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
for noisy in ("urllib3", "trafilatura", "charset_normalizer"):
    logging.getLogger(noisy).setLevel(logging.WARNING)

CAPTION_LIMIT = 1024
PROOF_WAITS = 3  # how many runs (20 minutes each) a post may wait for its proofreading when the AI is busy
LOW_VALUE_PRIMARY = ("github.com", "arxiv.org", "huggingface.co")
# Sites that stamp their own logo on screenshots/videos: we use their TEXT, never their own media.
# Official videos they embed (a company's X post or YouTube video) are kept - those carry no watermark.
# (Pandaily and TechNode put their own drawn or reused pictures on stories: same treatment.)
WATERMARK_SITES = ("testingcatalog.com", "pandaily.com", "technode.com")
WATERMARK_X_ACCOUNTS = ("testingcatalog", "nima_owji", "btibor91", "legit_api", "aibattle_", "m1astra",
                        "alexalbert__leaks", "testingcatalogai")


def watermarked(url):
    h = host_of(url)
    if any(h == d or h.endswith("." + d) for d in WATERMARK_SITES):
        return True
    m = re.search(r"(?:x|twitter)\.com/([^/?#]+)/status", url or "", re.I)
    return bool(m and m.group(1).lower() in WATERMARK_X_ACCOUNTS)


def clean_embed(url):
    """An official video embedded in a page (another account's X post, YouTube, Vimeo): no watermark."""
    h = host_of(url)
    if re.search(r"(?:x|twitter)\.com/[^/?#]+/status/\d+", url or "", re.I):
        return not watermarked(url)
    return any(h == d or h.endswith("." + d) for d in ("youtube.com", "youtu.be", "vimeo.com"))


OFFICIAL_X = {"openai", "openaidevs", "chatgptapp", "anthropicai", "claudeai", "google", "googleai", "googledeepmind",
              "googleaistudio", "geminiapp", "antigravity", "meta", "aiatmeta", "mistralai", "xai", "grok",
              "perplexity_ai", "cursor_ai", "alibaba_qwen", "kimi_moonshot", "deepseek_ai", "elevenlabsio",
              "huggingface", "microsoft", "nvidia", "nvidiaai", "github", "apple", "adobe", "spotify", "runwayml",
              "thinkymachines", "artificialanlys", "arena", "zai_org", "tencenthunyuan", "alibaba_wan", "kling_ai"}


def trusted_x_account(author):
    """X media is used only from a known official account or one that X verified as an organisation.
    Personal accounts are never used, however many followers: they often watermark or mislabel."""
    handle = (author or {}).get("screen_name") or ""
    if not handle or watermarked(f"https://x.com/{handle}/status/1"):
        return False
    kind = str(((author or {}).get("verification") or {}).get("type") or "").lower()
    return handle.lower() in OFFICIAL_X or kind in ("organization", "business", "government")


def youtube_info(url):
    """Title and channel of a YouTube video (YouTube's public info address, no download)."""
    r = session.get("https://www.youtube.com/oembed", params={"url": url, "format": "json"}, timeout=15)
    r.raise_for_status()
    return r.json()


def is_youtube(url):
    h = host_of(url)
    return any(h == d or h.endswith("." + d) for d in ("youtube.com", "youtu.be"))


def official_channel(info):
    names = [info.get("author_name") or "", (info.get("author_url") or "").rsplit("@", 1)[-1]]
    return any(re.sub(r"[^a-z0-9_]", "", n.lower()) in OFFICIAL_X for n in names if n)


def official_youtube(post, cands):
    """The company's own YouTube video about this story (the writer must have chosen it), or None."""
    for i in post.get("media_order") or []:
        if isinstance(i, int) and 0 <= i < len(cands) and cands[i].get("yt_official"):
            return cands[i]
    return None


def load_config(path="config.toml"):
    with open(path, "rb") as f:
        return tomllib.load(f)


# ---------------------------------------------------------------- one story
def gather_pages(entry):
    """Article + up to 2 official pages + up to 1 other article on the same story."""
    item = entry["item"]
    try:
        article = extract.read_article(item["raw_url"])
    except Exception as e:  # site blocked/down -> fall back to the feed text, keep going
        log.warning("article fetch failed (%s), using feed text: %s", e, item["raw_url"])
        article = {"url": item["raw_url"], "title": item["title"], "text": item.get("snippet", ""),
                   "description": "", "media": [], "primary_links": []}
    pages = []
    if item["kind"] != "lab":
        links = article["primary_links"]
        good = [l for l in links if not any(host_of(l).endswith(d) for d in LOW_VALUE_PRIMARY)]
        for link in (good + [l for l in links if l not in good])[:2]:
            try:
                p = extract.read_article(link)
                p["role"] = "official"
                pages.append(p)
            except Exception as e:  # noqa
                log.info("official page failed %s: %s", link, e)
    for alt in entry.get("alts", [])[:1]:
        try:
            p = extract.read_article(alt)
            p["role"] = "other article"
            pages.append(p)
        except Exception as e:  # noqa
            log.info("alt article failed %s: %s", alt, e)

    all_media, seen = [], set()
    for page, role in [(article, "article")] + [(p, p["role"]) for p in pages]:
        for m in page["media"]:
            k = m["url"].split("?")[0]
            if k in seen or watermarked(m["url"]):
                continue
            # a watermarking site's own pictures/videos often sit on a shared CDN (e.g. storage.ghost.io),
            # so from such a page keep only official embeds
            if watermarked(page.get("url", "")) and not clean_embed(m["url"]):
                continue
            seen.add(k)
            m = dict(m, page=role, referer=page.get("url", ""))
            all_media.append(m)
    # charts are often PHOTOS inside embedded X posts (the company's or a benchmark account's):
    # offer those photos too, so the writer can put them in the album
    x_posts = [m for m in all_media if m["type"] == "video?" and X_STATUS.match(m["url"])][:6]
    for xm in x_posts:
        try:
            tw = x_status(xm["url"]) or {}
        except Exception as e:  # noqa
            log.info("X post not readable (%s): %s", str(e)[:60], xm["url"])
            continue
        who = (tw.get("author") or {}).get("screen_name") or ""
        if not trusted_x_account(tw.get("author")):
            log.info("X post skipped (not an official account): @%s", who)
            xm["type"] = "image-post"  # drop it as a media candidate, and take none of its photos
            continue
        if not (tw.get("media") or {}).get("videos"):
            xm["type"] = "image-post"  # no video in it: don't offer it as a video
        else:  # tell the writer whose video it is (company account or a random person?)
            fol = (tw.get("author") or {}).get("followers") or 0
            xm["trusted"] = True
            xm["context"] = f"video in @{who} post ({fol} followers): {(tw.get('text') or '')[:110]}"
        for ph in ((tw.get("media") or {}).get("photos") or [])[:4]:
            u = ph.get("url") or ""
            if not u or u.split("?")[0] in seen:
                continue
            seen.add(u.split("?")[0])
            if "pbs.twimg.com/media/" in u:  # full resolution
                u = u.split("?")[0] + "?name=orig"
            all_media.append({"type": "image", "url": u, "origin": "x-photo", "page": xm["page"],
                              "referer": "", "context": f"photo in @{who} post: {(tw.get('text') or '')[:110]}"})
    all_media = [m for m in all_media if m["type"] != "image-post"]
    # YouTube blocks downloads from GitHub, but its title/channel is readable: the writer can then judge the video
    for ym in [m for m in all_media if m["type"].startswith("video") and is_youtube(m["url"])][:4]:
        h = host_of(ym["referer"] or article.get("url") or item["raw_url"])  # a video on the company's own site is official
        own_page = item["kind"] == "lab" or any(h == d or h.endswith("." + d) for d in extract.PRIMARY_DOMAINS)
        try:
            info = youtube_info(ym["url"])
            ym["yt_official"] = own_page or official_channel(info)
            ym["context"] = (f"{'official ' if ym['yt_official'] else ''}YouTube video by {info.get('author_name')}: "
                             f"{(info.get('title') or '')[:110]}")
        except Exception as e:  # noqa
            log.info("YouTube info not readable (%s): %s", redact(e)[:80], ym["url"])
            ym["yt_official"] = own_page
    # official media first so the model sees them early
    all_media.sort(key=lambda m: (m["page"] != "official", not m["type"].startswith("video")))
    return article, pages, all_media[:40]


def fit_caption(writer_model, post, source_name, signature):
    cap = editor.build_caption(post, source_name, signature)
    if editor.visible_len(cap) <= CAPTION_LIMIT:
        return cap
    post = editor.shorten(writer_model, post, 650)
    cap = editor.build_caption(post, source_name, signature)
    # last resort: drop sentences from the highlight, then the caveat, then the summary
    for field in ("highlight", "caveat", "summary"):
        while editor.visible_len(cap) > CAPTION_LIMIT and post.get(field):
            sentences = re.split(r"(?<=[.!؟?])\s+", post[field].strip())
            post[field] = " ".join(sentences[:-1])
            cap = editor.build_caption(post, source_name, signature)
    if editor.visible_len(cap) > CAPTION_LIMIT:
        post["title"] = post["title"][:200]
        cap = editor.build_caption(post, source_name, signature)
    return cap


def _look_models(cfg):
    """Every model that can look at pictures (each has its own free quota)."""
    return list(dict.fromkeys(resolve_all(cfg["models"]["triage"]) + resolve_all(cfg["models"]["writer"])))


def _describe(mm, cand):
    where = {"official": "the company's own page/account", "article": "the news article",
             "other article": "another news article"}.get(cand.get("page", ""), cand.get("page", ""))
    ctx = (cand.get("context") or "").strip()
    return f"{mm['kind']} from {where} ({host_of(cand['url'])})" + (f", described as: {ctx[:120]}" if ctx else "")


def choose_media(cfg, post, item, cands):
    """Get the best few candidates ready, show them side by side to the AI and keep the one that shows
    THIS story best. Returns (media or None, how it was decided). Never raises, never blocks a post."""
    mx_s, mx_mb = cfg["media"]["max_video_seconds"], cfg["media"]["max_video_mb"]
    order = post.get("media_order") or []
    tried = set()
    for rnd in range(2):  # a second batch only if the AI said none of the first ones fit
        ready = media.prepare_candidates(cands, order, mx_s, mx_mb, skip=tried)
        if not ready:
            return None, "none found" if rnd == 0 else "none fit"
        tried.update(c["url"] for _, c in ready)
        if not cfg["media"].get("check_media", True):
            m, c = ready[0]
            log.info("media chosen: %s %s", m["kind"], c["url"][:120])
            return m, "unchecked (check off)"
        try:
            options = [(media.preview_frames(m, n=2), _describe(m, c)) for m, c in ready]
            best = editor.pick_best_media(_look_models(cfg), post, item["title"], options)
        except Exception as e:  # noqa
            # the AI could not look (busy/quota): official media first, then the article's own share image
            def risk(mc):
                cc = mc[1]
                if cc.get("page") == "official" or cc.get("trusted"):
                    return 0
                return {"og-image": 1, "x-photo": 3}.get(cc.get("origin"), 2)
            m, c = min(ready, key=risk)
            log.info("media check unavailable (%s) - using first choice", str(e)[:80])
            log.info("media chosen: %s %s", m["kind"], c["url"][:120])
            return m, "unchecked"
        if best is not None:
            m, c = ready[best]
            log.info("media chosen: %s %s", m["kind"], c["url"][:120])
            return m, "checked" if best == 0 else "checked, better option chosen"
        log.info("media: none of %d candidates shows this story, looking further", len(ready))
    return None, "none fit"


def recent_posts(cfg, st):
    """Everything posted in the last days: the bot's memory plus the channel page (posts by the admins, edited texts)."""
    hours = cfg["editor"]["dedupe_window_hours"]
    recent = [dict(p) for p in st.recent_published(hours)]
    main_chat = cfg["channel"]["publish_chat"]
    by_id = {p.get("message_id"): p for p in recent if p.get("chat") == main_chat and p.get("message_id")}
    for c in telegram.channel_posts(main_chat):
        if c["message_id"] in by_id:
            by_id[c["message_id"]].update(text=c["text"], title_fa=c["title_fa"])
        elif time.time() - c["ts"] < hours * 3600:
            recent.append(dict(c, title_en="", chat=main_chat))
    return recent


def triage_trouble(st, error):
    """Gemini did not answer while sorting the news. A short overload is normal on the free plan and heals by itself in
    the next run: the admins hear of it only when it lasts. Any other error (key, account) is told at once."""
    now = time.time()
    since = st.d.setdefault("triage_down_since", now)
    busy = any(c in str(error) for c in ("503", "429", "500", "overloaded", "high demand", "timed out"))
    if (busy and now - since < 2 * 3600) or now - st.d.get("triage_notice", 0) < 6 * 3600:
        return
    st.d["triage_notice"], st.d["triage_told"] = now, True
    if busy:
        telegram.notify(f"⏳ Gemini رایگان حدود {round((now - since) / 3600)} ساعته شلوغه و جواب نمی‌ده، برای همین خبرهای تازه "
                        "فعلاً عقب افتادن. خبری گم نشده؛ ربات هر 20 دقیقه دوباره امتحان می‌کنه. کاری لازم نیست.")
    else:
        telegram.notify("⚠️ ربات نتونست خبرها رو بررسی کنه و این بار دلیلش شلوغی نیست. اگه این پیام تکرار شد، "
                        f"برای Claude بفرستیدش:\n{redact(error)[:200]}")


def _todo(why, how, link=""):
    """The note under a post that waits for the admins: what it is, why, and what to do."""
    return ("✋ این خبر هنوز تو کانال اصلی نرفته و منتظر تصمیم شماست.\n\n"
            f"چرا؟ {why}\n"
            f"اگه می‌خواید منتشر بشه: {how}\n"
            "اگه نمی‌خواید: هر دو پیام رو پاک کنید. ربات دوباره نمی‌فرستدش."
            + (f"\n\n{link}" if link else ""))


def _wait_or_go(entry, cfg, chat, what, error):
    """The AI is busy at a last check: let the post wait a few runs in the queue. Returns when it has waited enough."""
    waits = entry.get("proof_waits", 0)
    if waits < PROOF_WAITS and chat != cfg["channel"].get("review_chat"):
        entry["proof_waits"] = waits + 1  # kept in the queue: a later post is better than one with mistakes
        raise RuntimeError(f"{what} had to wait, AI overloaded ({redact(error)[:120]})") from None
    log.warning("published without %s: %s", what, redact(error)[:120])


STRONG_WAIT = 2 * 3600       # how long a story may wait for one of the better writing models


def write_draft(entry, writer_models, item, article, pages, cands, recent, wait, done):
    """The light model writes clumsier Persian and makes more typos. So the better models write first; if they are all
    busy or their free quota is used up, the story waits in the queue for a while. Only then the light one writes."""
    strong = [m for m in writer_models if "lite" not in m]
    signature = [c["url"] for c in cands]  # the draft points to its pictures by number
    old = entry.get("draft") or {}
    if old.get("media") == signature:  # written well in an earlier run, only a later check had to wait
        done["writer"] = "strong"
        return dict(old["post"])
    if strong and len(strong) < len(writer_models):
        try:
            post = editor.write_post(strong, item, article, pages, cands, recent, rounds=1)
            done["writer"] = "strong"
            entry["draft"] = {"post": dict(post), "media": signature}
            return post
        except Exception as e:  # noqa
            since = entry.setdefault("strong_since", time.time())
            left = STRONG_WAIT - (time.time() - since)
            busy = any(c in str(e) for c in ("503", "429", "500", "overloaded", "high demand", "timed out"))
            if wait and busy and left > 0:
                raise RuntimeError(f"waiting for a better writing model, now overloaded ({left / 60:.0f} minutes left)") from None
            log.info("the better writing models did not answer, the light one writes: %s", redact(e)[:80])
    done["writer"] = "light" if len(strong) < len(writer_models) else "strong"
    return editor.write_post(writer_models, item, article, pages, cands, recent)


def process(entry, cfg, st, writer_model, chat):
    done = {}
    try:
        return _guarded(entry, cfg, st, writer_model, chat, done)
    finally:  # remember the text too: the next stories are compared with it
        last = st.d["published"][-1] if st.d["published"] else {}
        if done.get("writer") and last.get("url") == entry["item"]["url"]:
            last["writer"] = done["writer"]
        if done.get("text") and last.get("url") == entry["item"]["url"]:
            last["text"] = done["text"][:900]


def _guarded(entry, cfg, st, writer_model, chat, done):
    try:
        result = _process(entry, cfg, st, writer_model, chat, done)
        if done.get("numbers") and result.startswith("published"):
            telegram.notify("🔢 این عددها رو تو متن منبع پیدا نکردم، لطفاً یه نگاه بندازید: "
                            + "، ".join(f"{n:g}" for n in done["numbers"])
                            + f"\n📌 {done.get('title', '')}\n{entry['item']['raw_url']}")
        if done.get("unread") and result.startswith("published"):
            telegram.notify("✍️ این پست بدون ویرایش نهایی رفت چون AI شلوغ بود، لطفاً یه نگاه به غلط‌های تایپیش بندازید:\n"
                            f"📌 {done.get('title', '')}\n{entry['item']['raw_url']}")
        return result
    except telegram.MaybeSent as e:
        # better one post to check by hand than the same post twice in the channel
        item = entry["item"]
        time.sleep(8)
        seen = telegram.in_channel(chat, done.get("links") or [item["url"]])
        st.add_published({"title_en": item["title"], "title_fa": done.get("title", item["title"]), "url": item["url"],
                          "story_key": entry["story_key"], "media": "confirmed later" if seen else "unconfirmed",
                          "message_id": None, "chat": chat, "links": done.get("links") or [item["url"]],
                          "entry": None if seen else entry})
        if seen:
            return "published (connection broke, but the post is in the channel)"
        return f"unconfirmed ({e}): the next run looks in the channel and sends it again if it is not there"


def settle_unconfirmed(cfg, st):
    """The connection broke while a post was being sent. Some minutes later the channel page shows the truth:
    there -> fine; not there -> back into the queue; still unknown after 2 hours, or 3 failed sendings -> tell the admins."""
    now = time.time()
    for p in [p for p in st.d["published"] if p.get("media") == "unconfirmed"]:
        age = now - p["ts"]
        if age < 300:  # the public page is a little behind
            continue
        seen = telegram.in_channel(p["chat"], p.get("links") or [p["url"]])
        entry = p.pop("entry", None) if seen is not None or age > 7200 else p.get("entry")
        if seen:
            p["media"] = "confirmed later"
            continue
        if seen is None and age <= 7200:
            continue
        tries = (entry or {}).get("sendings", 0) + 1
        if seen is None or tries >= 3 or age > 20 * 3600:
            p["media"] = "lost"
            telegram.notify("⚠️ این پست موقع ارسال قطع شد و نتونستم مطمئن بشم تو کانال هست. اگه نیست، لطفاً دستی بذاریدش:\n"
                            f"📌 {p.get('title_fa')}\n{p['url']}")
            continue
        log.info("not in the channel, sending again: %s", p.get("title_en"))
        st.d["published"].remove(p)
        if entry:
            st.d["queue"].append(dict(entry, sendings=tries, queued_at=now))
        else:
            st.d["seen"].pop(url_key(p["url"]), None)  # the feed brings it back


def _process(entry, cfg, st, writer_model, chat, done):
    item = entry["item"]
    log.info("== writing: [%s] %s", item["source"], item["title"])
    article, pages, cands = gather_pages(entry)
    item["title"] = item["title"] or article.get("title", "")  # a hand-given link has no feed title
    min_len = 40 if article.get("is_x") else 200
    if len(article["text"]) < min_len and not any(len(p["text"]) > 400 for p in pages):
        telegram.notify(f"ℹ️ متن این خبر قابل خواندن نبود و منتشر نشد:\n{item['title']}\n{item['raw_url']}")
        return "skipped: article text unavailable"

    testing = chat == cfg["channel"].get("review_chat")  # a hand-given test link is never a repeat
    recent = st.recent_published(cfg["editor"]["dedupe_window_hours"]) if testing else recent_posts(cfg, st)
    post = write_draft(entry, writer_model, item, article, pages, cands, recent, not testing, done)
    strange = editor.foreign_names(post, item, article) if pages and len(article["text"]) >= 400 else []
    if post.get("publish") and strange:
        log.warning("headline names %s are not in the main article - writing again without the linked pages", strange)
        entry.pop("draft", None)
        pages, cands = [], [c for c in cands if c.get("page") == "article"]
        post = editor.write_post(writer_model, item, article, pages, cands, recent)
    if not post.get("publish"):
        telegram.notify(f"ℹ️ این خبر ارزش انتشار نداشت و رد شد. کاری لازم نیست.\n{item['title']}\n{item['raw_url']}")
        return "skipped by writer: " + str(post.get("reason", ""))
    if not post.get("title") or not post.get("summary"):
        raise RuntimeError("writer returned an empty post")

    review_chat = cfg["channel"].get("review_chat")
    if review_chat and (entry.get("guide") or post.get("status") == "guide"):
        # how-tos and tips are not news: never in the main channel, only a plain note for the admins
        body = "\n\n".join(editor.colloquial(str(post.get(k) or "")).strip() for k in ("summary", "highlight", "caveat") if post.get(k))
        telegram.notify(f"📚 راهنما و آموزش (خبر نیست، برای همین تو کانال اصلی نرفت)\n\n{post['title']}\n\n{body}\n\n"
                        f"🔗 {post.get('source_url') or item['raw_url']}\n\n"
                        "اگه به درد مخاطب می‌خوره، خودتون خارج از قالب تک‌پرسو بذاریدش. وگرنه پاکش کنید.")
        st.add_published({"title_en": item["title"], "title_fa": post["title"], "url": item["url"],
                          "story_key": entry["story_key"], "media": "review (guide)", "message_id": None, "chat": review_chat})
        return "sent to the admins only (a guide, not news)"

    if chat != cfg["channel"].get("review_chat"):  # the finished text against the earlier posts, not only the headlines
        try:
            old = editor.find_repeat(_look_models(cfg), post, recent)
        except Exception as e:  # noqa
            _wait_or_go(entry, cfg, chat, "the repeat check", e)
            old = None
        if old:
            link = f"\nhttps://t.me/{chat.lstrip('@')}/{old['message_id']}" if old.get("chat") == chat and old.get("message_id") else ""
            telegram.notify("♻️ این خبر تکراری بود و منتشر نشد:\n"
                            f"📌 {post['title']}\n{item['raw_url']}\n\nقبلاً گفته بودیم:\n{old.get('title_fa') or old.get('title_en')}{link}")
            return f"skipped: repeats an earlier post ({old.get('title_en') or old.get('title_fa')})"

    source_text = "\n".join([item["title"], item.get("snippet", ""), article.get("title", ""), article["text"]]
                            + [p.get("title", "") + "\n" + p["text"] for p in pages])
    wrong = editor.unsupported_numbers(post, source_text)
    if wrong:
        log.info("numbers not found in the source: %s", wrong)
        try:
            fixed = editor.fix_numbers(writer_model, post, source_text, wrong)
            left = editor.unsupported_numbers(fixed, source_text)
            if len(left) < len(wrong):
                post, wrong = fixed, left
        except Exception as e:  # noqa
            log.info("number correction unavailable: %s", redact(e)[:100])
        log.info("numbers still unconfirmed: %s", wrong or "none")
        done["numbers"] = wrong

    if post["source_url"].startswith("https://"):
        post["source_url"] = normalize_url(post["source_url"])  # drop utm_* tracking
    source_name = editor.source_label(post["source_url"], item["source"])
    caption = fit_caption(writer_model, post, source_name, cfg["channel"]["signature"])
    try:  # last reading by the AI: typos and sentences that do not match the source
        post, fixed, refused = editor.proofread(_look_models(cfg), post, source_text)
        for e in fixed:
            log.info("proofread %s: «%s» -> «%s» (%s)", e.get("kind"), e["wrong"], e["right"], e.get("why"))
        for e in refused:
            log.info("proofread refused: «%s» -> «%s»", e.get("wrong"), e.get("right"))
        log.info("proofread: %d corrections", len(fixed))
        caption = fit_caption(writer_model, post, source_name, cfg["channel"]["signature"])
    except Exception as e:  # noqa
        _wait_or_go(entry, cfg, chat, "proofreading", e)
        done["unread"] = True

    done["title"] = post["title"]
    done["text"] = "\n".join(str(post.get(k) or "") for k in ("title", "summary", "highlight", "caveat"))
    m, media_check = choose_media(cfg, post, item, cands)
    charts = []
    if (cfg["media"].get("album", True) and post.get("album") and post.get("status") in ("new", "update")
            and int(entry.get("score") or 0) >= cfg["media"].get("album_min_score", 9)):  # only the big ones
        try:  # important model news: the charts/tables go out with the post
            charts = media.get_album(cands, post["album"], m, cfg["media"].get("album_max", 5))
        except Exception as e:  # noqa
            log.warning("album pictures failed: %s", e)
        if charts:
            try:  # look at them: only real data charts/tables about this news, nobody else's watermark
                keep = editor.filter_album(_look_models(cfg), post, item["title"],
                                           [media.preview_frames(c, n=1)[0] for c in charts])
                charts = [c for i, c in enumerate(charts) if i in keep]
            except Exception as e:  # noqa
                log.info("album check unavailable (%s) - no album this time", str(e)[:80])
                charts = []
            log.info("album after check: %d pictures", len(charts))
    if not m and charts:
        m = charts.pop(0)
    if not m and cfg["media"].get("cover"):
        try:  # no clean photo/video -> Tech Presso branded cover
            m = cover.make_cover(post.get("cover_title") or item["source"], post.get("status") or "new",
                                 os.path.join(media.TMP, "cover.jpg"))
        except Exception as e:  # noqa
            log.warning("cover failed: %s", e)
    done["links"] = [item["url"], post["source_url"]]
    if chat != cfg["channel"].get("review_chat") and telegram.in_channel(chat, done["links"]):
        log.warning("already in the channel (memory did not know it): %s", item["title"])
        st.add_published({"title_en": item["title"], "title_fa": post["title"], "url": item["url"],
                          "story_key": entry["story_key"], "media": "already there", "message_id": None, "chat": chat})
        return "skipped: this story is already in the channel"
    signal.alarm(0)  # from here on we send: never interrupt a post half-way (sending has its own time limits)
    review = cfg["channel"].get("review_chat")
    yt = official_youtube(post, cands)
    if yt and review and not charts and not (m and m["kind"] == "video"):
        # the company's video exists only on YouTube: the admins download it and publish this post themselves
        res = telegram.send_post(review, caption, m, preview=False)
        st.add_published({"title_en": item["title"], "title_fa": post["title"], "url": item["url"],
                          "story_key": entry["story_key"], "media": "review (YouTube)",
                          "message_id": res.get("message_id"), "chat": review})
        telegram.notify(_todo("ویدیوی رسمیش فقط تو یوتیوبه و ربات نمی‌تونه دانلودش کنه.",
                              "ویدیو رو دانلود کنید و با متن همین پست تو کانال اصلی بذارید.",
                              f"▶️ ویدیو: {yt['url']}"), res.get("message_id"))
        return "sent to the draft channel for review (official video only on YouTube)"
    no_picture = not m or m.get("source_url") == "cover"
    if done.get("writer") == "light" and review and chat != review:
        # a post written by the light model is never published unseen: the admins read it first
        res = telegram.send_post(review, caption, m, preview=False)
        st.add_published({"title_en": item["title"], "title_fa": post["title"], "url": item["url"],
                          "story_key": entry["story_key"], "media": "review (light writer)",
                          "message_id": res.get("message_id"), "chat": review})
        telegram.notify(_todo("مدل قوی جواب نداد و مدل سبک این پست رو نوشت؛ ممکنه متنش ایراد داشته باشه.",
                              "متنش رو با منبع چک کنید" + (" و یه عکس یا ویدیوی مناسب بذارید روش" if no_picture else "")
                              + "، بعد تو کانال اصلی منتشرش کنید.", f"منبع: {post['source_url']}"), res.get("message_id"))
        return "sent to the draft channel for review (written by the light model)"
    if no_picture and cfg["media"].get("no_media", "review") == "review" and review and chat != review:
        # no clean photo/video: don't publish; send it to the draft channel and tell the admin
        res = telegram.send_post(review, caption, m, preview=False)
        telegram.notify(_todo("عکس یا ویدیوی مرتبط و بدون واترمارک براش پیدا نشد.",
                              "یه عکس یا ویدیوی مناسب بذارید روش و با همین متن تو کانال اصلی منتشرش کنید.",
                              f"منبع: {post['source_url']}"), res.get("message_id"))
        st.add_published({"title_en": item["title"], "title_fa": post["title"], "url": item["url"],
                          "story_key": entry["story_key"], "media": "review",
                          "message_id": res.get("message_id"), "chat": review})
        return "sent to the draft channel for review (no clean media)"
    if m and charts:
        try:
            res = telegram.send_album(chat, caption, [m] + charts)
            st.add_published({"title_en": item["title"], "title_fa": post["title"], "url": item["url"],
                              "story_key": entry["story_key"], "media": f"album ({m['kind']} + {len(charts)} charts)",
                              "message_id": res.get("message_id"), "chat": chat, "media_check": media_check})
            return f"published (album: {m['kind']} + {len(charts)} charts)"
        except telegram.MaybeSent:
            raise
        except Exception as e:  # noqa
            log.warning("album send failed (%s); sending the main media only", e)
    try:
        # no clean media: don't let Telegram show the watermarked link preview of the source either
        res = telegram.send_post(chat, caption, m, preview=not watermarked(post["source_url"]))
    except telegram.MaybeSent:
        raise
    except Exception as e:
        if not m:
            raise
        log.warning("send with %s failed (%s); trying image/text", m["kind"], e)
        imgs = [c for c in cands if c["type"] == "image"]
        m2 = media.pick_one(imgs, [], 0, 0) if m["kind"] == "video" else None
        res = telegram.send_post(chat, caption, m2)
        m = m2

    st.add_published({"title_en": item["title"], "title_fa": post["title"], "url": item["url"],
                      "story_key": entry["story_key"], "media": m["kind"] if m else "none",
                      "message_id": res.get("message_id"), "chat": chat, "media_check": media_check})
    return f"published ({m['kind'] if m else 'text'})"


def is_duplicate(value, n_recent):
    """True only for a real post number from the list; "none", -1, "N/A"... mean: not a duplicate."""
    if isinstance(value, bool) or value is None:
        return False
    m = re.fullmatch(r"\s*#?(\d+)\.?\s*", str(value))
    return bool(m) and int(m.group(1)) < n_recent


def confirmed_repeat(models, cand, recent):
    """The first filter only sees headlines and sometimes calls a new story a duplicate. Before anything is dropped,
    the closer check must agree. If the AI is busy the story stays: it is checked again when the post is written."""
    try:
        return bool(editor.find_repeat(models, {"title": cand["title"], "summary": cand.get("snippet", "")}, recent))
    except Exception as e:  # noqa
        log.info("closer look not possible now (%s), keeping the story", redact(e)[:80])
        return False


# News that a small app can now be connected to ChatGPT, Claude, ... is not posted. The AI only raises a flag;
# the locks below decide, and in any doubt the story goes on as usual. What is left out is always reported.
BIG_APPS = re.compile(
    r"\b(Spotify|WhatsApp|Instagram|Facebook|Messenger|Telegram|YouTube|TikTok|Netflix|Discord|Reddit|LinkedIn|Pinterest|"
    r"Snapchat|Signal|Threads|Notion|Canva|Figma|Adobe|Photoshop|Slack|Zoom|Teams|Outlook|Gmail|Google|Drive|OneDrive|Dropbox|"
    r"Excel|PowerPoint|Office|Windows|Android|GitHub|GitLab|VS Code|Cursor|Jira|Trello|Todoist|Obsidian|Evernote|WordPress|"
    r"Shopify|Amazon|eBay|PayPal|Stripe|Uber|Airbnb|Booking|Expedia|DoorDash|Duolingo|Grammarly|Zapier|n8n|Airtable|HubSpot|"
    r"Salesforce|Blender|Unity|Unreal|Steam|Xbox|PlayStation|Apple Music|Apple Health|CarPlay|Chrome|Safari|Firefox|Edge|Brave)\b", re.I)
AI_MAKER_NEWS = re.compile(
    r"^\W*(OpenAI|ChatGPT|Codex|Anthropic|Claude|Google|Gemini|DeepMind|Microsoft|Copilot|Meta|Muse|Apple|Siri|xAI|SpaceXSI|Grok|"
    r"Perplexity|Mistral|DeepSeek|Qwen|Alibaba|Kimi|Moonshot|Amazon|Alexa|NVIDIA|Samsung|ElevenLabs|Hugging Face)\b", re.I)


def minor_app_link(cfg, members, best):
    """True only if every report of the story carries the flag and no lock says it may matter."""
    if cfg["editor"].get("minor_app_links", "report") != "report" or best >= 9:
        return False
    for c, s in members:
        text = f"{c['title']} {c.get('snippet') or ''}"
        if (s.get("minor_app_link") is not True or s.get("type") == "guide" or c["kind"] == "lab"
                or BIG_APPS.search(text) or AI_MAKER_NEWS.search(c["title"])):
            return False
    return True


def report_left_out(st):
    """Once a day: the stories left out by the rule above. They stay in memory until the message was really sent."""
    now = datetime.now(timezone.utc)
    today = now.strftime("%Y-%m-%d")
    left = st.d.get("left_out") or []
    if not left or now.hour < 6 or st.d.get("left_out_told") == today:
        return
    part = left[:12]
    lines = [f"🗂 این {len(part)} خبر منتشر نشد، چون فقط درباره‌ی وصل شدن یه اپ کوچیک به ChatGPT، Claude و مشابهشون بود.",
             "اگه کدومش به نظرتون مهمه، خودتون می‌تونید بذاریدش. وگرنه کاری لازم نیست."]
    lines += [f"\n• {x['title'][:140]}\n{x['url'][:160]}" for x in part]
    if telegram.notify("\n".join(lines)):
        st.d["left_out"] = left[len(part):]
        st.d["left_out_told"] = today


def _words(t):
    return {w for w in re.findall(r"[a-z0-9][a-z0-9.\-]+", (t or "").lower()) if len(w) > 2}


def looks_like_recent(title, recent):
    """Extra safety net against repeats: almost the same English title as a recent post."""
    a = _words(title)
    for p in recent:
        b = _words(p.get("title_en", ""))
        if len(a) >= 4 and len(b) >= 4 and len(a & b) / len(a | b) >= 0.7:
            return p.get("title_en")
    return None


# ---------------------------------------------------------------- run
class ItemTooSlow(BaseException):  # not an Exception, so no inner 'except Exception' can swallow it
    pass


def _too_slow(signum, frame):
    raise ItemTooSlow("this item took longer than 8 minutes (page, AI or video got stuck)")


signal.signal(signal.SIGALRM, _too_slow)


def run(cfg):
    started = time.time()
    st = State.load()
    items = fetch_all(cfg["feeds"], cfg["editor"]["max_age_hours"])
    bad = st.d.setdefault("bad_feeds", {})  # name -> [since when, what]
    for name, what in HEALTH.items():
        if what:
            bad[name] = [bad.get(name, [time.time()])[0], what]
        else:
            bad.pop(name, None)
    settle_unconfirmed(cfg, st)
    new = [i for i in items if not st.is_seen(i["key"])]
    log.info("%d fresh items, %d new", len(items), len(new))

    if st.first_run:
        for i in new:
            st.mark_seen(i["key"])
        st.save()
        log.info("first run: marked %d existing items as seen (no flood). From the next run new news gets posted.", len(new))
        telegram.notify(f"✅ Tech Presso روشن شد. {len(new)} خبر موجود به‌عنوان «دیده‌شده» ثبت شد؛ از اجرای بعدی، خبرهای تازه منتشر می‌شوند.")
        return

    cands = []
    for i in new:
        r = junk_reason(i["title"], i["url"])
        if r:
            log.info("pre-filter (%s): %s", r, i["title"])
            st.mark_seen(i["key"])
        else:
            cands.append(i)
    cands = cands[:40]

    triage_model = resolve_all(cfg["models"]["triage"])
    writer_model = resolve_all(cfg["models"]["writer"])
    log.info("models: triage=%s writer=%s", triage_model, writer_model)

    recent = recent_posts(cfg, st)
    recent_keys = {p.get("story_key") for p in recent}
    queued_keys = {q["story_key"] for q in st.d["queue"]}

    if cands:
        try:
            scores = editor.triage(triage_model, cands, recent)
        except Exception as e:
            log.warning("triage failed, trying again next run: %s", redact(e)[:300])
            triage_trouble(st, e)
            scores = None
        if scores is not None:
            if st.d.pop("triage_down_since", None) and st.d.pop("triage_told", None):
                telegram.notify("✅ Gemini دوباره جواب می‌ده و ربات به کار عادیش برگشت. کاری لازم نیست.")
            groups = {}
            for idx, c in enumerate(cands):
                s = scores.get(idx)
                if not s:
                    continue  # model skipped it -> try again next run
                st.mark_seen(c["key"])
                log.info("triage %2s %-40s %s", s.get("score"), s.get("story_key", "")[:40], c["title"][:80])
                groups.setdefault(s.get("story_key") or c["key"], []).append((c, s))
            for key, members in groups.items():
                if key in queued_keys:
                    continue
                similar = looks_like_recent(members[0][0]["title"], recent)
                if similar:
                    log.info("skip (same as recent post: %s): %s", similar, members[0][0]["title"])
                    continue
                best = max(int(s.get("score") or 0) for _, s in members)
                if best < cfg["editor"]["min_score"]:
                    continue
                if key in recent_keys or any(is_duplicate(s.get("duplicate_of"), len(recent)) for _, s in members):
                    if confirmed_repeat(_look_models(cfg), members[0][0], recent):
                        log.info("skip (duplicate of a recent post): %s", members[0][0]["title"])
                        continue
                    log.info("not a duplicate after a closer look: %s", members[0][0]["title"])
                if minor_app_link(cfg, members, best):
                    log.info("left out, goes to the daily list (small app connected to an AI): %s", members[0][0]["title"])
                    st.d.setdefault("left_out", []).append({"title": members[0][0]["title"], "url": members[0][0]["raw_url"]})
                    continue
                # prefer the official source, then the highest score
                members.sort(key=lambda cs: (cs[0]["kind"] != "lab", -int(cs[1].get("score") or 0)))
                lead = members[0][0]
                st.d["queue"].append({"item": lead, "score": best, "story_key": key,
                                      "alts": [c["raw_url"] for c, _ in members[1:3]],
                                      "guide": all(s.get("type") == "guide" for _, s in members),
                                      "queued_at": time.time()})
                log.info("queued (%d): %s", best, lead["title"])

    # ---- anything that waited too long (daily cap or long outage) is reported, never dropped silently
    now = time.time()
    for q in [q for q in st.d["queue"] if now - q["queued_at"] >= 18 * 3600]:
        st.d["queue"].remove(q)
        telegram.notify(f"⚠️ این خبر ۱۸ ساعت در صف ماند و منتشر نشد:\n{q['item']['title']}\n{q['item']['raw_url']}")

    st.save()  # keep what was found even if the run is stopped later

    # ---- publish from the queue
    chat = cfg["channel"]["publish_chat"] if cfg["channel"]["mode"] == "auto" else cfg["channel"]["review_chat"]
    budget = min(cfg["editor"]["max_posts_per_run"],
                 cfg["editor"]["max_posts_per_day"] - st.published_today())
    st.d["queue"].sort(key=lambda q: (-q["score"], -q["item"]["ts"]))
    done = 0
    for entry in list(st.d["queue"]):
        if done >= budget:
            break
        if time.time() - started > 14 * 60:  # leave time to save; the rest waits for the next run
            log.info("run time budget used up; remaining items wait for the next run")
            break
        try:
            signal.alarm(8 * 60)  # one item may take at most 8 minutes
            try:
                result = process(entry, cfg, st, writer_model, chat)
            except ItemTooSlow as e:
                raise RuntimeError(str(e)) from None  # counted as a real failure below
            finally:
                signal.alarm(0)
            log.info("-> %s", result)
            st.d["queue"].remove(entry)
            if result.startswith("published"):
                done += 1
        except Exception as e:
            # AI overload / rate limits are temporary: they never count, the item simply waits for the next run
            temporary = any(c in str(e) for c in ("HTTP 503", "HTTP 429", "HTTP 500", "overloaded",
                                                  "high demand", "timed out", "Max retries",
                                                  "took longer than 8 minutes"))
            n = st.d["failures"].get(entry["item"]["key"], 0) if temporary else st.fail(entry["item"]["key"])
            log.error("failed (%d%s): %s\n%s", n, ", temporary - retry next run" if temporary else "", e,
                      traceback.format_exc())
            if n >= 6:  # 6 real (non-temporary) errors
                st.d["queue"].remove(entry)
                telegram.notify(f"⚠️ این خبر بعد از ۶ تلاش منتشر نشد:\n{entry['item']['title']}\n{entry['item']['raw_url']}\nخطا: {str(e)[:300]}")
        finally:
            st.save()

    daily_report(st, cfg)
    report_left_out(st)
    st.save()


def daily_report(st, cfg=None):
    now = datetime.now(timezone.utc)
    today = now.strftime("%Y-%m-%d")
    if now.hour != 6 or st.d.get("last_report") == today:  # 06 UTC = 09:30 Tehran
        return
    st.d["last_report"] = today
    everything = st.recent_published(24)
    waiting = [p for p in everything if str(p.get("media", "")).startswith("review")]  # only went to the Manager channel
    pub = [p for p in everything if p not in waiting and p.get("media") not in ("unconfirmed", "lost")]
    vids = sum(1 for p in pub if str(p.get("media", "")).startswith(("video", "album (video")))
    imgs = sum(1 for p in pub if str(p.get("media", "")).startswith(("photo", "album (photo")))
    unchecked = sum(1 for p in pub if str(p.get("media_check", "")).startswith("unchecked"))
    better = sum(1 for p in pub if "better option" in str(p.get("media_check", "")))
    lines = [f"💚 گزارش روزانه تک‌پرسو", f"منتشرشده در ۲۴ ساعت: {len(pub)} (ویدیو {vids}، عکس {imgs})",
             f"در صف: {len(st.d['queue'])}",
             f"بررسی تصویر: {better} بار گزینه‌ی بهتری جایگزین شد، {unchecked} پست بدون بررسی (Gemini شلوغ بود)"]
    strong = sum(1 for p in pub if p.get("writer") == "strong")
    light = sum(1 for p in pub if p.get("writer") == "light")
    if strong + light:
        lines.append(f"نویسنده: {strong} پست با مدل قوی، {light} پست با مدل سبک")
    down = [f"{n} ({w[1]})" for n, w in st.d.get("bad_feeds", {}).items()
            if time.time() - w[0] > 86400 or w[1] != "error"]  # one failed fetch is not news
    if down:
        lines.append("📡 منابعی که خبر نمی‌دن: " + "، ".join(down))
    lines += [f"• {p['title_fa']}" for p in pub[-15:]]
    chat = cfg["channel"]["publish_chat"] if cfg else None
    mine = {p.get("message_id") for p in st.recent_published(72) if p.get("chat") == chat}
    hand = [c for c in telegram.channel_posts(chat) if time.time() - c["ts"] < 86400 and c["message_id"] not in mine] if chat else []
    if hand:
        lines.append(f"\n✍️ پست‌های دستی ({len(hand)}):")
        lines += [f"• {c['title_fa'][:90]}" for c in sorted(hand, key=lambda c: c["message_id"])[-15:]]
    if waiting:
        lines.append(f"\n✋ فقط به کانال مدیریت رفتن و تصمیمشون با شماست ({len(waiting)}):")
        lines += [f"• {p['title_fa']}" for p in waiting]
    if not pub and not hand:
        lines.append("⚠️ در ۲۴ ساعت گذشته هیچ پستی منتشر نشد. یه روز خلوت طبیعیه؛ اگه چند روز پشت سر هم تکرار شد، بات رو بررسی کنید.")
    telegram.notify("\n".join(lines))


def test_url(cfg, url):
    """Write one post from a single link and send it to the draft channel (for testing)."""
    st = State.load()
    writer_model = resolve_all(cfg["models"]["writer"])
    item = {"key": url_key(url), "url": normalize_url(url), "raw_url": url, "title": "", "snippet": "",
            "source": host_of(url), "kind": "news", "ts": time.time()}
    entry = {"item": item, "story_key": "manual-" + item["key"], "alts": [], "score": 10}
    st.d["published"] = []  # a manual test should not be blocked as a duplicate
    print(process(entry, cfg, st, writer_model, cfg["channel"]["review_chat"]))
    if st.d["published"]:
        telegram.notify("🧪 این پست فقط یه تسته. کاری لازم نیست و می‌تونید پاکش کنید.", st.d["published"][-1].get("message_id"))


def check(cfg):
    ok = True
    for k in ("TELEGRAM_BOT_TOKEN", "GEMINI_API_KEY"):
        print(f"{k}: {'set' if os.environ.get(k) else 'MISSING'}")
        ok &= bool(os.environ.get(k))
    print("triage models:", resolve_all(cfg["models"]["triage"]))
    print("writer models:", resolve_all(cfg["models"]["writer"]))
    me = telegram._api("getMe")
    print("bot:", "@" + me["username"])
    for chat in {cfg["channel"]["publish_chat"], cfg["channel"]["review_chat"]}:
        try:
            m = telegram._api("getChatMember", {"chat_id": chat, "user_id": me["id"]})
            print(f"{chat}: bot is {m['status']}" + ("" if m["status"] == "administrator" else "  <-- make the bot an admin!"))
        except Exception as e:  # noqa
            print(f"{chat}: {e}")
            ok = False
    items = fetch_all(cfg["feeds"], cfg["editor"]["max_age_hours"])
    print(f"feeds OK, {len(items)} fresh items")
    print("feeds with a problem:", {k: v for k, v in HEALTH.items() if v} or "none")
    print("channel page readable:", telegram.in_channel(cfg["channel"]["publish_chat"], ["https://example.com/nothing"]) is False)
    posts = telegram.channel_posts(cfg["channel"]["publish_chat"])
    print("channel posts read:", len(posts), "| newest:", max(posts, key=lambda c: c["message_id"])["title_fa"][:80] if posts else "-")
    from . import selftest
    signal.alarm(5 * 60)  # the exam must never keep the regular runs waiting when the AI is busy
    try:
        print("SELFTEST failures:", selftest.run(resolve_all(cfg["models"]["triage"]), _look_models(cfg)))
    except ItemTooSlow:
        print("SELFTEST STOPPED | the AI is too busy now, the rest was not examined")
    finally:
        signal.alarm(0)
    return ok


def main():
    cfg = load_config()
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    try:
        if cmd == "run":
            run(cfg)
        elif cmd == "alert":
            telegram.notify(" ".join(sys.argv[2:]))
        elif cmd == "check":
            sys.exit(0 if check(cfg) else 1)
        elif cmd == "test-url":
            for u in re.split(r"[\s,]+", " ".join(sys.argv[2:]).strip()):
                if u:
                    try:
                        test_url(cfg, u)
                    except Exception as e:  # keep testing the other links
                        print(f"FAILED {u}: {e}")
        else:
            print("usage: python -m techpresso [run|check|test-url URL]")
    except Exception as e:
        telegram.notify(f"🚨 Tech Presso خطا داد:\n{str(e)[:500]}")
        raise
    finally:
        media.cleanup()
