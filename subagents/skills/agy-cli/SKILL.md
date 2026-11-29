---
name: agy-cli
description: Run the Antigravity CLI (`agy -p`) non-interactively, or start it as an interactive agent, to delegate a coding, review, or analysis task to a separate model. Use whenever the user asks to invoke "agy" or "antigravity".
argument-hint: "[A | B | B auto | B ro] <task>"
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/scripts/hc-run.sh *), Bash(hc wait *), Bash(hc read *), Bash(hc get *)
---

For more information, run `agy help`, or read `antigravity.google/docs`. If the online documentation and `agy help` are different, use `agy help`. For hc, run `hc --skill`.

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

- Use `-p`. `agy` without `-p` starts an interactive TUI.
- Use `--effort low`. Do not set `--model`. The file `settings.json` sets the model.
- Add the project with `--add-dir "$PWD"`. In `-p`, the workspace root is `~/.gemini/antigravity-cli/scratch`.
- Put all context in the prompt string. In `-p`, `agy` does not read stdin.
- Add `--disable-slash-commands`. If a prompt starts with `/` and this flag is not there, `agy` runs the slash command.
- The settings file can set `agentMode` to `auto`. Then `agy -p` changes files and runs safe commands without a dialog. Mode A uses a task agent with `tools: [read_file]` and an empty `agentMode`. Then `agy` can only read files.
- When `HC_TERMINAL_ID` is set, the agent operates in a child terminal of herdr-core (`hc`). When it is empty, Mode A operates without a terminal, and you cannot use Mode B.
- Do not use `--dangerously-skip-permissions` without an instruction from the user. This flag gives approval for all tools.

# Task scope

Write these items to `$d/system.md`. The command adds this text to the built-in system prompt of the agent.

- The role, for example "You are a code reviewer."
- The files and directories to examine.
- The limits, for example "Do not change files. Do not start other agents."
- The output format.

`agy` reads AGENTS.md from the project directory and its parent directories. `agy` has no flag for a system prompt. The command makes a task agent in `$d/.agents/agents/` from `system.md` and uses it with `--agent`. The `tools` list of the agent is a hard limit.

# Mode A: code review and analysis

1. Make a directory: `d=$(mktemp -d "${TMPDIR:-/tmp}/agy.XXXXXX"); echo "$d"`. In the next steps, use the path that the command shows.
2. Write the scope to `$d/system.md` and the prompt to `$d/prompt.md`.
3. Write this command to `$d/cmd.sh`. The terminal shows the tool steps and the output text:

   ```sh
   n="task-$(basename "$d" | tr -dc 'a-zA-Z0-9' | tr 'A-Z' 'a-z')"
   mkdir -p "$d/.agents/agents"
   {
     printf -- '---\nname: %s\ndescription: Task agent.\ntools: [read_file]\n---\n\n' "$n"
     cat "$d/system.md"
   } >"$d/.agents/agents/$n.md"
   agy --add-dir "$PWD" --add-dir "$d" --agent "$n" --settings '{"agentMode":""}' --effort low \
     --disable-slash-commands --output-format stream-json --print-timeout 30m \
     -p "$(cat "$d/prompt.md")" </dev/null 2>"$d/err" | tee "$d/events.jsonl" | jq -rj --unbuffered '
     if .event=="step_update" and .step_update.step_type=="tool" and .step_update.state!="DONE"
       then "\n[" + .step_update.state + " " + (.step_update.tool_name // "") + "]\n"
     elif .event=="step_update" then (.step_update.text_delta // "")
     elif .event=="result" then "\n[" + .result.status + "]\n" else empty end'
   rc=$?
   jq -c 'select(.event=="result").result' "$d/events.jsonl" >"$d/out.json"
   jq -r '.response // empty' "$d/out.json" >"$d/out.md"
   exit "$rc"
   ```

4. Run the script with `run_in_background: true`: `${CLAUDE_PLUGIN_ROOT}/scripts/hc-run.sh --name agy-<task> "$d"`. The name has 1-32 characters: `a-z`, `0-9`, `-` and `_`.
5. Wait for the task notification. The script shows `terminal=` and `rc=`.
6. Do the steps in "Result check". Then read `$d/out.md`.

With these tools, `agy` cannot run `git`. For a code review of changes, write the diff to a file before step 4, for example `git diff main... >"$d/diff.patch"`. In the prompt, give the path of the file.

For two or more tasks at the same time, use a different `$d` and a different name for each agent.

The script runs `cmd.sh` in your directory with `pipefail`. When the command stops, the terminal closes. To read its screen after this, run `hc read <terminal> --lines 200`.

# Command rules

To let the agent run shell commands, change `tools: [read_file]` to `tools: [read_file, run_command]`. Then `agy` runs only the commands that have an `allow` rule. The file `${CLAUDE_SKILL_DIR}/command-rules.json` contains `allow` rules for commands that show data.

All projects use the settings file. Before you install the rules, get approval from the user. If `jq -e '.permissions.allow | index("command(git status)")' ~/.gemini/antigravity-cli/settings.json` shows `null`, the rules are not installed. After the approval, run:

```sh
f=~/.gemini/antigravity-cli/settings.json
cp -p "$f" "$f.bak"
jq -s '.[0] * {permissions: {allow: (((.[0].permissions.allow // []) + .[1].permissions.allow) | unique)}}' \
  "$f" "${CLAUDE_SKILL_DIR}/command-rules.json" >"$f.tmp" && mv "$f.tmp" "$f"
```

A rule lets a command run when the command starts with the rule text. The arguments of the command have no effect on this.

# Result check

```sh
jq -e '.status == "SUCCESS" and ((.response // "") != "" or .structured_output != null)' "$d/out.json"
```

| Signal | Action |
|---|---|
| `rc` is 1 or 2 | A flag, model or agent name is not correct. Read `$d/err`. Change the command. |
| `rc=3`, `AGY_ERROR` in `$d/err` | A model or API error stopped the turn. Read the error line. If the error line shows that you can try again, run the command again. |
| Empty `response`, `denied_actions` is not null | A tool has no permission. See "Command rules". |
| Empty `response`, `print timeout after` in `$d/err` | Increase `--print-timeout`, or divide the task. |

`status: "SUCCESS"` does not show that the result is correct.

# Next prompt in the same conversation

Find `conversation_id` in `$d/out.json`. Run the next prompt with `--conversation <ID>`. Use the flags from that command again.

Do not use `-c` while other `agy` tasks are in progress in the same directory. This flag can select a different conversation.
