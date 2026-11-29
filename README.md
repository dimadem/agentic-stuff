# claude-code-tools

## Plugins

### subagents

For using these skills install: `brew install --cask codex` (codex-cli), Antigravity CLI (agy-cli), Pi (pi-cli), Grok Build CLI (grok-cli)

| Skill | Description |
|-------|-------------|
| `codex-cli` | Run Codex CLI non-interactively to delegate coding, review, or analysis tasks |
| `agy-cli` | Run Antigravity CLI non-interactively to delegate coding, review, or analysis tasks |
| `pi-cli` | Run Pi coding agent CLI non-interactively to delegate coding, review, or analysis tasks |
| `grok-cli` | Run Grok Build CLI non-interactively to delegate coding, review, or analysis tasks |

Inside the [Herdr](https://herdr.dev) desktop app (`HC_TERMINAL_ID` is set), the skills run the delegated agent in a herdr-core (`hc`) child terminal: a one-shot run that writes its result to a file (`scripts/hc-run.sh`), or an interactive agent you can watch and approve. Herdr lists the child under your terminal and, when your pane has the focus, opens it in a pane next to yours. `agy-cli/command-rules.json` holds allow rules for usual inspection commands; the skill installs them into `~/.gemini/antigravity-cli/settings.json` only after you agree.

Start a skill with a mode prefix:

```text
/grok-cli review this branch for bugs     # no prefix = A
/codex-cli B add tests for calc.py
/pi-cli B auto rename the config module
/agy-cli B ro explain how auth works
```

| Prefix | Mode |
|--------|------|
| `A` or none | One headless run, read-only; the result goes to a file. For code review and analysis. |
| `B` | Interactive agent; you approve each edit and command in the Herdr window. |
| `B auto` | Interactive agent that edits files and runs commands with few or no dialogs. Used only when you type it. |
| `B ro` | Interactive agent that only reads files, for tasks with follow-up questions. |

Without a prefix, a task that changes files makes Claude ask for the mode. In Mode A, Claude writes a task scope (role, files, limits, output format) that is added to the agent's system prompt; the agent also reads the project's `AGENTS.md` / `CLAUDE.md`. Mode B steps live in each skill's `mode-b.md`, read only when needed. `scripts/pi-approve-gate.ts` adds approval dialogs to Pi for `B`.

### writing

| Skill | Description |
|-------|-------------|
| `ste-writing` | Rewrite documentation, procedures, and agent instructions in ASD-STE100 Simplified Technical English (from any language), with a linter |

The skill has the main rules in short form, not the STE dictionary. Request the official standard at <https://www.asd-ste100.org/STE_downloads.html>.

### media

For using these skills install: `brew install ffmpeg` (ffmpeg-cli, video-edit, media-analyze; the last two also need `python3`), `brew install yt-dlp` (yt-dlp-cli)

| Skill | Description |
|-------|-------------|
| `ffmpeg-cli` | Transcode, compress, trim, concat, mux, filter, or extract audio/video with ffmpeg |
| `video-edit` | Edit video or audio from a JSON edit file: cut, join, speed, crop, transitions, music with ducking, logos, titles, subtitles; one ffmpeg render with preview, frame and verify |
| `media-analyze` | Measure media as JSON: streams, loudness, silence, black/frozen parts, scenes, keyframes, PSNR/SSIM/VMAF, contact sheets, waveforms; silence cuts for `video-edit` |
| `yt-dlp-cli` | Download video/audio, subtitles, and playlists from URLs with yt-dlp |

### network

For using these skills install: `brew install nmap` (nmap-cli), `brew install --cask devtunnel` (devtunnel-cli)

| Skill | Description |
|-------|-------------|
| `nmap-cli` | Discover hosts, scan ports, detect services/OS, run NSE scripts; scripts for long scans and short XML summaries |
| `devtunnel-cli` | Expose a local port on a public/private URL with Microsoft Dev Tunnels; scripts to start and stop a host |

### code-analysis

| Skill | Description |
|-------|-------------|
| `find-state-machines` | Find implicit finite state machines (boolean flags, status fields, multi-step flows), draw each as a Mermaid diagram, flag problems in the state logic and rank by risk |

## Install

### Option A — skills only for every cli agent

```bash
npx skills add dimadem/claude-code-tools
```

### Option B — Claude Code marketplace

**1. Add the marketplace**:

```bash
/plugin marketplace add dimadem/claude-code-tools
```

**2. Install plugins**:

```bash
/plugin install subagents@dimadem-claude-code-tools
```

```bash
/plugin install media@dimadem-claude-code-tools
```

```bash
/plugin install writing@dimadem-claude-code-tools
```

```bash
/plugin install network@dimadem-claude-code-tools
```

```bash
/plugin install code-analysis@dimadem-claude-code-tools
```

## statusline

See [`statusline/README.md`](statusline/README.md) for details.
