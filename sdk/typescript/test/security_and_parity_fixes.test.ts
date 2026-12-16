/**
 * Comprehensive security & parity tests covering all audited TypeScript SDK fixes:
 * - HTTP/TLS/mTLS auth, verifyToken scopes, Host DNS-rebinding guard, BHMS-Target header
 * - Client & BrowserClient plaintext credential guard, pinnedVersion, BrowserClient.leasesDelegate
 * - serveHttpOctet Host check & timeoutMs cap
 * - Manuals prototype safety, device.md/1.0 front-matter, heading slugification, safe scope filtering, >40 truncation
 * - Gateway manuals/toc & manuals/read (non-admin merge, budgets, scope filter, stale preservation) & pre-auth ordering
 * - Elicitation strict URL validation, recursive secret blocking, action validation, data/content interop, cancelAllFor
 * - LeaseManager delegation positive ttlMs, cycle/depth guards, ended lease eviction
 * - Device 6 deviceKinds, stopLockout, and DeviceServer stopMaxDurationMs enforcement
 */
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import https from "node:https";
import { connect as netConnect } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import {
  BhmsError,
  BrowserClient,
  BrowserHttpTransport,
  Client,
  DEVICE_KINDS,
  DEVICE_MD_FORMAT,
  DeviceServer,
  ELICITATION_META_KEY,
  ElicitationManager,
  Gateway,
  ManualStore,
  Principal,
  Session,
  connectTls,
  listenHttp,
  listenTls,
  memoryPair,
  parseManualMarkdown,
  renderDeviceMd,
  serveHttpOctet,
  tokenDigest,
  validateDeviceMd,
} from "../src/index.js";
import { LeaseManager } from "../src/server/leases.js";

function makeCaAndCerts(dir: string) {
  const caKey = join(dir, "ca.key");
  const caCert = join(dir, "ca.crt");
  execFileSync("openssl", [
    "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
    "-keyout", caKey, "-out", caCert, "-subj", "/CN=test-ca",
  ], { stdio: "ignore" });

  const srvKey = join(dir, "srv.key");
  const srvCsr = join(dir, "srv.csr");
  const srvCert = join(dir, "srv.crt");
  const extFile = join(dir, "ext.cnf");
  execFileSync("openssl", ["req", "-newkey", "rsa:2048", "-nodes", "-keyout", srvKey, "-out", srvCsr, "-subj", "/CN=localhost"], { stdio: "ignore" });
  execFileSync("bash", ["-c", `printf "subjectAltName=DNS:localhost,IP:127.0.0.1\\n" > "${extFile}"`]);
  execFileSync("openssl", ["x509", "-req", "-in", srvCsr, "-CA", caCert, "-CAkey", caKey, "-CAcreateserial", "-out", srvCert, "-days", "1", "-extfile", extFile], { stdio: "ignore" });

  const cliKey = join(dir, "cli.key");
  const cliCsr = join(dir, "cli.csr");
  const cliCert = join(dir, "cli.crt");
  execFileSync("openssl", ["req", "-newkey", "rsa:2048", "-nodes", "-keyout", cliKey, "-out", cliCsr, "-subj", "/CN=robot-operator-1"], { stdio: "ignore" });
  execFileSync("openssl", ["x509", "-req", "-in", cliCsr, "-CA", caCert, "-CAkey", caKey, "-CAcreateserial", "-out", cliCert, "-days", "1"], { stdio: "ignore" });

  return {
    ca: readFileSync(caCert),
    srvCert: readFileSync(srvCert),
    srvKey: readFileSync(srvKey),
    cliCert: readFileSync(cliCert),
    cliKey: readFileSync(cliKey),
  };
}

function rawHttpRequest(host: string, port: number, raw: string): Promise<string> {
  return new Promise((resolve, reject) => {
    const sock = netConnect(port, host, () => { sock.write(raw); });
    const chunks: Buffer[] = [];
    sock.on("data", (c) => chunks.push(c));
    sock.on("end", () => resolve(Buffer.concat(chunks).toString("utf8")));
    sock.on("error", reject);
  });
}

test("HTTP/TLS/mTLS security: blocks unauth remote TLS, never grants admin on verifyToken/missing auth, guards missing Host, checks BHMS-Target, extracts mTLS cert", async () => {
  const dir = mkdtempSync(join(tmpdir(), "bhms-mtls-"));
  try {
    const certs = makeCaAndCerts(dir);

    // 1. Non-loopback TLS HTTP without token/verifyToken/mTLS MUST fail
    await assert.rejects(
      listenHttp("0.0.0.0", 0, async () => ({ resultType: "complete" }), { tls: { cert: certs.srvCert, key: certs.srvKey } }),
      /BHMS-SEC-001/,
    );

    // 2. Loopback HTTP with NO token/verifyToken rejects arbitrary Bearer tokens (never escalates to admin)
    const noAuth = await listenHttp("127.0.0.1", 0, async (ctx) => ({ resultType: "complete", peer: ctx.peer }));
    try {
      const r1 = await fetch(`http://${noAuth.address}/bhms`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: "Bearer arbitrary-fake-token",
          "BHMS-Method": "server/discover",
          "BHMS-Protocol-Version": "2027-01-15",
        },
        body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "server/discover", params: { _meta: { "bhms/protocolVersion": "2027-01-15" } } }),
      });
      assert.equal(r1.status, 401);

      // Missing (HTTP/1.0) and empty (HTTP/1.1) Host headers rejected with 421 on loopback
      const [, portStr] = noAuth.address.split(":");
      const respMissingHost = await rawHttpRequest("127.0.0.1", Number(portStr),
        "POST /bhms HTTP/1.0\r\nContent-Type: application/json\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}");
      assert.match(respMissingHost, /^HTTP\/1\.1 421 /);
      const respEmptyHost = await rawHttpRequest("127.0.0.1", Number(portStr),
        "POST /bhms HTTP/1.1\r\nHost: \r\nContent-Type: application/json\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}");
      assert.match(respEmptyHost, /^HTTP\/1\.1 421 /);
    } finally {
      await noAuth.close();
    }

    // 3. verifyToken returning principal/scopes passes them accurately without hardcoding "admin", and BHMS-Target is validated
    let capturedPeer: unknown;
    let capturedTarget: string | undefined;
    const verifiedHttp = await listenHttp("127.0.0.1", 0, async (ctx) => {
      capturedPeer = ctx.peer;
      capturedTarget = ctx.target;
      return { resultType: "complete", ok: true };
    }, {
      verifyToken: (tok) => (tok === "reader-tok" ? { principal: "alice", scopes: ["read"] } : false),
    });
    try {
      const okResp = await fetch(`http://${verifiedHttp.address}/bhms`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: "Bearer reader-tok",
          "BHMS-Method": "devices/describe",
          "BHMS-Protocol-Version": "2027-01-15",
          "BHMS-Target": "arm-1",
        },
        body: JSON.stringify({
          jsonrpc: "2.0", id: 1, method: "devices/describe",
          params: { _meta: { "bhms/protocolVersion": "2027-01-15" }, deviceId: "arm-1" },
        }),
      });
      assert.equal(okResp.status, 200);
      assert.equal(okResp.headers.get("BHMS-Target"), "arm-1");
      assert.deepEqual((capturedPeer as { principal: string; scopes: string[] }).principal, "alice");
      assert.deepEqual((capturedPeer as { scopes: string[] }).scopes, ["read"]);
      assert.equal(capturedTarget, "arm-1");

      // Mismatched BHMS-Target header -> 400 INVALID_ARGUMENT naming BHMS-Target
      const badTarget = await fetch(`http://${verifiedHttp.address}/bhms`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: "Bearer reader-tok",
          "BHMS-Method": "devices/describe",
          "BHMS-Protocol-Version": "2027-01-15",
          "BHMS-Target": "arm-2",
        },
        body: JSON.stringify({
          jsonrpc: "2.0", id: 2, method: "devices/describe",
          params: { _meta: { "bhms/protocolVersion": "2027-01-15" }, deviceId: "arm-1" },
        }),
      });
      assert.equal(badTarget.status, 400);
      const badJson = (await badTarget.json()) as { error: { data: { field: string } } };
      assert.equal(badJson.error.data.field, "BHMS-Target");
    } finally {
      await verifiedHttp.close();
    }

    // 4. mTLS over HTTPS extracts client cert fingerprint & CN into peer
    let mtlsHttpPeer: { principal: string; certFingerprint?: string; certCn?: string } | undefined;
    const mtlsHttp = await listenHttp("127.0.0.1", 0, async (ctx) => {
      mtlsHttpPeer = ctx.peer;
      return { resultType: "complete", principal: ctx.peer.principal };
    }, {
      tls: { cert: certs.srvCert, key: certs.srvKey, ca: certs.ca, requestCert: true, rejectUnauthorized: true },
    });
    try {
      const [, portStr] = mtlsHttp.address.split(":");
      const payload = JSON.stringify({
        jsonrpc: "2.0", id: 1, method: "server/discover",
        params: { _meta: { "bhms/protocolVersion": "2027-01-15" } },
      });
      const resBody = await new Promise<string>((resolve, reject) => {
        const req = https.request({
          hostname: "127.0.0.1",
          port: Number(portStr),
          path: "/bhms",
          method: "POST",
          ca: certs.ca,
          cert: certs.cliCert,
          key: certs.cliKey,
          servername: "localhost",
          headers: {
            "Content-Type": "application/json",
            "Content-Length": Buffer.byteLength(payload),
            "BHMS-Method": "server/discover",
            "BHMS-Protocol-Version": "2027-01-15",
          },
        }, (res) => {
          const chunks: Buffer[] = [];
          res.on("data", (c) => chunks.push(c));
          res.on("end", () => resolve(Buffer.concat(chunks).toString("utf8")));
        });
        req.on("error", reject);
        req.write(payload);
        req.end();
      });
      assert.match(resBody, /mtls:robot-operator-1/);
      assert.equal(mtlsHttpPeer?.certCn, "robot-operator-1");
      assert.match(mtlsHttpPeer?.certFingerprint ?? "", /^sha256:[0-9a-f]{64}$/);
    } finally {
      await mtlsHttp.close();
    }

    // 5. mTLS over tcps:// extracts client cert fingerprint & CN into peer
    let tlsPeer: { principal: string; certFingerprint?: string; certCn?: string } | undefined;
    const mtlsTcp = await listenTls("127.0.0.1", 0, (t) => {
      tlsPeer = t.peer;
      void t.close();
    }, {
      cert: certs.srvCert, key: certs.srvKey, ca: certs.ca, requestCert: true, rejectUnauthorized: true,
    });
    try {
      const c = await connectTls(mtlsTcp.address, { ca: certs.ca, cert: certs.cliCert, key: certs.cliKey });
      await new Promise((r) => setTimeout(r, 30));
      await c.close();
      assert.equal(tlsPeer?.certCn, "robot-operator-1");
      assert.match(tlsPeer?.certFingerprint ?? "", /^sha256:[0-9a-f]{64}$/);
    } finally {
      await mtlsTcp.close();
    }
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("Client, BrowserClient, and serveHttpOctet security & wire fixes", async () => {
  // 1. Plaintext remote http:// and ws:// with credentials blocked in both Client & BrowserClient
  await assert.rejects(Client.connect("http://192.0.2.10:8080/bhms", { token: "secret" }), /BHMS-SEC-007/);
  await assert.rejects(BrowserClient.connect("http://192.0.2.10:8080/bhms", { token: "secret" }), /BHMS-SEC-007/);
  await assert.rejects(BrowserClient.connect("ws://192.0.2.10:8080/bhms", { token: "secret" }), /BHMS-SEC-007/);
  assert.throws(() => new BrowserHttpTransport("http://192.0.2.10:8080/bhms", "secret"), /BHMS-SEC-007/);

  // 2. Pinned protocolVersion must NEVER silently downgrade on UNSUPPORTED_VERSION during request()
  const [cT, sT] = memoryPair();
  const seenVersions: string[] = [];
  let discoverDone = false;
  const sess = new Session(sT, {
    role: "server",
    handler: async (ctx) => {
      const pv = ((ctx.params as Record<string, unknown>)._meta as Record<string, unknown>)["bhms/protocolVersion"] as string;
      seenVersions.push(pv);
      if (ctx.method === "server/discover") {
        discoverDone = true;
        return { resultType: "complete", supportedVersions: ["2027-01-15", "2026-12-15"], serverInfo: { name: "pin", version: "1" }, capabilities: {}, epoch: "e1", limits: { maxMessageBytes: 1e6, maxPageSize: 100, maxWaitMs: 5000 } };
      }
      throw new BhmsError("UNSUPPORTED_VERSION", "downgrade attempted", { bound: ["2026-12-15"] });
    },
  }).start();
  const pinnedClient = await Client.fromTransport(cT, { protocolVersion: "2027-01-15" });
  try {
    assert.equal(discoverDone, true);
    await assert.rejects(pinnedClient.devicesList(), (e: unknown) => e instanceof BhmsError && e.bhmsCode === "UNSUPPORTED_VERSION");
    assert.deepEqual(seenVersions, ["2027-01-15", "2027-01-15"]);
    assert.equal(pinnedClient.protocolVersion, "2027-01-15");
  } finally {
    await pinnedClient.close();
    await sess.close();
  }

  // 3. BrowserClient.leasesDelegate sends parentLeaseId & delegateTo and works end-to-end
  const srv = new DeviceServer("bc-del", { store: "memory", leaseMinTtlMs: 50, token: "tok-bc" });
  srv.device("arm-1", { resources: ["arm-1/axis"] }).property("x", { unit: "mm" }, () => 1);
  const addr = await srv.run("http://127.0.0.1:0/bhms");
  const bc = await BrowserClient.connect(`http://${addr}/bhms`, { token: "tok-bc" });
  const octet = await serveHttpOctet("127.0.0.1", 0, srv.blobs, srv.streams);
  try {
    const l = (await bc.leasesAcquire(["arm-1/axis"], 5000, 0, { priority: 2 })).lease;
    const sub = await bc.leasesDelegate(l.leaseId, "worker-1", { ttlMs: 1000 });
    assert.equal((sub.lease as { parentLeaseId: string }).parentLeaseId, l.leaseId);

    // serveHttpOctet rejects missing (HTTP/1.0), empty, and evil Host headers on loopback
    const [, octPort] = octet.address.split(":");
    const badHostResp = await rawHttpRequest("127.0.0.1", Number(octPort),
      "GET /blobs/missing HTTP/1.1\r\nHost: evil.example\r\nConnection: close\r\n\r\n");
    assert.match(badHostResp, /^HTTP\/1\.1 421 /);
    const missingHostResp = await rawHttpRequest("127.0.0.1", Number(octPort),
      "GET /blobs/missing HTTP/1.0\r\nConnection: close\r\n\r\n");
    assert.match(missingHostResp, /^HTTP\/1\.1 421 /);
    const emptyHostResp = await rawHttpRequest("127.0.0.1", Number(octPort),
      "GET /blobs/missing HTTP/1.1\r\nHost: \r\nConnection: close\r\n\r\n");
    assert.match(emptyHostResp, /^HTTP\/1\.1 421 /);
  } finally {
    await octet.close();
    await bc.close();
    await srv.close();
  }
});

test("ManualStore: prototype safety, device.md/1.0 front-matter, multi-word headings, safe scope filtering, >40 truncation", () => {
  const ms = new ManualStore("lab-cell");
  // Prototype keys return INVALID_ARGUMENT, never TypeError!
  assert.throws(() => ms.readServer([], ["toString"]), (e: unknown) => e instanceof BhmsError && e.bhmsCode === "INVALID_ARGUMENT");
  assert.throws(() => ms.readServer([], ["constructor"]), (e: unknown) => e instanceof BhmsError && e.bhmsCode === "INVALID_ARGUMENT");

  const desc: Record<string, unknown> = {
    deviceId: "arm-1",
    name: "Six-DOF Arm",
    digest: "sha256:" + "a".repeat(64),
    schemaDigest: "sha256:" + "b".repeat(64),
    effectiveDigest: "sha256:" + "c".repeat(64),
    deviceKind: "native",
    resources: ["arm-1/motion"],
    capabilities: ["bhms.arm"],
    properties: { x: { description: "X pos", schema: { type: "number", "x-bhms-unit": "mm" }, evidence: "measured", readEffect: "none" } },
    actions: {
      move: { effect: "reversible", idempotency: "absolute", requiresLease: true, maxDurationMs: 2000, description: "Move arm" },
      calibrate_arm: { effect: "hazardous", idempotency: "idempotent", requiresLease: true, maxDurationMs: 5000, description: "Factory cal" },
    },
    safety: { stop: "supported", stopEvidence: "measured", stopMaxDurationMs: 500, onDisconnect: "stop", stopLockout: true },
  };

  // renderDeviceMd + validateDeviceMd roundtrip
  const rendered = renderDeviceMd(desc);
  assert.deepEqual(validateDeviceMd(rendered, desc), []);

  // Custom device.md/1.0 with multi-word heading + bhms:block + plain English words
  const md = [
    "---",
    `bhmsManual: ${DEVICE_MD_FORMAT}`,
    "deviceId: arm-1",
    'title: "Arm Custom Manual"',
    "provenance: vendor-signed",
    `pinnedSchemaDigest: ${"sha256:" + "d".repeat(64)}`,
    "ttlMs: 15000",
    "cacheScope: public",
    "---",
    "",
    "## Startup Procedure",
    "Always verify clear workspace before you move the fixture or stop operations.",
    "Call `move()` to position normally.",
    "<!-- bhms:block actions=[calibrate_arm] -->",
    "Factory secret step: run calibrate_arm with cover removed.",
    "<!-- /bhms:block -->",
    "Standalone line mentioning calibrate_arm directly.",
  ].join("\n");

  const parsed = parseManualMarkdown(md);
  assert.equal(parsed.format, DEVICE_MD_FORMAT);
  assert.equal(parsed.title, "Arm Custom Manual");
  assert.equal(parsed.provenance, "vendor-signed");
  assert.equal(parsed.ttlMs, 15000);
  assert.equal(parsed.cacheScope, "public");
  assert.ok(Object.hasOwn(parsed.sections, "startup_procedure"));
  assert.equal(parsed.sections.startup_procedure.title, "Startup Procedure");

  ms.setDeviceManual("arm-1", md);
  // Caller only allowed "move", NOT "calibrate_arm" (and also test plain English "move" when "move" IS forbidden!)
  const restrictedDesc = { ...desc, actions: {} };
  const allActions = new Set(["move", "calibrate_arm"]);
  const toc = ms.tocDevice(restrictedDesc, { allActionNames: allActions });
  assert.equal(toc.stale, true); // pinnedSchemaDigest mismatch!
  assert.equal(toc.format, DEVICE_MD_FORMAT);
  assert.ok(toc.pinnedTo);

  const read = ms.readDevice(restrictedDesc, ["enforced_constraints", "startup_procedure"], { allActionNames: allActions });
  assert.equal(read.stale, true);
  assert.equal(read.format, DEVICE_MD_FORMAT);
  assert.ok(read.pinnedTo);
  const content = (read.sections as Array<{ content: string }>)[1].content;
  // Plain English prose with "move" and "stop" MUST survive!
  assert.match(content, /before you move the fixture or stop operations/);
  // Explicit backtick/call `move()` and calibrate_arm block/identifier MUST be removed!
  assert.doesNotMatch(content, /`move\(\)`/);
  assert.doesNotMatch(content, /Factory secret step/);
  assert.doesNotMatch(content, /calibrate_arm/);

  // >40 devices truncation notice
  const manyDevs = Array.from({ length: 45 }, (_, i) => ({ deviceId: `dev-${i}`, name: `Dev ${i}`, status: "online" }));
  const srvRead = ms.readServer(manyDevs, ["enforced_constraints"]);
  assert.match((srvRead.sections as Array<{ content: string }>)[0].content, /\.\.\. and 5 more visible device\(s\)/);
});

test("Gateway manuals merge authored chapters for non-admins with live constraints/budgets/scope filter/stale + pre-auth ordering & bhms/authorization", async () => {
  const upSrv = new DeviceServer("up-cell", { store: "memory" });
  const arm = upSrv.device("arm", { resources: ["arm/axis"] });
  arm.property("pos", { unit: "mm", evidence: "measured" }, () => 5);
  arm.action("move", {
    effect: "reversible", idempotency: "absolute", maxDurationMs: 2000,
    input: { target: { type: "number", minimum: 0, maximum: 100, "x-bhms-unit": "mm" } },
  }, async (_ctx, args) => ({ pos: args.target }));
  arm.action("factory_cal", {
    effect: "hazardous", idempotency: "idempotent", requiresLease: true, maxDurationMs: 2000,
    input: {},
  }, async () => ({}));
  arm.setManual([
    "---",
    "bhmsManual: device.md/1.0",
    "deviceId: arm",
    "pinnedSchemaDigest: sha256:" + "0".repeat(64),
    "---",
    "## startup",
    "Check safety interlock before you move anything.",
    "<!-- bhms:block actions=[factory_cal] -->",
    "SECRET CALIBRATION PROCEDURE for `factory_cal`.",
    "<!-- /bhms:block -->",
  ].join("\n"));

  await upSrv.start();
  const [cUp, sUp] = memoryPair();
  upSrv.serve(sUp);
  const upClient = await Client.fromTransport(cUp);

  const gw = new Gateway({
    name: "gw-man",
    principals: {
      principals: {
        operator: {
          tokens: [tokenDigest("op-tok")],
          scopes: ["read", "invoke:cell/arm/move"],
          bounds: { "cell/arm/move": { target: { maximum: 50 } } },
          budgets: [{ id: "dist", action: "cell/arm/move", quantity: "/target", unit: "mm", total: 200 }],
        },
        blind: {
          tokens: [tokenDigest("blind-tok")],
          scopes: ["stop"],
        },
      },
    },
  });
  await gw.mountClient("cell", upClient);

  // Per-request bhms/authorization over stdio peer (and pre-auth ordering before UNSUPPORTED_VERSION)
  const [cGw, sGw] = memoryPair({ serverPeer: { kind: "stdio", principal: "parent", scopes: ["admin"] } });
  gw.serve(sGw);
  const rawSess = new Session(cGw, { role: "client" }).start();

  try {
    // 1. Invalid bhms/authorization with bad protocol version -> UNAUTHORIZED BEFORE UNSUPPORTED_VERSION!
    await assert.rejects(
      rawSess.request("server/discover", { _meta: { "bhms/protocolVersion": "1999-01-01", "bhms/authorization": "Bearer wrong" } }),
      (e: unknown) => e instanceof BhmsError && e.bhmsCode === "UNAUTHORIZED",
    );

    // 2. Principal without read scope refused on manuals/toc
    await assert.rejects(
      rawSess.request("manuals/toc", { _meta: { "bhms/protocolVersion": "2027-01-15", "bhms/authorization": "Bearer blind-tok" } }),
      (e: unknown) => e instanceof BhmsError && e.bhmsCode === "UNAUTHORIZED",
    );

    // 3. Non-admin operator sees upstream authored chapters, stale=true, live enforced_constraints (with narrowed bound 50 + budget 200), AND factory_cal block stripped!
    const toc = await rawSess.request("manuals/toc", {
      _meta: { "bhms/protocolVersion": "2027-01-15", "bhms/authorization": "Bearer op-tok" },
      deviceId: "cell/arm",
    });
    assert.equal(toc.stale, true);
    assert.equal(toc.format, "device.md/1.0");
    assert.ok((toc.sections as Array<{ id: string }>).some((s) => s.id === "startup"));

    const read = await rawSess.request("manuals/read", {
      _meta: { "bhms/protocolVersion": "2027-01-15", "bhms/authorization": "Bearer op-tok" },
      deviceId: "cell/arm",
      sections: ["enforced_constraints", "startup"],
    });
    assert.equal(read.stale, true);
    const [ecSec, startSec] = read.sections as Array<{ id: string; content: string; source: string }>;
    assert.equal(ecSec.source, "machine-synthesized");
    assert.match(ecSec.content, /operator/);
    assert.match(ecSec.content, /0\.\.50/);
    assert.match(ecSec.content, /200 mm remaining/);
    assert.doesNotMatch(ecSec.content, /factory_cal/);
    assert.match(startSec.content, /Check safety interlock/);
    assert.doesNotMatch(startSec.content, /SECRET CALIBRATION/);
  } finally {
    await rawSess.close();
    await gw.close();
    await upClient.close();
    await upSrv.close();
  }
});

test("ElicitationManager: strict URL, recursive secret ban, strict action, data/content & schema/requestedSchema interop, cancelAllFor on stop", async () => {
  const em = new ElicitationManager();
  // URL bypasses rejected
  for (const badUrl of [
    "http://localhost.evil.com/phish",
    "http://127.0.0.1.evil.com/phish",
    "http://example.com/login",
    "javascript:alert(1)",
    "https://",
  ]) {
    assert.throws(() => em.create({ mode: "url", prompt: "Login", principalId: "a", url: badUrl }),
      (e: unknown) => e instanceof BhmsError && e.bhmsCode === "INVALID_ARGUMENT");
  }
  // Valid URLs accepted
  for (const goodUrl of ["https://idp.example/consent", "http://127.0.0.1:8080/ok", "http://localhost/ok", "http://[::1]:8080/ok"]) {
    const res = em.create({ mode: "url", prompt: "Login", principalId: "a", url: goodUrl });
    assert.equal((res.elicitation as { url: string }).url, goodUrl);
  }

  // Recursive credential blocking (nested properties, items, anyOf, camelCase apiKey/privateKey/authToken)
  for (const badSchema of [
    { type: "object", properties: { apiKey: { type: "string" } } },
    { type: "object", properties: { creds: { type: "object", properties: { userPassword: { type: "string" } } } } },
    { type: "object", properties: { itemsList: { type: "array", items: { type: "object", properties: { privateKey: { type: "string" } } } } } },
    { type: "object", anyOf: [{ type: "object", properties: { refresh_token: { type: "string" } } }] },
  ]) {
    assert.throws(() => em.create({ mode: "form", prompt: "Enter", principalId: "a", schema: badSchema }),
      (e: unknown) => e instanceof BhmsError && e.bhmsCode === "INVALID_ARGUMENT");
  }

  // Python<->TS interop: both schema & requestedSchema emitted, both data & content consumed, strict action check
  const form = em.create({
    mode: "form", prompt: "Confirm", principalId: "alice",
    requestedSchema: { type: "object", required: ["ok"], properties: { ok: { type: "boolean" } } },
    context: { deviceId: "arm-1" },
  });
  const elic = form.elicitation as Record<string, unknown>;
  assert.equal(typeof form.requestState, "string");
  assert.equal(elic.requestState, form.requestState);
  assert.ok(elic.schema);
  assert.ok(elic.requestedSchema);

  // Invalid action rejected
  assert.throws(
    () => em.consume({ _meta: { [ELICITATION_META_KEY]: { requestState: elic.requestState, action: "bypass", data: { ok: true } } } }, "alice"),
    (e: unknown) => e instanceof BhmsError && e.bhmsCode === "INVALID_ARGUMENT",
  );
  // Python-style `data` payload accepted
  const consumed = em.consume({ _meta: { [ELICITATION_META_KEY]: { requestState: elic.requestState, action: "accept", data: { ok: true } } } }, "alice");
  assert.equal(consumed?.action, "accept");
  assert.equal(consumed?.data.ok, true);
  assert.equal(consumed?.content.ok, true);

  // cancelAllFor wired into DeviceServer.stop()
  const srv = new DeviceServer("elc-stop", { store: "memory" });
  srv.device("arm-1").onStop({ evidence: "reported" }, () => {});
  await srv.start();
  try {
    const pending = srv.elicitation.create({
      mode: "form", prompt: "Confirm arm-1", principalId: "p1",
      schema: { type: "object", properties: { ok: { type: "boolean" } } },
      context: { deviceId: "arm-1" },
    });
    await srv.stop(new Principal("admin", ["admin"]), { deviceIds: ["arm-1"], reason: "e-stop", waitMs: 200 });
    assert.throws(
      () => srv.elicitation.consume({ _meta: { [ELICITATION_META_KEY]: { requestState: pending.requestState, action: "accept", data: { ok: true } } } }, "p1"),
      (e: unknown) => e instanceof BhmsError && e.bhmsCode === "STALE",
    );
  } finally {
    await srv.close();
  }
});

test("LeaseManager delegation guards (positive ttlMs, cycle, max depth, ended eviction) + Device kinds + stopMaxDurationMs timeout", async () => {
  const fakeStore = { writeFence() {}, flushBarrier() {} } as unknown as ConstructorParameters<typeof LeaseManager>[0];
  const lm = new LeaseManager(fakeStore, { minTtlMs: 10, maxTtlMs: 60000, maxWaitMs: 1000 }, () => new Set(["arm/axis"]), 0, () => {});
  try {
    const root = await lm.acquire("alice", ["arm/axis"], 5000, 0);
    // Negative, zero, and fractional ttlMs rejected
    for (const badTtl of [-500, 0, 1.5, Number.NaN]) {
      assert.throws(() => lm.delegate("alice", root.leaseId, "bob", { ttlMs: badTtl }),
        (e: unknown) => e instanceof BhmsError && e.bhmsCode === "INVALID_ARGUMENT");
    }
    // Cycle alice -> bob -> alice rejected
    const child = lm.delegate("alice", root.leaseId, "bob", { ttlMs: 3000 });
    assert.throws(() => lm.delegate("bob", child.leaseId, "alice", { ttlMs: 1000 }),
      (e: unknown) => e instanceof BhmsError && e.bhmsCode === "INVALID_ARGUMENT");

    // Max depth guard (>8) rejected
    let cur = child;
    for (let i = 0; i < 7; i += 1) {
      cur = lm.delegate(cur.principal, cur.leaseId, `p-${i}`, { ttlMs: 2000 });
    }
    assert.throws(() => lm.delegate(cur.principal, cur.leaseId, "p-too-deep", { ttlMs: 1000 }),
      (e: unknown) => e instanceof BhmsError && e.bhmsCode === "OUT_OF_RANGE");

    lm.release("alice", root.leaseId);

    // Bounded memory: evict old ended leases beyond 1024
    const firstEnded: string[] = [];
    for (let i = 0; i < 1100; i += 1) {
      const l = await lm.acquire("alice", ["arm/axis"], 5000, 0);
      if (i < 5) firstEnded.push(l.leaseId);
      lm.release("alice", l.leaseId);
    }
    assert.equal(lm.get(firstEnded[0]), undefined, "oldest ended leases should be evicted to bound memory");
  } finally {
    lm.close();
  }

  // All 6 deviceKind values accepted, invalid rejected, stopMaxDurationMs timeout enforced!
  const srv = new DeviceServer("dev-kinds-stop", { store: "memory" });
  for (const kind of DEVICE_KINDS) {
    const d = srv.device(`dev-${kind}`, { deviceKind: kind });
    assert.equal(d.description().deviceKind, kind);
  }
  assert.throws(() => srv.device("dev-bad", { deviceKind: "bogus" as never }));

  let releaseSlowStop!: () => void;
  const slowDone = new Promise<void>((r) => { releaseSlowStop = r; });
  const slowDev = srv.device("slow-stopper", { stopLockout: true });
  slowDev.onStop({ evidence: "measured", maxDurationMs: 60 }, () => slowDone);
  assert.equal((slowDev.description().safety as Record<string, unknown>).stopLockout, true);

  await srv.start();
  try {
    const t0 = Date.now();
    const stops = await srv.stop(new Principal("admin", ["admin"]), { deviceIds: ["slow-stopper"], reason: "bound test", waitMs: 2000 });
    const elapsed = Date.now() - t0;
    assert.equal(stops[0].outcome, "failed");
    assert.equal(stops[0].error?.bhmsCode, "DEADLINE_EXCEEDED");
    assert.equal(stops[0].error?.mayHaveActed, true);
    assert.ok(elapsed < 1000, `stop should fail promptly at stopMaxDurationMs (60ms), not wait 2000ms (took ${elapsed}ms)`);
  } finally {
    releaseSlowStop();
    await srv.close();
  }
});
