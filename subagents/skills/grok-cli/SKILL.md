---
name: grok-cli
description: Run the Grok Build CLI (`grok -p`) non-interactively, or start it as an interactive agent, to delegate a coding, review, or analysis task to a separate model. Use whenever the user asks to invoke "grok".
argument-hint: "[A | B | B auto | B ro] <task>"
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/scripts/hc-run.sh *), Bash(hc wait *), Bash(hc read *), Bash(hc get *)
---

For more information, run `grok --help`, or read `~/.grok/docs/user-guide/14-headless-mode.md`. For hc, run `hc --skill`.

# Mode

Arguments: `$ARGUMENTS`

The first words of the arguments select the mode. The other words are the task.

| First words | Mode | Use for |
|---|---|---|
| `A`, or no mode word | Mode A: one headless run | Code review and analysis. The agent writes the result to a file. |
| `B` | Mode B: interactive agent | Changes to files. The user gives approval for each change. |
| `B auto` | Mode B: interactive agent | Changes to files with few or no dialogs. |
| `B ro` | Mode B: interactive agent | A read-only task that needs more instructions from the user. |

If there is no mode word and the task changes files, tell the user to select the mode. Use `B auto` only when the user writes it.

For Mode B, read `${CLAUDE_SKILL_DIR}/mode-b.md`. In that file, `<hc-run>` is `${CLAUDE_PLUGIN_ROOT}/scripts/hc-run.sh`.

# Rules

- Use `--prompt-file` or `-p`. `grok` without these flags starts an interactive TUI.
- Do not set `-m` or `--effort`. The file `~/.grok/config.toml` sets the model and the effort level.
- Do not start a prompt with `/`. Grok runs a prompt that starts with `/` as a slash command.
- In `-p`, Grok cannot show an approval dialog. When a tool call needs an approval, Grok does not run it, and the turn stops with `stopReason: "cancelled"` and exit code 0. Mode A uses only tools that need no approval. `--disallowed-tools` removes the MCP tools that `--tools` keeps.
- When `HC_TERMINAL_ID` is set, the agent operates in a child terminal of herdr-core (`hc`). When it is empty, Mode A operates without a terminal, and you cannot use Mode B.
- Do not use `--always-approve` (alias `--yolo`) or `--permission-mode bypassPermissions` without an instruction from the user. These flags give approval for all tools.

# Task scope

Write these items to `$d/system.md`. The command adds this text to the built-in system prompt of the agent.

- The role, for example "You are a code reviewer."
- The files and directories to examine.
- The limits, for example "Do not change files. Do not start other agents."
- The output format.

Grok reads AGENTS.md and CLAUDE.md only in a trusted directory, and shows no warning when it does not read them. In a directory that is not trusted, the command adds these files of the current directory to the scope. Do not use `--trust`: this flag saves the trust decision and enables the hooks and MCP servers of the project. Do not change the scope flag: `--system-prompt-file` and `--system-prompt-override` replace the built-in system prompt. `--rules` does not read a file, so the command uses `$(cat ...)`.

# Mode A: code review and analysis

1. Make a directory: `d=$(mktemp -d "${TMPDIR:-/tmp}/grok.XXXXXX"); echo "$d"`. In the next steps, use the path that the command shows.
2. Write the scope to `$d/system.md` and the prompt to `$d/prompt.md`.
3. Write this command to `$d/cmd.sh`. The terminal shows the tool steps and the output text:

   ```sh
   rules=$(cat "$d/system.md")
   if ! grok inspect --json 2>/dev/null | jq -e '.projectTrusted' >/dev/null; then
     for f in AGENTS.md CLAUDE.md; do
       [ -f "$f" ] && rules+=$(
         printf '\n\n# %s\n\n' "$f"
         cat "$f"
       )
     done
   fi
   grok --prompt-file "$d/prompt.md" --rules "$rules" --tools read_file,grep,list_dir \
     --disallowed-tools search_tool,use_tool --output-format streaming-json \
     </dev/null 2>"$d/err" | tee "$d/events.jsonl" | jq -rj --unbuffered '
     if .type=="tool_call" then "\n[" + .toolName + " " + (.rawInput | tojson) + "]\n"
     elif .type=="text" then .data
     elif .type=="end" or .type=="error" then "\n[" + .type + " " + (.stopReason // .message // "") + "]\n"
     else empty end'
   rc=$?
   jq -c 'select(.type=="end" or .type=="error")' "$d/events.jsonl" | tail -n 1 >"$d/out.json"
   jq -rj 'select(.type=="text").data' "$d/events.jsonl" >"$d/out.md"
   exit "$rc"
   ```

4. Run the script with `run_in_background: true`: `${CLAUDE_PLUGIN_ROOT}/scripts/hc-run.sh --name grok-<task> "$d"`. The name has 1-32 characters: `a-z`, `0-9`, `-` and `_`.
5. Wait for the task notification. The script shows `terminal=` and `rc=`.
6. Do the steps in "Result check". Then read `$d/out.md`.

With these tools, `grok` cannot run `git`. For a code review of changes, write the diff to a file before step 4, for example `git diff main... >"$d/diff.patch"`. In the prompt, give the path of the file.

For two or more tasks at the same time, use a different `$d` and a different name for each agent.

The script runs `cmd.sh` in your directory with `pipefail`. When the command stops, the terminal closes. To read its screen after this, run `hc read <terminal> --lines 200`.

# Result check

```sh
jq -e '.type == "end" and .stopReason == "end_turn"' "$d/out.json" && test -s "$d/out.md"
```

| Signal | Action |
|---|---|
| `rc=1`, `$d/out.json` is empty | A flag is not correct, or `grok` cannot connect. Read `$d/err`. If the error is about authentication, tell the user to run `grok login`. |
| `.type` is `error` | Read `message` in `$d/out.json` and `$d/err`. |
| `stopReason` is `cancelled`, `permission required` in `$d/err` | A tool call needs an approval. Use only the tools in "Mode A", or use Mode B. |
| `stopReason` is `max_tokens` or `max_turn_requests` | The turn stopped before the end. Divide the task. |
| Empty `$d/out.md` | Read `$d/events.jsonl`. |

`stopReason: "end_turn"` does not show that the result is correct.

# Next prompt in the same session

Find the session ID with `jq -r '.sessionId' "$d/out.json"`. Add `-r <ID>` to the command. Use the other flags from that command again.

Do not use `-c` while other `grok` tasks are in progress in the same directory. This flag can select a different session.
