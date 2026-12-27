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
        self.r.post("James", "t"); await self.r.discuss(6, "t"); self.assertEqual(len(o), 2)
        self.assertNotIn("[DONE]", self.r.log[-1][1])


unittest.main()
