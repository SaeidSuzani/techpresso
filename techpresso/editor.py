"""The two AI steps: (1) triage = what is worth posting, (2) writer = the Persian post."""
import json
import re

from .llm import ask_json
from .util import esc, log, strip_tags

# ------------------------------------------------------------------ triage
TRIAGE_SYSTEM = """You are the chief editor of "Tech Presso", a Persian-language Telegram channel that covers AI and tech news precisely, concisely and practically. Readers: Persian-speaking developers, AI power users and tech enthusiasts.

For every candidate headline decide how worth publishing it is, on a 1-10 scale. The channel is for USERS of AI: people who want to know what new things they can use or try, and what changes for them as users. Prefer news a reader can act on.
- 9-10: a major new model or a big new feature/product from a leading AI company that people can use now or very soon (e.g. a new ChatGPT / Claude / Gemini / Grok / Perplexity / Copilot / Meta AI model or app feature, a strong new open model people can run).
- 7-8: concrete, useful updates: new features in AI apps and tools (ChatGPT, Claude, Gemini, Perplexity, Cursor, Copilot, Adobe Firefly, ElevenLabs, Spotify, Apple Intelligence, ...), new APIs or developer tools, notable price/limit/access changes, important benchmark results of models people use, independent head-to-head tests of popular models (e.g. Claude vs GPT vs Gemini) with real results.
- 7-8: an UPCOMING model or feature that the COMPANY ITSELF has officially announced or confirmed ("coming soon", "next week", a waitlist, a release date, an official teaser by the company or its CEO). Only if ordinary users will use it: business/admin/enterprise-only tools score 5.
- 7 (exactly 7, not more): SHOWPIECE - a leading AI company (OpenAI, Google, Meta, ByteDance, Alibaba, Tencent, Kuaishou Kling, Runway, Luma, ...) officially launches a major new model that creates video, images, 3D or interactive worlds, music or voices, with its own public demos, but for now only invited testers or partners can use it. It passes if the company has a waitlist or says that wider access will follow: readers love to see these demos and can sign up. This comes before the rules below about enterprise-only and Chinese companies. It does not cover: a leak, a research paper or a model with neither a waitlist nor announced wider access, a small update or variant, a lesser-known maker, a model only for robots, cars or industry, or a tool for companies to manage or automate work.
- 4: LEAKS - a feature or model that someone found in an app's code, a hidden flag, a beta, an A/B test or a leaker's screenshot, but the company has NOT announced it (typical TestingCatalog "is testing / prepares / is working on / spotted" findings). The channel does not publish leaks. Pure rumours ("reportedly in talks", unnamed sources) score 1-3.
  Exception: if the same article ALSO reports an official release or official announcement, score that official part normally.
- 7-8: a CONFIRMED and serious security incident at one of the GIANTS: OpenAI (ChatGPT, Codex), Google (Gemini, Android, Gmail), Anthropic (Claude), Microsoft (Windows, Copilot, GitHub), Meta (WhatsApp, Instagram), Apple, Amazon (Alexa, AWS), NVIDIA, SpaceXSI/xAI (Grok, X), DeepSeek, Telegram. Serious means: user data or chats leaked, model code or weights stolen, accounts taken over, or a hole that is being used against ordinary people. It passes even if users have nothing to do. Only once the company, a regulator filing or a serious security report confirms it; an unconfirmed claim by a hacker or a rumour scores 4. This is not "business", "politics" or a leak of an unreleased feature.
- At most 4: every other hack, breach, data leak or security hole - at any company or product that is not one of these giants, however private the stolen data is and even if the product uses AI or says it has millions of users (a voice recorder, a note-taking app, a startup, a shop, a bank, a game, a hospital, ...), a small bug at a giant that was fixed before anybody was harmed, and general stories about waves of attacks, hackers or cybercrime. That a victim merely runs on a giant's cloud (AWS, Azure, Google Cloud) or uses its model does not make it the giant's incident.
- 7: a privacy or data-use change in a popular AI product that affects users by default (e.g. chats used for ads or training unless you opt out): users need to know so they can act.
- 5-6: minor tweaks, research without a usable product yet.
- At most 5, however big the company: news only for organisations - a contract or deal in which a company, government or school adopts an AI product, or a feature, plan or setting that exists only for business, enterprise, education or government accounts, for administrators or for IT teams. This does not lower a feature that people with an ordinary free or paid personal account (Free, Go, Plus, Pro, Max, ...) can use as well, a tool or API any individual developer can sign up for, a change that affects people's own data or privacy, or a confirmed security incident at one of the giants.
- 4: a company presents a new team, research lab, partnership, programme or initiative (e.g. "X launches a science lab", "X and Y join forces") and there is nothing a reader can use now.
- Chinese AI companies (Alibaba Qwen, DeepSeek, Moonshot Kimi, Z.ai GLM, Tencent, ByteDance, MiniMax, ...) are judged by the same scale, but only news for ORDINARY users passes: something people outside China can open and try right away in an app or website (a new Kimi / Qwen / DeepSeek chat model, a video or image generator), or a major new flagship model of a well-known maker, scores 7 or more. Specialist releases score at most 5, even with record benchmarks: open weights from a lesser-known lab or research team, agent / terminal / coding frameworks, inference tools, benchmarks, small or variant models. A product only available in China or only in Chinese scores 4. Chips, data centres, cars, robots and industry projects score 1-4.
- At most 5, however historic or impressive: a scientific or mathematical achievement of an AI (a proof, a solved problem, an olympiad medal, a discovery, a record) that gives readers nothing to use, try or do. Ask: "what can an ordinary user do with this today or soon?" If the answer is "nothing", it does not pass. This does not lower a new or officially announced model, app or feature, nor a warning about a product people already use.
- 1-4: business and finance (funding, loans, valuations, earnings, deals), lawsuits and politics, opinion/analysis/interviews, events, hiring, customer stories, rumours, and anything from a big company that is not about AI (music, TV, sport, hardware sales, social-media policy).

type: "guide" when the piece mainly TEACHES how to use something that already exists: a how-to ("How to ... with ..."), tutorial, tips, best practices, prompting guide, cookbook, walkthrough or explainer ("What is ..."), also when the company itself publishes it. Otherwise "news". The launch of a new model, app, feature, tool or API is "news" even if the article also explains how to use it. Score a guide by its usefulness like everything else; it is only sent to the editors.

minor_app_link: true ONLY if the whole news is that a third-party app with a small or niche audience can now be connected to an AI assistant (ChatGPT, Claude, Gemini, Grok, ...), e.g. through MCP, a connector or a plugin. Otherwise false: a widely used app (Spotify, WhatsApp, Notion, Canva, Slack, Gmail, ...), anything the AI company itself releases, a new app or model, an app that got an AI feature of its own, and every case you are not sure about. This flag must NOT change the score: score the item exactly as you would without it.

story_key: a short lowercase English slug that names the underlying EVENT (e.g. "openai-gpt-live-1-2-launch"). Different articles about the same event MUST get the same story_key.
duplicate_of: if the candidate reports the same event as one of the RECENTLY PUBLISHED posts, give that post's number; otherwise null. Another outlet covering the SAME launch from a different angle (its price, its restrictions, its benchmarks, reactions to it) within a few days IS a duplicate, and gets the same story_key. Not a duplicate: an official release after a leak, the company's own launch after a post that only said a few selected people are testing it (but one more report about that same limited test IS a duplicate), or something separate that readers can newly use (a new guide, a new feature, a new app).

Return JSON: {"items":[{"id":<int>,"score":<int>,"story_key":"...","type":"news|guide","minor_app_link":true|false,"duplicate_of":<int|null>,"reason":"<max 12 words>"}]} with one entry per candidate."""


def _short(p, n):
    """The body of an earlier post in one line, without its headline and footer."""
    body = (p.get("text") or "").split("\n", 1)
    return re.sub(r"\s+", " ", (body[1] if len(body) > 1 else "").split("📰")[0]).strip()[:n]


REPEAT_SYSTEM = """You guard a Telegram channel against repeated news. You get a NEW POST that is about to be published and the EARLIER POSTS of the last days.
First write in one short English sentence what the NEW POST's main news is (its headline event). Then compare that event with every earlier post.
It is a REPEAT if a reader of the earlier post would say "I already read this here": the same release, launch or announcement of the same product, version, plan or company decision - even if the new post comes from another outlet, has another angle, other numbers, benchmarks, examples, tests or more details.
It is NOT a repeat if the headline event itself is new: another product or another version; a feature, app, guide or offer that the earlier post does not have; wider availability than before, but only if the NEW POST itself says in words that access was opened to more people than before (that it merely does not mention a limit, or lists other customers, is NOT wider availability); an official release after a leak or a "coming soon"; the real launch of a product after an earlier post that only said it exists, is being tested by a few selected people or will come later. Such a launch is: the company's own announcement with details, or a paid plan gets it, or anyone can now apply for access. This exception needs two things: the earlier post speaks only of a test, a promise or a teaser, AND the NEW POST itself says in words who can get or request it now. An earlier post which says that the company released, launched or introduced the product - even if only for selected teams or customers - already IS the launch: another report of it is a repeat, and so is another report that only repeats the limited test.
Two posts about the same company or model are not automatically repeats: the EVENT must be the same.
Return JSON only: {"main_news":"...","closest":<number of the most similar earlier post or null>,"repeat":true|false,"why":"<max 15 English words>"}"""


def _names(text):
    return {w for w in re.findall(r"[a-z0-9][a-z0-9.\-]*[a-z0-9]", (text or "").lower()) if re.search(r"[a-z]", w) and len(w) > 2}


def find_repeat(model, post, recent):
    """Compare the finished post with the earlier ones by content, not by headline only. Returns the earlier post or None."""
    mine = _names(" ".join(str(post.get(k) or "") for k in ("title", "summary")))
    title = _names(post.get("title"))
    scored = []
    for p in recent:
        theirs = _names(f"{p.get('title_en', '')} {p.get('title_fa', '')} {_short(p, 700)}")
        common = len(title & _names(f"{p.get('title_en', '')} {p.get('title_fa', '')}")) * 3 + len(mine & theirs)
        if title & theirs or mine & _names(p.get("title_fa")):
            scored.append((common, p))
    close = [p for _, p in sorted(scored, key=lambda x: -x[0])[:8]]
    if not close:
        return None
    old = "\n\n".join(f"[{i}] {p.get('title_fa') or p.get('title_en')}\n{_short(p, 700) or p.get('title_en', '')}" for i, p in enumerate(close))
    new = "\n".join(str(post.get(k) or "") for k in ("title", "summary", "highlight", "caveat"))
    out = ask_json(model, REPEAT_SYSTEM, f"NEW POST:\n{new}\n\nEARLIER POSTS:\n{old}", temperature=0)
    log.info("repeat check: %s | closest %s | %s", out.get("repeat"), out.get("closest"), str(out.get("why"))[:120])
    n = out.get("closest")
    if out.get("repeat") is True and isinstance(n, int) and not isinstance(n, bool) and 0 <= n < len(close):
        return close[n]
    return None


def triage(model, candidates, recent):
    rec = "\n".join(f"{i}. {p.get('title_en','')} | {p.get('title_fa','')} | {_short(p, 260)}" for i, p in enumerate(recent)) or "(none)"
    cand = "\n".join(
        f"[{i}] ({c['source']}, {'official' if c['kind']=='lab' else 'news'}) {c['title']}\n    {c['snippet'][:280]}"
        for i, c in enumerate(candidates))
    user = f"RECENTLY PUBLISHED POSTS:\n{rec}\n\nCANDIDATES:\n{cand}"
    out = ask_json(model, TRIAGE_SYSTEM, user, temperature=0.1)
    res = {}
    if isinstance(out, dict):
        out = out.get("items") or []
    for it in out if isinstance(out, list) else []:  # sometimes the AI returns the bare list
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
- Write about THE STORY named at the top, and nothing else. Linked official pages are only extra detail: if such a page is about a different product, study or announcement, ignore it completely.
- Do not exaggerate. No hype words (انقلابی، شگفت‌انگیز، باورنکردنی) unless the source itself is quoting someone.
- ABSOLUTE WORDS («تنها», «تنها راه», «اولین», «کاملاً», «همیشه», «هیچ‌وقت», «بهترین», «سریع‌ترین», ...): write one only if the source itself says exactly that (only, first, fully, always, never, best, fastest). If the source describes ONE way to do something, do not call it the only way; if it says something is reduced or turned off in part, do not say it is completely gone.

POST STRUCTURE (fields of the JSON)
- emoji: always "📌".
- title: one line, a clear Persian headline that says what happened. Product/model name included. No emoji, no clickbait.
- summary: 2-3 short sentences: who released/did what, what it is for, and how/where it is available (app, API, open weights, price) if the source says so.
- UNRELEASED FEATURES: if the source says the feature is not released yet (found in code, in testing, "prepares", "is working on", leak), state it clearly in the title or the first sentence (e.g. «در حال آزمایش»، «هنوز منتشر نشده»، «به‌زودی»). Never present an unreleased feature as available.
- PRIVACY CHANGES: if a setting is on by default, say so and, if the source explains it, how users can turn it off.
- highlight: 1-3 sentences with the most interesting concrete details: key numbers, benchmark results, capabilities, what is new compared to before.
- caveat: limitations, restrictions, access limits (e.g. paid plans only, region), license caveats, risks, or what is still unknown — ONLY if the source mentions such a thing. Write it WITHOUT any prefix (the prefix «فقط یه نکته:» is added automatically). If there is no real caveat in the source, return "".

PERSIAN STYLE (every post must read the same way; follow it exactly)
Every post has the same shape:
- title: a news headline in neutral written Persian, past tense, e.g. «شرکت Google مدل Gemini 4 Helium را روی اپ‌ها و API منتشر کرد», «شرکت Meta مدل متن‌باز Muse Glimmer 1.5 را برای کدنویسی منتشر کرد». For unreleased features: «شرکت OpenAI در حال آزمایش ... است». The verb must fit the thing: a model, app or feature «منتشر کرد»; a team, plan, programme or partnership «معرفی کرد» or «راه‌اندازی کرد». The title is the ONLY formal part.
- summary: conversational, starts with the company in Persian or «شرکت X» («گوگل ...», «متا ...», «اپل ...», «مایکروسافت ...», «آمازون ...», «انویدیا ...», otherwise «شرکت OpenAI ...», «شرکت Anthropic ...») or «این مدل ...». What happened, what it is for, where/how it is available.
- highlight: ALWAYS starts with «جالب‌ترین بخشش» + a short phrase + «؛» then the concrete details, e.g. «جالب‌ترین بخشش سرعت و بهره‌وریشه؛ ...», «جالب‌ترین بخشش کاربردهای زنده‌شه؛ ...».
- caveat: conversational, limits/prices/plans/risks (no prefix).
BODY VOICE (summary, highlight, caveat): spoken-style written Persian, like a knowledgeable friend. ALWAYS use the colloquial forms, never the formal ones:
  را→رو، یک→یه، است→ـه/هست (مثلاً «در دسترسه»، «محدوده»)، می‌شود→می‌شه، می‌کند→می‌کنه، می‌دهد→می‌ده، می‌تواند→می‌تونه، می‌آید→میاد، می‌رود→می‌ره، می‌گوید→می‌گه، دارد→داره، کرده است→کرده، شده است→شده، آن‌ها→اون‌ها، آن→اون، خود→خودش (where natural)، کاربران→کاربرها is optional.
  Example body sentence: «متا مدل چندوجهی Muse Glimmer 1.5 رو با 30B پارامتر و مجوز Apache 2.0 روی Hugging Face عرضه کرده. این مدل از متن، تصویر و ویدیو پشتیبانی می‌کنه و روی یه GPU خانگی اجرا می‌شه.»
  Clean and professional: no slang, no jokes, no exclamation-mark hype. Never a word-for-word translation.
REFERENCE POST (copy this voice and shape):
  title: شرکت Google مدل Gemini 4 Helium را روی اپ‌ها و API منتشر کرد
  summary: گوگل جانشین Gemini 4 Hydrogen رو به‌صورت جهانی در اپ Gemini، AI Studio و API عرضه کرده و مدل پیش‌فرض ایجنت جدید Gemini گذاشته. این مدل با پنجره 1M برای کارهای پرحجم و کدنویسی ساخته شده.
  highlight: جالب‌ترین بخشش سرعت و بهره‌وریشه؛ در Artificial Analysis v5.1 با امتیاز 55 هم‌سطح Claude Opus 5.5 شده، اما با حدود یک‌سوم هزینه. نسبت به Hydrogen بیش از 40% توکن خروجی کمتری تولید می‌کنه و کدنویسی رو تا 2 برابر سریع‌تر انجام می‌ده.
  caveat: قیمتش 1.50 دلار ورودی و 7.50 دلار خروجی به ازای هر میلیون توکنه و کاربران رایگان فقط با انتخاب خودکار مدل بهش دسترسی دارن.
SAY THE CONTENT, NOT THE TABLE OF CONTENTS (very important)
- Never describe WHAT a guide, report, study, update or announcement "contains", "covers" or "includes" (e.g. «شامل توصیه‌هایی برای مدیریت کارها و تنظیمات API می‌شه» is FORBIDDEN). Write the actual advice, finding or change itself, with its concrete details.
- For guides, tips, how-tos, best practices, reports and studies: the summary says what it is in ONE short clause and then gives the most useful concrete point; the highlight gives the next most useful concrete points (the exact setting, number, file name, command, price, condition); the caveat gives a concrete limit or condition.
- Self-check before answering: for every sentence ask "could a reader DO or LEARN something specific from this sentence?" If not, replace it with the specific detail from the source.
  BAD:  «شرکت Anthropic راهنمای جدیدی برای پرامپت‌نویسی Claude Opus 5.6 منتشر کرده که شامل توصیه‌هایی برای مدیریت کارها، کاهش تست‌های تکراری و تنظیمات API می‌شه.»
  GOOD: «شرکت Anthropic همزمان با Claude Opus 5.6 یه راهنمای پرامپت‌نویسی منتشر کرده. توصیه اصلیش اینه که کارهای بزرگ‌تر رو یک‌جا به مدل بدین و معیار موفقیت رو مشخص کنین؛ مدل خودش راه رسیدن به هدف رو پیدا می‌کنه.»
  GOOD highlight: «جالب‌ترین بخشش جلوگیری از تست‌های تکراریه؛ این مدل بیشتر از قبل کارش رو چک می‌کنه، برای همین Anthropic پیشنهاد می‌کنه تو فایل CLAUDE.md قانون بذارین که فقط یه‌بار تغییرات و یه‌بار در انتها کل مجموعه رو تست کنه.»
- Every number you write must be in the source. If you cannot find a concrete detail for a sentence, drop the sentence instead of writing a vague one.

RULES THAT STILL APPLY
- RIGHT-TO-LEFT: the title and EVERY paragraph must START with a Persian word, never with a Latin name, number or symbol.
- Short, clear sentences. Use the Persian half-space (‌) where standard (می‌شه، مدل‌ها، جالب‌ترین).
- Keep product, model and person names in Latin script (Gemini 4, GPT-Live-1.2, Sam Altman); never transliterate them. Only the well-known company names above may be written in Persian at the start of the summary.
- Write EVERY number with English digits 0-9, never Persian digits: 31 درصد، 2 برابر، 4K، 2026، 30B، 1M، v5.1.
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
- A video from a private person's X account (not the company or product account, few followers) is NOT official: choose it only when nothing official exists AND its text shows it is a demo of exactly this product.
Return the indices in media_order (may be empty).

ALBUM (charts and numbers)
Only when this news is a NEW or UPDATED important AI model or product (a model launch, a major version, a big feature with measured results):
list in "album" the indices of IMAGES that carry real data — benchmark charts, comparison tables, pricing tables, performance or speed graphs, evaluation results — best first, at most 5.
Never include: logos, photos of people, generic hero/key-visual art, UI screenshots without numbers, the same chart twice in another size.
For every other kind of news, or when no such image exists, return [].

SOURCE LINK
source_url: choose the best link for readers among the given URLs — the official announcement if it is among them, otherwise the article URL.

COVER (only used when no clean photo/video exists)
- cover_title: the product, model or company name in Latin script, at most 3 words (e.g. "ChatGPT Plus", "Grok 5", "Mistral Medium 4").
- status: "testing" if not released yet, "new" for a new launch, "update" for a new feature/version of an existing product, "privacy" for a privacy/data change, "research" for research, "guide" when the source mainly teaches how to use something that already exists (how-to, tutorial, tips, best practices, prompting guide, explainer) and does not announce a new model, app, feature, tool or API.

Return JSON only:
{"publish":true|false,"reason":"<short English reason>","emoji":"...","title":"...","summary":"...","highlight":"...","caveat":"...","media_order":[...],"album":[...],"source_url":"...","cover_title":"...","status":"testing|new|update|privacy|research|guide"}"""


MEDIA_CHECK_SYSTEM = """You check the picture or video that will be published with a news post on a Telegram channel.
You get the post's headline and summary, where the media came from, and 1-3 frames of it.
Answer {"match": true|false, "reason": "<short English reason>"}.
match = true when the media clearly shows THIS news: the product/model/app/feature itself, its demo or UI,
its official announcement graphic or key visual, its benchmark/pricing chart, or the company and product named in the post.
match = false when it shows something else: another product, model or story (even from the same company),
an unrelated demo, generic stock footage, random people, an ad, a podcast/interview set, or decoration that has nothing to do with the post.
If the frames are too dark/blank to judge, or it is the official announcement image of this news, answer true.
Return JSON only."""


PICK_MEDIA_SYSTEM = """You choose the picture or video for a news post on a Telegram channel.
You get the post's headline and summary, and up to 3 candidates labelled A, B, C. The images that follow
belong to the candidates in the order the text lists them (a video has 2 frames, a picture has 1).
Pick the ONE candidate that best illustrates THIS specific story - not just the same company or product in general:
  best:   a demo/visual of exactly what the post is about (the feature, the guide's subject, the result, the chart of this news)
  good:   the official announcement graphic / key visual of this news
  weaker: a general visual of the same product or company
When two are about equally good, prefer a video over a picture, and the company's own page or account over a news site's copy.
NEVER choose a candidate that has a watermark, @handle or logo of a third party (a leaker, a news site, a social
account) stamped on it - only the company's own branding is fine. Treat such a candidate as unusable.
Answer "none" only if EVERY candidate shows something else (another product or story, stock footage, random people,
an ad) or is watermarked by a third party.
Return {"best": "A"|"B"|"C"|"none", "reason": "<short English reason>"} - JSON only."""


FILTER_ALBUM_SYSTEM = """You check pictures that would be published together as an album with a news post.
Keep a picture ONLY if (1) it carries real data - a benchmark chart, comparison or pricing table, performance graph,
evaluation results - AND (2) it is about THIS news, AND (3) it has NO watermark, @handle or logo of a third party
(a leaker, news site or social account; the company's own branding is fine).
Drop UI screenshots without numbers, photos, decoration, and anything watermarked by someone else.
The pictures are numbered 0, 1, 2, ... in the order given. Return {"keep": [indices], "reason": "<short>"} - JSON only."""


def filter_album(model, post, item_title, pictures):
    user = (f"POST HEADLINE: {post.get('title', '')}\nPOST SUMMARY: {post.get('summary', '')}\n"
            f"ORIGINAL TITLE: {item_title}\nPICTURES: {len(pictures)} (numbered 0..{len(pictures) - 1})")
    out = ask_json(model, FILTER_ALBUM_SYSTEM, user, temperature=0.0, max_tokens=300, images=pictures, rounds=1)
    keep = {int(i) for i in out.get("keep", []) if str(i).lstrip("-").isdigit()}
    log.info("album check keeps %s of %d (%s)", sorted(keep), len(pictures), str(out.get("reason", ""))[:100])
    return keep


def pick_best_media(model, post, item_title, options):
    """options: [(frames, description)]. Returns the index of the best one, or None if none fits."""
    letters = "ABC"
    lines, images = [], []
    for i, (frames, desc) in enumerate(options[:3]):
        lines.append(f"Candidate {letters[i]}: {desc} - {len(frames)} image(s)")
        images += frames
    user = (f"POST HEADLINE: {post.get('title', '')}\nPOST SUMMARY: {post.get('summary', '')}\n"
            f"ORIGINAL TITLE: {item_title}\n\nCANDIDATES (their images follow in this order):\n" + "\n".join(lines))
    out = ask_json(model, PICK_MEDIA_SYSTEM, user, temperature=0.0, max_tokens=300, images=images,
                   rounds=2)  # one short wait if every model is busy
    best = str(out.get("best", "A")).strip().upper()[:4]
    log.info("media pick: %s (%s)", best, str(out.get("reason", ""))[:120])
    if best == "NONE":
        return None
    return letters.index(best) if best in letters[:len(options)] else 0


def media_matches(model, post, item_title, frames, context):
    user = (f"POST HEADLINE: {post.get('title', '')}\nPOST SUMMARY: {post.get('summary', '')}\n"
            f"ORIGINAL TITLE: {item_title}\nMEDIA SOURCE/CONTEXT: {context}")
    out = ask_json(model, MEDIA_CHECK_SYSTEM, user, temperature=0.0, max_tokens=300, images=frames,
                   rounds=1)  # a quick look only: never wait long for it
    return bool(out.get("match", True)), str(out.get("reason", ""))


def _media_list(media):
    lines = []
    for i, m in enumerate(media):
        lines.append(f"[{i}] {m['type']} | from: {m.get('page','article')} {m['origin']} | {m['url'][:140]}"
                     + (f" | context: {m['context'][:120]}" if m.get("context") else ""))
    return "\n".join(lines) or "(no media found)"


def write_post(model, item, article, primary_pages, media, recent, budget=820, rounds=3):
    rec = "\n".join(f"- {p.get('title_en','')} | {p.get('title_fa','')}" for p in recent) or "(none)"
    title = item["title"] or article.get("title", "")
    blocks = [f"MAIN ARTICLE ({item['source']}): {article.get('url', item['url'])}\nTITLE: {title}\n\n{article['text'][:9000]}"]
    for pp in primary_pages:
        blocks.append(f"LINKED OFFICIAL PAGE (use only if it is about THE STORY): {pp['url']}\nTITLE: {pp.get('title','')}\n\n{pp['text'][:6000]}")
    urls = [article.get("url", item["url"])] + [p["url"] for p in primary_pages]
    user = (f"THE STORY: {title}\n\nRECENTLY PUBLISHED POSTS:\n" + rec +
            "\n\n=== SOURCE TEXT ===\n" + "\n\n---\n\n".join(blocks) +
            "\n\n=== MEDIA ===\n" + _media_list(media) +
            "\n\n=== CANDIDATE SOURCE URLS ===\n" + "\n".join(urls))
    system = WRITER_SYSTEM.replace("{budget}", str(budget))
    post = ask_json(model, system, user, temperature=0.4, rounds=rounds)
    if post.get("source_url") not in urls:
        post["source_url"] = urls[0]
    return post


def foreign_names(post, item, article):
    """Product/company names in the headline that the main article's own title and opening never mention:
    a sign that the writer drifted to another story (a page that the article only links to)."""
    lead = " ".join([item["title"], article.get("title", ""), article.get("description", ""), article["text"][:2500]])
    lead = re.sub(r"[^a-z0-9]", "", lead.lower())
    names = re.findall(r"[A-Za-z][A-Za-z0-9]{3,}", post.get("title") or "")
    return [n for n in names if n.lower() not in lead]


_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")
_NUM_WORDS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
              "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30,
              "fifty": 50, "hundred": 100, "single": 1, "first": 1, "second": 2, "third": 3, "double": 2,
              "twice": 2, "doubled": 2, "triple": 3, "tripled": 3, "both": 2, "half": 50, "quarter": 25}


def _numbers(text):
    return {float(n.replace(",", "")) for n in _NUM.findall(_latin(text))}


def unsupported_numbers(post, source):
    """Numbers written in the post that appear nowhere in the source (1M = 1,000,000 and 0.3 = 30% are fine)."""
    src = _numbers(source) | {float(v) for w, v in _NUM_WORDS.items() if re.search(rf"\b{w}\b", source, re.I)}
    known = {round(s * k, 6) for s in src for k in (1, 1e3, 1e6, 1e9, 1e-3, 1e-6, 1e-9, 100, 0.01)}
    body = " ".join(str(post.get(k) or "") for k in ("title", "summary", "highlight", "caveat"))
    return sorted(n for n in _numbers(body) if round(n, 6) not in known)


FIX_SYSTEM = """You correct a Persian news post. Some numbers in it do not appear in the source text.
For each listed number: replace it with the correct value from the SOURCE, or remove that detail if the source does not give it.
Change nothing else: same style, same structure, same JSON fields (title, summary, highlight, caveat).
Write numbers with English digits. Return JSON only."""


def fix_numbers(model, post, source, wrong):
    fields = {k: post.get(k, "") for k in ("title", "summary", "highlight", "caveat")}
    user = (f"NUMBERS NOT IN THE SOURCE: {', '.join(f'{n:g}' for n in wrong)}\n\nPOST:\n"
            f"{json.dumps(fields, ensure_ascii=False)}\n\nSOURCE:\n{source[:16000]}")
    out = ask_json(model, FIX_SYSTEM, user, temperature=0.1, rounds=1)
    new = dict(post, **{k: out.get(k, fields[k]) for k in fields})
    return new if new.get("title") and new.get("summary") else post


SHORTEN_SYSTEM = """You shorten a Persian news post. Keep the same JSON fields (emoji,title,summary,highlight,caveat), keep all key facts and numbers, keep the style, remove secondary details. Total characters of title+summary+highlight+caveat must be at most {budget}. Return JSON only."""


PROOF_SYSTEM = """You are the last proofreader of a Persian Telegram channel about AI news. Work in this order.
STEP 1 "check": go through the POST sentence by sentence (title too). For each one write: "s" = its first 4 words, "en" = a literal word-for-word English translation of exactly what is written, even if it is nonsense (do not silently repair it: «دانلودش رایانه» is "its download is computer"), "source" = the few words of the SOURCE it is based on (copied, English; "none" if there are none), "ok" = false if "en" contains a word that makes no sense there, or says it differently from the source. Compare especially: free or paid, which plan, which number belongs to what, already released or only in testing/planned/waitlist, which country, which date, who did it, better or worse than what.
STEP 1b "claims": for EVERY word listed under ABSOLUTE WORDS copy the words of the SOURCE that say the same absolute thing (only, first, fully, always, never, best, ... or a clear equivalent), or "none". "none" means the post claims more than the source: add a "fact" edit that removes or softens that word and changes nothing else («تنها راه» → «یه راه», «کاملاً خنثی» → «خنثی‌تر»). If the source does say it, leave it alone.
STEP 2 "words": for EVERY word listed under UNKNOWN WORDS decide: "right" = the correct word if it is a misspelling, or "" if the word is fine (a name, a technical or borrowed word, a normal spoken form).
STEP 3 "edits": one edit for every sentence with ok=false in step 1 (a wrong letter often makes another real word: «جلسات صوتی زرده» must be «زنده»), plus missing or repeated words, broken sentences.
NOT mistakes: the spoken style (رو، یه، می‌شه، می‌تونه، اون‌ها، «در دسترسه»، «بخشش سرعتشه؛»), style preferences, synonyms, half-spaces, punctuation, English product names, details left out for brevity, ordinary describing words the source does not literally use («مدل جدید»، «مدل پیشرفته»، «ابزار»). A sentence that is true but shorter or simpler than the source is fine.
In an edit copy the wrong words EXACTLY as they stand in the field (as few words as possible, but enough to be found only once) and give the replacement in the same spoken style. For a "fact" the replacement says what the SOURCE says. Use English digits. Never add new information. No mistake: empty list.
Return JSON only: {"check":[{"s":"...","en":"...","source":"...","ok":true}],"claims":[{"word":"...","source":"..."}],"words":[{"word":"...","right":""}],"edits":[{"field":"title|summary|highlight|caveat","wrong":"...","right":"...","kind":"typo|fact","why":"<short English reason>"}]}"""

_FA_SUFFIX = ("ها", "های", "هایی", "هاش", "هاشون", "ان", "ات", "ترین", "تر", "شون", "ش", "شه", "ست", "ه", "ی", "ای", "یی", "ن", "م", "ت")


def odd_words(text):
    """Persian words that a frequency dictionary (written and spoken Persian) does not know: likely misspellings.
    Only a hint for the proofreader, never corrected by itself. Without the dictionary: no hints."""
    try:
        from wordfreq import zipf_frequency
    except ImportError:
        return []
    known = lambda w, t=1.5: zipf_frequency(w, "fa") >= t  # noqa: E731
    with_suffix = lambda p: any(p.endswith(s) and len(p) - len(s) >= 3 and known(p[:-len(s)], 2.5) for s in _FA_SUFFIX)  # noqa: E731
    out = []
    for w in dict.fromkeys(re.findall(r"[\u0621-\u063a\u0641-\u06cc\u200c]+", text)):
        w = w.strip("\u200c")
        parts = [p for p in w.split("\u200c") if p]
        if len(re.sub("[\u064b-\u0652]", "", w)) == 1 and w != "و" and re.search(rf"(?<!\S){w}(?!\S)", text):
            out.append(w)  # a lonely letter is a broken word: «با پُ شدن سهمیه»
            continue
        if not parts or known(w) or known("".join(parts)):
            continue
        if len(parts) > 1 and parts[0] in ("می", "نمی"):
            bad = not known(parts[0] + parts[1]) and not known(parts[1], 2)
        else:
            bad = any(not known(p) and not with_suffix(p) and p not in _FA_SUFFIX for p in parts)
        if bad:
            out.append(w)
    return out


ABSOLUTE = re.compile(r"(?<![\u0621-\u06cc\u200c])(?:تنها|اولین|نخستین|کاملا[ً]?|همیشه|هرگز|هیچ[\u200c ]?وقت|قطعا[ً]?|بی[\u200c ]?نقص|"
                      r"بهترین|بدترین|[\u0621-\u06cc]+[\u200c ]ترین)(?![\u0621-\u063a\u0641-\u06cc])")


def absolute_words(text):
    """«only, first, completely, best ...»: the proofreader must find each of them in the source."""
    return [w for w in dict.fromkeys(ABSOLUTE.findall(text)) if not w.startswith(("جالب", "مهم"))]


def apply_edits(post, edits, source):
    """Apply the proofreader's corrections one by one. An edit that is not exact, or that would bring in a number
    or an English name found neither in the post nor in the source, is refused. Returns (post, applied, refused)."""
    names = lambda t: set(re.findall(r"[a-z][a-z0-9]{2,}", t.lower()))  # noqa: E731
    known = names(source) | names(" ".join(str(post.get(k) or "") for k in ("title", "summary", "highlight", "caveat")))
    applied, refused = [], []
    for e in (edits if isinstance(edits, list) else [])[:10]:
        if not isinstance(e, dict):
            continue
        k, wrong, right = e.get("field"), str(e.get("wrong") or ""), str(e.get("right") or "").strip()
        old = post.get(k) or "" if k in ("title", "summary", "highlight", "caveat") else ""
        if not right and old.count(wrong) == 1 and k != "title" and len(wrong) <= 60 and absolute_words(wrong) \
                and not _numbers(wrong) and not names(wrong):  # an unproven «completely ...» may simply be left out
            cut = re.sub(r" {2,}", " ", old.replace(wrong, " ")).replace(" .", ".").replace(" ،", "،").replace(" ؛", "؛").strip()
            if len(cut) >= 25:
                post = dict(post, **{k: cut})
                applied.append(dict(e, right=""))
                continue
        ok = wrong.strip() and right and wrong != right and old.count(wrong) == 1 and len(right) <= len(wrong) + 160
        if ok and e.get("kind") != "fact":  # a typo is a small repair, not a rewrite
            ok = len(right) <= 2 * len(wrong) + 15 and _numbers(right) == _numbers(wrong)
        if ok and k == "title" and e.get("kind") == "fact":  # a headline must stay a headline
            ok = len(right) <= len(wrong) + 12
        if ok:
            gap = wrong[:len(wrong) - len(wrong.lstrip())], wrong[len(wrong.rstrip()):]  # keep the spaces around the words
            new = dict(post, **{k: old.replace(wrong, gap[0] + right + gap[1])})
            ok = names(right) <= known and set(unsupported_numbers(new, source)) <= set(unsupported_numbers(post, source))
        if ok:
            post = new
            applied.append(e)
        else:
            refused.append(e)
    return post, applied, refused


def proofread(model, post, source):
    fields = {k: _latin(post.get(k) or "") for k in ("title", "summary", "highlight", "caveat")}
    post = dict(post, **fields)
    odd = odd_words(" ".join(fields.values()))
    out = ask_json(model, PROOF_SYSTEM, f"POST:\n{json.dumps(fields, ensure_ascii=False, indent=1)}\n\nUNKNOWN WORDS: "
                   f"{'، '.join(odd) or '(none)'}\n\nABSOLUTE WORDS: "
                   f"{'، '.join(absolute_words(' '.join(fields.values()))) or '(none)'}\n\nSOURCE:\n{source[:20000]}", temperature=0.1, max_tokens=8192)
    out = out if isinstance(out, dict) else {}
    edits = [e for e in (out.get("edits") or []) if isinstance(e, dict)] if isinstance(out.get("edits"), list) else []
    for w in out.get("words") if isinstance(out.get("words"), list) else []:
        word, right = (str(w.get(k) or "").strip() for k in ("word", "right")) if isinstance(w, dict) else ("", "")
        if word in odd and right and right != word and not any(word in str(e.get("wrong")) for e in edits):
            edits += [{"field": k, "wrong": word, "right": right, "kind": "typo", "why": "unknown word"}
                      for k, v in fields.items() if word in v]
    for c in out.get("check") if isinstance(out.get("check"), list) else []:
        if isinstance(c, dict) and c.get("ok") is False:
            log.info("proofread doubts: «%s» | source: %s", str(c.get("s"))[:60], str(c.get("source"))[:90])
    for c in out.get("claims") if isinstance(out.get("claims"), list) else []:
        if isinstance(c, dict):
            log.info("absolute word «%s» | source: %s", str(c.get("word"))[:30], str(c.get("source"))[:90])
    return apply_edits(post, edits, source)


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
             "mistral.ai": "Mistral AI", "x.ai": "xAI", "spacexsi.com": "SpaceXSI", "grok.com": "SpaceXSI", "huggingface.co": "Hugging Face",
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


_COLLOQUIAL = [
    (r"(?<![\w\u200c])را(?![\w\u200c])", "رو"),
    (r"(?<![\w\u200c])یک(?![\w\u200c])", "یه"),
    (r"(نمی|می)‌شود(?![\w\u200c])", r"\1‌شه"),
    (r"(نمی|می)‌کنند(?![\w\u200c])", r"\1‌کنن"),
    (r"(نمی|می)‌کند(?![\w\u200c])", r"\1‌کنه"),
    (r"(نمی|می)‌دهند(?![\w\u200c])", r"\1‌دن"),
    (r"(نمی|می)‌دهد(?![\w\u200c])", r"\1‌ده"),
    (r"(نمی|می)‌توانند(?![\w\u200c])", r"\1‌تونن"),
    (r"(نمی|می)‌تواند(?![\w\u200c])", r"\1‌تونه"),
    (r"(نمی|می)‌گوید(?![\w\u200c])", r"\1‌گه"),
    (r"(نمی|می)‌رود(?![\w\u200c])", r"\1‌ره"),
    (r"(?<![\w\u200c])می‌آید(?![\w\u200c])", "میاد"),
    (r"(?<![\w\u200c])نمی‌آید(?![\w\u200c])", "نمیاد"),
    (r"(?<![\w\u200c])دارد(?![\w\u200c])", "داره"),
    (r"(?<![\w\u200c])ندارد(?![\w\u200c])", "نداره"),
    (r"(?<![\w\u200c])دارند(?![\w\u200c])", "دارن"),
    (r"(?<![\w\u200c])(کرده|شده|داده|گرفته|رسیده|گفته|آمده|رفته|گذاشته) است(?![\w\u200c])", r"\1"),
    (r"(?<![\w\u200c])(کرد|شد|داد|گرفت|رسید|گفت|گذاشت)ه‌اند(?![\w\u200c])", r"\1ن"),
]


def colloquial(text):
    """Safety net for the channel voice: common formal forms in the body -> spoken forms."""
    text = no_kashida(text)
    for pat, rep_ in _COLLOQUIAL:
        text = re.sub(pat, rep_, text)
    return text


def no_kashida(text):
    """The AI sometimes copies the stretched ending from its instructions: «رایگانه‌ـه» -> «رایگانه», «محدودـه» -> «محدوده»."""
    text = re.sub("ه\u200c?ـ+ه(?![\\w\u200c])", "ه", text or "")
    return re.sub("\u200c?ـ+", "", text)


def formal_title(text):
    """The headline is the one formal line of a post: «رو» as object marker becomes «را»."""
    return re.sub(r"(?<![\w\u200c])رو(?![\w\u200c])", "را", no_kashida(text))


def _rtl(text):
    return "\n".join(RLM + line for line in text.split("\n"))


def build_caption(post, source_name, signature):
    parts = [_rtl(f"📌 <b>{esc(_latin(formal_title(post['title'].strip())))}</b>")]
    for k in ("summary", "highlight"):
        if post.get(k, "").strip():
            parts.append(_rtl(esc(_latin(colloquial(post[k].strip())))))
    cav = re.sub(r"^\s*فقط (یک|یه) نکته\s*[:：]\s*", "", post.get("caveat", "") or "").strip()
    if cav:
        parts.append(_rtl("فقط یه نکته: " + esc(_latin(colloquial(cav)))))
    url = post["source_url"].replace('"', "%22")
    parts.append(f'📰 <a href="{esc(url)}">Source</a>\n{esc(signature)}')
    return "\n\n".join(parts)


def visible_len(caption_html):
    """Length as Telegram counts it (tags removed, entities decoded, newlines counted)."""
    import html as _html
    text = _html.unescape(re.sub(r"<[^>]+>", "", caption_html))
    return len(text.encode("utf-16-le")) // 2  # Telegram counts UTF-16 units (emoji = 2)
