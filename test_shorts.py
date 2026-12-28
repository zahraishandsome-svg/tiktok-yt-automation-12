"""python test_shorts.py     the rules of the cut Shorts, without network and without Claude"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("YT_API_KEY", "none")
import shorts_from_long as S          # noqa: E402
from src import jshort as J           # noqa: E402

DAY = date(2026, 12, 29)


def src(views, up="2026-12-01"):
    return {"yt": "x" * 11, "title": "t", "views": views, "up": up + "T10:00:00Z"}


def used(t, d, cuts=((10, 20),), hook=("前の一行目", "前の二行目"), title="前のタイトル🍳 #a #b #shorts"):
    return {"date": d, "slot": "1", "src": t, "yt": "y", "yt_long": "z", "title": title, "hook": list(hook), "cuts": [list(c) for c in cuts]}


def plan(**k):
    return {"usable": True, "why": "", "story": "s", "cuts": [[100.0, 115.0], [120.0, 135.0]], "hook": ["棚がすっからかん", "ここから全部うめます"],
            "title": "空っぽの棚が10分でぎっしり🍬 #シングルマザー #収納 #shorts", "description": "入れるだけで気持ちいい。みんなは何から補充する?",
            "hashtags": "#a #b #c #d #shorts", "slug": "fill_shelf", **k}


class Pick(unittest.TestCase):
    S = {"7000000000000000001": src(5_000_000), "7000000000000000002": src(3_000_000), "7000000000000000003": src(1_000),
         "7000000000000000004": src(0, "2026-12-28"), "7000000000000000005": src(900, "2026-12-27")}

    def test_slot2_takes_the_most_watched(self):
        self.assertEqual(S.candidates(2, self.S, [], {}, DAY)[0], "7000000000000000001")

    def test_slot1_takes_the_newest_long_video_then_the_most_watched(self):
        o = S.candidates(1, self.S, [], {}, DAY)
        self.assertEqual(o[:3], ["7000000000000000004", "7000000000000000005", "7000000000000000001"]); self.assertEqual(len(set(o)), 5)

    def test_a_source_rests_three_days_and_gives_three_shorts(self):
        a = "7000000000000000001"
        self.assertNotIn(a, S.candidates(2, self.S, [used(a, "2026-12-29")], {}, DAY)); self.assertNotIn(a, S.candidates(2, self.S, [used(a, "2026-12-27")], {}, DAY))
        self.assertIn(a, S.candidates(2, self.S, [used(a, "2026-12-26")], {}, DAY)); self.assertNotEqual(S.candidates(2, self.S, [used(a, "2026-12-20")], {}, DAY)[0], a)
        self.assertNotIn(a, S.candidates(2, self.S, [used(a, f"2026-12-0{i}") for i in (1, 2, 3)], {}, DAY))

    def test_a_video_without_a_moment_rests_two_weeks(self):
        a = "7000000000000000001"
        self.assertNotIn(a, S.candidates(2, self.S, [], {a: "2026-12-20"}, DAY)); self.assertIn(a, S.candidates(2, self.S, [], {a: "2026-12-10"}, DAY))


class Plan(unittest.TestCase):
    err = lambda self, p, here=(), led=(): S.plan_error(p, 300, [list(x) for x in here], list(led))   # noqa: E731

    def test_good(self): self.assertEqual(self.err(plan()), "")
    def test_never_the_same_seconds_again(self):
        self.assertIn("already used", self.err(plan(), here=[(140, 160)])); self.assertEqual(self.err(plan(), here=[(156, 170)]), "")
    def test_order_and_length(self):
        self.assertIn("order", self.err(plan(cuts=[[100, 130], [120, 140]]))); self.assertIn("long", self.err(plan(cuts=[[0, 80]]))); self.assertIn("long", self.err(plan(cuts=[[0, 9]])))
        self.assertIn("no cuts", self.err(plan(cuts=[])))
    def test_words(self):
        self.assertIn("2 lines", self.err(plan(hook=["一行だけ"]))); self.assertIn("too long", self.err(plan(hook=["とてもとても長すぎる一行目の文字", "二行目"])))
        self.assertIn("worn out", self.err(plan(hook=["お菓子を補充の日", "棚がぎっしり"]))); self.assertIn("before", self.err(plan(), led=[used("1", "2026-12-01", hook=plan()["hook"])]))
        self.assertIn("title was used", self.err(plan(), led=[used("1", "2026-12-01", title=plan()["title"].replace("収納", "補充"))])); self.assertIn("#shorts", self.err(plan(title="だけ")))
        self.assertIn("links", self.err(plan(description="https://x.y")))


class Twice(unittest.TestCase):
    """never two Shorts for one slot, even when the record of the first one was lost"""
    def yt(self, minutes, dur):
        t = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
        def get(path, **q):
            if path == "playlistItems": return {"items": [{"contentDetails": {"videoId": "v1"}}]}
            return {"items": [{"id": "v1", "snippet": {"title": "n", "publishedAt": t}, "contentDetails": {"duration": dur}}]}
        return mock.patch.object(S, "yt_get", get)

    def test_seen_on_youtube(self):
        with self.yt(75, "PT38S"): self.assertTrue(S.short_already_up())
        with self.yt(75, "PT1M"): self.assertTrue(S.short_already_up())
        with self.yt(50, "PT5M10S"): self.assertIsNone(S.short_already_up())         # the long video of the day is no Short
        with self.yt(500, "PT38S"): self.assertIsNone(S.short_already_up())          # this morning's Short

    def test_ledger_and_youtube_stop_the_run(self):
        env = {"CLAUDE_CODE_OAUTH_TOKEN": "x", "YT_API_KEY": "x"}
        with mock.patch.dict(os.environ, env), mock.patch.object(sys, "argv", ["x", "--slot", "2"]), mock.patch.object(S, "upload", side_effect=AssertionError("uploaded")), \
                mock.patch.object(S, "make_one", side_effect=AssertionError("made")):
            with mock.patch.object(S, "load", lambda p, d: [{**used("1", S.today().isoformat()), "slot": "2"}] if p == S.LEDGER else d): self.assertEqual(S.main(), 0)
            with mock.patch.object(S, "load", lambda p, d: d), self.yt(60, "PT40S"): self.assertEqual(S.main(), 0)


class Film(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = Path(tempfile.mkdtemp()); cls.v = cls.d / "v.mp4"        # shows its own second; a loud tone with 0.3 s of silence at 20.0-20.3 and 40.0-40.3
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=540x960:r=30:d=60", "-f", "lavfi", "-i",
                        "aevalsrc='0.4*sin(2*PI*300*t)*(1-between(t,20,20.3))*(1-between(t,40,40.3))':d=60", "-c:v", "libx264", "-preset", "ultrafast", "-shortest", str(cls.v)], check=True)

    def test_edges_move_to_silence(self):
        c = J.settle(self.v, [[20.3, 39.8]]); self.assertTrue(20.0 <= c[0][0] <= 20.3, c); self.assertTrue(40.0 <= c[0][1] <= 40.3, c)

    def test_render(self):
        r = J.render(self.v, self.d / "o.mp4", [[5, 20], [30, 45]], ["空っぽの棚に", "どんどん入れていく"], 300, preset="ultrafast")
        self.assertAlmostEqual(r["seconds"], 30 / J.SPEED, delta=0.2); q = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=width,height,r_frame_rate", "-of", "csv=p=0", r["out"]], capture_output=True, text=True).stdout.strip()
        self.assertEqual(q, "1080,1920,30/1"); a, b = J.proof(r["out"], self.d); self.assertTrue(a.stat().st_size > 9000 and b.stat().st_size > 9000)

    def test_a_quiet_track_is_lifted_a_good_one_stays(self):
        q = self.d / "q.mp4"; subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(self.v), "-t", "20", "-c:v", "copy", "-af", "volume=-14dB", str(q)], check=True)
        a = J.loudness(q); J.lift(q); b = J.loudness(q); self.assertLess(a, -17); self.assertGreater(b, a + 3); self.assertLess(b, -13.5); t = q.stat().st_mtime_ns
        J.lift(q, want=b); self.assertEqual(q.stat().st_mtime_ns, t); self.assertAlmostEqual(J.seconds(q), 20, delta=0.3)

    def test_refused(self):
        for cuts in ([[0, 5]], [[0, 80]], [[5, 6]], [[10, 30], [20, 40]]):
            with self.assertRaises(J.Stop): J.render(self.v, self.d / "n.mp4", cuts, ["あ", "い"])

    def test_whole_way_with_a_stand_in_for_claude(self):
        """turned-down plan -> new plan -> hook moved -> passes"""
        said = []
        def ask(system, content, schema, tokens=0):
            if system is S.PLAN_SYSTEM:
                said.append(content[0]["text"]); return plan(cuts=[[5, 20], [30, 45]], hook=["補充の日", "棚がぎっしり"] if len(said) == 1 else ["棚がすっからかん", "ここから全部うめます"])
            if system is S.FINE_SYSTEM: return {"cuts": [[5.5, 20.1], [30.0, 44.5]], "why": ""}
            y = int(content[-1]["text"].split("hook_y = ")[1].split("\n")[0]); return {"ok": y == 700, "problems": [] if y == 700 else ["covers her subtitle"], "hook_y": 700, "replan": False, "title": plan()["title"].replace("10分", "一気"), "description": plan()["description"]}
        dl = lambda u, t, w: (self.v, "1080")   # noqa: E731
        with mock.patch.object(S, "ask", ask), mock.patch("src.tiktok_downloader.download_video_hq", dl):
            p, r = S.make_one({"tiktok_username": "a"}, "1", src(5), [], "none yet", self.d)
        self.assertEqual(len(said), 2); self.assertIn("worn out", said[1]); self.assertEqual(p["hook_y"], 700); self.assertIn("一気", p["title"]); self.assertEqual(r["cuts"][0][1] - r["cuts"][0][0] > 14, True); self.assertTrue(Path(r["out"]).exists())


if __name__ == "__main__":
    unittest.main(verbosity=1)
