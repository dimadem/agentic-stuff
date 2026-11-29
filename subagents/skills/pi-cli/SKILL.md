---
name: pi-cli
description: Run the Pi coding agent CLI (`pi -p`) non-interactively, or start it as an interactive agent, to delegate a coding, review, or analysis task to a separate model. Use whenever the user asks to invoke "pi".
argument-hint: "[A | B | B auto | B ro] <task>"
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/scripts/hc-run.sh *), Bash(hc wait *), Bash(hc read *), Bash(hc get *)
---

For more information, run `pi --help`. For hc, run `hc --skill`.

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

For Mode B, read `${CLAUDE_SKILL_DIR}/mode-b.md`. In that file, `<hc-run>` is `${CLAUDE_PLUGIN_ROOT}/scripts/hc-run.sh`, and `<approve-gate>` is `${CLAUDE_PLUGIN_ROOT}/scripts/pi-approve-gate.ts`.

# Rules

- Use `-p`. `pi` without `-p` starts an interactive TUI.
- Do not set `--provider`, `--model` or `--thinking`. The file `~/.pi/agent/settings.json` sets the model.
- Put all context in the prompt string. Do not start a prompt with `/`. Put `--` before the prompt, because a prompt can start with `-`.
- `pi` has no approval dialogs. With the default tools, `pi` changes files and runs shell commands without a question. For code review and analysis, use `--tools read,grep,find,ls`.
- Add `--no-approve`. Then `pi` does not load the `.pi` directory of the project and shows no trust dialog.
- When `HC_TERMINAL_ID` is set, the agent operates in a child terminal of herdr-core (`hc`). When it is empty, Mode A operates without a terminal, and you cannot use Mode B.

# Task scope

Write these items to `$d/system.md`. The command adds this text to the built-in system prompt of the agent.

- The role, for example "You are a code reviewer."
- The files and directories to examine.
- The limits, for example "Do not change files. Do not start other agents."
- The output format.

`pi` reads AGENTS.md and CLAUDE.md from the project directory and its parent directories. Do not change the scope flag: `--system-prompt` replaces the built-in system prompt. If the file does not exist, `pi` uses the path as the text and shows no error, so the command examines the file first.

# Mode A: code review and analysis

1. Make a directory: `d=$(mktemp -d "${TMPDIR:-/tmp}/pi.XXXXXX"); echo "$d"`. In the next steps, use the path that the command shows.
2. Write the scope to `$d/system.md` and the prompt to `$d/prompt.md`.
3. Write this command to `$d/cmd.sh`. The terminal shows the tool steps and the output text:

   ```sh
   test -s "$d/system.md" || {
     echo "error: $d/system.md is empty" >&2
     exit 2
   }
   pi -p --mode json --no-approve --tools read,grep,find,ls --append-system-prompt "$d/system.md" \
     -- "$(cat "$d/prompt.md")" </dev/null 2>"$d/err" \
     | tee "$d/events.jsonl" | jq -rj --unbuffered '
     if .type=="tool_execution_start" then "\n[" + .toolName + " " + (.args | tojson) + "]\n"
     elif .type=="message_update" and .assistantMessageEvent.type=="text_delta"
       then .assistantMessageEvent.delta
     elif .type=="agent_end" then "\n[" + (.messages[-1].stopReason // "") + "]\n" else empty end'
   rc=$?
   jq -c 'select(.type=="agent_end") | .messages[-1]' "$d/events.jsonl" >"$d/out.json"
   jq -r '[.content[]? | select(.type=="text") | .text] | join("")' "$d/out.json" >"$d/out.md"
   exit "$rc"
   ```

4. Run the script with `run_in_background: true`: `${CLAUDE_PLUGIN_ROOT}/scripts/hc-run.sh --name pi-<task> "$d"`. The name has 1-32 characters: `a-z`, `0-9`, `-` and `_`.
5. Wait for the task notification. The script shows `terminal=` and `rc=`.
6. Do the steps in "Result check". Then read `$d/out.md`.

With these tools, `pi` cannot run `git`. For a code review of changes, write the diff to a file before step 4, for example `git diff main... >"$d/diff.patch"`. In the prompt, give the path of the file.

For two or more tasks at the same time, use a different `$d` and a different name for each agent.

The script runs `cmd.sh` in your directory with `pipefail`. When the command stops, the terminal closes. To read its screen after this, run `hc read <terminal> --lines 200`.

# Result check

```sh
jq -e '.stopReason == "stop" and ([.content[]? | select(.type=="text")] | length > 0)' "$d/out.json"
```

| Signal | Action |
|---|---|
| `rc=2`, `system.md is empty` | Write the scope to `$d/system.md`. |
| `rc=1`, `$d/out.json` is empty | A flag or model is not correct, or `pi` cannot connect. Read `$d/err`. |
| `stopReason` is `error` | Read `errorMessage` in `$d/out.json`. If the error shows that you can try again, run the command again. |
| `stopReason` is `aborted` | The turn stopped before the end. Run the command again, or divide the task. |
| Empty `$d/out.md` | Read `$d/events.jsonl`. |

`stopReason: "stop"` does not show that the result is correct.

# Next prompt in the same session

Find the session ID with `jq -r 'select(.type=="session").id' "$d/events.jsonl"`. Add `--session <ID>` to the command. Use the other flags from that command again.

Do not use `-c` while other `pi` tasks are in progress in the same directory. This flag can select a different session.
