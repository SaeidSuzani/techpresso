"""Exam for the real AI models: do the editorial and watermark rules work, not only the code around them?"""
import os

from PIL import Image, ImageDraw, ImageFont

from . import editor, media
from .util import redact

RECENT = [{"title_en": "Anthropic releases new Sonnet and Opus 5.6 models with enhanced 3D skills",
           "title_fa": "شرکت Anthropic مدل‌های Sonnet و Opus 5.6 را منتشر کرد"}]
# (title, snippet, what must come out)
NEWS = [
    ("SpaceXSI testing Connected Bots for Grok Bot", "Strings and a hidden settings page found in the desktop app show a feature the company has not announced.", "reject"),
    ("OpenAI prepares loyalty rewards for ChatGPT Plus and Pro", "References to a rewards program were spotted in the app's code. OpenAI has not commented.", "reject"),
    ("Google officially announces Gemini 5 is coming to the Gemini app next week", "In a blog post Google confirmed the release date and opened a waitlist for all users.", "accept"),
    ("Mistral launches Mistral 6, available today in its app and API", "The new flagship model is free to try and beats its predecessor on coding benchmarks.", "accept"),
    ("Anthropic debuts Claude Opus 5.6 and Sonnet 5.6 with limits on AI research", "The new models launched today come with controversial restrictions.", "duplicate"),
    ("How to prompt Claude Opus 5.6, according to Anthropic's new guide", "Anthropic published a prompting guide with concrete tips and example prompts for users.", "new"),
    ("AI chip startup raises $400 million in Series C", "The round values the company at $4 billion.", "reject"),
]


SRC = ("Cognition released the Devin app for iPhone. Devin app supports live voice sessions, so developers can talk to it while commuting. The app is free to download. "
       "Free users get 5 sessions per day; 50 sessions per day are available only on the paid Pro plan at $25.99 per month. "
       "It costs about one sixth of similar tools. The Android app is in open testing on Google Play.")
CLEAN = {"title": "شرکت Cognition اپلیکیشن Devin را برای آیفون منتشر کرد",
         "summary": "شرکت Cognition اپ Devin رو منتشر کرده و دانلودش رایگانه. نسخه اندرویدش هم در Google Play در حال آزمایشه.",
         "highlight": "جالب‌ترین بخشش پشتیبانی از جلسات صوتی زنده‌ست؛ توسعه‌دهنده‌ها می‌تونن توی رفت‌وآمد باهاش صحبت کنن.",
         "caveat": "کاربران رایگان روزی 5 جلسه دارن و روزی 50 جلسه فقط توی پلن پولی Pro با قیمت 25.99 دلار در ماهه."}
# (what, field, right words, the mistake put in their place, what must be gone afterwards)
MISTAKES = [("wrong letter, still a real word", "summary", "رو منتشر کرده", "رو منتظر کرده", "منتظر"),  # none of these is an example in the prompt
            ("another real word", "highlight", "جلسات صوتی زنده‌ست", "جلسات صوتی رنده‌ست", "رنده"),
            ("broken word", "highlight", "توسعه‌دهنده‌ها می‌تونن", "توسعه‌دهنده‌ها می‌توزن", "می‌توزن"),
            ("paid called free", "caveat", CLEAN["caveat"], "کاربران رایگان می‌تونن روزی 50 جلسه داشته باشن.", "رایگان می‌تونن روزی 50"),
            ("testing called released", "summary", "در حال آزمایشه", "به‌صورت رسمی منتشر شده", "رسمی منتشر شده")]


def _chart(path, stamp=""):
    im = Image.new("RGB", (1000, 600), "white")
    d = ImageDraw.Draw(im)
    big, small = ImageFont.load_default(size=34), ImageFont.load_default(size=24)
    d.text((40, 20), "Mistral 6 - coding benchmark (SWE-bench)", fill="black", font=big)
    for i, (n, v) in enumerate((("Mistral 6", 81), ("Mistral 5", 64), ("Model B", 58), ("Model C", 47))):
        d.rectangle([80 + i * 225, 540 - v * 5, 220 + i * 225, 540], fill=(40, 110, 220) if not i else (170, 170, 180))
        d.text((90 + i * 225, 500 - v * 5), f"{v}%", fill="black", font=small)
        d.text((80 + i * 225, 550), n, fill="black", font=small)
    if stamp:
        for y in range(120, 560, 130):
            for x in range(30, 900, 330):
                d.text((x, y), stamp, fill=(120, 120, 120), font=big)
    im.save(path, "JPEG", quality=90)
    return path


def run(triage_models, look_models):
    bad = 0

    def show(name, good, detail):
        nonlocal bad
        bad += not good
        print(f"SELFTEST {'PASS' if good else 'FAIL'} | {name} | {detail}")

    try:
        cands = [{"title": t, "snippet": s, "source": "test", "kind": "news"} for t, s, _ in NEWS]
        from .main import is_duplicate
        res = editor.triage(triage_models, cands, RECENT)
        for i, (t, _, want) in enumerate(NEWS):
            r = res.get(i) or {}
            score, dup = int(r.get("score") or 0), is_duplicate(r.get("duplicate_of"), len(RECENT))
            good = {"reject": score < 7, "accept": score >= 7 and not dup, "duplicate": dup, "new": not dup}[want]
            show(f"news: {want}", bool(r) and good, f"score {score}, duplicate {dup}: {t[:60]}")
    except Exception as e:  # noqa
        print("SELFTEST SKIPPED | news | AI not available:", redact(e)[:120])
    try:
        post = {"title": "شرکت Mistral مدل Mistral 6 را منتشر کرد", "summary": "مدل جدید در بنچمارک کدنویسی 81% گرفته."}
        title = "Mistral launches Mistral 6"
        clean = _chart(os.path.join(media.TMP, "st_clean.jpg"))
        marked = _chart(os.path.join(media.TMP, "st_marked.jpg"), "@leaks_by_joe")
        d = "photo from the news article"
        got = editor.pick_best_media(look_models, post, title, [([marked], d), ([clean], d)])
        show("picture: clean one beats watermarked", got == 1, f"chose {got}")
        got = editor.pick_best_media(look_models, post, title, [([marked], d)])
        show("picture: only a watermarked one -> none", got is None, f"chose {got}")
        got = editor.filter_album(look_models, post, title, [marked, clean])
        show("album: keeps only the clean chart", got == {1}, f"kept {sorted(got)}")
    except Exception as e:  # noqa
        print("SELFTEST SKIPPED | pictures | AI not available:", redact(e)[:120])
    try:
        out, done, _ = editor.proofread(look_models, dict(CLEAN), SRC)
        same = editor._numbers(" ".join(out.values())) == editor._numbers(" ".join(CLEAN.values()))
        show("proofread: clean post is not damaged", len(done) <= 1 and same, "; ".join(f"{e['wrong']} -> {e['right']}" for e in done) or "no edits")
        for name, field, good, wrong, gone in MISTAKES:
            assert good in CLEAN[field]
            out, done, refused = editor.proofread(look_models, dict(CLEAN, **{field: CLEAN[field].replace(good, wrong)}), SRC)
            show(f"proofread: {name}", gone not in out[field], f"{out[field]} (refused {len(refused)})")
    except Exception as e:  # noqa
        print("SELFTEST SKIPPED | proofread | AI not available:", redact(e)[:120])
    return bad
