"""duo: one chat room with James, Claude and GPT."""
import asyncio
import io
import json
import os
import re
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from prompt_toolkit import Application
from prompt_toolkit.application import get_app
from prompt_toolkit.completion import WordCompleter
from prompt_toolkit.filters import Condition
from prompt_toolkit.formatted_text import ANSI, to_formatted_text
from prompt_toolkit.history import InMemoryHistory
from prompt_toolkit.input.ansi_escape_sequences import ANSI_SEQUENCES
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.keys import Keys
from prompt_toolkit.mouse_events import MouseButton, MouseEventType
from prompt_toolkit.formatted_text.utils import fragment_list_to_text
from prompt_toolkit.layout.utils import explode_text_fragments
from prompt_toolkit.layout import ConditionalContainer, Dimension, Float, FloatContainer, HSplit, Layout, VSplit, Window
from prompt_toolkit.layout.menus import CompletionsMenu
from prompt_toolkit.layout.controls import FormattedTextControl, UIContent, UIControl
from prompt_toolkit.styles import Style
from prompt_toolkit.widgets import TextArea
from rich import box
from rich.align import Align
from rich.console import Console, Group
from rich.markdown import Markdown, TableElement
from rich.padding import Padding
from rich.panel import Panel
from rich.text import Text
from rich.theme import Theme

import figures
import room_memory
import theme
from agents import GPT, AgentError, Claude
from claims import Claims, grantable, inside, norm, sensitive

# The two ways terminals report Shift-Enter. Many just send Enter, which can't be told apart.
ANSI_SEQUENCES.update({"\x1b[27;2;13~": Keys.ControlJ, "\x1b[13;2u": Keys.ControlJ})
HERE = Path(__file__).resolve().parent


def display_name(value):
    value = value.strip()
    if not re.fullmatch(r"[\w'-][\w' -]{0,29}", value) or value.lower() in {"claude", "gpt", "room"}:
        return "User"
    return value


PERSON = display_name(os.environ.get("DUO_NAME", "User"))
LOOK, LOOK_PROBLEMS = theme.load()
STYLES = Theme({"dim": LOOK["quiet"], "markdown.code": f"bold {LOOK['question']}",
                "markdown.block_quote": LOOK["quiet"]})
LOGO = """\
     _
  __| |_   _  ___
 / _` | | | |/ _ \\
| (_| | |_| | (_) |
 \\__,_|\\__,_|\\___/"""
HELP = """\
just type          both reply, or only the free one if the other is working
gpt ... / claude ...   start with a name (@ is optional) and only that one replies
new line           Ctrl-J, or type \\ then Enter   (Option-Enter and Shift-Enter work in some terminals)
/talk TOPIC        both answer blind, then discuss it, 2 turns each
/talk long TOPIC   6 turns each   (or a number: /talk 10 TOPIC)
/turns N           how many times they may answer each other after a normal message (now {turns})
/models            models and usage
/model gpt NAME    switch model   (or: /model claude NAME)
/project NAME      send both into a project   (or: /project claude NAME)
/areas             who holds which files
/release claude    free the files an agent holds   (or gpt, or all)
/auto on           say yes for you until you close duo   (or: /auto off). Still asks about deleting,
                   pushing, installing, private files and edits outside the project
/activity          everything /auto has said yes to, in full   (the chat shows one summary line per turn)
/memory            observation status. View or undo user, team, gpt or claude
                   /memory observe shared [discuss] uses both providers. /memory off pauses all
/experimental      each draws an animated figure above the chat  (or: /experimental animal, /experimental off).
                   Playback is local. Occasional redraw checks use tokens. Needs a window of 52 by 28 or more
/stop              stop them both   (or Ctrl-C, or just one: /stop gpt)
PgUp / PgDn        scroll chat   (also the mouse wheel, or Ctrl-B / Ctrl-F)
/load              list your saved chats   (/load 1 puts one on screen and gives it to both of them)
/clear             wipe the chat and start fresh
/quit              leave   (or Ctrl-D). Every chat is saved in ~/duo-chats"""
ACTIONS = {"command": ("command", "commands"), "edit": ("edit", "edits"),  # what /auto can say yes to
           "WebSearch": ("search", "searches"), "WebFetch": ("web page", "web pages")}
COMMANDS = ["/talk", "/turns", "/models", "/model", "/project", "/areas", "/release", "/auto", "/activity", "/stop",
            "/memory", "/experimental", "/load", "/clear", "/help", "/quit", "@claude", "@gpt"]
LOAD_LIMIT = 100_000  # characters of a loaded chat the agents are given; James always sees all of it
# Commands /auto still asks about. A best effort: a script can delete things without saying so here.
RISKY = re.compile(r"""
    (?<![\w.-])(rm|rmdir|unlink|trash|shred|truncate|dd|mkfs\w*|sudo|ssh|scp|sftp|rsync|osascript|mail|sendmail)(?![\w-])
    | (?<![\w.])(delete|destroy|prune|purge|remove|uninstall|install|push|publish|deploy|upgrade)(?!\w)  # after any tool
    | (?i:\bdrop\s+(table|database|schema)\b|\bdelete\s+from\b)
    | (?<![\w.-])(yarn|bundle)(\s+-\S+)*\s*($|[;&|'"\n])  # on their own, these install
    | (?<![\w.-])(conda|mamba)\b[^|;&\n]*?\s(create|env)\b
    | (?<![\w.-])(docker|podman)\b[^|;&\n]*?\s(pull|down|kill)\b
    | (?<![\w.-])(kubectl|terraform|helm)\b[^|;&\n]*?\s(apply|replace|rollback)\b
    | (?<![\w.-])(vercel|netlify)(?![\w.-])
    | rmtree | \.unlink\( | os\.(remove|unlink|rmdir) | \bunlinkSync\b | \brmSync\b
    | \bgit\b[^|;&\n]*?\s(push|clean|reset|restore|checkout|rm|rebase|filter-branch|stash\s+(drop|clear)|branch\s+-[dD]|tag\s+-d)\b
    | (?<![\w.-])gh\s
    | (?<![\w.-])(pip3?|npm|pnpm|yarn|bun|brew|cargo|gem|apt|apt-get|uv|conda|poetry|pipx|go)\b[^|;&\n]*?\s
        (install|i|ci|add|get|uninstall|remove|sync|upgrade|update|publish)\b
    | (?<![\w.-])(npx|uvx|pipx)\s
    | \b(curl|wget)\b[^\n]*(\s(-X|--request|-d|--data[\w-]*|--json|-F|--form[\w-]*|-T|--upload-file|--post[\w-]*)[\s=]|\|\s*(ba|z)?sh\b)
    | (?<!\w)\.(env|ssh|aws|gnupg|codex|claude|git/)
    """, re.X)


def clean(s):
    """Drop control characters so nothing an agent writes can redraw the screen."""
    return "".join(c for c in s.expandtabs(4) if c == "\n" or (c.isprintable() or c == "\u200d"))


def short(path):
    home = str(Path.home())
    return "~" + path[len(home):] if path == home or path.startswith(home + "/") else path


def load_rules(me, other):
    parts = [f"You are {me}, in a live chat room called duo with {PERSON} and {other}. "
             "Messages arrive labelled with who said them. Reply with your message only, without a label."]
    parts += [f.read_text() for f in [HERE / "RULES.md", *sorted((HERE / "skills").glob("*.md"))]]
    return "\n\n".join([parts[0], *(part.replace("James", PERSON) for part in parts[1:])])


def parse_talk(arg):
    """'long topic' / '10 topic' / 'topic' -> (turns each, topic)"""
    first, rest = (arg.split(None, 1) + ["", ""])[:2]  # the topic may start on a new line
    if first.lower() == "long":
        return 6, rest.strip()
    if first.isdigit() and rest.strip():
        return max(1, min(int(first), 30)), rest.strip()
    return 2, arg.strip()


def read_chat(path):
    """A saved chat -> [(speaker, only-for or None, time, text)]. The other half of Room.save."""
    parts = re.split(r"(?:\A|(?<=\n---\n\n))\*\*([\w' -]{1,30})(?: \(to (\w+) only\))?\*\* · (\d\d:\d\d)\n\n",
                     re.sub(r"\A# duo chat[^\n]*\n\n", "", Path(path).read_text(encoding="utf-8")))
    return [(who if who in ("Claude", "GPT", "room") else PERSON, only, when, re.sub(r"\n\n---\s*\Z", "", text).strip())
            for who, only, when, text in zip(*(parts[i::4] for i in range(1, 5)))]


def mentions(text, who):
    return re.search(rf"^\W*@{who}\b", text, re.I | re.M) is not None


def find_project(name):
    p = Path(name).expanduser()
    for c in (p if p.is_absolute() else Path.cwd() / p, Path.home() / name):
        if c.is_dir():
            return str(c.resolve())
    for base in (Path.home(), Path.home() / "dev", Path.home() / "PycharmProjects"):
        if base.is_dir():
            for c in base.iterdir():
                if c.name.lower() == name.lower() and c.is_dir():
                    return str(c.resolve())
    return None


class ChatTable(TableElement):
    """Use labelled rows when columns would only fit a few letters each."""
    def __rich_console__(self, console, options):
        headers = self.header.row.cells if self.header and self.header.row else []
        if not headers or not self.body or not self.body.rows or options.max_width >= len(headers) * 13:
            yield from super().__rich_console__(console, options)
            return
        for i, row in enumerate(self.body.rows):
            if i:
                yield Text("")
            for header, cell in zip(headers, row.cells):
                yield Text.assemble((header.content.plain + ": ", "bold"), cell.content)


class ChatMarkdown(Markdown):
    elements = dict(Markdown.elements, table_open=ChatTable)


class Transcript(UIControl):
    """Keep the original items. Reflow only the visible tail when the window changes."""
    def __init__(self):
        self.clear()

    def clear(self):
        self.items = []
        self.cache = {}
        self.width = self.offset = self.fresh = 0  # offset: lines up from the bottom. fresh: arrived below since
        self.page = 1
        self.visible = []
        self.anchor = self.end = None
        self.feedback = ""
        self.feedback_until = 0
        self.top = False  # next draw: show the newest item from its first line

    def lines(self, i):
        if i not in self.cache:
            item = self.items[i]
            self.cache[i] = Room.render(item(self.width) if callable(item) else item, self.width).splitlines()
        return self.cache[i]

    def add(self, item):
        self.items.append(item)
        if self.offset and self.width:  # James has scrolled up: keep his place
            self.offset += len(self.lines(len(self.items) - 1))
            self.fresh += 1

    def selection(self):
        (first, start), (last, stop) = sorted((self.anchor, self.end))
        for y in range(first, last + 1):
            yield y, start if y == first else 0, stop + 1 if y == last else None

    def mouse_handler(self, event):
        if event.event_type == MouseEventType.SCROLL_UP:
            self.offset += 3
        elif event.event_type == MouseEventType.SCROLL_DOWN:
            self.offset = max(0, self.offset - 3)
        elif sys.platform == "darwin" and event.button == MouseButton.LEFT and self.visible:
            point = event.position.y, event.position.x
            if event.event_type == MouseEventType.MOUSE_DOWN:
                self.anchor = self.end = point
            elif self.anchor is not None:
                self.end = point
                if event.event_type == MouseEventType.MOUSE_UP:
                    if self.anchor != self.end:
                        text = "\n".join(self.visible[y][a:b].rstrip() for y, a, b in self.selection())
                        if text.strip():
                            try:
                                subprocess.run(["/usr/bin/pbcopy"], input=text.encode(), check=True, timeout=1)
                                self.feedback = "Copied to clipboard"
                            except (OSError, subprocess.SubprocessError):
                                self.feedback = "Copy failed. Try Shift-drag and Cmd+C."
                            self.feedback_until = time.monotonic() + 1.5
                    self.anchor = self.end = None
            return
        else:
            return NotImplemented
        self.anchor = self.end = None

    def create_content(self, width, height):
        width = max(1, width)
        if width != self.width:
            self.width = width
            self.cache.clear()
        self.page = max(1, height - 1)
        if self.top and self.items:
            self.offset = max(0, len(self.lines(len(self.items) - 1)) - height)
        self.top = False
        lines = []
        for i in reversed(range(len(self.items))):
            lines.extend(reversed(self.lines(i)))
            if len(lines) >= height + self.offset:
                break
        self.offset = min(self.offset, max(0, len(lines) - height))
        if not self.offset:
            self.fresh = 0
        visible = lines[self.offset:self.offset + height][::-1]
        rows = [to_formatted_text(ANSI(line)) for line in visible]
        if sys.platform == "darwin":
            plain = [fragment_list_to_text(row) for row in rows]
            if plain != self.visible:
                self.anchor = self.end = None
                self.visible = plain
            if self.anchor != self.end:
                for y, a, b in self.selection():
                    row = list(explode_text_fragments(rows[y]))
                    row[a:b] = [(style + " reverse", char) for style, char in row[a:b]]
                    rows[y] = row
        return UIContent(get_line=lambda i: rows[i], line_count=len(rows), show_cursor=False)


class Room:
    def __init__(self, cwd, window=None, chats=None):
        self.chats = chats  # folder to save chats in, or None for no saving
        self.file, self.saved = None, 0  # this chat's file, and how much of the log is in it
        self.listing = []  # saved chats as /load last numbered them
        self.window = window
        self.screen = Transcript()
        self.log = []  # (speaker, text, only-for or None)
        self.claims = Claims()
        self.turns = 2
        self.auto = False  # /auto on: James's yes is given in advance
        self.talking = False
        self.asks = []  # waiting questions, oldest first
        self.trusted = set()
        self.status = {}
        self.activity = {}  # each working agent's one-line summary of what /auto approved
        self.approvals = []  # every one of those approvals, for /activity
        self.jobs = set()
        self.agents = {
            "claude": Claude(cwd, load_rules("Claude", "GPT"), self.approve, self.set_status),
            "gpt": GPT(cwd, load_rules("GPT", "Claude"), self.approve, self.set_status)}
        self.stops = dict.fromkeys(self.agents, 0)  # goes up on /stop, so work queued before it is dropped
        self.seen = {k: set() for k in self.agents}  # positions in the log each agent has been sent
        self.session = dict.fromkeys(self.agents, 0)  # which of its sessions they were sent to
        self.locks = {k: asyncio.Lock() for k in self.agents}
        self.panels = {k: figures.Panel(a, LOOK[k], LOOK["quiet"], self.screen, ground=LOOK["background"])
                       for k, a in self.agents.items()}
        self.drawing = 0  # goes up on each /experimental, so a drawing that arrives late is dropped
        self.experimental = False
        self.dream_theme = ""
        self.dreams = figures.Schedule(self.agents)
        self.redrawing = set()
        self.memory = room_memory.Trial(PERSON, chats)
        self.observation = None
        self.private_views = []

    # ---- screen

    @staticmethod
    def render(item, width):
        con = Console(file=io.StringIO(), force_terminal=True, color_system="256", width=width, highlight=False,
                      height=25, theme=STYLES)  # pin both dimensions so TERM=dumb doesn't force 80 columns
        con.print(item)
        return con.file.getvalue()

    def show(self, item):
        self.screen.add(item)

    def bubble(self, who, body):
        self.show(lambda width: self.layout_bubble(who, body, width))

    def layout_bubble(self, who, body, width):
        w = min(width, max(80, int(width * 0.62)))
        colour, right = LOOK["james" if who == PERSON else who.lower()], who == "GPT"
        if width < 16:
            return Group(Text(who, style=f"bold {colour}"),
                         Text(body.markup) if isinstance(body, Markdown) else body)
        if LOOK["boxes"]:
            lines = Text.from_ansi(self.render(body, w - 4)).plain.splitlines()
            fit = max([len(who) + 2] + [Text(x.rstrip()).cell_len for x in lines])  # short message, small box
            if isinstance(body, Markdown) and any(t.type == "table_open" for t in body.parsed):
                fit = w - 4  # keep the same column layout on the second pass
            item = Panel(body, box=box.ROUNDED, border_style=colour, padding=(0, 1), width=min(w, fit + 4),
                         title=Text(who, style=f"bold {colour}"), title_align="right" if right else "left")
            return Align.right(item) if right else item
        gap = width - w
        head = Text(who, style=f"bold {colour}")
        return Group(Align.right(head) if right else head,
                     Padding(body, (0, 0, 1, gap) if right else (0, gap, 1, 0)))

    def note(self, text, style="dim"):
        self.show(Align.center(Text(clean(text), style=style)))

    def set_status(self, agent, text):
        self.status[agent.name] = " ".join(clean(text).split())
        if not text:  # the turn is over, so its next one starts a new activity line
            self.activity.pop(agent.name, None)

    def toolbar(self):
        if time.monotonic() < self.screen.feedback_until:
            return " " + self.screen.feedback
        spin = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"[int(time.time() * 5) % 10]
        width = get_app().output.get_size().columns
        half = max(1, width // 2 - 1)

        def cell(a):
            s = self.status.get(a.name)
            waiting = any(q["agent"] is a for q in self.asks)
            name = a.name if half >= 14 else a.name[0]
            model = f" ({a.model})" if a.model and len(a.model) + 22 <= half else ""
            state = "waiting for you" if waiting else f"{spin} {s}" if s else "ready"
            label = Text(f" {name}{model}: {state} " if half >= 6 else name)
            label.truncate(half, overflow="ellipsis")
            return label
        l, r = cell(self.agents["claude"]), cell(self.agents["gpt"])
        return l.plain + " " * max(0, width - l.cell_len - r.cell_len) + r.plain

    def prompt(self):
        if not self.asks:
            auto = f"{theme.ansi(LOOK['question'])}auto " if self.auto else ""
            return ANSI(f"{auto}{theme.ansi(LOOK['james'])}> \x1b[0m")
        q = self.asks[0]
        return ANSI(f"\x1b[1m{theme.ansi(LOOK['question'])}{q['agent'].name}: {q['keys']} > \x1b[0m")

    # ---- permission

    async def approve(self, agent, r):
        key = agent.name.lower()
        if key in self.redrawing:
            return False, "No tools during a figure refresh."
        gen = self.stops[key]
        kind = r["kind"]
        paths = [norm(p, agent.cwd) for p in r["paths"]]
        folder = None
        always = kind == "read"  # ask even with /auto on (only private files get as far as asking)
        if kind == "read":
            if not any(map(sensitive, paths)):
                return True, ""
            title = f"{agent.name} wants to read a private file: {', '.join(map(short, paths))}"
        elif kind == "edit":
            if not paths:
                return False, "The app couldn't tell which file this changes, so it was blocked."
            blocked = self.blocked(agent, paths)
            if blocked:
                return False, blocked
            deletes = [norm(p, agent.cwd) for p in r.get("deletes", ())]
            if not deletes and all(self.claims.allowed(agent.name, p) for p in paths):
                return True, ""
            title = f"{agent.name} wants to edit {', '.join(map(short, paths))}"
            outside = [p for p in paths if not inside(p, norm(agent.cwd))]
            always = bool(outside or deletes) or any(map(sensitive, paths))
            if deletes:
                title += f"\n! deletes {', '.join(map(short, deletes))}"
            if outside:
                title += "\n! outside the project folder"
            if any(map(sensitive, paths)):
                title += "\n! private or protected file"
            elif not outside and not deletes:
                f = os.path.commonpath([os.path.dirname(p) for p in paths])
                if grantable(f) and not self.claims.conflict(agent.name, f):
                    folder = f
        elif kind == "command":
            if re.search(r"duo\.private\.|\bsecurity\s+(?:find-generic-password|dump-keychain)|"
                         rf"--backfill[ =]+{self.other(key)}\b", r["detail"], re.I):
                return False, "Private notebook access is reserved for the user in /memory."
            title = f"{agent.name} wants to run a command in {short(r.get('cwd') or agent.cwd)}"
            risk = RISKY.search(r["detail"])
            always = bool(risk)
            if risk:
                title += f"\n! check this part: {' '.join(risk[0].split())}"
            held = [short(p) for a, areas in self.claims.held.items() if a != agent.name for p in areas]
            if held:
                title += f"\n! the app can't check what a command changes. The other agent holds: {', '.join(held)}"
        else:
            if (agent.name, r["tool"]) in self.trusted:
                return True, ""
            title = f"{agent.name} wants to use {r['tool']}"
            always = r["tool"] not in ("WebSearch", "WebFetch")

        if self.auto and not always:
            for p in paths:
                self.claims.take(agent.name, p)
            what = (f"edits {', '.join(map(short, paths))} ({self.changes(r['detail'])})" if kind == "edit" else
                    f"runs {r['detail']}" if kind == "command" else f"uses {r['tool']} {r['detail']}")
            self.approved(agent, r, paths, what)
            return True, ""

        keys = "y / n / v = view"
        if folder:
            keys += f" / a = all of {short(folder)}"
        elif kind == "tool":
            keys += " / a = always this session"
        q = dict(agent=agent, title=title, detail=r["detail"], kind=kind, tool=r.get("tool"), always=always, keys=keys,
                 all=bool(folder) or kind == "tool", answer=asyncio.get_running_loop().create_future())
        self.asks.append(q)
        if len(self.asks) == 1:
            self.show_ask()
        try:
            a = await q["answer"]
        finally:
            first = self.asks and self.asks[0] is q
            self.asks = [x for x in self.asks if x is not q]
            if first and self.asks:
                self.show_ask()
        if a == "n" or gen != self.stops[key]:
            return False, f"{PERSON} said no. Don't try another way round; ask again in the chat."
        if kind == "edit":
            blocked = self.blocked(agent, paths)  # may have changed while James was deciding
            if blocked:
                return False, blocked
            if a == "a" and not self.claims.take(agent.name, folder, "folder"):
                self.note(f"Couldn't give {agent.name} the whole folder: the other agent now holds part of it.")
            for p in paths:
                self.claims.take(agent.name, p)
        elif kind == "tool" and a == "a":
            self.trusted.add((agent.name, r["tool"]))
        return True, ""

    def approved(self, agent, r, paths, what):
        """One line per agent per turn for everything /auto said yes to, updated in place. /activity has it all."""
        self.approvals.append(" ".join(clean(f"{agent.name} {what}").split()))
        job = self.activity.get(agent.name)
        at = next((i for i, x in enumerate(self.screen.items) if job and x is job["line"]), None)
        if at is None:
            job = self.activity[agent.name] = dict(counts={}, last="")
        kind = r["tool"] if r["kind"] == "tool" else r["kind"]
        job["counts"][kind] = job["counts"].get(kind, 0) + 1
        last = r["detail"]
        if r["kind"] == "edit":
            last = ", ".join(map(os.path.basename, paths))
        elif r["kind"] == "tool":
            try:
                i = json.loads(last)
                last = i.get("query") or urlsplit(i.get("url") or "").hostname or ""
            except (ValueError, AttributeError):
                last = ""
        job["last"] = " ".join(clean(str(last)).split())
        if at is not None:
            self.screen.cache.pop(at, None)  # always one line, so a scrolled-up view doesn't move
            return

        def line(width):
            done = ", ".join(f"{n} {ACTIONS[k][n != 1]}" for k, n in job["counts"].items())
            text = Text(f"auto yes · {agent.name}: {done}" + (f" · latest: {job['last']}" if job["last"] else ""),
                        style="dim")
            text.truncate(width, overflow="ellipsis")  # print() ignores no_wrap
            return text
        job["line"] = line
        self.show(line)

    def blocked(self, agent, paths):
        for p in paths:
            c = self.claims.conflict(agent.name, p)
            if c:
                self.note(f"Blocked: {agent.name} tried to edit {short(p)}, but {c[0]} holds {short(c[1])}. "
                          f"/release {c[0].lower()} frees it.", LOOK["question"])
                return f"Blocked: {c[0]} holds {c[1]}. Don't work around this. Tell {PERSON} in the chat."
        return None

    @staticmethod
    def changes(detail):
        lines = detail.splitlines()
        return f"+{sum(x[:1] == '+' for x in lines)} -{sum(x[:1] == '-' for x in lines)} lines"

    @staticmethod
    def web_ask(q):
        """A web search or fetch in plain words, and whether that leaves anything out. None: show it raw."""
        words, key, minor = {"WebSearch": ("search the web", "query", "mode"),
                             "WebFetch": ("open a web page", "url", None)}.get(q["tool"], (None, None, None))
        try:
            i = json.loads(q["detail"]) if words else None
        except ValueError:
            return None
        if not isinstance(i, dict) or not isinstance(i.get(key), str) or not i[key].strip():
            return None
        text = " ".join(clean(f"{q['agent'].name} wants to {words}: {i[key]}").split())
        return text, bool(set(i) - {key, minor})

    def show_ask(self):
        """The short version. It always says when something is left out; v shows everything."""
        q = self.asks[0]
        lines = [x for x in clean(q["detail"]).splitlines() if x.strip()]
        web = self.web_ask(q)

        def draw(width):
            if web:  # one line
                body = Text(web[0], style=f"bold {LOOK['question']}")
                if web[1] or body.cell_len > width:
                    more = " · v for all"
                    body.truncate(max(1, width - len(more)), overflow="ellipsis")
                    body.append(more, style=f"not bold {LOOK['quiet']}")
                return body
            body = Text(clean(q["title"]), style=f"bold {LOOK['question']}")
            if q["kind"] == "edit":
                body.append(f"  {self.changes(q['detail'])}", style=f"not bold {LOOK['quiet']}")
                return body
            for x in lines[:2]:
                x = Text(x)
                x.truncate(max(1, width - 2), overflow="ellipsis")
                body.append("\n  " + x.plain, style=f"not bold {LOOK['text']}")
            if len(lines) > 2 or any(Text(x).cell_len > width - 2 for x in lines):
                body.append(f"\n  not all shown ({len(lines)} line{'s' * (len(lines) != 1)}), v to view",
                            style=f"not bold {LOOK['question']}")
            return body
        self.show(draw)

    def show_detail(self):
        q = self.asks[0]
        lines = clean(q["detail"]).splitlines()
        body = Text(clean(q["title"]) + "\n", style=f"bold {LOOK['question']}")
        for x in lines:
            body.append(x + "\n", style="not bold #87d787" if x[:1] == "+" else "not bold #ff8f85" if x[:1] == "-" else f"not bold {LOOK['text']}")
        body.rstrip()
        self.show(lambda width: body if width < 16 else Panel(
            body, box=box.ROUNDED, border_style=LOOK["question"], padding=(0, 1), expand=False))
        self.screen.top = True

    # ---- talking

    def save(self):
        """Add what's new to this chat's file. Nothing is written until James has said something."""
        if not self.chats or not any(w == PERSON for w, _, _ in self.log):
            return
        now = datetime.now()
        try:
            if not self.file:
                os.makedirs(self.chats, 0o700, exist_ok=True)
                place = os.path.basename(short(self.agents["claude"].cwd))
                fd, n = None, 1
                while fd is None:
                    path = Path(self.chats) / f"{now:%Y-%m-%d %H.%M} {place}{f' {n}' if n > 1 else ''}.md"
                    try:
                        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)  # never over an older chat
                    except FileExistsError:
                        n += 1
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(f"# duo chat, {now:%d %B %Y}, {self.where()}\n\n")
                self.file = path
            with open(self.file, "a", encoding="utf-8") as f:
                for who, text, only in self.log[self.saved:]:
                    if who == "room":  # a loaded chat has its own file, so only say which
                        text = text.partition("\n")[0]
                    f.write(f"**{who}{f' (to {only} only)' if only else ''}** · {now:%H:%M}\n\n{text.strip()}\n\n---\n\n")
            self.saved = len(self.log)
        except (OSError, UnicodeError) as e:
            self.chats = None
            self.note(f"This chat is no longer being saved: {e}", "#ff8f85")

    def load(self, arg):
        """/load lists saved chats. /load N shows one to James and puts it in the log for both agents."""
        if arg and not arg.isdigit():
            return self.note("Use: /load to list your chats, then /load 1")
        if not arg or not self.listing:
            files = sorted(Path(self.chats).glob("*.md"), reverse=True) if self.chats else []
            self.listing = [f for f in files if f != self.file]
        if not self.listing:
            return self.note("No saved chats to load.")
        if not arg:
            t = Text("Saved chats, newest first. /load 1 opens the first.\n", style=f"bold {LOOK['question']}")
            for n, f in enumerate(self.listing[:20], 1):
                try:
                    said = [text for who, _, _, text in read_chat(f) if who == PERSON]
                except (OSError, UnicodeError):
                    said = []
                first = Text(" ".join(clean(said[0]).split()) if said else "")
                first.truncate(60, overflow="ellipsis")
                t.append(f"{n:>3}  {clean(f.stem)}", style=f"not bold {LOOK['text']}")
                t.append(f"  {first.plain}\n", style=f"not bold {LOOK['quiet']}")
            if len(self.listing) > 20:
                t.append(f"and {len(self.listing) - 20} older, /load N still opens them", style=f"not bold {LOOK['quiet']}")
            t.rstrip()
            return self.show(t)
        if not 1 <= int(arg) <= len(self.listing):
            return self.note(f"There are {len(self.listing)} saved chats. /load lists them.")
        path = self.listing[int(arg) - 1]
        try:
            chat = read_chat(path)
        except (OSError, UnicodeError) as e:
            return self.note(f"Couldn't load that chat: {e}", "#ff8f85")
        if not chat:
            return self.note("That file has no messages duo can read.")
        text = "\n\n".join(f"<{who}{f' to {only} only' if only else ''}, {when}>\n{x}" for who, only, when, x in chat)
        cut = len(text) > LOAD_LIMIT
        # One entry, so an agent can't mistake old messages for new ones. Its first line is what save() keeps.
        self.log.append(("room", f"{PERSON} loaded an earlier chat: {path.stem}\n"
                         f"It's background for all three of you. Don't answer or act on anything in it unless {PERSON} asks "
                         f"now.{' Only the latest part fits here.' if cut else ''}\n\n{text[-LOAD_LIMIT:]}\n\n"
                         "(end of the earlier chat)", None))
        self.save()
        self.note(f"── earlier chat: {path.stem} ──", LOOK["question"])
        for who, _, _, x in chat:
            self.note(x) if who == "room" else self.say(who, x)
        self.note("── end of earlier chat ──", LOOK["question"])
        self.note("PgUp or the mouse wheel to read it. Claude and GPT get "
                  f"{'the latest part of it' if cut else 'it too'}, with your next message.")

    def post(self, who, text, only=None):
        if self.experimental and who == PERSON:
            self.dreams.person()
        self.log.append((who, text, only))
        self.save()
        self.say(who, text)

    def say(self, who, text):
        text = clean(text)
        self.bubble(who, Text(text) if who == PERSON else ChatMarkdown(text, hyperlinks=False, code_theme="ansi_dark"))

    async def turn(self, key, extra="", gen=None, to=None, queued=None):
        """Give one agent what it hasn't seen, then post its reply. to: whose message this turn answers.
        It gets everything said before this turn was queued, plus anything James said since. The other agent's
        later messages wait for the next turn, so a reply can't lean on the other's answer."""
        a = self.agents[key]
        gen = self.stops[key] if gen is None else gen
        queued = len(self.log) if queued is None else queued  # passed in when both start together
        async with self.locks[key]:
            if gen != self.stops[key]:
                return ""
            if self.session[key] != a.ended:  # it restarted and remembers nothing, so send the chat again
                self.session[key], self.seen[key] = a.ended, set()
            seen = self.seen[key]
            new = [i for i, (w, _, _) in enumerate(self.log)
                   if i not in seen and (i < queued or w == PERSON) and (w != a.name or not seen)]
            if not extra and not any(to in (None, self.log[i][0]) for i in new):
                return ""  # already answered as part of an earlier turn
            text = "\n\n".join(f"[{w}{f' to {o} only' if o else ''}]\n{t}" for w, t, o in (self.log[i] for i in new[-60:]))
            if extra:
                text += f"\n\n[room]\n{extra}"
            try:
                reply = await a.ask(text.strip())
            except (AgentError, OSError) as e:
                self.note(f"{a.name} {e}", "#ff8f85")
                return ""
            self.seen[key].update(new)
            if gen != self.stops[key]:
                return ""
            reply = self.dreams.replied(key, reply) if self.experimental else figures.wants(reply)[0]
            shown = re.sub(r"\s*\[(DONE|PASS)\]\s*$", "", reply)
            if shown:
                self.post(a.name, shown)
            return reply

    async def converse(self, keys):
        gen, now = dict(self.stops), len(self.log)
        replies = await asyncio.gather(*(self.turn(k, gen=gen[k], to=PERSON, queued=now) for k in keys))
        if all(r.strip() == "[PASS]" for r in replies):
            self.note("nothing to add")
        queue = [self.other(k) for k, r in zip(keys, replies) if mentions(r, self.other(k))]
        for _ in range(self.turns):
            if not queue:
                break
            k = queue.pop(0)
            if mentions(await self.turn(k, gen=gen[k], to=self.agents[self.other(k)].name), self.other(k)):
                queue.append(self.other(k))

    async def discuss(self, n, topic):
        gen, now, done = dict(self.stops), len(self.log), set()
        head = "Discussion between the two of you. Your turns left, with this one: "
        opening = f"{head}{n}. This is your blind opening: the other agent is answering too and neither sees the other's yet.\nTopic: {topic}"
        # A [DONE] here doesn't count: nobody can be finished before reading the other's answer.
        if not all(await asyncio.gather(*(self.turn(k, opening, gen[k], queued=now) for k in self.agents))):
            return
        for i in range(2, n * 2):
            k = ("claude", "gpt")[i % 2]
            r = await self.turn(k, f"{head}{n - i // 2}.", gen[k])
            if gen != self.stops or not r:
                return
            done = done | {k} if r.rstrip().endswith("[DONE]") else set()
            if len(done) == 2:
                break
        self.note("discussion finished")

    @staticmethod
    def other(k):
        return "gpt" if k == "claude" else "claude"

    def working(self, k):
        # A private drawing mustn't silently divert the user's message to the other agent.
        return k not in self.redrawing and (self.agents[k].busy or self.locks[k].locked())

    async def stop(self, keys=("claude", "gpt")):
        for k in keys:
            self.stops[k] += 1
            self.dreams.due.discard(k)
        for q in list(self.asks):
            if q["agent"].name.lower() in keys and not q["answer"].done():
                q["answer"].set_result("n")
        await asyncio.gather(*(self.agents[k].stop() for k in keys))

    async def restart(self, keys):
        keys = list(keys)
        await self.stop(keys)
        for k in keys:
            async with self.locks[k]:
                await self.agents[k].close()
                self.seen[k] = set()
                self.claims.release(self.agents[k].name)

    async def hello(self):
        await asyncio.gather(*(self.turn(k, "The room just opened. Do the hello skill.") for k in self.agents))

    async def draw(self, key, theme, wanted, refresh=False):
        """One agent's figure for its box. It never goes in the chat, the log or the saved file."""
        a, gen = self.agents[key], self.stops[key]
        async with self.locks[key]:
            if wanted != self.drawing or not self.experimental:
                return
            if refresh:
                if not self.dreams.take(key):
                    return
                self.redrawing.add(key)
            reply, why = "", "sent something duo couldn't draw"
            if gen == self.stops[key]:
                try:
                    past = figures.recall(self.chats, key) if self.chats else []
                    if not refresh:
                        reply = await a.ask(figures.prompt(theme, PERSON, past))
                    else:
                        reply = await a.ask(figures.check(past, theme))
                        # A complete figure sent immediately needs no second call.
                        if figures.changes(reply) and figures.parse(reply) is None:
                            if gen != self.stops[key] or wanted != self.drawing or not self.experimental:
                                return
                            reply = await a.ask(figures.redraw(theme, PERSON))
                except (AgentError, OSError) as e:
                    why = str(e)
                finally:
                    self.redrawing.discard(key)
        if wanted != self.drawing or not self.experimental:
            return
        figure = figures.parse(reply)
        if refresh and (not figure or gen != self.stops[key]):
            return  # KEEP, a failed call or an interruption leaves the old drawing intact
        if not figure:
            self.note(f"{a.name} {why if gen == self.stops[key] else 'was stopped'}, so it has a stand-in figure. "
                      "/experimental tries again.")
        elif self.chats and gen == self.stops[key]:
            figures.remember(self.chats, key, figure)
        self.panels[key].show(figure or figures.parse(figures.STAND_IN))

    async def experiment(self, arg):
        self.drawing += 1
        self.dreams.reset()
        self.experimental = arg.lower() != "off"
        self.screen.cache.clear()  # the logo moves between the chat and the boxes
        if not self.experimental:
            return self.note("experimental is off")
        size = get_app().output.get_size()
        if not figures.box(size.columns, size.rows)[0]:
            self.note(f"The figures need a window at least {2 * (figures.WIDE + 2)} columns by "
                      f"{figures.TALL + 2 + figures.CHAT} rows. This one is {size.columns} by {size.rows}, so they stay "
                      "hidden until you make it bigger.", LOOK["question"])
        theme = (f"{PERSON} asked for this theme: {arg}. Draw yourself as a living part of it." if arg else
                 "Draw yourself: the living being you feel you are, with your own character and mood right now.")
        self.dream_theme = theme
        for p in self.panels.values():
            p.show(None, "drawing...")
        await asyncio.gather(*(self.draw(k, theme, self.drawing) for k in self.agents))

    # ---- commands

    async def models(self):
        async def one(a):
            try:
                use = await a.usage()
            except (AgentError, OSError) as e:
                return a, None, str(e)
            return a, use, ""
        for a, use, err in await asyncio.gather(*map(one, self.agents.values())):
            t = Text(f"{a.model or 'default model'}\n", style="bold")
            for label, pct, reset in use or []:
                n = round(min(pct, 100) / 10)
                t.append(f"{label:<8}{'█' * n}{'░' * (10 - n)} {pct:.0f}% used", style="not bold default")
                t.append(f"  resets {reset:%a %H:%M}\n" if reset else "\n", style=f"not bold {LOOK['quiet']}")
            if err or not use:
                t.append(f"usage not available {err}\n", style=f"not bold {LOOK['quiet']}")
            names = ", ".join(m for m, _ in a.models if m)
            t.append(f"can switch to: {names}", style=f"not bold {LOOK['quiet']}")
            self.bubble(a.name, t)

    async def command(self, line):
        cmd, arg = (line.split(None, 1) + [""])[:2]
        cmd, arg = cmd.lower(), arg.strip()
        if cmd == "/help":
            self.show(Text(HELP.format(turns=self.turns)))
        elif cmd == "/stop":
            who = arg.lower()
            if who and who != "all" and who not in self.agents:
                return self.note("Use: /stop, /stop claude or /stop gpt")
            await self.stop([who] if who in self.agents else list(self.agents))
            self.note(f"{self.agents[who].name} stopped" if who in self.agents else "stopped")
        elif cmd == "/auto":
            if arg.lower() in ("on", "off"):
                self.auto = arg.lower() == "on"
                for q in self.asks if self.auto else []:
                    if not q["always"] and not q["answer"].done():
                        q["answer"].set_result("y")
            elif arg:
                return self.note("Use: /auto on  or  /auto off")
            self.note("auto is on. It still asks about deleting, pushing, installing, private files and edits outside "
                      "the project, but can't see what a script does inside." if self.auto else "auto is off")
        elif cmd == "/memory":
            try:
                result = await self.memory.command(arg)
                if self.memory.notebook(arg.lower().strip()) in room_memory.AGENTS + room_memory.SHARED:
                    # Never add a private view to log, save(), or exit scrollback.
                    view = Text(clean(result))
                    self.private_views.append(view)
                    self.show(view)
                else:
                    self.note(result)
            except Exception:
                self.note("Memory unavailable. Check the shared files or private Keychain access.")
        elif cmd == "/experimental":
            await self.experiment(arg)
        elif cmd == "/load":
            self.load(arg)
        elif cmd == "/clear":
            self.dreams.reset()
            await self.restart(self.agents)
            await self.finish_memory()
            self.memory = room_memory.Trial(PERSON, self.chats)
            self.private_views.clear()
            self.log.clear()
            self.file, self.saved = None, 0  # the old chat's file stays; this starts a new one
            self.trusted.clear()
            self.approvals.clear()
            self.screen.clear()
            self.header()
            await self.hello()
        elif cmd == "/models":
            await self.models()
        elif cmd == "/model":
            who, _, name = arg.partition(" ")
            a, name = self.agents.get(who.lower()), name.strip()
            if not a or not name:
                return self.note("Use: /model claude NAME  or  /model gpt NAME")
            if not a.models:
                await a.usage()
            if a.models and name not in [m for m, _ in a.models]:
                return self.note(f"{a.name} doesn't list that model. /models shows the names.")
            await a.set_model(name)
            self.note(f"{a.name} now uses {name}")
        elif cmd == "/turns":
            if not arg.isdigit():
                return self.note("Use: /turns N  (0 means they never answer each other on their own)")
            self.turns = min(int(arg), 20)
            self.note(f"They may answer each other up to {self.turns} times after a message.")
        elif cmd == "/talk":
            n, topic = parse_talk(arg)
            if not topic:
                return self.note("Use: /talk TOPIC, /talk long TOPIC or /talk 10 TOPIC")
            self.post(PERSON, topic)
            self.talking = True
            try:
                await self.discuss(n, topic)
            finally:
                self.talking = False
        elif cmd == "/project":
            first, _, rest = arg.partition(" ")
            keys, name = ([first.lower()], rest.strip()) if first.lower() in self.agents and rest else (list(self.agents), arg)
            path = find_project(name) if name else None
            if not path:
                return self.note(f"No folder found for '{name}'" if name else "Use: /project NAME")
            await self.restart(keys)
            for k in keys:
                self.agents[k].cwd = path
            self.note(f"{' and '.join(self.agents[k].name for k in keys)} now in {short(path)}")
            self.retitle()
        elif cmd == "/areas":
            rows = [f"{a}: {short(p)}{'/ (whole folder)' if k == 'folder' else ''}"
                    for a, x in self.claims.held.items() for p, k in x.items()]
            self.note("\n".join(rows) or "Nobody holds any files.")
        elif cmd == "/activity":
            self.show(Text("\n".join(self.approvals) or "Nothing approved automatically yet.", style="dim"))
        elif cmd == "/release":
            keys = list(self.agents) if arg.lower() == "all" else [arg.lower()]
            if any(k not in self.agents for k in keys):
                return self.note("Use: /release claude, /release gpt or /release all")
            if any(self.agents[k].busy for k in keys):
                return self.note("Still working. Wait for it to finish, or /stop first.")
            for k in keys:
                self.note(f"{self.agents[k].name}: {self.claims.release(self.agents[k].name)} released")
        else:
            self.note(f"No command {cmd}. /help lists them.")

    async def safely(self, coro):
        try:
            await coro
        except (AgentError, OSError) as e:
            self.note(f"Problem: {e}", "#ff8f85")

    def go(self, coro):
        t = asyncio.ensure_future(self.safely(coro))
        self.jobs.add(t)
        t.add_done_callback(self.job_finished)

    def job_finished(self, task):
        self.jobs.discard(task)
        if not self.jobs:
            self.memory.last = time.monotonic()
        if self.jobs or not self.experimental or not self.dreams.due or task.cancelled():
            return
        # Wait for the whole conversation, including mentions and /talk, to drain.
        size = get_app().output.get_size()
        if not figures.box(size.columns, size.rows)[0]:
            self.dreams.due.clear()
            return
        for key in self.agents:
            if key in self.dreams.due:
                self.go(self.draw(key, self.dream_theme, self.drawing, refresh=True))

    def header(self):
        if LOOK["banner"]:
            # /experimental has its own logo, fixed between the boxes, so this one steps aside
            self.show(lambda width: Text("") if self.experimental else Padding(Align.center(Text(
                LOGO if width >= 19 else "duo", style=f"bold {LOOK['gpt']}", no_wrap=True)), (0, 0, 1, 0)))
        self.note(f"{self.where()} · /help")
        for p in LOOK_PROBLEMS:
            self.note(p, LOOK["question"])
        self.retitle()

    def where(self):
        return " | ".join(dict.fromkeys(short(a.cwd) for a in self.agents.values()))

    def retitle(self):
        if self.window:
            names = dict.fromkeys(os.path.basename(short(a.cwd)) for a in self.agents.values())
            self.window.title(clean("duo · " + " | ".join(names)).replace("\n", " "))

    def audience(self, text):
        """Starting with one name sends it to that agent only. 'gpt and claude ...' is still both."""
        m = re.match(r"@?(claude|gpt)[,:]?\s+(.+)", text, re.I | re.S)
        if not m or re.match(rf"((and|or|&|\+)\s+)?@?{self.other(m[1].lower())}\b", m[2], re.I):
            return list(self.agents)
        return [m[1].lower()]

    def line(self, text):
        """One line from James. Returns False to leave."""
        low = text.lower()
        # Check elapsed idle time only on return. Take the snapshot before
        # including the next request. Quit and clear use finish_memory().
        command = low.split(maxsplit=1)[0] if low.strip() else ""
        if (command not in ("", "/memory", "/quit", "/exit", "/clear", "/stop")
                and not self.jobs and not self.asks and self.observation is None
                and self.memory.ready(self.log)):
            self.observation = asyncio.create_task(self.memory.once(list(self.log), self.note))
        self.memory.last = time.monotonic()
        if self.asks and low in ("y", "yes", "n", "no", "a", "v"):
            q = self.asks[0]
            if low == "v":
                self.show_detail()
            elif low == "a" and not q["all"]:
                self.note("Only y or n for this one.")
            elif low[0] != "n" and self.screen.offset:  # he may not have seen what he's agreeing to
                self.screen.offset = 0
                self.note("You were scrolled up. Check the request, then answer again.")
            elif not q["answer"].done():
                q["answer"].set_result(low[0])
            return True
        self.screen.offset = 0
        if low in ("/quit", "/exit"):
            return False
        elif text.startswith("/") and re.match(r"/[a-z]+(\s|$)", low):
            self.go(self.command(text))
        else:
            keys = named = self.audience(text)
            if len(keys) == 2 and not self.talking:  # leave a busy agent to its work
                free = [k for k in keys if not self.working(k)]
                keys = free if len(free) == 1 else keys
            self.post(PERSON, text, self.agents[keys[0]].name if len(keys) == 1 else None)
            if keys != named:
                self.note(f"{self.agents[self.other(keys[0])].name} is working, so only {self.agents[keys[0]].name} will reply")
            self.go(self.converse(keys))
        return True

    def application(self):
        keys = KeyBindings()

        def submit(buffer):
            text = buffer.text.strip()
            if text and not self.line(text):
                app.exit()
            return False

        editor = TextArea(prompt=self.prompt, multiline=True, dont_extend_height=True, history=InMemoryHistory(),
                          completer=WordCompleter(COMMANDS, sentence=True),
                          get_line_prefix=lambda line, wrap: "  " if line and not wrap else "",
                          complete_while_typing=False, accept_handler=submit)
        # Grows with the message, up to a third of the screen, then scrolls.
        editor.window.height = lambda: Dimension(min=1, max=max(5, min(15, get_app().output.get_size().rows // 3)))

        @keys.add("enter")
        def send(event):
            b = event.current_buffer
            if b.document.char_before_cursor == "\\":  # works in every terminal, and on a phone
                b.delete_before_cursor()
                b.newline()
            else:
                b.validate_and_handle()

        @keys.add("c-j")  # also Shift-Enter, where the terminal reports it
        @keys.add("escape", "enter")  # Option-Enter
        def new_line(event):
            event.current_buffer.newline()  # keeps the indent of the line above

        @keys.add("pageup")
        @keys.add("c-b")
        def older(event):
            self.screen.offset += self.screen.page

        @keys.add("pagedown")
        @keys.add("c-f")
        def newer(event):
            self.screen.offset = max(0, self.screen.offset - self.screen.page)

        @keys.add("c-c")
        def interrupt(event):
            editor.buffer.reset()
            if self.asks or any(a.busy for a in self.agents.values()):
                self.go(self.command("/stop"))
            else:
                self.note("/quit or Ctrl-D to leave")

        @keys.add("c-d")
        def quit_or_delete(event):
            if editor.text:
                editor.buffer.delete()
            else:
                event.app.exit()

        bar = Window(FormattedTextControl(self.toolbar), height=1, style="class:bottom-toolbar")
        below = ConditionalContainer(
            Window(FormattedTextControl(lambda: f" ↓ {self.screen.fresh or 'nothing'} new below, PgDn to go down"),
                   height=1, style=LOOK["question"]), filter=Condition(lambda: self.screen.offset > 0))
        def box():
            size = get_app().output.get_size()
            return figures.box(size.columns, size.rows)
        left, right = (Window(p, width=lambda: Dimension.exact(box()[0])) for p in self.panels.values())
        def logo():
            size, (wide, tall) = get_app().output.get_size(), box()
            lines = LOGO.splitlines()
            across = max(map(len, lines))
            gap = size.columns - 2 * wide
            if not LOOK["banner"] or gap < across:
                return ""
            return "\n" * ((tall - len(lines)) // 2) + "\n".join(" " * ((gap - across) // 2) + x for x in lines)
        middle = Window(FormattedTextControl(logo), style=f"bold {LOOK['gpt']}")
        top = ConditionalContainer(VSplit([left, middle, right], height=lambda: Dimension.exact(box()[1])),
                                   filter=Condition(lambda: self.experimental and box()[0] > 0))
        root = FloatContainer(HSplit([top, Window(self.screen), below, editor, bar]), floats=[
            Float(xcursor=True, ycursor=True, content=CompletionsMenu(max_height=6))])
        layout = Layout(root, focused_element=editor)
        app = Application(layout=layout, key_bindings=keys, full_screen=True, mouse_support=True,
                          style=Style.from_dict({"bottom-toolbar": f"noreverse {LOOK['text']} bg:{LOOK['bar']}"}))
        return app

    async def finish_memory(self):
        if self.observation:
            await self.observation
            self.observation = None
        if self.memory.ready(self.log, closing=True):
            await self.memory.once(list(self.log), self.note)

    def hide_private_views(self):
        for view in self.private_views:
            view.plain = ""
        self.private_views.clear()
        self.screen.cache.clear()

    async def run(self):
        app = self.application()
        async def refresh_screen():
            while True:
                await asyncio.sleep(0.1 if self.experimental else 0.2)
                app.invalidate()
        self.header()
        self.go(self.hello())
        try:
            await app.run_async(pre_run=lambda: app.create_background_task(refresh_screen()))
        finally:
            for k in self.stops:
                self.stops[k] += 1
            self.experimental = False  # the printed chat has no boxes, so its own logo comes back
            if not self.jobs:
                await self.finish_memory()
            elif self.observation:
                await self.observation
            self.hide_private_views()
            self.screen.width = max(1, app.output.get_size().columns)
            self.screen.cache.clear()
            for i in range(len(self.screen.items)):  # full screen mode vanishes on exit, so leave the chat behind
                print("\n".join(self.screen.lines(i)))
            if self.file:
                print(f"\nChat saved: {short(str(self.file))}")
            await asyncio.gather(*(a.close() for a in self.agents.values()))


def main():
    if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
        print("duo [PROJECT]   open the room here, or in a project\n\n" + HELP.format(turns=2))
        return
    cwd = os.getcwd()
    if len(sys.argv) > 1:
        cwd = find_project(sys.argv[1])
        if not cwd:
            sys.exit(f"duo: no folder found for '{sys.argv[1]}'")

    async def start():
        await Room(cwd, window, Path.home() / "duo-chats").run()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))  # so the colours are put back
    with theme.Window(LOOK) as window:
        asyncio.run(start())


if __name__ == "__main__":
    main()
