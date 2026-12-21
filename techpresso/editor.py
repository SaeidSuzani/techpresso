"""The two AI steps: (1) triage = what is worth posting, (2) writer = the Persian post."""
import json
import re

from .llm import ask_json
from .util import esc, strip_tags

# ------------------------------------------------------------------ triage
TRIAGE_SYSTEM = """You are the chief editor of "Tech Presso", a Persian-language Telegram channel that covers AI and tech news precisely, concisely and practically. Readers: Persian-speaking developers, AI power users and tech enthusiasts.

For every candidate headline decide how worth publishing it is, on a 1-10 scale. The channel is for USERS of AI: people who want to know what new things they can use or try, and what changes for them as users. Prefer news a reader can act on.
- 9-10: a major new model or a big new feature/product from a leading AI company that people can use now or very soon (e.g. a new ChatGPT / Claude / Gemini / Grok / Perplexity / Copilot / Meta AI model or app feature, a strong new open model people can run).
- 7-8: concrete, useful updates: new features in AI apps and tools (ChatGPT, Claude, Gemini, Perplexity, Cursor, Copilot, Adobe Firefly, ElevenLabs, Spotify, Apple Intelligence, ...), new APIs or developer tools, notable price/limit/access changes, important benchmark results of models people use, independent head-to-head tests of popular models (e.g. Claude vs GPT vs Gemini) with real results.
- 7: an UPCOMING consumer feature of a major AI app or agent (ChatGPT incl. dot, Claude, Gemini, Grok, Perplexity, Copilot, Cursor) that was actually seen in the app's code, a beta or a public test (typical TestingCatalog finding). Only if ordinary users will use it: business/admin/enterprise-only tools score 5. Pure rumours ("reportedly in talks", unnamed sources, no evidence) score 1-4.
- 7: a privacy or data-use change in a popular AI product that affects users by default (e.g. chats used for ads or training unless you opt out): users need to know so they can act.
- 5-6: minor tweaks, enterprise/admin-only features, research without a usable product yet.
- 1-4: business and finance (funding, loans, valuations, earnings, deals), lawsuits and politics, opinion/analysis/interviews, events, hiring, customer stories, rumours, and anything from a big company that is not about AI (music, TV, sport, hardware sales, social-media policy).

story_key: a short lowercase English slug that names the underlying EVENT (e.g. "openai-gpt-live-1-2-launch"). Different articles about the same event MUST get the same story_key.
duplicate_of: if the candidate reports the same event as one of the RECENTLY PUBLISHED posts, give that post's number; otherwise null. A follow-up with substantial NEW facts (e.g. official release after a leak) is not a duplicate.

Return JSON: {"items":[{"id":<int>,"score":<int>,"story_key":"...","duplicate_of":<int|null>,"reason":"<max 12 words>"}]} with one entry per candidate."""


def triage(model, candidates, recent):
    rec = "\n".join(f"{i}. {p.get('title_en','')} | {p.get('title_fa','')}" for i, p in enumerate(recent)) or "(none)"
    cand = "\n".join(
        f"[{i}] ({c['source']}, {'official' if c['kind']=='lab' else 'news'}) {c['title']}\n    {c['snippet'][:280]}"
        for i, c in enumerate(candidates))
    user = f"RECENTLY PUBLISHED POSTS:\n{rec}\n\nCANDIDATES:\n{cand}"
    out = ask_json(model, TRIAGE_SYSTEM, user, temperature=0.1)
    res = {}
    for it in out.get("items", []):
        try:
            res[int(it["id"])] = it
        except (KeyError, ValueError, TypeError):
            pass
    return res


# ------------------------------------------------------------------ writer
WRITER_SYSTEM = """You are the senior writer of "Tech Presso | تک‌پرِسو", a Persian Telegram channel that digests AI/tech news precisely, concisely and practically. You turn English source material into ONE finished Persian post.

ACCURACY (most important)
- Use ONLY facts stated in the SOURCE TEXT. Never invent numbers, dates, prices, names, capabilities or quotes. If a detail is unclear, leave it out.
- Keep every number exactly as in the source.
- Do not exaggerate. No hype words (انقلابی، شگفت‌انگیز، باورنکردنی) unless the source itself is quoting someone.

POST STRUCTURE (fields of the JSON)
- emoji: always "📌".
- title: one line, a clear Persian headline that says what happened. Product/model name included. No emoji, no clickbait.
- summary: 2-3 short sentences: who released/did what, what it is for, and how/where it is available (app, API, open weights, price) if the source says so.
- UNRELEASED FEATURES: if the source says the feature is not released yet (found in code, in testing, "prepares", "is working on", leak), state it clearly in the title or the first sentence (e.g. «در حال آزمایش»، «هنوز منتشر نشده»، «به‌زودی»). Never present an unreleased feature as available.
- PRIVACY CHANGES: if a setting is on by default, say so and, if the source explains it, how users can turn it off.
- highlight: 1-3 sentences with the most interesting concrete details: key numbers, benchmark results, capabilities, what is new compared to before.
- caveat: limitations, restrictions, access limits (e.g. paid plans only, region), license caveats, risks, or what is still unknown — ONLY if the source mentions such a thing. Write it WITHOUT any prefix (the prefix «فقط یه نکته:» is added automatically). If there is no real caveat in the source, return "".

PERSIAN STYLE
- Match the channel's voice: friendly, conversational written Persian, like a knowledgeable friend explaining tech news (e.g. «متا مدل جدیدش رو با مجوز Apache 2.0 منتشر کرده»، «این مدل روی یه کارت گرافیک خانگی هم اجرا می‌شه»، «جالب‌ترین بخشش اینه که...»). Use colloquial forms like رو، داره، می‌شه، یه — but keep it clean and professional: no slang, no jokes. Never write a word-for-word translation.
- RIGHT-TO-LEFT: the title and EVERY paragraph must START with a Persian word, never with a Latin name, number or symbol (write «شرکت Google ...» or «مدل Gemini Live 1 ...», not «Google ...»).
- Short, clear sentences. Use the Persian half-space (‌) where standard (می‌شود، مدل‌ها، هوش مصنوعی).
- Keep brand, company, product, model and person names in their original Latin script (OpenAI, Gemini 4, Sam Altman). Never transliterate them.
- Write EVERY number with English digits 0-9, never Persian digits: 31 درصد، 2 برابر، 4K، 2026، GPT-5, 30B, 1M token, v5.1, Apache 2.0.
- Common technical terms can stay English when Persian readers use them that way (API، open-weight، benchmark، agent) — but explain nothing in brackets.
- LENGTH: title + summary + highlight + caveat together must be at most {budget} characters. Be dense; remove anything secondary.

DECISION
- publish = false if the source text does not actually contain a concrete news story (paywall, empty page, pure opinion/promo), or if it is the same event as one of the RECENTLY PUBLISHED posts with no substantial new facts.

MEDIA
You get a numbered list of media found on the article page and on the official source page. Choose which ones show THIS news best, best first:
- Prefer an official demo video of the product/model in this news (company page, company's X post, official YouTube) over anything else.
- Then images that carry information: product screenshots, benchmark charts, official key visual of the announcement.
- EXCLUDE anything unrelated: videos about other stories, "related videos", ads, podcasts, author photos, generic stock images, long keynotes/livestreams.
- "video?" means a social post that MAY contain a video.
Return the indices in media_order (may be empty).

SOURCE LINK
source_url: choose the best link for readers among the given URLs — the official announcement if it is among them, otherwise the article URL.

COVER (only used when no clean photo/video exists)
- cover_title: the product, model or company name in Latin script, at most 3 words (e.g. "ChatGPT Plus", "Grok 5", "Mistral Medium 4").
- status: "testing" if not released yet, "new" for a new launch, "update" for a new feature/version of an existing product, "privacy" for a privacy/data change, "research" for research.

Return JSON only:
{"publish":true|false,"reason":"<short English reason>","emoji":"...","title":"...","summary":"...","highlight":"...","caveat":"...","media_order":[...],"source_url":"...","cover_title":"...","status":"testing|new|update|privacy|research"}"""


def _media_list(media):
    lines = []
    for i, m in enumerate(media):
        lines.append(f"[{i}] {m['type']} | from: {m.get('page','article')} {m['origin']} | {m['url'][:140]}"
                     + (f" | context: {m['context'][:120]}" if m.get("context") else ""))
    return "\n".join(lines) or "(no media found)"


def write_post(model, item, article, primary_pages, media, recent, budget=820):
    rec = "\n".join(f"- {p.get('title_en','')} | {p.get('title_fa','')}" for p in recent) or "(none)"
    blocks = [f"ARTICLE ({item['source']}): {article.get('url', item['url'])}\nTITLE: {item['title']}\n\n{article['text'][:9000]}"]
    for pp in primary_pages:
        blocks.append(f"OFFICIAL SOURCE PAGE: {pp['url']}\nTITLE: {pp.get('title','')}\n\n{pp['text'][:6000]}")
    urls = [article.get("url", item["url"])] + [p["url"] for p in primary_pages]
    user = ("RECENTLY PUBLISHED POSTS:\n" + rec +
            "\n\n=== SOURCE TEXT ===\n" + "\n\n---\n\n".join(blocks) +
            "\n\n=== MEDIA ===\n" + _media_list(media) +
            "\n\n=== CANDIDATE SOURCE URLS ===\n" + "\n".join(urls))
    system = WRITER_SYSTEM.replace("{budget}", str(budget))
    post = ask_json(model, system, user, temperature=0.4)
    if post.get("source_url") not in urls:
        post["source_url"] = urls[0]
    return post


SHORTEN_SYSTEM = """You shorten a Persian news post. Keep the same JSON fields (emoji,title,summary,highlight,caveat), keep all key facts and numbers, keep the style, remove secondary details. Total characters of title+summary+highlight+caveat must be at most {budget}. Return JSON only."""


def shorten(model, post, budget):
    fields = {k: post.get(k, "") for k in ("emoji", "title", "summary", "highlight", "caveat")}
    out = ask_json(model, SHORTEN_SYSTEM.replace("{budget}", str(budget)),
                   json.dumps(fields, ensure_ascii=False), temperature=0.2)
    post.update({k: out.get(k, post.get(k, "")) for k in fields})
    return post


# ------------------------------------------------------------------ formatting
def source_label(url, fallback):
    from .util import host_of
    h = host_of(url)
    known = {"openai.com": "OpenAI", "deepmind.google": "Google DeepMind", "blog.google": "Google",
             "anthropic.com": "Anthropic", "claude.com": "Anthropic", "ai.meta.com": "Meta AI",
             "mistral.ai": "Mistral AI", "x.ai": "xAI", "huggingface.co": "Hugging Face",
             "the-decoder.com": "The Decoder", "techcrunch.com": "TechCrunch", "theverge.com": "The Verge",
             "engadget.com": "Engadget", "technologyreview.com": "MIT Tech Review",
             "testingcatalog.com": "TestingCatalog", "github.com": "GitHub", "arxiv.org": "arXiv",
             "x.com": "X", "twitter.com": "X", "nvidia.com": "NVIDIA", "cursor.com": "Cursor"}
    for d, n in known.items():
        if h == d or h.endswith("." + d):
            return n
    return fallback or h


RLM = "\u200f"  # right-to-left mark: makes Telegram align Persian paragraphs to the right


_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩٫٬٪", "01234567890123456789.,%")


def _latin(text):
    """All numbers in English digits (the channel style), even if the model wrote Persian ones."""
    return (text or "").translate(_DIGITS)


def _rtl(text):
    return "\n".join(RLM + line for line in text.split("\n"))


def build_caption(post, source_name, signature):
    parts = [_rtl(f"📌 <b>{esc(_latin(post['title'].strip()))}</b>")]
    for k in ("summary", "highlight"):
        if post.get(k, "").strip():
            parts.append(_rtl(esc(_latin(post[k].strip()))))
    cav = re.sub(r"^\s*فقط (یک|یه) نکته\s*[:：]\s*", "", post.get("caveat", "") or "").strip()
    if cav:
        parts.append(_rtl("فقط یه نکته: " + esc(_latin(cav))))
    url = post["source_url"].replace('"', "%22")
    parts.append(f'📰 <a href="{esc(url)}">Source</a>\n{esc(signature)}')
    return "\n\n".join(parts)


def visible_len(caption_html):
    """Length as Telegram counts it (tags removed, entities decoded, newlines counted)."""
    import html as _html
    text = _html.unescape(re.sub(r"<[^>]+>", "", caption_html))
    return len(text.encode("utf-16-le")) // 2  # Telegram counts UTF-16 units (emoji = 2)
