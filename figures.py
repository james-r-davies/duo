"""/experimental: each agent draws one animated figure, then everything here is local and costs no tokens.

The agent draws a creature and its habits: a resting loop, things it does now and then, and something rare.
duo plays it like a dream: stills dissolve into each other, the colour breathes, faint specks drift up around it,
it leaves a brief afterimage when it moves, and a new drawing forms out of the old one. None of that asks a model."""
import json
import math
import os
import random
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from dataclasses import dataclass, field

from prompt_toolkit.layout.controls import UIContent, UIControl
from prompt_toolkit.mouse_events import MouseEventType
from prompt_toolkit.utils import get_cwidth

WIDE, TALL, FRAMES = 24, 10, 24  # largest figure, and most stills
BOX_WIDE, BOX_TALL = 44, 14  # largest box, border included. Smallest is the largest figure plus its border
LOGO = 22  # columns kept between the boxes for the duo logo, where the window is wide enough
CHAT = 16  # rows always kept below the boxes for the chat and prompt
SPEEDS = {"slow": 1.0, "medium": 0.6, "fast": 0.3}  # seconds per still
MOVES = ("still", "bob", "pace", "climb", "wander")
COLOURS = {"orange": "#ff875f", "green": "#5fd7af", "blue": "#87afff", "gold": "#e0b84c", "pink": "#e79ac0",
           "purple": "#b79af0", "cyan": "#7fd0dc", "white": "#d8e8dc", "grey": "#8fae9a"}
REST = 2.0  # extra seconds on the first still of each round, so it isn't always busy
BUSY = 1.5  # how much livelier it gets while its agent is working
STEPS = 40  # most stills in one behaviour

# The dream. Times are seconds of the figure's own clock, which runs faster while its agent works.
OFTEN, RARE = 0.30, 0.07  # chance, after each round, of a habit or of the rare thing
LINGER = 0.10  # chance of a long, quiet hold on the resting still instead
DISSOLVE, FORM = 0.6, 2.5  # one still into the next; a whole new drawing out of the old one
TRAIL = 0.6  # how long an afterimage stays where the figure just was
MOTES = (0.3, 0.8)  # specks born per second, idle and busy
MOST_MOTES = 14
SPECKS = "⠁⠂⠄⠈⠐⠠⡀⢀·"
GROUND = "#0b2416"  # the theme's background, which dim tones fade towards

REQUEST = f"""\
James turned on /experimental: you each get a box above the chat for one animated figure made of terminal characters.
{{theme}}
Reply with only the figure, in this format. Don't use tools and don't add anything else. It isn't shown in the chat.

<figure>
caption: up to 24 characters
move: {' | '.join(MOVES)}
speed: {' | '.join(SPEEDS)}
colour: {' | '.join(COLOURS)}
order: 1 2 3 2
often: 4 5 4 | 6 7 8 7 6
rare: 9 10 11 12 11 10 9
dream: one private line on what this grew out of
===
first still
===
second still
</figure>

- It must be the embodiment of you: a living creature or character that feels alive (breathing, blinking, looking about, \
moving its body). Never an inanimate object such as a train, a machine or a building, unless James's theme asks for one.
- Make it detailed and considered: the whole body with a clear silhouette, texture and shading, some asymmetry, not just \
a simple face. Clean, not cluttered. Shade with ░ ▒ ▓ █ and braille: duo draws them in darker and lighter tones of your \
colour, so they give it depth.
- Up to {WIDE} columns by {TALL} rows. About 20 by 9 leaves it room to move.
- 2 to {FRAMES} stills, each a full drawing. Keep the unchanged parts on exactly the same rows and columns in every \
still, so only the moving parts move.
- Give it habits, by still number. order is its resting loop, such as breathing. often lists things it does now and \
then, separated by |, such as a blink or a look about. rare is one thing it does only once in a while. duo picks among \
them at random, so it never quite repeats. often and rare are optional; each is up to {STEPS} steps, and reusing \
stills is cheaper than drawing new ones.
- duo shows it like a dream: stills dissolve into each other, the colour breathes and faint specks drift around it. \
Draw only the creature and anything it holds or sits on. Don't draw specks, trails or a frame.
- Let the work you've been doing shape it loosely, the way a dream reshapes a day, rather than illustrating it. Never \
put words, names, paths or private details in the drawing.
- dream is a private note to your future self, kept by duo and never shown: what this figure grew out of, in a few \
words, without names, paths or private details. Later you'll see your earlier notes and may let an old dream return \
changed.
- Later, if something in the work strikes you as worth dreaming about, end a chat reply with [DREAM] on its own line. \
duo hides it and gives you a chance to redraw when the room is quiet. Use it rarely.
- duo moves the whole figure for you: bob is gentle, pace goes side to side along the floor, climb goes up and down, \
wander drifts about the panel. Don't draw that travel yourself. James likes figures that move about, so use still \
only when it suits the scene.
- Only plain ASCII, box and line drawing, blocks and shades, geometric shapes and braille. No emoji."""

# An occasional chance to change, in two steps so a KEEP never carries the drawing instructions.
CHECK = """\
[room]
A quiet moment: this is your dream check. Nobody sees this message or your reply in the chat. Don't use tools.
{memory}
Has the work since you last drew changed how you'd appear in a dream? Reply with one word: KEEP or CHANGE."""
REDRAW = """\
[room]
You chose a new dream. Draw it now, including its dream line. Nobody sees this in the chat.
"""
MEMORY, KEPT = 6, 24  # dreams shown back to an agent, and kept on disk

STAND_IN = r"""
<figure>
caption: standing by
move: wander
speed: slow
order: 1 1 2 1 3
===
  .----+----.
  | .-----. |
  | |o   o| |
  | |  -  | |
  | '-----' |
  '--+---+--'
 .---+---+---.
/| ░░ [=] ░░ |\
o'---.---.---'o
    ==   ==
===
  .----+----.
  | .-----. |
  | |-   -| |
  | |  -  | |
  | '-----' |
  '--+---+--'
 .---+---+---.
/| ░░ [=] ░░ |\
o'---.---.---'o
    ==   ==
===
  .----+----.  o
  | .-----. | /
  | |o   o| |/
  | |  u  | |
  | '-----' |
  '--+---+--'
 .---+---+---.
/| ▒▒ [=] ▒▒ |
o'---.---.---'
    ==   ==
</figure>
"""


@dataclass
class Figure:
    frames: list  # every still is the same width and height
    order: list  # the resting loop
    caption: str = ""
    move: str = "still"
    pace: float = SPEEDS["slow"]
    colour: str = ""  # "" is the agent's own colour
    often: list = field(default_factory=list)  # habits: each a list of stills
    rare: list = field(default_factory=list)
    dream: str = ""  # the agent's private note on what this grew out of; never drawn
    width: int = field(init=False)
    height: int = field(init=False)

    def __post_init__(self):
        self.width, self.height = len(self.frames[0][0]), len(self.frames[0])


def safe(line):
    """One terminal cell per character, whatever was sent, so a drawing can't push the screen about."""
    def cell(c):
        n = max(0, get_cwidth(c)) if c.isprintable() else 0
        known = " " <= c <= "~" or "\u2500" <= c <= "\u25ff" or "\u2800" <= c <= "\u28ff" or c in "·•°¨´¯≈"
        return c if known and n == 1 else " " * n
    return "".join(map(cell, line.expandtabs(4)))


def steps(text, count):
    """'1 2 3 | 4 5' -> [[0, 1, 2], [3, 4]], keeping only behaviours whose stills all exist."""
    out = []
    for part in re.split(r"[|;]", text):
        n = [int(x) - 1 for x in re.findall(r"\d{1,3}", part)[:STEPS]]
        if n and all(0 <= i < count for i in n):
            out.append(n)
    return out


def parse(reply):
    """An agent's reply -> Figure, or None if there isn't a usable one in it."""
    m = re.search(r"<figure[^>\n]*>[ \t]*\n(.*?)(?:</figure>|\Z)", reply.replace("\r\n", "\n"), re.S)
    if not m:
        return None
    head, *stills = re.split(r"^===[ \t]*(?:\n|\Z)", m[1], flags=re.M)
    stills = [[safe(x) for x in s.split("\n")] for s in stills[:FRAMES]]
    # Trim the margins all the stills share. Trimming each on its own would make the figure jump.
    used = [(y, x) for s in stills for y, line in enumerate(s) for x, c in enumerate(line) if c not in " \u2800"]
    if len(stills) < 2 or not used:
        return None
    top, left = min(y for y, _ in used), min(x for _, x in used)
    height = min(TALL, max(y for y, _ in used) - top + 1)
    width = min(WIDE, max(x for _, x in used) - left + 1)
    frames = [[line[left:left + width].ljust(width) for line in (s + [""] * (top + height))[top:top + height]]
              for s in stills]
    given = {k.strip().lower(): v.strip() for k, _, v in (x.partition(":") for x in head.splitlines())}
    order = (steps(given.get("order", ""), len(frames)) or [list(range(len(frames)))])[0]
    if not any("".join(frames[n]).strip(" \u2800") for n in order):
        return None  # cropping, or the order it asked for, left nothing to see
    move = given.get("move", "").lower()
    return Figure(frames, order, safe(given.get("caption", ""))[:WIDE].strip(), move if move in MOVES else "still",
                  SPEEDS.get(given.get("speed", "").lower(), SPEEDS["slow"]),
                  COLOURS.get(given.get("colour", "").lower(), ""),
                  steps(given.get("often", ""), len(frames)), steps(given.get("rare", ""), len(frames))[:1],
                  safe(given.get("dream", ""))[:DREAM_NOTE].strip())


# -- the private memory: each agent sees only its own earlier dreams ----------------------------------------------------
DREAM_NOTE = 200  # longest dream line kept


def diary(folder, name):
    return Path(folder) / "dreams" / f"{re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-') or 'agent'}.json"


def recall(folder, name):
    """This agent's earlier dreams, oldest first. Missing or broken memory is simply no memory."""
    try:
        got = json.loads(diary(folder, name).read_text())
        return [e for e in got if isinstance(e, dict) and isinstance(e.get("when"), str)][-KEPT:]
    except (OSError, ValueError, TypeError):
        return []


def remember(folder, name, figure, now=None):
    """Keep a new drawing's caption and dream line. Failing to save only loses a memory, never the drawing."""
    if not figure or not (figure.dream or figure.caption):
        return
    path = diary(folder, name)
    if in_repo(path):
        return  # private memory never goes where git could pick it up
    when = (now or datetime.now(timezone.utc)).isoformat(timespec="minutes")
    entries = recall(folder, name) + [{"when": when, "caption": figure.caption, "dream": figure.dream}]
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(path.parent, 0o700)  # readable only by your account, like the saved chats
        tmp = path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(json.dumps(entries[-KEPT:], indent=1, ensure_ascii=False))
        os.chmod(tmp, 0o600)
        tmp.replace(path)
    except OSError:
        pass


def in_repo(path):
    """True if the path is inside this repo or any git work tree."""
    p = Path(path).resolve()
    if Path(__file__).resolve().parent in p.parents:
        return True
    return any((d / ".git").exists() for d in p.parents)


def ago(when, now):
    try:
        s = (now - datetime.fromisoformat(when)).total_seconds()
    except (ValueError, TypeError):
        return "some time ago"
    for size, unit in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if s >= size:
            n = int(s // size)
            return f"{n} {unit}{'s' if n > 1 else ''} ago"
    return "just now"


def memories(entries, now=None):
    now = now or datetime.now(timezone.utc)
    if not entries:
        return "You have no earlier dreams yet."
    lines = [f"- {ago(e['when'], now)}: \"{e.get('caption', '')}\" — {e.get('dream') or '(no note)'}"
             for e in entries[-MEMORY:]]
    return "Your earlier dreams, oldest first. Only you see these:\n" + "\n".join(lines)


def prompt(theme, person, past=None, now=None):
    """/experimental's request. With earlier dreams, they follow it so a new drawing can draw on them."""
    text = "[room]\n" + REQUEST.replace("James", person).replace("{theme}", theme)
    return text + "\n\n" + memories(past, now) if past else text


def check(past, theme="", now=None):
    """Step one of a dream check: short, with its theme and memories, answered KEEP or CHANGE."""
    return CHECK.format(memory=(theme + "\n" if theme else "") + memories(past, now))


def redraw(theme, person):
    """Step two, only after CHANGE: the full drawing instructions."""
    return REDRAW + REQUEST.replace("James", person).replace("{theme}", theme)


def changes(reply):
    """Did a dream check ask to change? Only a clear CHANGE counts; anything else keeps the drawing."""
    words = re.findall(r"[A-Za-z]+", reply or "")
    return bool(words) and words[0].upper() == "CHANGE"


def keeps(reply):
    """A dream check answered with KEEP (or anything with no figure in it) leaves the drawing as it is."""
    return parse(reply) is None


# -- when an agent may change: its own schedule, never while nobody is there ------------------------------------------
EVERY, IDLE, ASK_GAP = 25, 8 * 3600, 10  # its own replies between checks; seconds away; replies between [DREAM]s
TAG = re.compile(r"^[ \t]*\[DREAM\][ \t]*\n?", re.M)


def wants(reply):
    """A chat reply -> (the reply without any [DREAM] line, whether the agent asked to dream)."""
    return TAG.sub("", reply).rstrip(), bool(TAG.search(reply))


class Schedule:
    """Each agent counts its own replies, so the two drift apart. Coming back after IDLE gives both a check.
    An agent's [DREAM] counts only if it has replied ASK_GAP times since its last one. Nothing here runs on a timer:
    it only notices things when the room is in use."""

    def __init__(self, keys, now=time.time):
        self.now, self.keys = now, list(keys)
        self.reset()

    def reset(self):
        self.count = {k: 0 for k in self.keys}
        self.since_ask = {k: ASK_GAP for k in self.keys}
        self.last, self.due = self.now(), set()

    def person(self):
        """James said something. After a long time away, both get a check."""
        t = self.now()
        if t - self.last >= IDLE:
            self.due.update(self.keys)
            self.count = dict.fromkeys(self.keys, 0)
        self.last = t

    def replied(self, key, reply):
        """An agent spoke in the chat. Returns the reply as it should be shown, without any [DREAM]."""
        shown, asked = wants(reply)
        if shown.strip() in ("", "[PASS]"):
            return shown
        self.last = self.now()
        self.count[key] = self.count.get(key, 0) + 1
        self.since_ask[key] = self.since_ask.get(key, ASK_GAP) + 1
        if asked and self.since_ask[key] > ASK_GAP:
            self.due.add(key)
            self.since_ask[key] = 0
        if self.count[key] >= EVERY:
            self.due.add(key)
        if key in self.due:
            self.count[key] = 0
        return shown

    def take(self, key):
        """True once if this agent has a check waiting."""
        if key in self.due:
            self.due.discard(key)
            return True
        return False


def box(columns, rows):
    """Width and height of each box, or (0, 0) if the window is too small for them."""
    wide, tall = min(BOX_WIDE, (columns - LOGO) // 2), min(BOX_TALL, rows - CHAT)
    if wide < WIDE + 2:  # no room for the logo as well, so the boxes meet in the middle
        wide = columns // 2
    return (wide, tall) if wide >= WIDE + 2 and tall >= TALL + 2 else (0, 0)


def drift(t, room, period):
    """0 up to room and back, easing at the ends like something floating rather than marching."""
    return 0 if room <= 0 else round((1 - math.cos(2 * math.pi * t / period)) / 2 * room)


def place(move, t, across, down):
    """Where the figure's corner is after t seconds, always inside the free space."""
    across, down = max(0, across), max(0, down)
    x, y = across // 2, down // 2
    if move == "bob":
        y = min(down, y + round((1 - math.cos(t * 2.2)) / 2))
    elif move == "pace":
        x, y = drift(t, across, 2.4 * across + 6), down
    elif move == "climb":
        y = drift(t, down, 3 * down + 6)
    elif move == "wander":  # two slow periods that don't divide, so the path takes a long time to repeat
        x, y = drift(t, across, 2.2 * across + 7), drift(t + 3, down, 4.1 * down + 9)
    return x, y


def tone(c):
    """How bright a character is drawn, 0 to 1: shading is drawn darker, so a drawing gets depth."""
    if c in "█▓":
        return 1.0
    if c == "▒":
        return 0.8
    if c == "░" or "\u2800" <= c <= "\u28ff":
        return 0.62
    return 0.95


def blend(a, b, k):
    """Colour a moved k of the way to colour b, both '#rrggbb'."""
    p, q = (tuple(int(h[i:i + 2], 16) for i in (1, 3, 5)) for h in (a, b))
    return "#" + "".join(f"{round(x + (y - x) * k):02x}" for x, y in zip(p, q))


def hexcolour(style):
    m = re.fullmatch(r"(?:fg:)?\s*(#[0-9a-fA-F]{6})", (style or "").strip())
    return m[1].lower() if m else None


class Panel(UIControl):
    """A bordered box in a top corner. It fills exactly the space it's given and nothing more."""

    def __init__(self, agent, colour, quiet, chat, now=time.monotonic, rng=None, ground=GROUND):
        self.agent, self.colour, self.quiet, self.chat, self.now = agent, colour, quiet, chat, now
        self.rng, self.ground = rng or random.Random(), hexcolour(ground) or GROUND
        self.figure, self.shown, self.motes = None, None, []
        self.show(None)

    def show(self, figure, waiting=""):
        """A new drawing forms out of whatever was in the box."""
        self.figure, self.waiting = figure, waiting
        self.t, self.last = 0.0, self.now()
        self.queue, self.held, self.frame = [], 0.0, 0
        self.mix = (self.shown or [], 0.0, FORM)  # (rows it dissolves from, [] for empty, when it began, how long)
        self.trail = None  # (rows, when)
        self.at = None
        if figure:
            self.next_behaviour()
            self.frame = self.queue[0][0]

    def is_focusable(self):
        return False

    def mouse_handler(self, event):  # the wheel scrolls the chat from here too
        if event.event_type in (MouseEventType.SCROLL_UP, MouseEventType.SCROLL_DOWN):
            return self.chat.mouse_handler(event)
        return NotImplemented

    # -- what it does ------------------------------------------------------------------------------------------
    def next_behaviour(self):
        """After each round: usually rest again, now and then a habit, once in a while the rare thing or a long hold."""
        f, r = self.figure, self.rng.random()
        if f.rare and r < RARE:
            seq, wait = f.rare[0], f.pace
        elif f.often and r < RARE + OFTEN:
            seq, wait = self.rng.choice(f.often), f.pace
        elif r < RARE + OFTEN + LINGER:
            seq, wait = f.order[:1], REST + self.rng.uniform(3, 8)
        else:
            seq, wait = f.order, f.pace + REST
        self.queue = [(n, f.pace) for n in seq]
        self.queue[0] = (seq[0], wait)

    def advance(self, dt):
        """Move the clock on, stepping through stills. Returns True when the still changed."""
        self.held += dt
        changed = False
        for _ in range(4 * STEPS):  # a long gap can't spin here
            n, wait = self.queue[0]
            if self.held < wait:
                break
            self.held -= wait
            self.queue.pop(0)
            if not self.queue:
                self.next_behaviour()
            changed = changed or self.queue[0][0] != self.frame
            self.frame = self.queue[0][0]
        else:
            self.held = 0.0
        return changed

    def still(self):
        return self.figure.frames[self.frame]

    # -- how it looks ------------------------------------------------------------------------------------------
    def rows(self, width, height):
        """The box's inside as plain text, one string per row. Tones for each cell are kept in self.tones."""
        now = self.now()
        dt = max(0.0, min(1.0, now - self.last)) * (BUSY if self.agent.busy else 1)
        self.t, self.last = self.t + dt, now
        f = self.figure
        grid = [[" "] * width for _ in range(height)]
        tones = [[1.0] * width for _ in range(height)]
        changed = bool(f) and self.advance(dt)
        if self.mix[0] is not None and self.t - self.mix[1] >= self.mix[2]:
            self.mix = (None, 0.0, 0.0)
        if changed and self.mix[0] is None and self.shown:
            self.mix = (self.shown, self.t, min(DISSOLVE, 0.5 * f.pace))  # a quick blink stays a blink
        if f:
            x, y = place(f.move, self.t, width - f.width, height - f.height)
            if self.at and self.at != (x, y) and self.shown:
                self.trail = (self.shown, self.t)
            self.at = (x, y)
            for i, line in enumerate(self.still()):
                for j, c in enumerate(line):
                    if 0 <= y + i < height and 0 <= x + j < width and c != " ":
                        grid[y + i][x + j], tones[y + i][x + j] = c, tone(c)
        figure_rows = ["".join(r) for r in grid]
        self.trace(grid, tones, width, height)
        self.dissolve(grid, tones, width, height)
        if f:
            self.specks(grid, tones, width, height, dt)
        self.shown = figure_rows if f else None
        self.tones = tones
        return ["".join(r) for r in grid]

    def trace(self, grid, tones, width, height):
        """A faint afterimage where the figure just was, in cells it has left empty."""
        if not self.trail:
            return
        rows, when = self.trail
        age = (self.t - when) / TRAIL
        if age >= 1 or len(rows) != height or len(rows[0]) != width:
            self.trail = None
            return
        for i, line in enumerate(rows):
            for j, c in enumerate(line):
                if c != " " and grid[i][j] == " ":
                    grid[i][j], tones[i][j] = c, 0.25 * (1 - age)

    def dissolve(self, grid, tones, width, height):
        """While a change is under way, each cell keeps its old look until its own random moment comes."""
        old, began, span = self.mix
        if old is None or span <= 0 or width < 1 or height < 1:
            return
        k = (self.t - began) / span
        if k >= 1:
            self.mix = (None, 0.0, 0.0)
            return
        old = old or [" " * width] * height  # a first drawing forms out of the empty box
        if len(old) != height or len(old[0]) != width:  # the window was resized mid-change: just show the new
            return
        for i in range(height):
            for j in range(width):
                if self.rank(i, j) > k:
                    c = old[i][j]
                    if c != grid[i][j]:
                        grid[i][j] = c
                        tones[i][j] = tone(c) * (1 - 0.5 * k) if c != " " else 1.0

    def rank(self, i, j):
        """A fixed random moment for each cell, so the dissolve is a scatter, not a wipe."""
        return ((i * 7919 + j * 104729 + 13) * 2654435761 % 4294967296) / 4294967296

    def specks(self, grid, tones, width, height, dt):
        """Faint specks rise and sway around the figure: more of them while its agent works."""
        if width < 1 or height < 1:
            return
        rate = MOTES[1] if self.agent.busy else MOTES[0]
        if self.rng.random() < rate * dt:
            self.motes.append([self.rng.random(), 1.0, self.t, self.rng.uniform(3, 7), self.rng.choice(SPECKS)])
        alive = []
        for m in self.motes:
            fx, fy, born, life, c = m
            age = (self.t - born) / life
            if age >= 1:
                continue
            alive.append(m)
            j = int((fx + 0.04 * math.sin(self.t * 1.3 + born)) % 1 * width)
            i = int((fy - age * 0.9) * (height - 1) + 0.5)
            if 0 <= i < height and 0 <= j < width and grid[i][j] == " ":
                grid[i][j], tones[i][j] = c, 0.45 * math.sin(math.pi * age)
        self.motes = alive[-MOST_MOTES:]

    def glow(self):
        """The colour breathes, slowly, a little brighter while its agent works."""
        return (0.9 if self.agent.busy else 0.82) + 0.12 * math.sin(self.t * 2 * math.pi / 6)

    def paint(self, row, tones, style):
        """One row as styled runs: each cell in its tone of the figure's colour."""
        base = hexcolour(style)
        if not base:
            return [(style, row)]
        out, g = [], self.glow()
        for c, k in zip(row, tones):
            s = "fg:" + blend(self.ground, base, max(0.0, min(1.0, k * g)))
            if out and out[-1][0] == s:
                out[-1] = (s, out[-1][1] + c)
            else:
                out.append((s, c))
        return out

    def create_content(self, width, height):
        height = height or 0
        if width < 2 or height < 2:
            return UIContent(get_line=lambda i: [("", " " * width)], line_count=height, show_cursor=False)
        inner, q = width - 2, self.quiet
        style = (self.figure and self.figure.colour) or self.colour
        label = self.figure.caption if self.figure else self.waiting
        edge = lambda text: (f" {text} " if text else "")[:inner].center(inner, "─")
        body = self.rows(inner, height - 2)
        lines = [[(q, "╭" + edge(self.agent.name) + "╮")],
                 *([(q, "│"), *self.paint(row, tones, style), (q, "│")] for row, tones in zip(body, self.tones)),
                 [(q, "╰" + edge(label) + "╯")]]
        return UIContent(get_line=lambda i: lines[i], line_count=height, show_cursor=False)
