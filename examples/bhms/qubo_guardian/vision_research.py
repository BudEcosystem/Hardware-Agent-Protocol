"""Select a reviewed vision pipeline from a watcher's inventory and optional public Hub research.

This module runs on the agent host with the Python SDK. Only fixed task queries and
public model IDs go to the Hub. Neither a model card nor a watcher can add a loader.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import urllib.parse
from dataclasses import dataclass
from typing import Any

from vision_client import VisionClient, pickup_rule
from vision_models import (CATALOG, DINO, PICKUP_MODELS, PIPELINES, ModelUnavailable, _download,
                           pipeline_digest, revisions, size_bytes)

from bhms.client import Client

DETECT = "zero-shot-object-detection"
MASK = "mask-generation"
HUB = "https://huggingface.co/"
MAX_RESPONSE = 1_000_000
LIMIT = 8
REASONS = {
    "watcher_file_limit": "Model files are over configured limit on this watcher.",
    "watcher_offline": "Required files are missing and downloads are disabled on the watcher.",
    "agent_transfer_limit": "The missing files exceed the agent's download allowance.",
    "unsupported_or_changed": "The watcher lacks the reviewed pipeline or its file pins have changed.",
    "missing_or_duplicate_entry": "The model inventory is incomplete or ambiguous.",
    "invalid_inventory": "The model inventory differs from the reviewed manifest.",
    "public_metadata_unverified": "The published model metadata could not be verified.",
    "synthetic_backend": "The simulated detector cannot load learned models.",
    "different_active_pipeline": "Another pickup pipeline is active.",
    "different_stored_pipeline": "A saved rule requires a different pipeline.",
}


def _metadata(path: str, **query) -> Any:
    url = HUB + "api/models" + path + "?" + urllib.parse.urlencode(query)
    with _download(url) as response:
        body = response.read(MAX_RESPONSE + 1)
    if len(body) > MAX_RESPONSE:
        raise ModelUnavailable("oversized Hub metadata")
    return json.loads(body)


def _search(key: str, term: str) -> list[dict]:
    items = _metadata("", **{key: term}, sort="downloads", limit=LIMIT, full="true")
    if not isinstance(items, list) or len(items) > LIMIT:
        raise ValueError("unexpected Hub list")
    results = []
    for item in items:
        repo = item.get("id", "") if isinstance(item, dict) else ""
        if not isinstance(repo, str) or not re.fullmatch(r"[\w.-]{1,96}/[\w.-]{1,96}", repo, re.ASCII):
            continue
        if any(part.startswith(".") for part in repo.split("/")):
            continue
        tags = item.get("tags", [])
        if not isinstance(tags, list):
            continue
        status = "unreviewed"
        if item.get("private") or item.get("gated") or item.get("disabled"):
            status = "restricted"
        elif "custom_code" in tags:
            status = "custom_code"
        elif item.get("pipeline_tag") not in (DETECT, MASK):
            status = "other_task"
        elif "safetensors" not in tags:
            status = "no_safetensors_tag"
        elif item.get("library_name") != "transformers":
            status = "other_runtime"
        elif repo in {m["repo"] for m in CATALOG.values()}:
            status = "reviewed_family"
        results.append({"repo": repo, "status": status})
    return results


def _inspect(key: str) -> dict:
    entry = CATALOG[key]
    ref = entry["repo"] + "/revision/" + entry["revision"]
    data = _metadata("/" + ref, blobs="true")
    result = {"source": HUB + entry["repo"], "revision": entry["revision"], "verified": False}
    if (not isinstance(data, dict) or data.get("id") != entry["repo"] or data.get("sha") != entry["revision"]
            or data.get("private") is not False or data.get("gated") is not False or data.get("disabled")
            or data.get("library_name") != "transformers" or "custom_code" in data.get("tags", [])
            or data.get("pipeline_tag") != (DETECT if key == DINO else MASK)
            or data.get("cardData", {}).get("license") != entry["license"]):
        return result
    files = data.get("siblings", [])
    by_name = {f["rfilename"]: f for f in files}
    if len(by_name) != len(files):
        return result
    for name, pin in entry["files"].items():
        item = by_name.get(name, {})
        if item.get("size") != pin["bytes"]:
            return result
        if name.endswith(".safetensors") and item.get("lfs", {}).get("sha256") != pin["sha256"]:
            return result
    # The watcher independently verifies every file byte at load time.
    return {**result, "verified": True, "license": entry["license"], "bytes": size_bytes(key)}


async def research_hub(*, pickup: bool) -> dict:
    """Search by required capability and verify pinned snapshots at their exact commits."""
    if any(os.environ.get(v, "").lower() in ("1", "true", "on", "yes")
           for v in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE")):
        raise ModelUnavailable("offline mode forbids public research")
    queries = [("pipeline_tag", DETECT), ("search", "LocateAnything")]
    if pickup:
        queries.append(("pipeline_tag", MASK))
    keys = sorted({DINO, *PICKUP_MODELS.values()} if pickup else {DINO})

    async def read(fn, *args):
        try:
            return await asyncio.wait_for(asyncio.to_thread(fn, *args), 35)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError, ModelUnavailable) as exc:
            return {"error": type(exc).__name__}

    results = await asyncio.gather(*(read(_search, *q) for q in queries), *(read(_inspect, k) for k in keys))
    return {"queries": {q[1]: result for q, result in zip(queries, results[:len(queries)], strict=True)},
            "pins": dict(zip(keys, results[len(queries):], strict=True))}


def _candidate(task: str, catalog: dict, ready: dict, budget: int, public: dict | None) -> dict:
    stages = PIPELINES[task]
    total = sum(map(size_bytes, stages))
    reasons = []
    missing = 0
    if catalog["tasks"].get(task) != list(stages) or catalog["pipelineDigests"].get(task) != pipeline_digest(task):
        reasons.append("unsupported_or_changed")
    for key in stages:
        local = CATALOG[key]
        matches = [item for item in catalog["models"] if item["id"] == key]
        if len(matches) != 1:
            reasons.append("missing_or_duplicate_entry")
            continue
        item = matches[0]
        cost = item.get("downloadBytes")
        if (item.get("source") != HUB + local["repo"] or item.get("revision") != local["revision"]
                or item.get("license") != local["license"] or item.get("bytes") != size_bytes(key)
                or type(cost) is not int or not 0 <= cost <= size_bytes(key)):
            reasons.append("invalid_inventory")
            continue
        missing += cost
        if public is not None and public["pins"][key].get("verified") is not True:
            reasons.append("public_metadata_unverified")
    if ready["backend"] == "fast_cv":
        reasons.append("synthetic_backend")
    if task in PICKUP_MODELS and ready.get("activePickupTask") not in (None, task):
        reasons.append("different_active_pipeline")
    if task in PICKUP_MODELS and any(pin != pipeline_digest(task) for pin in ready.get("storedPickupDigests", [])):
        reasons.append("different_stored_pipeline")
    if type(catalog["maxBytes"]) is not int or total > catalog["maxBytes"]:
        reasons.append("watcher_file_limit")
    if missing and catalog.get("downloadsAllowed") is not True:
        reasons.append("watcher_offline")
    if missing > budget:
        reasons.append("agent_transfer_limit")
    return {"task": task, "stages": list(stages), "digest": pipeline_digest(task), "fileBytes": total,
            "downloadBytes": missing, "reasons": sorted(set(reasons))}


async def _binding(watcher: VisionClient) -> tuple:
    peer = await watcher.client.discover()
    if not peer.principal:
        raise RuntimeError("model setup needs an authenticated watcher")
    desc = (await watcher.client.devices_describe(watcher.device_id)).description
    if desc.device_id != watcher.device_id:
        raise RuntimeError("watcher identity mismatch")
    return (peer.server_info.name, peer.epoch, peer.principal.id, tuple(sorted(peer.principal.scopes)),
            watcher.device_id, desc.digest)


@dataclass(frozen=True)
class ModelPlan:
    """The private binding, task, fingerprint and transfer limit are independent of the printable report."""

    report: dict
    _peer: tuple
    task: str | None
    digest: str | None
    _transfer: int

    async def activate(self, watcher: VisionClient) -> dict:
        if self.task is None:
            reasons = {reason for c in self.report["candidates"] for reason in c["reasons"]}
            raise ModelUnavailable("No eligible pipeline. " + " ".join(REASONS[r] for r in sorted(reasons)))
        if self.digest != pipeline_digest(self.task) or await _binding(watcher) != self._peer:
            raise RuntimeError("reviewed pipeline, watcher or authority changed")
        result = await watcher.action("prepare_vision", task=self.task, expected_pipeline=self.digest,
                                      max_download_bytes=self._transfer)
        expected = revisions(self.task)
        if json.loads(result["modelsJson"]) != expected:
            raise RuntimeError("activation receipt differs from the selected revisions")
        ready = await watcher.readiness()
        if (not ready["detectorLoaded"] or result["device"] not in ("cpu", "cuda") or ready.get("device") != result["device"]
                or not expected.items() <= ready.get("activeModels", {}).items()
                or (self.task in PICKUP_MODELS and (not ready["segmentationLoaded"] or ready["activeModels"] != expected
                    or ready.get("activePickupTask") != self.task or ready.get("pipelineDigest") != self.digest))
                or await _binding(watcher) != self._peer):
            raise RuntimeError("could not verify the active pipeline on the selected watcher")
        return ready


async def plan_models(watcher: VisionClient, *, instruction: str | None = None, online: bool = False,
                      max_download_bytes: int = 0) -> ModelPlan:
    """Plan detector-only inference, or compile a pickup instruction to require both stages."""
    if instruction is not None:
        pickup_rule(instruction, "")  # reject unsupported or ambiguous conditions before any public research
    return await plan_for_task(watcher, pickup=instruction is not None, online=online,
                               max_download_bytes=max_download_bytes)


async def plan_for_task(watcher: VisionClient, *, pickup: bool, online: bool = False,
                        max_download_bytes: int = 0) -> ModelPlan:
    """Plan a previously compiled task using only fixed search terms."""
    if type(max_download_bytes) is not int or max_download_bytes < 0:
        raise ValueError("max_download_bytes must be a nonnegative integer")
    peer = await _binding(watcher)
    ready = await watcher.readiness()
    catalog = json.loads((await watcher.action("list_vision_models"))["catalogJson"])
    public = await research_hub(pickup=pickup) if online else None
    tasks = list(PICKUP_MODELS) if pickup else ["detect"]
    try:
        choices = [_candidate(t, catalog, ready, max_download_bytes, public) for t in tasks]
    except (KeyError, AttributeError, TypeError) as exc:
        raise ModelUnavailable("missing or malformed watcher inventory") from exc
    eligible = [c for c in choices if not c["reasons"]]
    best = min(eligible, key=lambda c: (c["downloadBytes"], c["fileBytes"], c["task"]), default={})
    report = {"required": [DETECT, MASK] if pickup else [DETECT], "publicResearch": public,
              "agentMaxDownloadBytes": max_download_bytes, "watcherMaxBytes": catalog["maxBytes"],
              "candidates": choices, "selected": best.get("task")}
    return ModelPlan(report, peer, best.get("task"), best.get("digest"), best.get("downloadBytes", 0))


async def main(args) -> int:
    async with await Client.connect(args.endpoint, token=os.environ.get("BHMS_TOKEN"), strict=True) as client:
        watcher = await VisionClient.discover(client, args.watcher)
        plan = await plan_models(watcher, instruction=args.pickup, online=args.research,
                                 max_download_bytes=args.max_download_bytes)
        print(json.dumps(plan.report, indent=2), flush=True)
        if not plan.task:
            return 2
        if args.activate:
            ready = await plan.activate(watcher)
            print(json.dumps({"device": ready["device"], "activeModels": ready["activeModels"],
                              "pickupConfigured": ready["pickupConfigured"]}))
        return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("endpoint")
    parser.add_argument("--watcher")
    parser.add_argument("--pickup", help="pickup instruction, otherwise plan text detection only")
    parser.add_argument("--research", action="store_true", help="check public model metadata over HTTPS")
    parser.add_argument("--max-download-bytes", type=int, default=0)
    parser.add_argument("--activate", action="store_true", help="activate the selected pipeline on the watcher")
    raise SystemExit(asyncio.run(main(parser.parse_args())))
