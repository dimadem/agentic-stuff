#!/usr/bin/env python3
"""media-edit: render a JSON edit file to one ffmpeg run.

Subcommands: init, probe, check, plan, render, frame, doctor.
Run 'media-edit.py <subcommand> --help' for the flags.
"""

import argparse
import json
import math
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".webm"}
AUDIO_EXT = {".m4a", ".mp3", ".wav", ".flac", ".opus", ".ogg", ".aac"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
SR = 48000

KEYS = {
    "project": {"output", "size", "fps", "fit", "font", "loudness", "encode",
                "clips", "audio", "overlays", "text", "subtitles", "$schema", "notes"},
    "clip": {"id", "src", "in", "out", "dur", "speed", "volume", "mute", "crop",
             "fit", "fade_in", "fade_out", "transition", "notes"},
    "transition": {"type", "dur"},
    "audio": {"id", "src", "at", "in", "out", "volume", "loop", "fade_in", "fade_out", "duck", "notes"},
    "overlay": {"id", "src", "at", "dur", "in", "pos", "width", "margin", "notes"},
    "text": {"id", "text", "at", "dur", "pos", "size", "color", "box", "font", "margin", "notes"},
    "subtitles": {"src", "burn", "lang"},
    "encode": {"vcodec", "crf", "preset", "vbitrate", "acodec", "abitrate"},
}
POS = {"top-left", "top", "top-right", "left", "center", "right",
       "bottom-left", "bottom", "bottom-right"}
MAC_FONTS = ["/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
             "/Library/Fonts/Arial Unicode.ttf",
             "/System/Library/Fonts/Supplemental/Arial.ttf",
             "/System/Library/Fonts/Helvetica.ttc"]


class EditError(Exception):
    pass


# ---------- helpers ----------

def parse_time(v, what):
    if v is None:
        return None
    if isinstance(v, bool):
        raise EditError(f"{what}: time must be seconds or [[H:]M:]S, got {v!r}")
    if isinstance(v, (int, float)):
        t = float(v)
    elif isinstance(v, str):
        s = v.strip().rstrip("s")
        try:
            parts = [float(p) for p in s.split(":")]
        except ValueError:
            raise EditError(f"{what}: bad time {v!r}; use seconds (12.5) or [[H:]M:]S (1:02.5)")
        if len(parts) > 3:
            raise EditError(f"{what}: bad time {v!r}")
        t = 0.0
        for p in parts:
            t = t * 60 + p
    else:
        raise EditError(f"{what}: bad time {v!r}")
    if not math.isfinite(t) or t < 0:
        raise EditError(f"{what}: time must be a finite number, not negative")
    return t


def fmt_time(t):
    m, s = divmod(t, 60)
    h, m = divmod(int(m), 60)
    return f"{h}:{m:02d}:{s:06.3f}" if h else f"{m}:{s:06.3f}"


def num(v, what, lo=None, hi=None):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise EditError(f"{what}: must be a number, got {v!r}")
    if (lo is not None and v < lo) or (hi is not None and v > hi):
        raise EditError(f"{what}: must be in [{lo}, {hi}], got {v}")
    return float(v)


def volume_arg(v, what):
    if isinstance(v, str) and re.fullmatch(r"[+-]?\d+(\.\d+)?dB", v.strip()):
        return v.strip()
    return f"{num(v, what, 0, 20):g}"


def check_keys(obj, kind, what):
    if not isinstance(obj, dict):
        raise EditError(f"{what}: must be an object")
    bad = set(obj) - KEYS[kind]
    if bad:
        raise EditError(f"{what}: unknown key(s) {sorted(bad)}; allowed: {sorted(KEYS[kind])}")


def q(s):
    """Escape a value for the option parser and then for the filtergraph parser."""
    s = re.sub(r"([\\':])", r"\\\1", str(s))
    return re.sub(r"([\\'\[\],;])", r"\\\1", s)


def flag(obj, key, what, default=False):
    v = obj.get(key, default)
    if not isinstance(v, bool):
        raise EditError(f"{what}.{key}: must be true or false, got {v!r}")
    return v


def split_xy(s):
    """Split 'x:y' at the colon that is not in parentheses."""
    depth = 0
    for i, ch in enumerate(s):
        depth += {"(": 1, ")": -1}.get(ch, 0)
        if ch == ":" and depth == 0:
            return s[:i].strip(), s[i + 1:].strip()
    return None


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def need_tool(name):
    if not shutil.which(name):
        raise EditError(f"{name} not found; install it: brew install ffmpeg (macOS) / apt install ffmpeg (Linux)")


_FILTERS = None


def ffmpeg_filters():
    global _FILTERS
    if _FILTERS is None:
        out = run(["ffmpeg", "-hide_banner", "-filters"]).stdout
        _FILTERS = {ln.split()[1] for ln in out.splitlines() if len(ln.split()) > 2 and "->" in ln}
    return _FILTERS


def ffmpeg_encoders():
    out = run(["ffmpeg", "-hide_banner", "-encoders"]).stdout
    return {ln.split()[1] for ln in out.splitlines() if len(ln.split()) > 1 and re.match(r"^ [VAS.][F.][S.][X.][B.][D.]", ln)}


_PROBE = {}


def probe(path):
    if path in _PROBE:
        return _PROBE[path]
    if not os.path.isfile(path):
        raise EditError(f"file not found: {path}")
    r = run(["ffprobe", "-v", "error", "-show_entries",
             "format=duration,format_name:stream=codec_type,width,height,sample_aspect_ratio,avg_frame_rate,r_frame_rate,sample_rate,channels:stream_tags=rotate:stream_side_data=rotation:stream_disposition=attached_pic",
             "-of", "json", path])
    if r.returncode != 0:
        raise EditError(f"ffprobe cannot read {path}: {r.stderr.strip()}")
    d = json.loads(r.stdout)
    fmt = d.get("format", {})
    info = {"path": path, "duration": None, "video": None, "audio": None,
            "image": os.path.splitext(path)[1].lower() in IMAGE_EXT or "_pipe" in fmt.get("format_name", "")}
    try:
        info["duration"] = float(fmt["duration"])
    except (KeyError, ValueError):
        pass
    for s in d.get("streams", []):
        if s.get("codec_type") == "video" and not info["video"] and not s.get("disposition", {}).get("attached_pic"):
            fps = 0.0
            for k in ("avg_frame_rate", "r_frame_rate"):
                try:
                    a, b = s.get(k, "0/0").split("/")
                    if float(b):
                        fps = float(a) / float(b)
                        break
                except ValueError:
                    pass
            rot = 0
            try:
                rot = int(float(s.get("tags", {}).get("rotate", 0)))
            except ValueError:
                pass
            for sd in s.get("side_data_list", []) or []:
                if "rotation" in sd:
                    rot = int(float(sd["rotation"]))
            sar = 1.0
            m = re.fullmatch(r"(\d+):(\d+)", s.get("sample_aspect_ratio", "") or "")
            if m and int(m.group(1)) and int(m.group(2)):
                sar = int(m.group(1)) / int(m.group(2))
            w, h = s.get("width") or 0, s.get("height") or 0
            # display size: ffmpeg applies the rotation on decode; the SAR is applied in the graph
            if abs(sar - 1) > 0.001:
                w = square_width(w, sar)
            if abs(rot) % 180 == 90:
                w, h = h, w
            info["video"] = {"width": w, "height": h, "fps": round(fps, 3), "sar": round(sar, 6), "rotation": rot}
        elif s.get("codec_type") == "audio" and not info["audio"]:
            info["audio"] = {"sample_rate": int(s.get("sample_rate", 0) or 0), "channels": s.get("channels")}
    if info["image"]:
        info["duration"] = None
    _PROBE[path] = info
    return info


def atempo_chain(speed):
    parts, s = [], speed
    while s > 2.0:
        parts.append(2.0)
        s /= 2.0
    while s < 0.5:
        parts.append(0.5)
        s /= 0.5
    parts.append(s)
    return ",".join(f"atempo={p:.6g}" for p in parts)


def even(n):
    return int(n) // 2 * 2


def square_width(w, sar):
    """Width in square pixels, rounded to an even number. The graph uses the same formula."""
    return int(w * sar / 2 + 0.5) * 2


def place(pos, margin, w="w", h="h", W="W", H="H"):
    """x/y expressions for a named position."""
    if pos not in POS:
        xy = split_xy(str(pos))
        if not xy or not all(xy):
            raise EditError(f"pos: use one of {sorted(POS)} or 'x:y', got {pos!r}")
        return xy
    x = {"left": f"{margin}", "right": f"{W}-{w}-{margin}"}
    y = {"top": f"{margin}", "bottom": f"{H}-{h}-{margin}"}
    cx, cy = f"({W}-{w})/2", f"({H}-{h})/2"
    parts = pos.split("-")
    if pos == "center":
        return cx, cy
    if len(parts) == 2:
        return x[parts[1]], y[parts[0]]
    if pos in ("top", "bottom"):
        return cx, y[pos]
    return x[pos], cy


# ---------- model ----------

class Project:
    def __init__(self, data, base, output=None):
        check_keys(data, "project", "project")
        self.base = base
        self.data = data
        self.warnings = []
        out = output or data.get("output")
        if not out:
            raise EditError("project: 'output' is missing (or pass -o)")
        self.output = self.path(out)
        ext = os.path.splitext(self.output)[1].lower()
        if ext in VIDEO_EXT:
            self.mode = "video"
        elif ext in AUDIO_EXT:
            self.mode = "audio"
        else:
            raise EditError(f"output: unknown extension {ext!r}; video: {sorted(VIDEO_EXT)}, audio: {sorted(AUDIO_EXT)}")
        self.ext = ext
        self.clips = self._clips(data.get("clips"))
        self._canvas()
        self.duration = self._timeline()
        self.audio = [self._audio(a, i) for i, a in enumerate(data.get("audio", []) or [])]
        if self.mode == "audio":
            for k in ("overlays", "text", "subtitles", "size", "fps"):
                if data.get(k):
                    raise EditError(f"{k}: not possible for an audio output ({ext})")
        self.overlays = [self._overlay(o, i) for i, o in enumerate(data.get("overlays", []) or [])]
        self.text = [self._text(t, i) for i, t in enumerate(data.get("text", []) or [])]
        self.subtitles = self._subtitles(data.get("subtitles"))
        self.loudness = None
        if data.get("loudness") is not None:
            self.loudness = num(data["loudness"], "loudness", -70, -5)
        enc = data.get("encode") or {}
        check_keys(enc, "encode", "encode")
        self.encode = enc
        vc = str(enc.get("vcodec", ""))
        if re.search(r"_(videotoolbox|nvenc|vaapi|qsv|amf)$", vc) and not enc.get("vbitrate"):
            self.warnings.append(f"encode: {vc} ignores 'crf' and uses a low default bitrate; set 'vbitrate', for example \"8M\"")
        self.inputs = [c["src"] for c in self.clips] + [a["src"] for a in self.audio] + [o["src"] for o in self.overlays]
        if self.subtitles:
            self.inputs.append(self.subtitles["src"])
        if getattr(self, "font", None):
            self.inputs.append(self.font)
        self.guard(self.output)

    def guard(self, path):
        """Stop if path is one of the input files."""
        for s in self.inputs:
            same = os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(s))
            if sys.platform == "darwin":
                same = same or os.path.abspath(path).lower() == os.path.abspath(s).lower()
            if same or (os.path.exists(path) and os.path.samefile(path, s)):
                raise EditError(f"output {path} must not be the same file as the input {s}")

    def path(self, p):
        if not isinstance(p, str) or not p:
            raise EditError(f"bad path {p!r}")
        p = os.path.expanduser(p)
        return p if os.path.isabs(p) else os.path.normpath(os.path.join(self.base, p))

    def _clips(self, clips):
        if not isinstance(clips, list) or not clips:
            raise EditError("clips: must be a non-empty list")
        res = []
        for i, c in enumerate(clips):
            w = f"clips[{i}]" + (f" ({c.get('id')})" if isinstance(c, dict) and c.get("id") else "")
            check_keys(c, "clip", w)
            if "src" not in c:
                raise EditError(f"{w}: 'src' is missing")
            src = self.path(c["src"])
            info = probe(src)
            r = {"i": i, "w": w, "id": c.get("id"), "src": src, "info": info}
            if info["image"]:
                if self.mode == "audio":
                    raise EditError(f"{w}: an image clip is not possible in an audio output")
                if "in" in c or "out" in c:
                    raise EditError(f"{w}: an image has no 'in'/'out'; use 'dur'")
                if "dur" not in c:
                    raise EditError(f"{w}: an image clip needs 'dur'")
                r["in"], r["len"] = 0.0, parse_time(c["dur"], w + ".dur")
            else:
                if self.mode == "video" and not info["video"]:
                    raise EditError(f"{w}: {c['src']} has no video stream; put it in 'audio' or use an audio output")
                if self.mode == "audio" and not info["audio"]:
                    raise EditError(f"{w}: {c['src']} has no audio stream")
                full = info["duration"] or 0.0
                t_in = parse_time(c.get("in", 0), w + ".in")
                t_out = parse_time(c.get("out"), w + ".out")
                if "dur" in c:
                    if "out" in c:
                        raise EditError(f"{w}: use 'out' or 'dur', not both")
                    t_out = t_in + parse_time(c["dur"], w + ".dur")
                if t_out is None:
                    t_out = full
                if t_in >= full:
                    raise EditError(f"{w}: in={fmt_time(t_in)} is after the end of the file ({fmt_time(full)})")
                if t_out > full + 0.05:
                    self.warnings.append(f"{w}: out={fmt_time(t_out)} is after the end of the file; cut to {fmt_time(full)}")
                    t_out = full
                if t_out <= t_in:
                    raise EditError(f"{w}: 'out' must be after 'in'")
                r["in"], r["len"] = t_in, t_out - t_in
            r["speed"] = num(c.get("speed", 1), w + ".speed", 0.1, 100)
            r["dur"] = r["len"] / r["speed"]
            r["volume"] = volume_arg(c["volume"], w + ".volume") if "volume" in c else None
            r["mute"] = flag(c, "mute", w) or (self.mode == "video" and not info["audio"])
            r["crop"] = c.get("crop")
            r["fit"] = c.get("fit")
            for k in ("fade_in", "fade_out"):
                r[k] = num(c.get(k, 0), f"{w}.{k}", 0)
            if r["fade_in"] + r["fade_out"] > r["dur"]:
                raise EditError(f"{w}: fade_in + fade_out is longer than the clip")
            t = c.get("transition")
            if t is not None:
                if i == 0:
                    raise EditError(f"{w}: the first clip cannot have a transition")
                if isinstance(t, str):
                    t = {"type": t}
                check_keys(t, "transition", w + ".transition")
                t = {"type": t.get("type", "fade"), "dur": num(t.get("dur", 0.5), w + ".transition.dur", 0.04, 60)}
            r["transition"] = t
            res.append(r)
        return res

    def _canvas(self):
        d = self.data
        self.fit = d.get("fit", "contain")
        if self.fit not in ("contain", "cover"):
            raise EditError("fit: use 'contain' or 'cover'")
        for c in self.clips:
            if c["fit"] not in (None, "contain", "cover"):
                raise EditError(f"{c['w']}: fit: use 'contain' or 'cover'")
            cr = c["crop"]
            if cr is not None:
                if self.mode == "audio":
                    raise EditError(f"{c['w']}: crop is not possible in an audio output")
                ok = isinstance(cr, str) and re.fullmatch(r"\d+:\d+(:\d+:\d+)?", cr)
                if not ok or 0 in [int(x) for x in cr.split(":")[:2]]:
                    raise EditError(f"{c['w']}: crop: use 'W:H' aspect (9:16) or 'w:h:x:y' pixels, all sizes above 0")
        if self.mode != "video":
            return
        first = next((c for c in self.clips if c["info"]["video"]), None)
        if d.get("size"):
            m = re.fullmatch(r"(\d+)x(\d+)", str(d["size"]))
            if not m:
                raise EditError("size: use WIDTHxHEIGHT, for example 1920x1080")
            self.W, self.H = even(int(m.group(1))), even(int(m.group(2)))
            if self.W < 2 or self.H < 2:
                raise EditError("size: width and height must be 2 or more")
        else:
            v = first["info"]["video"]
            w, h = v["width"], v["height"]
            cr = first["crop"]
            if isinstance(cr, str) and re.fullmatch(r"\d+:\d+", cr):
                a = [int(x) for x in cr.split(":")]
                ar = a[0] / a[1]
                w, h = (h * ar, h) if w / h > ar else (w, w / ar)
            elif isinstance(cr, str) and re.fullmatch(r"\d+:\d+:\d+:\d+", cr):
                w, h = [int(x) for x in cr.split(":")[:2]]
            self.W, self.H = even(w), even(h)
        if d.get("fps"):
            self.fps = num(d["fps"], "fps", 1, 240)
        else:
            f = first["info"]["video"]["fps"] if first else 0
            self.fps = f if 1 <= f <= 240 else 30.0
        # Each clip gets a full number of frames. If not, the sound of a clip is shorter than its
        # picture, and each cut adds a short silence and moves the next clips.
        for c in self.clips:
            c["frames"] = max(1, round(c["dur"] * self.fps))
            c["dur"] = c["frames"] / self.fps
            c["len"] = c["dur"] * c["speed"]
            if c["transition"]:
                c["transition"]["dur"] = max(1, round(c["transition"]["dur"] * self.fps)) / self.fps
        self.font = d.get("font")
        if self.font:
            self.font = self.path(self.font)
        elif sys.platform == "darwin":
            self.font = next((f for f in MAC_FONTS if os.path.isfile(f)), None)

    def _timeline(self):
        t = 0.0
        for c in self.clips:
            tr = c["transition"]
            if tr:
                prev = self.clips[c["i"] - 1]
                if tr["dur"] >= min(prev["dur"], c["dur"]):
                    raise EditError(f"{c['w']}: transition dur must be shorter than this clip and the clip before it")
                t -= tr["dur"]
            c["at"] = t
            t += c["dur"]
        return t

    def _audio(self, a, i):
        w = f"audio[{i}]" + (f" ({a.get('id')})" if isinstance(a, dict) and a.get("id") else "")
        check_keys(a, "audio", w)
        if "src" not in a:
            raise EditError(f"{w}: 'src' is missing")
        src = self.path(a["src"])
        info = probe(src)
        if not info["audio"]:
            raise EditError(f"{w}: {a['src']} has no audio stream")
        at = parse_time(a.get("at", 0), w + ".at")
        if at >= self.duration:
            raise EditError(f"{w}: at={fmt_time(at)} is after the end of the edit ({fmt_time(self.duration)})")
        loop = flag(a, "loop", w)
        if loop and ("in" in a or "out" in a):
            raise EditError(f"{w}: 'loop' repeats the full file; remove 'in'/'out'")
        full = info["duration"] or 0.0
        t_in = parse_time(a.get("in", 0), w + ".in")
        t_out = parse_time(a.get("out"), w + ".out")
        if t_out is None:
            t_out = full
        if t_in >= full:
            raise EditError(f"{w}: in={fmt_time(t_in)} is after the end of the file ({fmt_time(full)})")
        if t_out > full + 0.05:
            self.warnings.append(f"{w}: out={fmt_time(t_out)} is after the end of the file; cut to {fmt_time(full)}")
            t_out = full
        if t_out <= t_in:
            raise EditError(f"{w}: 'out' must be after 'in'")
        ln = self.duration - at if loop else min(t_out - t_in, self.duration - at)
        r = {"w": w, "src": src, "at": at, "in": t_in, "len": ln, "loop": loop,
             "volume": volume_arg(a["volume"], w + ".volume") if "volume" in a else None,
             "fade_in": num(a.get("fade_in", 0), w + ".fade_in", 0),
             "fade_out": num(a.get("fade_out", 0), w + ".fade_out", 0),
             "duck": flag(a, "duck", w)}
        if r["fade_in"] + r["fade_out"] > ln:
            raise EditError(f"{w}: fade_in + fade_out is longer than the track ({ln:.2f}s)")
        return r

    def _overlay(self, o, i):
        w = f"overlays[{i}]"
        check_keys(o, "overlay", w)
        if "src" not in o:
            raise EditError(f"{w}: 'src' is missing")
        src = self.path(o["src"])
        info = probe(src)
        if not info["video"]:
            raise EditError(f"{w}: {o['src']} has no picture")
        at = parse_time(o.get("at", 0), w + ".at")
        if at >= self.duration:
            raise EditError(f"{w}: at={fmt_time(at)} is after the end of the edit ({fmt_time(self.duration)})")
        o_in = parse_time(o.get("in", 0), w + ".in")
        if info["image"] and "in" in o:
            raise EditError(f"{w}: an image has no 'in'")
        if not info["image"] and o_in >= (info["duration"] or 0):
            raise EditError(f"{w}: in={fmt_time(o_in)} is after the end of the file")
        dur = parse_time(o.get("dur"), w + ".dur")
        if not info["image"]:
            rest = (info["duration"] or 0) - o_in
            dur = rest if dur is None else min(dur, rest)
        elif dur is None:
            dur = self.duration - at
        dur = min(dur, self.duration - at)
        if dur <= 0:
            raise EditError(f"{w}: the overlay starts after the end of the edit")
        m = num(o.get("margin", 24), w + ".margin", 0)
        place(o.get("pos", "top-right"), m)
        return {"w": w, "src": src, "info": info, "at": at, "dur": dur,
                "in": parse_time(o.get("in", 0), w + ".in"), "pos": o.get("pos", "top-right"),
                "width": int(num(o["width"], w + ".width", 2)) if "width" in o else None, "margin": m}

    def _text(self, t, i):
        w = f"text[{i}]"
        check_keys(t, "text", w)
        if not isinstance(t.get("text"), str) or not t["text"]:
            raise EditError(f"{w}: 'text' must be a non-empty string")
        at = parse_time(t.get("at", 0), w + ".at")
        if at >= self.duration:
            raise EditError(f"{w}: at={fmt_time(at)} is after the end of the edit ({fmt_time(self.duration)})")
        dur = parse_time(t.get("dur"), w + ".dur")
        if dur is None:
            dur = self.duration - at
        dur = min(dur, self.duration - at)
        m = num(t.get("margin", 48), w + ".margin", 0)
        place(t.get("pos", "bottom"), m)
        font = self.path(t["font"]) if t.get("font") else self.font
        if font and not os.path.isfile(font):
            raise EditError(f"{w}: font file not found: {font}")
        return {"w": w, "text": t["text"], "at": at, "dur": dur, "pos": t.get("pos", "bottom"), "margin": m,
                "size": int(num(t.get("size", max(24, self.H // 18)), w + ".size", 4)),
                "color": str(t.get("color", "white")), "box": flag(t, "box", w, True), "font": font}

    def _subtitles(self, s):
        if not s:
            return None
        if isinstance(s, str):
            s = {"src": s}
        check_keys(s, "subtitles", "subtitles")
        src = self.path(s["src"])
        if not os.path.isfile(src):
            raise EditError(f"subtitles: file not found: {src}")
        return {"src": src, "burn": flag(s, "burn", "subtitles"), "lang": s.get("lang")}

    # ---------- checks ----------

    def needed_filters(self):
        need = {"concat"} if len(self.clips) > 1 else set()
        if any(c["transition"] for c in self.clips):
            need |= {"xfade", "acrossfade"} if self.mode == "video" else {"acrossfade"}
        if any(c["speed"] != 1 for c in self.clips):
            need.add("atempo")
        if any(a["duck"] for a in self.audio):
            need.add("sidechaincompress")
        if self.audio:
            need.add("amix")
        if self.text:
            need.add("drawtext")
        if self.subtitles and self.subtitles["burn"]:
            need.add("subtitles")
        if self.loudness is not None:
            need.add("loudnorm")
        return need

    def preflight(self):
        missing = sorted(self.needed_filters() - ffmpeg_filters())
        if missing:
            hint = {"drawtext": "this ffmpeg has no libfreetype; remove 'text' or install a full build",
                    "subtitles": "this ffmpeg has no libass (Homebrew build); set \"burn\": false for soft subtitles"}
            raise EditError("this ffmpeg build has no filter(s) " + ", ".join(missing) + ". "
                            + " ".join(hint.get(m, "") for m in missing).strip())
        args = self.codec_args(False, self.ext)
        if self.subtitles and not self.subtitles["burn"]:
            args += ["-c:s", self.sub_codec(self.ext)]
        enc = ffmpeg_encoders()
        bad = [args[i + 1] for i, a in enumerate(args) if a in ("-c:v", "-c:a", "-c:s") and args[i + 1] not in enc]
        if bad:
            raise EditError("this ffmpeg build has no encoder(s) " + ", ".join(bad) + "; change 'encode' or the output extension")

    # ---------- graph ----------

    @staticmethod
    def sub_codec(ext):
        return {".mkv": "srt", ".webm": "webvtt"}.get(ext, "mov_text")

    def build(self, preview=False, frame=None, ext=None, loudnorm=True, start=0.0):
        """Return the ffmpeg argv without the output file. frame=(time, png) gives a full argv for one PNG.

        start is the output time where a part (--from) starts; the subtitle track moves with it.
        """
        args, graph = [], []
        n_in = 0
        tmp = self.tmpdir = tempfile.mkdtemp(prefix="media-edit.")

        def add_input(opts, path):
            nonlocal n_in
            args.extend(opts + ["-i", path])
            n_in += 1
            return n_in - 1

        V = self.mode == "video"
        vl, al = [], []
        for c in self.clips:
            i, S, D = c["i"], c["speed"], c["dur"]
            if c["info"]["image"]:
                k = add_input([], c["src"])
            else:
                k = add_input(["-ss", f"{c['in']:.6f}", "-t", f"{c['len']:.6f}"], c["src"])
            if V:
                f = []
                vi = c["info"]["video"]
                sar = vi["sar"] if vi else 1
                if abs(sar - 1) > 0.001:
                    # ffmpeg turns the frame before the graph; then the long pixel side is the height
                    if abs(vi["rotation"]) % 180 == 90:
                        f.append(f"scale=w=iw:h=trunc(ih*{sar:.6f}/2+0.5)*2")
                    else:
                        f.append(f"scale=w=trunc(iw*{sar:.6f}/2+0.5)*2:h=ih")
                cr = c["crop"]
                if cr:
                    if isinstance(cr, str) and re.fullmatch(r"\d+:\d+", cr):
                        a, b = (int(x) for x in cr.split(":"))
                        r = a / b
                        f.append(f"crop=w='min(iw,ih*{r:.6f})':h='min(ih,iw/{r:.6f})'")
                    elif isinstance(cr, str) and re.fullmatch(r"\d+:\d+:\d+:\d+", cr):
                        f.append(f"crop={cr}")
                    else:
                        raise EditError(f"{c['w']}: crop: use 'W:H' aspect (9:16) or 'w:h:x:y' pixels")
                fit = c["fit"] or self.fit
                if fit == "contain":
                    f.append(f"scale={self.W}:{self.H}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                             f"pad={self.W}:{self.H}:(ow-iw)/2:(oh-ih)/2:color=black")
                else:
                    f.append(f"scale={self.W}:{self.H}:force_original_aspect_ratio=increase,crop={self.W}:{self.H}")
                f.append("setsar=1")
                # Time 0 is the 'in' point for the picture and the sound. Do not move each stream to its
                # first frame (PTS-STARTPTS): a stream that starts late must stay late.
                if S != 1:
                    f.append(f"setpts=PTS/{S:.6g}")
                # tpad comes before fps: fps can drop the one frame of an image
                f.append(f"tpad=stop_mode=clone:stop_duration={D + 1:.6f}")
                f.append(f"fps={self.fps:g}:start_time=0,format=yuv420p")
                f.append(f"trim=end_frame={c['frames']}")
                if c["fade_in"]:
                    f.append(f"fade=t=in:st=0:d={c['fade_in']:g}")
                if c["fade_out"]:
                    f.append(f"fade=t=out:st={D - c['fade_out']:.6f}:d={c['fade_out']:g}")
                f.append("settb=AVTB")
                graph.append(f"[{k}:v]" + ",".join(f) + f"[v{i}]")
                vl.append(f"[v{i}]")
            if c["mute"]:
                a = [f"anullsrc=r={SR}:cl=stereo", f"atrim=duration={D:.6f}"]
                graph.append(",".join(a) + f"[a{i}]")
            else:
                a = [f"aformat=sample_fmts=fltp:sample_rates={SR}:channel_layouts=stereo",
                     "aresample=async=1:first_pts=0"]
                if S != 1:
                    a.append(atempo_chain(S))
                if c["volume"]:
                    a.append(f"volume={c['volume']}")
                a += ["apad", f"atrim=duration={D:.6f}"]
                if c["fade_in"]:
                    a.append(f"afade=t=in:st=0:d={c['fade_in']:g}")
                if c["fade_out"]:
                    a.append(f"afade=t=out:st={D - c['fade_out']:.6f}:d={c['fade_out']:g}")
                graph.append(f"[{k}:a]" + ",".join(a) + f"[a{i}]")
            al.append(f"[a{i}]")

        # join clips
        n = len(self.clips)
        if n == 1:
            vcur, acur = (vl[0] if V else None), al[0]
        elif not any(c["transition"] for c in self.clips):
            if V:
                graph.append("".join(v + a for v, a in zip(vl, al)) + f"concat=n={n}:v=1:a=1[vj][aj]")
                vcur = "[vj]"
            else:
                graph.append("".join(al) + f"concat=n={n}:v=0:a=1[aj]")
                vcur = None
            acur = "[aj]"
        else:
            vcur, acur, length = (vl[0] if V else None), al[0], self.clips[0]["dur"]
            for c in self.clips[1:]:
                i, tr = c["i"], c["transition"]
                if tr:
                    if V:
                        graph.append(f"{vcur}{vl[i]}xfade=transition={tr['type']}:duration={tr['dur']:g}:offset={length - tr['dur']:.6f}[vj{i}]")
                    graph.append(f"{acur}{al[i]}acrossfade=d={tr['dur']:g}[aj{i}]")
                    length += c["dur"] - tr["dur"]
                else:
                    if V:
                        graph.append(f"{vcur}{acur}{vl[i]}{al[i]}concat=n=2:v=1:a=1[vj{i}][aj{i}]")
                    else:
                        graph.append(f"{acur}{al[i]}concat=n=2:v=0:a=1[aj{i}]")
                    length += c["dur"]
                vcur, acur = (f"[vj{i}]" if V else None), f"[aj{i}]"

        # video layers
        if V:
            for j, o in enumerate(self.overlays):
                if o["info"]["image"]:
                    k = add_input([], o["src"])
                    src = f"[{k}:v]" + (f"scale={o['width']}:-2," if o["width"] else "") + "format=rgba"
                else:
                    k = add_input(["-ss", f"{o['in']:.6f}", "-t", f"{o['dur']:.6f}"], o["src"])
                    src = (f"[{k}:v]" + (f"scale={o['width']}:-2," if o["width"] else "")
                           + f"setpts=PTS-STARTPTS+{o['at']:.6f}/TB")
                x, y = place(o["pos"], f"{o['margin']:g}", w="overlay_w", h="overlay_h", W="main_w", H="main_h")
                graph.append(f"{src}[ov{j}]")
                eof = "repeat" if o["info"]["image"] else "pass"
                graph.append(f"{vcur}[ov{j}]overlay=x={q(x)}:y={q(y)}:eof_action={eof}:eval=frame:"
                             f"enable='between(t,{o['at']:.6f},{o['at'] + o['dur']:.6f})'[vo{j}]")
                vcur = f"[vo{j}]"
            chain = []
            for j, t in enumerate(self.text):
                tf = os.path.join(tmp, f"text{j}.txt")
                with open(tf, "w", encoding="utf-8") as fh:
                    fh.write(t["text"])
                x, y = place(t["pos"], f"{t['margin']:g}", w="text_w", h="text_h", W="w", H="h")
                opt = [f"textfile={q(tf)}", "expansion=none", f"fontsize={t['size']}", f"fontcolor={q(t['color'])}",
                       f"x={q(x)}", f"y={q(y)}", f"enable='between(t,{t['at']:.6f},{t['at'] + t['dur']:.6f})'"]
                if t["font"]:
                    opt.insert(1, f"fontfile={q(t['font'])}")
                if t["box"]:
                    opt += ["box=1", "boxcolor=black@0.5", f"boxborderw={max(4, t['size'] // 4)}"]
                chain.append("drawtext=" + ":".join(opt))
            if self.subtitles and self.subtitles["burn"]:
                chain.append(f"subtitles=filename={q(self.subtitles['src'])}")
            if preview:
                chain.append("scale=-2:'min(480,ih)'")
            chain.append("format=yuv420p")
            graph.append(vcur + ",".join(chain) + "[vout]")

        # audio layers
        if self.audio:
            ducks = [a for a in self.audio if a["duck"]]
            mix = [acur]
            if ducks:
                graph.append(f"{acur}asplit={len(ducks) + 1}[amain]" + "".join(f"[sc{j}]" for j in range(len(ducks))))
                mix = ["[amain]"]
            dj = 0
            for j, a in enumerate(self.audio):
                if a["loop"]:
                    k = add_input(["-stream_loop", "-1"], a["src"])
                else:
                    k = add_input(["-ss", f"{a['in']:.6f}", "-t", f"{a['len']:.6f}"], a["src"])
                f = [f"aformat=sample_fmts=fltp:sample_rates={SR}:channel_layouts=stereo", "asetpts=PTS-STARTPTS",
                     f"atrim=duration={a['len']:.6f}"]
                if a["volume"]:
                    f.append(f"volume={a['volume']}")
                if a["fade_in"]:
                    f.append(f"afade=t=in:st=0:d={a['fade_in']:g}")
                if a["fade_out"]:
                    f.append(f"afade=t=out:st={a['len'] - a['fade_out']:.6f}:d={a['fade_out']:g}")
                if a["at"]:
                    f.append(f"adelay=delays={round(a['at'] * 1000)}:all=1")
                graph.append(f"[{k}:a]" + ",".join(f) + f"[m{j}]")
                lab = f"[m{j}]"
                if a["duck"]:
                    graph.append(f"{lab}[sc{dj}]sidechaincompress=threshold=0.02:ratio=8:attack=20:release=400[md{j}]")
                    lab, dj = f"[md{j}]", dj + 1
                mix.append(lab)
            graph.append("".join(mix) + f"amix=inputs={len(mix)}:duration=first:dropout_transition=0:normalize=0[amix]")
            acur = "[amix]"
        fa = []
        # loudnorm reads ahead; an output that stops early (frame, --from/--to) makes ffmpeg hang
        if self.loudness is not None and loudnorm and not frame:
            fa.append(f"loudnorm=I={self.loudness:g}:TP=-1.5:LRA=11")
        fa.append(f"aresample={SR}")
        if len(fa) > 1:
            # loudnorm writes time stamps that go back if its input frames have different sizes
            fa.append("asetpts=N/SR/TB")
        graph.append(acur + ",".join(fa) + "[aout]")

        cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-y", "-loglevel", "warning", "-stats"] + args
        if frame:
            t, png = frame
            graph[-1] = graph[-1].rsplit("[aout]", 1)[0] + ",anullsink"
            # the frame that is on screen at t; half a frame before it, because -ss drops earlier frames
            k = min(int(t * self.fps + 1e-6), max(0, round(self.duration * self.fps) - 1))
            return cmd + ["-filter_complex", ";".join(graph), "-map", "[vout]", "-ss", f"{max(0.0, (k - 0.5) / self.fps):.6f}",
                          "-frames:v", "1", "-update", "1", png]
        sub_in = None
        if self.subtitles and not self.subtitles["burn"]:
            sub_in = n_in
            cmd += (["-ss", f"{start:.6f}"] if start else []) + ["-i", self.subtitles["src"]]
        cmd += ["-filter_complex", ";".join(graph)]
        if V:
            cmd += ["-map", "[vout]"]
        cmd += ["-map", "[aout]"]
        if sub_in is not None:
            cmd += ["-map", f"{sub_in}:s:0", "-c:s", self.sub_codec(ext or self.ext)]
            if self.subtitles["lang"]:
                cmd += ["-metadata:s:s:0", f"language={self.subtitles['lang']}"]
        cmd += self.codec_args(preview, ext or self.ext)
        cmd += ["-t", f"{self.duration:.6f}"]
        return cmd

    def codec_args(self, preview, ext):
        e = self.encode
        if self.mode == "audio":
            ac = e.get("acodec") or {".m4a": "aac", ".aac": "aac", ".mp3": "libmp3lame", ".wav": "pcm_s16le",
                                     ".flac": "flac", ".opus": "libopus", ".ogg": "libopus"}[ext]
            out = ["-c:a", ac]
            if e.get("abitrate"):
                out += ["-b:a", str(e["abitrate"])]
            elif ac == "libmp3lame":
                out += ["-q:a", "2"]
            elif ac in ("aac", "libopus"):
                out += ["-b:a", "192k" if ac == "aac" else "128k"]
            return out
        webm = ext == ".webm"
        if preview:
            vc = "libvpx-vp9" if webm else "libx264"
            out = ["-c:v", vc] + (["-crf", "40", "-b:v", "0", "-deadline", "realtime", "-cpu-used", "8"] if webm
                                  else ["-preset", "ultrafast", "-crf", "30"])
        else:
            vc = e.get("vcodec") or ("libvpx-vp9" if webm else "libx264")
            out = ["-c:v", vc]
            if e.get("vbitrate"):
                out += ["-b:v", str(e["vbitrate"])]
            elif vc == "libvpx-vp9":
                out += ["-crf", str(e.get("crf", 32)), "-b:v", "0"]
            elif vc in ("libx264", "libx265", "libsvtav1"):
                out += ["-crf", str(e.get("crf", {"libx264": 20, "libx265": 24, "libsvtav1": 32}[vc]))]
            if e.get("preset") and vc in ("libx264", "libx265", "libsvtav1"):
                out += ["-preset", str(e["preset"])]
            if ("265" in vc or "hevc" in vc) and ext in (".mp4", ".mov", ".m4v"):
                out += ["-tag:v", "hvc1"]
        ac = e.get("acodec") or ("libopus" if webm else "aac")
        out += ["-c:a", ac, "-b:a", str(e.get("abitrate", "128k" if webm else "192k"))]
        if ext in (".mp4", ".mov", ".m4v"):
            out += ["-movflags", "+faststart"]
        return out

    def cleanup(self):
        if getattr(self, "tmpdir", None):
            shutil.rmtree(self.tmpdir, ignore_errors=True)

    # ---------- report ----------

    def summary(self):
        s = {"output": self.output, "mode": self.mode, "duration": round(self.duration, 3)}
        if self.mode == "video":
            s["canvas"] = f"{self.W}x{self.H}@{self.fps:g}"
        s["clips"] = [{"n": c["i"], "id": c["id"], "src": os.path.relpath(c["src"], self.base),
                       "in": round(c["in"], 3), "out": round(c["in"] + c["len"], 3), "speed": c["speed"],
                       "start": round(c["at"], 3), "end": round(c["at"] + c["dur"], 3)} for c in self.clips]
        s["audio"] = [{"src": os.path.relpath(a["src"], self.base), "start": round(a["at"], 3),
                       "end": round(a["at"] + a["len"], 3), "duck": a["duck"]} for a in self.audio]
        s["overlays"] = [{"src": os.path.relpath(o["src"], self.base), "start": round(o["at"], 3),
                          "end": round(o["at"] + o["dur"], 3)} for o in self.overlays]
        s["text"] = [{"text": t["text"], "start": round(t["at"], 3), "end": round(t["at"] + t["dur"], 3)} for t in self.text]
        if self.subtitles:
            s["subtitles"] = {"src": os.path.relpath(self.subtitles["src"], self.base), "burn": self.subtitles["burn"]}
        s["warnings"] = self.warnings
        return s

    def table(self):
        L = [f"output   {os.path.relpath(self.output)}  ({self.mode}"
             + (f", {self.W}x{self.H}@{self.fps:g}" if self.mode == "video" else "") + ")",
             f"duration {fmt_time(self.duration)}", "",
             f"{'#':>2}  {'id':<10} {'src':<24} {'in':>10} {'out':>10} {'speed':>5}  timeline"]
        for c in self.clips:
            tr = f"  [{c['transition']['type']} {c['transition']['dur']:g}s]" if c["transition"] else ""
            L.append(f"{c['i']:>2}  {str(c['id'] or '-'):<10} {os.path.relpath(c['src'], self.base)[-24:]:<24} "
                     f"{fmt_time(c['in']):>10} {fmt_time(c['in'] + c['len']):>10} {c['speed']:>5g}  "
                     f"{fmt_time(c['at'])} - {fmt_time(c['at'] + c['dur'])}{tr}")
        for name, items in (("audio", self.audio), ("overlays", self.overlays), ("text", self.text)):
            for x in items:
                label = x.get("text") or os.path.relpath(x["src"], self.base)
                end = x["at"] + (x["len"] if name == "audio" else x["dur"])
                extra = "  duck" if x.get("duck") else ""
                L.append(f"{name:<9}{label[:34]!r:<36} {fmt_time(x['at'])} - {fmt_time(end)}{extra}")
        if self.subtitles:
            L.append(f"subtitles {os.path.relpath(self.subtitles['src'], self.base)} ({'burn' if self.subtitles['burn'] else 'soft'})")
        for w in self.warnings:
            L.append("WARNING  " + w)
        return "\n".join(L)


# ---------- commands ----------

def load(args):
    need_tool("ffmpeg")
    need_tool("ffprobe")
    path = os.path.abspath(args.edit)
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        raise EditError(f"edit file not found: {args.edit}")
    except json.JSONDecodeError as e:
        raise EditError(f"{args.edit}: JSON error at line {e.lineno} column {e.colno}: {e.msg}")
    return Project(data, os.path.dirname(path), getattr(args, "output", None))


def av_duration(path, fallback):
    """Duration of the picture and the sound. A subtitle that ends later does not count."""
    r = run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
             "stream=duration:stream_tags=DURATION", "-of", "json", path])
    try:
        s = json.loads(r.stdout)["streams"][0]
        if s.get("duration") not in (None, "N/A"):
            return float(s["duration"])
        return parse_time(s["tags"]["DURATION"], "duration")
    except (ValueError, KeyError, IndexError, EditError):
        return fallback


def verify(path, expect, mode):
    info = probe(path)
    _PROBE.pop(path, None)
    got = av_duration(path, info["duration"] or 0)
    problems = []
    if abs(got - expect) > 0.25:
        problems.append(f"duration {got:.3f}s, expected {expect:.3f}s")
    if mode == "video" and not info["video"]:
        problems.append("no video stream")
    if not info["audio"]:
        problems.append("no audio stream")
    return got, problems


def measure_lufs(path):
    """Integrated loudness of the first audio stream, or None if ffmpeg cannot measure it."""
    r = run(["ffmpeg", "-hide_banner", "-nostdin", "-nostats", "-i", path, "-map", "0:a:0", "-af", "ebur128",
             "-f", "null", "-"])
    m = re.search(r"I:\s+(-?[\d.]+) LUFS", r.stderr[r.stderr.rfind("Summary:"):]) if "Summary:" in r.stderr else None
    v = float(m.group(1)) if m else None
    return v if v is not None and v > -69 else None


def run_ffmpeg(cmd):
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL)
    try:
        rc = proc.wait()
    except BaseException:
        proc.kill()
        proc.wait()
        raise
    r = subprocess.CompletedProcess(cmd, rc)
    if r.returncode != 0:
        raise EditError(f"ffmpeg failed with exit code {r.returncode}; run 'plan' and read the filtergraph")


def cmd_render(args, preview=False):
    p = load(args)
    p.preflight()
    out = p.output
    if preview:
        stem, ext = os.path.splitext(out)
        if p.mode == "video":
            ext = ".webm" if ext == ".webm" else ".mp4"
        out = args.output or f"{stem}.preview{ext}"
        if p.mode == "video" and not out.endswith((".mp4", ".webm")):
            out = os.path.splitext(out)[0] + ".mp4"
    p.guard(out)
    ext = os.path.splitext(out)[1].lower()
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    fd, part = tempfile.mkstemp(prefix=".media-edit.", suffix=ext, dir=os.path.dirname(os.path.abspath(out)))
    os.close(fd)
    try:
        ranged = args.start is not None or args.end is not None
        cmd = p.build(preview=preview, ext=ext, loudnorm=not ranged, start=parse_time(args.start, "--from") or 0.0)
        if ranged and p.loudness is not None:
            print("WARNING loudness is not applied to a part (--from/--to); render the full edit for it", file=sys.stderr)
        rng = []
        expect = p.duration
        if args.start is not None or args.end is not None:
            a = parse_time(args.start, "--from") or 0.0
            b = parse_time(args.end, "--to") if args.end is not None else p.duration
            b = min(b, p.duration)
            if b <= a:
                raise EditError("--to must be after --from")
            rng, expect = ["-ss", f"{a:.6f}", "-to", f"{b:.6f}"], b - a
            cmd = cmd[:-2]
        cmd += rng + [part]
        for w in p.warnings:
            print("WARNING " + w, file=sys.stderr)
        run_ffmpeg(cmd)
        os.replace(part, out)
    finally:
        p.cleanup()
        if os.path.exists(part):
            os.remove(part)
    got, problems = verify(out, expect, p.mode)
    res = {"output": out, "duration": round(got, 3), "expected": round(expect, 3)}
    if p.loudness is not None and not ranged:
        lufs = measure_lufs(out)
        res["loudness"] = {"target": p.loudness, "measured": lufs}
        if lufs is None:
            print("WARNING loudness: the output is too short or too quiet to measure", file=sys.stderr)
        elif abs(lufs - p.loudness) > 2:
            print(f"WARNING loudness: measured {lufs:g} LUFS, target {p.loudness:g} LUFS; "
                  "change 'volume' of the clips or use two-pass loudnorm (ffmpeg-cli skill)", file=sys.stderr)
    res["verify"] = "OK" if not problems else "PROBLEM: " + "; ".join(problems)
    print(json.dumps(res, ensure_ascii=False))
    return 0 if not problems else 3


def cmd_frame(args):
    p = load(args)
    if p.mode != "video":
        raise EditError("frame: the output is audio")
    p.preflight()
    t = parse_time(args.time, "time")
    if t >= p.duration:
        raise EditError(f"time {fmt_time(t)} is after the end ({fmt_time(p.duration)})")
    out = args.png or os.path.splitext(p.output)[0] + f".frame-{t:g}.png"
    if not out.lower().endswith(".png"):
        raise EditError("frame: the file name must end with .png")
    p.guard(out)
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    if os.path.exists(out):
        os.remove(out)
    try:
        run_ffmpeg(p.build(frame=(t, out)))
    finally:
        p.cleanup()
    if not os.path.isfile(out):
        raise EditError(f"frame: ffmpeg wrote no picture for time {fmt_time(t)}")
    print(out)
    return 0


def cmd_plan(args):
    p = load(args)
    try:
        cmd = p.build(preview=args.preview) + [p.output]
    finally:
        p.cleanup()
    i = cmd.index("-filter_complex")
    graph = cmd[i + 1]
    cmd[i + 1] = "<graph>"
    print(shlex.join(cmd))
    print("\n<graph>:")
    print(graph.replace(";", ";\n"))
    missing = sorted(p.needed_filters() - ffmpeg_filters())
    if missing:
        print("\nWARNING this ffmpeg has no filter(s): " + ", ".join(missing), file=sys.stderr)
    return 0


def cmd_check(args):
    p = load(args)
    missing = []
    try:
        p.preflight()
    except EditError as e:
        missing = [str(e)]
        p.warnings.append(str(e))
    print(json.dumps(p.summary(), ensure_ascii=False, indent=2) if args.json else p.table())
    return 1 if missing else 0


def cmd_probe(args):
    need_tool("ffprobe")
    res = []
    for f in args.files:
        i = dict(probe(os.path.abspath(f)))
        i["path"] = f
        res.append(i)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def cmd_init(args):
    need_tool("ffprobe")
    target = args.edit
    if os.path.exists(target) and not args.force:
        raise EditError(f"{target} exists; add --force to replace it")
    base = os.path.dirname(os.path.abspath(target))
    clips, audio = [], []
    for f in args.files:
        info = probe(os.path.abspath(f))
        rel = os.path.relpath(os.path.abspath(f), base)
        if info["image"]:
            clips.append({"src": rel, "dur": 3})
        elif info["video"]:
            clips.append({"src": rel, "in": 0, "out": round(info["duration"] or 0, 3)})
        elif info["audio"]:
            audio.append({"src": rel, "at": 0, "volume": "-18dB", "duck": True})
    if not clips:
        clips, audio = [{"src": a["src"], "in": 0} for a in audio], []
        out = "out.m4a"
    else:
        out = "out.mp4"
    data = {"output": out, "clips": clips}
    if audio:
        data["audio"] = audio
    with open(target, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    print(target)
    return 0


def cmd_doctor(args):
    ok = True
    for t in ("ffmpeg", "ffprobe"):
        print(f"{t:<18} {shutil.which(t) or 'MISSING'}")
        ok &= bool(shutil.which(t))
    if not ok:
        return 1
    print(f"{'version':<18} {run(['ffmpeg', '-version']).stdout.splitlines()[0]}")
    print(f"{'platform':<18} {sys.platform} {os.uname().machine}")
    fl, enc = ffmpeg_filters(), ffmpeg_encoders()
    need = ["concat", "xfade", "acrossfade", "atempo", "amix", "sidechaincompress", "loudnorm", "drawtext", "subtitles"]
    for f in need:
        use = {"drawtext": "text", "subtitles": "subtitles.burn", "xfade": "transition",
               "sidechaincompress": "audio.duck", "loudnorm": "loudness"}.get(f, "")
        print(f"filter {f:<11} {'ok' if f in fl else 'MISSING'}  {use}")
        ok &= f in fl or f in ("drawtext", "subtitles")
    for e in ("libx264", "libx265", "libvpx-vp9", "aac", "libmp3lame", "libopus", "h264_videotoolbox", "hevc_videotoolbox"):
        print(f"encoder {e:<17} {'ok' if e in enc else '-'}")
    if sys.platform == "darwin":
        f = next((x for x in MAC_FONTS if os.path.isfile(x)), None)
    elif shutil.which("fc-match"):
        f = run(["fc-match", "-f", "%{file}"]).stdout.strip() or None
        f = f and f + " (fontconfig)"
    else:
        f = None
    print(f"{'font for text':<18} {f or 'not found: set project.font to a .ttf file'}")
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(prog="media-edit.py", description="Render a JSON edit file with one ffmpeg run.")
    sp = ap.add_subparsers(dest="cmd", required=True)

    a = sp.add_parser("init", help="write a start edit file from media files")
    a.add_argument("edit")
    a.add_argument("files", nargs="+")
    a.add_argument("--force", action="store_true")

    a = sp.add_parser("probe", help="show duration, size, fps and audio of files")
    a.add_argument("files", nargs="+")

    a = sp.add_parser("check", help="validate the edit file and show the timeline")
    a.add_argument("edit")
    a.add_argument("--json", action="store_true")

    a = sp.add_parser("plan", help="show the ffmpeg command and filtergraph, do not run it")
    a.add_argument("edit")
    a.add_argument("--preview", action="store_true")

    for name, h in (("render", "render the output file"), ("preview", "render a fast low-resolution copy")):
        a = sp.add_parser(name, help=h)
        a.add_argument("edit")
        a.add_argument("-o", "--output", help="output file (replaces 'output')")
        a.add_argument("--from", dest="start", help="output time to start at")
        a.add_argument("--to", dest="end", help="output time to stop at")

    sp.add_parser("doctor", help="show the ffmpeg build: filters, encoders, font")

    a = sp.add_parser("frame", help="save one frame of the output as PNG")
    a.add_argument("edit")
    a.add_argument("time", help="output time, for example 12.5 or 0:12.5")
    a.add_argument("png", nargs="?")

    args = ap.parse_args(argv)
    try:
        if args.cmd == "render":
            return cmd_render(args)
        if args.cmd == "preview":
            return cmd_render(args, preview=True)
        return {"init": cmd_init, "probe": cmd_probe, "check": cmd_check, "plan": cmd_plan,
                "frame": cmd_frame, "doctor": cmd_doctor}[args.cmd](args)
    except EditError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
