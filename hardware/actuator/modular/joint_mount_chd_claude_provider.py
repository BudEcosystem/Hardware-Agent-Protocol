"""Typed microscope decisions and PNG measurements from Claude Messages or Claude Code."""

import asyncio
from base64 import b64encode
from datetime import datetime, timezone
from hashlib import sha256
import json
from tempfile import TemporaryDirectory

from claude_api import ClaudeHTTPError, structured_responses
from joint_mount_chd_visual import check_measurement, PROMPT, SCHEMA

MODEL = "claude-sonnet-5-5"


def now():
    return datetime.now(timezone.utc).isoformat()


class Unavailable(RuntimeError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def parse_reply(provider, reply, model):
    if provider == "claude-code":
        if reply.get("is_error"):
            message = reply.get("result", "")
            if "weekly limit" in message.lower():
                raise Unavailable("weekly_limit")
            raise Unavailable("cli_request_failed")
        if reply.get("subtype") != "success" or set(reply.get("modelUsage", {})) != {
            model
        }:
            raise ValueError("unexpected Claude Code response identity")
        result_id, answer = reply["uuid"], reply["structured_output"]
    else:
        if (
            reply.get("type") != "message"
            or reply.get("model") != model
            or reply.get("stop_reason") != "end_turn"
        ):
            raise ValueError("unexpected Messages response identity")
        blocks = [r["text"] for r in reply["content"] if r["type"] == "text"]
        if len(blocks) != 1:
            raise ValueError("expected one structured text reply")
        result_id, answer = reply["id"], json.loads(blocks[0])
    if not isinstance(result_id, str) or not result_id or not isinstance(answer, dict):
        raise ValueError("missing provider result")
    return result_id, answer


async def cli_request(model, content, schema):
    message = dict(type="user", message=dict(role="user", content=content))
    with TemporaryDirectory() as work:
        proc = await asyncio.create_subprocess_exec(
            "claude",
            "-p",
            "--model",
            model,
            "--tools",
            "",
            "--strict-mcp-config",
            "--setting-sources",
            "",
            "--settings",
            '{"disableAllHooks":true}',
            "--disable-slash-commands",
            "--no-session-persistence",
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            "--verbose",
            "--json-schema",
            json.dumps(schema),
            "--system-prompt",
            "Use the supplied microscope observation and return the required structured output.",
            cwd=work,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            out, _ = await asyncio.wait_for(
                proc.communicate((json.dumps(message) + "\n").encode()), 120
            )
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
    results = [
        e for l in out.splitlines() if (e := json.loads(l)).get("type") == "result"
    ]
    if len(results) != 1:
        raise Unavailable("missing_cli_result")
    reply = results[0]
    if proc.returncode and not reply.get("is_error"):
        raise Unavailable("cli_process_failed")
    # The startup transcript includes local environment and configuration details.
    return {
        k: reply[k]
        for k in (
            "type",
            "subtype",
            "is_error",
            "uuid",
            "structured_output",
            "modelUsage",
            "usage",
            "result",
        )
        if k in reply
    }


class ClaudeReader:
    def __init__(self, provider, client=None):
        if provider not in {"claude-code", "anthropic-api"}:
            raise ValueError("unknown provider")
        self.provider, self.client = provider, client
        self.attempts = []

    async def request(self, model, prompt, schema, *, preview=None):
        proof = dict(
            provider=self.provider,
            model=model,
            prompt=prompt,
            schema=schema,
            started_at=now(),
            preview_sha256=sha256(preview).hexdigest() if preview else None,
        )
        self.attempts.append(proof)
        content = [dict(type="text", text=prompt)]
        if preview:
            content.append(
                dict(
                    type="image",
                    source=dict(
                        type="base64",
                        media_type="image/png",
                        data=b64encode(preview).decode(),
                    ),
                )
            )
        try:
            if self.provider == "claude-code":
                reply = await cli_request(model, content, schema)
            else:
                with structured_responses(schema):
                    reply = await asyncio.to_thread(
                        self.client.request,
                        "messages",
                        dict(
                            model=model,
                            max_tokens=256,
                            messages=[dict(role="user", content=content)],
                        ),
                    )
            if reply.get("is_error"):
                # Keep the CLI request UUID separate from successful model reply IDs.
                proof["cli_error_uuid"] = reply.get("uuid")
                message = reply.get("result", "")
                proof["cli_error"] = dict(
                    is_error=reply["is_error"],
                    subtype=reply.get("subtype"),
                    model_count=len(reply.get("modelUsage", {})),
                    weekly_limit_text=(
                        "weekly limit" if "weekly limit" in message.lower() else None
                    ),
                )
            result_id, answer = parse_reply(self.provider, reply, model)
            if schema == SCHEMA:
                check_measurement(answer)
                if set(answer) != {"status", "x", "y"}:
                    raise ValueError("unexpected coordinate fields")
            elif (
                set(answer) != {"action"}
                or answer["action"] not in schema["properties"]["action"]["enum"]
            ):
                raise ValueError("unavailable action")
            proof.update(state="answered", result_id=result_id, reply=reply)
            return (
                dict(
                    provider=self.provider,
                    model=model,
                    resolved_models=[model],
                    result_id=result_id,
                    prompt=prompt,
                    reply=reply,
                ),
                answer,
            )
        except (
            OSError,
            ValueError,
            TypeError,
            KeyError,
            RuntimeError,
            TimeoutError,
        ) as exc:
            code = "invalid_reply"
            if isinstance(exc, Unavailable):
                code = exc.code
            elif isinstance(exc, ClaudeHTTPError):
                code = exc.error_type
                proof["http_status"] = exc.status
                proof["http_request_id"] = exc.request_id
            elif isinstance(exc, TimeoutError):
                code = "timeout"
            elif isinstance(exc, OSError):
                code = "transport_unavailable"
            proof.update(state="unavailable", code=code)
            raise Unavailable(code) from None
        finally:
            proof["ended_at"] = now()

    async def decide(self, model, prompt, choices, trace):
        schema = dict(
            type="object",
            properties=dict(action=dict(type="string", enum=list(choices))),
            required=["action"],
            additionalProperties=False,
        )
        row, answer = await self.request(model, prompt, schema)
        trace.append(dict(**row, action=answer["action"], choices=list(choices)))
        return answer["action"]

    async def locate(self, preview, model):
        row, answer = await self.request(model, PROMPT, SCHEMA, preview=preview)
        return dict(
            **row, visual_measurement=answer, preview_sha256=sha256(preview).hexdigest()
        )
