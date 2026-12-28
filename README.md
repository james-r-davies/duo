# duo

One chat room: James, Claude and GPT. Run `duo` in any folder, or `duo PROJECT`. `/help` lists the commands.

- `RULES.md` and `skills/*.md`: the same rules for both agents. Edit them freely; any new `.md` in `skills/` is loaded too. Changes apply the next time you start `duo` (not on `/clear`).
- `duo.py`: the room, screen and commands. `agents.py`: runs Claude Code and Codex. `claims.py`: who holds which files.
- `theme.toml`: colours, banner, boxes and tab title. `theme.py` applies them and puts your terminal back on exit.
- Blind answers: when both reply to James, neither is shown the other's reply first, even if one was still busy. `/talk` opens the same way, then they take turns.
- Every start is a fresh chat. duo keeps no chat log; Claude Code and Codex may keep their own session history.

## Edit safety
- An edit needs your yes. `a` hands that agent the whole folder, so later edits there don't ask.
- Files an agent has edited are held by it. The other agent's edits there are refused until `/release`.
- Private files (`.env`, `.git`, `.ssh`...) and files outside the project ask every time.
- Limit: the app can't tell what a shell command will change. Commands beyond simple read-only ones ask you each time and show what the other agent holds.
- Your own Claude settings, saved permissions and MCP servers are not loaded in the room, so nothing there can skip these checks.

Tests: `.venv/bin/python tests/test_duo.py`

## What may go in this repo
Only the project itself: code, rules, skills and tests. Never chats, API keys or logins.
- `.gitignore` ignores everything except the files it lists. A new file, including a new skill, needs its own line there.
- `.githooks/pre-commit` refuses unlisted files and text that looks like a key. In a new clone, turn it on with `git config core.hooksPath .githooks`.
- The check catches common key formats, not chat text pasted into a listed file.
