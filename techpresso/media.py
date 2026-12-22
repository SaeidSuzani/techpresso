"""Turn a list of media candidates into ONE file Telegram will accept:
a video (preferred) or an image."""
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import time

from PIL import Image

from .util import X_STATUS, get, get_with_fallback, log, session, x_status

TMP = tempfile.mkdtemp(prefix="tp_")
DIRECT_EXT = re.compile(r"\.(mp4|webm|mov|m4v)(\?|$)", re.I)


def _probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format",
                          "-show_streams", path], capture_output=True, text=True, timeout=60)
    js = json.loads(out.stdout or "{}")
    v = next((s for s in js.get("streams", []) if s.get("codec_type") == "video"), None)
    a = next((s for s in js.get("streams", []) if s.get("codec_type") == "audio"), None)
    dur = float(js.get("format", {}).get("duration") or (v or {}).get("duration") or 0)
    return {"vcodec": v and v.get("codec_name"), "acodec": a and a.get("codec_name"),
            "width": int(v["width"]) if v else 0, "height": int(v["height"]) if v else 0,
            "duration": dur, "size": os.path.getsize(path)}


def _download_direct(url, max_bytes=400 * 1024 * 1024, referer=""):
    path = os.path.join(TMP, f"direct_{abs(hash(url))}.bin")
    headers = {}
    if referer:  # some players (e.g. Vimeo on openai.com) only hand out the file to their own page
        from urllib.parse import urlsplit
        u = urlsplit(referer)
        headers = {"Referer": referer, "Origin": f"{u.scheme}://{u.netloc}"}
    with session.get(url, stream=True, timeout=60, headers=headers) as r:
        r.raise_for_status()
        ctype = r.headers.get("content-type", "")
        if "text/html" in ctype:
            raise RuntimeError("not a video file")
        n = 0
        with open(path, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                n += len(chunk)
                if n > max_bytes:
                    raise RuntimeError("video too large to download")
                f.write(chunk)
    return path


def _download_ytdlp(url, max_seconds, referer=""):
    import yt_dlp
    outtmpl = os.path.join(TMP, "yt_%(id)s.%(ext)s")
    opts = {
        "http_headers": {"Referer": referer} if referer else {},
        "outtmpl": outtmpl, "quiet": True, "no_warnings": True, "noplaylist": True,
        "format": "bv*[height<=720][ext=mp4]+ba[ext=m4a]/b[height<=720][ext=mp4]/bv*[height<=720]+ba/b[height<=720]/b",
        "merge_output_format": "mp4", "socket_timeout": 30, "retries": 2,
        "match_filter": yt_dlp.utils.match_filter_func(f"duration <= {max_seconds}"),
    }
    cookies = os.environ.get("YTDLP_COOKIES", "").strip()
    if cookies:
        cpath = os.path.join(TMP, "cookies.txt")
        with open(cpath, "w") as f:
            f.write(cookies + "\n")
        opts["cookiefile"] = cpath
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        if info is None:
            raise RuntimeError("filtered out (too long?)")
        if info.get("_type") == "playlist":
            entries = [e for e in info.get("entries") or [] if e]
            if not entries:
                raise RuntimeError("no video in post")
            info = entries[0]
        path = ydl.prepare_filename(info)
        base = os.path.splitext(path)[0]
        for ext in (".mp4", ".mkv", ".webm", ".mov"):
            if os.path.exists(base + ext):
                return base + ext
        if os.path.exists(path):
            return path
    raise RuntimeError("yt-dlp produced no file")


def _make_telegram_friendly(src, max_mb):
    """H.264 + AAC mp4, under the size limit, at most 720p, plays inline in Telegram."""
    p = _probe(src)
    if not p["vcodec"]:
        raise RuntimeError("file has no video stream")
    limit = max_mb * 1024 * 1024
    out = os.path.join(TMP, os.path.basename(src).rsplit(".", 1)[0] + "_tg.mp4")
    ok_codecs = p["vcodec"] == "h264" and p["acodec"] in (None, "aac", "mp3")
    if ok_codecs and p["size"] <= limit and max(p["width"], p["height"]) <= 1920:
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", src, "-c", "copy", "-movflags", "+faststart", out],
                       check=True, timeout=300)
        return out
    dur = max(p["duration"], 1)
    for height in (720, 480):
        # bitrate that fits the size limit with ~8% headroom
        total_kbps = limit * 8 * 0.92 / dur / 1000
        v_kbps = int(max(250, min(4000, total_kbps - 128)))
        # limit the SHORT side (720p landscape = 1280x720, 720p portrait = 720x1280)
        scale = f"scale=-2:'min({height},ih)'" if p["width"] >= p["height"] else f"scale='min({height},iw)':-2"
        cmd = ["ffmpeg", "-y", "-v", "error", "-i", src, "-vf", scale + ",format=yuv420p",
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
               "-maxrate", f"{v_kbps}k", "-bufsize", f"{v_kbps*2}k",
               "-c:a", "aac", "-b:a", "128k", "-ac", "2", "-movflags", "+faststart", out]
        subprocess.run(cmd, check=True, timeout=900)
        if os.path.getsize(out) <= limit:
            return out
    raise RuntimeError("could not compress under the size limit")


def _thumb(video):
    out = video.rsplit(".", 1)[0] + "_thumb.jpg"
    try:
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", "1", "-i", video, "-frames:v", "1",
                        "-vf", "scale='min(320,iw)':-2", "-q:v", "4", out], check=True, timeout=60)
        return out if os.path.getsize(out) < 200_000 else None
    except Exception:
        return None


def preview_frames(m, n=3):
    """Small JPEGs of what will be posted: 3 frames across a video, or the photo itself."""
    outs = []
    base = m["path"].rsplit(".", 1)[0]
    if m["kind"] == "video":
        dur = float(m.get("duration") or 0) or 3.0
        for i, f in enumerate((0.15, 0.5, 0.85)[:n]):
            out = f"{base}_check{i}.jpg"
            try:
                subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{dur * f:.2f}", "-i", m["path"],
                                "-frames:v", "1", "-vf", "scale='min(512,iw)':-2", "-q:v", "5", out],
                               check=True, timeout=60)
                outs.append(out)
            except Exception:  # noqa
                pass
    else:
        out = f"{base}_check.jpg"
        im = Image.open(m["path"]).convert("RGB")
        im.thumbnail((768, 768))
        im.save(out, "JPEG", quality=80)
        outs.append(out)
    return outs


def get_video(cand, max_seconds, max_mb):
    url = cand["url"]
    if X_STATUS.match(url):  # a post on X: take its video file directly (more reliable than yt-dlp)
        tw = x_status(url) or {}
        vids = [v for v in ((tw.get("media") or {}).get("videos") or []) if v.get("url")]
        if not vids:
            raise RuntimeError("post on X has no video")
        url = vids[0]["url"]
        cand = dict(cand, origin="raw")
    is_direct = DIRECT_EXT.search(url) and cand["origin"] in ("video-tag", "meta", "raw")
    ref = cand.get("referer", "")
    if is_direct:
        try:
            raw = _download_direct(url)
        except Exception as e:  # noqa
            if not ref or "403" not in str(e):
                raise
            try:  # protected file: ask again "from" the page it is embedded in
                raw = _download_direct(url, referer=ref)
            except Exception:  # noqa
                vm = re.search(r"vimeo\.com/(?:progressive_redirect/playback|video)/(\d+)", url)
                if not vm:
                    raise
                raw = _download_ytdlp(f"https://player.vimeo.com/video/{vm.group(1)}", max_seconds, ref)
    else:
        raw = _download_ytdlp(url, max_seconds, ref)
    p = _probe(raw)
    if p["duration"] and p["duration"] > max_seconds:
        raise RuntimeError(f"too long ({int(p['duration'])}s)")
    if p["duration"] and p["duration"] < 2:
        raise RuntimeError("too short (probably a GIF-like loop or a broken file)")
    final = _make_telegram_friendly(raw, max_mb)
    fp = _probe(final)
    return {"kind": "video", "path": final, "width": fp["width"], "height": fp["height"],
            "duration": int(fp["duration"]), "thumb": _thumb(final), "source_url": url}


def get_image(cand):
    r, _ = get_with_fallback(cand["url"], timeout=25)
    im = Image.open(io.BytesIO(r.content))
    im.seek(0)
    w, h = im.size
    if w < 480 or h < 250:
        raise RuntimeError(f"image too small {w}x{h}")
    if w / h > 4 or h / w > 3:
        raise RuntimeError("image shape not suitable")
    im = im.convert("RGB")
    if max(w, h) > 2560:
        im.thumbnail((2560, 2560))
    path = os.path.join(TMP, f"img_{abs(hash(cand['url']))}.jpg")
    im.save(path, "JPEG", quality=95)
    return {"kind": "photo", "path": path, "width": im.size[0], "height": im.size[1], "source_url": cand["url"]}


def _fingerprint(path):
    """Tiny picture print: the same chart saved twice (other size/format) gets the same print."""
    im = Image.open(path).convert("RGB")
    g = im.convert("L").resize((16, 16))
    px = list(g.getdata())
    avg = sum(px) / len(px)
    shape = sum(1 << i for i, v in enumerate(px) if v > avg)
    colors = list(im.resize((8, 8)).getdata())
    return shape, colors


def _same(a, b):
    """Same picture only if both the shape AND the colours match (two different charts made from
    one template have a similar shape, but their bars/lines/colours differ)."""
    (sa, ca), (sb, cb) = a, b
    if bin(sa ^ sb).count("1") > 10:
        return False
    diff = sum(abs(x - y) for p, q in zip(ca, cb) for x, y in zip(p, q)) / (len(ca) * 3)
    return diff < 12


def get_album(candidates, indices, main=None, max_items=5):
    """Charts / benchmark tables the editor picked, downloaded at full quality, no repeats."""
    out, prints = [], []
    if main and main.get("kind") == "photo":
        try:
            prints.append(_fingerprint(main["path"]))
        except Exception:  # noqa
            pass
    for i in indices:
        if len(out) >= max_items:
            break
        if not isinstance(i, int) or not 0 <= i < len(candidates):
            continue
        c = candidates[i]
        if c["type"] != "image" or (main and c["url"] == main.get("source_url")):
            continue
        try:
            m = get_image(c)
            fp = _fingerprint(m["path"])
            if any(_same(fp, p) for p in prints):
                log.info("album: same picture as one already chosen, skipped: %s", c["url"][:100])
                continue
            prints.append(fp)
            out.append(m)
        except Exception as e:  # noqa
            log.info("album picture skipped (%s): %s", str(e)[:80], c["url"][:100])
    log.info("album: %d chart/table pictures", len(out))
    return out


def _plan(candidates, order):
    ordered = [candidates[i] for i in order if isinstance(i, int) and 0 <= i < len(candidates)]
    rest = [c for c in candidates if c not in ordered]
    vids = [c for c in ordered if c["type"].startswith("video")]
    vids += [c for c in rest if c["type"].startswith("video") and (c.get("page") == "official" or c.get("trusted"))]
    return vids + [c for c in ordered if c["type"] == "image"] + [c for c in rest if c["type"] == "image"]


def prepare_candidates(candidates, order, max_seconds, max_mb, skip=(), limit=3, max_videos=2,
                       max_video_tries=4, budget_s=240):
    """Download the best few candidates (videos first, then pictures) so they can be compared.
    Returns [(media, candidate), ...]. Bounded in number and time, never raises."""
    ready, video_ok, video_tries, t0 = [], 0, 0, time.time()
    for c in _plan(candidates, order):
        if len(ready) >= limit or time.time() - t0 > budget_s:
            break
        if c["url"] in skip:
            continue
        try:
            if c["type"].startswith("video"):
                if video_ok >= max_videos or video_tries >= max_video_tries:
                    continue
                video_tries += 1
                m = get_video(c, max_seconds, max_mb)
                video_ok += 1
            else:
                m = get_image(c)
            ready.append((m, c))
        except Exception as e:  # noqa
            log.info("media skipped (%s): %s", str(e)[:120], c["url"][:120])
    return ready


def pick_one(candidates, order, max_seconds, max_mb, accept=None):
    """Try the editor's preferred order first, then the remaining images."""
    ordered = [candidates[i] for i in order if 0 <= i < len(candidates)]
    rest = [c for c in candidates if c not in ordered]
    # videos the editor did not choose are usually unrelated (sidebar, ads) - except on the official
    # announcement page itself, where every clip is about the news: try those before falling back to images
    # a good official video presents the news best, so every chosen/official video comes before any photo
    vids = [c for c in ordered if c["type"].startswith("video")]
    vids += [c for c in rest if c["type"].startswith("video") and c.get("page") == "official"]
    plan = vids + [c for c in ordered if c["type"] == "image"] + [c for c in rest if c["type"] == "image"]
    tried_videos = 0
    for c in plan:
        try:
            if c["type"].startswith("video"):
                if tried_videos >= 4:
                    continue
                tried_videos += 1
                m = get_video(c, max_seconds, max_mb)
            else:
                m = get_image(c)
            if accept is not None and not accept(m, c):
                log.info("media rejected (does not show this news): %s", c["url"][:120])
                continue
            log.info("media chosen: %s %s", m["kind"], c["url"][:120])
            return m
        except Exception as e:  # noqa
            log.info("media skipped (%s): %s", str(e)[:120], c["url"][:120])
    return None


def cleanup():
    shutil.rmtree(TMP, ignore_errors=True)
