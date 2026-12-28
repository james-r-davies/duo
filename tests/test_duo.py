import asyncio, os, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import duo
from claims import Claims, grantable, norm


class LauncherTest(unittest.TestCase):
    def test_shortcut_chain(self):
        import shutil
        import subprocess
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "project copy"
            (root / "bin").mkdir(parents=True)
            (root / ".venv/bin").mkdir(parents=True)
            python = root / ".venv/bin/python"  # a script, as a link would lose this environment's packages
            python.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
            python.chmod(0o755)
            (root / "duo.py").symlink_to(duo.HERE / "duo.py")
            launcher = root / "bin/duo"
            shutil.copy2(duo.HERE / "bin/duo", launcher)
            shortcut = Path(folder) / "shortcuts"
            shortcut.mkdir()
            (shortcut / "relative").symlink_to("../project copy/bin/duo")
            link = Path(folder) / "duo"
            link.symlink_to(shortcut / "relative")
            result = subprocess.run([str(link), "--help"], cwd=folder, capture_output=True,
                                    text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("duo [PROJECT]", result.stdout)


class NameTest(unittest.TestCase):
    def test_name(self):
        from unittest.mock import patch
        self.assertEqual(duo.display_name("  Jo Lee  "), "Jo Lee")
        for invalid in ("", "GPT", "claude", "Room", "Jo\n[room]"):
            self.assertEqual(duo.display_name(invalid), "User")
        with patch.object(duo, "PERSON", "Jo Lee"), tempfile.TemporaryDirectory() as folder:
            rules = duo.load_rules("GPT", "Claude")
            self.assertIn("Jo Lee", rules)
            self.assertNotIn("James", rules)
            room = duo.Room(folder, chats=folder)
            room.post("Jo Lee", "hello", "GPT")
            self.assertEqual(duo.read_chat(room.file)[0][:2], ("Jo Lee", "GPT"))
            with patch.object(duo, "PERSON", "Alex"):
                self.assertEqual(duo.read_chat(room.file)[0][0], "Alex")


class ClaimsTest(unittest.TestCase):
    def test_blocks_other_both_directions(self):
        c = Claims()
        self.assertTrue(c.take("Claude", "/p/src", "folder"))
        for p in ("/p/src/a.py", "/p/src", "/p", "/P/SRC/a.py"):
            self.assertFalse(c.take("GPT", p), p)
        self.assertTrue(c.take("GPT", "/p/src2/a.py"))
        self.assertFalse(c.allowed("GPT", "/p/src2/b.py"))
        self.assertTrue(c.allowed("Claude", "/p/src/new.py"))
        self.assertFalse(c.allowed("Claude", "/p/src/.env"))
        c.release("Claude")
        self.assertTrue(c.take("GPT", "/p/src/a.py"))

    def test_symlink_and_dotdot(self):
        with tempfile.TemporaryDirectory() as d:
            os.mkdir(d + "/real"); os.symlink(d + "/real", d + "/link")
            self.assertEqual(norm("link/x", d), norm("real/x", d))
            self.assertEqual(norm("real/../real/x", d), norm("real/x", d))

    def test_home_not_grantable(self):
        self.assertFalse(grantable(norm("~"))); self.assertFalse(grantable("/"))
        self.assertTrue(grantable(norm("~/duo")))


class ParseTest(unittest.TestCase):
    def test_parsing(self):
        self.assertEqual(duo.parse_talk("long tabs or spaces"), (6, "tabs or spaces"))
        self.assertEqual(duo.parse_talk("10 tabs"), (10, "tabs"))
        self.assertEqual(duo.parse_talk("tabs"), (2, "tabs"))
        self.assertTrue(duo.mentions("ok\n@gpt what do you think?", "gpt"))
        self.assertFalse(duo.mentions("mail me@gpt.com", "gpt"))
        self.assertNotIn("\x1b", duo.clean("a\x1b[2Jb"))


class ThemeTest(unittest.TestCase):
    def test_bad_settings_fall_back(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "t.toml"
            f.write_text('claude = "orange"\nboxes = false\nnope = 1\nbackground = "#000000"')
            look, problems = duo.theme.load(f)
            self.assertEqual((look["claude"], look["boxes"], look["background"]), ("#ff875f", False, "#000000"))
            self.assertEqual(len(problems), 2)
            f.write_text("= broken"); self.assertEqual(duo.theme.load(f)[0], duo.theme.DEFAULTS)

    def test_shipped_theme_is_valid(self):
        self.assertEqual(duo.theme.load()[1], [])


class ResizeTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.room = duo.Room(os.getcwd())
        self.room.header()

    def draw(self, width, height=80):
        view = self.room.screen.create_content(width, height)
        lines = ["".join(t[1] for t in view.get_line(i)) for i in range(view.line_count)]
        self.assertTrue(all(duo.Text(line).cell_len <= width for line in lines))
        return "\n".join(lines)

    def test_reflow(self):
        self.room.post("GPT", "|Name|Price|Quantity|\n|---|---|---|\n|Apple|123|456|")
        self.room.post(duo.PERSON, "A longer message that should wrap at narrow widths")
        wide = self.draw(120)
        self.assertIn("Price: 123", self.draw(32))
        self.assertNotIn("Price: 123", wide)
        for width in (19, 16, 12, 5, 1):
            self.draw(width)
        self.assertEqual(wide, self.draw(120))
        self.assertEqual(len(self.room.log), 2)

    async def test_resize_during_approval(self):
        from prompt_toolkit.application.current import create_app_session
        from prompt_toolkit.data_structures import Size
        from prompt_toolkit.input.defaults import create_pipe_input
        from prompt_toolkit.output import DummyOutput
        with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
            width, rows = 100, 24
            app = self.room.application()
            app.output.get_size = lambda: Size(rows=rows, columns=width)
            job = asyncio.create_task(app.run_async())
            request = asyncio.create_task(self.room.approve(self.room.agents["gpt"],
                dict(kind="tool", paths=[], detail="sample request", tool="sample")))
            try:
                pipe.send_text("draft")
                rendered = asyncio.Event()
                app.after_render += lambda sender: rendered.set()
                for width in (100, 30, 120):
                    app.invalidate()
                    for _ in range(5):
                        await asyncio.wait_for(rendered.wait(), 2)
                        rendered.clear()
                        if self.room.screen.width == width and app.current_buffer.text:
                            break
                    self.assertEqual(self.room.screen.width, width)
                    self.assertEqual(app.current_buffer.text, "draft")
                    self.assertIn("sample request", self.draw(width))
                    self.assertFalse(request.done())
                pipe.send_text("\x15n\r")
                self.assertFalse((await asyncio.wait_for(request, 2))[0])
                self.room.experimental = True
                # The boxes come and go above the chat, which always keeps the full width. page is its height less one.
                for width, rows, page in ((180, 50, 33), (52, 28, 13), (51, 28, 25), (180, 27, 24), (180, 50, 33)):
                    for _ in range(5):
                        rendered.clear(); app.invalidate()
                        await asyncio.wait_for(rendered.wait(), 2)
                    self.assertEqual((self.room.screen.width, self.room.screen.page), (width, page))
            finally:
                pipe.send_text("\x03/quit\r")
                await asyncio.wait_for(job, 2)


class TranscriptTest(unittest.TestCase):
    def test_drag_copy(self):
        from unittest.mock import patch
        from prompt_toolkit.data_structures import Point
        from prompt_toolkit.mouse_events import MouseEvent, MouseEventType, MouseButton
        screen = duo.Transcript()
        screen.add("[bold]one café[/bold]  \nsecond row")
        def mouse(kind, x, y):
            screen.mouse_handler(MouseEvent(Point(x, y), MouseEventType[kind], MouseButton.LEFT, frozenset()))
        with patch.object(sys, "platform", "darwin"), patch("duo.subprocess.run") as copy:
            screen.create_content(30, 5)
            mouse("MOUSE_DOWN", 5, 1)
            mouse("MOUSE_MOVE", 4, 0)
            row = screen.create_content(30, 5).get_line(0)
            self.assertIn("reverse", row[4][0])
            mouse("MOUSE_UP", 4, 0)
            copy.assert_called_once_with(["/usr/bin/pbcopy"], input="café\nsecond".encode(), check=True, timeout=1)
            mouse("MOUSE_DOWN", 0, 0)
            mouse("MOUSE_UP", 0, 0)
            mouse("MOUSE_DOWN", 0, 0)
            mouse("SCROLL_UP", 0, 0)
            self.assertEqual(screen.offset, 3)
            mouse("MOUSE_UP", 3, 0)
            copy.assert_called_once()


class PromptTest(unittest.IsolatedAsyncioTestCase):
    async def test_new_lines(self):
        from prompt_toolkit.application.current import create_app_session
        from prompt_toolkit.input.defaults import create_pipe_input
        from prompt_toolkit.output import DummyOutput
        room = duo.Room(os.getcwd()); got = []
        def line(text):
            got.append(text); return text != "/quit"
        room.line = line
        with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
            job = asyncio.create_task(room.application().run_async())
            for key in ("\n", "\\\r", "\x1b\r", "\x1b[27;2;13~", "\x1b[13;2u"):
                pipe.send_text(f"one{key}  - two{key}three\r")        # the indent carries on to the next line
            pipe.send_text("\x1b[200~a\nb\x1b[201~\r")                 # a paste stays one message
            pipe.send_text("plain\r/quit\r")
            await asyncio.wait_for(job, 5)
        self.assertEqual(got, ["one\n  - two\n  three"] * 5 + ["a\nb", "plain", "/quit"])

    async def test_command_with_topic_on_a_new_line(self):
        room = duo.Room(os.getcwd()); got = []
        async def discuss(n, topic): got.append((n, topic))
        room.discuss = discuss
        await room.command("/talk\nfirst\nsecond"); await room.command("/talk long\nfirst\nsecond")
        self.assertEqual(got, [(2, "first\nsecond"), (6, "first\nsecond")])


class FigureTest(unittest.TestCase):
    def make(self, *stills, head=""):
        return duo.figures.parse(f"<figure>\n{head}\n" + "".join(f"===\n{s}\n" for s in stills) + "</figure>")

    def test_format(self):
        f = self.make("  /o\\\n   |", "  /-\\\n   |", head="caption: hi\nmove: pace\nspeed: fast\ncolour: gold\norder: 1 2 1")
        self.assertEqual(f.frames, [["/o\\", " | "], ["/-\\", " | "]])      # shared margin gone, nothing shifted
        self.assertEqual((f.caption, f.move, f.pace, f.colour, f.order), ("hi", "pace", 0.3, "#e0b84c", [0, 1, 0]))
        f = self.make("a", "b", head="move: explode\nspeed: 9\ncolour: red\norder: 1 7")
        self.assertEqual((f.move, f.pace, f.colour, f.order), ("still", 1.0, "", [0, 1]))
        self.assertEqual(len(self.make(*"abcdefghijklmnopqrstuvwxyz0123").frames), 24)
        for bad in ("", "sorry, no", "<figure>\n</figure>", "<figure>\n===\na\n</figure>", "<figure>\n===\n \n===\n \n</figure>"):
            self.assertIsNone(duo.figures.parse(bad), bad)
        self.assertIsNone(self.make("", "a", head="order: 1 1"))              # only the blank still would play
        corners = " " * 40 + "a" + "\n" * 20 + "a"
        self.assertIsNone(self.make(corners, corners))                        # everything visible was cropped off
        self.assertIsNotNone(self.make("", "a", head="order: 1 2"))           # a blink is fine
        self.assertIsNotNone(duo.figures.parse(duo.figures.STAND_IN))

    def test_nothing_leaves_the_panel(self):
        from types import SimpleNamespace as NS
        nasty = "\x1b[2J\x1b]0;x\x07日本\u200d👩\u200d💻e\u0301\u202e\t|" + "x" * 90
        for move in duo.figures.MOVES:
            f = self.make("\n".join([nasty] * 40), "ab\ncd", head=f"move: {move}\ncaption: {nasty}")
            self.assertLessEqual((f.width, f.height), (24, 10))
            for figure in (f, self.make("ab\ncd", "ab\ncx", head=f"move: {move}\ncaption: c"), None):
                clock = [0.0]; p = duo.figures.Panel(NS(busy=True, name="Claude"), "", "", None, now=lambda: clock[0])
                p.show(figure, "drawing..."); places = set()
                for n in range(400):
                    clock[0] += 0.2
                    for w, h in ((26, 30), (36, 9), (3, 1), (26, 0)):
                        rows = p.rows(w, h)
                        self.assertEqual((len(rows), {duo.Text(r).cell_len for r in rows} or {w}), (h, {w}))
                        self.assertTrue(all(r.isprintable() for r in rows))
                        if (w, h) == (26, 30) and n >= 20:
                            places.add(next((i, r.find("ab")) for i, r in enumerate(rows + ["ab"]) if "ab" in r))
                for w, h in ((44, 14), (26, 12), (5, 3), (1, 1), (26, 0)):    # border, name and caption included
                    c = p.create_content(w, h)
                    lines = ["".join(t for _, t in c.get_line(i)) for i in range(c.line_count)]
                    self.assertEqual((len(lines), {duo.Text(x).cell_len for x in lines} or {w}), (h, {w}))
                    self.assertTrue(all(x.isprintable() for x in lines))
                if figure and figure is not f:
                    self.assertEqual(len(places) > 1, move != "still", move)

    def test_boxes_leave_the_chat_room(self):
        for columns in range(1, 300):
            for rows in range(1, 80):
                w, h = duo.figures.box(columns, rows)
                self.assertTrue((w, h) == (0, 0) or
                                (26 <= w <= 44 and 2 * w <= columns and 12 <= h <= 14 and rows - h >= 16), (columns, rows))
                if w and columns >= 74:                                      # the logo always fits between them
                    self.assertGreaterEqual(columns - 2 * w, max(map(len, duo.LOGO.splitlines())))
        self.assertEqual([duo.figures.box(*x) for x in ((52, 28), (51, 28), (52, 27), (200, 60))],
                         [(26, 12), (0, 0), (0, 0), (44, 14)])


class RoomTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.d = tempfile.TemporaryDirectory(); self.addCleanup(self.d.cleanup)
        self.r = duo.Room(self.d.name); self.r.show = lambda *a: None
        self.c, self.g = self.r.agents["claude"], self.r.agents["gpt"]

    def edit(self, agent, *paths):
        return asyncio.ensure_future(self.r.approve(agent, dict(kind="edit", paths=list(paths), detail="", tool="x")))

    async def test_edit_flow(self):
        t = self.edit(self.c, "src/a.py"); await asyncio.sleep(0)
        self.r.line("a"); self.assertTrue((await t)[0])
        self.assertTrue((await self.edit(self.c, "src/b.py"))[0])      # same folder: no question
        self.assertFalse((await self.edit(self.g, "src/c.py"))[0])     # other agent: blocked, no question
        self.assertFalse((await self.edit(self.g))[0])                 # unknown target: blocked
        t = self.edit(self.g, "docs/x.md"); await asyncio.sleep(0)
        self.r.line("n"); self.assertFalse((await t)[0])

    async def test_race_for_same_file(self):
        a, b = self.edit(self.c, "x/a.py"), self.edit(self.g, "x/a.py"); await asyncio.sleep(0)
        self.r.line("y"); await a; await asyncio.sleep(0)
        self.r.line("y")
        self.assertTrue(a.result()[0]); self.assertFalse((await b)[0])

    async def test_stop_denies(self):
        t = self.edit(self.c, "x/a.py"); await asyncio.sleep(0)
        await self.r.stop(); self.assertFalse((await t)[0]); self.assertEqual(self.r.asks, [])

    async def fake(self, scripts):
        order = []
        for k, a in self.r.agents.items():
            async def ask(text, k=k):
                order.append((k, text)); return scripts[k].pop(0)
            a.ask = ask
        return order

    async def test_mentions_are_capped(self):
        o = await self.fake({"claude": ["@gpt a"] * 9, "gpt": ["@claude b"] * 9})
        self.r.post(duo.PERSON, "hi", "Claude"); await self.r.converse(["claude"])
        self.assertEqual([k for k, _ in o], ["claude", "gpt", "claude"])
        self.assertIn("to Claude only", o[1][1])

    async def test_discussion_length_and_early_end(self):
        o = await self.fake({"claude": ["x"] * 9, "gpt": ["y"] * 9})
        self.r.post(duo.PERSON, "t"); await self.r.discuss(3, "t"); self.assertEqual(len(o), 6)
        o = await self.fake({"claude": ["x\n[DONE]"] * 9, "gpt": ["y [DONE]"] * 9})
        self.r.post(duo.PERSON, "t"); await self.r.discuss(6, "t"); self.assertEqual(len(o), 4)
        self.assertNotIn("[DONE]", self.r.log[-1][1])

    async def test_talk_opens_blind_then_shares(self):
        o = await self.fake({"claude": ["CLAUDE1", "CLAUDE2"], "gpt": ["GPT1", "GPT2"]})
        self.r.post(duo.PERSON, "topic"); await self.r.discuss(2, "topic")
        self.assertEqual([k for k, _ in o], ["claude", "gpt", "claude", "gpt"])
        self.assertNotIn("CLAUDE1", o[1][1])
        self.assertIn("GPT1", o[2][1])
        self.assertIn("CLAUDE1", o[3][1]); self.assertIn("CLAUDE2", o[3][1])

    async def test_busy_agent_still_answers_blind(self):
        o = await self.fake({"claude": ["C1", "C2"], "gpt": ["G1", "G2"]})
        await self.r.locks["claude"].acquire()                         # Claude is still busy
        self.r.post(duo.PERSON, "question"); t = asyncio.ensure_future(self.r.converse(["claude", "gpt"]))
        while len(self.r.log) < 2:
            await asyncio.sleep(0)
        self.assertEqual(self.r.log[-1][1], "G1")                      # GPT has already answered
        self.r.locks["claude"].release(); await t
        self.assertIn("question", o[1][1]); self.assertNotIn("G1", o[1][1])
        self.r.post(duo.PERSON, "next"); await self.r.converse(["claude"])
        self.assertIn("G1", o[2][1])                                   # held back, not lost

    async def until(self, text):
        for _ in range(200):
            if any(t == text for _, t, _ in self.r.log):
                return
            await asyncio.sleep(0)
        self.fail(f"{text} never arrived")

    def ask(self, agent, kind, detail="", paths=()):
        return asyncio.ensure_future(self.r.approve(agent, dict(kind=kind, paths=list(paths), detail=detail, tool="t")))

    async def test_auto_says_yes_but_keeps_its_limits(self):
        waiting = self.ask(self.g, "command", "pytest"); risky = self.ask(self.g, "command", "rm x")
        await asyncio.sleep(0)
        await self.r.command("/auto on")
        self.assertTrue((await waiting)[0])                            # already waiting: answered
        await asyncio.sleep(0); self.assertFalse(risky.done()); self.r.line("n"); self.assertFalse((await risky)[0])
        self.assertTrue((await self.ask(self.c, "command", "ls -la"))[0])
        web = dict(kind="tool", paths=[], detail="{}", tool="WebSearch")
        self.assertTrue((await self.r.approve(self.c, web))[0])
        t = self.ask(self.c, "tool", "{}"); await asyncio.sleep(0)     # a tool it doesn't know
        self.assertFalse(t.done()); self.r.line("n"); await t
        self.assertTrue((await self.ask(self.c, "edit", "+ x", ["a.py"]))[0])
        self.assertFalse((await self.ask(self.g, "edit", "+ x", ["a.py"]))[0])    # held by Claude: still blocked
        for kind, detail, paths in (("command", "git push", ()), ("edit", "", ["/tmp/elsewhere.py"]),
                                    ("edit", "", [".env"]), ("read", "", [".env"])):
            t = self.ask(self.c, kind, detail, paths); await asyncio.sleep(0)
            self.assertFalse(t.done(), (kind, detail, paths)); self.r.line("n"); self.assertFalse((await t)[0])
        await self.r.command("/auto off")
        t = self.ask(self.c, "command", "ls"); await asyncio.sleep(0)
        self.assertFalse(t.done()); self.r.line("n"); await t

    async def test_auto_approvals_share_one_line(self):
        del self.r.show                                                # use the real one
        self.r.auto = True
        def view(width=100):
            v = self.r.screen.create_content(width, 200)
            return ["".join(p[1] for p in v.get_line(i)).strip() for i in range(v.line_count)]
        async def web(tool, detail):
            self.assertTrue((await self.r.approve(self.c, dict(kind="tool", paths=[], detail=detail, tool=tool)))[0])
        await web("WebSearch", '{"query": "ai jobs"}')
        self.assertEqual(view(), ["auto yes · Claude: 1 search · latest: ai jobs"])
        await web("WebFetch", '{"url": "https://example.com/a?b=c", "prompt": "p"}')
        await self.ask(self.g, "command", "ls\n -la")                  # the other agent has its own line
        await web("WebFetch", '{"url": "https://example.org/z"}')
        await self.ask(self.c, "edit", "+ x", ["src/a.py"])
        self.assertEqual(view(), ["auto yes · Claude: 1 search, 2 web pages, 1 edit · latest: a.py",
                                  "auto yes · GPT: 1 command · latest: ls -la"])
        self.assertEqual(len(view(20)), 2)                             # still a line each when narrow
        for odd in ("[]", "not json", '{"url": "http://[bad"}'):
            await web("WebFetch", odd)
        self.assertEqual(view()[0], "auto yes · Claude: 1 search, 5 web pages, 1 edit")
        self.r.set_status(self.c, "")                                  # turn over
        await self.ask(self.c, "command", "pwd")
        self.assertEqual(view()[2:], ["auto yes · Claude: 1 command · latest: pwd"])
        await self.r.command("/activity")                              # nothing is lost
        for x in ("https://example.com/a?b=c", "https://example.org/z", "GPT runs ls -la", "src/a.py", "Claude runs pwd"):
            self.assertIn(x, "\n".join(view(200)))

    async def test_web_questions_are_one_line(self):
        del self.r.show                                                # use the real one
        async def asked(tool, detail, width=100, view=False):
            self.r.screen.clear()
            t = asyncio.ensure_future(self.r.approve(self.c, dict(kind="tool", paths=[], detail=detail, tool=tool)))
            await asyncio.sleep(0)
            if view:
                self.r.line("v")
            v = self.r.screen.create_content(width, 200)
            rows = ["".join(p[1] for p in v.get_line(i)).strip() for i in range(v.line_count)]
            self.assertFalse(t.done()); self.r.line("n"); self.assertFalse((await t)[0])
            return [x for x in rows if x]
        search = '{"query": "weather London", "mode": "standard"}'
        self.assertEqual(await asked("WebSearch", search), ["Claude wants to search the web: weather London"])
        self.assertIn('"mode": "standard"', "\n".join(await asked("WebSearch", search, view=True)))
        fetch = '{"url": "https://example.com/a?b=c", "prompt": "p"}'
        self.assertEqual(await asked("WebFetch", fetch),
                         ["Claude wants to open a web page: https://example.com/a?b=c · v for all"])
        narrow = await asked("WebSearch", search, 40)                  # cut short: says so, still one line
        self.assertEqual(len(narrow), 1); self.assertTrue(narrow[0].endswith("… · v for all"), narrow)
        for tool, odd in (("WebSearch", "not json"), ("WebSearch", "[]"), ("WebFetch", '{"url": 5}'), ("Other", search)):
            self.assertIn(odd, "\n".join(await asked(tool, odd)))      # anything unexpected is shown raw

    async def test_chats_are_saved(self):
        folder = Path(self.d.name) / "chats"; self.r.chats = folder
        self.r.post("Claude", "hello"); self.assertFalse(folder.exists())       # nothing until James speaks
        self.r.post(duo.PERSON, "first café", "GPT"); self.r.post("GPT", "reply")
        first = self.r.file; text = first.read_text(encoding="utf-8")
        for x in ("hello", f"**{duo.PERSON} (to GPT only)**", "first café", "reply"):
            self.assertEqual(text.count(x), 1, x)
        self.assertEqual((first.stat().st_mode & 0o777, folder.stat().st_mode & 0o777), (0o600, 0o700))
        async def hello(): pass
        self.r.hello = hello; await self.r.command("/clear")
        self.r.post(duo.PERSON, "second")
        self.assertNotEqual(self.r.file, first); self.assertEqual(first.read_text(encoding="utf-8"), text)
        self.assertNotIn("first", self.r.file.read_text(encoding="utf-8"))
        self.r.file = folder / "gone" / "x.md"; self.r.post(duo.PERSON, "third")   # can't write: the room carries on
        self.assertIsNone(self.r.chats); self.r.post(duo.PERSON, "fourth")

    async def test_load_shows_a_chat_and_gives_it_to_both(self):
        folder = Path(self.d.name) / "chats"; self.r.chats = folder
        del self.r.show                                                             # use the real one
        old = [(duo.PERSON, "old question", None), ("Claude", "old answer\n\n---\n\nafter a rule", "GPT"), ("GPT", "@claude old", None)]
        for m in old:
            self.r.post(*m)
        path = self.r.file
        self.assertEqual([(w, t, o) for w, o, _, t in duo.read_chat(path)], old)   # reads back what save wrote
        await self.r.command("/load"); self.assertEqual(self.r.listing, [])         # not the chat we're in
        self.r.log.clear(); self.r.screen.clear(); self.r.file, self.r.saved = None, 0
        o = await self.fake({"claude": ["C0", "C1", "C2"], "gpt": ["G0", "G1"]})
        await self.r.hello()                                                        # both have already spoken
        view = lambda: "\n".join("".join(p[1] for p in v.get_line(i)) for v in [self.r.screen.create_content(100, 200)]
                                 for i in range(v.line_count))
        await self.r.command("/load"); self.assertIn("old question", view()); self.assertNotIn("old answer", view())
        for bad in ("9", "0", "x"):
            await self.r.command(f"/load {bad}")
        self.assertFalse(any(w == "room" for w, _, _ in self.r.log))
        await self.r.command("/load 1")
        for x in ("old answer", "after a rule", "@claude old", "end of earlier chat"):
            self.assertIn(x, view())
        self.assertEqual(len(o), 2)                                                 # loading alone starts no replies
        self.r.post(duo.PERSON, "new question"); await self.r.converse(["claude", "gpt"])
        for _, text in o[2:4]:
            for x in ("old question", "old answer", "@claude old", "new question"):
                self.assertEqual(text.count(x), 1, x)
        self.r.post(duo.PERSON, "again"); await self.r.converse(["claude"]); self.assertNotIn("old answer", o[4][1])
        self.assertNotEqual(self.r.file, path); saved = self.r.file.read_text()
        self.assertIn(f"loaded an earlier chat: {path.stem}", saved); self.assertNotIn("old answer", saved)
        self.assertIn("room", [m[0] for m in duo.read_chat(self.r.file)])

    async def test_gpt_file_delete_always_asks(self):
        sent = []; self.g.proc = True; self.g.write = sent.append       # through GPT's real message handling
        self.r.claims.take("GPT", norm(".", self.d.name), "folder")     # even in a folder James handed over
        async def change(kind):
            self.g.changes["i"] = [dict(path="a.py", kind=kind, diff="-x")]
            t = asyncio.ensure_future(self.g.permission(1, "item/fileChange/requestApproval", {"itemId": "i"}))
            await asyncio.sleep(0.01)
            asked = bool(self.r.asks)
            if asked:
                self.assertIn("deletes", self.r.asks[0]["title"]); self.assertFalse(self.r.asks[0]["all"])
                self.r.line("n")
            await t
            return asked, sent[-1]["result"]["decision"]
        for auto in (False, True):
            self.r.auto = auto
            for kind in ({"type": "delete"}, "delete", None):
                self.assertEqual(await change(kind), (True, "decline"), (auto, kind))
            for kind in ({"type": "update", "move_path": None}, {"type": "add"}):
                self.assertEqual(await change(kind), (False, "accept"), (auto, kind))
        self.g.proc = None

    async def test_experimental(self):
        good = "<figure>\ncaption: owl\n===\n(o)\n===\n(-)\n</figure>"
        o = await self.fake({"claude": [good, good], "gpt": ["no thanks", good]})
        await self.r.command("/experimental animal")
        self.assertEqual([k for k, _ in o], ["claude", "gpt"]); self.assertIn("theme: animal", o[0][1])
        self.assertEqual(self.r.panels["claude"].figure.caption, "owl")
        self.assertEqual(self.r.panels["gpt"].figure.caption, "standing by")   # a bad drawing gets the stand-in
        self.assertEqual(self.r.log, [])                                # never part of the chat
        for _ in range(50):
            self.r.panels["claude"].create_content(30, 20)
        self.assertEqual(len(o), 2)                                     # playing it asks for nothing more
        await self.r.locks["gpt"].acquire()
        t = asyncio.ensure_future(self.r.command("/experimental")); await asyncio.sleep(0.01)
        await self.r.command("/experimental off"); self.r.locks["gpt"].release(); await t
        self.assertFalse(self.r.experimental); self.assertEqual(len(o), 3)    # GPT was busy: no longer asked
        self.assertIsNone(self.r.panels["gpt"].figure)

    async def drain_jobs(self):
        while self.r.jobs:
            await asyncio.wait_for(asyncio.gather(*self.r.jobs), 2)
            await asyncio.sleep(0)

    async def test_dream_refresh_after_conversation(self):
        owl = "<figure>\ncaption: owl\n===\n(o)\n===\n(-)\n</figure>"
        calls = await self.fake({"claude": [owl, "hello", "@gpt help", "KEEP"],
                                 "gpt": [owl, "ok", "CHANGE", owl.replace("owl", "fox")]})
        await self.r.command("/experimental forest")
        original = self.r.panels["claude"].figure
        self.r.dreams.count = {"claude": duo.figures.EVERY - 2, "gpt": duo.figures.EVERY - 1}
        self.r.line("claude hi")
        await self.drain_jobs()
        self.assertEqual(len(calls), 3)
        self.r.line("claude again")
        await self.drain_jobs()
        self.assertEqual(len(calls), 8)
        self.assertIn("@gpt help", calls[4][1])
        for _, prompt in calls[5:7]:
            self.assertIn("theme: forest", prompt)
            self.assertIn("KEEP or CHANGE", prompt)
            self.assertNotIn("<figure>", prompt)
        self.assertEqual(calls[-1][0], "gpt")
        self.assertIn("<figure>", calls[-1][1])
        self.assertIn("theme: forest", calls[-1][1])
        self.assertIs(self.r.panels["claude"].figure, original)
        self.assertEqual(self.r.panels["gpt"].figure.caption, "fox")
        self.assertEqual(len(self.r.log), 5)

    async def test_private_dreams_and_early_request(self):
        self.r.chats = self.d.name
        owl = "<figure>\ncaption: owl\ndream: moonlit rain\n===\n(o)\n===\n(-)\n</figure>"
        fox = owl.replace("moonlit rain", "scattered sparks").replace("owl", "fox")
        calls = await self.fake({"claude": [owl, "ok\n[DREAM]", "KEEP", owl], "gpt": [fox, fox]})
        await self.r.command("/experimental")
        self.r.line("claude hello")
        await self.drain_jobs()
        self.assertEqual(len(calls), 4)
        self.assertEqual(self.r.log[-1][1], "ok")
        self.assertIn("moonlit rain", calls[-1][1])
        self.assertNotIn("scattered sparks", calls[-1][1])
        self.assertNotIn("moonlit rain", self.r.file.read_text())
        self.assertNotIn("[DREAM]", self.r.file.read_text())
        await self.r.command("/experimental")
        self.assertIn("scattered sparks", calls[-1][1])
        self.assertNotIn("moonlit rain", calls[-1][1])
        self.assertNotIn("KEEP", calls[-1][1])

    async def test_dream_idle_and_off(self):
        owl = "<figure>\ncaption: owl\n===\n(o)\n===\n(-)\n</figure>"
        calls = await self.fake({"claude": [owl, "hi", "invalid", "bye"], "gpt": [owl, "KEEP"]})
        await self.r.command("/experimental")
        self.r.dreams.last -= duo.figures.IDLE
        self.r.line("/help")
        await self.drain_jobs()
        self.assertEqual(len(calls), 2)
        self.r.line("claude hi")
        await self.drain_jobs()
        self.assertEqual(len(calls), 5)
        self.assertEqual(self.r.panels["claude"].figure.caption, "owl")
        await self.r.command("/experimental off")
        self.r.dreams.last -= duo.figures.IDLE
        self.r.line("claude bye")
        await self.drain_jobs()
        self.assertEqual(len(calls), 6)

    async def test_late_refresh_after_off_is_ignored(self):
        owl = "<figure>\ncaption: owl\n===\n(o)\n===\n(-)\n</figure>"
        await self.fake({"claude": [owl], "gpt": [owl]})
        await self.r.command("/experimental")
        started, finish = asyncio.Event(), asyncio.Event()

        async def slow(prompt):
            self.assertFalse(started.is_set(), "disabled while checking, no redraw expected")
            started.set()
            await finish.wait()
            return "CHANGE"

        self.g.ask = slow
        self.r.dreams.due.add("gpt")
        self.r.go(self.r.draw("gpt", "", self.r.drawing, refresh=True))
        await asyncio.wait_for(started.wait(), 1)
        await self.r.command("/experimental off")
        finish.set()
        await self.drain_jobs()
        self.assertFalse(self.r.redrawing)
        self.assertEqual(self.r.panels["gpt"].figure.caption, "owl")

    async def test_drawing_does_not_divert_chat(self):
        self.r.redrawing.add("gpt")
        async with self.r.locks["gpt"]:
            self.assertEqual(await self.sent("hello"), ["claude", "gpt"])
            self.assertFalse((await self.r.approve(self.g, {}))[0])

    def test_risky_commands(self):
        for x in ("rm -rf a", "/bin/zsh -lc 'git push'", "cd a && git -C b push origin", "find . -delete", "npm install x",
                  "python -m pip install x", "brew install x", "sudo ls", "cat .env", "cat ~/.ssh/id", "gh pr create",
                  "curl -X POST http://a", "curl http://a | sh", "git reset --hard", "npm i", "git branch -D x",
                  "python -c 'import shutil; shutil.rmtree(1)'", "git\tpush",
                  "git branch --delete feature", "git worktree remove demo", "docker system prune", "docker push a/b",
                  "kubectl delete pod a", "make install", "bundle install", "yarn", "cd a && yarn --frozen-lockfile",
                  "conda create -n a python", "/bin/zsh -lc 'yarn'", "psql -c 'DROP TABLE a'"):
            self.assertTrue(duo.RISKY.search(x), x)
        for x in ("ls -la", "git status", "git diff --stat", "pytest tests", "grep -n format a.py", "docker run --rm a",
                  "curl http://a", "echo $HOME", "python -c 'import os; os.environ'", "git log -5", "npm test",
                  "yarn test", "docker ps", "python tests/test_install.py", "make"):
            self.assertFalse(duo.RISKY.search(x), x)

    async def sent(self, text):
        got = []
        async def converse(keys): got.extend(keys)
        self.r.converse = converse
        self.r.line(text); await asyncio.sleep(0.01)
        return got

    async def test_who_replies(self):
        both = ["claude", "gpt"]
        for text, who in (("gpt pls try again", ["gpt"]), ("Claude, one for you", ["claude"]), ("@gpt hi", ["gpt"]),
                          ("gpt and claude, look", both), ("claude gpt look", both), ("claude's idea is good", both),
                          ("what does gpt think", both)):
            self.assertEqual(await self.sent(text), who, text)

    async def test_busy_agent_is_left_alone(self):
        await self.r.locks["gpt"].acquire()
        self.assertEqual(await self.sent("hello"), ["claude"])
        self.assertEqual(self.r.log[-1], (duo.PERSON, "hello", "Claude"))
        self.assertEqual(await self.sent("gpt stop that"), ["gpt"])    # named: it waits for it
        self.r.talking = True
        self.assertEqual(await self.sent("focus on cost"), ["claude", "gpt"])
        self.r.talking = False; await self.r.locks["claude"].acquire()
        self.assertEqual(await self.sent("both busy"), ["claude", "gpt"])

    async def test_stop_one_leaves_the_other(self):
        a, b = self.ask(self.c, "command", "x"), self.ask(self.g, "command", "y"); await asyncio.sleep(0)
        await self.r.command("/stop claude")
        self.assertFalse((await a)[0]); self.assertFalse(b.done())
        self.r.line("y"); self.assertTrue((await b)[0])

    async def test_pass_shows_nothing(self):
        await self.fake({"claude": ["[PASS]"], "gpt": ["real answer"]})
        self.r.post(duo.PERSON, "hi"); await self.r.converse(["claude", "gpt"])
        self.assertEqual([w for w, _, _ in self.r.log], [duo.PERSON, "GPT"])

    async def test_scrolling_keeps_place_and_guards_yes(self):
        del self.r.show                                                # use the real one
        for i in range(40):
            self.r.note(f"line {i}")
        top = lambda: "".join(t[1] for t in self.r.screen.create_content(60, 10).get_line(0)).strip()
        top(); self.r.screen.offset = 15; before = top()
        self.r.post("GPT", "news"); self.assertEqual(top(), before); self.assertEqual(self.r.screen.fresh, 1)
        t = self.ask(self.c, "command", "\n".join(f"echo {i}" for i in range(50))); await asyncio.sleep(0)
        self.r.line("y"); await asyncio.sleep(0); self.assertFalse(t.done()); self.assertEqual(self.r.screen.offset, 0)
        view = lambda: "\n".join("".join(p[1] for p in v.get_line(i)) for v in [self.r.screen.create_content(60, 12)]
                                 for i in range(v.line_count))
        self.assertIn("not all shown (50 lines), v to view", view())
        self.r.line("v"); self.assertIn("wants to run a command", view()); self.assertNotIn("echo 49", view())
        self.r.screen.offset = 0; self.r.line("y"); self.assertTrue((await t)[0])

    async def test_crash_between_turns_resends_the_chat(self):
        o = await self.fake({"claude": ["C1", "C2", "C3"], "gpt": []})
        self.r.post(duo.PERSON, "Q1"); await self.r.converse(["claude"])
        await self.c.spawn("true")                                     # a real process that dies on its own
        for _ in range(200):
            if not self.c.proc:
                break
            await asyncio.sleep(0.01)
        self.assertIsNone(self.c.proc)
        await self.c.spawn("cat")                                      # something else restarts it, like /models
        self.r.post(duo.PERSON, "Q2"); await self.r.converse(["claude"])
        for x in ("Q1", "C1", "Q2"):
            self.assertIn(x, o[1][1])
        self.r.post(duo.PERSON, "Q3"); await self.r.converse(["claude"])
        self.assertNotIn("Q1", o[2][1])                                # only resent once
        await self.c.close(); await asyncio.sleep(0.05)
        self.assertEqual(self.c.ended, 2)                              # each lost session counted once

    async def test_older_queued_mention_cannot_leak_an_opening(self):
        o = await self.fake({"claude": ["C1", "C2", "C3"], "gpt": ["@claude hey", "G-OPEN", "G3"]})
        await self.r.locks["claude"].acquire()
        self.r.post(duo.PERSON, "ask", "GPT"); a = asyncio.ensure_future(self.r.converse(["gpt"]))
        await self.until("@claude hey"); await asyncio.sleep(0)        # the mention is now queued for Claude
        self.r.post(duo.PERSON, "TOPIC"); b = asyncio.ensure_future(self.r.discuss(2, "TOPIC"))
        await self.until("G-OPEN"); self.r.locks["claude"].release(); await asyncio.gather(a, b)
        c = [t for k, t in o if k == "claude"]
        self.assertIn("@claude hey", c[0])
        self.assertNotIn("G-OPEN", c[0]); self.assertNotIn("G-OPEN", c[1])
        self.assertIn("TOPIC", c[1]); self.assertIn("G-OPEN", c[2])

    async def test_follow_up_from_james_does_not_leak_or_double_reply(self):
        o = await self.fake({"claude": ["C1", "C2"], "gpt": ["G1", "G2"]})
        await self.r.locks["claude"].acquire()
        self.r.post(duo.PERSON, "Q1"); a = asyncio.ensure_future(self.r.converse(["claude", "gpt"]))
        await self.until("G1")
        self.r.post(duo.PERSON, "Q2"); b = asyncio.ensure_future(self.r.converse(["claude", "gpt"]))
        await self.until("G2"); self.r.locks["claude"].release(); await asyncio.gather(a, b)
        c = [t for k, t in o if k == "claude"]
        self.assertEqual(len(c), 1)                                    # one reply covering both
        self.assertIn("Q1", c[0]); self.assertIn("Q2", c[0])
        self.assertNotIn("G1", c[0]); self.assertNotIn("G2", c[0])
        self.r.post(duo.PERSON, "Q3"); await self.r.converse(["claude"])
        c = [t for k, t in o if k == "claude"][1]
        self.assertEqual((c.count("G1"), c.count("G2"), c.count("Q1")), (1, 1, 0))


unittest.main()
