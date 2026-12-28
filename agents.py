"""Runs the real Claude Code and Codex behind one small shared interface."""
import asyncio
import json
import os
from collections import deque
from datetime import datetime

CLAUDE_TOOLS = "Bash,Edit,Write,Read,Glob,Grep,NotebookEdit,WebSearch,WebFetch"


class AgentError(Exception):
    pass


class Agent:
    """approve(agent, request) -> (bool, reason). request: kind, paths, detail, tool."""
    name = ""

    def __init__(self, cwd, rules, approve, on_status):
        self.cwd, self.rules, self.approve, self.on_status = cwd, rules, approve, on_status
        self.proc = None
        self.ended = 0  # sessions lost so far; each one takes the agent's memory of the chat with it
        self.model = None
        self.models = []
        self.busy = False
        self.turn = None
        self.replies = {}
        self.tasks = set()
        self.next_id = 0
        self.errors = deque(maxlen=5)
        self.last_text = ""

    async def spawn(self, *cmd):
        env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE")}
        self.proc = await asyncio.create_subprocess_exec(
            *cmd, cwd=self.cwd, env=env, limit=64 * 2**20, start_new_session=True,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        self.track(self._read(self.proc))
        self.track(self._drain(self.proc))

    def track(self, coro):
        t = asyncio.ensure_future(coro)
        self.tasks.add(t)
        t.add_done_callback(self.tasks.discard)
        return t

    async def _drain(self, proc):
        async for line in proc.stderr:
            self.errors.append(line.decode(errors="replace").strip())

    async def _read(self, proc):
        async for line in proc.stdout:
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            try:
                self.handle(msg)
            except Exception as e:  # one odd message must not end the session
                self.errors.append(f"{type(e).__name__}: {e}")
        if self.proc is proc:
            self.proc = None
            self.ended += 1
            err = AgentError("stopped unexpectedly. " + (self.errors[-1] if self.errors else ""))
            for f in [self.turn, *self.replies.values()]:
                if f and not f.done():
                    f.set_exception(err)

    def write(self, obj):
        if not self.proc:
            raise AgentError("is not running")
        self.proc.stdin.write((json.dumps(obj) + "\n").encode())

    async def _await_reply(self, rid, timeout):
        fut = self.replies[rid] = asyncio.get_running_loop().create_future()
        try:
            return await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            raise AgentError("didn't answer in time")
        finally:
            self.replies.pop(rid, None)

    def new_id(self):
        self.next_id += 1
        return self.next_id

    async def ask(self, text):
        """One full turn. Returns the final message."""
        self.busy, self.last_text = True, ""
        self.on_status(self, "thinking")
        try:
            if not self.proc:
                await self.start()
            self.turn = asyncio.get_running_loop().create_future()
            await self.begin(text)
            return (await self.turn).strip()
        finally:
            self.busy, self.turn = False, None
            self.on_status(self, "")

    async def stop(self):
        turn = self.turn
        if not turn or turn.done():
            return
        try:
            await self.interrupt()
        except AgentError:
            pass
        await asyncio.wait([turn], timeout=8)
        if not turn.done():
            await self.close()
            if not turn.done():
                turn.set_result("")

    async def close(self):
        proc, self.proc = self.proc, None
        self.ended += bool(proc)
        if proc and proc.returncode is None:
            proc.stdin.close()
            try:
                await asyncio.wait_for(proc.wait(), 2)
            except asyncio.TimeoutError:
                proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), 2)
                except asyncio.TimeoutError:
                    proc.kill()

    def finish(self, text):
        if self.turn and not self.turn.done():
            self.turn.set_result(text or "")

    def fail(self, text):
        if self.turn and not self.turn.done():
            self.turn.set_exception(AgentError(text))


class Claude(Agent):
    name = "Claude"

    async def start(self):
        # No personal or project settings: a saved "always allow" there would skip the edit checks.
        cmd = ["claude", "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
               "--permission-prompt-tool", "stdio", "--permission-mode", "manual", "--setting-sources", "",
               "--strict-mcp-config", "--tools", CLAUDE_TOOLS, "--append-system-prompt", self.rules]
        if self.model:
            cmd += ["--model", self.model]
        await self.spawn(*cmd)
        info = await self.control("initialize")
        self.models = [(m.get("value"), m.get("displayName") or "") for m in info.get("models", [])]

    async def control(self, subtype, **kw):
        rid = f"duo-{self.new_id()}"
        self.write({"type": "control_request", "request_id": rid, "request": {"subtype": subtype, **kw}})
        return await self._await_reply(rid, 30)

    async def begin(self, text):
        self.write({"type": "user", "message": {"role": "user", "content": text}})

    async def interrupt(self):
        await self.control("interrupt")

    async def set_model(self, model):
        if not self.proc:
            await self.start()
        await self.control("set_model", model=model)
        self.model = model

    async def usage(self):
        if not self.proc:
            await self.start()
        limits = (await self.control("get_usage")).get("rate_limits") or {}
        out = []
        for key, label in (("five_hour", "5 hours"), ("seven_day", "week")):
            w = limits.get(key)
            if w and w.get("utilization") is not None:
                at = w.get("resets_at")
                out.append((label, w["utilization"], datetime.fromisoformat(at).astimezone() if at else None))
        return out

    def handle(self, m):
        t = m.get("type")
        if t == "control_response":
            r = m["response"]
            f = self.replies.get(r.get("request_id"))
            if f and not f.done():
                if r["subtype"] == "success":
                    f.set_result(r.get("response") or {})
                else:
                    f.set_exception(AgentError(str(r.get("error"))))
        elif t == "control_request":
            self.track(self.permission(m["request_id"], m["request"]))
        elif t == "system" and m.get("subtype") == "init":
            self.model = m.get("model") or self.model
        elif t == "assistant" and not m.get("parent_tool_use_id"):
            for b in m["message"].get("content", []):
                if b.get("type") == "text":
                    self.last_text = b["text"]
                elif b.get("type") == "tool_use":
                    i = b.get("input") or {}
                    what = i.get("command") or i.get("file_path") or i.get("pattern") or i.get("query") or ""
                    self.on_status(self, f"{b['name'].lower()} {what}")
        elif t == "result":
            if m.get("subtype") == "success" and not m.get("is_error"):
                self.finish(m.get("result") or self.last_text)
            elif self.stopping(m):
                self.finish("")
            else:
                self.fail(str(m.get("result") or m.get("errors") or m.get("subtype")))

    @staticmethod
    def stopping(m):
        return m.get("terminal_reason", "").startswith("aborted") or m.get("subtype") == "error_during_execution"

    async def permission(self, rid, req):
        ok, why = False, "Not available in this room."
        i = req.get("input") or {}
        if req.get("subtype") == "can_use_tool":
            tool = req["tool_name"]
            if tool in ("Edit", "Write", "NotebookEdit"):
                p = i.get("file_path") or i.get("notebook_path")
                if tool == "Edit":
                    detail = "\n".join(["- " + x for x in i.get("old_string", "").splitlines()] +
                                       ["+ " + x for x in i.get("new_string", "").splitlines()])
                else:
                    detail = "\n".join("+ " + x for x in str(i.get("content") or i.get("new_source") or "").splitlines())
                r = dict(kind="edit", paths=[p] if p else [], detail=detail, tool=tool)
            elif tool in ("Read", "Glob", "Grep"):
                r = dict(kind="read", paths=[i.get("file_path") or i.get("path") or self.cwd], detail="", tool=tool)
            elif tool == "Bash":
                r = dict(kind="command", paths=[], detail=i.get("command", ""), tool=tool)
            else:
                r = dict(kind="tool", paths=[], detail=json.dumps(i, ensure_ascii=False), tool=tool)
            ok, why = await self.approve(self, r)
        body = {"behavior": "allow", "updatedInput": i} if ok else {"behavior": "deny", "message": why}
        if self.proc:
            self.write({"type": "control_response",
                        "response": {"subtype": "success", "request_id": rid, "response": body}})


class GPT(Agent):
    name = "GPT"

    def __init__(self, *a):
        super().__init__(*a)
        self.thread = self.turn_id = None
        self.changes = {}

    async def start(self):
        await self.spawn("codex", "app-server")
        await self.rpc("initialize", clientInfo={"name": "duo", "version": "1.0"})
        self.write({"method": "initialized"})
        data = (await self.rpc("model/list")).get("data", [])
        self.models = [(m["id"], m.get("displayName") or "") for m in data]
        # Read-only sandbox: every write has to come through approve(). Reviewer "user" means James, not a model.
        params = dict(cwd=self.cwd, sandbox="read-only", approvalPolicy="on-request", approvalsReviewer="user",
                      developerInstructions=self.rules)
        if self.model:
            params["model"] = self.model
        r = await self.rpc("thread/start", **params)
        self.thread, self.model = r["thread"]["id"], r.get("model") or self.model

    async def rpc(self, method, **params):
        rid = self.new_id()
        self.write({"id": rid, "method": method, "params": params})
        return await self._await_reply(rid, 30)

    async def begin(self, text):
        r = await self.rpc("turn/start", threadId=self.thread, model=self.model,
                           input=[{"type": "text", "text": text}])
        self.turn_id = r["turn"]["id"]

    async def interrupt(self):
        await self.rpc("turn/interrupt", threadId=self.thread, turnId=self.turn_id)

    async def set_model(self, model):
        self.model = model  # sent with the next turn

    async def usage(self):
        if not self.proc:
            await self.start()
        r = (await self.rpc("account/rateLimits/read")).get("rateLimits") or {}
        out = []
        for key in ("primary", "secondary"):
            w = r.get(key)
            if w:
                mins = w.get("windowDurationMins") or 0
                label = "week" if mins == 10080 else f"{mins // 60} hours"
                at = w.get("resetsAt")
                out.append((label, w["usedPercent"], datetime.fromtimestamp(at).astimezone() if at else None))
        return out

    def handle(self, m):
        method, p = m.get("method"), m.get("params") or {}
        if method is None:
            f = self.replies.get(m.get("id"))
            if f and not f.done():
                if "error" in m:
                    f.set_exception(AgentError(m["error"].get("message", "error")))
                else:
                    f.set_result(m.get("result") or {})
        elif "id" in m:
            self.track(self.permission(m["id"], method, p))
        elif method in ("item/started", "item/completed"):
            item = p["item"]
            if item["type"] == "fileChange":
                self.changes[item["id"]] = item["changes"]
            if p.get("threadId") != self.thread:
                return
            if item["type"] == "agentMessage" and method == "item/completed":
                self.last_text = item["text"]
            elif method == "item/started":
                if item["type"] == "commandExecution":
                    self.on_status(self, "running " + item["command"])
                elif item["type"] == "fileChange":
                    self.on_status(self, "editing")
        elif method == "turn/completed" and p.get("threadId") == self.thread:
            turn = p["turn"]
            if turn["status"] == "failed":
                self.fail((turn.get("error") or {}).get("message", "turn failed"))
            else:
                self.finish("" if turn["status"] == "interrupted" else self.last_text)

    async def permission(self, rid, method, p):
        if method == "item/fileChange/requestApproval":
            ch = self.changes.get(p["itemId"], [])
            paths = [c["path"] for c in ch]
            deletes = []
            for c in ch:
                k = c.get("kind")
                if (k.get("type") if isinstance(k, dict) else k) not in ("add", "update"):
                    deletes.append(c["path"])  # anything unfamiliar counts as a delete, so it gets asked about
                if isinstance(k, dict) and k.get("move_path"):
                    paths.append(k["move_path"])
            detail = "\n".join(c.get("diff", "") for c in ch)
            ok, _ = await self.approve(self, dict(kind="edit", paths=paths, deletes=deletes, detail=detail,
                                                  tool="edit"))
            out = {"result": {"decision": "accept" if ok else "decline"}}
        elif method == "item/commandExecution/requestApproval":
            net = p.get("networkApprovalContext")
            detail = p.get("command") or ("network access: " + json.dumps(net) if net else "")
            ok = False
            if detail:
                ok, _ = await self.approve(self, dict(kind="command", paths=[], detail=detail, tool="command",
                                                      cwd=p.get("cwd")))
            out = {"result": {"decision": "accept" if ok else "decline"}}
        elif method == "item/permissions/requestApproval":
            out = {"result": {"permissions": {}, "scope": "turn"}}  # no blanket permissions
        else:
            out = {"error": {"code": -32601, "message": "Not available in this room."}}
        if self.proc:
            self.write({"id": rid, **out})
