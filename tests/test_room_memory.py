import asyncio
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import duo
import room_memory as m


LOG = [("James", "inspect the outcome", None), ("GPT", "details " * 100, None),
       ("Claude", "other answer " * 75, None), ("room", "old transcript", None),
       ("James", "only for Claude", "Claude")]


class Notes(unittest.TestCase):
    def test_prompt_and_length_boundary(self):
        for key in m.AGENTS:
            text = m.prompt(key, [], [])
            self.assertIn("under 180 characters", text)
            self.assertIn("220 characters", text)
            data = dict(owner=key, turn=0, notes=[])
            accepted = m.advance(data, {"note":"x"*220, "source":0}, LOG)
            self.assertEqual(len(accepted["notes"]), 1)
            with self.assertRaises(ValueError):
                m.advance(data, {"note":"x"*221, "source":0}, LOG)

    def test_keychain_byte_limit_before_write(self):
        def full(char):
            return dict(owner="claude", turn=30, undo={str(i):29 for i in range(10)},
                        notes=[dict(text=char*220, added=i, seen=29) for i in range(10)])
        with patch.object(m.sys, "platform", "darwin"), patch.object(m.subprocess, "run") as run, \
                patch.object(m, "read") as read:
            with self.assertRaisesRegex(m.Unavailable, "No write attempted"):
                m.write("claude", full("’"))
            run.assert_not_called()
            read.assert_not_called()
            run.return_value.returncode = 0
            run.return_value.stderr = b""
            read.return_value = full("x")
            m.write("claude", full("x"))
            self.assertLessEqual(len(run.call_args.kwargs["input"]), 4000)
            read.assert_called_once_with("claude")

    def test_context_boundary(self):
        rows = m.evidence(LOG, "James", "gpt")
        self.assertEqual(rows, [("user", LOG[0][1]), ("GPT", LOG[1][1])])
        self.assertNotIn(LOG[1][1], m.prompt("claude", [], m.evidence(LOG,"James","claude")))

    def test_capacity_cooldown_and_forgetting(self):
        data = dict(owner="gpt", turn=0, notes=[])
        for i in range(20):
            data = m.advance(data, {"note":str(i),"source":0}, LOG)
        self.assertEqual([n["text"] for n in data["notes"]], ["9","12","15","18"])
        data = m.advance(data, {"revisit":0,"source":1}, LOG)
        for _ in range(m.LIFETIME-1):
            data = m.advance(data, {}, LOG)
        self.assertEqual(len(data["notes"]), 1)
        data = m.advance(data, {}, LOG)
        self.assertEqual(data["notes"], [])
        self.assertEqual(data["undo"], {})

    def test_invalid(self):
        for proposal in [{"note":"a\nb","source":0}, {"note":"x","source":9},
                         {"revisit":-1,"source":0}, {"owner":"claude"}, {"skill":"x"}, []]:
            with self.assertRaises(ValueError):
                m.advance(dict(turn=0,notes=[],owner="gpt"), proposal, LOG)
        with self.assertRaises(m.Unavailable):
            m.write("gpt", {"owner":"claude"})


class Shared(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.t = m.Trial("James", folder.name)
        self.folder = Path(folder.name) / "memory"
        self.proposal = {"book":"team", "note":"A shared lesson", "source":0}
        self.yes = {"accept":0}
        self.assertFalse(self.t.shared_enabled())
        await self.t.command("observe shared")

    async def review(self, *answers):
        with patch.object(m, "reflect", AsyncMock(side_effect=answers)) as calls:
            await self.t.collaborate(m.shared_rows(LOG, "James"))
            return calls

    async def test_seed_baseline_and_legacy_empty_undo(self):
        self.folder.mkdir()
        for key in m.SHARED:
            notes = [dict(text=str(i), added=i, seen=0) for i in (-1,0)]
            book = dict(owner=key, turn=0, notes=notes)
            if key == "user":
                book["undo"] = {}
            m.shared_write(self.folder,key,book)
            self.assertEqual(await self.t.command("undo "+key), "Nothing to undo.")
        await self.review({}, {})
        await self.review({}, {})
        for key in m.SHARED:
            self.assertEqual(await self.t.command("undo "+key), "Nothing to undo.")
            self.assertEqual(m.shared_read(self.folder,key)["notes"], notes)
        await self.review(self.proposal, {}, self.yes, self.yes)
        self.assertEqual(len(m.shared_read(self.folder,"team")["notes"]),3)
        await self.t.command("undo team")
        self.assertEqual(m.shared_read(self.folder,"team")["notes"],notes)

    async def test_anonymous_team_notes(self):
        for name in ("GPT", "Claude’s", "James", "ChatGPT", "Codex", "ＧＰＴ"):
            calls = await self.review(dict(self.proposal,note=name+" mistake"), {})
            self.assertEqual(calls.await_count,2)
        self.assertIn("Empty", await self.t.command("team"))

    async def test_optional_discussion(self):
        await self.t.command("observe shared discuss")
        replies = [self.proposal, {}, {"comment":"Focus on impact.", "index":0,
                   "rewrite":"A restart risks interruption."}, {"comment":"Avoid blame."},
                   {"accept":1},{"accept":1}]
        with patch.object(m,"reflect",AsyncMock(side_effect=replies)) as calls:
            summary = await self.t.collaborate(m.shared_rows(LOG,"James"))
            self.assertEqual(calls.await_count,6)
            self.assertIn("Focus on impact.",summary)
            self.assertIn("Avoid blame.",calls.await_args_list[-1].args[1])
        self.assertIn("A restart risks interruption.",await self.t.command("team"))
        await self.t.command("observe shared")
        self.assertFalse(self.t.discussing())

    async def test_joint_choice_and_undo(self):
        calls = await self.review(self.proposal, {}, self.yes, self.yes)
        self.assertEqual([c.args[0] for c in calls.await_args_list], list(m.AGENTS)*2)
        self.assertIn("A shared lesson", await self.t.command("team"))
        self.assertIn("Empty", await self.t.command("user"))
        await self.review({}, {})
        await self.t.command("undo team")
        self.assertIn("Empty", await self.t.command("team"))

    async def test_disagreement_and_failure(self):
        await self.review(self.proposal, dict(self.proposal, book="user"), self.yes, {"accept":1})
        for key in m.SHARED:
            self.assertIn("Empty", await self.t.command(key))
        with self.assertRaises(m.Unavailable):
            await self.review({}, m.Unavailable())
        self.assertEqual(m.shared_read(self.folder,"team")["turn"], 1)

    async def test_scope_and_once(self):
        log = LOG + [("Claude","directed response",None)]
        with patch.object(m, "reflect", AsyncMock(return_value={})) as calls:
            await self.t.once(log, str)
            await self.t.once(log, str)
            self.assertEqual(calls.await_count, 2)
            for call in calls.await_args_list:
                for secret in ("old transcript","only for Claude","directed response"):
                    self.assertNotIn(secret, call.args[1])
        await self.t.command("off")
        self.assertFalse(self.t.shared_enabled())

    async def test_seed_revisit_and_expiry(self):
        self.folder.mkdir()
        notes = [dict(text=str(i), added=i, seen=0) for i in (-1,0)]
        m.shared_write(self.folder,"user",dict(owner="user",turn=0,notes=notes,undo={}))
        await self.review({"book":"user","revisit":0,"source":0}, {}, self.yes, self.yes)
        for _ in range(m.LIFETIME-1):
            await self.review({}, {})
        data = m.shared_read(self.folder,"user")
        self.assertEqual([n["text"] for n in data["notes"]], ["-1"])
        await self.review({}, {})
        self.assertEqual(m.shared_read(self.folder,"user")["notes"], [])

    async def test_turning_off_stops_the_next_round(self):
        comments = [{"comment":"Fine."}, {"comment":"Fine."}]
        for stop_at in (0, 2, 4):
            await self.t.command("observe shared discuss")
            replies, sent = [self.proposal, {}, *comments, self.yes, self.yes], []

            async def reflect(key, text):
                sent.append(key)
                reply = replies[len(sent) - 1]
                if len(sent) == stop_at:
                    await self.t.command("off shared")
                return reply
            if not stop_at:
                await self.t.command("off shared")
            with patch.object(m, "reflect", reflect):
                self.assertIn("off", await self.t.collaborate(m.shared_rows(LOG, "James")))
            self.assertEqual(len(sent), stop_at)
            self.assertIn("Empty", await self.t.command("team"))

    async def test_own_name_and_former_notebook(self):
        self.folder.mkdir()
        old = dict(owner="james", turn=0, notes=[dict(text="Kept", added=0, seen=0)])
        m.shared_write(self.folder, "james", old)
        before = (self.folder / "james.json").read_bytes()
        for word in ("user", "james", "James"):
            self.assertEqual(await self.t.command(word), "user · shared preview\nKept")
        await self.review({}, {})
        self.assertEqual(m.shared_read(self.folder, "user")["notes"], old["notes"])
        self.assertEqual((self.folder / "james.json").read_bytes(), before)
        for person in ("Sam", "User", "Team", "../james"):
            t = m.Trial(person, self.t.chats)
            self.assertEqual(t.notebook("team"), "team")
            self.assertIn("Use /memory", await t.command("james"))
        self.assertEqual(m.Trial("Sam", None).notebook("sam"), "user")


class Trial(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.trial = m.Trial("James", folder.name)
        self.trial.enabled = lambda key: key == "gpt"
        self.trial.update = AsyncMock(return_value=1)

    async def test_idle_and_close_race(self):
        t = self.trial
        self.assertFalse(t.ready(LOG))
        self.assertTrue(t.ready(LOG, closing=True))
        t.last -= m.IDLE + 1
        self.assertTrue(t.ready(LOG))
        await asyncio.gather(t.once(LOG, str), t.once(LOG, str))
        self.assertFalse(t.ready(LOG, closing=True))
        t.update.assert_awaited_once_with("gpt", m.evidence(LOG, "James", "gpt"))

    async def test_close_fallback(self):
        r = duo.Room(".")
        r.memory, r.log = self.trial, LOG.copy()
        await r.finish_memory()
        await r.finish_memory()
        self.trial.update.assert_awaited_once()

    async def test_return_after_idle_excludes_next_message(self):
        room = duo.Room(".")
        room.memory, room.log = self.trial, LOG.copy()
        room.converse = AsyncMock()
        room.memory.last -= m.IDLE + 1
        await asyncio.sleep(0)
        self.trial.update.assert_not_awaited()
        room.line("Next task")
        await room.finish_memory()
        await asyncio.gather(*room.jobs)
        self.trial.update.assert_awaited_once_with("gpt", m.evidence(LOG, "James", "gpt"))
        self.assertEqual(room.log[-1][1], "Next task")

    async def test_idle_disable_does_not_trigger_keychain(self):
        room = duo.Room(".")
        room.memory, room.log = self.trial, LOG.copy()
        room.memory.last -= m.IDLE + 1
        with patch.object(self.trial, "command", AsyncMock(return_value="Off")):
            room.line("/memory off")
            await asyncio.gather(*room.jobs)
        self.assertIsNone(room.observation)
        self.trial.update.assert_not_awaited()

    async def test_failure_has_no_retry_or_leak(self):
        t = self.trial
        t.update.side_effect = ValueError("sensitive")
        messages = []
        await t.once(LOG, messages.append)
        self.assertFalse(t.ready(LOG, closing=True))
        self.assertNotIn("sensitive", messages[0])

    async def test_empty_room_and_private_ui(self):
        r = duo.Room(".")
        self.assertFalse(self.trial.ready(LOG[:1], closing=True))
        with patch.object(r.memory, "command", AsyncMock(return_value="private")):
            await r.command("/memory gpt")
        self.assertEqual(r.log, [])
        self.assertEqual(r.private_views[0].plain, "private")
        r.hide_private_views()
        self.assertFalse(r.screen.items[-1].plain)

    async def test_cross_backfill_even_on_auto(self):
        room = duo.Room(".")
        room.auto = True
        for key in m.AGENTS:
            command = "python room_memory.py --backfill " + room.other(key)
            ok, _ = await room.approve(room.agents[key], dict(kind="command", paths=[], detail=command))
            self.assertFalse(ok)

    async def test_undo_and_off(self):
        data = m.advance(dict(owner="gpt",turn=0,notes=[]), dict(note="example",source=0), LOG)
        t = m.Trial("James", self.trial.chats)
        with patch.object(m.sys, "platform", "darwin"), patch.object(m, "read", return_value=data), \
                patch.object(m, "write") as store:
            await t.command("observe gpt")
            self.assertTrue(t.enabled("gpt"))
            self.assertFalse(t.enabled("claude"))
            await t.command("undo gpt")
            self.assertEqual(store.call_args.args[1]["notes"], [])
            await t.command("off")
            self.assertFalse(t.enabled("gpt"))

    async def test_no_private_turn_in_saved_log(self):
        room = duo.Room(".", chats=self.trial.chats)
        room.post(duo.PERSON, "First question")
        with patch.object(room.memory, "command", AsyncMock(return_value="private preview")):
            await room.command("/memory claude")
        room.post("Claude", "Public response")
        self.assertNotIn("private preview", room.file.read_text())
        self.assertEqual(len(room.log), 2)

    async def test_turned_off_during_keychain_prompt_sends_nothing(self):
        t = m.Trial("James", self.trial.chats)
        t.enabled = lambda key: False
        with patch.object(m, "read", return_value=None), patch.object(m, "reflect") as ref:
            with self.assertRaises(m.Unavailable):
                await t._update("gpt", LOG, False)
            ref.assert_not_called()

    async def test_backfill_refuses_repeat(self):
        t = self.trial
        with patch.object(m,"read",return_value={"owner":"gpt"}), patch.object(m,"reflect") as ref:
            with self.assertRaises(m.Unavailable):
                await t._update("gpt", LOG, True)
            ref.assert_not_called()


if __name__ == "__main__":
    unittest.main()
