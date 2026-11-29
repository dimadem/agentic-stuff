"""Tests for media/scripts/media-analyze.py.

Run: python3 -m unittest discover -s media/tests -v
The tests make small media files with known silence, black parts, frozen parts and scene changes.
"""

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "scripts", "media-analyze.py")
EDIT = os.path.join(HERE, "..", "scripts", "media-edit.py")
LIMIT = 120
HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg and ffprobe are necessary")
class MediaAnalyzeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(prefix="media-analyze-test.")
        f = ["ffmpeg", "-hide_banner", "-nostdin", "-y", "-loglevel", "error"]

        def make(name, args):
            subprocess.run(f + args + [os.path.join(cls.dir, name)], check=True, timeout=LIMIT)

        # sound 0-2 s, silence 2-3.5 s, sound 3.5-5.5 s
        make("speech.wav", ["-f", "lavfi", "-i", "sine=f=440:d=2", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
                            "-f", "lavfi", "-i", "sine=f=600:d=2", "-filter_complex",
                            "[1:a]atrim=duration=1.5[s];[0:a][s][2:a]concat=n=3:v=0:a=1"])
        # black 0-1 s, moving picture 1-3 s, still picture 3-5 s: scene changes at 1 and 3
        make("vis.mp4", ["-f", "lavfi", "-i", "color=black:s=320x240:d=1", "-f", "lavfi", "-i", "testsrc2=s=320x240:d=2",
                         "-f", "lavfi", "-i", "smptebars=s=320x240:d=2", "-filter_complex",
                         "[0:v]fps=25,format=yuv420p[a];[1:v]fps=25,format=yuv420p[b];[2:v]fps=25,format=yuv420p[c];"
                         "[a][b][c]concat=n=3:v=1:a=0", "-c:v", "libx264", "-g", "50"])
        make("av.mp4", ["-i", os.path.join(cls.dir, "vis.mp4"), "-i", os.path.join(cls.dir, "speech.wav"),
                        "-c:v", "copy", "-c:a", "aac", "-shortest"])
        make("low.mp4", ["-i", os.path.join(cls.dir, "vis.mp4"), "-c:v", "libx264", "-crf", "45"])
        make("rot.mp4", ["-display_rotation", "90", "-i", os.path.join(cls.dir, "vis.mp4"), "-c", "copy"])
        make("pic.png", ["-f", "lavfi", "-i", "color=c=red:s=32x32", "-frames:v", "1"])
        # the first 2 s of vis.mp4 (the cut is at a keyframe)
        make("part.mp4", ["-i", os.path.join(cls.dir, "vis.mp4"), "-t", "2", "-c", "copy"])
        make("vis.ts", ["-i", os.path.join(cls.dir, "vis.mp4"), "-c", "copy", "-f", "mpegts"])
        make("raw.h264", ["-i", os.path.join(cls.dir, "vis.mp4"), "-c", "copy", "-bsf:v", "h264_mp4toannexb"])
        make("ana.mp4", ["-f", "lavfi", "-i", "testsrc2=s=360x288:r=25:d=1", "-vf", "setsar=16/15", "-c:v", "libx264"])
        make("anti.wav", ["-f", "lavfi", "-i", "sine=f=440:d=1", "-af", "pan=stereo|c0=c0|c1=-1*c0"])
        with open(os.path.join(cls.dir, "subs.srt"), "w", encoding="utf-8") as fh:
            fh.write("1\n00:00:00,100 --> 00:00:00,900\nПривет\n")
        # HDR (PQ) 10-bit video, two audio tracks with languages, one subtitle track
        make("hdr.mkv", ["-f", "lavfi", "-i", "testsrc2=s=160x120:r=25:d=1", "-f", "lavfi", "-i", "sine=f=440:d=1",
                         "-f", "lavfi", "-i", "sine=f=880:d=1", "-i", os.path.join(cls.dir, "subs.srt"),
                         "-map", "0", "-map", "1", "-map", "2", "-map", "3", "-c:v", "libx264", "-pix_fmt", "yuv420p10le",
                         "-vf", "setparams=color_trc=smpte2084:color_primaries=bt2020:colorspace=bt2020nc",
                         "-c:a", "aac", "-c:s", "srt", "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=rus",
                         "-metadata:s:s:0", "language=rus"])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, ignore_errors=True)

    def cli(self, *args, ok=True, script=SCRIPT, path=None):
        env = dict(os.environ, PATH=path) if path else None
        r = subprocess.run([sys.executable, script] + list(args), cwd=self.dir, capture_output=True, text=True,
                           timeout=LIMIT, stdin=subprocess.DEVNULL, env=env)
        if ok:
            self.assertEqual(r.returncode, 0, r.stderr)
            return json.loads(r.stdout)
        return r.returncode, r.stderr

    def near(self, a, b, delta=0.15):
        self.assertAlmostEqual(a, b, delta=delta)

    def test_info(self):
        d = self.cli("info", "av.mp4")
        self.near(d["duration"], 5.0)
        self.assertEqual((d["video"][0]["width"], d["video"][0]["fps"]), (320, 25.0))
        self.assertEqual(d["audio"][0]["codec"], "aac")
        r = self.cli("info", "rot.mp4")["video"][0]
        self.assertEqual((r["rotation"], r["display_width"], r["display_height"]), (90, 240, 320))
        many = self.cli("info", "av.mp4", "pic.png")
        self.assertEqual([x["image"] for x in many], [False, True])

    def test_info_hdr_tracks_and_subtitles(self):
        d = self.cli("info", "hdr.mkv")
        v = d["video"][0]
        self.assertTrue(v["hdr"])
        self.assertEqual((v["color_transfer"], v["pix_fmt"]), ("smpte2084", "yuv420p10le"))
        self.assertFalse(self.cli("info", "av.mp4")["video"][0]["hdr"])
        self.assertEqual([a["lang"] for a in d["audio"]], ["eng", "rus"])
        self.assertEqual([(s["codec"], s["lang"]) for s in d["subtitles"]], [("subrip", "rus")])

    def test_scan_audio(self):
        d = self.cli("scan", "speech.wav")
        self.assertEqual(len(d["silence"]), 1)
        self.near(d["silence"][0]["start"], 2.0)
        self.near(d["silence"][0]["end"], 3.5)
        self.assertEqual(len(d["sound"]), 2)
        self.near(d["loudness"]["integrated_lufs"], -21, 1.5)  # a sine of 1/8 of full scale
        self.near(d["loudness"]["max_volume_db"], -18, 1.0)
        self.assertIsNotNone(d["loudness"]["true_peak_dbfs"])
        self.assertIn("scenes: no video stream", d["skipped"])

    def test_scan_video(self):
        d = self.cli("scan", "vis.mp4")
        self.near(d["black"][0]["start"], 0.0)
        self.near(d["black"][0]["end"], 1.0)
        self.assertEqual([round(s["time"]) for s in d["scenes"]], [1, 3])
        self.assertTrue(any(abs(x["start"] - 3.0) < 0.2 and abs(x["end"] - 5.0) < 0.2 for x in d["freeze"]))

    def test_part_of_file(self):
        d = self.cli("silence", "av.mp4", "--from", "1", "--to", "4")
        self.near(d["duration"], 3.0)
        self.near(d["silence"][0]["start"], 1.0)
        self.near(d["silence"][0]["end"], 2.5)
        self.assertNotIn("black", d)

    def test_cuts_feed_video_edit(self):
        d = self.cli("cuts", "av.mp4", "--pad", "0.1")
        self.assertEqual(len(d["clips"]), 2)
        self.near(d["clips"][0]["out"], 2.1)
        self.near(d["clips"][1]["in"], 3.4)
        edit = os.path.join(self.dir, "edit.json")
        with open(edit, "w", encoding="utf-8") as fh:
            json.dump({"output": "out/cut.mp4", "clips": d["clips"]}, fh)
        s = self.cli("check", edit, "--json", script=EDIT)
        self.near(s["duration"], d["kept"], 0.05)

    def test_cuts_of_a_part_give_times_of_the_file(self):
        d = self.cli("cuts", "speech.wav", "--from", "1", "--pad", "0.1")
        self.near(d["clips"][0]["in"], 1.0)
        self.near(d["clips"][0]["out"], 2.1)
        self.near(d["clips"][1]["in"], 3.4)

    def test_podcast_cuts_render_change_render(self):
        d = self.cli("cuts", "speech.wav", "--pad", "0.1")
        edit = os.path.join(self.dir, "pod.json")
        data = {"output": "out/pod.m4a", "loudness": -16, "clips": d["clips"]}

        def render():
            with open(edit, "w", encoding="utf-8") as fh:
                json.dump(data, fh)
            res = self.cli("render", edit, script=EDIT)
            self.assertEqual(res["verify"], "OK", res)
            return res

        res = render()
        self.near(res["duration"], d["kept"], 0.1)
        self.near(res["loudness"]["measured"], -16, 2)
        self.assertEqual(self.cli("silence", res["output"])["silence"], [])  # the 1.5 s pause is not in the output
        first = self.cli("info", res["output"])
        self.assertEqual((first["video"], first["audio"][0]["codec"]), ([], "aac"))
        # change the edit file and render again: the second clip only, and quieter without the loudness target
        data["clips"] = [dict(d["clips"][1], volume="-12dB")]
        del data["loudness"]
        res = render()
        self.near(res["duration"], d["clips"][1]["out"] - d["clips"][1]["in"], 0.1)
        self.near(self.cli("loudness", res["output"])["loudness"]["integrated_lufs"], -21 - 12, 2)

    def test_keyframes(self):
        d = self.cli("keyframes", "vis.mp4")
        self.assertGreaterEqual(d["count"], 3)
        self.assertLessEqual(d["max_interval"], 2.05)
        # MPEG-TS starts at a time above 0; -ss counts from this start, and the times must do the same
        ts = self.cli("keyframes", "vis.ts")
        self.assertGreater(ts["start_time"], 1.0)
        self.assertLess(ts["times"][0], 0.2)
        self.assertEqual(ts["count"], d["count"])

    def test_compare(self):
        same = self.cli("compare", "vis.mp4", "vis.mp4")
        self.assertTrue(same["identical"])
        low = self.cli("compare", "vis.mp4", "low.mp4")
        self.assertFalse(low["identical"])
        self.assertGreater(low["psnr_db"], 15)
        self.assertLess(low["ssim"], 1.0)
        # a copy that stops early is not identical, although its frames are the same
        part = self.cli("compare", "vis.mp4", "part.mp4")
        self.assertFalse(part["identical"])
        self.assertIn("durations", part["warning"])
        self.assertIsNone(part["psnr_db"])
        self.assertTrue(self.cli("compare", "vis.mp4", "part.mp4", "--seconds", "2")["identical"])
        self.assertEqual(self.cli("compare", "hdr.mkv", "hdr.mkv")["pix_fmt"], "yuv420p10le")

    def test_pictures(self):
        sheet = self.cli("sheet", "vis.mp4", "-o", "out/sheet.png", "--cols", "3", "--rows", "2", "--width", "160")
        self.assertEqual(len(sheet["times"]), 6)
        wave = self.cli("wave", "speech.wav", "-o", "out/wave.png", "--size", "800x200")
        for png, w in ((sheet["output"], None), (wave["output"], 800)):
            r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=width", "-of", "csv=p=0",
                                os.path.join(self.dir, png)], capture_output=True, text=True, check=True)
            if w:
                self.assertEqual(int(r.stdout.strip()), w)

    def png_size_and_max(self, png):
        r = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-i", os.path.join(self.dir, png),
                            "-vf", "signalstats,metadata=print", "-f", "null", "-"],
                           capture_output=True, text=True, check=True, timeout=LIMIT)
        size = re.search(r"Video: png.*?, (\d+x\d+)", r.stderr).group(1)
        return size, int(re.search(r"YMAX=(\d+)", r.stderr).group(1))

    def test_sheet_keeps_the_display_aspect_ratio_and_takes_a_part(self):
        sheet = self.cli("sheet", "ana.mp4", "-o", "out/ana.png", "--cols", "1", "--rows", "1", "--width", "160")
        self.assertEqual(self.png_size_and_max(sheet["output"])[0], "160x120")  # 360x288 with SAR 16:15 is 4:3
        part = self.cli("sheet", "vis.mp4", "-o", "out/part.png", "--cols", "2", "--rows", "1", "--from", "1", "--to", "3")
        self.assertEqual(part["times"], [1.5, 2.5])

    def test_wave_shows_channels_with_opposite_phase(self):
        wave = self.cli("wave", "anti.wav", "-o", "out/anti.png", "--size", "400x100")
        self.assertGreater(self.png_size_and_max(wave["output"])[1], 128)  # the picture is not empty

    def test_output_must_not_be_a_link_to_the_input(self):
        os.symlink(os.path.join(self.dir, "speech.wav"), os.path.join(self.dir, "link.png"))
        before = os.path.getsize(os.path.join(self.dir, "speech.wav"))
        rc, err = self.cli("wave", "speech.wav", "-o", "link.png", ok=False)
        self.assertEqual(rc, 2)
        self.assertIn("must not be the input", err)
        self.assertEqual(os.path.getsize(os.path.join(self.dir, "speech.wav")), before)

    def test_file_without_duration(self):
        self.assertIsNone(self.cli("info", "raw.h264")["duration"])
        d = self.cli("black", "raw.h264", "--to", "2")
        self.near(d["black"][0]["end"], 1.0)
        self.near(self.cli("black", "raw.h264")["duration"], 5.0)

    def test_time_with_exponent(self):
        spec = importlib.util.spec_from_file_location("media_analyze", SCRIPT)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        m = mod.RX["silence_start"].search("[silencedetect @ 0x1] silence_start: 2.08333e-05")
        self.assertAlmostEqual(float(m.group(1)), 2.08333e-05)
        self.assertEqual(mod.RX["black"].search("black_start:0 black_end:1.04 black_duration:1.04").groups(), ("0", "1.04"))

    def test_missing_filters_give_clear_errors(self):
        fake = tempfile.mkdtemp(prefix="fake-ffmpeg.", dir=self.dir)
        with open(os.path.join(fake, "ffmpeg"), "w", encoding="utf-8") as fh:
            fh.write("#!/bin/sh\ncase \" $* \" in\n"
                     f"*' -filters '*) '{shutil.which('ffmpeg')}' -hide_banner -filters"
                     " | grep -v -E ' (scdet|libvmaf|drawtext) ' ;;\n"
                     f"*) exec '{shutil.which('ffmpeg')}' \"$@\" ;;\nesac\n")
        os.chmod(os.path.join(fake, "ffmpeg"), 0o755)
        path = fake + os.pathsep + os.environ["PATH"]
        for args, msg in ((("scenes", "vis.mp4"), "no scdet filter"),
                          (("compare", "vis.mp4", "low.mp4", "--vmaf"), "no libvmaf filter; remove --vmaf")):
            with self.subTest(args=args):
                rc, err = self.cli(*args, ok=False, path=path)
                self.assertEqual(rc, 2)
                self.assertIn(msg, err)
        # a sheet without drawtext has no labels, but the command is a success
        r = subprocess.run([sys.executable, SCRIPT, "sheet", "vis.mp4", "-o", "out/nolabel.png", "--cols", "2", "--rows", "1"],
                           cwd=self.dir, capture_output=True, text=True, timeout=LIMIT, env=dict(os.environ, PATH=path))
        self.assertEqual(r.returncode, 0, r.stderr)

    @unittest.skipUnless(HAVE_FFMPEG and "libvmaf" in subprocess.run(
        ["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True).stdout, "this ffmpeg has no libvmaf")
    def test_compare_vmaf(self):
        d = self.cli("compare", "vis.mp4", "low.mp4", "--vmaf")
        self.assertTrue(0 < d["vmaf"] < 100)

    def test_errors(self):
        for args, msg in ((("scan", "nope.mp4"), "not found"), (("scan", "pic.png"), "image"),
                          (("silence", "av.mp4", "--from", "99"), "after the end"),
                          (("black", "speech.wav"), "no stream"), (("wave", "vis.mp4"), "no audio"),
                          (("sheet", "av.mp4", "-o", "av.mp4"), "must not be the input")):
            with self.subTest(args=args):
                rc, err = self.cli(*args, ok=False)
                self.assertEqual(rc, 2)
                self.assertIn(msg, err)


if __name__ == "__main__":
    unittest.main()
