"""Operator commands for the discovery extension. Only the gateway chooses endpoints and drivers."""

from __future__ import annotations

import asyncio
import json
from typing import Annotated, Any

import typer

from bhms.cli.commands import TokenOpt, UrlOpt
from bhms.cli.targets import URL_PREFIXES, CliError, open_client, run, target_or_env
from bhms.extensions.discovery import DISCOVERY_EXT_ID, DISCOVERY_EXT_KEY
from bhms.protocol.errors import BhmsError
from bhms.runtime.elicitation import ELICITATION_META_KEY

_PREFIX = DISCOVERY_EXT_ID + "/"
_REFRESH_SECONDS = 3.0


async def _confirm(question: str) -> None:
    # A TOML target runs in this process. Keep servicing the gateway during operator input.
    if not await asyncio.to_thread(typer.confirm, question, default=False, err=True):
        raise CliError("declined")


async def _confirm_mount(client: Any, refresh: bool) -> None:
    """Keep a short-lived advertisement current without extending or replacing a pending approval."""
    question = "Approve the displayed endpoint, fingerprint, namespace, access, rediscovery and restart choices?"
    if not refresh:
        await _confirm(question)
        return
    answer = asyncio.create_task(_confirm(question))
    end = asyncio.get_running_loop().time() + 120
    try:
        while not answer.done() and asyncio.get_running_loop().time() < end:
            done, _ = await asyncio.wait({answer}, timeout=_REFRESH_SECONDS)
            if done:
                break
            try:
                await client.request(_PREFIX + "candidates/scan", {})
            except BhmsError as exc:
                if exc.bhms_code != "BUSY":
                    raise
        await answer
    finally:
        answer.cancel()
        await asyncio.gather(answer, return_exceptions=True)


def register(app: typer.Typer) -> None:
    @app.command("ble-pair")
    def ble_pair(config: Annotated[str, typer.Argument(help="Gateway TOML with a dedicated BLE controller.")],
                 address: Annotated[str, typer.Argument(help="Stable BLE address from a local scan.")]) -> None:
        """Pair locally by comparing both displays. Stop the gateway before using its controller."""
        from bhms.gateway import ConfigError, load_config
        from bhms.gateway.ble import peer_id
        from bhms.transport.ble import BleRadio

        async def match(number: int, digits: int) -> bool:
            return await asyncio.to_thread(typer.confirm,
                f"Only approve if the instrument displays {number:0{digits}d}. Do both displays match?",
                default=False, err=True)

        async def go() -> None:
            try:
                settings = load_config(config).discovery
                peer_id(address)
            except (ConfigError, TypeError, OSError, ValueError):
                raise CliError("invalid BLE gateway configuration or address") from None
            if settings is None or settings.ble is None:
                raise CliError("configure [discovery.ble] first")
            radio = BleRadio(settings.ble)
            try:
                await _confirm(f"Pair with {address} on the gateway's dedicated controller?")
                await radio.pair(address, match)
            except CliError:
                raise
            except ImportError:
                raise CliError("install the BHMS ble extra") from None
            except Exception:
                raise CliError("BLE pairing failed", "check controller ownership, peer, private directory and existing bonds") from None
            finally:
                await radio.close()
            typer.echo("Bond saved. Scan again to review and commission this instrument.")

        run(go())

    @app.command("discover")
    def discover(url: UrlOpt = None, token: TokenOpt = None,
                 cached: Annotated[bool, typer.Option("--cached", help="List known candidates without scanning.")] = False,
                 inspect_id: Annotated[str | None, typer.Option("--inspect", help="Inspect this candidate after listing.")] = None,
                 ) -> None:
        """List untrusted discovery candidates as JSON. Inspection may contact a server or query an installed SCPI endpoint."""
        async def go() -> None:
            async with open_client(url, token=token) as client:
                result = await client.request(_PREFIX + ("candidates/list" if cached else "candidates/scan"), {})
                if inspect_id:
                    result = await client.request(_PREFIX + "candidates/inspect", {"candidateId": inspect_id})
                typer.echo(json.dumps(result, indent=2))
        run(go())

    @app.command("commission")
    def commission(candidate_id: Annotated[str, typer.Argument(help="Candidate ID from bhms discover.")],
                   name: Annotated[str, typer.Option("--as", help="Gateway namespace.")],
                   fingerprint: Annotated[str, typer.Option("--fingerprint", help="Verified SPKI or local binding fingerprint.")],
                   tier: Annotated[str, typer.Option("--tier", help="guest-read, commissioned-bounded or operator-trusted.")] = "guest-read",
                   remember: Annotated[bool, typer.Option("--remember", help="Reconnect after gateway restart.")] = False,
                   follow_address: Annotated[bool, typer.Option("--follow-address", help="Allow verified mDNS address changes.")] = False,
                   url: UrlOpt = None, token: TokenOpt = None) -> None:
        """Approve a candidate interactively. Defaults to guest reads for the current gateway session."""
        async def go() -> None:
            target = target_or_env(url)
            if not target.startswith(URL_PREFIXES) and target.endswith(".toml") and not remember:
                raise CliError("a TOML target exits after this command", "use a running gateway URL or --remember", code=2)
            async with open_client(target, token=token) as client:
                extensions = client.server.capabilities.extensions if client.server else None
                capability = (extensions or {}).get(DISCOVERY_EXT_KEY)
                if not isinstance(capability, dict) or capability.get("elicitationRequired") is not True:
                    raise CliError("the gateway does not advertise operator approval for discovery")
                listing = await client.request(_PREFIX + "candidates/list", {})
                candidate = next((c for c in listing["candidates"] if c.get("candidateId") == candidate_id), None)
                if candidate is None or ((candidate.get("udpMdns") or candidate.get("ble"))
                                         and candidate.get("status") == "quarantined"):
                    listing = await client.request(_PREFIX + "candidates/scan", {})
                    candidate = next((c for c in listing["candidates"] if c.get("candidateId") == candidate_id), None)
                elif candidate.get("source") == "scpi" and candidate.get("status") == "quarantined":
                    # A TOML target starts a new gateway on every invocation. Bind the inspected
                    # instrument to this process and compare it with the operator's earlier fingerprint.
                    await client.request(_PREFIX + "candidates/inspect", {"candidateId": candidate_id})
                params: dict[str, Any] = {"candidateId": candidate_id, "upstreamName": name,
                                          "expectedFingerprint": fingerprint, "trustTier": tier, "remember": remember}
                if follow_address:
                    if not capability.get("followAddress"):
                        raise CliError("the gateway does not support address following")
                    params["followAddress"] = True
                method = _PREFIX + "candidates/commission"
                result = await client.request(method, params)
                if result.get("resultType") == "input_required":
                    form = result.get("elicitation", {})
                    if (form.get("mode") != "form" or not isinstance(form.get("requestState"), str)
                            or not isinstance(form.get("prompt"), str)):
                        raise CliError("unexpected commissioning challenge")
                    # Quote untrusted strings so control characters never reach the terminal.
                    typer.echo(json.dumps(params, indent=2), err=True)
                    typer.echo(json.dumps(form["prompt"]), err=True)
                    await _confirm_mount(client, bool(candidate and (candidate.get("udpMdns") or candidate.get("ble"))))
                    response = {"requestState": form["requestState"], "action": "accept",
                                "data": {"approved": True, "confirm_fingerprint": fingerprint}}
                    result = await client.request(method, {**params, "_meta": {ELICITATION_META_KEY: response}})
                if result.get("commissioned") is not True or result.get("upstreamName") != name:
                    raise CliError("commissioning was not confirmed", "check bhms discover --cached before retrying")
                typer.echo(json.dumps(result, indent=2))
        run(go())

    @app.command("unmount")
    def unmount(name: Annotated[str, typer.Argument(help="Discovery-managed namespace.")],
                url: UrlOpt = None, token: TokenOpt = None) -> None:
        """Revoke a commissioning grant and detach its devices. Outstanding physical effects can remain unknown."""
        async def go() -> None:
            async with open_client(url, token=token) as client:
                await _confirm(f"Revoke and detach {json.dumps(name)}? This does not stop physical activity.")
                result = await client.request(_PREFIX + "upstreams/remove", {"upstreamName": name})
                if result.get("removed") is not True:
                    raise CliError("removal was not confirmed")
                typer.echo(json.dumps(result, indent=2))
        run(go())
