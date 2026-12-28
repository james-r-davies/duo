"""/experimental: each agent draws one animated figure, then everything here is local and costs no tokens."""
import re
import time
from dataclasses import dataclass, field

from prompt_toolkit.layout.controls import UIContent, UIControl
from prompt_toolkit.mouse_events import MouseEventType
from prompt_toolkit.utils import get_cwidth

WIDE, TALL, FRAMES = 24, 10, 15  # largest figure, and most stills
BOX_WIDE, BOX_TALL = 44, 14  # largest box, border included. Smallest is the largest figure plus its border
LOGO = 22  # columns kept between the boxes for the duo logo, where the window is wide enough
CHAT = 16  # rows always kept below the boxes for the chat and prompt
SPEEDS = {"slow": 1.0, "medium": 0.6, "fast": 0.3}  # seconds per still
MOVES = ("still", "bob", "pace", "climb", "wander")
COLOURS = {"orange": "#ff875f", "green": "#5fd7af", "blue": "#87afff", "gold": "#e0b84c", "pink": "#e79ac0",
           "purple": "#b79af0", "cyan": "#7fd0dc", "white": "#d8e8dc", "grey": "#8fae9a"}
REST = 2.0  # extra seconds on the first still of each round, so it isn't always busy
BUSY = 1.5  # how much livelier it gets while its agent is working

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
===
first still
===
second still
</figure>

- It must be the embodiment of you: a living creature or character that feels alive (breathing, blinking, looking about, \
moving its body). Never an inanimate object such as a train, a machine or a building, unless James's theme asks for one.
- Make it detailed and considered: the whole body with shape and shading, not just a simple face. Clean, not cluttered.
- Up to {WIDE} columns by {TALL} rows. About 18 by 8 leaves it room to move.
- 2 to {FRAMES} stills. Use 2 to 4 for a small movement and more only if the action needs it. Each one is a full drawing.
- Keep the unchanged parts on exactly the same rows and columns in every still, so only the moving parts move.
- duo moves the whole figure for you: bob is gentle, pace goes side to side along the floor, climb goes up and down, \
wander roams the panel. Don't draw that travel yourself. James likes figures that move about, so use still only when it \
suits the scene.
- order is optional. It replays stills by number, up to 40 steps, which is cheaper than drawing them again.
- Only plain ASCII, box and line drawing, blocks and shades, geometric shapes and braille. No emoji."""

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
    order: list
    caption: str = ""
    move: str = "still"
    pace: float = SPEEDS["slow"]
    colour: str = ""  # "" is the agent's own colour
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
    order = [int(n) - 1 for n in re.findall(r"\d{1,3}", given.get("order", ""))[:40]]
    if not order or not all(0 <= n < len(frames) for n in order):
        order = list(range(len(frames)))
    if not any("".join(frames[n]).strip(" \u2800") for n in order):
        return None  # cropping, or the order it asked for, left nothing to see
    move = given.get("move", "").lower()
    return Figure(frames, order, safe(given.get("caption", ""))[:WIDE].strip(), move if move in MOVES else "still",
                  SPEEDS.get(given.get("speed", "").lower(), SPEEDS["slow"]),
                  COLOURS.get(given.get("colour", "").lower(), ""))


def box(columns, rows):
    """Width and height of each box, or (0, 0) if the window is too small for them."""
    wide, tall = min(BOX_WIDE, (columns - LOGO) // 2), min(BOX_TALL, rows - CHAT)
    if wide < WIDE + 2:  # no room for the logo as well, so the boxes meet in the middle
        wide = columns // 2
    return (wide, tall) if wide >= WIDE + 2 and tall >= TALL + 2 else (0, 0)


def sweep(t, room):
    """0 up to room and back again, one step at a time."""
    if room <= 0:
        return 0
    n = int(t) % (2 * room)
    return min(n, 2 * room - n)


def place(move, t, across, down):
    """Where the figure's corner is after t seconds, always inside the free space."""
    across, down = max(0, across), max(0, down)
    x, y = across // 2, down // 2
    if move == "bob":
        y = min(down, y + int(t / 1.2) % 2)
    elif move == "pace":
        x, y = sweep(t * 1.2, across), down
    elif move == "climb":
        y = sweep(t * 0.8, down)
    elif move == "wander":
        x, y = sweep(t * 0.9, across), sweep(t * 0.5 + down // 2, down)
    return x, y


class Panel(UIControl):
    """A bordered box in a top corner. It fills exactly the space it's given and nothing more."""

    def __init__(self, agent, colour, quiet, chat, now=time.monotonic):
        self.agent, self.colour, self.quiet, self.chat, self.now = agent, colour, quiet, chat, now
        self.show(None)

    def show(self, figure, waiting=""):
        self.figure, self.waiting = figure, waiting
        self.t, self.last = 0.0, self.now()

    def is_focusable(self):
        return False

    def mouse_handler(self, event):  # the wheel scrolls the chat from here too
        if event.event_type in (MouseEventType.SCROLL_UP, MouseEventType.SCROLL_DOWN):
            return self.chat.mouse_handler(event)
        return NotImplemented

    def still(self):
        f = self.figure
        t = self.t % (len(f.order) * f.pace + REST)
        return f.frames[f.order[max(0, min(len(f.order) - 1, int((t - REST) / f.pace)))]]

    def rows(self, width, height):
        now = self.now()
        self.t += max(0.0, min(1.0, now - self.last)) * (BUSY if self.agent.busy else 1)
        self.last = now
        rows, f = [" " * width] * height, self.figure
        if f:
            x, y = place(f.move, self.t, width - f.width, height - f.height)
            for i, line in enumerate(self.still()):
                if y + i < height:
                    rows[y + i] = (" " * x + line)[:width].ljust(width)
        return rows

    def create_content(self, width, height):
        height = height or 0
        if width < 2 or height < 2:
            return UIContent(get_line=lambda i: [("", " " * width)], line_count=height, show_cursor=False)
        inner, q = width - 2, self.quiet
        style = (self.figure and self.figure.colour) or self.colour
        label = self.figure.caption if self.figure else self.waiting
        edge = lambda text: (f" {text} " if text else "")[:inner].center(inner, "─")
        lines = [[(q, "╭" + edge(self.agent.name) + "╮")],
                 *([(q, "│"), (style, row), (q, "│")] for row in self.rows(inner, height - 2)),
                 [(q, "╰" + edge(label) + "╯")]]
        return UIContent(get_line=lambda i: lines[i], line_count=height, show_cursor=False)
