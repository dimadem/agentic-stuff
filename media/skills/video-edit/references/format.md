# Edit file format

The edit file is JSON. The script stops with an error for an unknown key. Thus you can see a key with an incorrect name.

Times: a number of seconds (`12.5`) or a text `[[H:]M:]S` (`"1:02.5"`). Volume: a factor (`0.5`) or decibels (`"-6dB"`).

## Project

| Key | Default | Description |
|---|---|---|
| `output` | necessary | Output file. The extension sets the mode (video or audio) and the codecs. `-o` replaces it. |
| `clips` | necessary | List of clips. They play in this order. |
| `size` | size of the first clip after `crop` | Frame size `WIDTHxHEIGHT`. Video only. |
| `fps` | fps of the first clip, else 30 | Frame rate. Video only. |
| `fit` | `contain` | `contain` adds black bars. `cover` fills the frame and cuts the edges. |
| `font` | fontconfig (Linux), system font (macOS) | Font file for `text`. |
| `loudness` | none | Target loudness in LUFS, for example `-16` (web) or `-23` (broadcast). |
| `encode` | see below | Codec settings. |
| `audio`, `overlays`, `text`, `subtitles` | none | Layers on top of the clips. |
| `notes` | none | Text for persons. The script does not use it. |

## Clip

| Key | Default | Description |
|---|---|---|
| `src` | necessary | Video, audio (audio mode only) or image file. |
| `id` | none | Name of the clip. `check` shows it. |
| `in` | `0` | Start time in the source file. Not for images. |
| `out` | end of file | End time in the source file. Not for images. In a video edit, the script moves it to a full number of frames. |
| `dur` | none | Length in the source file, instead of `out`. Necessary for images. |
| `speed` | `1` | 0.1 to 100. Changes the picture and the sound. The pitch does not change. |
| `volume` | none | Volume of the sound of the clip. |
| `mute` | `false` | Silence instead of the sound of the clip. A clip without sound is always silent. |
| `crop` | none | `"9:16"` cuts the center to this aspect ratio. `"w:h:x:y"` cuts this rectangle in pixels. |
| `fit` | project `fit` | `contain` or `cover` for this clip. |
| `fade_in`, `fade_out` | `0` | Fade of the picture from black and to black, and of the sound, in seconds. |
| `transition` | none | Transition from the clip before. `"fade"` or `{"type": "wipeleft", "dur": 0.5}`. Types: `ffmpeg -h filter=xfade`. The default `dur` is 0.5, the maximum is 60. |

## Audio track (`audio`)

The script adds each track to the sound of the clips.

| Key | Default | Description |
|---|---|---|
| `src` | necessary | Audio file, or a video file with sound. |
| `at` | `0` | Output time where the track starts. |
| `in`, `out` | full file | Part of the source file. |
| `loop` | `false` | Repeat the full file to the end of the output. Do not use with `in` or `out`. |
| `volume` | none | Volume of the track. Music under speech: `"-12dB"` to `"-20dB"`. |
| `duck` | `false` | Make the track quieter when the clips have sound (sidechain compression). |
| `fade_in`, `fade_out` | `0` | Fades of the track, in seconds. |

A track stops at the end of the output.

## Overlay (`overlays`)

| Key | Default | Description |
|---|---|---|
| `src` | necessary | Image (PNG with transparency) or video. Video overlays have no sound. |
| `at` | `0` | Output time where the overlay starts. |
| `dur` | to the end (image), file length (video) | Time on screen. |
| `in` | `0` | Start time in a video overlay. |
| `pos` | `top-right` | `top-left`, `top`, `top-right`, `left`, `center`, `right`, `bottom-left`, `bottom`, `bottom-right`, or `"x:y"` (ffmpeg expressions). |
| `width` | source width | Width in pixels. The height keeps the aspect ratio. |
| `margin` | `24` | Distance from the edge in pixels. |

## Text (`text`)

| Key | Default | Description |
|---|---|---|
| `text` | necessary | The text. Use `\n` for a new line. The script does not change `%`, `:` or quotes. |
| `at` | `0` | Output time where the text starts. |
| `dur` | to the end | Time on screen. |
| `pos`, `margin` | `bottom`, `48` | Position, as for overlays. |
| `size` | frame height / 18 | Font size in pixels. |
| `color` | `white` | ffmpeg color name or `#RRGGBB`. |
| `box` | `true` | Half-transparent black box behind the text. |
| `font` | project `font` | Font file. |

## Subtitles

`"subtitles": "subs.srt"` or `{"src": "subs.srt", "burn": false, "lang": "eng"}`. The times in the file are output times.

- `burn: false` adds a subtitle track: `mov_text` in `.mp4` and `.mov`, `srt` in `.mkv`, `webvtt` in `.webm`. With `--from`, the times of the track move with the picture.
- `burn: true` draws the subtitles on the picture. This needs the `subtitles` filter (libass).

## Encode

| Key | Default |
|---|---|
| `vcodec` | `libx264` (`libvpx-vp9` for `.webm`) |
| `crf` | 20 (libx264), 24 (libx265), 32 (libsvtav1, libvpx-vp9) |
| `preset` | encoder default |
| `vbitrate` | none. Necessary for hardware encoders, for example `{"vcodec": "h264_videotoolbox", "vbitrate": "8M"}` on macOS. Without it, `check` shows a warning |
| `acodec` | `aac` (`libopus` for `.webm`). Audio mode: from the extension |
| `abitrate` | `192k` (`aac`), `128k` (`libopus`) |

`preview` ignores `encode` and uses a fast setting.
