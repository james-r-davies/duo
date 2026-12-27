"""Loads theme.toml and changes the terminal's colours while duo is open."""
import os
import re
import select
import sys
import termios
import tomllib
import tty
from pathlib import Path

DEFAULTS = dict(background="#0b2416", text="#d8e8dc", quiet="#8fae9a", bar="#143a25", question="#ffd75f",
                claude="#ff875f", gpt="#5fd7af", james="#87afff",
                window_colours=True, banner=True, tab_title=True, boxes=True)


def load(path=Path(__file__).resolve().parent / "theme.toml"):
    """(theme, problems). A bad setting falls back to its default, so a typo can't stop duo opening."""
    theme, problems = dict(DEFAULTS), []
    try:
        given = tomllib.loads(Path(path).read_text())
    except (OSError, ValueError) as e:
        return theme, [f"theme.toml couldn't be read, using the standard look: {e}"]
    for k, v in given.items():
        if k not in DEFAULTS:
            problems.append(f"theme.toml: no setting called {k}")
        elif isinstance(DEFAULTS[k], bool):
            if isinstance(v, bool):
                theme[k] = v
            else:
                problems.append(f"theme.toml: {k} must be true or false")
        elif isinstance(v, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", v):
            theme[k] = v
        else:
            problems.append(f'theme.toml: {k} must look like "#0b2416"')
    return theme, problems


def ansi(colour):
    r, g, b = (int(colour[i:i + 2], 16) for i in (1, 3, 5))
    return f"\x1b[38;2;{r};{g};{b}m"


def _can_recolour():
    """Ask for the current background. No answer means it may not be able to put it back, so leave it alone."""
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    got = b""
    try:
        tty.setraw(fd)
        os.write(sys.stdout.fileno(), b"\x1b]11;?\x07")
        while not got.endswith((b"\x07", b"\x1b\\")) and select.select([fd], [], [], 0.3)[0]:
            got += os.read(fd, 100)
    finally:
        termios.tcsetattr(fd, termios.TCSANOW, old)
    return b"]11;rgb:" in got


class Window:
    """with Window(theme): colours on the way in, back to normal on the way out."""

    def __init__(self, theme):
        self.theme, self.coloured, self.titled = theme, False, False
        self.tty = sys.stdin.isatty() and sys.stdout.isatty()

    def write(self, s):
        os.write(sys.__stdout__.fileno(), s.encode())

    def title(self, text):
        if self.tty and self.theme["tab_title"]:
            self.titled = True
            self.write(f"\x1b]0;{text}\x07")

    def __enter__(self):
        if self.tty and self.theme["window_colours"] and _can_recolour():
            self.coloured = True
            self.write(f"\x1b]10;{self.theme['text']}\x07\x1b]11;{self.theme['background']}\x07")
        return self

    def __exit__(self, *_):
        if self.coloured:
            self.write("\x1b]110\x07\x1b]111\x07")
        if self.titled:
            self.write("\x1b]0;\x07")
