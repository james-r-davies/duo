import asyncio, os, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import duo
from claims import Claims, grantable, norm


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
        self.room.post("James", "A longer message that should wrap at narrow widths")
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
            width = 100
            app = self.room.application()
            app.output.get_size = lambda: Size(rows=24, columns=width)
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
            finally:
                pipe.send_text("\x03/quit\r")
                await asyncio.wait_for(job, 2)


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
        self.r.post("James", "hi", "Claude"); await self.r.converse(["claude"])
        self.assertEqual([k for k, _ in o], ["claude", "gpt", "claude"])
        self.assertIn("to Claude only", o[1][1])

    async def test_discussion_length_and_early_end(self):
        o = await self.fake({"claude": ["x"] * 9, "gpt": ["y"] * 9})
        self.r.post("James", "t"); await self.r.discuss(3, "t"); self.assertEqual(len(o), 6)
        o = await self.fake({"claude": ["x\n[DONE]"] * 9, "gpt": ["y [DONE]"] * 9})
        self.r.post("James", "t"); await self.r.discuss(6, "t"); self.assertEqual(len(o), 4)
        self.assertNotIn("[DONE]", self.r.log[-1][1])

    async def test_talk_opens_blind_then_shares(self):
        o = await self.fake({"claude": ["CLAUDE1", "CLAUDE2"], "gpt": ["GPT1", "GPT2"]})
        self.r.post("James", "topic"); await self.r.discuss(2, "topic")
        self.assertEqual([k for k, _ in o], ["claude", "gpt", "claude", "gpt"])
        self.assertNotIn("CLAUDE1", o[1][1])
        self.assertIn("GPT1", o[2][1])
        self.assertIn("CLAUDE1", o[3][1]); self.assertIn("CLAUDE2", o[3][1])

    async def test_busy_agent_still_answers_blind(self):
        o = await self.fake({"claude": ["C1", "C2"], "gpt": ["G1", "G2"]})
        await self.r.locks["claude"].acquire()                         # Claude is still busy
        self.r.post("James", "question"); t = asyncio.ensure_future(self.r.converse(["claude", "gpt"]))
        while len(self.r.log) < 2:
            await asyncio.sleep(0)
        self.assertEqual(self.r.log[-1][1], "G1")                      # GPT has already answered
        self.r.locks["claude"].release(); await t
        self.assertIn("question", o[1][1]); self.assertNotIn("G1", o[1][1])
        self.r.post("James", "next"); await self.r.converse(["claude"])
        self.assertIn("G1", o[2][1])                                   # held back, not lost

    async def until(self, text):
        for _ in range(200):
            if any(t == text for _, t, _ in self.r.log):
                return
            await asyncio.sleep(0)
        self.fail(f"{text} never arrived")

    async def test_crash_between_turns_resends_the_chat(self):
        o = await self.fake({"claude": ["C1", "C2", "C3"], "gpt": []})
        self.r.post("James", "Q1"); await self.r.converse(["claude"])
        await self.c.spawn("true")                                     # a real process that dies on its own
        for _ in range(200):
            if not self.c.proc:
                break
            await asyncio.sleep(0.01)
        self.assertIsNone(self.c.proc)
        await self.c.spawn("cat")                                      # something else restarts it, like /models
        self.r.post("James", "Q2"); await self.r.converse(["claude"])
        for x in ("Q1", "C1", "Q2"):
            self.assertIn(x, o[1][1])
        self.r.post("James", "Q3"); await self.r.converse(["claude"])
        self.assertNotIn("Q1", o[2][1])                                # only resent once
        await self.c.close(); await asyncio.sleep(0.05)
        self.assertEqual(self.c.ended, 2)                              # each lost session counted once

    async def test_older_queued_mention_cannot_leak_an_opening(self):
        o = await self.fake({"claude": ["C1", "C2", "C3"], "gpt": ["@claude hey", "G-OPEN", "G3"]})
        await self.r.locks["claude"].acquire()
        self.r.post("James", "ask", "GPT"); a = asyncio.ensure_future(self.r.converse(["gpt"]))
        await self.until("@claude hey"); await asyncio.sleep(0)        # the mention is now queued for Claude
        self.r.post("James", "TOPIC"); b = asyncio.ensure_future(self.r.discuss(2, "TOPIC"))
        await self.until("G-OPEN"); self.r.locks["claude"].release(); await asyncio.gather(a, b)
        c = [t for k, t in o if k == "claude"]
        self.assertIn("@claude hey", c[0])
        self.assertNotIn("G-OPEN", c[0]); self.assertNotIn("G-OPEN", c[1])
        self.assertIn("TOPIC", c[1]); self.assertIn("G-OPEN", c[2])

    async def test_follow_up_from_james_does_not_leak_or_double_reply(self):
        o = await self.fake({"claude": ["C1", "C2"], "gpt": ["G1", "G2"]})
        await self.r.locks["claude"].acquire()
        self.r.post("James", "Q1"); a = asyncio.ensure_future(self.r.converse(["claude", "gpt"]))
        await self.until("G1")
        self.r.post("James", "Q2"); b = asyncio.ensure_future(self.r.converse(["claude", "gpt"]))
        await self.until("G2"); self.r.locks["claude"].release(); await asyncio.gather(a, b)
        c = [t for k, t in o if k == "claude"]
        self.assertEqual(len(c), 1)                                    # one reply covering both
        self.assertIn("Q1", c[0]); self.assertIn("Q2", c[0])
        self.assertNotIn("G1", c[0]); self.assertNotIn("G2", c[0])
        self.r.post("James", "Q3"); await self.r.converse(["claude"])
        c = [t for k, t in o if k == "claude"][1]
        self.assertEqual((c.count("G1"), c.count("G2"), c.count("Q1")), (1, 1, 0))


unittest.main()
