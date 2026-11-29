"""Tests for media/scripts/media-edit.py.

Run: python3 -m unittest discover -s media/tests -v
The tests make small media files with the ffmpeg lavfi sources in a temporary directory.
Each ffmpeg call has a time limit, so a hang is a test failure.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "scripts", "media-edit.py")
ANALYZE = os.path.join(HERE, "..", "scripts", "media-analyze.py")
LIMIT = 120
HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def ffmpeg_has_filter(name):
    out = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True).stdout
    return any(len(ln.split()) > 1 and ln.split()[1] == name for ln in out.splitlines())


def probe(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                        "format=duration:stream=codec_type,codec_name,width,height,nb_frames,sample_aspect_ratio",
                        "-of", "json", path], capture_output=True, text=True, check=True, timeout=LIMIT)
    d = json.loads(r.stdout)
    return float(d["format"]["duration"]), d["streams"]


def video_size(path):
    v = next(s for s in probe(path)[1] if s["codec_type"] == "video")
    return f"{v['width']}x{v['height']}"


def low_band_level(path, start, dur):
    """Mean volume in dB of the sound below 500 Hz in a part of the file."""
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-ss", str(start), "-t", str(dur), "-i", path,
                        "-af", "lowpass=f=500,lowpass=f=500,volumedetect", "-f", "null", "-"],
                       capture_output=True, text=True, check=True, timeout=LIMIT)
    return float(re.search(r"mean_volume: (-?[\d.]+) dB", r.stderr).group(1))


def fake_ffmpeg(directory, hide):
    """Make an 'ffmpeg' in directory that is the real ffmpeg without the filters in 'hide'."""
    path = os.path.join(directory, "ffmpeg")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("#!/bin/sh\ncase \" $* \" in\n"
                 f"*' -filters '*) '{shutil.which('ffmpeg')}' -hide_banner -filters | grep -v -E ' ({'|'.join(hide)}) ' ;;\n"
                 f"*) exec '{shutil.which('ffmpeg')}' \"$@\" ;;\nesac\n")
    os.chmod(path, 0o755)
    return directory + os.pathsep + os.environ["PATH"]


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg and ffprobe are necessary")
class MediaEditTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(prefix="media-edit-test.")
        f = ["ffmpeg", "-hide_banner", "-nostdin", "-y", "-loglevel", "error"]
        gen = {
            "a.mp4": ["-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=6",
                      "-f", "lavfi", "-i", "sine=frequency=440:duration=6", "-c:v", "libx264", "-g", "60",
                      "-c:a", "aac", "-shortest"],
            "b.mp4": ["-f", "lavfi", "-i", "smptebars=size=320x240:rate=25:duration=4",
                      "-f", "lavfi", "-i", "sine=frequency=880:duration=4", "-c:v", "libx264",
                      "-c:a", "aac", "-ac", "1", "-ar", "44100", "-shortest"],
            "silent.mp4": ["-f", "lavfi", "-i", "testsrc2=size=360x640:rate=30:duration=3", "-c:v", "libx264"],
            "shortv.mp4": ["-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30:duration=2",
                           "-f", "lavfi", "-i", "sine=duration=5", "-c:v", "libx264", "-c:a", "aac"],
            "ana.mp4": ["-f", "lavfi", "-i", "testsrc2=size=720x576:rate=25:duration=2",
                        "-vf", "setsar=16/15", "-c:v", "libx264"],
            "music.mp3": ["-f", "lavfi", "-i", "sine=frequency=220:duration=12", "-c:a", "libmp3lame"],
            "voice.m4a": ["-f", "lavfi", "-i", "sine=frequency=300:duration=4", "-c:a", "aac"],
            "logo.png": ["-f", "lavfi", "-i", "color=c=red:size=64x64", "-frames:v", "1"],
            # the sound starts 0.8 s after the picture
            "late.mp4": ["-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25:duration=3", "-itsoffset", "0.8",
                         "-f", "lavfi", "-i", "sine=frequency=440:duration=2.2", "-c:v", "libx264", "-c:a", "aac"],
            # a high tone for 2 s, then silence for 2 s
            "talk.wav": ["-f", "lavfi", "-i", "sine=frequency=3000:duration=2,apad=pad_dur=2"],
        }
        for name, args in gen.items():
            subprocess.run(f + args + [os.path.join(cls.dir, name)], check=True, timeout=LIMIT)
        subprocess.run(f + ["-display_rotation", "90", "-i", os.path.join(cls.dir, "a.mp4"), "-c", "copy",
                            os.path.join(cls.dir, "rot.mp4")], check=True, timeout=LIMIT)
        subprocess.run(f + ["-display_rotation", "90", "-i", os.path.join(cls.dir, "ana.mp4"), "-c", "copy",
                            os.path.join(cls.dir, "rotana.mp4")], check=True, timeout=LIMIT)
        cls.fake_path = fake_ffmpeg(tempfile.mkdtemp(prefix="fake-ffmpeg.", dir=cls.dir), ["drawtext", "subtitles"])
        with open(os.path.join(cls.dir, "subs.srt"), "w", encoding="utf-8") as fh:
            fh.write("1\n00:00:01,000 --> 00:00:02,000\nПривет\n\n2\n00:00:03,000 --> 00:00:04,000\nSecond\n")
        weird = os.path.join(cls.dir, "we'ird: a,b [x]")
        os.mkdir(weird)
        shutil.copy(os.path.join(cls.dir, "subs.srt"), os.path.join(weird, "s:1.srt"))
        shutil.copy(os.path.join(cls.dir, "logo.png"), os.path.join(weird, "l,o'go.png"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, ignore_errors=True)

    # ---------- helpers ----------

    def edit(self, name, data):
        path = os.path.join(self.dir, name)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
        return path

    def run_cli(self, *args, script=SCRIPT, path=None):
        env = dict(os.environ, PATH=path) if path else None
        r = subprocess.run([sys.executable, script] + list(args), cwd=self.dir, capture_output=True,
                           text=True, timeout=LIMIT, stdin=subprocess.DEVNULL, env=env)
        return r.returncode, r.stdout, r.stderr

    def analyze(self, *args):
        rc, out, err = self.run_cli(*args, script=ANALYZE)
        self.assertEqual(rc, 0, err)
        return json.loads(out)

    def render(self, name, data, *extra, cmd="render"):
        path = self.edit(name, data)
        rc, out, err = self.run_cli(cmd, path, *extra)
        self.assertEqual(rc, 0, err[-2000:])
        res = json.loads(out.strip().splitlines()[-1])
        self.assertEqual(res["verify"], "OK", res)
        return res

    def check_json(self, data):
        rc, out, err = self.run_cli("check", self.edit("c.json", data), "--json")
        self.assertEqual(rc, 0, err)
        return json.loads(out)

    def error(self, data, *args, cmd="check"):
        rc, out, err = self.run_cli(cmd, self.edit("e.json", data), *args)
        self.assertEqual(rc, 2, out + err)
        return err

    # ---------- validation ----------

    def test_validation_errors(self):
        cases = [
            ({"output": "o.mp4", "clips": [{"src": "a.mp4", "speeed": 2}]}, "unknown key"),
            ({"output": "o.mp4", "clips": [{"src": "a.mp4", "mute": "false"}]}, "true or false"),
            ({"output": "o.mp4", "clips": [{"src": "a.mp4", "out": "nan"}]}, "finite"),
            ({"output": "o.mp4", "clips": [{"src": "a.mp4", "in": 3, "out": 1}]}, "must be after"),
            ({"output": "o.mp4", "clips": [{"src": "a.mp4", "crop": "1:0"}]}, "crop"),
            ({"output": "o.mp4", "clips": [{"src": "a.mp4"}], "text": [{"text": "x", "at": 100}]}, "after the end"),
            ({"output": "o.mp4", "clips": [{"src": "a.mp4"}], "audio": [{"src": "music.mp3", "out": 0}]}, "must be after"),
            ({"output": "o.mp4", "clips": [{"src": "nope.mp4"}]}, "not found"),
            ({"output": "o.mp4", "clips": [{"src": "logo.png"}]}, "needs 'dur'"),
            ({"output": "o.mp4", "clips": [{"src": "music.mp3"}]}, "no video stream"),
            ({"output": "a.mp4", "clips": [{"src": "a.mp4"}]}, "must not be the same file"),
            ({"output": "o.mp3", "clips": [{"src": "a.mp4"}], "text": [{"text": "x"}]}, "not possible"),
            ({"output": "o.mp4", "clips": [{"src": "a.mp4", "out": 1}, {"src": "b.mp4", "transition": {"dur": 2}}]},
             "transition dur"),
            ({"output": "o.mp4", "clips": [{"src": "a.mp4"}, {"src": "b.mp4", "transition": {"dur": 61}}]}, "[0.04, 60]"),
        ]
        for data, msg in cases:
            with self.subTest(msg=msg):
                self.assertIn(msg, self.error(data))

    def test_output_guard_for_flags(self):
        data = {"output": "out/g.mp4", "clips": [{"src": "a.mp4", "out": 1}], "overlays": [{"src": "logo.png"}]}
        self.assertIn("must not be the same file", self.error(data, "-o", "a.mp4", cmd="render"))
        self.assertIn("must not be the same file", self.error(data, "0.5", "logo.png", cmd="frame"))

    # ---------- timeline ----------

    def test_timeline(self):
        s = self.check_json({"output": "o.mp4", "clips": [
            {"src": "a.mp4", "in": 1, "out": 5, "speed": 2},
            {"src": "b.mp4", "dur": 3, "transition": {"type": "fade", "dur": 0.5}},
            {"src": "logo.png", "dur": 2}]})
        self.assertAlmostEqual(s["duration"], 2 + 3 - 0.5 + 2)
        self.assertEqual([c["start"] for c in s["clips"]], [0, 1.5, 4.5])
        self.assertEqual(s["canvas"], "640x360@30")

    def test_canvas_rotation_and_sar(self):
        self.assertEqual(self.check_json({"output": "o.mp4", "clips": [{"src": "rot.mp4"}]})["canvas"], "360x640@30")
        self.assertEqual(self.check_json({"output": "o.mp4", "clips": [{"src": "ana.mp4"}]})["canvas"], "768x576@25")
        self.assertEqual(self.check_json({"output": "o.mp4", "clips": [{"src": "a.mp4", "crop": "9:16"}]})["canvas"],
                         "202x360@30")

    def test_init(self):
        rc, out, err = self.run_cli("init", "new.json", "a.mp4", "logo.png", "music.mp3", "--force")
        self.assertEqual(rc, 0, err)
        with open(os.path.join(self.dir, "new.json"), encoding="utf-8") as fh:
            d = json.load(fh)
        self.assertEqual([c["src"] for c in d["clips"]], ["a.mp4", "logo.png"])
        self.assertEqual(d["audio"][0]["src"], "music.mp3")
        self.assertEqual(self.run_cli("init", "new.json", "a.mp4")[0], 2)

    # ---------- render ----------

    def test_render_concat(self):
        res = self.render("concat.json", {"output": "out/concat.mp4", "clips": [
            {"src": "a.mp4", "out": 2}, {"src": "b.mp4", "in": 1, "out": 3}, {"src": "silent.mp4", "dur": 1}]})
        dur, streams = probe(res["output"])
        self.assertAlmostEqual(dur, 5, delta=0.1)
        self.assertEqual({s["codec_type"] for s in streams}, {"video", "audio"})

    def test_render_all_layers(self):
        data = {"output": "out/full.mp4", "size": "640x360", "fps": 30, "loudness": -16, "clips": [
            {"id": "intro", "src": "a.mp4", "in": 1, "out": 4, "speed": 1.5, "volume": "-3dB", "fade_in": 0.5},
            {"src": "silent.mp4", "out": 2, "transition": "fade", "fit": "cover"},
            {"src": "logo.png", "dur": 1.5, "transition": {"type": "wipeleft", "dur": 0.5}},
            {"src": "shortv.mp4", "out": 4, "crop": "9:16", "fade_out": 0.5}],
            "audio": [{"src": "music.mp3", "at": 1, "volume": "-6dB", "duck": True, "fade_in": 1, "fade_out": 1}],
            "overlays": [{"src": "logo.png", "dur": 3, "width": 32}, {"src": "b.mp4", "at": 2, "dur": 1, "pos": "bottom-left", "width": 96}],
            "text": [{"text": "Привет: 100% 'тест'", "at": 0.5, "dur": 2}],
            "subtitles": {"src": "subs.srt", "lang": "rus"}}
        if not ffmpeg_has_filter("drawtext"):
            data.pop("text")
        res = self.render("full.json", data)
        dur, streams = probe(res["output"])
        self.assertAlmostEqual(dur, 2 + 2 + 1.5 + 4 - 1.0, delta=0.1)
        self.assertIn("mov_text", [s["codec_name"] for s in streams])
        self.assertEqual(video_size(res["output"]), "640x360")
        self.assertAlmostEqual(res["loudness"]["measured"], -16, delta=2)

    def test_preview_range_with_loudness_does_not_hang(self):
        data = {"output": "out/loud.mkv", "loudness": -16, "subtitles": "subs.srt",
                "clips": [{"src": "a.mp4"}, {"src": "b.mp4", "transition": "fade"}]}
        res = self.render("loud.json", data, "--from", "4", "--to", "6", cmd="preview")
        self.assertTrue(res["output"].endswith(".preview.mp4"))
        self.assertAlmostEqual(res["duration"], 2, delta=0.1)
        _, streams = probe(res["output"])
        self.assertLessEqual(max(s.get("height") or 0 for s in streams), 480)

    def test_frame(self):
        path = self.edit("frame.json", {"output": "out/frame.mp4", "loudness": -16, "clips": [
            {"src": "a.mp4", "out": 2}, {"src": "silent.mp4", "out": 1}, {"src": "b.mp4", "out": 2}]})
        for t in ("0.5", "2.5", "4.5"):
            png = os.path.join(self.dir, "out", f"f{t}.png")
            rc, out, err = self.run_cli("frame", path, t, png)
            self.assertEqual(rc, 0, err)
            self.assertTrue(os.path.getsize(png) > 0)

    def test_video_shorter_than_audio(self):
        res = self.render("short.json", {"output": "out/short.mp4", "clips": [
            {"src": "shortv.mp4", "out": 4}, {"src": "b.mp4", "out": 2, "transition": {"dur": 1}}]})
        self.assertAlmostEqual(res["duration"], 5, delta=0.1)

    def test_audio_only(self):
        res = self.render("pod.json", {"output": "out/pod.mp3", "loudness": -16, "clips": [
            {"src": "voice.m4a", "in": 0.5}, {"src": "a.mp4", "out": 2, "speed": 0.8, "transition": {"dur": 0.5}}],
            "audio": [{"src": "music.mp3", "loop": True, "volume": 0.2, "duck": True}]})
        dur, streams = probe(res["output"])
        self.assertAlmostEqual(dur, 3.5 + 2.5 - 0.5, delta=0.15)
        self.assertEqual([s["codec_type"] for s in streams], ["audio"])

    def test_special_characters(self):
        data = {"output": "out/weird.mkv", "clips": [{"src": "a.mp4", "out": 3}],
                "overlays": [{"src": "we'ird: a,b [x]/l,o'go.png", "pos": "if(gte(t,1),100,10):min(20,main_h-overlay_h)"}]}
        if ffmpeg_has_filter("subtitles"):
            data["subtitles"] = {"src": "we'ird: a,b [x]/s:1.srt", "burn": True}
        if ffmpeg_has_filter("drawtext"):
            data["text"] = [{"text": "a:b,c'd%{pts}", "pos": "(w-text_w)/2:min(40,h/4)", "color": "#FFCC00"}]
        self.render("weird.json", data)

    def test_doctor(self):
        rc, out, err = self.run_cli("doctor")
        self.assertEqual(rc, 0, out + err)
        self.assertIn("filter concat", out)
        self.assertIn("font for text", out)

    # ---------- effect of the render ----------

    def test_loudness_target(self):
        self.assertLess(self.analyze("loudness", "a.mp4")["loudness"]["integrated_lufs"], -20)
        for target in (-16, -23):
            with self.subTest(target=target):
                res = self.render("lufs.json", {"output": f"out/lufs{target}.m4a", "loudness": target,
                                                "clips": [{"src": "a.mp4"}]})
                self.assertAlmostEqual(res["loudness"]["measured"], target, delta=1.5)
                lufs = self.analyze("loudness", res["output"])["loudness"]["integrated_lufs"]
                self.assertAlmostEqual(lufs, target, delta=1.5)

    def test_loudness_too_short_to_measure(self):
        path = self.edit("tone.json", {"output": "out/tone.m4a", "loudness": -16, "clips": [{"src": "a.mp4", "out": 0.2}]})
        rc, out, err = self.run_cli("render", path)
        self.assertEqual(rc, 0, err)
        self.assertIsNone(json.loads(out.strip().splitlines()[-1])["loudness"]["measured"])
        self.assertIn("WARNING loudness", err)

    def test_duck_lowers_music(self):
        levels = {}
        for duck in (True, False):
            res = self.render("duck.json", {"output": f"out/duck{duck}.wav", "clips": [{"src": "talk.wav"}],
                                            "audio": [{"src": "music.mp3", "duck": duck}]})
            # the music is the sound below 500 Hz: with the tone (0.5-1.5 s) and without it (3-3.9 s)
            levels[duck] = (low_band_level(res["output"], 0.5, 1.0), low_band_level(res["output"], 3.0, 0.9))
        self.assertLess(levels[True][0], levels[True][1] - 6)
        self.assertAlmostEqual(levels[False][0], levels[False][1], delta=2)

    @unittest.skipUnless(ffmpeg_has_filter("drawtext"), "this ffmpeg has no drawtext")
    def test_text_and_overlay_change_the_frame(self):
        base = {"output": "out/fx.mp4", "clips": [{"src": "a.mp4", "out": 2}]}
        variants = {"base": {}, "same": {}, "text": {"text": [{"text": "Привет, мир"}]},
                    "logo": {"overlays": [{"src": "logo.png"}]}}
        for name, extra in variants.items():
            rc, out, err = self.run_cli("frame", self.edit("fx.json", dict(base, **extra)), "1", f"out/fx-{name}.png")
            self.assertEqual(rc, 0, err)
        self.assertTrue(self.analyze("compare", "out/fx-base.png", "out/fx-same.png")["identical"])
        for a, b in (("base", "text"), ("base", "logo"), ("text", "logo")):
            with self.subTest(a=a, b=b):
                self.assertFalse(self.analyze("compare", f"out/fx-{a}.png", f"out/fx-{b}.png")["identical"])

    def test_render_rotated_anamorphic_and_vertical(self):
        cases = [({"clips": [{"src": "rot.mp4", "out": 1}]}, "360x640"),
                 ({"clips": [{"src": "ana.mp4", "out": 1}]}, "768x576"),
                 ({"clips": [{"src": "rotana.mp4", "out": 1}]}, "576x768"),
                 ({"size": "180x320", "clips": [{"src": "a.mp4", "out": 1, "crop": "9:16"}]}, "180x320"),
                 ({"size": "180x320", "fit": "cover", "clips": [{"src": "a.mp4", "out": 1}]}, "180x320")]
        for n, (data, size) in enumerate(cases):
            with self.subTest(data=data):
                res = self.render("geo.json", dict(data, output=f"out/geo{n}.mp4"))
                self.assertEqual(video_size(res["output"]), size)
                v = next(s for s in probe(res["output"])[1] if s["codec_type"] == "video")
                self.assertEqual(v.get("sample_aspect_ratio", "1:1"), "1:1")
        # the picture of the anamorphic clip fills the frame: no black bars from an incorrect aspect ratio
        self.assertEqual(self.analyze("black", "out/geo2.mp4", "--min-black", "0.1")["black"], [])

    def test_late_audio_stays_in_sync(self):
        res = self.render("late.json", {"output": "out/late.mp4", "clips": [{"src": "late.mp4"}]})
        sil = self.analyze("silence", res["output"], "--min-silence", "0.2")["silence"]
        self.assertEqual(len(sil), 1, sil)
        self.assertAlmostEqual(sil[0]["start"], 0.0, delta=0.05)
        self.assertAlmostEqual(sil[0]["end"], 0.8, delta=0.08)

    def test_many_short_clips_have_no_gaps(self):
        data = {"output": "out/many.mp4", "clips": [{"src": "a.mp4", "in": i * 0.2, "out": i * 0.2 + 0.06}
                                                    for i in range(20)]}
        want = self.check_json(data)["duration"]
        self.assertAlmostEqual(want, 20 * 2 / 30, delta=0.001)  # each clip is 2 frames at 30 fps
        res = self.render("many.json", data)
        self.assertAlmostEqual(res["duration"], want, delta=0.03)
        v = next(s for s in probe(res["output"])[1] if s["codec_type"] == "video")
        self.assertEqual(int(v["nb_frames"]), 40)
        self.assertEqual(self.analyze("silence", res["output"], "--noise", "-50dB", "--min-silence", "0.01")["silence"], [])

    def test_image_clip_with_low_fps_and_last_frame(self):
        path = self.edit("img.json", {"output": "out/img.mp4", "fps": 10, "clips": [
            {"src": "logo.png", "dur": 1}, {"src": "a.mp4", "out": 1}]})
        rc, out, err = self.run_cli("render", path)
        self.assertEqual(rc, 0, err)
        v = next(s for s in probe(os.path.join(self.dir, "out", "img.mp4"))[1] if s["codec_type"] == "video")
        self.assertEqual(int(v["nb_frames"]), 20)
        png = os.path.join(self.dir, "out", "last.png")
        rc, out, err = self.run_cli("frame", path, "1.99", png)
        self.assertEqual(rc, 0, err)
        self.assertGreater(os.path.getsize(png), 0)

    def test_extreme_speed(self):
        res = self.render("speed.json", {"output": "out/speed.wav", "clips": [
            {"src": "voice.m4a", "speed": 4}, {"src": "a.mp4", "out": 1, "speed": 0.25}]})
        self.assertAlmostEqual(res["duration"], 1 + 4, delta=0.1)

    def test_soft_subtitles_in_a_part_and_in_webm(self):
        res = self.render("subr.json", {"output": "out/subr.mkv", "subtitles": "subs.srt", "clips": [{"src": "b.mp4"}]},
                          "--from", "0.5", "--to", "2.4")
        self.assertAlmostEqual(res["duration"], 1.9, delta=0.1)
        r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "s:0", "-show_entries", "packet=pts_time",
                            "-of", "csv=p=0", res["output"]], capture_output=True, text=True, check=True, timeout=LIMIT)
        times = [float(x) for x in r.stdout.split()]
        self.assertAlmostEqual(times[0], 0.5, delta=0.05)  # 1.0 s in the file, 0.5 s after --from
        res = self.render("subw.json", {"output": "out/subs.webm", "subtitles": "subs.srt",
                                        "clips": [{"src": "b.mp4", "out": 1}]})
        self.assertLessEqual({"vp9", "opus", "webvtt"}, {s["codec_name"] for s in probe(res["output"])[1]})

    def test_hardware_encoder_without_bitrate_gives_warning(self):
        rc, out, err = self.run_cli("check", self.edit("hw.json", {
            "output": "o.mp4", "encode": {"vcodec": "h264_videotoolbox"}, "clips": [{"src": "a.mp4"}]}), "--json")
        self.assertIn(rc, (0, 1), err)  # 1: this ffmpeg has no such encoder
        self.assertTrue(any("vbitrate" in w for w in json.loads(out)["warnings"]))

    def test_missing_filters_give_clear_errors(self):
        text = self.edit("nt.json", {"output": "out/nt.mp4", "clips": [{"src": "b.mp4", "out": 1}], "text": [{"text": "x"}]})
        rc, out, err = self.run_cli("check", text, path=self.fake_path)
        self.assertEqual(rc, 1, out + err)
        self.assertIn("no filter(s) drawtext", out)
        rc, out, err = self.run_cli("render", text, path=self.fake_path)
        self.assertEqual(rc, 2, out + err)
        self.assertIn("drawtext", err)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "out", "nt.mp4")))
        subs = {"output": "out/ns.mp4", "clips": [{"src": "b.mp4", "out": 1}], "subtitles": {"src": "subs.srt", "burn": True}}
        rc, out, err = self.run_cli("render", self.edit("ns.json", subs), path=self.fake_path)
        self.assertEqual(rc, 2, out + err)
        self.assertIn("libass", err)
        self.assertIn('"burn": false', err)
        # the alternative from the error message is possible without the filters
        subs["subtitles"]["burn"] = False
        rc, out, err = self.run_cli("render", self.edit("ns.json", subs), path=self.fake_path)
        self.assertEqual(rc, 0, err)
        rc, out, err = self.run_cli("doctor", path=self.fake_path)
        self.assertIn("filter drawtext    MISSING", out)


if __name__ == "__main__":
    unittest.main()
