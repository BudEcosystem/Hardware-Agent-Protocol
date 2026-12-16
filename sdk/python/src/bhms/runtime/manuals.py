"""First-class BHMS Agent Manuals (v0.4: ``manuals/toc`` and ``manuals/read``).

Every BHMS server, Gateway workcell, and individual device exposes a progressive, chapter-indexed
operator manual designed specifically for AI agents:

* **Layer A (``enforced_constraints``, ``source="machine-synthesized"``):** Generated live from the
  authenticated principal's real scopes, narrowed bounds, remaining cumulative budgets, lease
  requirements, ``requiresFresh`` preconditions, ``safety``/``stop``, and ``topology`` coupling.
  It can never drift out of date or be spoofed by untrusted text.
* **Layer B (Authored chapters: ``overview``, ``startup``, ``workflows``, ``troubleshooting``,
  ``shutdown_and_stop``, plus custom chapters):** Parsed from structured dicts or plain Markdown
  (including ``.manual.md`` sidecars for ``BHMS-Compact`` MCUs with zero MCU RAM overhead), pinned
  to ``schemaDigest`` (auto-flagged ``stale: true`` on drift), cross-checked against real actions/
  properties/programs, and filtered to hide unauthorized actions (BHMS-DEV-010).
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from bhms.protocol.errors import BhmsError

STANDARD_CHAPTERS = (
    "enforced_constraints",
    "overview",
    "startup",
    "workflows",
    "operating_procedures",
    "troubleshooting",
    "shutdown_and_stop",
    "recovery_and_rearm",
)
PROVENANCES = ("operator-commissioned", "vendor-signed", "server-declared")
DEVICE_MD_FORMAT = "device.md/1.0"

_HEADING_RE = re.compile(r"^##\s+(.+?)\s*$")
_BLOCK_OPEN_RE = re.compile(r"^\s*<!--\s*bhms:block\s+([^>]*?)-->\s*$")
_BLOCK_CLOSE_RE = re.compile(r"^\s*<!--\s*/bhms:block\s*-->\s*$")
_FRONTMATTER_RE = re.compile(r"^---\r?\n(.*?)\r?\n---\r?\n?", re.DOTALL)


def _slugify_heading(raw: str) -> tuple[str, str]:
    """Turn ``## Startup — Pre-flight`` or ``## Startup Procedure`` into ``(section_id, display_title)``."""
    cleaned = raw.strip()
    if " — " in cleaned or " - " in cleaned or ": " in cleaned:
        sep_match = re.match(r"^([A-Za-z0-9_ .-]+?)\s*(?:—|:|-)\s*(.+)$", cleaned)
        if sep_match:
            left, right = sep_match.group(1).strip(), sep_match.group(2).strip()
            slug = re.sub(r"[^a-z0-9]+", "_", left.lower()).strip("_")
            if slug:
                return slug, right
    slug = re.sub(r"[^a-z0-9]+", "_", cleaned.lower()).strip("_") or "section"
    title = cleaned if (" " in cleaned or any(c.isupper() for c in cleaned)) else slug.replace("_", " ").title()
    return slug, title


def _parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Parse optional YAML front-matter at the start of a ``device.md`` file (stdlib-only safe subset)."""
    m = _FRONTMATTER_RE.match(text)
    if not m:
        return {}, text
    body = text[m.end():]
    meta: dict[str, Any] = {}
    current_list_key: str | None = None
    for raw_line in m.group(1).splitlines():
        line = raw_line.rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line.startswith(("  - ", "- ")) and current_list_key is not None:
            val = line.split("- ", 1)[1].strip().strip("'\"")
            meta.setdefault(current_list_key, []).append(val)
            continue
        current_list_key = None
        if ":" not in line:
            continue
        key, _, rest = line.partition(":")
        key = key.strip()
        val_s = rest.strip()
        if not val_s:
            meta[key] = []
            current_list_key = key
            continue
        if val_s.startswith("[") and val_s.endswith("]"):
            inner = val_s[1:-1].strip()
            meta[key] = [x.strip().strip("'\"") for x in inner.split(",") if x.strip()] if inner else []
        elif val_s.lower() in ("true", "false"):
            meta[key] = val_s.lower() == "true"
        elif re.fullmatch(r"-?\d+", val_s):
            meta[key] = int(val_s)
        else:
            meta[key] = val_s.strip("'\"")
    return meta, body


def _est_tokens(text: str) -> int:
    return max(1, (len(text) + 3) // 4)


def _first_line_summary(text: str, limit: int = 160) -> str:
    for raw in text.splitlines():
        line = raw.strip().lstrip("-*#> ").strip()
        if line:
            return line if len(line) <= limit else line[: limit - 1] + "…"
    return ""


@dataclass
class ManualSection:
    id: str
    title: str
    content: str
    source: str = "authored"  # "machine-synthesized" | "authored"
    summary: str = ""
    references: dict[str, list[str]] = field(default_factory=dict)

    def toc_entry(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "source": self.source,
            "tokensEst": _est_tokens(self.content),
            "summary": self.summary or _first_line_summary(self.content),
        }

    def wire(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id,
            "title": self.title,
            "source": self.source,
            "tokensEst": _est_tokens(self.content),
            "content": self.content,
        }
        if self.references:
            out["references"] = {k: list(v) for k, v in self.references.items() if v}
        return out


@dataclass
class ManualDocument:
    title: str
    sections: dict[str, ManualSection] = field(default_factory=dict)
    provenance: str = "server-declared"
    pinned_schema_digest: str | None = None
    signature: str | None = None
    ttl_ms: int = 60_000
    cache_scope: str = "private"
    format: str | None = None
    frontmatter: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_markdown(cls, text: str, *, title: str | None = None,
                      provenance: str = "operator-commissioned",
                      pinned_schema_digest: str | None = None) -> ManualDocument:
        """Parse a Markdown manual (legacy or standardized ``device.md/1.0`` with YAML front-matter)."""
        fm, body_text = _parse_frontmatter(text)
        fmt = str(fm["bhmsManual"]) if isinstance(fm.get("bhmsManual"), str) else None
        doc_title = title or (str(fm["title"]) if isinstance(fm.get("title"), str) else "BHMS Agent Manual")
        eff_prov = str(fm["provenance"]) if isinstance(fm.get("provenance"), str) and fm["provenance"] in PROVENANCES else provenance
        eff_pin = pinned_schema_digest or (str(fm["pinnedSchemaDigest"]) if isinstance(fm.get("pinnedSchemaDigest"), str) else None)
        eff_ttl = int(fm["ttlMs"]) if isinstance(fm.get("ttlMs"), int) and fm["ttlMs"] > 0 else 60_000
        eff_scope = str(fm["cacheScope"]) if fm.get("cacheScope") in ("private", "public", "none") else "private"
        has_explicit_title = bool(title or isinstance(fm.get("title"), str))

        sections: dict[str, ManualSection] = {}
        cur_id: str | None = None
        cur_title = ""
        buf: list[str] = []

        def _flush() -> None:
            if cur_id is not None:
                body = "\n".join(buf).strip()
                sections[cur_id] = ManualSection(
                    id=cur_id,
                    title=cur_title or cur_id.replace("_", " ").title(),
                    content=body,
                    source="authored",
                )

        in_fence = False
        for line in body_text.splitlines():
            stripped = line.strip()
            if stripped.startswith("```"):
                in_fence = not in_fence
            if not in_fence and line.startswith("# ") and not has_explicit_title and cur_id is None:
                doc_title = line[2:].strip()
                continue
            m = _HEADING_RE.match(stripped) if not in_fence else None
            if m:
                _flush()
                cur_id, cur_title = _slugify_heading(m.group(1))
                buf = []
            elif cur_id is not None:
                buf.append(line)
            elif stripped:
                cur_id = "overview"
                cur_title = "System Overview"
                buf = [line]
        _flush()
        return cls(
            title=doc_title,
            sections=sections,
            provenance=eff_prov,
            pinned_schema_digest=eff_pin,
            ttl_ms=eff_ttl,
            cache_scope=eff_scope,
            format=fmt,
            frontmatter=fm,
        )

    @classmethod
    def from_file(cls, path: str | os.PathLike[str], *, provenance: str = "operator-commissioned",
                  pinned_schema_digest: str | None = None) -> ManualDocument:
        p = Path(path)
        return cls.from_markdown(p.read_text(encoding="utf-8"), provenance=provenance,
                                 pinned_schema_digest=pinned_schema_digest)


def synthesize_device_constraints(
    description: dict[str, Any],
    *,
    principal_id: str | None = None,
    scopes: tuple[str, ...] | list[str] = (),
    budgets: list[dict[str, Any]] | None = None,
    topology: dict[str, Any] | None = None,
) -> ManualSection:
    """Generate the authoritative, live ``enforced_constraints`` chapter directly from policy & description."""
    did = description.get("deviceId", "<device>")
    lines: list[str] = [
        f"Target: `{did}` (kind={description.get('deviceKind', 'native')}, digest={description.get('digest', 'n/a')})",
    ]
    if principal_id:
        lines.append(f"Caller principal: `{principal_id}`; scopes: {', '.join(scopes) or 'none'}")
    resources = description.get("resources") or []
    if resources:
        lines.append(f"Exclusive resources: {', '.join(resources)}")

    actions = description.get("actions") or {}
    if actions:
        lines.append("Allowed actions & enforced bounds:")
        for aname, aspec in sorted(actions.items()):
            eff = aspec.get("effect", "none")
            lease = "lease=REQUIRED" if aspec.get("requiresLease") else "lease=optional"
            max_d = aspec.get("maxDurationMs", "?")
            on_ll = aspec.get("onLeaseLoss", "finish")
            bounds_desc: list[str] = []
            for pname, pschema in ((aspec.get("input") or {}).get("properties") or {}).items():
                unit = pschema.get("x-bhms-unit", "")
                frame = pschema.get("x-bhms-frame", "")
                lo = pschema.get("minimum")
                hi = pschema.get("maximum")
                ex_lo = pschema.get("exclusiveMinimum")
                ex_hi = pschema.get("exclusiveMaximum")
                mult = pschema.get("multipleOf")
                parts: list[str] = []
                if lo is not None or hi is not None or ex_lo is not None or ex_hi is not None:
                    l_br, l_val = ("(", ex_lo) if ex_lo is not None else ("[", lo)
                    r_br, r_val = (")", ex_hi) if ex_hi is not None else ("]", hi)
                    parts.append(f"{l_br}{l_val}..{r_val}{r_br}")
                if mult is not None:
                    parts.append(f"step={mult}")
                if "enum" in pschema:
                    vals = pschema["enum"]
                    extra = f" (+{len(vals) - 6} more)" if len(vals) > 6 else ""
                    parts.append(f"enum={vals[:6]}{extra}")
                if unit:
                    parts.append(f"unit={unit}")
                if frame:
                    parts.append(f"frame={frame}")
                if parts:
                    bounds_desc.append(f"{pname}: {' '.join(parts)}")
            req_fresh = aspec.get("requiresFresh") or []
            fresh_txt = ("; requiresFresh=" + ", ".join(
                f"{r.get('deviceId') + '/' if r.get('deviceId') else ''}{r['property']}<={r['maxAgeMs']}ms"
                for r in req_fresh
            )) if req_fresh else ""
            lines.append(
                f"- `{aname}`: effect={eff}, {lease}, maxDuration={max_d}ms, onLeaseLoss={on_ll}"
                + (f", bounds=({'; '.join(bounds_desc)})" if bounds_desc else "")
                + fresh_txt
            )
    else:
        lines.append("Allowed native actions: none (passive/read-only or mediated device).")

    if budgets:
        lines.append("Active cumulative budgets:")
        for b in budgets:
            lines.append(
                f"- `{b.get('id', '?')}` on `{b.get('action', '*')}` ({b.get('quantity', '')}): "
                f"{b.get('remaining')} {b.get('unit', '')} remaining of {b.get('total')} {b.get('unit', '')}"
            )

    safety = description.get("safety") or {}
    lines.append(
        f"Safety/Stop: stop={safety.get('stop', 'unsupported')} (evidence={safety.get('stopEvidence', 'none')}, "
        f"maxDuration={safety.get('stopMaxDurationMs', 'n/a')}ms); onDisconnect={safety.get('onDisconnect', 'unknown')}."
    )
    topo = topology or description.get("topology") or {}
    if topo:
        for edge in ("exclusiveWith", "partOf", "operates", "operatedBy", "observes", "stopCoupledWith"):
            if topo.get(edge):
                lines.append(f"Topology `{edge}`: {topo[edge]}")
    mediation = description.get("mediation") or {}
    if mediation:
        if mediation.get("operatedBy"):
            ops = [o.get("deviceId") for o in mediation["operatedBy"] if isinstance(o, dict)]
            lines.append(f"Mediated/operated by: {', '.join(str(x) for x in ops)}")
        if mediation.get("observedBy"):
            obs = [o.get("deviceId") for o in mediation["observedBy"] if isinstance(o, dict)]
            lines.append(f"Observed/verified by: {', '.join(str(x) for x in obs)}")

    return ManualSection(
        id="enforced_constraints",
        title="Enforced Policy, Bounds & Safety Constraints (Live)",
        content="\n".join(lines),
        source="machine-synthesized",
        summary="Authoritative live scopes, narrowed bounds, remaining budgets, leases, and safety coupling.",
    )


def synthesize_auto_device_chapters(description: dict[str, Any]) -> dict[str, ManualSection]:
    """Fallback auto-generated chapters so even zero-prose servers still offer a useful Agent Manual."""
    did = description.get("deviceId", "<device>")
    name = description.get("name", did)
    props = sorted((description.get("properties") or {}).keys())
    acts = sorted((description.get("actions") or {}).keys())
    streams = sorted((description.get("streams") or {}).keys())
    safety = description.get("safety") or {}

    overview_lines = [
        f"{name} (`{did}`): {description.get('description', 'BHMS hardware device.')}",
        f"Capabilities: {', '.join(description.get('capabilities') or []) or 'none'}.",
        f"Properties ({len(props)}): {', '.join(props) or 'none'}.",
        f"Actions ({len(acts)}): {', '.join(acts) or 'none'}.",
    ]
    if streams:
        overview_lines.append(f"Streams ({len(streams)}): {', '.join(streams)}.")

    stop_lines = [
        f"Calling `stop` on `{did}`: stop={safety.get('stop', 'unsupported')} "
        f"(evidence={safety.get('stopEvidence', 'none')}, onDisconnect={safety.get('onDisconnect', 'unknown')}).",
        safety.get("summary") or "Use bhms_stop immediately on unexpected physical behavior, then inspect state via bhms_read.",
    ]
    return {
        "overview": ManualSection("overview", "System Overview", "\n".join(overview_lines), source="machine-synthesized"),
        "shutdown_and_stop": ManualSection("shutdown_and_stop", "Shutdown & Stop Behavior",
                                           "\n".join(stop_lines), source="machine-synthesized"),
    }


def synthesize_server_constraints(
    server_name: str,
    devices: list[dict[str, Any]],
    *,
    principal_id: str | None = None,
    scopes: tuple[str, ...] | list[str] = (),
    budgets: list[dict[str, Any]] | None = None,
    topology: dict[str, Any] | None = None,
) -> ManualSection:
    lines = [
        f"Server/System: `{server_name}` exposing {len(devices)} visible device(s).",
    ]
    if principal_id:
        lines.append(f"Caller principal: `{principal_id}`; scopes: {', '.join(scopes) or 'none'}")
    for d in devices[:40]:
        did = d.get("deviceId", "?")
        kind = d.get("deviceKind", "native")
        st = d.get("status", "unknown")
        lines.append(f"- `{did}` ({kind}, {st}): {d.get('name', did)}")
    if len(devices) > 40:
        lines.append(f"... and {len(devices) - 40} more visible device(s) (use devices/list or bhms_find to browse all).")
    if budgets:
        lines.append("Principal cumulative budgets:")
        for b in budgets:
            lines.append(
                f"- `{b.get('id', '?')}` on `{b.get('action', '*')}`: "
                f"{b.get('remaining')} / {b.get('total')} {b.get('unit', '')}"
            )
    if topology:
        for edge in ("exclusiveWith", "operates", "observes", "stopCoupledWith"):
            if topology.get(edge):
                lines.append(f"System topology `{edge}`: {topology[edge]}")
    return ManualSection(
        id="enforced_constraints",
        title="System Policy, Visible Devices & Coupling (Live)",
        content="\n".join(lines),
        source="machine-synthesized",
        summary="Live system-wide principal scopes, visible devices, budgets, and physical coupling.",
    )


def _filter_section_for_scope(section: ManualSection, allowed_actions: set[str] | None,
                              all_actions: set[str] | None) -> ManualSection:
    """Filter authored blocks/action references mentioning unauthorized actions without breaking plain prose (BHMS-DEV-010)."""
    if section.source == "machine-synthesized" or allowed_actions is None or all_actions is None:
        return section
    forbidden = all_actions - allowed_actions
    if not forbidden:
        return section
    # Match explicit code/call syntax (backticked action, action(...), /action), or snake_case identifier names.
    call_patterns = [
        re.compile(
            rf"(?:`{re.escape(act)}(?:\([^`]*\))?`|\b{re.escape(act)}\s*\(|/{re.escape(act)}\b"
            + (rf"|\b{re.escape(act)}\b" if "_" in act else "")
            + ")"
        )
        for act in forbidden
    ]
    kept_lines: list[str] = []
    skip_block = False
    for line in section.content.splitlines():
        m_open = _BLOCK_OPEN_RE.match(line)
        if m_open:
            attrs = m_open.group(1)
            m_acts = re.search(r"actions\s*=\s*\[([^\]]*)\]", attrs)
            if m_acts:
                req = {a.strip().strip("'\"") for a in m_acts.group(1).split(",") if a.strip()}
                if req & forbidden:
                    skip_block = True
            continue
        if _BLOCK_CLOSE_RE.match(line):
            skip_block = False
            continue
        if skip_block:
            continue
        if any(pat.search(line) for pat in call_patterns):
            continue
        kept_lines.append(line)
    refs = dict(section.references)
    if "actions" in refs:
        refs["actions"] = [a for a in refs["actions"] if a in allowed_actions]
    return ManualSection(
        id=section.id,
        title=section.title,
        content="\n".join(kept_lines).strip(),
        source=section.source,
        summary=section.summary,
        references=refs,
    )


def render_device_md(description: dict[str, Any]) -> str:
    """Render a starter standardized ``device.md/1.0`` Agent Manual from a ``DeviceDescription``."""
    did = description.get("deviceId", "device")
    name = description.get("name", did)
    schema_dig = description.get("schemaDigest") or description.get("digest") or ""
    caps = list(description.get("capabilities") or [])
    resources = list(description.get("resources") or [])
    safety = description.get("safety") or {}
    props = description.get("properties") or {}
    acts = description.get("actions") or {}
    has_hazard = any(a.get("effect") == "hazardous" for a in acts.values())
    safety_tier = "hazardous" if has_hazard else ("actuated" if acts else "sensor")

    lines = [
        "---",
        f"bhmsManual: {DEVICE_MD_FORMAT}",
        f"deviceId: {did}",
        f"title: \"{name} — Agent Operator Manual\"",
        "provenance: operator-commissioned",
    ]
    if schema_dig:
        lines.append(f"pinnedSchemaDigest: {schema_dig}")
    lines.extend([
        f"safetyTier: {safety_tier}",
        f"capabilities: [{', '.join(caps)}]",
        f"resources: [{', '.join(resources)}]",
        "---",
        "",
        f"# {name} (`{did}`)",
        "",
        "## overview",
        description.get("description") or f"BHMS device `{did}`.",
        "",
        f"- **Device Kind:** `{description.get('deviceKind', 'native')}`",
        f"- **Capabilities:** {', '.join(f'`{c}`' for c in caps) or 'none'}",
        f"- **Exclusive Resources:** {', '.join(f'`{r}`' for r in resources) or 'none'}",
        "",
        "### Properties",
    ])
    if props:
        for pname, pspec in sorted(props.items()):
            unit = (pspec.get("schema") or {}).get("x-bhms-unit", "")
            u_txt = f" (`{unit}`)" if unit else ""
            lines.append(
                f"- `{pname}`{u_txt}: evidence=`{pspec.get('evidence', 'reported')}`, "
                f"readEffect=`{pspec.get('readEffect', 'none')}` — {pspec.get('description', '')}"
            )
    else:
        lines.append("- None.")

    lines.extend(["", "## startup", "1. Verify device reachability and read baseline properties with `bhms_read`."])
    if any(a.get("requiresLease") for a in acts.values()):
        lines.append(f"2. Acquire a lease on `{', '.join(resources)}` before calling leased actions.")
    lines.append("3. Confirm `enforced_constraints` matches your operational envelope before actuating.")

    lines.extend(["", "## workflows"])
    if acts:
        for aname, aspec in sorted(acts.items()):
            lines.append(f"<!-- bhms:block actions=[{aname}] -->")
            lines.append(f"- **`{aname}`** (`effect={aspec.get('effect')}`, `idempotency={aspec.get('idempotency')}`, "
                         f"`requiresLease={aspec.get('requiresLease')}`, `maxDurationMs={aspec.get('maxDurationMs')}`): "
                         f"{aspec.get('description', '')}")
            lines.append("<!-- /bhms:block -->")
    else:
        lines.append("- Read-only device: inspect properties via `bhms_read` or subscribe via `subscriptions/listen`.")

    lines.extend([
        "",
        "## troubleshooting",
        "- `STALE`: re-describe the device (`bhms_describe`) or re-read required fresh properties before retrying.",
        "- `LEASE_CONFLICT` / `LEASE_REQUIRED`: check active leases, wait or acquire the required resources cleanly.",
        "- `unknown` operation outcome: inspect hardware properties via `bhms_read` and reconcile before repeating any non-idempotent command.",
        "",
        "## shutdown_and_stop",
        f"- **Stop Support:** `{safety.get('stop', 'unsupported')}` (evidence=`{safety.get('stopEvidence', 'none')}`, "
        f"maxDurationMs=`{safety.get('stopMaxDurationMs', 'n/a')}`)",
        f"- **On Disconnect:** `{safety.get('onDisconnect', 'unknown')}`",
        f"- **Stop Lockout:** `{bool(safety.get('stopLockout', False))}`",
        f"- **Summary:** {safety.get('summary', 'Call bhms_stop immediately on abnormal physical behavior.')}",
        "",
    ])
    return "\n".join(lines)


def validate_device_md(text: str, description: dict[str, Any] | None = None) -> list[str]:
    """Validate a ``device.md/1.0`` document and return a list of issues (empty list means valid)."""
    issues: list[str] = []
    doc = ManualDocument.from_markdown(text)
    if doc.format != DEVICE_MD_FORMAT:
        issues.append(f"frontmatter missing 'bhmsManual: {DEVICE_MD_FORMAT}'")
    if not doc.frontmatter.get("deviceId"):
        issues.append("frontmatter missing 'deviceId'")
    for req_sec in ("overview", "startup", "workflows", "troubleshooting", "shutdown_and_stop"):
        if req_sec not in doc.sections or not doc.sections[req_sec].content.strip():
            issues.append(f"missing or empty required section '## {req_sec}'")
    if description is not None:
        if doc.frontmatter.get("deviceId") != description.get("deviceId"):
            issues.append(f"deviceId mismatch: manual has {doc.frontmatter.get('deviceId')!r}, device has {description.get('deviceId')!r}")
        cur_schema = description.get("schemaDigest") or description.get("digest")
        if doc.pinned_schema_digest and cur_schema and doc.pinned_schema_digest != cur_schema:
            issues.append(f"pinnedSchemaDigest {doc.pinned_schema_digest} does not match current {cur_schema}")
    return issues


class ManualStore:
    """Stores authored Server and Device Agent Manuals and serves live-merged TOC and chapters."""

    def __init__(self, server_name: str = "bhms") -> None:
        self.server_name = server_name
        self._server_manual: ManualDocument | None = None
        self._device_manuals: dict[str, ManualDocument] = {}

    def set_server_manual(self, manual: ManualDocument | str) -> None:
        if isinstance(manual, str):
            manual = ManualDocument.from_markdown(manual, title=f"{self.server_name} — Agent Manual")
        self._server_manual = manual

    def set_device_manual(self, device_id: str, manual: ManualDocument | str, *,
                          provenance: str = "operator-commissioned",
                          pinned_schema_digest: str | None = None) -> None:
        if isinstance(manual, str):
            manual = ManualDocument.from_markdown(
                manual, title=f"{device_id} — Agent Manual",
                provenance=provenance, pinned_schema_digest=pinned_schema_digest,
            )
        self._device_manuals[device_id] = manual

    def get_device_manual(self, device_id: str) -> ManualDocument | None:
        return self._device_manuals.get(device_id)

    def _build_device_sections(
        self,
        description: dict[str, Any],
        *,
        principal_id: str | None = None,
        scopes: tuple[str, ...] | list[str] = (),
        budgets: list[dict[str, Any]] | None = None,
        topology: dict[str, Any] | None = None,
        all_action_names: set[str] | None = None,
    ) -> tuple[ManualDocument, dict[str, ManualSection], bool]:
        did = description["deviceId"]
        authored = self._device_manuals.get(did)
        live_constraints = synthesize_device_constraints(
            description, principal_id=principal_id, scopes=scopes, budgets=budgets, topology=topology
        )
        auto = synthesize_auto_device_chapters(description)
        sections: dict[str, ManualSection] = {"enforced_constraints": live_constraints}
        allowed = set((description.get("actions") or {}).keys())
        stale = False
        if authored is not None:
            cur_schema = description.get("schemaDigest") or description.get("digest")
            if authored.pinned_schema_digest and cur_schema and authored.pinned_schema_digest != cur_schema:
                stale = True
            for sid, sec in authored.sections.items():
                if sid == "enforced_constraints":
                    continue  # authored text can NEVER replace live machine-synthesized constraints
                sections[sid] = _filter_section_for_scope(sec, allowed, all_action_names)
            for sid, sec in auto.items():
                sections.setdefault(sid, sec)
            doc = authored
        else:
            sections.update(auto)
            doc = ManualDocument(title=f"{description.get('name', did)} — Agent Manual",
                                 provenance="operator-commissioned")
        return doc, sections, stale

    def toc_device(
        self,
        description: dict[str, Any],
        *,
        principal_id: str | None = None,
        scopes: tuple[str, ...] | list[str] = (),
        budgets: list[dict[str, Any]] | None = None,
        topology: dict[str, Any] | None = None,
        all_action_names: set[str] | None = None,
    ) -> dict[str, Any]:
        doc, sections, stale = self._build_device_sections(
            description, principal_id=principal_id, scopes=scopes,
            budgets=budgets, topology=topology, all_action_names=all_action_names,
        )
        ordered = [sections[k] for k in STANDARD_CHAPTERS if k in sections] + [
            sec for k, sec in sections.items() if k not in STANDARD_CHAPTERS
        ]
        out_toc: dict[str, Any] = {
            "target": {"scope": "device", "deviceId": description["deviceId"]},
            "title": doc.title,
            "provenance": doc.provenance,
            "pinnedTo": {
                k: v for k, v in (
                    ("schemaDigest", description.get("schemaDigest") or description.get("digest")),
                    ("effectiveDigest", description.get("effectiveDigest") or description.get("digest")),
                ) if v
            },
            "stale": stale,
            "ttlMs": doc.ttl_ms,
            "cacheScope": doc.cache_scope,
            "sections": [s.toc_entry() for s in ordered],
        }
        if doc.format:
            out_toc["format"] = doc.format
        return out_toc

    def read_device(
        self,
        description: dict[str, Any],
        section_ids: list[str],
        *,
        principal_id: str | None = None,
        scopes: tuple[str, ...] | list[str] = (),
        budgets: list[dict[str, Any]] | None = None,
        topology: dict[str, Any] | None = None,
        all_action_names: set[str] | None = None,
    ) -> dict[str, Any]:
        doc, sections, stale = self._build_device_sections(
            description, principal_id=principal_id, scopes=scopes,
            budgets=budgets, topology=topology, all_action_names=all_action_names,
        )
        missing = [sid for sid in section_ids if sid not in sections]
        if missing:
            raise BhmsError("INVALID_ARGUMENT", f"unknown manual section(s): {', '.join(missing)}",
                            field="sections", bound=sorted(sections),
                            hint=f"call manuals/toc to list available sections: {', '.join(sorted(sections))}")
        out_read: dict[str, Any] = {
            "target": {"scope": "device", "deviceId": description["deviceId"]},
            "title": doc.title,
            "provenance": doc.provenance,
            "pinnedTo": {
                k: v for k, v in (
                    ("schemaDigest", description.get("schemaDigest") or description.get("digest")),
                    ("effectiveDigest", description.get("effectiveDigest") or description.get("digest")),
                ) if v
            },
            "stale": stale,
            "ttlMs": doc.ttl_ms,
            "cacheScope": doc.cache_scope,
            "sections": [sections[sid].wire() for sid in section_ids],
        }
        if doc.format:
            out_read["format"] = doc.format
        return out_read

    def _build_server_sections(
        self,
        devices: list[dict[str, Any]],
        *,
        principal_id: str | None = None,
        scopes: tuple[str, ...] | list[str] = (),
        budgets: list[dict[str, Any]] | None = None,
        topology: dict[str, Any] | None = None,
        instructions: str | None = None,
    ) -> tuple[ManualDocument, dict[str, ManualSection]]:
        live = synthesize_server_constraints(
            self.server_name, devices, principal_id=principal_id, scopes=scopes,
            budgets=budgets, topology=topology,
        )
        sections: dict[str, ManualSection] = {"enforced_constraints": live}
        if self._server_manual is not None:
            for sid, sec in self._server_manual.sections.items():
                if sid != "enforced_constraints":
                    sections[sid] = sec
            doc = self._server_manual
        else:
            body = instructions or f"BHMS system `{self.server_name}` serving {len(devices)} device(s). Call bhms_manual(device_id=...) for device-specific procedures."
            sections["overview"] = ManualSection("overview", "System Overview", body, source="machine-synthesized")
            doc = ManualDocument(title=f"{self.server_name} — System Agent Manual", provenance="operator-commissioned")
        return doc, sections

    def toc_server(
        self,
        devices: list[dict[str, Any]],
        *,
        principal_id: str | None = None,
        scopes: tuple[str, ...] | list[str] = (),
        budgets: list[dict[str, Any]] | None = None,
        topology: dict[str, Any] | None = None,
        instructions: str | None = None,
    ) -> dict[str, Any]:
        doc, sections = self._build_server_sections(
            devices, principal_id=principal_id, scopes=scopes, budgets=budgets,
            topology=topology, instructions=instructions,
        )
        ordered = [sections[k] for k in STANDARD_CHAPTERS if k in sections] + [
            sec for k, sec in sections.items() if k not in STANDARD_CHAPTERS
        ]
        return {
            "target": {"scope": "server", "serverName": self.server_name},
            "title": doc.title,
            "provenance": doc.provenance,
            "stale": False,
            "ttlMs": doc.ttl_ms,
            "cacheScope": doc.cache_scope,
            "sections": [s.toc_entry() for s in ordered],
        }

    def read_server(
        self,
        devices: list[dict[str, Any]],
        section_ids: list[str],
        *,
        principal_id: str | None = None,
        scopes: tuple[str, ...] | list[str] = (),
        budgets: list[dict[str, Any]] | None = None,
        topology: dict[str, Any] | None = None,
        instructions: str | None = None,
    ) -> dict[str, Any]:
        doc, sections = self._build_server_sections(
            devices, principal_id=principal_id, scopes=scopes, budgets=budgets,
            topology=topology, instructions=instructions,
        )
        missing = [sid for sid in section_ids if sid not in sections]
        if missing:
            raise BhmsError("INVALID_ARGUMENT", f"unknown manual section(s): {', '.join(missing)}",
                            field="sections", bound=sorted(sections),
                            hint=f"call manuals/toc to list sections: {', '.join(sorted(sections))}")
        return {
            "target": {"scope": "server", "serverName": self.server_name},
            "title": doc.title,
            "provenance": doc.provenance,
            "stale": False,
            "ttlMs": doc.ttl_ms,
            "cacheScope": doc.cache_scope,
            "sections": [sections[sid].wire() for sid in section_ids],
        }


__all__ = [
    "DEVICE_MD_FORMAT",
    "ManualDocument",
    "ManualSection",
    "ManualStore",
    "PROVENANCES",
    "STANDARD_CHAPTERS",
    "render_device_md",
    "synthesize_auto_device_chapters",
    "synthesize_device_constraints",
    "synthesize_server_constraints",
    "validate_device_md",
]
