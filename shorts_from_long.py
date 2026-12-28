"""AYA's 2 daily Shorts, cut from her OWN long vlogs on the channel - in the cloud (owner 28 Dec 2026: "Han cloud se
krdo iski shorts"). Until 26 Dec they were made on the laptop and uploaded through a browser profile that is signed
out now. The only thing lost is Studio's "Related video" link, which no API can set.

  python shorts_from_long.py --slot 1 [--dry-run] [--src <tiktok id>]

1. Sources: her long uploads in data/channel_4.db that are public. Slot 1 (12:00 in Japan) = the newest long video that
   has not been cut yet, slot 2 (20:30 in Japan) = the one with the most TikTok views that has been cut least. A source
   rests 3 days, gives at most 3 Shorts, and the two Shorts of a day never come from the same one.
2. She speaks little, so Claude picks by PICTURE: numbered frames of the whole video -> one satisfying moment, the hook,
   title and description. It also sees how many views every earlier Short got, so it learns what works.
3. A second look, half a second at a time, sets the exact cut points; every edge then moves to a quiet moment.
4. src/jshort.py renders it (same look as before), Claude checks the finished film, only then it goes up: public, not
   for kids, no links.
Claude here = the owner's SUBSCRIPTION only (rule of 18 Dec 2026 for Shorts cut from long videos), never the API key.
No Short without Claude. Never two Shorts for one slot: the ledger data/shorts_used.json and YouTube itself are asked.
"""
import argparse
import base64
import json
import logging
import os
import sqlite3
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from src import claude_call, jshort  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("shorts")
CID = "channel_4"
YT_CHANNEL = "UCztt8ywj3QaBdHO5NC9HiHQ"
LEDGER = ROOT / "data" / "shorts_used.json"
PASSED = ROOT / "data" / "shorts_passed.json"
CATALOG = ROOT / "data" / "source_catalog_a_ya.ay_a.json"
OUT = ROOT / "out_shorts"
JST = timezone(timedelta(hours=9))
MODEL = "claude-opus-5-5"
PER_SRC, REST_DAYS, KEEP_AWAY = 3, 3, 20

PLAN_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["usable", "why", "story", "cuts", "hook", "title", "description", "hashtags", "slug"],
    "properties": {
        "usable": {"type": "boolean"}, "why": {"type": "string"}, "story": {"type": "string"},
        "cuts": {"type": "array", "items": {"type": "array", "items": {"type": "number"}}},
        "hook": {"type": "array", "items": {"type": "string"}},
        "title": {"type": "string"}, "description": {"type": "string"}, "hashtags": {"type": "string"},
        "slug": {"type": "string"}}}

PLAN_SYSTEM = """You cut YouTube Shorts for the Japanese channel AYA(アーヤ)の日常Vlog out of her own long vertical vlogs.
AYA is a single mother in Japan with two daughters. She films daily life: cooking, bento, filling up the drink bar,
fridge, snack and bottle storage, shopping hauls, tidying. Only her hands are seen, she speaks little, and she puts
her own small Japanese subtitles into the picture. The viewers are Japanese. So you choose by PICTURE.
You get the whole video as sheets of frames; the yellow number on a frame is its second in the video.

Pick ONE moment that is satisfying on its own, for somebody who has never seen the long video:
- Good: cooking that ends on the finished dish; food, snacks or drinks filled in until everything is full and neat;
  before -> after of a messy place; something cute or clever built step by step; a haul laid out and put away.
- The list of earlier Shorts with their views tells you what this audience watches. Prefer that kind of moment.
- 1 to 4 cuts from this video, in time order, each at least 2 seconds, together 26 to 48 seconds of the video.
  Leave out dead time (walking, waiting, talking to the camera, opening bags) but keep the steps understandable.
- The first cut opens on hands already at work or on the most tempting picture of the process: sharp, bright, close.
  Its first frame is what people see while they swipe. Never open on an empty room, a floor, a title card, a dark or
  blurred frame.
- The last cut ends on the finished, full or neat result, clearly seen for at least a second.
- Not usable as the subject: her daughters (she hides faces herself; a hand or a back in passing is fine), private
  papers, addresses, school names, medicine, advertising, long stretches that are out of focus.
- Stay at least 20 seconds away from every range already used for this video.
If nothing in the video is good enough, set usable false and say why. Do not settle for a weak moment.

TEXT, all in natural Japanese as a real mother would write it, every word true to what the cuts show:
- hook: exactly 2 lines, shown at the top for the first 3.5 seconds. Line 1 at most 12 characters, line 2 at most 14.
  No emoji. Together they make people want to see the end without giving it away. Find fresh words for THIS clip: never
  repeat or lightly change an earlier hook, and do not use the pattern "...の日" again, it is worn out.
- title: one line that makes curious (concrete: a true number, amount or result if there is one) + 1 emoji + 2 hashtags
  + #shorts, at most 90 characters in all. Never an earlier title's wording, and not "...した日" again.
- description: 1 or 2 short warm lines in her voice about the clip and one short question to the viewers. No links, no
  hashtags, no names, no day or occasion that the pictures or her subtitles do not show.
- hashtags: 5 in one line, the last one #shorts.
story: one English sentence: what happens and what the last picture shows. slug: 2-4 lowercase English words with _."""

FINE_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["cuts", "why"],
               "properties": {"cuts": {"type": "array", "items": {"type": "array", "items": {"type": "number"}}},
                              "why": {"type": "string"}}}
FINE_SYSTEM = """You set the exact cut points of a YouTube Short. For every cut you see two rows of frames, half a second
apart: one row around its planned start, one row around its planned end. The yellow number = the second in the video.
Return the same cuts, in the same order, with exact start and end seconds (one decimal), each edge moved by at most 3
seconds. Start: the picture is sharp and something is already happening, not a hand just reaching in, a camera shake or
the end of the scene before. End: the action is complete; never in the middle of a movement or after the next scene has
begun. The very last end: the finished result in full view, no hand in front of it, with about a second to look at it.
Keep the whole between 26 and 50 seconds."""

CHECK_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["ok", "problems", "hook_y", "replan", "title", "description"],
    "properties": {"ok": {"type": "boolean"}, "problems": {"type": "array", "items": {"type": "string"}},
                   "hook_y": {"type": "integer"}, "replan": {"type": "boolean"},
                   "title": {"type": "string"}, "description": {"type": "string"}}}
CHECK_SYSTEM = """You check a finished YouTube Short (1080x1920) for a Japanese daily-life channel before it goes public.
You get 12 frames through all of it, the frames of its first 4 seconds, and its texts. Our own text is only the two-line
hook (white, then pink) near the top during the first 3.5 seconds, at y = hook_y pixels. The small subtitles elsewhere
are hers and belong to the video. Check:
1) the hook is readable, spelled right, does not cover her subtitles or the thing being shown, and lies between
   y = 290 and y = 1300. If it covers something, give a better hook_y in that span (else the same number back);
2) somebody who has never seen the long video understands what is being done, and the last frame shows the result;
3) hook and title are true to the pictures (numbers, food, colours, things) and natural Japanese;
4) nothing private or unpleasant is readable or visible: addresses, names, school, a face she would hide.
5) every fact in title and description can be seen in these frames, read in her subtitles here, or stands in the name of
   the long video. Give title and description back: unchanged when that is so, else with only the unproven fact
   replaced (a day, an occasion, a number, who gets it). Keep the title's emoji and its three hashtags.
ok = true when all five are right, or are right after moving the hook to your hook_y and with your title and description.
replan = true only when another moment, other cuts or another hook are needed; say in problems exactly what has to
change. problems = [] when fine."""


# ---------------------------------------------------------------- data
def today():
    return datetime.now(JST).date()                       # her channel lives on Japanese days


def load(p, default):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default


def save(p, d):
    p.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def yt_get(path, **q):
    q["key"] = os.environ["YT_API_KEY"]
    url = f"https://www.googleapis.com/youtube/v3/{path}?" + urllib.parse.urlencode(q)
    for i in range(4):
        try:
            return json.load(urllib.request.urlopen(url, timeout=30))
        except Exception as exc:  # noqa: BLE001
            if i == 3:
                raise RuntimeError(f"YouTube Data API: {type(exc).__name__}") from None      # never print the address: it holds the key
            time.sleep(3 * (i + 1))


def videos(ids, part):
    out = {}
    for i in range(0, len(ids), 50):
        for it in yt_get("videos", part=part, id=",".join(ids[i:i + 50]), maxResults=50)["items"]:
            out[it["id"]] = it
    return out


def sources():
    """{tiktok id: {yt, title, views (TikTok), up (day it went up on YouTube)}}; only long videos that are public now"""
    con = sqlite3.connect(str(ROOT / "data" / f"{CID}.db"))
    rows = con.execute("SELECT p.tiktok_video_id, p.youtube_video_id, COALESCE(m.title, p.tiktok_title, '') FROM posted_videos p "
                       "LEFT JOIN ai_metadata m ON m.channel_id = p.channel_id AND m.tiktok_video_id = p.tiktok_video_id "
                       "WHERE p.channel_id = ? AND p.status = 'uploaded' AND p.format_type = 'longform' "
                       "AND length(p.youtube_video_id) = 11", (CID,)).fetchall()
    con.close()
    views = {e["id"]: e.get("view_count") or 0 for e in load(CATALOG, [])}
    live = videos([r[1] for r in rows], "status,snippet")
    out = {}
    for t, y, n in rows:
        v = live.get(y)
        if v and v["status"]["privacyStatus"] == "public" and v["status"]["uploadStatus"] == "processed" \
                and v["snippet"]["channelId"] == YT_CHANNEL:
            out[str(t)] = {"yt": y, "title": n, "views": views.get(str(t), 0), "up": v["snippet"]["publishedAt"]}
    return out


def candidates(slot, srcs, ledger, passed, day=None):
    day = day or today()
    ago = lambda s: (day - date.fromisoformat(s)).days  # noqa: E731
    uses = {t: sum(e["src"] == t for e in ledger) for t in srcs}
    rest = {e["src"] for e in ledger if ago(e["date"]) < REST_DAYS}
    ok = [t for t in srcs if uses[t] < PER_SRC and t not in rest and ago(passed.get(t, "2000-01-01")) >= 14]
    popular = sorted(ok, key=lambda t: (uses[t], -srcs[t]["views"], -int(t)))
    if slot != 1:
        return popular
    fresh = [t for t in ok if not uses[t] and ago(srcs[t]["up"][:10]) <= 4]
    fresh.sort(key=lambda t: srcs[t]["up"], reverse=True)
    return fresh + [t for t in popular if t not in fresh]


def results(ledger):
    """every earlier Short with its views today, best first"""
    v = videos([e["yt"] for e in ledger if e.get("yt")], "statistics,status")
    rows = []
    for e in ledger:
        if e.get("yt") in v and v[e["yt"]]["status"]["privacyStatus"] == "public":
            rows.append((int(v[e["yt"]]["statistics"].get("viewCount", 0)), e["date"], round(jshort.length(e["cuts"])), e["title"]))
    return "\n".join(f"{n:>7,} views | {d} | {s} s | {t}" for n, d, s, t in sorted(rows, reverse=True)) or "none yet"


def short_already_up(hours=3):
    """a Short that went up on the channel in the last hours (a run whose record was lost must not post twice)"""
    items = yt_get("playlistItems", part="contentDetails", playlistId="UU" + YT_CHANNEL[2:], maxResults=8)["items"]
    v = videos([i["contentDetails"]["videoId"] for i in items], "snippet,contentDetails")
    for k, it in v.items():
        d = it["contentDetails"].get("duration", "")
        age = datetime.now(timezone.utc) - datetime.fromisoformat(it["snippet"]["publishedAt"].replace("Z", "+00:00"))
        if ("M" not in d or d == "PT1M") and "H" not in d and age < timedelta(hours=hours):
            return k, it["snippet"]["title"]
    return None


# ---------------------------------------------------------------- Claude
def img(path):
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                        "data": base64.b64encode(Path(path).read_bytes()).decode()}}


def txt(s):
    return {"type": "text", "text": s}


def ask(system, content, schema, tokens=6000):
    return claude_call.structured(system, content, schema, model=MODEL, max_tokens=tokens)


def ask_plan(info, sheets, step, dur, used_here, ledger, seen, feedback):
    text = (f"The long video on the channel: {info['title']}\nLength {dur:.0f} s, one frame every {step} s.\n"
            f"TikTok views of this video: {info['views'] or 'unknown'}\n\n"
            f"Ranges of THIS video already used (stay {KEEP_AWAY} s away): {json.dumps(used_here)}\n\n"
            f"Earlier Shorts of this channel and what they got:\n{seen}\n\n"
            f"Hooks already used: {' / '.join('「' + '・'.join(e['hook']) + '」' for e in ledger)}")
    if feedback:
        text += "\n\nYOUR PLAN BEFORE THIS ONE WAS TURNED DOWN: " + feedback + "\nMake a better one."
    return ask(PLAN_SYSTEM, [txt(text)] + [img(s) for s in sheets], PLAN_SCHEMA)


def clean_cuts(raw, dur):
    return [[round(max(0.0, float(c[0])), 2), round(min(dur - 0.05, float(c[1])), 2)] for c in raw if len(c) == 2]


def plan_error(p, dur, used_here, ledger):
    """'' or what is wrong with the plan, in words Claude can act on"""
    c = p["cuts"]
    if not c:
        return "no cuts"
    for i, (a, b) in enumerate(c):
        if b - a < 1.5:
            return f"cut [{a},{b}] is shorter than 2 seconds or outside the video ({dur:.0f} s long)"
        if i and a < c[i - 1][1]:
            return f"the cuts are not in time order at [{a},{b}]"
        for x, y in used_here:
            if a < y + KEEP_AWAY and b > x - KEEP_AWAY:
                return f"cut [{a},{b}] is within {KEEP_AWAY} s of [{x},{y}], which an earlier Short already used"
    n = jshort.length(c)
    if not 18 <= n <= 56:
        return f"the Short would be {n:.0f} s long; it has to be 24 to 48"
    if len(p["hook"]) != 2 or not all(h.strip() for h in p["hook"]):
        return "the hook must be exactly 2 lines"
    if len(p["hook"][0]) > 13 or len(p["hook"][1]) > 16:
        return f"hook too long ({len(p['hook'][0])} and {len(p['hook'][1])} characters; 12 and 14 allowed)"
    old = {"".join(e["hook"]) for e in ledger}
    if "".join(p["hook"]) in old:
        return "this hook was used before"
    if p["hook"][0].rstrip().endswith("の日"):
        return "the hook uses the worn out pattern ...の日"
    t = p["title"]
    if len(t) > 100 or "#shorts" not in t.lower():
        return "the title must be at most 90 characters and end with #shorts"
    if t.split("#")[0].strip() in {e["title"].split("#")[0].strip() for e in ledger}:
        return "this title was used before"
    if "http" in p["description"] or "http" in t:
        return "no links"
    return ""


def make_one(channel, tid, info, ledger, seen, work):
    """-> (plan, result) or (None, reason)"""
    from src.tiktok_downloader import download_video, download_video_hq
    url = f"https://www.tiktok.com/@{channel['tiktok_username']}/video/{tid}"
    src, note = download_video_hq(url, tid, work)
    if not src:
        log.info("[%s] 1080p path: %s - normal download", tid, note)
        src = download_video(url, tid, work)
    if not src:
        return None, "download failed"
    dur = jshort.seconds(src)
    used_here = [c for e in ledger if e["src"] == tid for c in e["cuts"]]
    sheets, step = jshort.overview(src, work)
    log.info("[%s] %.0f s, %d sheets | %s", tid, dur, len(sheets), info["title"][:80])
    feedback = ""
    for attempt in range(1, 4):
        p = ask_plan(info, sheets, step, dur, used_here, ledger, seen, feedback)
        if not p["usable"]:
            return None, "Claude: no good moment - " + p["why"][:200]
        p["cuts"] = clean_cuts(p["cuts"], dur)
        err = plan_error(p, dur, used_here, ledger)
        if err:
            log.info("[%s] plan %d turned down: %s", tid, attempt, err)
            feedback = err
            continue
        log.info("[%s] plan %d: %s | %s", tid, attempt, p["cuts"], p["story"])
        near = jshort.edges(src, p["cuts"], work)
        f = ask(FINE_SYSTEM, [txt(f"The Short: {p['story']}\nPlanned cuts: {json.dumps(p['cuts'])}\nThe video is {dur:.1f} s long."),
                              img(near)], FINE_SCHEMA, 3000)
        fine = clean_cuts(f["cuts"], dur)
        if len(fine) == len(p["cuts"]) and all(abs(x - y) <= 3.6 for c, d in zip(fine, p["cuts"]) for x, y in zip(c, d)) \
                and not plan_error({**p, "cuts": fine}, dur, used_here, ledger):
            p["cuts"] = fine
        else:
            log.info("[%s] exact points not usable (%s), keeping the planned ones", tid, fine)
        p["cuts"] = jshort.settle(src, p["cuts"])
        hook_y, res = 300, None
        for look in range(3):
            try:
                res = jshort.render(src, work / f"short_{attempt}.mp4", p["cuts"], p["hook"], hook_y)
            except jshort.Stop as exc:
                feedback, res = str(exc), None
                break
            whole, first = jshort.proof(res["out"], work)
            c = ask(CHECK_SYSTEM, [txt("Frames through the whole Short:"), img(whole), txt("Its first 4 seconds:"), img(first),
                                   txt(f"hook_y = {hook_y}\nHook: {' / '.join(p['hook'])}\nTitle: {p['title']}\n"
                                       f"Description: {p['description']}\nWhat it is meant to show: {p['story']}\n"
                                       f"Name of the long video: {info['title']}\n"
                                       f"Length {res['seconds']} s")], CHECK_SCHEMA, 3000)
            y = min(1300, max(290, int(c["hook_y"])))
            log.info("[%s] check %d.%d: ok=%s replan=%s hook_y %d -> %d %s", tid, attempt, look + 1, c["ok"], c["replan"], hook_y, y, c["problems"])
            better = {**p, "title": c["title"].strip(), "description": c["description"].strip()}
            if (better["title"], better["description"]) != (p["title"], p["description"]) and not plan_error(better, dur, used_here, ledger):
                log.info("[%s] texts corrected: %s | %s", tid, better["title"], better["description"].replace("\n", " / "))
                p.update(title=better["title"], description=better["description"])
            if c["ok"] and abs(y - hook_y) <= 20:
                p["hook_y"] = hook_y
                return p, res
            if c["replan"] or abs(y - hook_y) <= 20:
                feedback = "the finished Short did not pass: " + "; ".join(c["problems"])
                break
            hook_y = y
        else:
            feedback = "the hook found no free place; choose an opening with calm space in the picture, or a shorter hook"
    return None, "no Short passed after 3 plans: " + feedback[:200]


# ---------------------------------------------------------------- YouTube
def upload(channel, p, res):
    from googleapiclient.http import MediaFileUpload
    from thumbnails import youtube
    tags = [h.lstrip("#") for h in p["hashtags"].split() if h.startswith("#")]
    body = {"snippet": {"title": p["title"][:100], "description": f"{p['description'].strip()}\n\n{p['hashtags'].strip()}"[:4900],
                        "tags": list(dict.fromkeys(tags + ["シングルマザー", "日常vlog"]))[:12],
                        "categoryId": str(channel.get("youtube_category_id", "22"))},
            "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False}}
    req = youtube(channel).videos().insert(part="snippet,status", body=body, media_body=MediaFileUpload(
        res["out"], chunksize=-1, resumable=True, mimetype="video/mp4"))
    resp = None
    while resp is None:
        _, resp = req.next_chunk()
    return resp["id"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--slot", type=int, required=True, choices=[1, 2])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--src", default="")
    a = ap.parse_args()
    if not os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"):
        log.error("no Claude subscription token - no Short without Claude (owner rule)")
        return 1
    channel = next(c for c in yaml.safe_load((ROOT / "channels.yaml").read_text(encoding="utf-8-sig"))["channels"] if c["id"] == CID)
    ledger, passed, d0 = load(LEDGER, []), load(PASSED, {}), today().isoformat()
    if not a.dry_run:
        if any(e["date"] == d0 and str(e["slot"]) == str(a.slot) for e in ledger):
            log.info("slot %d of %s is already done", a.slot, d0)
            return 0
        there = short_already_up()
        if there:
            log.info("a Short went up on the channel in the last 3 hours (%s, %s) - this slot is taken", *there)
            return 0
    srcs, seen = sources(), results(ledger)
    order = [a.src] if a.src else candidates(a.slot, srcs, ledger, passed)
    log.info("slot %d of %s | %d public long videos | trying %s", a.slot, d0, len(srcs),
             [f"{t} ({srcs[t]['views']:,})" for t in order[:4] if t in srcs])
    OUT.mkdir(exist_ok=True)
    for tid in order[:4]:
        if tid not in srcs:
            log.error("%s is not a public long video of the channel", tid)
            continue
        with tempfile.TemporaryDirectory(prefix=f"aya_{tid}_", ignore_cleanup_errors=True) as tmp:
            work = Path(tmp)
            try:
                p, res = make_one(channel, tid, srcs[tid], ledger, seen, work)
            except Exception as exc:  # noqa: BLE001
                if "no working Claude access" in str(exc):
                    log.error("Claude is not available - nothing uploaded: %s", str(exc)[:300])
                    return 1
                log.warning("[%s] failed: %s: %s", tid, type(exc).__name__, str(exc)[:300])
                continue
            if p is None:
                log.info("[%s] passed over: %s", tid, res)
                if res.startswith("Claude: no good") and not a.dry_run:
                    passed[tid] = d0
                    save(PASSED, passed)
                continue
            name = f"{d0}_{a.slot}_{''.join(ch for ch in p['slug'].lower() if ch.isalnum() or ch == '_')[:40]}"
            final = OUT / f"{name}.mp4"
            Path(res["out"]).replace(final)
            for s in ("proof_whole.jpg", "proof_first.jpg", "edges.jpg"):
                if (work / s).exists():
                    (work / s).replace(OUT / f"{name}_{s}")
        res["out"] = str(final)
        save(OUT / f"{name}.json", {**p, "src": tid, "yt_long": srcs[tid]["yt"], "seconds": res["seconds"]})
        log.info("SHORT READY %s | %.1f s | %s | %s", final.name, res["seconds"], " / ".join(p["hook"]), p["title"])
        if a.dry_run:
            log.info("DRY RUN - not uploaded")
            return 0
        yt = upload(channel, p, res)
        ledger.append({"date": d0, "slot": str(a.slot), "src": tid, "yt": yt, "yt_long": srcs[tid]["yt"], "title": p["title"],
                       "hook": p["hook"], "cuts": p["cuts"], "seconds": res["seconds"], "story": p["story"], "by": "cloud"})
        save(LEDGER, ledger)
        log.info("SHORT UPLOADED https://youtube.com/shorts/%s from https://youtu.be/%s", yt, srcs[tid]["yt"])
        for _ in range(12):                                 # seen by everybody? (only a note, the upload is done)
            time.sleep(15)
            v = videos([yt], "status,contentDetails").get(yt)
            if v and v["status"]["uploadStatus"] == "processed":
                log.info("on YouTube: %s, %s, for kids %s", v["status"]["privacyStatus"], v["contentDetails"]["duration"], v["status"].get("madeForKids"))
                break
        return 0
    log.error("no Short made for slot %d of %s: every source was passed over", a.slot, d0)
    return 1


if __name__ == "__main__":
    sys.exit(main())
