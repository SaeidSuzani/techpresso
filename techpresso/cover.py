"""Tech Presso cover image: used when a story has no clean (non-watermarked) photo or video.
Brand green background, the cup logo, the product name and a Persian status label."""
import base64
import io
import os

from PIL import Image, ImageDraw, ImageFont

GREEN = (51, 222, 108)
DARK = (10, 34, 20)
WHITE = (255, 255, 255)
W, H = 1280, 720
FONT_DIR = os.environ.get("TECHPRESSO_FONTS", "fonts")
HANDLE = "@Techpressoo"

LABELS = {  # writer's "status" -> Persian pill text
    "testing": "در حال آزمایش",
    "new": "تازه",
    "update": "آپدیت",
    "research": "پژوهش",
    "privacy": "حریم خصوصی",
}

from .logo_data import LOGO_PNG_B64  # noqa: E402  (alpha mask of the cup)


def _font(size, weight="Black"):
    return ImageFont.truetype(os.path.join(FONT_DIR, f"Vazirmatn-{weight}.ttf"), size,
                              layout_engine=ImageFont.Layout.BASIC)


def _fa(text):
    """Shape + reorder Persian so Pillow's basic layout draws it correctly (no system libraries needed)."""
    import arabic_reshaper
    from bidi.algorithm import get_display
    return get_display(arabic_reshaper.reshape(text))


def _fit(draw, text, max_w, start, weight="Black", min_size=48):
    size = start
    while size > min_size:
        f = _font(size, weight)
        if draw.textlength(text, font=f) <= max_w:
            return f
        size -= 4
    return _font(min_size, weight)


def make_cover(title, status="new", out_path="cover.jpg"):
    title = (title or "AI").strip()[:40]
    im = Image.new("RGB", (W, H), GREEN)
    d = ImageDraw.Draw(im)

    # soft depth: two large darker circles in the corners
    shade = (45, 205, 98)
    d.ellipse([-260, H - 330, 420, H + 350], fill=shade)
    d.ellipse([W - 360, -380, W + 300, 260], fill=shade)

    # logo, top centre
    mask = Image.open(io.BytesIO(base64.b64decode(LOGO_PNG_B64))).convert("L")
    lw = 170
    mask = mask.resize((lw, int(mask.height * lw / mask.width)), Image.LANCZOS)
    im.paste(WHITE, ((W - lw) // 2, 70, (W - lw) // 2 + lw, 70 + mask.height), mask)

    # product / company name, big and centred
    f = _fit(d, title, W - 160, 120)
    tw = d.textlength(title, font=f)
    ty = 300
    d.text(((W - tw) / 2, ty), title, font=f, fill=WHITE)

    # Persian status pill
    label = _fa(LABELS.get(status, LABELS["new"]))
    pf = _font(40, "ExtraBold")
    lw2 = d.textlength(label, font=pf)
    px, py, ph = (W - lw2) / 2 - 36, ty + f.size + 60, 74
    d.rounded_rectangle([px, py, px + lw2 + 72, py + ph], radius=ph // 2, fill=DARK)
    d.text((px + 36, py + 8), label, font=pf, fill=GREEN)

    # handle, bottom centre
    hf = _font(30, "ExtraBold")
    hw = d.textlength(HANDLE, font=hf)
    d.text(((W - hw) / 2, H - 70), HANDLE, font=hf, fill=DARK)

    im.save(out_path, "JPEG", quality=92)
    return {"kind": "photo", "path": out_path, "width": W, "height": H, "source_url": "cover"}
