"""Gateway configuration: one TOML document (spec/bhms/13-security.md §13.2 for the policy part).

A gateway is configured by one file (``tomllib``), validated when it is loaded so a typo fails at start-up with the
key it concerns, never at the first request::

    [gateway]
    id = "lab-gw"                      # identity used to derive upstream idempotency keys (BHMS-AUTH-014)
    state_dir = "state"                # the forwarding journal lives here (relative paths: next to this file)
    listen = ["unix:gateway.sock", "ws://127.0.0.1:8765", "http://127.0.0.1:8766/bhms"]   # and/or "stdio"
    upstream_timeout_ms = 10000        # per-call timeout on every upstream (BHMS-SEC-061)
    # tls_cert = "tls/cert.pem"        # with tls_key: the certificate of the wss:// and https:// listeners (BHMS-SEC-004/007);
    # tls_key = "tls/key.pem"          # without them, listen in plain text on loopback behind a TLS-terminating proxy

    [[upstream]]                       # one per device server; ``name`` prefixes its device ids: name/deviceId
    name = "bench"
    stdio = "{python} servers/stage.py"      # spawned over stdio; {python} and {config_dir} are expanded
    # url = "unix:/run/pump.sock"      # or connect to a running server (ws://host:port needs token_env)
    # token_env = "PUMP_TOKEN"

    [[upstream]]                       # a microcontroller speaking BHMS-Compact over serial (spec 11), served by a bridge
    name = "arm"
    type = "compact"
    port = "/dev/ttyACM0"              # or pty:/dev/pts/N, unix:<path> (no networked links: BHMS-SEC-050)
    baud = 115200
    sidecar = "arm.sidecar.json"       # the full DeviceDescription with compact layouts; its digest must match the board's HELLO
    # reply_timeout_ms, retries, poll_interval_ms, probe_interval_ms, hello_timeout_ms: link timing (see compact_bridge)
    # link_allowance_ms = 5000         # added to each action's maxDurationMs (default: computed from the link, BHMS-CMP-052)

    [principals.lab-agent]             # GatewayPolicy: tokens are sha256 digests, never plaintext (BHMS-SEC-002)
    tokens = ["sha256:<hex of the token>"]
    scopes = ["read", "lease", "invoke:bench/*/*", "stop:bench/*"]   # <deviceGlob>/<actionGlob>, split at the last "/";
                                       # an agent can stop what it can move (authority.agent_scopes); check with
                                       # ``bhms gateway check-policy <this file>``
    bounds = {"bench/stage-z/move_to" = {target = {maximum = 100}}}
    budgets = [{ id = "travel", action = "bench/*/move_by", quantity = "/distance", unit = "mm", total = 500,
                 windowMs = 3600000 }]           # cumulative, across every upstream (spec 7.4.1)

A ``type = "compact"`` upstream is a :class:`~bhms.gateway.compact_bridge.CompactBridge` in the gateway's process (its journal is
``<state_dir>/compact/<name>.sqlite3``); see ``examples/bhms/compact-gateway.toml``.

``BHMS_GATEWAY_STATE_DIR`` in the environment overrides ``state_dir`` (a second process on the same file, as the conformance
runner starts, needs its own journal).

Every ``[gateway]`` key has a default; see :class:`GatewayConfig`. :func:`load_config` reads a file,
:meth:`GatewayConfig.from_dict` an already-parsed table (tests, embedding).

Thread-safety: configuration objects are immutable after loading.
"""

from __future__ import annotations

import os
import re
import shlex
import ssl
import sys
import tomllib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from bhms.gateway.ble import BleSettings
from bhms.gateway.scpi import Endpoint as ScpiEndpoint
from bhms.gateway.serial_discovery import CompactProfile
from bhms.protocol import types
from bhms.transport.base import Transport
from bhms.transport.mdns import interfaces

NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")
Connector = Callable[[], Awaitable[Transport]]


class ConfigError(ValueError):
    """The configuration is invalid; the message names the offending key."""


@dataclass(frozen=True)
class UpstreamConfig:
    """One upstream device server.

    ``name`` is the namespace prefix (``[A-Za-z0-9._-]{1,32}``, no ``/``): its device ``stage-z`` becomes
    ``<name>/stage-z``. Exactly one of ``stdio`` (command line, spawned and restarted by the gateway), ``url``
    (``unix:<path>``, ``ws[s]://host:port``) or ``connector`` (an async callable returning a
    :class:`~bhms.transport.base.Transport`; embedding and tests) is given.

    ``timeout_ms`` bounds every call (BHMS-SEC-061); ``queue_size`` bounds the calls waiting behind ``max_inflight``
    running ones, beyond which the gateway answers ``BUSY``; ``health_interval_ms`` is the liveness probe period (a probe
    that is not answered within ``health_timeout_ms`` marks the upstream's devices unavailable).
    """

    name: str
    stdio: str | None = None
    url: str | None = None
    connector: Connector | None = field(default=None, compare=False)
    token: str | None = field(default=None, repr=False)
    timeout_ms: int = 10_000
    queue_size: int = 64
    max_inflight: int = 32
    health_interval_ms: int = 2_000
    health_timeout_ms: int = 2_000
    env: dict[str, str] = field(default_factory=dict)
    cwd: str | None = None
    read_only: bool = False
    expected_server_name: str | None = None
    commissioned_fingerprint: str | None = None

    def __post_init__(self) -> None:
        if not NAME.match(self.name):
            raise ConfigError(f"upstream name {self.name!r} must be 1-32 characters of [A-Za-z0-9._-] "
                              "(it prefixes device ids and cannot contain '/')")
        if not isinstance(self.read_only, bool):
            raise ConfigError(f"upstream {self.name!r}: read_only must be a boolean")
        if sum(x is not None for x in (self.stdio, self.url, self.connector)) != 1:
            raise ConfigError(f"upstream {self.name!r}: give exactly one of stdio, url or connector")
        for key in ("timeout_ms", "queue_size", "max_inflight", "health_interval_ms", "health_timeout_ms"):
            if getattr(self, key) < 1:
                raise ConfigError(f"upstream {self.name!r}: {key} must be at least 1")

    @property
    def target(self) -> str:
        """What ``bhms.client.client.open_transport`` connects to (``stdio:<cmd>`` or the url)."""
        return f"stdio:{self.stdio}" if self.stdio is not None else (self.url or "")


@dataclass(frozen=True)
class DiscoveryConfig:
    """Operator-provided sources and credentials for the optional discovery extension."""

    registry: Path | None = None
    ca_file: Path | None = None
    usb_serial_dir: Path = Path("/dev/serial/by-id")
    enable_udp_mdns: bool = False
    tokens_by_spki: dict[str, str] = field(default_factory=dict, repr=False)
    scpi: tuple[ScpiEndpoint, ...] = field(default_factory=tuple, repr=False)
    compact: tuple[CompactProfile, ...] = field(default_factory=tuple, repr=False)
    mdns_ipv4_interfaces: tuple[str, ...] = ()
    mdns_ipv6_interfaces: tuple[str, ...] = ()
    ble: BleSettings | None = None

    @classmethod
    def from_dict(cls, raw: Any, base: Path) -> DiscoveryConfig:
        known = {"registry", "ca_file", "usb_serial_dir", "enable_udp_mdns", "credentials", "compact",
                 "mdns_ipv4_interfaces", "mdns_ipv6_interfaces", "scpi_profiles", "scpi", "ble"}
        if not isinstance(raw, dict) or set(raw) - known:
            raise ConfigError(f"expected [discovery] with keys from {sorted(known)}")
        try:
            ble = BleSettings.load(raw["ble"], base) if "ble" in raw else None
        except (OSError, ValueError, TypeError) as exc:
            raise ConfigError(f"invalid [discovery.ble]: {exc}") from None
        try:
            compact = CompactProfile.load(raw.get("compact", []), base)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise ConfigError(f"invalid [[discovery.compact]]: {exc}") from None
        mdns = raw.get("enable_udp_mdns", False)
        if not isinstance(mdns, bool):
            raise ConfigError("discovery.enable_udp_mdns must be a boolean")
        v4, v6 = raw.get("mdns_ipv4_interfaces", []), raw.get("mdns_ipv6_interfaces", [])
        try:
            interfaces(v4, v6)
        except ValueError as exc:
            raise ConfigError(f"invalid discovery mDNS interface selection: {exc}") from None
        paths = {}
        for name in ("registry", "ca_file", "usb_serial_dir"):
            if name in raw:
                if not isinstance(raw[name], str) or not raw[name]:
                    raise ConfigError(f"discovery.{name} must be a path")
                paths[name] = _path(raw[name], base)
        try:
            scpi = ScpiEndpoint.load(raw.get("scpi", []), raw.get("scpi_profiles", []), base,
                                     paths.get("usb_serial_dir", Path("/dev/serial/by-id")), compact)
        except (OSError, ValueError, TypeError, ImportError) as exc:
            raise ConfigError(f"invalid [[discovery.scpi]]: {exc}") from None
        credentials = raw.get("credentials", [])
        if not isinstance(credentials, list):
            raise ConfigError("expected [[discovery.credentials]]")
        tokens: dict[str, str] = {}
        for item in credentials:
            if not isinstance(item, dict) or set(item) not in ({"spki", "token_env"}, {"spki", "token_file"}):
                raise ConfigError("each discovery credential requires spki and exactly one of token_env or token_file")
            pin = item["spki"]
            if not isinstance(pin, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", pin) or pin in tokens:
                raise ConfigError("invalid or duplicate discovery credential SPKI pin")
            source = item.get("token_env", item.get("token_file"))
            if not isinstance(source, str) or not source:
                raise ConfigError("invalid discovery credential source")
            try:
                value = os.environ.get(source) if "token_env" in item else _path(source, base).read_text().strip()
            except (OSError, ValueError):
                raise ConfigError("could not read discovery credential") from None
            if not value or any(c.isspace() for c in value):
                raise ConfigError("missing or invalid discovery credential")
            tokens[pin] = value
        return cls(enable_udp_mdns=mdns, tokens_by_spki=tokens, compact=compact, scpi=scpi, ble=ble,
                   mdns_ipv4_interfaces=tuple(v4), mdns_ipv6_interfaces=tuple(v6), **paths)


@dataclass(frozen=True)
class GatewayConfig:
    """The gateway's settings; every field has a default except ``upstreams`` and ``principals``.

    ``principals`` is a ``GatewayPolicy`` document's ``principals`` table (tokens as ``sha256:`` digests).
    ``durability`` is the store mode of :mod:`bhms.runtime.store` (``dispatch``: fsync before every dispatch, which for a gateway is the pending-forward row written before an invoke is sent).
    ``trust_same_uid`` grants ``admin`` to Unix-socket peers with the gateway's uid that no principal names.
    ``tls_cert``/``tls_key`` (PEM, together) are the certificate of the ``wss://``/``https://`` listeners; a TLS listener
    without them, or them without a TLS listener, is a configuration error (BHMS-SEC-007).
    """

    id: str = "gateway"
    state_dir: Path = Path("state")
    durability: str = "dispatch"
    listen: tuple[str, ...] = ()
    upstreams: tuple[UpstreamConfig, ...] = ()
    principals: dict[str, dict[str, Any]] = field(default_factory=dict)
    topology: dict[str, Any] = field(default_factory=dict)
    trust_same_uid: bool = True
    instructions: str | None = None
    key_retention_s: int = 7 * 86400
    event_retention_s: int = 7 * 86400
    max_wait_ms: int = 60_000
    max_page_size: int = 500
    max_blob_bytes: int | None = None
    max_concurrent_streams: int | None = None
    lease_min_ttl_ms: int = 1000
    lease_max_ttl_ms: int = 600_000
    lease_max_wait_ms: int = 30_000
    stop_deadline_ms: int = 3000
    connect_wait_ms: int = 10_000
    upstream_timeout_ms: int = 10_000
    observation_min_interval_ms: int = 50
    http_path: str = "/bhms"
    http_octet: str | None = None
    tls_cert: Path | None = None
    tls_key: Path | None = None
    source: Path | None = field(default=None, compare=False)
    discovery: DiscoveryConfig | None = None
    async_sync: bool = True

    def __post_init__(self) -> None:
        if not NAME.match(self.id):
            raise ConfigError(f"gateway id {self.id!r} must be 1-32 characters of [A-Za-z0-9._-]")
        if type(self.async_sync) is not bool:
            raise ConfigError("async_sync must be a boolean")
        if self.durability not in ("dispatch", "full", "process"):
            raise ConfigError(f"durability {self.durability!r} must be dispatch, full or process")
        names = [u.name for u in self.upstreams]
        if len(set(names)) != len(names):
            raise ConfigError(f"upstream names must be unique, got {sorted(n for n in names if names.count(n) > 1)}")
        assigned = [u.connector.modbus_endpoint for u in self.upstreams if hasattr(u.connector, "modbus_endpoint")]
        if len(assigned) != len(set(assigned)):
            raise ConfigError("a Modbus TCP endpoint and unit can be assigned only once")
        if self.key_retention_s < 86_400:
            raise ConfigError("key_retention_s must be at least 86400 (BHMS-OPS-034)")
        if (self.tls_cert is None) != (self.tls_key is None):
            raise ConfigError("tls_cert and tls_key go together: the certificate chain (PEM) and its private key (PEM)")
        tls_listeners = [u for u in (*self.listen, *( (self.http_octet,) if self.http_octet else () ))
                         if u.startswith(("wss://", "https://"))]
        if tls_listeners and self.tls_cert is None:
            raise ConfigError(f"{tls_listeners[0]} promises TLS but [gateway] has no tls_cert/tls_key (BHMS-SEC-007); add "
                              "them, or listen on ws:// or http:// on a loopback address behind a TLS-terminating proxy")
        if self.tls_cert is not None and not tls_listeners:
            raise ConfigError("tls_cert/tls_key are set but no listener uses wss:// or https://: the plain listeners would "
                              "not use them (BHMS-SEC-007)")
        if self.max_blob_bytes is not None and self.max_blob_bytes < 1:
            raise ConfigError("max_blob_bytes must be at least 1")
        if self.max_concurrent_streams is not None and self.max_concurrent_streams < 1:
            raise ConfigError("max_concurrent_streams must be at least 1")
        if self.topology:
            from bhms.runtime.topology import ResourceTopology

            try:
                ResourceTopology.from_wire(self.topology)
            except Exception as exc:
                raise ConfigError(f"[topology] is invalid: {exc}") from None
        try:
            types.GatewayPolicy.model_validate({"principals": {
                n: {k: v for k, v in p.items() if k != "gateway"} for n, p in self.principals.items()}})
        except ValueError as exc:
            raise ConfigError(f"[principals] is not a valid GatewayPolicy: {exc}") from None

    def tls_context(self) -> ssl.SSLContext | None:
        """The server TLS context of the ``wss://``/``https://`` listeners (``tls_cert`` and ``tls_key``, PEM files), or
        None without them. TLS 1.2 at least; the key file is read here, never logged."""
        if self.tls_cert is None or self.tls_key is None:
            return None
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        try:
            context.load_cert_chain(str(self.tls_cert), str(self.tls_key))
        except (OSError, ssl.SSLError) as exc:
            raise ConfigError(f"cannot load tls_cert {self.tls_cert} / tls_key {self.tls_key}: {exc}") from None
        return context

    @classmethod
    def from_dict(cls, document: dict[str, Any], *, base_dir: Path | None = None,
                  source: Path | None = None) -> GatewayConfig:
        """Build from a parsed TOML table; relative ``state_dir``/``cwd`` resolve against ``base_dir``."""
        base = base_dir or Path.cwd()
        unknown = set(document) - {"gateway", "upstream", "principals", "topology", "discovery"}
        if unknown:
            raise ConfigError(f"unknown top-level table(s) {sorted(unknown)}; expected [gateway], [[upstream]], "
                              "[principals.<name>], [topology], [discovery]")
        section = dict(document.get("gateway", {}))
        known = set(cls.__dataclass_fields__) - {"upstreams", "principals", "topology", "source", "discovery"}
        bad = set(section) - known
        if bad:
            raise ConfigError(f"unknown [gateway] key(s) {sorted(bad)}; known: {sorted(known)}")
        for key in ("tls_cert", "tls_key"):
            if key in section:
                section[key] = _path(section[key], base)
        if os.environ.get("BHMS_GATEWAY_STATE_DIR"):  # a second process on the same file (conformance, tests) needs its own
            section["state_dir"] = Path(os.environ["BHMS_GATEWAY_STATE_DIR"])
        elif "state_dir" in section:
            section["state_dir"] = _path(section["state_dir"], base)
        else:
            section["state_dir"] = base / "state"
        if "listen" in section:
            section["listen"] = tuple(_listen(item, base) for item in section["listen"])
        timeout = int(section.get("upstream_timeout_ms", 10_000))
        upstreams = tuple(_upstream(entry, base, timeout, section["state_dir"]) for entry in document.get("upstream", []))
        discovery = DiscoveryConfig.from_dict(document["discovery"], base) if "discovery" in document else None
        return cls(upstreams=upstreams, discovery=discovery, principals=dict(document.get("principals", {})),
                   topology=dict(document.get("topology", {})), source=source, **section)


def _path(value: str, base: Path) -> Path:
    path = Path(os.path.expanduser(value))
    return path if path.is_absolute() else base / path


def _listen(item: str, base: Path) -> str:
    if item.startswith("unix:") and not item[5:].startswith(("/", "//")):
        return f"unix:{base / item[5:]}"
    return item


def _expand(text: str, base: Path, *, quote: bool = True) -> str:
    """Expand ``{python}`` (this interpreter) and ``{config_dir}`` (the directory of the configuration file); shell-quoted
    for command lines, verbatim for environment values."""
    wrap = shlex.quote if quote else str
    return text.replace("{python}", wrap(sys.executable)).replace("{config_dir}", wrap(str(base)))


def _upstream(entry: dict[str, Any], base: Path, default_timeout_ms: int, state_dir: Path) -> UpstreamConfig:
    entry = {"timeout_ms": default_timeout_ms, **entry}
    where = f"upstream {entry.get('name', '?')!r}"
    known = {"name", "stdio", "url", "token_env", "token_file", "timeout_ms", "queue_size", "max_inflight",
             "health_interval_ms", "health_timeout_ms", "env", "cwd", "read_only"}
    if entry.get("type") == "modbus-tcp":
        from bhms.gateway.modbus import upstream_from_config as modbus_upstream

        return modbus_upstream(entry, base, state_dir)
    if "type" in entry:
        from bhms.gateway.compact_bridge import COMPACT_KEYS, upstream_from_config

        if entry["type"] != "compact":
            raise ConfigError(f"{where}: type must be \"compact\" or \"modbus-tcp\" (stdio and url upstreams need no type), got {entry['type']!r}")
        known |= COMPACT_KEYS
    bad = set(entry) - known
    if bad:
        raise ConfigError(f"{where}: unknown key(s) {sorted(bad)}; known: {sorted(known)}")
    if entry.get("type") == "compact":
        try:
            connector = upstream_from_config(entry.get("name", "?"), entry, base, state_dir)
        except ValueError as exc:
            raise ConfigError(str(exc)) from None
        common = {k: v for k, v in entry.items() if k in known - COMPACT_KEYS - {"stdio", "url", "token_env", "token_file", "env"}}
        return UpstreamConfig(connector=connector, **common)
    token = None
    if "token_env" in entry:
        token = os.environ.get(entry.pop("token_env"))
        if not token:
            raise ConfigError(f"{where}: token_env names an unset environment variable")
    if "token_file" in entry:
        token = _path(entry.pop("token_file"), base).read_text().strip()
    if "stdio" in entry:
        entry["stdio"] = _expand(entry["stdio"], base)
    if "url" in entry and entry["url"].startswith("unix:") and not entry["url"][5:].startswith(("/", "//")):
        entry["url"] = f"unix:{base / entry['url'][5:]}"
    if "env" in entry:
        entry["env"] = {k: _expand(str(v), base, quote=False) for k, v in entry["env"].items()}
    entry.setdefault("cwd", str(base))
    return UpstreamConfig(token=token, **entry)


def load_config(path: str | os.PathLike[str]) -> GatewayConfig:
    """Read and validate a gateway TOML file."""
    file = Path(path).resolve()
    try:
        document = tomllib.loads(file.read_text())
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{file}: {exc}") from None
    return GatewayConfig.from_dict(document, base_dir=file.parent, source=file)


__all__ = ["ConfigError", "Connector", "DiscoveryConfig", "GatewayConfig", "UpstreamConfig", "load_config"]
