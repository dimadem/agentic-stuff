#!/usr/bin/env python3
"""media-analyze: measure audio and video files with ffprobe and ffmpeg. Output is JSON.

Subcommands: info, scan, loudness, silence, black, freeze, scenes, cuts, keyframes, compare, sheet, wave.
Run 'media-analyze.py <subcommand> --help' for the flags.
"""

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
HDR_TRC = {"smpte2084", "arib-std-b67"}
MAC_FONTS = ["/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
             "/Library/Fonts/Arial Unicode.ttf",
             "/System/Library/Fonts/Supplemental/Arial.ttf",
             "/System/Library/Fonts/Helvetica.ttc"]


class AnalyzeError(Exception):
    pass


# ---------- helpers ----------

def parse_time(v, what):
    if v is None:
        return None
    s = str(v).strip().rstrip("s")
    try:
        parts = [float(p) for p in s.split(":")]
    except ValueError:
        raise AnalyzeError(f"{what}: bad time {v!r}; use seconds (12.5) or [[H:]M:]S (1:02.5)")
    if len(parts) > 3:
        raise AnalyzeError(f"{what}: bad time {v!r}")
    t = 0.0
    for p in parts:
        t = t * 60 + p
    if not math.isfinite(t) or t < 0:
        raise AnalyzeError(f"{what}: time must be a finite number, not negative")
    return t


def need_tools():
    for t in ("ffmpeg", "ffprobe"):
        if not shutil.which(t):
            raise AnalyzeError(f"{t} not found; install it: brew install ffmpeg (macOS) / apt install ffmpeg (Linux)")


def need_file(path):
    if not os.path.isfile(path):
        raise AnalyzeError(f"file not found: {path}")


def guard_output(out, src, what):
    """Stop if the output file is the input file (same path, link, or name with different case on macOS)."""
    a, b = os.path.realpath(out), os.path.realpath(src)
    same = os.path.normcase(a) == os.path.normcase(b)
    if sys.platform == "darwin":
        same = same or a.lower() == b.lower()
    if same or (os.path.exists(out) and os.path.samefile(out, src)):
        raise AnalyzeError(f"{what}: the output must not be the input")


def time_range(a, total):
    """(start, end) from --from and --to. end is None if the file has no known duration and no --to."""
    start = parse_time(a.start, "--from") or 0.0
    end = parse_time(a.end, "--to")
    if total:
        if start >= total:
            raise AnalyzeError(f"--from is after the end of the file ({total}s)")
        end = min(end, total) if end is not None else total
    if end is not None and end <= start:
        raise AnalyzeError("--to must be after --from")
    return start, end


def run_ffmpeg(cmd):
    """Run ffmpeg, return stderr. Kill ffmpeg if this script stops."""
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE, text=True, errors="replace")
    try:
        _, err = proc.communicate()
    except BaseException:
        proc.kill()
        proc.wait()
        raise
    if proc.returncode != 0:
        tail = "\n".join(err.strip().splitlines()[-5:])
        raise AnalyzeError(f"ffmpeg failed with exit code {proc.returncode}: {tail}")
    return err


_FILTERS = None


def has_filter(name):
    global _FILTERS
    if _FILTERS is None:
        out = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True).stdout
        _FILTERS = {ln.split()[1] for ln in out.splitlines() if len(ln.split()) > 2 and "->" in ln}
    return name in _FILTERS


def r3(x):
    return None if x is None else round(x, 3)


def ratio(s):
    try:
        a, b = str(s).split("/")
        return float(a) / float(b) if float(b) else None
    except (ValueError, AttributeError):
        return None


def out(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2))
    return 0


# ---------- info ----------

def ffprobe_json(path):
    need_file(path)
    r = subprocess.run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-show_chapters",
                        "-of", "json", path], capture_output=True, text=True)
    if r.returncode != 0:
        raise AnalyzeError(f"ffprobe cannot read {path}: {r.stderr.strip()}")
    return json.loads(r.stdout)


def info(path):
    d = ffprobe_json(path)
    fmt = d.get("format", {})
    res = {"path": path, "container": fmt.get("format_name"),
           "duration": r3(num_or_none(fmt.get("duration"))),
           "start_time": num_or_none(fmt.get("start_time")) or 0.0,
           "size_bytes": int(fmt.get("size", 0) or 0),
           "bitrate": int(fmt["bit_rate"]) if fmt.get("bit_rate") else None,
           "image": os.path.splitext(path)[1].lower() in IMAGE_EXT,
           "video": [], "audio": [], "subtitles": [], "chapters": len(d.get("chapters", []))}
    for s in d.get("streams", []):
        t = s.get("codec_type")
        tags = s.get("tags", {})
        if t == "video" and not s.get("disposition", {}).get("attached_pic"):
            w, h = s.get("width"), s.get("height")
            sar = ratio((s.get("sample_aspect_ratio") or "1/1").replace(":", "/")) or 1.0
            rot = 0
            for sd in s.get("side_data_list", []) or []:
                if "rotation" in sd:
                    rot = int(float(sd["rotation"]))
            if "rotate" in tags:
                rot = int(float(tags["rotate"]))
            dw, dh = round((w or 0) * sar), h
            if abs(rot) % 180 == 90:
                dw, dh = dh, dw
            fps = ratio(s.get("avg_frame_rate")) or ratio(s.get("r_frame_rate"))
            res["video"].append({
                "index": s.get("index"), "codec": s.get("codec_name"), "profile": s.get("profile"),
                "width": w, "height": h, "display_width": dw, "display_height": dh,
                "sar": s.get("sample_aspect_ratio"), "rotation": rot,
                "fps": r3(fps), "duration": r3(num_or_none(s.get("duration"))), "pix_fmt": s.get("pix_fmt"),
                "bit_depth": int(s["bits_per_raw_sample"]) if str(s.get("bits_per_raw_sample", "")).isdigit() else None,
                "color_transfer": s.get("color_transfer"), "color_primaries": s.get("color_primaries"),
                "hdr": s.get("color_transfer") in HDR_TRC,
                "bitrate": int(s["bit_rate"]) if s.get("bit_rate") else None, "lang": tags.get("language")})
        elif t == "audio":
            res["audio"].append({
                "index": s.get("index"), "codec": s.get("codec_name"),
                "sample_rate": int(s.get("sample_rate", 0) or 0), "channels": s.get("channels"),
                "layout": s.get("channel_layout"),
                "bitrate": int(s["bit_rate"]) if s.get("bit_rate") else None, "lang": tags.get("language")})
        elif t == "subtitle":
            res["subtitles"].append({"index": s.get("index"), "codec": s.get("codec_name"), "lang": tags.get("language")})
    return res


# ---------- scan ----------

# ffmpeg prints a short time with an exponent (2.08333e-05)
N = r"(-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)"
RX = {
    "silence_start": re.compile(r"silence_start: " + N),
    "silence_end": re.compile(r"silence_end: " + N),
    "black": re.compile(f"black_start:{N} black_end:{N}"),
    "freeze_start": re.compile(r"freezedetect\.freeze_start: " + N),
    "freeze_end": re.compile(r"freezedetect\.freeze_end: " + N),
    "scene": re.compile(f"lavfi\\.scd\\.score: {N}, lavfi\\.scd\\.time: {N}"),
    "mean": re.compile(r"mean_volume: (-?[\d.]+|-inf) dB"),
    "max": re.compile(r"max_volume: (-?[\d.]+|-inf) dB"),
}


def num_or_none(s):
    try:
        v = float(s)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def parse_ebur128(err):
    i = err.rfind("Summary:")
    if i < 0:
        return {}
    block = err[i:]
    res = {}
    for key, rx in (("integrated_lufs", r"I:\s+(-?[\d.]+|-inf) LUFS"), ("lra_lu", r"LRA:\s+(-?[\d.]+) LU"),
                    ("true_peak_dbfs", r"Peak:\s+(-?[\d.]+|-inf) dBFS")):
        m = re.search(rx, block)
        res[key] = num_or_none(m.group(1)) if m else None
    return res


def intervals(starts, ends, dur):
    """Pair start and end times. An open interval ends at dur."""
    res = []
    for k, s in enumerate(starts):
        e = ends[k] if k < len(ends) else dur
        if e is not None and e > s:
            res.append({"start": r3(max(s, 0.0)), "end": r3(e), "dur": r3(e - max(s, 0.0))})
    return res


def complement(iv, dur):
    res, t = [], 0.0
    for x in iv:
        if x["start"] > t:
            res.append({"start": r3(t), "end": r3(x["start"]), "dur": r3(x["start"] - t)})
        t = max(t, x["end"])
    if dur is not None and dur > t + 0.001:
        res.append({"start": r3(t), "end": r3(dur), "dur": r3(dur - t)})
    return res


def scan(path, want, a):
    """One ffmpeg pass with all detectors in 'want'. Times are relative to --from."""
    inf = info(path)
    if inf["image"]:
        raise AnalyzeError("scan: an image has no time line; use 'info'")
    has_a, has_v = bool(inf["audio"]), bool(inf["video"])
    start, end = time_range(a, inf["duration"])
    dur = end - start if end is not None else None
    af, vf = [], []
    if has_a and "loudness" in want:
        af += ["ebur128=peak=true:framelog=verbose", "volumedetect"]
    if has_a and "silence" in want:
        af.append(f"silencedetect=n={a.noise}:d={a.min_silence}")
    if has_v and "black" in want:
        vf.append(f"blackdetect=d={a.min_black}:pix_th={a.pix_th}")
    if has_v and "freeze" in want:
        vf.append(f"freezedetect=n={a.freeze_noise}:d={a.min_freeze}")
    if has_v and "scenes" in want:
        if not has_filter("scdet"):
            raise AnalyzeError("this ffmpeg has no scdet filter; install a newer ffmpeg")
        vf.append(f"scdet=threshold={a.threshold}")
    if not af and not vf:
        raise AnalyzeError(f"the file has no stream for: {', '.join(sorted(want))}")
    cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-nostats", "-loglevel", "info"]
    if start:
        cmd += ["-ss", f"{start:.6f}"]
    if dur is not None:
        cmd += ["-t", f"{dur:.6f}"]
    cmd += ["-i", path]
    if af:
        cmd += ["-map", "0:a:0", "-af", ",".join(af)]
    if vf:
        cmd += ["-map", "0:v:0", "-vf", ",".join(vf)]
    cmd += ["-f", "null", "-"]
    err = run_ffmpeg(cmd)
    lines = err.splitlines()

    def grab(key):
        return [float(m.group(1)) for ln in lines for m in [RX[key].search(ln)] if m]

    res = {"path": path, "from": r3(start), "to": r3(end), "duration": r3(dur)}
    if dur is None:
        m = re.findall(r"time=(\d+):(\d+):([\d.]+)", err)
        if m:  # the file has no duration in its header: use the time that ffmpeg decoded
            dur = int(m[-1][0]) * 3600 + int(m[-1][1]) * 60 + float(m[-1][2])
            res.update({"to": r3(start + dur), "duration": r3(dur)})
    if "loudness" in want and has_a:
        lo = parse_ebur128(err)
        mm, mx = RX["mean"].search(err), RX["max"].search(err)
        lo["mean_volume_db"] = num_or_none(mm.group(1)) if mm else None
        lo["max_volume_db"] = num_or_none(mx.group(1)) if mx else None
        res["loudness"] = lo
    if "silence" in want and has_a:
        sil = intervals(grab("silence_start"), grab("silence_end"), dur)
        res["silence"] = sil
        res["sound"] = complement(sil, dur)
    if "black" in want and has_v:
        res["black"] = [{"start": r3(float(m.group(1))), "end": r3(float(m.group(2))),
                         "dur": r3(float(m.group(2)) - float(m.group(1)))}
                        for ln in lines for m in [RX["black"].search(ln)] if m]
    if "freeze" in want and has_v:
        # a frozen part that is open at the end stops at the end of the video stream, not of the sound
        vdur = inf["video"][0].get("duration")
        vend = min(dur, vdur - start) if vdur and dur is not None else dur
        res["freeze"] = intervals(grab("freeze_start"), grab("freeze_end"), vend)
    if "scenes" in want and has_v:
        res["scenes"] = [{"time": r3(float(m.group(2))), "score": round(float(m.group(1)), 2)}
                         for ln in lines for m in [RX["scene"].search(ln)] if m]
    for k in ("silence", "black", "freeze", "scenes"):
        if k in want and k not in res:
            res.setdefault("skipped", []).append(f"{k}: no {'audio' if k == 'silence' else 'video'} stream")
    if "loudness" in want and not has_a:
        res.setdefault("skipped", []).append("loudness: no audio stream")
    return res


# ---------- commands ----------

def cmd_info(a):
    res = [info(p) for p in a.files]
    return out(res[0] if len(res) == 1 else res)


def cmd_scan(a, want=None):
    want = want or {"loudness", "silence", "black", "freeze", "scenes"}
    return out(scan(a.file, want, a))


def cmd_cuts(a):
    res = scan(a.file, {"silence"}, a)
    if "sound" not in res:
        raise AnalyzeError("cuts: the file has no audio stream")
    start, end = res["from"], res["to"]
    if res["duration"] is None:
        raise AnalyzeError("cuts: the file has no known duration; set --to")
    keep = []
    for s in res["sound"]:
        i, o = max(0.0, s["start"] - a.pad), min(res["duration"], s["end"] + a.pad)
        if keep and i <= keep[-1][1]:
            keep[-1][1] = max(keep[-1][1], o)
        else:
            keep.append([i, o])
    clips = [{"src": a.src or a.file, "in": r3(i + start), "out": r3(o + start)}
             for i, o in keep if o - i >= a.min_keep]
    removed = res["duration"] - sum(c["out"] - c["in"] for c in clips)
    print(json.dumps({"clips": clips, "kept": r3(res["duration"] - removed), "removed": r3(removed),
                      "from": start, "to": end}, ensure_ascii=False, indent=2))
    return 0


def cmd_keyframes(a):
    inf = info(a.file)
    if not inf["video"]:
        raise AnalyzeError("keyframes: the file has no video stream")
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-skip_frame", "nokey",
                        "-show_entries", "frame=pts_time,best_effort_timestamp_time", "-of", "json", a.file],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise AnalyzeError(r.stderr.strip())
    times = []
    for f in json.loads(r.stdout).get("frames", []):
        t = num_or_none(f.get("pts_time"))
        if t is None:
            t = num_or_none(f.get("best_effort_timestamp_time"))
        if t is not None:
            # -ss counts from the start time of the file, thus give the times from this start
            times.append(r3(max(0.0, t - inf["start_time"])))
    gaps = [b - a_ for a_, b in zip(times, times[1:])]
    return out({"path": a.file, "start_time": r3(inf["start_time"]), "count": len(times),
                "max_interval": r3(max(gaps)) if gaps else None, "times": times})


def cmd_compare(a):
    ref, dist = info(a.ref), info(a.dist)
    if not ref["video"] or not dist["video"]:
        raise AnalyzeError("compare: both files must have video")
    w, h = ref["video"][0]["display_width"], ref["video"][0]["display_height"]
    metrics = ["psnr", "ssim"] + (["vmaf"] if a.vmaf else [])
    if a.vmaf and not has_filter("libvmaf"):
        raise AnalyzeError("this ffmpeg has no libvmaf filter; remove --vmaf")
    n = len(metrics)
    # compare in the pixel format of the original: yuv420p hides differences in 10-bit and 4:4:4 video
    pf = ref["video"][0]["pix_fmt"] or ""
    if not re.fullmatch(r"yuv4(20|22|44)p(1[02]le)?", pf):
        pf = "yuv420p"
    g = (f"[0:v]scale={w}:{h}:flags=bicubic,setsar=1,format={pf},settb=AVTB,setpts=PTS-STARTPTS,split={n}"
         + "".join(f"[d{i}]" for i in range(n)) + ";"
         + f"[1:v]scale={w}:{h},setsar=1,format={pf},settb=AVTB,setpts=PTS-STARTPTS,split={n}"
         + "".join(f"[r{i}]" for i in range(n)))
    for i, m in enumerate(metrics):
        # shortest: stop at the end of the shorter file, do not compare with a repeated last frame
        g += f";[d{i}][r{i}]" + ("libvmaf" if m == "vmaf" else m) + "=shortest=1"
    cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-nostats", "-loglevel", "info"]
    if a.seconds:
        cmd += ["-t", str(a.seconds)]
    cmd += ["-i", a.dist]
    if a.seconds:
        cmd += ["-t", str(a.seconds)]
    cmd += ["-i", a.ref, "-lavfi", g, "-f", "null", "-"]
    err = run_ffmpeg(cmd)
    res = {"ref": a.ref, "dist": a.dist, "size": f"{w}x{h}", "pix_fmt": pf}
    durs = [x["video"][0].get("duration") or x["duration"] for x in (ref, dist)]
    if a.seconds:
        durs = [min(d, a.seconds) if d else d for d in durs]
    same_len = True
    if all(durs):
        res["ref_duration"], res["dist_duration"] = durs
        same_len = abs(durs[0] - durs[1]) <= 0.1
        if not same_len:
            res["warning"] = "the durations are different; the values are for the common part only"
    m = re.search(r"PSNR .*average:(\S+)", err)
    if m:
        res["psnr_db"] = None if m.group(1) == "inf" else num_or_none(m.group(1))
        res["identical"] = m.group(1) == "inf" and same_len
    m = re.search(r"SSIM .*All:(\S+)", err)
    if m:
        res["ssim"] = num_or_none(m.group(1))
    m = re.search(r"VMAF score: (\S+)", err)
    if m:
        res["vmaf"] = num_or_none(m.group(1))
    return out(res)


def cmd_sheet(a):
    inf = info(a.file)
    if not inf["video"]:
        raise AnalyzeError("sheet: the file has no video stream")
    n = a.cols * a.rows
    if inf["image"] or not inf["duration"]:
        raise AnalyzeError("sheet: the file has no time line")
    start, end = time_range(a, inf["duration"])
    png = a.output or os.path.splitext(a.file)[0] + ".sheet.png"
    guard_output(png, a.file, "sheet")
    times = [start + (end - start) * (i + 0.5) / n for i in range(n)]
    label = has_filter("drawtext")
    font = ""
    if sys.platform == "darwin":  # the Homebrew ffmpeg can be without fontconfig
        f = next((x for x in MAC_FONTS if os.path.isfile(x)), None)
        font = f":fontfile='{f}'" if f else ""
    cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-y", "-loglevel", "error"]
    parts = []
    for i, t in enumerate(times):
        cmd += ["-ss", f"{t:.3f}", "-i", a.file]
        # height from the display aspect ratio: a file with pixels that are not square keeps its shape
        f = f"[{i}:v]scale=w={a.width}:h=trunc({a.width}/dar/2+0.5)*2,setsar=1,format=rgb24"
        if label:
            m, s = divmod(t, 60)
            f += (f",drawtext=text='{int(m)}\\:{s:05.2f}':x=6:y=h-th-6:fontsize={max(12, a.width // 14)}"
                  ":fontcolor=white:box=1:boxcolor=black@0.6:boxborderw=4" + font)
        parts.append(f + f",trim=end_frame=1[f{i}]")
    graph = ";".join(parts) + ";" + "".join(f"[f{i}]" for i in range(n)) + \
        f"concat=n={n}:v=1:a=0,tile={a.cols}x{a.rows}:padding=4:color=black"
    cmd += ["-filter_complex", graph, "-frames:v", "1", "-update", "1", png]
    os.makedirs(os.path.dirname(os.path.abspath(png)), exist_ok=True)
    run_ffmpeg(cmd)
    return out({"output": png, "times": [r3(t) for t in times], "grid": f"{a.cols}x{a.rows}"})


def cmd_wave(a):
    inf = info(a.file)
    if not inf["audio"]:
        raise AnalyzeError("wave: the file has no audio stream")
    png = a.output or os.path.splitext(a.file)[0] + ".wave.png"
    guard_output(png, a.file, "wave")
    if not re.fullmatch(r"\d+x\d+", a.size):
        raise AnalyzeError("--size: use WIDTHxHEIGHT")
    start, end = time_range(a, inf["duration"])
    os.makedirs(os.path.dirname(os.path.abspath(png)), exist_ok=True)
    cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-y", "-loglevel", "error"]
    if start:
        cmd += ["-ss", f"{start:.6f}"]
    if end is not None:
        cmd += ["-t", f"{end - start:.6f}"]
    # No mix to mono: two channels with opposite phase give silence. All channels are white on one line.
    ch = max(1, inf["audio"][0]["channels"] or 1)
    run_ffmpeg(cmd + ["-i", a.file, "-filter_complex",
                      f"[0:a:0]showwavespic=s={a.size}:colors={'|'.join(['white'] * ch)}:scale=sqrt",
                      "-frames:v", "1", "-update", "1", png])
    return out({"output": png, "from": r3(start), "to": r3(end), "size": a.size})


def main(argv=None):
    ap = argparse.ArgumentParser(prog="media-analyze.py", description="Measure audio and video files. Output is JSON.")
    sp = ap.add_subparsers(dest="cmd", required=True)

    p = sp.add_parser("info", help="streams, codecs, size, fps, rotation, HDR")
    p.add_argument("files", nargs="+")

    def range_args(p):
        p.add_argument("--from", dest="start", help="start time in the file")
        p.add_argument("--to", dest="end", help="end time in the file")

    def scan_args(p, which):
        p.add_argument("file")
        range_args(p)
        if "silence" in which:
            p.add_argument("--noise", default="-35dB", help="silence level (default -35dB)")
            p.add_argument("--min-silence", type=float, default=0.5, help="shortest silence in s (default 0.5)")
        if "black" in which:
            p.add_argument("--min-black", type=float, default=0.5, help="shortest black part in s (default 0.5)")
            p.add_argument("--pix-th", type=float, default=0.10, help="black pixel level 0-1 (default 0.10)")
        if "freeze" in which:
            p.add_argument("--min-freeze", type=float, default=1.0, help="shortest frozen part in s (default 1)")
            p.add_argument("--freeze-noise", default="0.001", help="freeze noise level (default 0.001)")
        if "scenes" in which:
            p.add_argument("--threshold", type=float, default=10.0, help="scene score 0-100 (default 10)")

    allw = {"loudness", "silence", "black", "freeze", "scenes"}
    scan_args(sp.add_parser("scan", help="all detectors in one pass"), allw)
    for name, h in (("loudness", "integrated loudness, LRA, true peak, mean and max volume"),
                    ("silence", "silent parts and parts with sound"), ("black", "black parts"),
                    ("freeze", "frozen parts"), ("scenes", "scene changes")):
        scan_args(sp.add_parser(name, help=h), {name})

    p = sp.add_parser("cuts", help="clips without silence, for the 'clips' list of a video-edit edit file")
    scan_args(p, {"silence"})
    p.add_argument("--pad", type=float, default=0.15, help="sound to keep around each part in s (default 0.15)")
    p.add_argument("--min-keep", type=float, default=0.3, help="shortest clip in s (default 0.3)")
    p.add_argument("--src", help="path to write in 'src' (default: the file argument)")

    p = sp.add_parser("keyframes", help="keyframe times and the longest keyframe interval")
    p.add_argument("file")

    p = sp.add_parser("compare", help="PSNR and SSIM (and VMAF) of a copy against the original")
    p.add_argument("ref")
    p.add_argument("dist")
    p.add_argument("--vmaf", action="store_true", help="also VMAF (needs libvmaf)")
    p.add_argument("--seconds", type=float, help="compare only the first N seconds")

    p = sp.add_parser("sheet", help="contact sheet PNG of frames at equal intervals")
    p.add_argument("file")
    p.add_argument("-o", "--output")
    p.add_argument("--cols", type=int, default=4)
    p.add_argument("--rows", type=int, default=3)
    p.add_argument("--width", type=int, default=320, help="width of one frame in px")
    range_args(p)

    p = sp.add_parser("wave", help="waveform PNG of the first audio stream")
    p.add_argument("file")
    p.add_argument("-o", "--output")
    p.add_argument("--size", default="1600x300")
    range_args(p)

    a = ap.parse_args(argv)
    try:
        need_tools()
        if a.cmd in allw:
            return cmd_scan(a, {a.cmd})
        if a.cmd == "sheet" and not (1 <= a.cols <= 20 and 1 <= a.rows <= 20 and 16 <= a.width <= 3840):
            raise AnalyzeError("sheet: cols and rows 1-20, width 16-3840")
        return {"info": cmd_info, "scan": cmd_scan, "cuts": cmd_cuts, "keyframes": cmd_keyframes,
                "compare": cmd_compare, "sheet": cmd_sheet, "wave": cmd_wave}[a.cmd](a)
    except AnalyzeError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
