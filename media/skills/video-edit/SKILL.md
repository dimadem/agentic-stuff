---
name: video-edit
description: Edit video or audio from a JSON edit file with one ffmpeg run. Cut, join, reorder, speed, volume, crop, transitions, background music with ducking, logos, titles, subtitles and loudness. Use when the user asks to edit, cut together or assemble video or audio, to add music, titles or a logo to a video, or to change an edit that this skill made before.
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/scripts/media-edit.py *)
---

The script `${CLAUDE_PLUGIN_ROOT}/scripts/media-edit.py` reads an edit file (`edit.json`) and renders it with one ffmpeg command. It needs `python3`, `ffmpeg` and `ffprobe`. Install ffmpeg with `brew install ffmpeg` (macOS) or `apt install ffmpeg` (Linux). For one operation on one file, for example a remux or a compression, use the `ffmpeg-cli` skill.

# Mental model

```text
edit.json → check → preview / frame → render → verify
```

- The edit file is the only record of the edit. Change the edit file, then render again. Do not edit a rendered file.
- Each render starts from the source files. Many changes do not decrease the quality.
- `clips` play one after the other. The order in the list is the order in the output.
- `in` and `out` of a clip are times in its source file. All other times (`at`, `dur` of `audio`, `overlays`, `text`, the subtitle file, `--from`, `--to`) are times in the output.
- In a video edit, each clip has a full number of frames. The script moves the end of a clip by a maximum of half a frame. `check` shows the times that the render uses.
- Relative paths in the edit file start at the directory of the edit file.
- An output file with a video extension (`.mp4`, `.mov`, `.mkv`, `.webm`) gives a video edit. An audio extension (`.m4a`, `.mp3`, `.wav`, `.flac`, `.opus`) gives an audio edit.

# Procedure

1. Run `media-edit.py doctor` one time on a new computer. Make sure that the filters for the edit show `ok`.
2. Run `media-edit.py probe <files>` to get the duration, size and audio of the source files.
3. Make the edit file: `media-edit.py init edit.json <files>`. Then change the file as the user tells you.
4. Run `media-edit.py check edit.json`. Read the timeline and correct each error.
5. Examine the result before a long render. Use `frame` for a picture, or `preview` for a short clip.
6. Run `media-edit.py render edit.json`. The last line must show `"verify": "OK"`.
7. For each new change that the user tells you about, change `edit.json` and do steps 4 to 6 again.

Use the full path for each command: `${CLAUDE_PLUGIN_ROOT}/scripts/media-edit.py`.

# Edit file

```json
{
  "output": "out.mp4",
  "size": "1920x1080",
  "clips": [
    { "id": "intro", "src": "a.mp4", "in": "0:05", "out": "0:42", "speed": 1.25, "fade_in": 0.5 },
    { "id": "talk", "src": "b.mp4", "in": 70, "out": 90, "volume": "-3dB", "crop": "9:16" },
    { "id": "card", "src": "logo.png", "dur": 3, "transition": { "type": "fade", "dur": 0.5 } }
  ],
  "audio": [{ "src": "music.mp3", "volume": "-12dB", "duck": true, "fade_out": 2 }],
  "overlays": [{ "src": "logo.png", "pos": "top-right", "width": 160 }],
  "text": [{ "text": "Intro", "at": 0, "dur": 3, "pos": "bottom" }],
  "subtitles": { "src": "subs.srt", "burn": false },
  "loudness": -16
}
```

All fields, their default values and the values that you can use: `${CLAUDE_SKILL_DIR}/references/format.md`.

A time is a number of seconds (`12.5`) or `[[H:]M:]S` (`1:02.5`). An `id` and `notes` do not change the output. Use them to find a clip when the user tells you to change it.

# Commands

| Command | Result |
|---|---|
| `init edit.json <files>` | Writes a start edit file. Video and images go to `clips`. Audio files go to `audio`. If all files are audio files, they go to `clips` and the output is `out.m4a`. |
| `probe <files>` | Shows the duration, size, fps and audio of each file as JSON. |
| `check edit.json [--json]` | Validates the edit file, examines the filters and encoders of ffmpeg, and shows the timeline of the output. Does not render. |
| `plan edit.json` | Shows the ffmpeg command and the filtergraph. Does not render. |
| `frame edit.json <time> [file.png]` | Saves one frame of the output at an output time. Read the PNG to examine the picture. |
| `preview edit.json [--from T] [--to T]` | Renders a fast copy, a maximum of 480 lines high, to `<output>.preview.mp4`. A `.webm` output gives `.preview.webm`. An audio output keeps its extension. |
| `render edit.json [-o file] [--from T] [--to T]` | Renders the output, then examines the duration and the streams. With `loudness`, the result also shows the measured loudness of the output. |
| `doctor` | Shows the ffmpeg version, the filters, the encoders and the font for `text`. |

Exit status: 0 is a success. 2 is an error in the edit file or in ffmpeg (read the `error:` line). 3 is a render that has a problem in the last check. `check` gives 1 if the ffmpeg build does not have a necessary filter or encoder.

# Rules

- Use the `id` of a clip when you tell the user about a change.
- Do not write an output path that is the same as a source path. The script stops with an error.
- Look at a frame after each change to `crop`, `fit`, `overlays` or `text`. Use a time in the middle of the changed part.
- Use `preview --from T --to T` around a cut or a transition to examine the sound at the cut.
- Run a long render in the background. Send the output to a log file.
- To find cuts, silence, black parts or scene changes before an edit, use the `media-analyze` skill. Its `cuts` command gives a `clips` list for the edit file.
- If the user tells you to do an operation that the edit file does not have, use the `ffmpeg-cli` skill on the rendered file. Tell the user that this step is not in the edit file.

# Problems

- The Homebrew build of ffmpeg does not have libass. Then `"burn": true` for subtitles stops with an error. Use `"burn": false` (a subtitle track) or `text` items.
- If the ffmpeg build does not have `drawtext`, `text` items stop with an error. Install a different ffmpeg build or remove the `text` items.
- On macOS, `text` uses a system font from `/System/Library/Fonts`. Set `"font"` to a `.ttf` file for a different font or for a language that the font does not have.
- `loudness` uses one pass of `loudnorm`. The result can be different from the target by approximately 1 LU. `render` shows `"loudness": {"target", "measured"}` and a warning if the difference is more than 2 LU. An output shorter than approximately 1 s gives `"measured": null`. `frame`, `--from` and `--to` do not apply `loudness`.
- With `--from`, a subtitle of a subtitle track that starts before `--from` is not in the output.
- A transition makes the output shorter by the duration of the transition. `check` shows the new times.
- `frame` and `--from` decode the output from its start. For a long edit, these commands are slow at a late time.
