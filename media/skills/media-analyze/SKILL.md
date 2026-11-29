---
name: media-analyze
description: Measure audio and video files and show them as JSON or pictures. Streams, codecs, HDR and rotation, loudness and true peak, silence, black parts, frozen parts, scene changes, keyframes, PSNR/SSIM/VMAF of a copy, contact sheets and waveforms. Use when the user asks what is in a media file, how loud it is, where the silence, pauses or scene changes are, to compare the quality of an encode, to see a video as pictures, or to find cuts for an edit.
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/scripts/media-analyze.py *)
---

The script `${CLAUDE_PLUGIN_ROOT}/scripts/media-analyze.py` measures files with `ffprobe` and `ffmpeg` and writes JSON to stdout. It does not change the files. It needs `python3`, `ffmpeg` and `ffprobe`. To change a file after the analysis, use the `video-edit` skill or the `ffmpeg-cli` skill.

# Mental model

```text
info → scan (one decode, all detectors) → decision → video-edit / ffmpeg-cli
```

- `info` reads only the headers. It is fast for all file lengths.
- `scan` decodes the file one time and runs all detectors. The decode time is approximately the same as the time to play the file at high speed.
- The commands `loudness`, `silence`, `black`, `freeze` and `scenes` are `scan` with one detector.
- `scan` and the detector commands give times in seconds from `--from`. Without `--from`, they are seconds from the start of the file.
- `cuts`, `sheet` and `keyframes` always give times in the source file. Thus you can copy the `clips` of `cuts` with no change.
- `sheet` and `wave` write a PNG. Read the PNG to see the video or the sound.

# Procedure

1. Run `media-analyze.py info <file>`. Find the streams, the duration and the codecs.
2. For a long file, look at it first: run `sheet <file>` and read the PNG.
3. Run `scan <file>` or one detector command. Use `--from` and `--to` for a part of a long file. `scan`, the detector commands, `cuts`, `sheet` and `wave` have these flags.
4. Tell the user the values that the user needs. Do not show the full JSON.
5. For an edit, run `cuts <file>` and copy its `clips` list into the edit file of the `video-edit` skill.

Use the full path for each command: `${CLAUDE_PLUGIN_ROOT}/scripts/media-analyze.py`.

# Commands

| Command | Result |
|---|---|
| `info <files>` | Container, duration, bitrate. Video: codec, size, display size, rotation, fps, pixel format, HDR. Audio: codec, sample rate, channels. Subtitles. |
| `scan <file>` | `loudness`, `silence` and `sound`, `black`, `freeze` and `scenes` in one decode. A detector without its stream is in `skipped`. |
| `loudness <file>` | Integrated loudness (LUFS), loudness range (LU), true peak (dBFS), mean and maximum volume (dB). |
| `silence <file>` | Silent parts and the parts with sound between them. |
| `black <file>` / `freeze <file>` | Black parts and frozen parts of the video. |
| `scenes <file>` | Times of scene changes with a score from 0 to 100. |
| `cuts <file>` | A `clips` list for `video-edit` that removes the silence. |
| `keyframes <file>` | Keyframe times and the longest interval between keyframes. The times start at the first time stamp of the file, as `-ss` of ffmpeg counts them. |
| `compare <original> <copy>` | PSNR (dB) and SSIM of the copy. `--vmaf` adds VMAF if ffmpeg has libvmaf. `--seconds N` compares only the first N seconds. `identical` is true only if all frames are the same and the durations are the same. |
| `sheet <file>` | PNG with frames at equal intervals and their times (`--cols`, `--rows`, `--width`, `--from`, `--to`). |
| `wave <file>` | PNG of the waveform of the first audio stream, all channels on one line (`--size`, `--from`, `--to`). |

Exit status: 0 is a success. 2 is an error. Read the `error:` line.

# Settings

| Flag | Default | Use |
|---|---|---|
| `--noise` | `-35dB` | Silence level. For a sound file with noise, use `-30dB`. For a quiet studio sound file, use `-45dB`. |
| `--min-silence` | `0.5` | Shortest silence in seconds. A higher value keeps short pauses in speech. |
| `--pad` | `0.15` | `cuts` keeps this sound before and after each part. A lower value cuts the start or the end of words. |
| `--threshold` | `10` | Scene score. A higher value finds fewer scene changes. |
| `--min-black`, `--pix-th` | `0.5`, `0.10` | Shortest black part, and the brightness level of a black pixel. |
| `--min-freeze` | `1` | Shortest frozen part in seconds. |

# Values

- Loudness targets: `-14` LUFS (music and video services), `-16` LUFS (podcasts, web), `-23` LUFS (EBU broadcast). A true peak above `-1` dBFS can clip after a lossy encode.
- PSNR above approximately 40 dB and SSIM above approximately 0.98 show a copy that is near the original. VMAF above approximately 93 shows the same.
- An interval between keyframes of more than 10 s makes seek and `-c copy` cuts not accurate.
- `hdr: true` shows a PQ or HLG transfer. An SDR encode of this video needs tone mapping.

# Problems

- `scenes` needs the `scdet` filter. An old ffmpeg does not have it. Then the command stops with an error.
- If the durations of the two files of `compare` are different, the output has a `warning`. In that condition, the values are for the common part only.
- `sheet` and `wave` stop with an error if the output file is the input file.
- `sheet` writes the times on the frames only if ffmpeg has `drawtext`. The JSON output always has the times.
- `silence` measures the level of the sound, not speech. Music and noise are sound.
