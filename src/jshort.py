"""The picture side of AYA's Shorts (cloud): numbered frame sheets for Claude, quiet cut points, the renderer.

Same look as the laptop tool that made the first 15 of them (19-26 Dec 2026): 1080x1920, her sound and her own
small subtitles stay, we add only a two-line Japanese hook at the top for the first 3.5 seconds, 1.08x speed."""
import array
import math
import os
import re
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
FONTS = [os.environ.get("JP_FONT", ""), ROOT / "fonts" / "NotoSansJP.ttf",
         "/usr/share/fonts/opentype/noto/NotoSansCJK-Black.ttc", "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
         r"C:\Users\Zahid\.gologin\browser\fonts\noto_sans_cjk_sc_black.otf"]
SPEED = 1.08
HOOK_SECS = 3.5


class Stop(Exception):
    """this plan cannot be made as asked; the text says why"""


def _run(cmd, **k):
    r = subprocess.run(cmd, capture_output=True, **k)
    if r.returncode:
        raise RuntimeError(f"{cmd[0]} failed: {(r.stderr or b'').decode('utf-8', 'replace')[-400:]}")
    return r


def seconds(path) -> float:
    return float(_run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)]).stdout)


def font(size):
    for p in FONTS:
        if str(p) and Path(p).is_file():
            f = ImageFont.truetype(str(p), size)
            try:
                f.set_variation_by_axes([900])          # the variable font: its heaviest weight
            except OSError:
                pass
            return f
    raise RuntimeError("no Japanese font found")


# ---------------------------------------------------------------- frames for Claude
def frames(src, step, a, b, width, folder):
    """[(second, jpg)]: the first picture at or after a, a+step, a+2*step ... (not ffmpeg's fps filter, which is up
    to half a step late)"""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("f*.jpg"):
        old.unlink()
    _run(["ffmpeg", "-v", "error", "-y", "-ss", f"{a:.3f}", "-to", f"{b:.3f}", "-i", str(src), "-an", "-vf",
          f"select='gte(t,selected_n*{step})',scale={width}:-2", "-fps_mode", "vfr", "-q:v", "3", str(folder / "f%04d.jpg")])
    return [(round(a + i * step, 2), p) for i, p in enumerate(sorted(folder.glob("f*.jpg")))]


def sheet(fr, cols, out, gaps=()):
    """one picture with all frames; the yellow number on each = its second in the video. gaps: start a new row before
    these indexes"""
    ims = [Image.open(p).convert("RGB") for _, p in fr]
    w, h = ims[0].size
    rows, row = [[]], 0
    for i, _ in enumerate(fr):
        if len(rows[-1]) == cols or (i in gaps and rows[-1]):
            rows.append([])
        rows[-1].append(i)
    g = Image.new("RGB", (cols * (w + 4), len(rows) * (h + 4)), "white")
    d = ImageDraw.Draw(g)
    f = font(max(20, w // 7))
    for r, line in enumerate(rows):
        for c, i in enumerate(line):
            x, y = c * (w + 4) + 2, r * (h + 4) + 2
            g.paste(ims[i], (x, y))
            t = fr[i][0]
            s = f"{t:.0f}" if abs(t - round(t)) < 0.01 and not gaps else f"{t:.1f}"
            tw = d.textlength(s, font=f)
            d.rectangle((x, y, x + tw + 10, y + f.size + 10), fill="black")
            d.text((x + 5, y + 1), s, font=f, fill=(255, 225, 0))
    g.save(out, quality=86)
    return Path(out)


def overview(src, folder, step=None, width=236, cols=6, per=18):
    """the whole video as sheets of 18 numbered frames"""
    dur = seconds(src)
    step = step or (3 if dur <= 480 else 4 if dur <= 720 else 5)
    fr = frames(src, step, 0, dur, width, Path(folder) / "all")
    return [sheet(fr[i:i + per], cols, Path(folder) / f"all_{i // per:02d}.jpg") for i in range(0, len(fr), per)], step


def edges(src, cuts, folder, reach=3.0, step=0.5, width=116):
    """for every cut two rows of frames, 0.5 s apart: around its start and around its end"""
    dur, fr, gaps = seconds(src), [], []
    for k, (a, b) in enumerate(cuts):
        for n, t in (("a", a), ("b", b)):
            gaps.append(len(fr))
            fr += frames(src, step, max(0, t - reach), min(dur - 0.05, t + reach + 0.05), width, Path(folder) / f"edge_{k}{n}")
    return sheet(fr, int(2 * reach / step) + 1, Path(folder) / "edges.jpg", gaps)


# ---------------------------------------------------------------- cut points
def _pcm(src, a, b, rate=8000):
    r = _run(["ffmpeg", "-v", "error", "-ss", f"{max(0, a):.3f}", "-to", f"{b:.3f}", "-i", str(src), "-vn", "-ac", "1",
              "-ar", str(rate), "-f", "s16le", "-"])
    x = array.array("h")
    x.frombytes(r.stdout[:len(r.stdout) // 2 * 2])
    return x


def quiet(src, t, lo, hi, rate=8000):
    """the quietest moment between lo and hi, as near to t as possible: a cut there never chops a word"""
    lo = max(0.0, lo)
    x = _pcm(src, lo, hi, rate)
    n, hop, best = int(0.12 * rate), int(0.03 * rate), None
    for i in range(0, max(0, len(x) - n), hop):
        rms = math.sqrt(sum(v * v for v in x[i:i + n]) / n) + 1
        at = lo + (i + n / 2) / rate
        score = 20 * math.log10(rms) + 9 * abs(at - t)            # one second away costs 9 dB
        if best is None or score < best[0]:
            best = (score, at)
    return round(best[1], 2) if best else round(t, 2)


def settle(src, cuts):
    """move every edge at most 0.35 s to a quiet moment and keep the cuts in order"""
    dur, out = seconds(src), []
    for a, b in cuts:
        a2 = 0.0 if a < 0.1 else quiet(src, a, a - 0.35, a + 0.35)
        b2 = min(dur - 0.05, quiet(src, b, b - 0.35, b + 0.35))
        if out and a2 < out[-1][1]:
            a2 = out[-1][1]
        out.append([round(a2, 2), round(b2, 2)])
    return out


def length(cuts, speed=SPEED):
    return sum(b - a for a, b in cuts) / speed


# ---------------------------------------------------------------- the Short
def hook_png(lines, y, out, wide=930):
    im = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    top = y
    for text, size, color, stroke in ((lines[0], 74, "white", 9), (lines[1], 58, (255, 92, 168), 8)):
        f = font(size)
        while d.textlength(text, font=f) + 2 * stroke > wide and size > 44:
            size -= 2
            f = font(size)
        w = d.textlength(text, font=f)
        if w + 2 * stroke > wide:
            raise Stop(f"hook line too long: {text}")
        d.text(((1080 - w) / 2, top), text, font=f, fill=color, stroke_width=stroke, stroke_fill="black")
        top += 100
    bb = im.getbbox()
    im.crop(bb).save(out)
    return bb


def loudness(path):
    r = _run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-vn", "-af", "ebur128", "-f", "null", "-"])
    m = re.findall(r"I:\s+(-?[\d.]+) LUFS", r.stderr.decode("utf-8", "replace"))
    return float(m[-1]) if m else None


def lift(path, want=-15.0):
    """her kitchen sound is often recorded low; bring the whole track to a normal phone level (one gain for all of it)"""
    now = loudness(path)
    if now is None or now < -50 or abs(want - now) < 1:
        return
    tmp = Path(path).with_suffix(".lift.mp4")
    _run(["ffmpeg", "-v", "error", "-y", "-i", str(path), "-map", "0", "-c:v", "copy", "-af",
          f"volume={max(-6.0, min(8.0, want - now)):.1f}dB,alimiter=limit=0.84:level=false", "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
          "-movflags", "+faststart", str(tmp)])
    tmp.replace(path)


def render(src, out, cuts, hook, hook_y=300, speed=SPEED, crf=18, preset="medium"):
    """-> {"out", "seconds", "cuts"}"""
    dur, out = seconds(src), Path(out)
    for i, (a, b) in enumerate(cuts):
        if not 0 <= a < b <= dur + 0.05:
            raise Stop(f"cut [{a},{b}] is outside the video (0-{dur:.1f})")
        if b - a < 1.5:
            raise Stop(f"cut [{a},{b}] is shorter than 1.5 s")
        if i and a < cuts[i - 1][1]:
            raise Stop(f"cuts overlap or are not in time order at [{a},{b}]")
    total = length(cuts, speed)
    if not 14 <= total <= 58:
        raise Stop(f"the Short would be {total:.0f} s long (14-58 s allowed)")
    png = out.with_suffix(".hook.png")
    bb = hook_png(hook, hook_y, png)
    parts = [f"[0:v]trim={a}:{b},setpts=PTS-STARTPTS[v{k}];[0:a]atrim={a}:{b},asetpts=PTS-STARTPTS,"
             f"afade=t=in:d=0.04,afade=t=out:st={max(0, b - a - 0.05):.3f}:d=0.05[a{k}]" for k, (a, b) in enumerate(cuts)]
    fc = (";".join(parts) + ";" + "".join(f"[v{k}][a{k}]" for k in range(len(cuts))) + f"concat=n={len(cuts)}:v=1:a=1[cv][ca];"
          f"[cv]setpts=PTS/{speed},scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
          f"eq=contrast=1.03:saturation=1.05,fps=30[base];[ca]atempo={speed}[snd];"
          f"[base][1:v]overlay={bb[0]}:{bb[1]}:enable='between(t,0,{HOOK_SECS})'[pic]")
    _run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-i", str(png), "-filter_complex", fc, "-map", "[pic]", "-map", "[snd]",
          "-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
          "-ar", "48000", "-movflags", "+faststart", str(out)])
    png.unlink(missing_ok=True)
    lift(out)
    got = seconds(out)
    if abs(got - total) > 0.5:
        raise RuntimeError(f"rendered {got:.1f} s instead of {total:.1f} s")
    return {"out": str(out), "seconds": round(got, 2), "cuts": cuts}


def proof(out, folder):
    """two sheets of the finished Short: 12 frames through all of it, and its first 4 seconds at 2 a second"""
    dur, folder = seconds(out), Path(folder)
    a = sheet(frames(out, max(0.5, (dur - 0.3) / 11), 0, dur, 236, folder / "whole"), 6, folder / "proof_whole.jpg", gaps=(99,))
    b = sheet(frames(out, 0.5, 0, 4.0, 236, folder / "first"), 4, folder / "proof_first.jpg", gaps=(99,))
    return a, b
