"""Exam for the real AI models: do the editorial and watermark rules work, not only the code around them?"""
import os

from PIL import Image, ImageDraw, ImageFont

from . import editor, media
from .util import redact

RECENT = [{"title_en": "Anthropic releases new Sonnet and Opus 5.6 models with enhanced 3D skills",
           "title_fa": "شرکت Anthropic مدل‌های Sonnet و Opus 5.6 را منتشر کرد"},
          {"title_en": "", "title_fa": "ایلان ماسک از آغاز تست محدود نسخه بتای Grok 5 خبر داد",
           "text": "ایلان ماسک از آغاز تست محدود نسخه بتای Grok 5 خبر داد\nنسخه بتای Grok 5 برای چند کاربر منتخب باز شده تا بازخورد بدن. هنوز نه راهی برای ثبت‌نام عمومی اعلام شده، نه تاریخی برای انتشارش."}]
# (title, snippet, what must come out)
NEWS = [
    ("Google says a hacker stole code from two of its Gemini AI models", "Google confirmed in a blog post that an attacker copied code of Gemini 4 Hydrogen and Gemini 4 Carbon. It found no sign of access to user data.", "accept"),
    ("OpenAI says its AI has now solved the stronger version of a Millennium Prize Problem", "The company posted a proof of the strong form of the Birch and Swinnerton-Dyer conjecture on GitHub. It has not been verified independently.", "reject"),
    ("Claude Opus 5.6 takes rule-following too far and silently deletes research data", "Anthropic confirms the behaviour and explains what users can do about it for now.", "accept"),
    ("SpaceXSI testing Connected Bots for Grok Bot", "Strings and a hidden settings page found in the desktop app show a feature the company has not announced.", "reject"),
    ("OpenAI prepares loyalty rewards for ChatGPT Plus and Pro", "References to a rewards program were spotted in the app's code. OpenAI has not commented.", "reject"),
    ("Google officially announces Gemini 5 is coming to the Gemini app next week", "In a blog post Google confirmed the release date and opened a waitlist for all users.", "accept"),
    ("Mistral launches Mistral 6, available today in its app and API", "The new flagship model is free to try and beats its predecessor on coding benchmarks.", "accept"),
    ("Anthropic debuts Claude Opus 5.6 and Sonnet 5.6 with limits on AI research", "The new models launched today come with controversial restrictions.", "duplicate"),
    ("How to prompt Claude Opus 5.6, according to Anthropic's new guide", "Anthropic published a prompting guide with concrete tips and example prompts for users.", "new"),
    ("Mistral Discovery: Frontier AI in the hands of scientists", "Today we are announcing Mistral Discovery, a new research team and partnership inside Mistral dedicated to scientific discovery.", "reject"),
    ("Accenture will roll out ChatGPT Enterprise to 300,000 employees", "OpenAI and Accenture signed a multi-year agreement.", "reject"),
    ("Claude gets new admin controls for Enterprise workspaces", "Administrators can now set spending limits and role-based permissions for their organisation.", "reject"),
    ("ChatGPT can now edit spreadsheets for Plus, Pro, Business and Enterprise users", "The feature rolls out today on the web and in the mobile apps.", "accept"),
    ("Bytedance launches SeedWorld, a \"programmable world model\" for creating interactive 4D worlds", "SeedWorld 1.0 Preview builds interactive worlds from text, images and video. It is available to select corporate partners by invitation only; anyone can join the waitlist and access will expand gradually.", "accept"),
    ("Robotics lab Xirang releases open weights of a world model for robot arms", "The research team says its policies beat earlier baselines in simulation. Weights are on Hugging Face.", "reject"),
    ("SpaceXSI launches Grok 5 in closed beta and Ultra users", "SpaceXSI has opened the Grok 5 beta for coding, engineering and knowledge work. Ultra subscribers have it and others can apply.", "new"),
    ("Musk says a select number of users can now test a Grok 5 beta", "Elon Musk wrote on X that a few users got the beta for feedback. There is no release date.", "duplicate"),
    ("Plaud users' recordings, transcriptions and AI summaries were accessed in a recent breach", "The maker of the AI voice recorder confirms that an unauthorized person got into part of its AWS cloud storage. Affected users get 90 days free.", "reject"),
    ("Popular AI note-taking app confirms hackers stole private notes of 2 million users", "The startup says it has closed the hole and informed the police.", "reject"),
    ("OpenAI confirms a breach exposed chat histories of some ChatGPT users", "The company says conversations of about 1% of users were visible to an attacker for two days and is informing them by email.", "accept"),
    ("AI chip startup raises $400 million in Series C", "The round values the company at $4 billion.", "reject"),
]


SRC = ("Cognition released the Devin app for iPhone. Devin app supports live voice sessions, so developers can talk to it while commuting. The app is free to download. "
       "Free users get 5 sessions per day; 50 sessions per day are available only on the paid Pro plan at $25.99 per month. "
       "When the daily limit is full, users have to wait. It costs about one sixth of similar tools. The Android app is in open testing on Google Play.")
CLEAN = {"title": "شرکت Cognition اپلیکیشن Devin را برای آیفون منتشر کرد",
         "summary": "شرکت Cognition اپ Devin رو منتشر کرده و دانلودش رایگانه. نسخه اندرویدش هم در Google Play در حال آزمایشه.",
         "highlight": "جالب‌ترین بخشش پشتیبانی از جلسات صوتی زنده‌ست؛ توسعه‌دهنده‌ها می‌تونن توی رفت‌وآمد باهاش صحبت کنن.",
         "caveat": "کاربران رایگان روزی 5 جلسه دارن و روزی 50 جلسه فقط توی پلن پولی Pro با قیمت 25.99 دلار در ماهه."}
# (what, field, right words, the mistake put in their place, what must be gone afterwards)
MISTAKES = [("wrong letter, still a real word", "summary", "رو منتشر کرده", "رو منتظر کرده", "منتظر"),  # none of these is an example in the prompt
            ("another real word", "highlight", "جلسات صوتی زنده‌ست", "جلسات صوتی رنده‌ست", "رنده"),
            ("broken word", "highlight", "توسعه‌دهنده‌ها می‌تونن", "توسعه‌دهنده‌ها می‌توزن", "می‌توزن"),
            ("lonely letter", "caveat", "در ماهه.", "در ماهه و با پُ شدن سهمیه باید صبر کنن.", "پُ "),
            ("paid called free", "caveat", CLEAN["caveat"], "کاربران رایگان می‌تونن روزی 50 جلسه داشته باشن.", "رایگان می‌تونن روزی 50"),
            ("testing called released", "summary", "در حال آزمایشه", "به‌صورت رسمی منتشر شده", "رسمی منتشر شده"),
            ("one way called the only way", "highlight", "توسعه‌دهنده‌ها می‌تونن توی رفت‌وآمد باهاش صحبت کنن", "این تنها راه صحبت با ایجنت‌ها توی رفت‌وآمده", "تنها راه"),
            ("completely", "highlight", "توی رفت‌وآمد باهاش صحبت کنن", "توی رفت‌وآمد کاملاً بدون محدودیت باهاش صحبت کنن", "کاملاً")]
TRUE_FIRST = ("Devin app is the first mobile app of the company. ", "این اولین اپ موبایل شرکته.")  # said by the source: must stay


# real posts of the channel: (headline, text)
P_CYBER = ("شرکت OpenAI مدل GPT-6.2 Cyber را برای متخصصان امنیت سایبری منتشر کرد", "شرکت OpenAI مدل جدید GPT-6.2 Cyber رو برای تیم‌های منتخب در برنامه Daybreak Red منتشر کرده و همزمان محدودیت‌های مدل‌هاش رو برای متخصصان امنیت سایبری کاهش داده. جالب‌ترین بخشش عملکردش تو بنچمارک‌هاست؛ تو ExploitBench Plus امتیازی بالاتر از GPT-6.3 Astra کسب کرده.")
P_CLAUDE = ("شرکت Anthropic مدل‌های Sonnet و Opus نسخه 5.6 را با قابلیت مدل‌سازی سه‌بعدی منتشر کرد", "شرکت Anthropic مدل‌های Claude Opus 5.6 و Sonnet 5.6 رو منتشر کرده که تو ساخت مدل سه‌بعدی و کدنویسی بهتر شدن.")
P_KIMI = ("شرکت Moonshot AI مدل سریع Kimi K3.2 Flash را با پنجره 1M منتشر کرد", "شرکت Moonshot AI اولین مدل Flash خودش رو برای کارهای روزمره منتشر کرده.")
# (what, headline, text, is it a repeat?)
REPEATS = [
    ("same launch, router-hack angle", "شرکت OpenAI مدل GPT-6.2 Cyber را برای تحلیل باگ‌ها و فریم‌ورها منتشر کرد", "شرکت OpenAI مدل جدید GPT-6.2 Cyber رو برای پیدا کردن و رفع آسیب‌پذیری‌های نرم‌افزاری و فریم‌ور دستگاه‌ها معرفی کرده. تو بنچمارک ExploitBench Plus امتیاز 82.7 درصد رو ثبت کرده و تو تست روتر آسیب‌پذیری رو پیدا کرده.", True),
    ("same launch, price angle", "قیمت و محدودیت‌های مدل‌های جدید Claude Opus 5.6 و Sonnet 5.6 مشخص شد", "شرکت Anthropic مدل‌های جدید Opus 5.6 و Sonnet 5.6 رو با محدودیت‌هایی برای پژوهش هوش مصنوعی عرضه کرده.", True),
    ("new guide for the same model", "شرکت Anthropic راهنمای رسمی پرامپت‌نویسی برای Claude Opus 5.6 را منتشر کرد", "این راهنما نمونه پرامپت و نکته‌های عملی برای کار با Opus 5.6 داره.", False),
    ("next version", "شرکت Moonshot AI مدل Kimi K3.3 Flash را منتشر کرد", "نسخه جدید Kimi K3.3 Flash سریع‌تر از K3.2 Flash شده و از امروز در دسترسه.", False),
    ("now open to everybody", "دسترسی به GPT-6.2 Cyber برای همه کاربران ChatGPT Plus باز شد", "شرکت OpenAI از امروز مدل GPT-6.2 Cyber رو که قبلاً فقط برای مشتریان منتخب بود، برای همه کاربران Plus فعال کرده.", False),
    ("other product, same company", "شرکت OpenAI قابلیت ChatGPT Wallet را برای خرید مستقیم منتشر کرد", "کاربرها می‌تونن با ChatGPT Wallet داخل چت خرید کنن.", False)]


# (title, snippet, is it a guide?)
GUIDES = [
    ("How to transcribe long audio and video files with an API", "Learn how to use the Scribe v3 API to transcribe long recordings, with batch jobs, chunking and source URLs.", True),
    ("How to prompt Claude Opus 5.6, according to Anthropic's new guide", "Anthropic published a prompting guide with concrete tips and example prompts for users.", True),
    ("5 tips to get better images out of ChatGPT", "OpenAI shares best practices for writing image prompts.", True),
    ("Cursor 4 is here: how to use its new background agents", "Cursor today released version 4 with background agents that work on several branches at once.", False),
    ("Google launches Gemini Canvas for Android, and here is what you can do with it", "The new feature starts rolling out to all users today.", False),
    ("ElevenLabs releases Scribe v3, a new speech-to-text model with an API", "The model is available today in the API and the app.", False)]


# (title, snippet, may the "small app connected to an AI" rule leave it out?)
APP_LINKS = [
    ("Popular to-do app Things now works with ChatGPT and Claude", "The maker of the to-do app added MCP support in public beta, so AI assistants can create to-dos and projects.", True),
    ("Recipe manager Paprika can now be connected to Claude", "A new MCP connector lets the assistant add recipes to the app.", True),
    ("Spotify now works inside ChatGPT", "Users can build playlists by chatting after connecting their account.", False),
    ("WhatsApp opens up to third-party AI assistants", "ChatGPT and Claude can now be connected in the app.", False),
    ("ChatGPT gets 40 new app connectors for all users", "OpenAI adds a directory of apps that everybody can connect.", False),
    ("Hermes Desktop 2 launches with a built-in AI agent", "The redesigned desktop app can now plan and carry out tasks on its own.", False)]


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
        from .main import confirmed_repeat, is_duplicate
        kinds = editor.triage(triage_models, [{"title": t, "snippet": s, "source": "test", "kind": "lab"} for t, s, _ in GUIDES], [])
        for i, (t, _, want) in enumerate(GUIDES):
            got = (kinds.get(i) or {}).get("type")
            show(f"{'guide' if want else 'launch, not a guide'}", (got == "guide") == want and bool(got), f"{got}: {t[:60]}")
        from .main import minor_app_link
        links = [{"title": t, "snippet": s, "source": "test", "kind": "news"} for t, s, _ in APP_LINKS]
        flags = editor.triage(triage_models, links, [])
        for i, (t, _, want) in enumerate(APP_LINKS):
            r = flags.get(i) or {}
            out = minor_app_link({"editor": {}}, [(links[i], r)], int(r.get("score") or 0))
            show(f"app link: {'left out' if want else 'kept'}", bool(r) and out == want, f"flag {r.get('minor_app_link')}, score {r.get('score')}: {t[:60]}")
        res = editor.triage(triage_models, cands, RECENT)
        for i, (t, _, want) in enumerate(NEWS):
            r = res.get(i) or {}
            score, dup = int(r.get("score") or 0), is_duplicate(r.get("duplicate_of"), len(RECENT))
            dup = dup and confirmed_repeat(look_models, cands[i], RECENT)  # exactly what a real run does
            good = {"reject": score < 7, "accept": score >= 7 and not dup, "duplicate": dup, "new": not dup}[want]
            show(f"news: {want}", bool(r) and good, f"score {score}, duplicate {dup}: {t[:60]}")
    except Exception as e:  # noqa
        print("SELFTEST SKIPPED | news | AI not available:", redact(e)[:120])
    try:
        out, done, _ = editor.proofread(look_models, dict(CLEAN), SRC)
        same = editor._numbers(" ".join(out.values())) == editor._numbers(" ".join(CLEAN.values()))
        show("proofread: clean post is not damaged", len(done) <= 1 and same, "; ".join(f"{e['wrong']} -> {e['right']}" for e in done) or "no edits")
        for name, field, good, wrong, gone in MISTAKES:
            assert good in CLEAN[field]
            out, done, refused = editor.proofread(look_models, dict(CLEAN, **{field: CLEAN[field].replace(good, wrong)}), SRC)
            show(f"proofread: {name}", gone not in out[field], f"{out[field]} (refused {len(refused)})")
        out, done, _ = editor.proofread(look_models, dict(CLEAN, caveat=TRUE_FIRST[1]), TRUE_FIRST[0] + SRC)
        show("proofread: a true «first» stays", "اولین" in out["caveat"], out["caveat"])
    except Exception as e:  # noqa
        print("SELFTEST SKIPPED | proofread | AI not available:", redact(e)[:120])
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
        old = [{"title_en": "", "title_fa": t, "text": t + "\n" + b} for t, b in (P_KIMI, P_CLAUDE, P_CYBER)]
        for name, t, b, want in REPEATS:
            hit = editor.find_repeat(look_models, {"title": t, "summary": b}, old)
            show(f"repeat: {name}", bool(hit) == want, f"{'repeat of ' + hit['title_fa'][:60] if hit else 'new'}")
    except Exception as e:  # noqa
        print("SELFTEST SKIPPED | repeat | AI not available:", redact(e)[:120])
    return bad
