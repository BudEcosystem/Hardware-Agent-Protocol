"""Bounded one-shot BHMS service discovery. Network data carries no credentials or authorization."""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import re
import secrets
import socket
import struct
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any

BHMS_SERVICE_TYPE = "_bhms._tcp.local"


def _encode_dns_name(name: str) -> bytes:
    parts = [p.encode("utf-8") for p in name.strip(".").split(".") if p]
    out = bytearray()
    for p in parts:
        if len(p) > 63:
            raise ValueError("DNS label exceeds 63 bytes")
        out.append(len(p))
        out.extend(p)
    out.append(0)
    if len(out) > 255:
        raise ValueError("DNS name exceeds 255 bytes")
    return bytes(out)


def _decode_dns_name(packet: bytes, offset: int) -> tuple[str, int]:
    labels: list[str] = []
    jumped = False
    orig_next = offset
    seen: set[int] = set()
    while offset < len(packet):
        if len(seen) > 16 or len(labels) > 127:
            return "", len(packet)
        length = packet[offset]
        if length == 0:
            offset += 1
            if not jumped:
                orig_next = offset
            break
        if (length & 0xC0) == 0xC0:
            if offset + 1 >= len(packet):
                return "", len(packet)
            ptr = ((length & 0x3F) << 8) | packet[offset + 1]
            if ptr >= offset or ptr in seen:
                return "", len(packet)
            seen.add(ptr)
            if not jumped:
                orig_next = offset + 2
            offset = ptr
            jumped = True
        else:
            offset += 1
            if length > 63 or offset + length > len(packet):
                return "", len(packet)
            labels.append(packet[offset : offset + length].decode("utf-8", errors="replace"))
            offset += length
            if not jumped:
                orig_next = offset
    else:
        return "", len(packet)
    return ".".join(labels), orig_next


def encode_mdns_query(service: str = BHMS_SERVICE_TYPE, *, query_id: int = 0) -> bytes:
    """Build a standard RFC 6762 PTR query packet for ``_bhms._tcp.local``."""
    return _question(service, 12, query_id)


def _question(name: str, kind: int, query_id: int) -> bytes:
    header = struct.pack("!HHHHHH", query_id, 0, 1, 0, 0, 0)
    return header + _encode_dns_name(name) + struct.pack("!HH", kind, 1)


def encode_mdns_announcement(
    instance_name: str,
    host: str,
    port: int,
    txt: dict[str, str],
    *,
    service: str = BHMS_SERVICE_TYPE,
    ttl: int = 120,
    legacy_query: tuple[int, bytes] | None = None,
) -> bytes:
    """Build an RFC 6762/6763 unsolicited mDNS response announcing a BHMS server (PTR + SRV + TXT)."""
    fq_inst = f"{instance_name}.{service}"
    host_fq = host if host.endswith(".local") else f"{host}.local"
    # RFC 6762 §6.7. A one-shot querier receives a conventional short-lived unicast reply.
    tid, question = legacy_query or (0, b"")
    if legacy_query:
        ttl = min(ttl, 10)
    unique = 1 if legacy_query else 0x8001
    header = struct.pack("!HHHHHH", tid, 0x8400, int(bool(question)), 3, 0, 0) + question
    # PTR record
    ptr_rdata = _encode_dns_name(fq_inst)
    ptr_rr = _encode_dns_name(service) + struct.pack("!HHIH", 12, 1, ttl, len(ptr_rdata)) + ptr_rdata
    # SRV record
    srv_rdata = struct.pack("!HHH", 0, 0, port) + _encode_dns_name(host_fq)
    srv_rr = _encode_dns_name(fq_inst) + struct.pack("!HHIH", 33, unique, ttl, len(srv_rdata)) + srv_rdata
    # TXT record
    txt_chunks = bytearray()
    for k, v in sorted(txt.items()):
        kv = f"{k}={v}".encode("utf-8")[:255]
        txt_chunks.append(len(kv))
        txt_chunks.extend(kv)
    if not txt_chunks:
        txt_chunks.append(0)
    txt_rr = _encode_dns_name(fq_inst) + struct.pack("!HHIH", 16, unique, ttl, len(txt_chunks)) + bytes(txt_chunks)
    return header + ptr_rr + srv_rr + txt_rr


def _records(packet: bytes, pointers: set[str] | None = None) -> list[dict[str, Any]]:
    """Parse a whole response before admitting any of its records, including partial answers."""
    if len(packet) < 12:
        return []
    _tid, flags, qdcount, ancount, nscount, arcount = struct.unpack("!HHHHHH", packet[:12])
    if (flags & 0x8000) == 0 or flags & 0x7a0f or qdcount > 32 or ancount + nscount + arcount > 128:
        return []  # query, not response
    off = 12
    for _ in range(qdcount):
        _, off = _decode_dns_name(packet, off)
        off += 4
        if off > len(packet):
            return []
    srvs: dict[str, tuple[str, int]] = {}
    lifetimes: dict[str, int] = {}
    txts: dict[str, dict[str, str]] = {}
    for _ in range(ancount + nscount + arcount):
        if off >= len(packet):
            return []
        name, off = _decode_dns_name(packet, off)
        if off + 10 > len(packet):
            return []
        rtype, _rclass, _ttl, rdlen = struct.unpack("!HHIH", packet[off : off + 10])
        off += 10
        rdata_start = off
        rdata_end = off + rdlen
        if rdata_end > len(packet):
            return []
        if _rclass & 0x7fff != 1:
            off = rdata_end
            continue
        # The assembled endpoint is only valid while all of its component records are valid.
        if rtype == 12 and name.lower() == BHMS_SERVICE_TYPE:
            inst, end = _decode_dns_name(packet, rdata_start)
            if not inst or end != rdata_end:
                return []
            if pointers is not None:
                pointers.add(inst)
            lifetimes[inst] = min(_ttl, lifetimes.get(inst, _ttl))
        if rtype in (33, 16):
            lifetimes[name] = min(_ttl, lifetimes.get(name, _ttl))
        if rtype == 33:  # SRV
            if rdata_start + 6 > rdata_end:
                return []
            _prio, _weight, port = struct.unpack("!HHH", packet[rdata_start : rdata_start + 6])
            target, end = _decode_dns_name(packet, rdata_start + 6)
            if not target or end != rdata_end or not port:
                return []
            if name in srvs and srvs[name] != (target, port):
                return []
            srvs[name] = (target, port)
        elif rtype == 16:  # TXT
            pos = rdata_start
            kv: dict[str, str] = {}
            while pos < rdata_end:
                ln = packet[pos]
                pos += 1
                if pos + ln > rdata_end:
                    return []
                item = packet[pos : pos + ln].decode("utf-8", errors="replace")
                pos += ln
                if "=" in item:
                    k, v = item.split("=", 1)
                    if k in kv and kv[k] != v:
                        return []
                    kv[k] = v
            if name in txts and txts[name] != kv:
                return []
            txts[name] = kv
        off = rdata_end
    out: list[dict[str, Any]] = []
    for inst, ttl in lifetimes.items():
        if not inst.lower().endswith("." + BHMS_SERVICE_TYPE):
            continue
        record = {"instance": inst, "ttl": ttl}
        if inst in srvs:
            record["host"], record["port"] = srvs[inst]
        if inst in txts:
            record["txt"] = txts[inst]
        out.append(record)
    return out


def decode_mdns_packet(packet: bytes, *, include_goodbyes: bool = False) -> list[dict[str, Any]]:
    """Parse a single mDNS packet without retaining anything between calls."""
    return [{"txt": {}, **rec} for rec in _records(packet) if "port" in rec and (rec["ttl"] or include_goodbyes)]


class _Answers:
    """One scan on one interface. Never associate a key with another peer's endpoint."""

    def __init__(self) -> None:
        self.pending: dict[tuple[tuple[Any, ...], str], dict[str, Any] | None] = {}
        self.complete: dict[tuple[tuple[Any, ...], str], list[dict[str, Any]]] = {}
        self.advertised: set[tuple[tuple[Any, ...], str]] = set()

    def add(self, packet: bytes, peer: tuple[Any, ...], now: float, *, expected: str | None = None) -> None:
        pointers: set[str] = set()
        for rec in _records(packet, pointers):
            key = peer, rec["instance"]
            if expected is not None and (rec["instance"] != expected or key not in self.advertised):
                continue
            if key not in self.pending:
                if len(self.pending) >= 256:
                    continue
                self.pending[key] = {"instance": rec["instance"]}
            if rec["instance"] in pointers:
                self.advertised.add(key)
            expires = now + rec.pop("ttl")
            if "port" in rec and "txt" in rec:
                # Preserve independent, self-contained claims. A second key must still
                # reach the gateway's identity conflict check even when names collide.
                self.complete.setdefault(key, []).append({**rec, "expires": expires})
            old = self.pending[key]
            if old is None:
                continue
            # SRV and TXT must each be unambiguous. Never pick a winner by arrival order.
            if any(k in old and k in rec and old[k] != rec[k] for k in ("host", "port", "txt")):
                self.pending[key] = None
                continue
            old["expires"] = min(old.get("expires", expires), expires)
            old.update(rec)

    def missing(self, now: float) -> list[tuple[str, int]]:
        """Resolve only live BHMS pointers. Never ask about a host supplied in SRV or TXT."""
        questions: dict[tuple[str, int], None] = {}
        for key, rec in self.pending.items():
            if rec is None or key not in self.advertised or rec["expires"] <= now:
                continue
            name = key[1]
            instance = name[:-len(BHMS_SERVICE_TYPE) - 1]
            if (not 1 <= len(instance.encode()) <= 63 or "" in instance.split(".")
                    or any(ord(c) < 32 or c == "\ufffd" for c in instance)):
                continue
            for field, kind in (("port", 33), ("txt", 16)):
                if field not in rec:
                    questions[name, kind] = None
                    if len(questions) == 32:
                        return list(questions)
        return list(questions)

    def resolved(self, now: float) -> list[tuple[dict[str, Any], tuple[Any, ...]]]:
        out = []
        for key, rec in self.pending.items():
            claims = self.complete.get(key, []) if rec is None else [rec]
            for claim in claims:
                if "port" not in claim or "txt" not in claim:
                    continue
                item = claim.copy()
                item["ttl"] = max(0, item.pop("expires") - now)
                out.append((item, key[0]))
        return out


def interfaces(ipv4: tuple[str, ...], ipv6: tuple[str, ...]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Validate the operator's source addresses (IPv4) and local interface names (IPv6)."""
    for names in (ipv4, ipv6):
        if (not isinstance(names, (list, tuple)) or len(names) > 16
                or any(not isinstance(n, str) for n in names) or len(set(names)) != len(names)):
            raise ValueError("expected a list of up to 16 distinct interfaces per family")
    for addr in ipv4:
        if ipaddress.IPv4Address(addr).is_multicast or addr == "255.255.255.255":
            raise ValueError("expected local IPv4 addresses")
    if any(not re.fullmatch(r"[A-Za-z0-9_.-]{1,63}", n) for n in ipv6):
        raise ValueError("expected local IPv6 interface names")
    if not ipv4 and not ipv6:
        return ("0.0.0.0",), ()
    return tuple(ipv4), tuple(ipv6)


def endpoint(peer: tuple[Any, ...], port: int) -> str:
    """Use the numeric responder address and the receiving link for scoped IPv6."""
    address = ipaddress.ip_address(peer[0])
    if address.is_multicast or address.is_unspecified:
        raise ValueError("invalid mDNS source")
    if address.version == 4:
        return f"wss://{address}:{port}"
    zone = ""
    if address.is_link_local:
        if len(peer) < 4 or not peer[3]:
            raise ValueError("link-local IPv6 requires an interface")
        zone = "%25" + socket.if_indextoname(peer[3])
    return f"wss://[{address}{zone}]:{port}"


@dataclass(frozen=True)
class _Link:
    family: int
    group: str
    port: int
    interface: str

    @property
    def multicast(self) -> bool:
        return ipaddress.ip_address(self.group).is_multicast

    @property
    def index(self) -> int:
        return socket.if_nametoindex(self.interface) if self.family == socket.AF_INET6 else 0

    @property
    def destination(self) -> tuple[Any, ...]:
        if self.family == socket.AF_INET6:
            return self.group, self.port, 0, self.index if self.multicast else 0
        return self.group, self.port

    def configure(self, sock: socket.socket, *, listener: bool) -> None:
        sock.setblocking(False)
        v6 = self.family == socket.AF_INET6
        if v6:
            sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        if listener:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((("::" if v6 else "") if self.multicast else self.group, self.port))
        elif not v6:
            sock.bind((self.interface, 0))
        if v6:
            sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_MULTICAST_IF, self.index)
            sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_MULTICAST_HOPS, 255)
            if self.multicast and listener:
                member = socket.inet_pton(socket.AF_INET6, self.group) + struct.pack("@I", self.index)
                sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_JOIN_GROUP, member)
        else:
            local = socket.inet_aton(self.interface)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, local)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
            if self.multicast and listener:
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, socket.inet_aton(self.group) + local)


def _links(ipv4: tuple[str, ...], ipv6: tuple[str, ...], group4: str, group6: str, port: int) -> list[_Link]:
    ipv4, ipv6 = interfaces(ipv4, ipv6)
    return ([_Link(socket.AF_INET, group4, port, addr) for addr in ipv4]
            + [_Link(socket.AF_INET6, group6, port, name) for name in ipv6])


async def scan(ipv4: tuple[str, ...], ipv6: tuple[str, ...], group4: str, group6: str, port: int,
               receive: Callable[[bytes, tuple[Any, ...]], None] | None = None) -> list[tuple[dict[str, Any], tuple[Any, ...]]]:
    """Resolve answers per link and query. An optional raw packet callback bypasses assembly."""
    loop = asyncio.get_running_loop()
    answers = []

    async def query(link: _Link) -> None:
        with socket.socket(link.family, socket.SOCK_DGRAM) as sock:
            link.configure(sock, listener=False)
            parts = _Answers()
            tid, *extra_ids = secrets.SystemRandom().sample(range(1, 65536), 33)
            request = encode_mdns_query(query_id=tid)
            await loop.sock_sendto(sock, request, link.destination)
            until = loop.time() + 0.5
            remaining = 128
            requests: dict[bytes, str | None] = {request[:2]: None}

            async def collect(deadline: float) -> None:
                nonlocal remaining
                with contextlib.suppress(TimeoutError):
                    async with asyncio.timeout_at(deadline):
                        while remaining and loop.time() < deadline:
                            packet, peer = await loop.sock_recvfrom(sock, 9000)
                            remaining -= 1
                            if peer[1] == port and packet[:2] in requests:
                                if receive is not None:
                                    receive(packet, peer)
                                else:
                                    parts.add(packet, peer, loop.time(), expected=requests[packet[:2]])

            if receive is None:
                # Give bundled answers time to arrive. Resolve missing records once, on
                # the same configured link, without extending the scan or following hosts.
                await collect(until - 0.3)
                if remaining:
                    for (name, kind), qid in zip(parts.missing(loop.time()), extra_ids):
                        packet = _question(name, kind, qid)
                        requests[packet[:2]] = name
                        with contextlib.suppress(OSError, TimeoutError):
                            async with asyncio.timeout_at(until):
                                await loop.sock_sendto(sock, packet, link.destination)
            await collect(until)
            answers.append(parts)

    results = await asyncio.gather(*(query(link) for link in _links(ipv4, ipv6, group4, group6, port)),
                                   return_exceptions=True)
    for result in results:
        if isinstance(result, BaseException) and not isinstance(result, OSError):
            raise result
    if all(isinstance(result, OSError) for result in results):
        raise OSError("no configured mDNS link is available")
    now = loop.time()
    return [result for parts in answers for result in parts.resolved(now)]


@contextlib.asynccontextmanager
async def respond(instance: str, host: str, port: int, txt: dict[str, str],
                  ipv4: tuple[str, ...], ipv6: tuple[str, ...], group4: str, group6: str,
                  service_port: int) -> AsyncIterator[None]:
    response = encode_mdns_announcement(instance, host, port, txt)
    loop = asyncio.get_running_loop()

    async def answer(sock: socket.socket, link: _Link) -> None:
        while True:
            data, peer = await loop.sock_recvfrom(sock, 4096)
            if len(data) < 12:
                continue
            tid, flags, questions = struct.unpack_from("!HHH", data)
            if flags & 0x8000 or questions != 1:
                continue
            name, offset = _decode_dns_name(data, 12)
            if offset + 4 > len(data):
                continue
            kind, cls = struct.unpack_from("!HH", data, offset)
            browse = kind == 12 and name.lower() == BHMS_SERVICE_TYPE
            resolve = kind in (33, 16) and name.lower() == f"{instance}.{BHMS_SERVICE_TYPE}".lower()
            if not (browse or resolve) or cls & 0x7fff != 1:
                continue
            legacy = peer[1] != service_port
            dest = peer if legacy or cls & 0x8000 else link.destination
            packet = response
            if legacy:
                packet = encode_mdns_announcement(instance, host, port, txt, legacy_query=(tid, data[12:offset + 4]))
            with contextlib.suppress(OSError):
                await loop.sock_sendto(sock, packet, dest)

    with contextlib.ExitStack() as stack:
        bound = []
        for link in _links(ipv4, ipv6, group4, group6, service_port):
            sock = stack.enter_context(socket.socket(link.family, socket.SOCK_DGRAM))
            link.configure(sock, listener=True)
            bound.append((sock, link))
        tasks = [asyncio.create_task(answer(s, link), name="bhms-mdns-responder") for s, link in bound]
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
