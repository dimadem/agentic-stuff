---
name: codex-cli
description: Run the Codex CLI (`codex exec`) non-interactively, or start it as an interactive agent, to delegate a coding, review, or analysis task to a separate model. Use whenever the user asks to invoke "codex".
argument-hint: "[A | B | B auto | B ro] <task>"
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/scripts/hc-run.sh *), Bash(hc wait *), Bash(hc read *), Bash(hc get *)
---

For more information, run `codex exec --help` or `codex exec <subcommand> --help`. For hc, run `hc --skill`.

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

- Use `codex exec`. `codex` without a subcommand starts an interactive TUI.
- Set `-s` in each command. Use `read-only` for code review and analysis.
- Do not set `-m` or `model_reasoning_effort`. The file `~/.codex/config.toml` sets them.
- Add `--strict-config`. Without this flag, Codex ignores a `-c` key that is not correct and shows no error.
- When `HC_TERMINAL_ID` is set, the agent operates in a child terminal of herdr-core (`hc`). When it is empty, Mode A operates without a terminal, and you cannot use Mode B.
- Do not use `--dangerously-bypass-approvals-and-sandbox` (alias `--yolo`) or `--dangerously-bypass-hook-trust` without an instruction from the user. These flags remove the sandbox, the approvals or the hook trust.

# Task scope

Write these items to `$d/system.md`. The command adds this text to the built-in system prompt of the agent.

- The role, for example "You are a code reviewer."
- The files and directories to examine.
- The limits, for example "Do not change files. Do not start other agents."
- The output format.

Codex reads AGENTS.md from the project directory and its parent directories. It does not read CLAUDE.md. If the project has only CLAUDE.md, add `-c 'project_doc_fallback_filenames=["CLAUDE.md"]'`. Do not change the scope flag: the keys `instructions` and `model_instructions_file` replace the built-in system prompt.

# Mode A: code review and analysis

1. Make a directory: `d=$(mktemp -d "${TMPDIR:-/tmp}/codex.XXXXXX"); echo "$d"`. In the next steps, use the path that the command shows.
2. Write the scope to `$d/system.md` and the prompt to `$d/prompt.md`.
3. Write this command to `$d/cmd.sh`. The terminal shows the tool steps and the output text:

   ```sh
   codex exec --strict-config -C "$PWD" -s read-only --color never \
     -c "developer_instructions=$(jq -Rs . <"$d/system.md")" \
     -o "$d/out.md" - <"$d/prompt.md" 2>&1 | tee "$d/log"
   ```

4. Run the script with `run_in_background: true`: `${CLAUDE_PLUGIN_ROOT}/scripts/hc-run.sh --name codex-<task> "$d"`. The name has 1-32 characters: `a-z`, `0-9`, `-` and `_`.
5. Wait for the task notification. The script shows `terminal=` and `rc=`.
6. Do the steps in "Result check". Then read `$d/out.md`.

For a code review of changes, change `- <"$d/prompt.md"` to `review --base main </dev/null`. Other scopes are `--uncommitted` and `--commit <SHA>`.

For two or more tasks at the same time, use a different `$d` and a different name for each agent.

The script runs `cmd.sh` in your directory with `pipefail`. When the command stops, the terminal closes. To read its screen after this, run `hc read <terminal> --lines 200`.

# Result check

| Signal | Action |
|---|---|
| `rc=0`, `out.md` has text | Read the output. Make sure that it does the task. `rc=0` does not show that the output is correct. |
| `rc=0`, `out.md` is empty | Read `$d/log`. |
| `rc` is not 0 | Read `$d/log`. Tell the user the error line. |
| `unknown configuration field` | A `-c` key is not correct. Correct the key. |
| `Not inside a trusted directory` | Add `--skip-git-repo-check`. |

# Next prompt in the same session

Find the session ID with `grep -m1 '^session id:' "$d/log"`. Then use `codex exec --strict-config -C "$PWD" -s read-only --color never -o "$d/out2.md" resume <ID> - <"$d/prompt2.md"`. The session keeps the scope.

Put `-C` and `-s` before `resume`. Do not use `resume --last` while other Codex tasks are in progress in the same directory. This command can select a different session.
