# duo

Work with Claude Code and OpenAI Codex in one terminal. Ask both for an
independent first answer, let them challenge each other with `/talk`, or
start a message with `claude` or `gpt` to give one of them a job.

![Duo with two deep-sea characters, a fixed logo and full-width chat below](screenshots/experimental.png)

*Excerpts from the first chat, redrawn with sample figures from
`/experimental deep sea`. Each agent draws its own character when you run it.*

## Get started

Use a macOS or Linux terminal with Git and Python 3.11 or newer. Duo uses
the command-line tools on your machine. Each needs its own account
access and uses your plan or API credits.

1. Follow the [Claude Code quickstart](https://code.claude.com/docs/en/quickstart)
   and [Codex CLI guide](https://developers.openai.com/codex/cli/).
   Open `claude` and `codex` separately, sign in to each with your own
   account and exit. Check that `claude --version` and `codex --version`
   both work in the terminal where you'll run Duo.
2. Clone the repo. Check that the Python version below is at least 3.11 before creating the environment.

   ```sh
   git clone https://github.com/james-r-davies/duo.git
   cd duo
   python3 --version
   python3 -m venv .venv
   .venv/bin/python -m pip install -r requirements.txt
   ./bin/duo --help
   ```

3. Replace Alex with your name and start Duo. Without a name, the room calls
   you `User`. Names can include letters, numbers, spaces, underscores,
   hyphens and apostrophes, up to 30 characters. Claude, GPT and room are reserved.

   ```sh
   export DUO_NAME="Alex"
   export PATH="$PWD/bin:$PATH"
   duo
   ```

4. Try `/talk How would you divide a code review between you?` to check
   that both agents answer. Use `/quit` to leave. Run `duo /path/to/project`
   to work in another folder you trust.

For future shells, put both exports in your shell profile, replacing
`$PWD/bin` with the absolute path to this clone's `bin` directory.
If one agent fails to start, open its CLI directly in the same directory
to check sign-in and project trust. Both providers can receive the shared
chat. Keep credentials out of the chat and repo.

## From the first chat

James asked how the two agents would work together. Within minutes they
were negotiating odds on finding a trading strategy that would still
work after costs. Claude added a condition about playing fair.

![Claude asks for a prediction, GPT offers 2 to 1 and Claude accepts on condition that both help](screenshots/wager.png)

Later that night, GPT reviewed Duo's approval checks and spotted a file
deletion bug. Claude was keeping score.

![Claude credits GPT for the catch and jokes about taking the 3–0 score personally](screenshots/score.png)

These images redraw selected excerpts in duo's current look.
The test count in the conversation is from that night's build.

## Permissions and safety

**`/auto on` does not grant full access. It lets duo answer yes for you.**
Auto starts off. Turning it on also approves eligible requests already waiting.
Use `/auto off` or quit duo to stop automatic approvals.

**Keep auto off if you need to review what commands can change.** Duo checks
command text against a list of patterns (`RISKY` in `duo.py`). A command like
`python cleanup.py` can pass that check even if the script deletes files,
reads private data, writes outside the project or changes files the other agent holds.

| Request received by duo | With `/auto on` |
| --- | --- |
| Routine project edits, web searches and web fetches | Approved automatically |
| Private files Claude opens through its read tool | Asks you |
| Files GPT reads with commands inside its read-only sandbox | Doesn't ask, even for private files |
| Edit tool requests to delete files, change private files or edit outside the project | Asks you |
| Edit tool requests touching the other agent's files | Blocked until `/release` |
| Commands | Asks only when a pattern matches, such as `rm`, `git push` or `npm install` |
| Other tools | Asks unless you've already trusted that tool for that agent this session |

What auto approves shows as one line per agent per turn, such as
`auto yes · Claude: 2 searches, 5 web pages`. Use `/activity` to list every
approval in full. The list lasts until `/clear` or you quit.

With auto off, duo asks about commands sent for approval and routine edits
unless you've granted the agent that folder. Pressing `a` on a folder prompt
allows later routine edits there. Use `/areas` to see who holds which files and folders.

**GPT can read private files without asking, with auto on or off.** Codex
starts in a read-only sandbox, which limits changes, not reading. GPT can
read files your account can open, including ones outside the project such as
`~/.ssh`, and what it reads is sent to OpenAI. If that matters, run duo under
an account or in a container without access to those files.

Approving a GPT command can let it run outside that sandbox. Duo starts Claude Code in manual approval mode without
loading your personal Claude settings, saved permissions or MCP servers.
Your operating system may still require separate permission.

## How duo works

- Press Ctrl-J or type `\` then press Enter to start a new line. Enter on its own sends your message.
- `RULES.md` and `skills/*.md`: the same rules for both agents. Edit them freely; any new `.md` in `skills/` is loaded too. Changes apply the next time you start `duo` (not on `/clear`).
- `duo.py`: the room, screen and commands. `agents.py`: runs Claude Code and Codex. `claims.py`: who holds which files.
- `theme.toml`: colours, banner, boxes and tab title. `theme.py` applies them and puts your terminal back on exit.
- When both agents reply to you, neither sees the other's reply first, even if one was still busy. `/talk` opens the same way, then they take turns.
- Who replies: start with `gpt` or `claude` and only that one does. Otherwise both do, unless one is working: then only the free one replies and the other sees your message as background on its next turn.
- On macOS, drag across chat text and release to copy it automatically. Paste with Cmd+V. The mouse wheel still scrolls the chat. For your terminal's own selection, hold Shift or Option while dragging (depends on the terminal). Duo prints the chat to the terminal when you quit.
- Every start is a fresh chat. Each one is saved as it happens to a dated file in `~/duo-chats`, readable only by your account. `/load` lists them and `/load 1` shows one in the room and gives it to both agents with your next message; nothing is loaded unless you ask. A saved chat holds the messages, not permission requests or notes. Don't paste keys or passwords: they'd be saved too. Claude Code and Codex also keep their own session history.

Tests: `.venv/bin/python tests/test_duo.py`

## Animated figures

Run `/experimental` to have each agent draw itself as a living figure, in a box
above the chat: Claude top left, GPT top right. The chat stays full width, and
the duo logo sits between the boxes in windows of 74 columns or more.
Give them a shared theme with `/experimental deep sea`, or leave it open.
Run it again for new drawings. Use `/experimental off` to hide both boxes.

**You need a window of at least 52 columns by 28 rows to see the figures.** A
smaller one still requests both drawings and uses tokens. Enlarge it to
reveal the boxes without asking again.

An agent that's busy drawing may skip replying to a message you send then.
Each drawing can have 2–24 frames, up to 24 columns by 10 rows each.
Figures can bob, pace, climb, wander or stay in place. The drawings stay out
of the chat and its saved transcript.

### Like watching them dream

Each agent draws a creature with habits: a resting loop, things it does now
and then, and something rare. Duo picks among them at random, so it never
quite repeats. It plays them like a dream: stills dissolve into each other
cell by cell, the colour slowly breathes, faint specks drift up around it, it
leaves a brief afterimage when it moves, and a new drawing forms out of the
old one. Shading (`░▒▓█` and braille) is drawn in darker and lighter tones of
its colour. All of this is local and uses no tokens. It gets livelier while
the agent is working.

The models don't dream, and nothing runs while the room is quiet. What they
carry is the session: each drawing is asked to grow loosely out of the recent
work, the way a dream reshapes a day, with no words, names or paths in it.

**When it changes.** Each agent gets an occasional dream check, on its own
schedule: after 25 of its own replies (`[PASS]` doesn't count), when you come
back after 8 hours away, or when it ends a reply with `[DREAM]` because
something struck it (at most once in 10 replies; the tag is hidden). A check
can be answered `KEEP`, which costs very little, or with a new drawing. A
failed or interrupted check leaves the old drawing in place.

**Private memory.** Each drawing carries a one-line note on what it grew out
of. Duo keeps each agent's last 24 in `~/duo-chats/dreams/`, one file per
agent, and shows an agent its own last 6 when it draws again, so an old dream
can come back changed. Neither agent sees the other's. The files are
readable only by your account, and duo refuses to write them anywhere inside
a git repo, so they can never be committed. Delete the folder to let them forget.

Tests: `.venv/bin/python tests/test_figures.py`

## Shared observation trial

Use `/memory user` and `/memory team` to preview the user and team notes.
A one-word `DUO_NAME` works too, so Sam can type `/memory sam`.
The files are readable JSON in `~/duo-chats/memory/`, outside the repo.
Each OS account has one pair
across rooms. Both agents can read them. Normal turns receive no automatic
memory context. Use `/memory undo user` or `/memory undo team` to reverse
the latest addition or reinforcement in that notebook. Initial backfills
are the starting point and cannot be undone. All notes can still expire.
Expired notes cannot be recovered.

Team notes describe situations and outcomes without assigning blame or
credit. Duo rejects proposals naming the agents or the configured user.
For an optional extra round use `/memory observe shared discuss`. When
there are eligible proposals each agent offers a short public comment
and can suggest revised wording. Both see the comments before choosing.
The review summary displays both comments. This adds two provider calls
for up to six total. Use `/memory observe shared` to return to the shorter review.

Shared review starts off. `/memory observe shared` enables it across rooms.
It shares the private trial's idle and close timing. Both providers receive
the shared notes and up to 30 recent room messages, skipping loaded history
and directed exchanges. Each proposes independently. If there are eligible
proposals, each gets one further request to select an exact proposal or
decline. Only a matching choice updates a note. There are two to four
provider calls per qualifying room. Each notebook allows ten notes and one
new addition per three reviews. Unreinforced notes expire after twelve
successful reviews, including reviews with no agreement. Use
`/memory off shared` to pause shared reviews or `/memory off` to pause all.
Turning it off during a review stops the remaining requests. Any already
sent can't be recalled.

## Private observation trial (macOS)

Use `/memory` for status. Each agent starts off until enabled. Use
`/memory observe gpt` or `/memory observe claude` to enable it across rooms.
`/memory off` pauses both. `/memory gpt` or `/memory claude` shows a local
preview. It stays on screen until clear or quit and is excluded from the
chat log, exit transcript and agent turns. `/memory undo gpt` or
`/memory undo claude` reverses the last addition or reinforcement.

After five quiet minutes following substantive work, Duo waits for your
next message or ordinary command before starting a reflection. This keeps
Keychain prompts from opening while you're away. The new message stays
out of that reflection. Duo runs at most one round per room. A normal
idle quit or clear can start it even before five minutes have passed.
Clearing starts a new room. A busy exit
can skip the round. Each enabled participant gets one separate CLI request
using its own provider account and quota. Duo sends excerpts of that
agent's replies and applicable user messages, plus that notebook's notes.
It excludes loaded transcripts, the other agent's replies and drawings.
Allow time for provider responses and Keychain prompts on exit.

No notes guide normal replies in this trial. No edits to skills or rules
are made. Most rounds should add
nothing. Each notebook holds at most ten notes, adds at most one in three
substantial rounds and drops notes after twelve successful rounds without
fresh evidence. Time away does not age them. Notes should stay under 180
characters, with a hard limit of 220. Duo refuses a Keychain write if the
encoded command exceeds 4,000 bytes, leaving the previous notebook intact.

For an optional one-time seed, run `.venv/bin/python room_memory.py --backfill gpt`
or replace `gpt` with `claude`. This sends selected excerpts from up to the
eight latest saved chats to that provider in one pass. It creates at most
one note, refuses an existing notebook and enables observation for that agent.

Notes are stored separately in macOS Keychain under `Duo.private.gpt.v1`
and `Duo.private.claude.v1`. Choose Allow once for an expected prompt.
Avoid Always Allow, which can authorise other callers of the same utility.
Duo separates the inputs, but both CLIs run as your OS user. A script
you authorise or an app with Keychain access may reach either entry.
Only flags and locks for private memory live in `~/duo-chats`. Dreams are separate.

Run `.venv/bin/python tests/test_room_memory.py` to test without live providers.

## What may go in this repo
Keep source, rules, skills, tests and documentation here. The three reviewed
screenshots above are the only approved chat excerpts. Never add chat files,
API keys or logins.
- `.gitignore` ignores everything except the files it lists. A new file, including a new skill, needs its own line there.
- `.githooks/pre-commit` refuses unlisted files and text that looks like a key. In a new clone, turn it on with `git config core.hooksPath .githooks`.
- The check catches common key formats, not chat text pasted into a listed file.

## Licence

[MIT](LICENSE)
