"""The dream renderer: habits, dissolves, tones, specks and afterimages. All local; nothing here asks a model."""
import random, sys, unittest
from pathlib import Path
from types import SimpleNamespace as NS
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import figures as F


def make(*stills, head=""):
    return F.parse(f"<figure>\n{head}\n" + "".join(f"===\n{s}\n" for s in stills) + "</figure>")


def panel(figure, busy=False, colour="#ff875f", seed=1):
    clock = [0.0]
    p = F.Panel(NS(busy=busy, name="Claude"), colour, "#8fae9a", None, now=lambda: clock[0], rng=random.Random(seed))
    p.show(figure)
    return p, clock


def run(p, clock, seconds, size=(26, 12), step=0.2):
    out = []
    for _ in range(int(seconds / step)):
        clock[0] += step
        out.append(p.rows(*size))
    return out


class Habits(unittest.TestCase):
    def test_parsed(self):
        f = make(*"abcdefgh", head="order: 1 2\noften: 3 4 3 | 5 6 ; 9 9\nrare: 7 8 7 | 1")
        self.assertEqual((f.order, f.often, f.rare), ([0, 1], [[2, 3, 2], [4, 5]], [[6, 7, 6]]))  # 9 doesn't exist
        f = make("a", "b")
        self.assertEqual((f.order, f.often, f.rare), ([0, 1], [], []))

    def test_every_habit_gets_played_and_only_real_stills(self):
        f = make(*"abcdefgh", head="move: still\nspeed: fast\norder: 1 2\noften: 3 4\nrare: 5 6")
        p, clock = panel(f)
        seen = set()
        for _ in range(4000):
            clock[0] += 0.2
            p.rows(26, 12)
            seen.add(p.frame)
        self.assertEqual(seen, {0, 1, 2, 3, 4, 5})                        # 7 and 8 are in no habit

    def test_a_long_gap_does_not_hang(self):
        p, clock = panel(make("a", "b", head="speed: fast"))
        clock[0] += 10 ** 6
        self.assertEqual(len(p.rows(26, 12)), 12)


class Dream(unittest.TestCase):
    def test_first_drawing_forms_then_holds(self):
        p, clock = panel(make("####\n####", "####\n####", head="move: still"))
        frames = run(p, clock, 4)
        cells = ["".join(r).count("#") for r in frames]
        self.assertLess(cells[0], 8)                                     # still forming
        self.assertEqual(cells[-1], 8)                                   # whole once formed
        self.assertTrue(all(a <= b for a, b in zip(cells, cells[1:])))    # never falls apart while forming

    def test_still_changes_dissolve_as_a_scatter(self):
        a, b = "\n".join(["A" * 20] * 8), "\n".join(["B" * 20] * 8)
        p, clock = panel(make(a, b, head="move: still\nspeed: slow"))
        mixed = [r for r in run(p, clock, 60, size=(26, 12), step=0.1) if "A" in "".join(r) and "B" in "".join(r)]
        self.assertTrue(mixed)                                           # some moments show both, cell by cell

    def test_new_drawing_forms_out_of_the_old(self):
        p, clock = panel(make("\n".join(["A" * 20] * 8), "\n".join(["A" * 20] * 8), head="move: still"))
        run(p, clock, 4)
        p.show(make("\n".join(["B" * 20] * 8), "\n".join(["B" * 20] * 8), head="move: still"))
        both = [r for r in run(p, clock, 1) if "A" in "".join(r) and "B" in "".join(r)]
        self.assertTrue(both)
        self.assertNotIn("A", "".join(run(p, clock, 3)[-1]))

    def test_specks_only_in_empty_cells_and_more_when_busy(self):
        counts = []
        for busy in (False, True):
            p, clock = panel(make("@@", "@@", head="move: still"), busy=busy)
            rows = run(p, clock, 120)
            counts.append(sum(sum(c in F.SPECKS for c in "".join(r)) for r in rows))
            self.assertTrue(all("".join(r).count("@") == 2 for r in rows[30:]))   # never drawn over the figure
        self.assertGreater(counts[1], counts[0])

    def test_afterimage_is_faint_and_fades(self):
        p, clock = panel(make("XX\nXX", "XX\nXX", head="move: wander\nspeed: slow"))
        run(p, clock, 4)
        saw = False
        for _ in range(400):
            clock[0] += 0.2
            rows = p.rows(26, 12)
            faint = [p.tones[i][j] for i, r in enumerate(rows) for j, c in enumerate(r) if c == "X" and p.tones[i][j] < 0.5]
            saw = saw or bool(faint)
        self.assertTrue(saw)

    def test_shading_and_glow_give_tones(self):
        p, clock = panel(make("█▓▒░⣿o", "█▓▒░⣿o", head="move: still"))
        run(p, clock, 4)
        c = p.create_content(28, 14)
        colours = {s for i in range(c.line_count) for s, t in c.get_line(i) if s.startswith("fg:#") and t.strip()}
        self.assertGreaterEqual(len(colours), 3)
        self.assertEqual(F.blend("#000000", "#ffffff", 0.5), "#808080")
        self.assertTrue(all(0.6 < p.glow() < 1.05 for p.t in [x / 10 for x in range(200)]))

    def test_plain_style_still_works(self):
        p, clock = panel(make("ab", "cd"), colour="")
        run(p, clock, 3)
        c = p.create_content(28, 14)
        lines = ["".join(t for _, t in c.get_line(i)) for i in range(c.line_count)]
        self.assertEqual({len(x) for x in lines}, {28})


class Memory(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.d = tempfile.TemporaryDirectory(); self.addCleanup(self.d.cleanup)

    def test_each_agent_keeps_only_its_own(self):
        from datetime import datetime, timedelta, timezone
        t0 = datetime(2026, 12, 1, tzinfo=timezone.utc)
        a = make("a", "b", head="caption: fox\ndream: fireflies that would not stay caught")
        F.remember(self.d.name, "Claude", a, now=t0)
        F.remember(self.d.name, "GPT", make("a", "b", head="caption: owl"), now=t0)
        self.assertEqual([e["dream"] for e in F.recall(self.d.name, "Claude")], ["fireflies that would not stay caught"])
        self.assertEqual([e["caption"] for e in F.recall(self.d.name, "GPT")], ["owl"])
        past = F.recall(self.d.name, "Claude")
        step1 = F.check(past, "James asked for this theme: forest.", now=t0 + timedelta(days=3))
        self.assertIn("theme: forest", step1)
        self.assertIn("3 days ago", step1); self.assertIn("fireflies", step1); self.assertNotIn("owl", step1)
        self.assertIn("KEEP or CHANGE", step1); self.assertNotIn("<figure>", step1)   # no drawing instructions yet
        self.assertLess(len(step1), 1000)
        step2 = F.redraw("Draw yourself.", "James")
        self.assertIn("<figure>", step2); self.assertNotIn("{", step2); self.assertNotIn("KEEP", step2)
        first = F.prompt("Draw yourself.", "James", past)
        self.assertIn("fireflies", first); self.assertNotIn("KEEP", first)  # /experimental never offers KEEP
        self.assertNotIn("earlier dreams", F.prompt("Draw yourself.", "James"))

    def test_only_a_clear_change_changes(self):
        for r in ("CHANGE", "change.", " Change\n", "CHANGE — the fox is back"):
            self.assertTrue(F.changes(r), r)
        for r in ("KEEP", "keep", "", None, "I might change", "no change", "UNCHANGED"):
            self.assertFalse(F.changes(r), r)

    def test_memory_is_bounded_and_survives_damage(self):
        for n in range(40):
            F.remember(self.d.name, "Claude", make("a", "b", head=f"caption: c{n}\ndream: d{n}"))
        self.assertEqual(len(F.recall(self.d.name, "Claude")), F.KEPT)
        self.assertEqual(F.memories(F.recall(self.d.name, "Claude")).count("\n- "), F.MEMORY)
        F.diary(self.d.name, "Claude").write_text("{not json")
        self.assertEqual(F.recall(self.d.name, "Claude"), [])
        self.assertIn("no earlier dreams", F.check([]))
        self.assertTrue(F.keeps("KEEP")) ; self.assertFalse(F.keeps(F.STAND_IN))

    def test_private_files_and_never_in_a_repo(self):
        import os, stat
        F.remember(self.d.name, "Claude", make("a", "b", head="dream: x"))
        path = F.diary(self.d.name, "Claude")
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(path.parent).st_mode), 0o700)
        repo = Path(self.d.name) / "project"; (repo / ".git").mkdir(parents=True)
        F.remember(repo / "chats", "Claude", make("a", "b", head="dream: x"))
        self.assertFalse((repo / "chats").exists())                        # inside a git work tree: nothing written
        here = Path(F.__file__).resolve().parent
        self.assertTrue(F.in_repo(here / "duo-chats" / "dreams" / "claude.json"))
        self.assertFalse(F.in_repo(Path(self.d.name) / "dreams" / "claude.json"))

    def test_dream_line_is_cleaned(self):
        f = make("a", "b", head="dream: \x1b[2J" + "x" * 500)
        self.assertNotIn("\x1b", f.dream); self.assertLessEqual(len(f.dream), F.DREAM_NOTE)


class When(unittest.TestCase):
    def test_own_schedules_idle_and_asking(self):
        clock = [0.0]; s = F.Schedule(["claude", "gpt"], now=lambda: clock[0])
        for _ in range(F.EVERY - 1):
            s.replied("claude", "hi"); s.replied("gpt", "[PASS]")
        self.assertFalse(s.take("claude"))
        s.replied("claude", "hi")
        self.assertTrue(s.take("claude")); self.assertFalse(s.take("claude")); self.assertFalse(s.take("gpt"))
        self.assertEqual(s.replied("gpt", "done\n[DREAM]"), "done")       # hidden from the chat
        self.assertTrue(s.take("gpt"))
        s.replied("gpt", "again\n[DREAM]")
        self.assertFalse(s.take("gpt"))                                    # too soon after the last one
        clock[0] += F.IDLE - 1; s.person(); self.assertFalse(s.due)
        clock[0] += F.IDLE; s.person(); self.assertEqual(s.due, {"claude", "gpt"})

    def test_tag_only_on_its_own_line(self):
        self.assertEqual(F.wants("see [DREAM] here"), ("see [DREAM] here", False))
        self.assertEqual(F.wants("ok\n[DREAM]\n[DONE]"), ("ok\n[DONE]", True))


if __name__ == "__main__":
    unittest.main()
