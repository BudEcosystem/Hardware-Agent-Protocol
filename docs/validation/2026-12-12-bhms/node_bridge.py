"""Run the TypeScript tool host over private pipes for a local simulator."""
import asyncio
import json
from pathlib import Path

from bhms.bridges import ToolResult


class LostReply(Exception):
    """A station's tool host exited without forwarding the result."""


class NodeBridge:
    """One isolated Node SDK process, driven through private pipes."""

    def __init__(self):
        self.process = None
        self.interrupted = None
        self.calls = self.renewals = self.searches = self.program_lists = 0

    async def send(self, message):
        self.process.stdin.write((json.dumps(message) + "\n").encode())
        await self.process.stdin.drain()

    async def start(self, url, token, ttl_ms, journal, interrupt):
        self.process = await asyncio.create_subprocess_exec(
            "node", str(Path(__file__).with_name("station_bridge.mjs")),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, limit=2**22)
        await self.send(dict(url=url, token=token, ttlMs=ttl_ms, interrupt=interrupt,
                             journal=str(journal) if journal else None))

    async def call(self, tool, args):
        async with asyncio.timeout(45):
            await self.send({"tool": tool, "args": args})
            line = await self.process.stdout.readline()
            if not line:
                raise RuntimeError(f"Node tool host exited during {tool}")
            record = json.loads(line)
            self.calls, self.renewals = record["calls"], record["renewals"]
            self.searches = record.get("searches", self.searches)
            self.program_lists = record.get("programLists", self.program_lists)
            if "interrupted" in record:
                assert tool == "bhms_invoke" and args["action"] == "load"
                code = await self.process.wait()
                assert code == 86
                self.interrupted = record["interrupted"]
                raise LostReply
            result = record["result"]
            return ToolResult(result["content"][0]["text"], result.get("structuredContent"),
                              failed=bool(result.get("isError")))

    async def close(self):
        if self.process:
            try:
                self.process.stdin.close()
                code = await asyncio.wait_for(self.process.wait(), 10)
                if code and not (self.interrupted and code == 86):
                    raise RuntimeError(f"Node tool host exited with code {code}")
            finally:
                if self.process.returncode is None:
                    self.process.kill()
                    await self.process.wait()
