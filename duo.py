"""duo: one chat room with James, Claude and GPT."""
import asyncio
import io
import os
import re
import signal
import sys
import time
from pathlib import Path

from prompt_toolkit import Application
from prompt_toolkit.application import get_app
from prompt_toolkit.completion import WordCompleter
from prompt_toolkit.formatted_text import ANSI, to_formatted_text
from prompt_toolkit.history import InMemoryHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import Dimension, Float, FloatContainer, HSplit, Layout, Window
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

import theme
from agents import GPT, AgentError, Claude
from claims import Claims, grantable, inside, norm, sensitive

HERE = Path(__file__).resolve().parent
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
just type          both reply
@claude / @gpt     only that one replies
/talk TOPIC        both answer blind, then discuss it, 2 turns each
/talk long TOPIC   6 turns each   (or a number: /talk 10 TOPIC)
/turns N           how many times they may answer each other after a normal message (now {turns})
/models            models and usage
/model gpt NAME    switch model   (or: /model claude NAME)
/project NAME      send both into a project   (or: /project claude NAME)
/areas             who holds which files
/release claude    free the files an agent holds   (or gpt, or all)
/stop              stop them both   (or Ctrl-C)
PgUp / PgDn        scroll chat   (also Ctrl-B / Ctrl-F)
/clear             wipe the chat and start fresh
/quit              leave   (or Ctrl-D)"""
COMMANDS = ["/talk", "/turns", "/models", "/model", "/project", "/areas", "/release", "/stop", "/clear",
            "/help", "/quit", "@claude", "@gpt"]


def clean(s):
    """Drop control characters so nothing an agent writes can redraw the screen."""
    return "".join(c for c in s.expandtabs(4) if c == "\n" or (c.isprintable() or c == "\u200d"))


def short(path):
    home = str(Path.home())
    return "~" + path[len(home):] if path == home or path.startswith(home + "/") else path


def load_rules(me, other):
    parts = [f"You are {me}, in a live chat room called duo with James and {other}. "
             "Messages arrive labelled with who said them. Reply with your message only, without a label."]
    parts += [f.read_text() for f in [HERE / "RULES.md", *sorted((HERE / "skills").glob("*.md"))]]
    return "\n\n".join(parts)


def parse_talk(arg):
    """'long topic' / '10 topic' / 'topic' -> (turns each, topic)"""
    first, _, rest = arg.partition(" ")
    if first.lower() == "long":
        return 6, rest.strip()
    if first.isdigit() and rest.strip():
        return max(1, min(int(first), 30)), rest.strip()
    return 2, arg.strip()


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
        self.width = self.offset = 0
        self.page = 1

    def create_content(self, width, height):
        width = max(1, width)
        if width != self.width:
            self.width = width
            self.cache.clear()
        self.page = max(1, height - 1)
        lines = []
        for i in reversed(range(len(self.items))):
            if i not in self.cache:
                item = self.items[i]
                if callable(item):
                    item = item(width)
                self.cache[i] = Room.render(item, width).splitlines()
            lines.extend(reversed(self.cache[i]))
            if len(lines) >= height + self.offset:
                break
        self.offset = min(self.offset, max(0, len(lines) - height))
        visible = lines[self.offset:self.offset + height][::-1]
        rows = [to_formatted_text(ANSI(line)) for line in visible]
        return UIContent(get_line=lambda i: rows[i], line_count=len(rows), show_cursor=False)


class Room:
    def __init__(self, cwd, window=None):
        self.window = window
        self.screen = Transcript()
        self.log = []  # (speaker, text, only-for or None)
        self.claims = Claims()
        self.turns = 2
        self.stops = 0
        self.asks = []  # waiting questions, oldest first
        self.trusted = set()
        self.status = {}
        self.jobs = set()
        self.agents = {
            "claude": Claude(cwd, load_rules("Claude", "GPT"), self.approve, self.set_status),
            "gpt": GPT(cwd, load_rules("GPT", "Claude"), self.approve, self.set_status)}
        self.seen = {k: set() for k in self.agents}  # positions in the log each agent has been sent
        self.session = dict.fromkeys(self.agents, 0)  # which of its sessions they were sent to
        self.locks = {k: asyncio.Lock() for k in self.agents}

    # ---- screen

    @staticmethod
    def render(item, width):
        con = Console(file=io.StringIO(), force_terminal=True, color_system="256", width=width, highlight=False,
                      height=25, theme=STYLES)  # pin both dimensions so TERM=dumb doesn't force 80 columns
        con.print(item)
        return con.file.getvalue()

    def show(self, item):
        self.screen.items.append(item)
        self.screen.offset = 0

    def bubble(self, who, body):
        self.show(lambda width: self.layout_bubble(who, body, width))

    def layout_bubble(self, who, body, width):
        w = min(width, max(80, int(width * 0.62)))
        colour, right = LOOK[who.lower()], who == "GPT"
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

    def toolbar(self):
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
            return ANSI(f"{theme.ansi(LOOK['james'])}> \x1b[0m")
        q = self.asks[0]
        return ANSI(f"\x1b[1m{theme.ansi(LOOK['question'])}{q['agent'].name}: {q['keys']} > \x1b[0m")

    # ---- permission

    async def approve(self, agent, r):
        gen = self.stops
        kind = r["kind"]
        paths = [norm(p, agent.cwd) for p in r["paths"]]
        folder = None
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
            if all(self.claims.allowed(agent.name, p) for p in paths):
                return True, ""
            title = f"{agent.name} wants to edit {', '.join(map(short, paths))}"
            outside = [p for p in paths if not inside(p, norm(agent.cwd))]
            if outside:
                title += "\n! outside the project folder"
            if any(map(sensitive, paths)):
                title += "\n! private or protected file"
            elif not outside:
                f = os.path.commonpath([os.path.dirname(p) for p in paths])
                if grantable(f) and not self.claims.conflict(agent.name, f):
                    folder = f
        elif kind == "command":
            title = f"{agent.name} wants to run a command in {short(r.get('cwd') or agent.cwd)}"
            held = [short(p) for a, areas in self.claims.held.items() if a != agent.name for p in areas]
            if held:
                title += f"\n! the app can't check what a command changes. The other agent holds: {', '.join(held)}"
        else:
            if (agent.name, r["tool"]) in self.trusted:
                return True, ""
            title = f"{agent.name} wants to use {r['tool']}"

        keys = "y / n"
        if folder:
            keys = f"y / n / a = all of {short(folder)}"
        elif kind == "tool":
            keys = "y / n / a = always this session"
        q = dict(agent=agent, title=title, detail=r["detail"], whole=kind != "edit", keys=keys,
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
        if a == "n" or gen != self.stops:
            return False, "James said no. Don't try another way round; ask him in the chat."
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

    def blocked(self, agent, paths):
        for p in paths:
            c = self.claims.conflict(agent.name, p)
            if c:
                self.note(f"Blocked: {agent.name} tried to edit {short(p)}, but {c[0]} holds {short(c[1])}. "
                          f"/release {c[0].lower()} frees it.", LOOK["question"])
                return f"Blocked: {c[0]} holds {c[1]}. Don't work around this. Tell James in the chat."
        return None

    def show_ask(self):
        q = self.asks[0]
        lines = clean(q["detail"]).splitlines()
        if not q["whole"] and len(lines) > 24:  # commands are always shown in full
            lines = lines[:24] + [f"... {len(lines) - 24} more lines not shown"]
        body = Text(clean(q["title"]) + "\n", style=f"bold {LOOK['question']}")
        for x in lines:
            body.append(x + "\n", style="not bold #87d787" if x[:1] == "+" else "not bold #ff8f85" if x[:1] == "-" else f"not bold {LOOK['text']}")
        body.rstrip()
        self.show(lambda width: body if width < 16 else Panel(
            body, box=box.ROUNDED, border_style=LOOK["question"], padding=(0, 1), expand=False))

    # ---- talking

    def post(self, who, text, only=None):
        self.log.append((who, text, only))
        text = clean(text)
        self.bubble(who, Text(text) if who == "James" else ChatMarkdown(text, hyperlinks=False, code_theme="ansi_dark"))

    async def turn(self, key, extra="", gen=None, to=None, queued=None):
        """Give one agent what it hasn't seen, then post its reply. to: whose message this turn answers.
        It gets everything said before this turn was queued, plus anything James said since. The other agent's
        later messages wait for the next turn, so a reply can't lean on the other's answer."""
        a = self.agents[key]
        gen = self.stops if gen is None else gen
        queued = len(self.log) if queued is None else queued  # passed in when both start together
        async with self.locks[key]:
            if gen != self.stops:
                return ""
            if self.session[key] != a.ended:  # it restarted and remembers nothing, so send the chat again
                self.session[key], self.seen[key] = a.ended, set()
            seen = self.seen[key]
            new = [i for i, (w, _, _) in enumerate(self.log)
                   if i not in seen and (i < queued or w == "James") and (w != a.name or not seen)]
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
            if gen != self.stops:
                return ""
            shown = re.sub(r"\s*\[DONE\]\s*$", "", reply)
            if shown:
                self.post(a.name, shown)
            return reply

    async def converse(self, keys):
        gen, now = self.stops, len(self.log)
        replies = await asyncio.gather(*(self.turn(k, gen=gen, to="James", queued=now) for k in keys))
        queue = [self.other(k) for k, r in zip(keys, replies) if mentions(r, self.other(k))]
        for _ in range(self.turns):
            if not queue or gen != self.stops:
                break
            k = queue.pop(0)
            if mentions(await self.turn(k, gen=gen, to=self.agents[self.other(k)].name), self.other(k)):
                queue.append(self.other(k))

    async def discuss(self, n, topic):
        gen, now, done = self.stops, len(self.log), set()
        head = "Discussion between the two of you. Your turns left, with this one: "
        opening = f"{head}{n}. This is your blind opening: the other agent is answering too and neither sees the other's yet.\nTopic: {topic}"
        # A [DONE] here doesn't count: nobody can be finished before reading the other's answer.
        if not all(await asyncio.gather(*(self.turn(k, opening, gen, queued=now) for k in self.agents))):
            return
        for i in range(2, n * 2):
            k = ("claude", "gpt")[i % 2]
            r = await self.turn(k, f"{head}{n - i // 2}.", gen)
            if gen != self.stops or not r:
                return
            done = done | {k} if r.rstrip().endswith("[DONE]") else set()
            if len(done) == 2:
                break
        self.note("discussion finished")

    @staticmethod
    def other(k):
        return "gpt" if k == "claude" else "claude"

    async def stop(self):
        self.stops += 1
        for q in list(self.asks):
            if not q["answer"].done():
                q["answer"].set_result("n")
        await asyncio.gather(*(a.stop() for a in self.agents.values()))

    async def restart(self, keys):
        await self.stop()
        for k in keys:
            async with self.locks[k]:
                await self.agents[k].close()
                self.seen[k] = set()
                self.claims.release(self.agents[k].name)

    async def hello(self):
        await asyncio.gather(*(self.turn(k, "The room just opened. Do the hello skill.") for k in self.agents))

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
        cmd, _, arg = line.partition(" ")
        cmd, arg = cmd.lower(), arg.strip()
        if cmd == "/help":
            self.show(Text(HELP.format(turns=self.turns)))
        elif cmd == "/stop":
            await self.stop()
            self.note("stopped")
        elif cmd == "/clear":
            await self.restart(self.agents)
            self.log.clear()
            self.trusted.clear()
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
            self.post("James", topic)
            await self.discuss(n, topic)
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
        t.add_done_callback(self.jobs.discard)

    def header(self):
        if LOOK["banner"]:
            self.show(lambda width: Padding(Align.center(Text(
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

    def line(self, text):
        """One line from James. Returns False to leave."""
        low = text.lower()
        if self.asks and low in ("y", "yes", "n", "no", "a"):
            q = self.asks[0]
            if low == "a" and not q["all"]:
                self.note("Only y or n for this one.")
            elif not q["answer"].done():
                q["answer"].set_result(low[0])
        elif low in ("/quit", "/exit"):
            return False
        elif text.startswith("/") and re.match(r"/[a-z]+(\s|$)", low):
            self.go(self.command(text))
        else:
            m = re.match(r"@(claude|gpt)\b[,:]?\s*(.+)", text, re.I | re.S)
            if m:
                k = m[1].lower()
                self.post("James", m[2], self.agents[k].name)
                self.go(self.converse([k]))
            else:
                self.post("James", text)
                self.go(self.converse(list(self.agents)))
        return True

    def application(self):
        keys = KeyBindings()

        def submit(buffer):
            text = buffer.text.strip()
            if text and not self.line(text):
                app.exit()
            return False

        editor = TextArea(prompt=self.prompt, multiline=False, dont_extend_height=True, history=InMemoryHistory(),
                          completer=WordCompleter(COMMANDS, sentence=True),
                          complete_while_typing=False, accept_handler=submit)
        editor.window.height = Dimension(min=1, max=5)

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
        root = FloatContainer(HSplit([Window(self.screen), editor, bar]), floats=[
            Float(xcursor=True, ycursor=True, content=CompletionsMenu(max_height=6))])
        layout = Layout(root, focused_element=editor)
        app = Application(layout=layout, key_bindings=keys, full_screen=True, refresh_interval=0.2,
                          style=Style.from_dict({"bottom-toolbar": f"noreverse {LOOK['text']} bg:{LOOK['bar']}"}))
        return app

    async def run(self):
        app = self.application()
        self.header()
        self.go(self.hello())
        try:
            await app.run_async()
        finally:
            self.stops += 1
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
        await Room(cwd, window).run()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))  # so the colours are put back
    with theme.Window(LOOK) as window:
        asyncio.run(start())


if __name__ == "__main__":
    main()
