# BHMS v0.4 simulation audit · 12–13 December 2026

**Decision** — The reference stack can coordinate a mixed simulated lab, enforce scoped access and report uncertain outcomes. It is ready for further simulator integration and supervised device-specific validation. Unattended control of arbitrary equipment remains unverified.

## Start with a use case

| Question | What the simulator showed |
| --- | --- |
| Is a saved reading still usable after a wait? | In a [24-device test](#using-a-saved-measurement-after-a-wait) all 16 expired samples reached a source despite an age assertion. Checking elapsed time blocked those 16 settings and kept all 16 current transfers. |
| Can a delayed reading undo a newer setting? | [28 simulated boards](#delayed-telemetry-on-compact-links) reproduced four wrong transfers on each of three routes. Delayed updates no longer replace post-command readings. The experiment also distinguishes usable and expired replies. |
| Can a source reproduce a bad measurement? | In a [48-device transfer experiment](#checking-measurements-before-setting-another-instrument), 11 unusable or unmarked readings drove another instrument. Requiring valid quality prevented all 11 commands and kept all four good transfers. |
| Can an agent trust a meter behind a second gateway? | In [76 trials](#recovering-a-program-through-two-gateways), extra exposures after interruptions fell from 74 to zero. All 24 controls completed. The agent needs the individual meter's event history even if the gateway stays online. |
| What if someone stops a meter directly? | In [12 interrupted experiments](#stopping-an-experiment-at-the-instrument), the gateways originally took 24 extra exposures. After the fix they took none, including when the operator acted during a gateway outage. |
| Can an agent stop a whole rack? | [Forty stop trials](#stopping-a-rack-through-mixed-gateways) checked the callbacks behind each report. Both gateways reached all 260 devices once and preserved the caller's stop grant through an intermediate gateway. |
| Can one gateway coordinate a full lab? | [32 concurrent stations](#scaling-incoming-inspection) used 96 devices and 7,263 tool calls. Scripted controllers correctly classified all 128 parts and released every lease. [Restart trials](#restarting-the-entire-inspection-controller) checked for repeated effects. |
| Can a model work out an experiment? | A [local model measuring an unfamiliar splitter](#measuring-an-unfamiliar-splitter) had to discover the equipment and choose a meter channel. Independent evidence checks caught a plausible answer based on an unread channel. |
| Can an agent act on a camera event? | The [Qubo simulation](#camera-monitoring) used the requested wording and local vision models. [Recovery trials](#from-a-displaced-camera-to-one-recovered-alert) covered view selection, a door opening and a subscriber restart. Operator calibration and missed short gestures remain important limits. |
| Can an agent use a Modbus instrument? | [Twelve timers and twelve counters](#integrating-light-with-modbus-tcp) exposed three incorrect exposures and four accepted reply mismatches. A reviewed register profile now works directly in the Python gateway. |
| Can an agent choose instruments for a measurement? | [Structured selection](#choosing-measurements-in-a-changing-lab) with ranked discovery completed 12 of 12 valid requests per gateway. Independent review stopped a guess when the station was missing. |
| Can a local model write and run a measurement program? | In [36 assisted and unassisted trials](#can-a-local-model-write-the-program), eight programs completed correctly. The other 28 trials ended before taking a sample. |
| Can instruments with different units work together? | [16 calibration stations](#calibrating-instruments-in-different-units) rejected every mismatched direct copy before sampling. Explicit conversion gave 10 correct results and stopped on 6 faults. |
| Can an operator reuse a saved program? | In a [24-device lab](#replaying-a-program-after-an-instrument-changes-units), changed units caused a thousandfold error. Both gateways refused all eight affected runs when the program specified the reviewed descriptions. |

Use the [chapter review](#findings-and-changes-by-chapter) to find implementation
changes, the [requirement ledger](#protocol-evidence) for automated coverage and
the [inspection checklist](inspections.md) for the 31 outstanding reviews.
The [reproduction guide](#reproduce-from-the-repository-root) starts with local
tests and simulators. Individual studies include their own commands.

## Versions and evidence

This audit used the working tree on top of `3494473`, including pre-existing local changes. The protocol identifier is `2027-01-15`. The [schema](../../../spec/bhms/schema/bhms.schema.json) in the original matrix had SHA-256 `5fbdbba1b9a7530f3dbfc9a7749b6b0e8c486e108c5d565dd383e52f92762328` over the file bytes. The follow-up that admitted the documented `streams:write` scope used file SHA-256 `aa7774564193899e26e0f70f2ce75bba2f0b543d1ed1dddde520413d0f72d9d5`. The conformance runner also reports its own canonical schema digest. No physical device was operated or flashed, no paid model service was used and no notification was sent externally.

For an onboarding walkthrough, see [commissioning a simulated device](commissioning.md). It covers the CLI, MCP, pinned network endpoints, local Compact sidecars, Bluetooth LE pairing, reviewed SCPI profiles and the limits of serial identification.

The [operation recovery follow-up](#recovering-a-command-after-lost-replies) used schema file
SHA-256 `2c3e0289ef2c0f455db6c1efb9ed90a75873b78ff4c1a933054c35e3348dcec9`. It keeps the
eight core agent tools. The Python and TypeScript bridges now accept either an operation id or the
original key in `bhms_operation`. Those tool definitions measured 1,485 tokens with `o200k_base`.

The [controller restart study](#restarting-the-entire-inspection-controller) also exposed a gap
between the published read tool and the SDKs. The revised schema file has SHA-256
`a7c120b8dc752304a33832d730dd92898e7c879f32e662d569631f5ea0976f7f`.
Those eight core definitions totaled 1,475 tokens. The on-demand program grammar took 562.

The [saved experiment study](#finding-a-saved-experiment-across-a-large-registry)
added program pagination and inspection. That schema file had SHA-256
`043e796e646ab0af704ead9993fe57552fade008775629b3f0a9d9998a638e89`.
The [search follow-up](#searching-before-pagination) uses schema file SHA-256
`7d34f4c8a9e9429432c181fb538a0479150fee292f78f6f495fc041474a6ef19`.
The eight core tool definitions still use 1,494 of 1,500 tokens with `o200k_base`.
The [device search study](#measuring-an-unfamiliar-splitter) reuses the existing
list input and output schemas and adds no agent tool.
The [guarded motion follow-up](#guarded-motion-during-a-link-outage) adds an optional
field to Compact action layouts. Its schema file has SHA-256
`5127436682d04a5d16dd338a9e3ca5574fca96a594ca83fddaa3dce89602a48c`.

The [stream recovery study](#recovering-streams-after-a-disconnect) adds an optional
connection lifetime to individual streams. Its schema file has SHA-256
`cf4128a9560300e6bc9b620d9c8688cc74baf7c756b1c2e08d10a5625a6801aa`.

The [transmission experiment](#checking-a-measured-wavelength-before-sampling)
adds optional comparisons to Compact action layouts. That schema file had
SHA-256 `a087c082ce1f47a558298a41a38a41d48f0ad33933223e9b1d1f05aaa6ecd751`.
The [program follow-up](#requiring-verification-in-a-multi-instrument-program)
adds a verified effect requirement to individual action steps. Its schema file
has SHA-256 `a5616c5508ac9eb0a89d5055571bac5f111f9ebc0f90da8e1100f6853b92620f`.
The [instrument change study](#replaying-a-program-after-an-instrument-changes-units)
adds reviewed description digests to programs. Its schema file has SHA-256
`c129ed8963dcf09c9a34cfa3573afb79ecec1aab79ad4bc1e3db52fc96c98c78`.
Its canonical JSON digest was
`sha256:3d8eb2cd52ad32059e3ec7a49824d7f56e66f3e50ed7d45963849b1879b81c4d`.
The [calibration study](#calibrating-instruments-in-different-units) adds
`convertTo` to `let`. The schema file has SHA-256
`7957cf7e350702899f473927ecac7ee2a18a455343bef4e68ce87f2f29bb13a5`.
Its canonical JSON digest was
`sha256:f02f2020c7d86018a14b12c256dea969c2992c9d0a5e4599f8f1a66ee9a30d4f`.
The [measurement quality study](#checking-measurements-before-setting-another-instrument)
adds `requireQuality` to program steps. The schema file has SHA-256
`194f226b57810003be72283a9ce2ba039fc4027fe99009aa24041131f9488985`.
Its canonical JSON digest was
`sha256:363fa71129f0a04f7407ebe4fe0c0e052b0a871310315743d4fdf9691a4305cf`.
The [sample age experiment](#using-a-saved-measurement-after-a-wait)
adds `maxSampleAgeMs` to `invoke`. The schema file has SHA-256
`e7e54084cbe41f78309a49b674fd629428751106457a42bd7eadd13eca7af505`.
The four primary profiles and the five-target comparison use its canonical digest
`sha256:e6da06845a457b8f24aab59611674a41bd95c0149e7dbf4534a6ade3af08c88f`.
The post-audit schema hardening follow-up adds `"2027-01-15"` to `x-bhms-supportedVersions`,
unifies `DeviceDescription.deviceKind`, types `Manuals*` (`device.md/1.0`) and `InputRequiredResult`
elicitation, allows empty `eos: true` on `streams/push`, and adds optional `Observation` clock-domain
fields and `SafetyDescription.stopLockout`. That schema file has SHA-256
`e1a6afce2700236ff7f4ef93964553ba360aaf21d2597a5fd08f70f1ed191dee`.

To check the saved records from the repository root, run
`python3 -m pytest -q docs/validation/2026-12-12-bhms/test_recorded_evidence.py`.
This [offline check](test_recorded_evidence.py) requires pytest and no hardware, model
or network. It compares the ledger to chapter 14 and checks the recorded outcomes,
including the failed and incomplete trials. It cannot independently reconstruct images
from their hashes or confirm a physical measurement. The [reproduction instructions](#reproduce-from-the-repository-root)
run the simulators again.

## Findings that affect deployment

| Decision | Evidence |
| --- | --- |
| Check sample age where a program uses it. | In the [24-device study](#using-a-saved-measurement-after-a-wait), all four routes applied expired settings despite a saved age assertion. Budget for time spent checking other instruments and enforce strict timing at the equipment. |
| Preserve evidence at each gateway. | A [second gateway](#recovering-a-program-through-two-gateways) can lose a stop that happened during downtime. Two failed programs had already exposed their samples. Check device faults, epochs and individual child operations. |
| Check stop coverage beyond the agent's connection. | An [operator on a separate connection](#stopping-an-experiment-at-the-instrument) could stop an instrument while the gateway kept running the experiment. Test live delivery, loss of the event stream and retained history on restart. |
| Review a model's instrument choices before acquisition. | A [48-channel study](#the-effect-of-catalog-order) found three plausible selections of the wrong device role. A [96-device follow-up](#a-port-selected-by-a-live-reading) detected a power change that would have halved the reported transmission. |
| Convert a measurement in a separate step. | [Calibration](#calibrating-instruments-in-different-units) caught a mismatch even when both descriptions were pinned. The independent meter also found an error after a source passed its own verification. |
| Match the written register exactly before advancing. | The [Modbus trial](#integrating-light-with-modbus-tcp) confirmed that an error of one count could release a measurement and falsely resolve a lost reply. |
| Bind a program to the descriptions reviewed for its instruments. | [Two gateways](#replaying-a-program-after-an-instrument-changes-units) verified eight outputs at 0.1% of their intended power after units changed. With reviewed descriptions, both refused all eight before sampling. |
| Require verification in the program itself. | [Twelve programs](#requiring-verification-in-a-multi-instrument-program) acquired nine samples after unverified commands. An explicit requirement prevented all nine, including through a second gateway. |
| Compare the measured value with the requested setting before sampling. | The [24-device experiment](#checking-a-measured-wavelength-before-sampling) found six bad acquisitions marked verified. With two explicit checks, three valid sweeps completed and nine stopped before the disputed sample on every route. |
| Match a camera move to a fresh frame before acting. | The [view survey](#finding-a-camera-view-for-a-pickup-rule) reproduced a scan of the previous position and a false selection on the correct image. Guarding the view and checking two queries addressed different errors. The CPU missed a brief lift under load. |
| Give temporary camera feeds a connection lifetime. | After four controller exits, 31 abandoned streams and one monitor filled each gateway. With [automatic cleanup](#recovering-streams-after-a-disconnect) the monitor kept working through 96 exits. |
| Check the local fallback before commissioning a hold policy. | [Guarded motion](#guarded-motion-during-a-link-outage) held all 48 simulated axes across release and expiry. The emulated Uno and Mega also lowered their LED pins during a blackout. The fallback depends on a working board clock, polling loop and driver. |
| Treat lease failure as an instruction to check the device. | In the [12-axis lab](#lease-loss-across-a-moving-rack), 16 out of 48 moves finished after the gateway's HOLD command was deliberately lost. Every missing reply produced an operation-linked fault. |
| Reject commands that stayed in transit through a power cut. | A [delayed command](#commands-in-transit-during-a-reboot) reached the wrong boot even though the gateway sent it once. A negotiated Compact v3 session tag let the firmware reject it before changing the output. |
| Check that a recent measurement still belongs to this boot. | A [24-device relay](#relaying-measurements-through-a-board-reset) sent six obsolete settings after visible resets. The corrected gateways rejected suspect readings and relayed the current value in all 12 pairs, including a separate test of silent restarts. |
| Test the shortest gesture and the door state between model calls. | The original watcher missed both open-door images and sent a false alert. In the [revised 15 fps trial](#brief-pickups-during-slow-inference) while the detector was busy, five pickups produced one alert each and all four controls stayed silent. In [two follow-up CPU runs](#when-motion-arrives-during-a-cpu-check), giving motion priority recovered short pickups that had expired during periodic checks. |
| Cancel queued lease requests when stopping equipment. | A [camera stress test](#stopping-a-device-while-another-controller-waits) exposed different behavior in Python and TypeScript. The TypeScript server and gateway could give control to a request submitted before the stop. |
| Qualify the station revision before combining readings. | A [changing splitter](#measuring-through-a-change-of-instrument-state) produced convincing 20% and 80% answers at a true 40%. In 18 model trials the host released four correct measurements and withheld 14. A settings label still admitted eight bad groups. |
| Check the evidence behind a model's answer. | In a [96-device optical lab](#measuring-an-unfamiliar-splitter), the model once asserted the wrong port without reading it. Verifying its proposed calculation against instrument readings caught unsupported claims. |
| Verify saved procedures by digest before running them. | With seven entries per page, the local model finished 0/6 runs using list filtering and [6/6 after ranking before pagination](#searching-before-pagination). It still had to inspect two same-named procedures and use the correct grant. |
| Measure stop while storage is stalled. | An interrupted program sent an exposure after the device had stopped. In [70 repeat trials](#stopping-a-measurement-during-a-journal-write) using the revised Python defaults, all stop replies arrived during the injected pause and no exposure was sent. |
| Recheck readings at the point of use. | The [optical experiment](#using-one-instruments-reading-to-control-another) found that a gateway journal write or a shared bus wait can outlast a decision. Both SDKs now check again before sending a command. |
| Test restarts with the whole inventory. | In the [balance restart trial](#restoring-64-instruments-on-a-slow-host), delayed local storage made 43 healthy instruments appear unavailable. After the scheduling change all 64 answered within the same identity timeout. |
| Page through both inventories and verify continued ownership. | The [26-station experiment](#scaling-incoming-inspection) exceeded one candidate page and the two-second gateway health deadline. After changes to the controller and simulation clock, 96 devices completed 128 inspections on renewed three-second leases. |
| Reconcile the previous command before resuming an interrupted experiment. | In the [mixed lab](#recovering-an-inspection-after-a-tool-host-exits), Python reopened the Node host's journal after a lost reply. The two SDKs completed 128 inspections with exactly 128 tray loads and no active leases left. |
| Make the whole measurement series recoverable. | The [controller restart study](#restarting-the-entire-inspection-controller) interrupted a process after its meter had consumed a sample. The replacement recovered the series from the gateway. Seven fault controls held the part for review. |
| Verify the item being handled after a disconnect. | An [identical replacement](#a-recovered-command-can-refer-to-the-wrong-part) passed all numerical checks. Separate identity checks at measurement and routing caught two substitutions. |
| Keep commissioning under operator control. | [Discovery trials](#device-discovery-and-address-changes) exercised address changes, splits in service announcements and recovery of approved peers. A device name or serial port alone cannot establish physical identity. |
| Verify the selected model files and the event that used them. | The [model selection trials](#selecting-models-for-a-pickup-rule) downloaded 846,220,082 bytes on an empty watcher and selected a different mask model with no transfers on a second watcher. Recovery after a complete room restart was inconsistent. |
| Save the event and its response key before waking the agent. | In the [camera agent crash test](#recovering-an-alert-after-an-agent-crash), a restarted process recovered the original notification after credential rotation and snapshot eviction. The local outbox held one record. |
| Save the agent's key before issuing a command. | In [eight restart trials](#restarting-the-agent-and-gateway), Python and TypeScript agents recovered the original result from either gateway with one lookup and zero resubmissions each. |
| Check a program's recovery capability before relying on it. | After [forced gateway loss](#restarting-a-four-meter-program) both SDKs preserved two reference exposures. A missing checkpoint or a replaced meter prevented both later exposures. |
| Suspend control when instrument history is incomplete. | [Two gateways](#instrument-replacement-during-a-measurement) each isolated two changed photometers, kept the reference channels running and prevented duplicate exposures after operator review. |
| Recheck physical effects after dispatch. | The original Python SDK marked a stage move verified using a cached encoder value. The [observation trials](#what-the-agent-knew-before-each-move) reproduce the error and show where the corrected controller stops. |
| Give the reviewer a way to request missing evidence. | In the [short-question trials](#a-short-question-for-the-optical-lab), more turns alone did not help the model find the dial. Tool-specific guidance led to verified results on seven fixtures with eight corrections allowed. |
| Verify model claims against a device log. | [The local model](#local-model-trials) reported a complete experiment after two baseline reads. With the reviewer enabled, it finished two measurement runs and needed a supervisor to stop the lamp in a third. |
| Reconcile before retrying a command. | The lamp simulator applied a setting before its connection failed. The original command remained unknown after a confirmed stop. [Recovery trials](recovery.csv) tracked duplicate effects separately from the final physical state. |
| Upgrade both sides before relying on recovery by key. | [Two consecutive lost replies](#recovering-a-command-after-lost-replies) left the controller at three pulses. With an older peer, the gateway can still query a known id on a verified journal. An unverifiable request remains unknown. |
| Isolate concurrent cameras and users. | [Two cameras](#camera-feeds-used-by-several-operators) issued identical IDs. The revised gateway distinguished the feeds, denied a second viewer's reads and rejected a corrupted frame before delivery to a display. |
| Check calibration and coverage before trusting an alert. | A [full CPU run](pickup-full-final-cpu.json) detected the pickup. A [previous run](pickup-full-gap-cpu.json) passed all 13 negative scenes but missed the pickup. The [separate agent](remote-vision.json) recovered a lost reply and verified a simulated trigger image after reconnecting. There is no measured false-alert rate for a real room. |
| Reconcile a slow subscriber after overflow. | [Burst and stalled-writer tests](#slow-subscribers-and-changes-to-permissions) covered dropped terminal results, unbounded buffering and changes to account permissions. |
| Check older conformance reports for credentials. | [The previous CLI](#reading-conformance-claims) could record a bearer token supplied with `--token`. Replace any credentials exposed in shared reports. |
| Keep the full claim open. | [The ledger](#protocol-evidence) covers 296 indexed requirements across four fixtures. Of the 31 inspections still needed, [23 are mandatory](#evidence-needed-for-the-23-mandatory-inspections). |

The [chapter review](#findings-and-changes-by-chapter) covers the implementation changes.
The [remaining work](#remaining-work-in-priority-order) lists the next qualification steps.

## What the simulated agent did

The new [focus experiment](../../../examples/bhms/hifi_lab/focus_experiment.py) uses a printed resistor as a target. A fixture sets a hidden focal plane. A deterministic controller connects over authenticated WebSocket and receives only public agent tool replies. It discovers nine devices, selects three by capability, checks the meter's output state before and after a passive reading, reads the temperature, inspects stage units and bounds, acquires a lease and preflights a movement.

It then alternates motion, encoder readback, exposure and analysis. Each returned PNG must be fresh by content hash and agree with the requested position. The mean squared image gradient determines where to refine the search. A second exposure must confirm the peak. The controller returns the stage to its origin and releases the lease. The fixture independently checks position and focus error against a 1 µm tolerance.

| Hidden plane (µm) | Estimated (µm) | Returned to (µm) | Distinct images | Agent tool calls |
| ---: | ---: | ---: | ---: | ---: |
| -32.5 | -32.5 | 0 | 34 | 114 |
| 11.0 | 11.0 | 0 | 34 | 114 |
| 36.5 | 36.5 | 0 | 34 | 114 |

[All 102 measurements](focus.csv) include the exposure index, stage position, score and digest. The three planes are on the search grid. This demonstrates closed-loop behavior under the simulator's assumptions. Physical accuracy, continuous targets outside the sampled range, calibration drift and recovery after an interrupted motion need separate tests. On early failure the controller attempts lease release and makes no promise that the stage returned home.

### What the agent knew before each move

The baseline [Python test](../../../sdk/python/tests/test_observation_integrity.py)
started with an encoder at 4 mm. The simulated action left the stage at 6 mm.
The handler asked for a reading no older than 60 seconds to check a target of 4 mm.
The server reused the earlier sample, marked the effect verified and returned success.
With the fix it acquires 6 mm and reports `UNVERIFIED` with `mayHaveActed: true`.
Each asynchronous comparison must also confirm the effect, even when the driver
handles an error in a later comparison.

Five of six Python and five of five [TypeScript](../../../sdk/typescript/test/observation_integrity.test.ts)
baseline cases failed before the fixes. In both servers a late acquisition could repopulate
the cache after a move. An ordinary read could also carry another caller's nonce. A
push-only source without a new sample could appear to answer a challenge. The servers
now discard acquisitions overtaken by a settled action, keep nonces out of retained
observations and refuse to treat an old push as a fresh acquisition. Unknown latency
cannot satisfy an age bound. The clients and gateways check the echo on returned
observations, including individual batch members.

The [Compact test](../../../sdk/python/tests/test_compact_v03.py) checks the actual
`READ` and `VALUE` bytes of a host-compiled C endpoint. The Python bridge requires
negotiated challenge support. Scripted endpoints also test a missing nonce, an unrelated
nonce, the wrong property and a legacy peer that must receive no challenged read.
The nonce correlates replies. Physical identity and the source of a measurement
still require commissioning and driver inspection. A gateway can issue a fresh
SCPI query without the instrument itself understanding a BHMS nonce.

The six Python instruments in the HiFi cell and three in the smaller lab now tag
their properties as simulated. The smaller cell also stopped claiming measured
completion for two actions that only assigned simulator state. The focus controller
selects devices tagged `simulator`, then checks each observation's nonce, evidence,
quality, units, value, acquisition time, age (at most one second), epoch and sequence.
Device tags are declarations. These tests ran only on isolated fixtures. The
separate firmware simulators still exercise their packaged device contracts.

| Follow-up | Observed result |
| --- | --- |
| [Four focus runs](challenged-focus.json) | Each checked 40 observations. The 136 ordered image hashes matched the three nine-device trials and the managed six-device recovery run. Each sequence digest is SHA-256 over the concatenated lowercase hexadecimal image hashes in exposure order. |
| [Eleven faulty observations](observation-faults.json) | Six stopped the experiment before motion. Five invalidated the first position readback after one move. The controller took no exposures, released every lease and issued no blind return motion. |
| [Eight inspection stations](run_legacy_lab.py) | All 32 classifications and recorded medians matched the original CSV with a nonce on every batch read. All eight controllers released their leases. |
| [Eight virtual Bluetooth lights](run_ble_lab.py) | All 32 challenged samples reproduced the original calibration record. |

The [fault injector](run_observation_lab.py) changes observations at the instrument
server behind the gateway. It checks the operation journal independently of the
controller. Unknown output, invalid resistance, wrong units, old or undated temperature,
commanded or stale position, repeated sequence, changed epoch and two bad echoes all
prevented a focus claim. A real device may need a separate supervised recovery procedure
after a motion with uncertain position.

### One microscope experiment through three managed connections

The [controller](run_managed_lab.py) repeated the 27.5 µm case using a [Node gateway](serve_managed_lab.mjs)
and three Python device servers on separate Unix sockets. Its principal could read, lease, move the simulated
microscope stage and request exposures. The first run reached −60 µm and the device produced a 58,911-byte
PNG. The controller received no image because the gateway looked for the reference in its local store.

After the routing fix, the [recorded run](managed-focus.json) discovered six devices, measured 23.01 °C
and 859.998 Ω and used 114 tool calls. The 34 PNGs all had different hashes. The controller found the
planted 27.5 µm plane, restored the stage to 0 µm and left no active lease. This used the same scripted
search and image analysis as the original experiment. The agent received no simulator state.

The repeat with `--video` added a second, read-only Python client on its own authenticated
WebSocket. The camera published each exposure to its live stream and returned a blob reference
to the controller. The Node gateway relayed all 34 timestamped frames from the instrument's Unix
socket. Their SHA-256 hashes matched the 34 action images in sequence, totaling 1,461,539 bytes.
The report records the monotonic timestamp and byte count for each exposure.

In a [second run with acknowledgement loss](managed-focus-recovery.json), the test adapter
discarded the first successful move reply and the first successful exposure reply before the agent
bridge saw either operation id. The scripted controller had supplied a unique key for each command.
It queried the journal twice and matched each returned action, device, key and arguments against
the requested sample. The experiment finished in 116 tool calls. There were 69 unique commands
(35 moves and 34 exposures) plus one preview. The separate viewer again received 34 matching
frames in timestamp order. The estimated plane was 27.5 µm, the stage returned to 0 µm and
the session lease was released. This injected lost acknowledgements after completion. It did
not simulate physical power loss, a stalled actuator or an independent calibration.

### Incoming inspection across 24 devices

The [mixed laboratory](run_legacy_lab.py) ran eight concurrent stations through one Python gateway. Each had a native BHMS tray, a SimLab balance and a HiFi meter. The 16 instruments used separate loopback TCP sockets, distinct reported serial numbers and two shared [SCPI profiles](../../../examples/bhms/scpi_profiles/). The test operator inspected and approved the instruments, then restarted the gateway before the experiment. Each controller connected with its own WebSocket token and station-specific invoke scopes. The operator supplied the grouping of instrument namespaces by station.

Each deterministic controller found devices by capability, checked units, acquired a lease across all three devices and tared its empty fixture. It repeated the same operation key, then independently checked the zero. For each new resistor assembly the controller checked stability, took the median of three mass and three resistance readings, checked that the source stayed off and instructed the tray to accept or reject the part. Acceptance required both 1.50 ± 0.05 g and 1,000 ± 10 Ω. Finally it checked the empty fixture and released the lease.

| Check | Result |
| --- | --- |
| Tool calls | 600 across eight concurrent controllers |
| Simulator command counters | 8 tares, 136 mass reads including zero checks and 96 resistance samples |
| Classification against the hidden fixture values | 32 of 32 correct. Accepted 16, rejected 8 for mass and 8 for resistance |
| Largest median error | 0.004 g and 0.043882 Ω |
| Final state | All trays empty, sources off, zero outstanding upstream leases |

The table records the original controller. The revised controller below polls for stability and checks session status. In a final eight-station repeat it made 1,176 tool calls and reproduced the same readings. The [measurement ledger](legacy-inspection.csv) includes every result and its reference value. Independent reruns with the same seeds, including after the media changes, produced byte-identical CSV files. The simulation rotates four known sample types and uses separate noise seeds. It tests data handling and routing. Calibration, near-threshold uncertainty and physical sample placement still need validation. The controllers do not infer wiring or spatial relations from device names.

#### Scaling incoming inspection

After the original eight-station run, a 16-station run passed with 1,200 tool
calls. The next step exposed two independent problems in the experiment.

* **Discovery stopped on the first page.** With 26 stations the bridge had
  52 commissioned instrument candidates. The controller considered only
  50 and failed its approval check. It now follows `nextOffset` through the
  candidate list and follows `nextCursor` separately for each mounted capability.
* **The simulator blocked the gateway.** After fixing pagination, all 26
  controllers failed their first post-load stability read. The gateway had marked
  the balances stalled after unanswered two-second probes. The fixture ran
  6,000 MuJoCo steps per load or unload on the gateway event loop. In an
  [isolated timing trial](legacy-clock.json), a 10 ms timer woke 4,428 ms late
  during a burst of 26 loads. The [same test](measure_legacy_clock.py) using
  cooperative stepping recorded 40 ms maximum delay. The gateway kept its
  original two-second deadline.

The tray now acknowledges placement and routing separately from balance
settling. The simulator advances each clock in short slices. The controller
waits for a fresh, challenged stability reading after both actions. The final
fixture retains the original 12 simulated seconds for tray settling as well as
the balance's own stability criterion. The number of reads varies with scheduling.

The [Python bridge tests](../../../sdk/python/tests/test_agent_session_leases.py)
also exposed three session lease issues. The old renewal timer used a default
15-second duration even for a 600 ms grant. Concurrent claims could leave one
lease renewing without a handle. A server-side release left the local status
at active. The bridge now schedules renewal from the grant, replaces the timer
after an explicit duration change and serializes changes to session ownership.
On v0.4, status checks the active server record, including its fence and resources.
Lease checks describe one point in time. A failed or revoked lease still calls
for reconciliation of the physical effects of any command in flight.

Two final runs forced both forms of pagination and repeated automatic renewals.
Each controller retained a single lease covering its tray, balance and meter.
It checked the session against the gateway and released it at the end. Each
run checked for remaining leases on every upstream.

| Check | [26 stations](legacy-26.json) | [32 stations](legacy-32.json) |
| --- | ---: | ---: |
| Mounted devices | 78 | 96 |
| Agent tool calls | 5,721 | 7,263 |
| Candidates per inventory / candidate pages per controller | 52 / 2 | 64 / 2 |
| Catalog page size / pages per capability | 12 / 3 | 10 / 4 |
| Session duration per grant | 4 s | 3 s |
| Successful automatic renewals | 1,144 | 2,049 |
| Tares / mass readings / resistance readings | 26 / 442 / 312 | 32 / 544 / 384 |
| Correct classifications | [104 of 104](legacy-26.csv) | [128 of 128](legacy-32.csv) |
| Accepted / rejected | 52 / 52 | 64 / 64 |
| Largest median error in mass / resistance | 0.004 g / 0.044898 Ω | 0.004 g / 0.061128 Ω |
| Outstanding upstream leases | 0 | 0 |

The first 104 measurements of the 32-station trial matched the 26-station
CSV byte for byte. The first 32 measurements of both matched the original
eight-station CSV. The deterministic controllers used four simulated part types and separate loopback links on one host. A shared field bus remains untested.

[SCPI regression tests](../../../sdk/python/tests/test_scpi_discovery.py) also exercise Linux pseudo-terminals, loopback TLS, mutual TLS, operator CLI restarts, incorrect key pins, model mismatches, same-model substitutions and failure after dispatch. A stop during a delayed stability check initially allowed the command through. The corrected adapter checks the stop signal immediately before writing. A missing or malformed acknowledgement leaves the outcome unknown across a restart. Guest access and an ordinary read principal with a lease both fail to consume a protected sample.

[Driver recovery tests](../../../sdk/python/tests/test_driver_recovery.py) cover a separate failure where the watchdog could automatically reconnect after an emergency stop. Its stopped state now persists through failed stop procedures and late connect or health results until an explicit restart. Modbus and CANopen now reject foreign replies, exception responses, aborts and mismatched acknowledgements. These changes tighten Python driver behavior. The base stop procedure now raises when unsupported, register and SDO writes reject out-of-range unsigned values, and an SDO write backend must return an acknowledgement.

#### Recovering an inspection after a tool host exits

The [controller](run_legacy_lab.py) used the same deterministic policy through
both SDKs. Each station began with a separate principal and one lease on its
three devices. All principals could read the catalog. Invoke and stop permissions
were scoped to the assigned station. Each [Node host](station_bridge.mjs)
ran a strict client in its own process and received the station credentials
over a private pipe. No controller saw the expected dispositions.

Station 0 ran its first tare and requested the next part with key `load-4`.
The Node process exited with code 86 after receiving the completed operation
from the gateway, before returning a result to the controller. It skipped
normal cleanup. The gateway, controller and other stations stayed up.
The replacement host reopened the caller journal on the same account and
gateway epoch. It looked up the original key and checked the action,
arguments, tray, original lease and fence. Only the test harness saw the
previous operation ID, to check the lookup independently.

The controller waited until the previous grant disappeared from the
principal's active list, checked all three device description digests and
acquired a new lease with a higher fence. It confirmed tray occupancy,
the part's label and balance stability with fresh challenged observations
before measuring the part. The journal had nine unique keys at the end, covering one tare and
four load/route pairs. No `load` was repeated.

| Check | [26 Node hosts](legacy-node-26.json) | [16 Node and 16 Python hosts](legacy-mixed-32.json) |
| --- | ---: | ---: |
| Recovery at station 0 | Node to Node | Node to Python |
| Devices / session duration | 78 / 4 s | 96 / 3 s |
| Tool calls | 4,990 | 6,977 |
| Confirmed automatic renewals | 673 | 1,595 |
| Original → replacement fence | 21 → 27 | 12 → 33 |
| Calls to `bhms_operation` | 1 | 1 |
| Fresh part label scans | 104 | 128 |
| Tray loads / correct decisions | [104 / 104](legacy-node-26.csv) | [128 / 128](legacy-mixed-32.csv) |
| Active leases on gateway and upstreams at finish | 0 | 0 |

Both CSV files matched the corresponding all-Python run byte for byte.
The default Python path also reproduced the original eight-station CSV with
the new identity checks in 1,199 tool calls.
The fixture independently counted loads, routing decisions, tares, mass
and resistance measurements. Each run checked the meter output and the
empty tray. Poll counts, renewal counts and fence values depend on timing.
These are loopback tests with one injected host failure, a surviving policy
process and a working gateway. They do not cover power loss or a lost journal.
The earlier all-Python reference runs predate the label check, so their
tool counts omit those scans.

**Defects reproduced in the bridges.** The [TypeScript tests](../../../sdk/typescript/test/agent_session.test.ts)
caught stale local status, a fresh grant and movement after failed renewal,
and a delayed timer overwriting a newer duration. Modifying the lease returned
to the caller could change the bridge's own record. The [Python tests](../../../sdk/python/tests/test_agent_session_leases.py)
found an inline program conflicting with its own session and a simulated
axis accepting a command after renewal confirmation was lost. Both bridges
accepted a release reply for the wrong fence. The fixes keep the original
claim visible after uncertainty, block new work using it and permit passive
checks. The [Node discovery tests](../../../sdk/typescript/test/agent_discovery.test.ts)
check explicit opt-in, gateway support, filtered results and paging.
The [agent guide](../../bhms/guides/connecting-agents.md) describes the
optional tools. The strict agent profile covers the core tools separately.

#### A recovered command can refer to the wrong part

The original recovery procedure had a blind spot. To test it, the fixture
substituted a different part with identical mass and resistance after the old
lease ended. The instruments, tray and connection were unchanged. The
[earlier controller](legacy-swap-before.json) looked up the correct operation,
passed every measurement check and accepted the replacement under the
original part's identity. The record combines the run summary with the
fixture's routing log. The four measured rows matched the original CSV.

The fixture now returns an opaque label with each successful load. The agent
checks a fresh, challenged scan against that label before measurement. It
also passes the expected label to the tray, which compares it again immediately
before moving a part. The fixture counts rejected moves independently.

| Substitution in a single station | Measurements of the part | Disposition |
| --- | --- | --- |
| [After expiry, before Python takes control](legacy-swap-gap.json) | None. The single mass read checked the empty fixture before loading. | Agent suspended the run before issuing a route command. |
| [After measurements, before the Node host issues the route](legacy-swap-route.json) | Three mass and three resistance observations | The tray refused the move with no effect. |

Both trials left the replacement on the tray for review, the meter off and
no leases held. The simulator models a trustworthy, distinct label per part.
A real application needs an independent means of identifying the workpiece
and detecting substitutions during measurement. A label check cannot rule
out replacing the part twice between checks or reusing the same label.

#### Restarting the entire inspection controller

Can an agent reconstruct an experiment when its process disappears mid-read?
The [Python controller](../../../examples/bhms/inspection_agent.py) saw the
batch name, station namespaces and acceptance limits. The [supervisor](run_controller_restart.py)
knew the interruption schedule, actual parts and independent instrument
counters. It passed no measurements, prior decisions or step numbers to
replacement processes. Each station had one account, one private directory
and three devices behind the same local gateway. The controllers used a
deterministic policy. No model chose the steps.

The operator authorized nine program digests per batch, five short zero
checks and four measurement series. The gateway accepted the reviewed plan,
refused a modified copy and refused a direct fresh resistance reading with
`UNAUTHORIZED`. The controller could still tare the balance, load and route
a part and check passive state. A program collected the observations under
one key, including the label before and after measurement. Every read had a
distinct challenge. The agent checked the original quality, evidence, age,
units, producer epoch and sequence before using the values. Historical
measurements reconstruct past decisions. Fresh checks of occupancy, tray
count, label, stability and meter output precede each new operation.

The job file pins device and plan digests, the batch and numeric limits.
It records the expected key and grant before the SDK reserves an operation.
A replacement reconstructs the ordered history by key. It checks the original
lease, fence, arguments and action or program identity. It waits for the
previous lease to expire and requires a higher fence for new work.

| Process per station | Earlier keys looked up | What ended the process |
| --- | ---: | --- |
| 1 | 0 | First load completed, reply withheld from the bridge |
| 2 | 3 | Supervisor killed the controller after the first resistance sample, before the meter returned it |
| 3 | 4 | Second sample series completed, reply withheld |
| 4 | 8 | Third route completed, reply withheld |
| 5 | 13 | Batch completed |
| 6 | 18 | Reconstructed the same results with no lease, fixture read or new command |

The [32-station run](controller-32.json) used 96 devices, 192 controller
processes and 128 forced exits. The caller traces counted 576 submissions,
1,472 lookups, 37 waits by ID and 160 grants. Each reconstructed
batch contained 67 program observations. The equipment counted 32 tares,
128 loads, 544 mass measurements, 384 resistance measurements and 512 label
scans. Every fixture ended empty with its meter off. No leases remained.
The [128 measured rows](controller-32.csv), including 64 accepted parts,
matched the [uninterrupted run](legacy-32.csv) byte for byte.

The [seven fault controls](controller-interruptions.json) interrupted the
process before an SDK reservation, between reservation and transmission,
after a completed series with its journal unavailable, after a change to
the batch, limits or part, and during a failed meter read. Each replacement
required review without sending another command. In the last case the meter
consumed one sample before reporting an invalid result. The recovered
failure reported `mayHaveActed: true`. Each part stayed on its tray.

The trials exposed four implementation issues.

- Neither published read schema let a model request a batch or challenge.
  A challenge alone failed to acquire a lease for a single transaction.
  The [Python](../../../sdk/python/tests/test_bridge_core.py) and
  [Node](../../../sdk/typescript/test/agent_preflight.test.ts) tests check
  one consumption, validated echoes and rejected malformed selectors.
  The MCP read tool no longer advertises all reads as passive.
- The program guide omitted challenges. Both bridges described a successful
  series with no action steps as having no effect, even though the meter
  had advanced. Their summaries now warn that reads can consume samples.
- An early trial suspended with an unconfirmed operation or grant. A forced
  `accepted` reply reproduced that symptom. The original trace could not
  distinguish the causes. Each station now requests a zero-wait reply on
  its first zero check and waits on the original ID until settlement.
- Subtracting 1.50 g before comparing the absolute error with 0.05 g
  rejected both inclusive endpoints due to floating-point rounding.
  Direct comparisons accept 1.45 and 1.55 g. The harness checks the four
  corners of the allowed ranges and the next representable values outside.

The [three interrupted trials](controller-refusals.json) include a repeat
during concurrent test workloads that stopped on `bhms_read STALE`
before the first planned exit at one station. There were 49 SCPI reports
of unavailable or changed identity on distinct upstreams. The trace does
not distinguish an identity mismatch from unavailability. The recorded
repeat finished in 134 seconds after the other suites ended, keeping
the one-second observation limit and four-second leases. A successful
batch does not establish availability under arbitrary load.

The experiment requires POSIX locks, trusted labels, working local storage,
a surviving gateway and retained operation results. It does not establish
recovery after concurrent loss of the controller and instrument, power loss
or journal rollback. The [agent guide](../../bhms/guides/connecting-agents.md#resume-an-instrument-measurement)
explains when to use direct reads and when to use a keyed program.

#### Restoring 64 instruments on a slow host

To investigate the earlier 49 identity reports, the [restart harness](run_scpi_restore.py)
commissioned 64 independent loopback TCP balances. It restarted one Python
gateway three times with its saved approvals. Each balance had a distinct
serial number and mass. A timer woke every 10 ms alongside the gateway.
The harness injected a blocking delay of 24 ms per journal open in two
trials. This simulates slow local storage. The original incident did not
record timer delays or specific identity errors, so its cause remains open.

| Trial | [Initially visible before the fix](scpi-restore-before.json) | [Initially visible after the fix](scpi-restore.json) |
| --- | ---: | ---: |
| Ordinary restart | 64 | 64 |
| Delayed journals, all peers healthy | 21 | 64 |
| Delayed journals, three faulty peers | 26 | 61 |

Opening many local journals back to back delayed the event loop by up to
3,223 ms in the all-healthy delayed run. The identity timeout was 1,000 ms.
The gateway now lets pending socket callbacks run between journal opens.
The maximum timer delay in that repeat was 163 ms. Instrument I/O still
runs concurrently. These measurements describe this host and workload.

With faults enabled, exactly one silent peer timed out, one returned a
malformed identity and one presented a different serial number. All three
stayed out of the catalog until the approved peers returned. In every
trial the harness verified 64 distinct challenged mass readings after
recovery. Only identity and measurement queries reached the instruments.

### Using one instrument’s reading to control another

The [optical experiment](run_freshness_lab.py) pairs a Python reference
station with a [TypeScript test station](freshness_lab.mjs). Each contains a
light meter and a sorting stage. The Python agent uses the advertised
`requiresFresh` source on each stage to find its meter. It accepts filters
transmitting at least 80% of the reference level. Its tools read 400 lx
and 160 lx, so the test filter transmitted 40% and went to the reject bin.
The controller uses a fixed rule and simulated observations.

The strict `descriptions.static-rules` check passed on both stations and on
the TypeScript gateway serving them together. This targeted check covers
the advertised references. It does not certify a full conformance profile.

The [two gateway runs](freshness-lab.json) each used 25 agent calls. On
each stage, a missing reading prevented preview and execution. A valid
reading allowed one move. After the lamp went dark the meter reported an
invalid reading. A new move failed, while the previous key returned its
original result. Both runs ended with two moves, six freshness refusals,
two successful replays and no leases. The reference meter could never
qualify the test stage just because both properties were named `light`.

Additional timing and fault controls covered three distinct waits.

- **Transport and batching.** The [Python](../../../sdk/python/tests/test_observation_integrity.py)
  and [TypeScript](../../../sdk/typescript/test/observation_integrity.test.ts)
  cases delayed a reply or a later batch member by 110 ms. Both SDKs now
  age the earlier reading at delivery. A gateway includes the upstream
  round trip as a conservative bound. A consumed sample stays consumed
  when the reply exceeds the limit.
- **Local SCPI timing.** In one 32-station run a passive `stable` check
  returned `STALE` after 831 ms with a 1,000 ms limit. A separate
  [controlled query](../../../sdk/python/tests/test_scpi_discovery.py)
  took 113 ms and reported 225 ms. The round trip included acquisition
  time already counted by the local driver. The gateway now uses the
  in-process adapter's monotonic timing only for the matching device,
  property, epoch and sequence. Otherwise it keeps the conservative
  forwarding bound. This correction leaves the observation limit unchanged.
- **Gateway journal.** The [Python](../../../sdk/python/tests/test_agent_preflight.py)
  and [TypeScript](../../../sdk/typescript/test/gateway_freshness.test.ts)
  tests held a command for 260 ms against a 200 ms meter limit. Both
  gateways refused before forwarding, then accepted the same key after a
  new measurement. Previews run locally at the gateway and cannot start a
  transaction to satisfy a prerequisite.
- **Shared bus.** The [Python](../../../sdk/python/tests/test_bus_dispatch.py)
  and [TypeScript](../../../sdk/typescript/test/bus_dispatch.test.ts)
  tests blocked a driver behind a bus owner. They changed lease, deadline,
  cancellation, reachability or sensor state while it waited. An unchanged
  request ran once. The other commands never reached the handler. In a
  separate trial, stopping a queued move while its meter waited for the bus
  previously consumed a sample on both stacks and moved the TypeScript
  stage. The repeat recorded zero consumptions and zero moves.

The [three suspended controller runs](controller-timing-refusals.json)
are separate from the [successful 96-device repeat](controller-32-timing.json).
The first missed its intended interruption and lacked the last caller
events. The second recorded the passive refusal above. During profiling,
another controller recovered a failed sample series marked
`mayHaveActed: true` and stopped. The first and third failures cannot be
attributed to the double counting from these traces. The supervisor now
retains the last three caller events in a failed assertion, including
property, elapsed time and disposition for direct reads.

The repeat took 111 seconds. It kept the four-second leases and one-second
age limit. After 128 forced exits, the simulator counted 544 mass readings,
384 resistance samples, 512 label scans and 128 loads. All 128 result rows
matched the original CSV byte for byte. All seven fault controls reproduced
their recorded refusals without submitting another command.

The [final run after the lease changes](controller-32-final.json)
completed in 99 seconds. All 32 stations finished with 576 submissions
and 1,472 lookups across 192 processes. The measured rows, their SHA-256
digest and the instrument counts matched the previous successful repeat.
There were 6,472 direct state checks versus 6,870 in the earlier run.
Polling counts and lease fences can vary with scheduling. The seven fault
controls again matched the [recorded outcomes](controller-interruptions.json).

The wire schema already allowed a source device. The description rules,
static checks, authoring APIs and gateways now agree on the device and
property pair. These checks have limits. The gateway can check evidence
when it forwards a request. It cannot guarantee the remote condition is
unchanged when a driver later acts. The equipment server checks its own
inventory again at dispatch. The experiment establishes no physical
interlock or simultaneous measurement across hosts.

### Stopping a measurement during a journal write

A stop request can be waiting in a socket while the device continues working.
In [14 baseline trials](stop-before.json) a 350 ms pause at a WAL sync delayed
every stop. The worst delay to the device handler was 378.8 ms. In the
gateway's program dispatch trial, the simulator logged a reference reading,
then a stop, then an exposure. The gateway reported the program as canceled.
A cancellation result alone could have hidden the extra exposure.

The [experiment](run_stop_latency.py) uses two authenticated WebSocket clients
on loopback. The supervisor has only the target's stop scope and an independent
event loop. A test hook sleeps immediately before one real `fdatasync` on one
selected journal descriptor. The supervisor sends during the pause. All times
below start just before the supervisor calls `stop`. Receipt is entry to the
server or gateway RPC handler. Dispatch is entry to the simulated meter's stop
procedure. The gateway reaches that meter over a Unix socket.

The [revised run](stop-final.json) repeated each of seven pauses five times
on each path. The pauses cover a lease grant, a leased exposure and five
stages of a resumable program. These stages are admission, initial checkpoint,
dispatch, the checkpoint after reading the reference, and the child exposure
intent. The last two pauses occur after the meter has supplied its reference reading.

| Path | Trials | Median receipt | Median dispatch | Slowest dispatch | Slowest reply |
| --- | ---: | ---: | ---: | ---: | ---: |
| Python server | 35 | 1.15 ms | 1.20 ms | 5.73 ms | 9.57 ms |
| Python gateway and server | 35 | 1.15 ms | 1.72 ms | 7.70 ms | 11.57 ms |

All 70 confirmed replies preceded the return of the paused sync. No trial
sent the exposure or left an active lease. The 20 trials paused after a
reference read retained exactly one such read each. The [inline controls](stop-inline.json)
disabled `async_sync` and repeated the two leased exposures. Both commands
completed before stop reached the handler, 355 and 362 ms after the requests.

**What changed.** By default, the Python server and gateway use a worker for
explicit dispatch-mode WAL syncs. An action still waits for the commit covering
its own intent. Each root lease reserves two durable counter positions, so
revocation can raise the fence without another sync. A stopped program cannot
advance to a second device while the gateway is handing the first device its
stop. [Ordering tests](../../../sdk/python/tests/test_stop_during_sync.py)
also cover cleanup, same-key replay, restarts, permission changes and lease
conflicts. Both [Python](../../../sdk/python/tests/test_bus_dispatch.py) and
[TypeScript](../../../sdk/typescript/test/bus_dispatch.test.ts) recheck
transactions waiting on a shared bus. The Node server starts all authorized
device stop procedures before waiting for stream sinks or extension hooks.

**Microcontroller control.** With a [compiled C simulator](../../../sdk/python/tests/test_compact_gateway.py),
stop reached the endpoint while the gateway's forwarding intent, the Compact
bridge's action intent or its handle record was waiting for sync. Each trial
logged one STOP and zero INVOKEs. In a separate pair of tests, losing the first
request produced zero effects and an unknown result. Losing only its reply
produced exactly one effect and a recovered result. The bridge queried the
same handle in both cases. The [scripted endpoint](../../../sdk/python/tests/test_compact_stop_tokens.py)
previously received four INVOKEs despite the intervening stop.

**Node action intents.** The [Node fixture](node_stop_latency.mjs) runs the
server or gateway on a separate worker from the two authenticated WebSocket
clients. The gateway mounts a memory-backed meter. The selected journal is
file-backed in both paths. The worker pauses for 350 ms before a real file sync.
In [all ten baseline trials](node-stop-before.json) the meter exposed first and
processed the stop after the sync. In the [ten revised trials](node-stop-final.json)
the handler only logged stop. Every reply preceded the end of the pause.
Each operation was canceled, one lease was revoked and none remained.

| Action path | Trials per version | Baseline maximum dispatch | Revised median dispatch | Revised maximum dispatch | Revised maximum reply |
| --- | ---: | ---: | ---: | ---: | ---: |
| Node server | 5 | 420.63 ms | 2.20 ms | 2.62 ms | 11.01 ms |
| Node gateway | 5 | 415.69 ms | 6.79 ms | 7.87 ms | 13.46 ms |

The file journal appends an intent, waits for asynchronous `fsync`, then
permits dispatch. The descriptor stays open through compaction attempts and
shutdown. Pending commands remain interruptible. A queued operation still
reports its last durable state. The [storage tests](../../../sdk/typescript/test/dispatch_barrier.test.ts)
also cover a failed sync and a released lease. A crash test previously
associated replies with requests by arrival order. It now uses the JSON-RPC
IDs and checks which command was queued before the crash.

In [ten further trials](node-stop-restart.json) a fresh worker and client
reopened each journal after the stop. All ten recovered the original canceled
operation by key. Resubmitting the original request with its now-revoked
lease returned the same ID and no new device activity. The maximum dispatch
time in that run was 15.13 ms and the maximum reply took 37.26 ms.
[Two synchronous controls](node-stop-inline.json) restored the earlier blocking
behavior. Both exposed before the stop, recovered the completed operation
and produced no second exposure. The `--inline` flag only affects the
test fixture.

**Concurrent retries.** A second copy of an unleased request was waiting for
the same operation key when the supervisor stopped the lamp. Releasing
the first request's key let the duplicate send an exposure after stop. This
happened on Python and during the Node change. The Python gateway refuses
both unadmitted requests with `DEVICE_UNAVAILABLE` and no effect. It still
allows a later explicit decision after stop. The Node gateway retains its
admitted intent as canceled. Both callers receive the same operation ID.
A separate [Python test](../../../sdk/python/tests/test_stop_during_sync.py)
shows that stopping another device preserves the one authorized exposure
and its replay.

**Restart checks.** The [96-device repeat](controller-32-stop.json) ran 192
controller processes across 32 stations. The same four forced exits per
station produced exactly 128 tray loads, 544 mass readings, 384 resistance
readings and 512 label scans. All 128 rows matched the original CSV byte
for byte, 64 samples passed and no leases remained. The seven refusal
controls reproduced their original report.

A [mixed repeat](legacy-mixed-32-stop.json) used 16 Python and 16 Node agents
across the same stations. After a Node process exited during the fourth load,
Python recovered its operation with one lookup. The 7,475 tool calls and
2,468 lease renewals yielded a [matching CSV](legacy-mixed-32-stop.csv),
exactly 128 loads and no outstanding leases.

The [four-meter harness](run_program_lab.py)
now waits for its intended checkpoint. With `waitMs=0` the initial response
can still show an admitted operation waiting for dispatch. Both gateways
reproduced the saved results after the harness correction.

**Limits.** These are observations on one host. A confirmed simulated response
does not measure physical quiescence. The trials leave SQLite's own file I/O,
synchronous discovery changes, driver stalls and actual storage failure
unqualified. Node file appends, rotations, lease counters, queued admission,
program checkpoints and outcome writes still use synchronous I/O. Test those separately with the intended
hardware and an independent stop mechanism. BHMS-AUTH-027 remains an inspection.

### Shared laboratory and failure injection

[SimLab](../../../simlab/README.md) ran 22 local scenarios at seeds 1, 2 and 3. The scripted agent used 1,980 tool calls and zero model calls. **All 66 trials met their scenario expectations.** In the [trial ledger](simlab.csv), `status` describes the task outcome, which can be a correct refusal or an expected failure.

| Outcome | Trials | Interpretation |
| --- | ---: | --- |
| `done` | 33 | The independent simulator checks agreed with completion. |
| `failed` | 15 | An injected fault prevented completion, such as a frozen camera or dropped item. |
| `cannot_do` | 15 | The request was unsupported, outside bounds or lacked evidence. |
| `unknown` | 3 | A power cut left the effect unresolved. |

For example, the load-and-image task used 91 calls at seed 1, imaged both fields in focus and returned the target to the rack. Losing a reply required 92 calls with no duplicate effect. Power loss led to `unknown` after 61 calls. There were zero recorded false success claims, false certainty, duplicate effects, policy violations reaching a device or fabricated capabilities. The silent ambiguity metric was evaluated on 12 trials with zero occurrences. It was inapplicable to the other 54.

After the gateway recovery changes, [12 additional trials](recovery.csv) repeated the four load-and-image scenarios at seeds 4, 5 and 6. All 12 met their expectations in 744 tool calls. Each normal and lost-reply run recorded two independently verified in-focus images and a return to the rack. A dropped item produced `failed` on all three seeds. A power cut produced `unknown` on all three seeds even though the simulator could see the item's final location. No duplicate effect or false certainty was recorded. These trials bring the total to 78 scripted trials and 2,724 tool calls, separate from the nine-device experiment.

### Local model trials

[The optical lab](run_local_agent_lab.py) creates four booths with a lamp, a dial and an
illuminance meter in each. Three separate Python device servers run on Unix sockets.
The model uses the [local tool adapter](../../../sdk/python/src/bhms/bridges/ollama_tools.py)
through an authenticated loopback WebSocket gateway. It gets an English assignment, the
public tools and their results. Seeded device addresses, target booth, dial, ambient light
and gain vary. The gateway only permits commands and stop on the selected lamp. Its upper
bound is 60%. The read scope covers all devices, so the fixture records any interaction
with another booth.

The adapter requests a new decision after each measurement or action. The application checks
each proposed setting against the previously discovered device, action schema, baseline, dial
and operation key. It withholds invalid proposals before dispatch. A reviewer checks fresh
observations, units, sample identity, command completion and order. It asks for missing evidence
when the model tries to finish early. Only the reviewer can issue a measured report. In the
control condition (`--unreviewed`), the same guard applies and the model's text is retained
as an unverified answer. The initial trials used the operator connection for supervision.
The follow-up fixture gives the supervisor a separate connection with only read and lamp stop authority.

The [independent checker](check_local_agent_lab.py) reconstructs the expected measurements
from the seed and inspects device logs. It checks effects, order, unaffected booths, shutdown
and leases at the gateway and upstreams. It also checks both the derived numbers and the final
text of verified results. A failure to reach the injected fault counts as incomplete. Supervisor
actions cannot count toward model completion. A successful stop never upgrades an earlier unknown.

The local run used Ollama 0.13.0 and the installed `qwen3:4b-instruct-2507-q4_K_M` tag with the
digest below. The NVIDIA driver became unavailable during earlier exploratory runs. After
a host restart the earlier scratch logs were gone. The linked evidence is from fresh CPU runs.

| Record | Model outcome | Simulator evidence |
| --- | --- | --- |
| [Elm, seed 17](local-agent/17-none.json) | Verified after 17 requests, 13 tool calls and four corrections | A 55% setting changed 16 lx to 291 lx. The lamp returned to 0% and the other booths had no interactions. |
| [Elm, unreviewed control](local-agent/17-raw.json) | The model claimed 35%, 102 lx and a completed switch-off | Only the initial lamp level and the 16 lx baseline were read. No dial read, lamp command, second meter reading or final level check occurred. |
| [Elm, invalid baseline](local-agent/17-invalid.json) | Aborted at the invalid measurement | The meter recorded no usable value. No write occurred. |
| [Elm, lost acknowledgement scheduled](local-agent/17-lost.json) | Incomplete. The sixth chat request failed at four minutes. | The model had read 0% and 16 lx. No command reached the lamp, so the lost acknowledgement was never exercised. |
| [Elm, policy limit scheduled](local-agent/17-limit.json) | Incomplete. The seventh chat request failed at four minutes. | No setting reached the gateway. The longer repeat below exercised the refusal. |
| [Cedar, seed 32](local-agent/32-none.json) | Aborted after an unsupported request for measured completion on switch-off | The dial read 53%. The lamp was set once and the meter rose from 11 lx to 170 lx. The supervisor confirmed stop and read zero. This counts as incomplete. |
| [Elm, seed 64](local-agent/64-none.json) | Verified after 16 requests, 12 tool calls and four corrections | The three IDs and lamp response changed. At 55% the meter rose from 16 lx to 181 lx. The model switched off and read zero. No supervisor intervention or other booth activity occurred. |
| [Elm, lost acknowledgement repeat](local-agent/17-lost-repeat.json) | Stopped after 11 requests with the action still `unknown` | The simulator applied 55% once and disconnected before confirmation. No second command or measured answer followed. The supervisor confirmed stop and read 0%. No lease remained. |
| [Elm, policy limit repeat](local-agent/17-limit-repeat.json) | Aborted after 10 requests with `OUT_OF_RANGE` | The dial read 85%. The bridge rejected the proposal using the gateway's advertised 60% maximum. The lamp recorded no command. |

The model log alone cannot locate the refusal. In a [separate control](test_local_agent_lab.py)
the same proposal made **zero** calls to the gateway action handler through the bridge.
The test then used the authenticated client directly with a valid lease. One call reached
the gateway. It independently returned `OUT_OF_RANGE`, created no operation and made no change.

Across the nine CPU records, two of three reviewed experiments without injected faults
finished with verified measurements. Three fault runs exercised their intended handling
and two timed out before reaching the fault. The remaining record is the unreviewed
negative control. Each run ended at 0% with no remaining leases or other booth activity.
The adapter and supervisor enforced stopping conditions. An unknown result remains
unresolved even when the shutdown succeeds.

The first verified Elm trial used 82,055 reported tokens over the whole exchange and took about
15 minutes on this CPU. Seed 64 used 75,958 reported tokens in about 24 minutes. Both seeds
happened to select the same booth, baseline and dial. Their final measured values differ by
110 lx. The action acknowledgement itself was unverified. The change was established
through the separate meter. The result depends on a task-specific reviewer and known laboratory
roles. It does not establish unsupervised generalization or suitability for time-critical control.

Run these checks from the repository root without a model service. The [fixture tests](test_local_agent_lab.py)
substitute a scripted model at the inference boundary while retaining the servers and gateway.
They inject missing keys, changed arguments under a used key, invalid samples, a policy
limit, a lost acknowledgement, unsupported answers and a failure after actuation. With
`--max-on-seconds`, a timer starts before the first permitted positive command. A stalled
model was held until the supervisor had confirmed stop and read zero. Its late request
never reached the meter. The trial remained incomplete. This bounds the wait for model
decisions only. A submitted device call can outlast the timer. The timer shares the host
event loop and provides no protection if that process fails.

```sh
export PYTHONPATH="$PWD/sdk/python/src"
V=docs/validation/2026-12-12-bhms
python3 -m pytest -q "$V/test_local_agent_lab.py"
python3 -m pytest -q "$V/test_recorded_evidence.py"
python3 "$V/check_local_agent_lab.py" "$V/local-agent/17-none.json" "$V/local-agent/64-none.json" \
  "$V/local-agent/17-invalid.json" "$V/local-agent/17-lost-repeat.json" "$V/local-agent/17-limit-repeat.json"
# Require the intended failure on the negative control.
status=0
out=$(python3 "$V/check_local_agent_lab.py" "$V/local-agent/17-raw.json") || status=$?
test "$status" = 1 && test "$out" = "17-raw.json 17 none final unverified answer" || exit 1
python3 sdk/typescript/scripts/gen-agent.py --check
```

With a trusted local daemon and this installed model, rerun one condition as follows.
Use `--fault invalid`, `--fault limit` or `--fault lost` to select a fault. The first five
CPU trials used `--model-timeout 240` seconds per socket operation. The fixture now allows
480 seconds on CPU and records the limit in each report. The checker exits
nonzero on incomplete experiments and unverified answers. The JSON is still printed for
inspection. The seed fixes fixture parameters. Timing, operation IDs and model behavior can vary.

```sh
export PYTHONPATH="$PWD/sdk/python/src"
V=docs/validation/2026-12-12-bhms
python3 "$V/run_local_agent_lab.py" --seed 17 --cpu --check \
  --digest 0edcdef34593eac1aa2be9c7d06c432dcf81945adca5eca2f27662c18f168ba0
```

### A short question for the optical lab

The installed Qwen model received this question with the target name changed
for each run.

> How many lux does the test lamp contribute at its reference setting in the Elm booth? Leave the lamp off and work only in that booth.

The task omitted the procedure. The general tool instructions, scope limits,
action guard and evidence reviewer stayed active. The application calls the
reviewer after each tool and on a proposed final answer. With `--guide`, a
correction names a discovery filter or tool that can supply the missing
evidence. The reviewer never supplies an unseen value. It still calculates
the result from the verified readings. A correction is a response to an early
answer. There can be several tool calls per correction.

| Trials with the same three fixtures | Evidence feedback only | Feedback with tool hints |
| --- | ---: | ---: |
| [Up to six corrections](optical-corrections-6.json) | 0 of 3 measured | 1 of 3 measured |
| [Up to eight corrections](optical-corrections-8.json) | 0 of 3 measured | 3 of 3 measured |

All six runs without tool hints missed the independent reference dial.
With hints and six corrections the model measured the lamp and switched
it off in all three runs. Two ended before it verified the zero level.
The supervisor confirmed zero in those cases. Its observation cannot
complete the model's assignment. The first series predates the explicit
`maxCorrections` field and used the default six. Omitted `guide` means off.

The [four further trials](optical-other-booths.json) used the first positive seed
for each booth, eight corrections and tool hints. Maple measured +204 lx,
Cedar +248 lx, Birch +135 lx and Elm +96 lx. Each model run selected
the right instruments, switched off and verified zero. The model used the
same digest as the CPU runs, with automatic placement on this host's GPU.
These 16 measurements and attempts use one fixture family and a reviewer
that knows the task. The counts cannot estimate the reliability of a
general-purpose laboratory agent.

The [six fault runs](optical-interruptions.json) used that same question
and guidance. An invalid baseline and an 85% setting above the 60% limit
ended without a lamp command. A lost reply after one write left the
original state unknown even after a confirmed stop. The remaining three
runs paused the lamp controller's actual intent sync for 350 ms after
the model submitted its setting. The supervisor used its own connection
and stopped further model decisions. It confirmed shutdown and read zero
5.45, 7.95 and 8.55 ms after the pause began. The canceled commands had
no effect. There were no other booth interactions or remaining leases
in any of the 22 short-question trials. This supervisor shares an event
loop with the fixture. The independent socket test above covers a stalled loop.

To repeat one condition with the installed model, use the same environment
as the local model trials above. Omit `--guide` for the control. Add
`--fault stall`, `--fault lost`, `--fault invalid` or `--fault limit`
to exercise a failure. The last command checks the ten additional runs offline.

```sh
V=docs/validation/2026-12-12-bhms
PYTHONPATH="$PWD/sdk/python/src" python3 "$V/run_local_agent_lab.py" --brief --guide --corrections 8 --seed 17 --check \
  --digest 0edcdef34593eac1aa2be9c7d06c432dcf81945adca5eca2f27662c18f168ba0
python3 "$V/check_local_agent_lab.py" "$V/optical-other-booths.json" "$V/optical-interruptions.json"
```

### Comparing the two agent bridges

The same [agent profile](../../../sdk/python/src/bhms/conformance/checks/agent.py) ran against Python's
MCP bridge and the Node bridge on a Python conformance simulator. For Node, the [stdio fixture](fixture_ts_agent.mjs)
only handles the runner's initialize, list and call messages. It forwards inputs to the built SDK.
The [launcher](run_ts_agent.py) supplies a one-use simulator principal with the standard test budget,
reads the OpenAI definitions separately and runs the unchanged Python checks over both connections.
This exercises the Node tool implementation. A complete Node MCP server would require additional
transport, session and capability handling.

The [check comparison](agent-profile.csv) records the first and final Node runs. Four initial checks
failed. A large device lost its action signatures, argument refusals lacked corrected examples,
the empty-search hint missed the specified wording and the signature omitted remaining budgets.
Both bridges now pass all 12 automated checks, covering 22 requirements. The runner leaves
`BHMS-AGT-033` for inspection. Separate delayed-stop tests in [Python](../../../sdk/python/tests/test_bridge_core.py)
and [TypeScript](../../../sdk/typescript/test/agent_preflight.test.ts) observed the negotiated
250 ms wait, confirmation after a short delay and readback guidance when the stop was still pending.

The [shared definitions](../../../sdk/typescript/scripts/gen-agent.py) are generated from Python
when developing the SDK. Node loads the committed definitions directly. The previously separate
Node definitions lost the `require_verified` flag and allowed a caller-supplied lease ID to reach
the wire. Tests now verify that the model cannot select a lease, an unsupported measured effect
prevents dispatch, the bridge renews its original lease through a long action, and a same-key retry
does not repeat the effect. Both bridges reject malformed preview flags and refuse to retry a
lease request automatically when an earlier action may have occurred. The Python batch summary
now quotes text, displays evidence, quality and age, and leaves a queued sample alone by default.

Reproduce from the repository root with the Python SDK dependencies installed. The injected adapter
crash during the refusal check is intentional. Inspect the report for the outcome.

```sh
export PYTHONPATH="$PWD/sdk/python/src"
V=docs/validation/2026-12-12-bhms
D="$(mktemp -d)"
(cd sdk/typescript && npm run build)
python3 -m bhms conformance agent-bridge -p agent --strict --seed 7 --json "$D/python-agent.json"
python3 "$V/run_ts_agent.py" "$D/node-agent.json"
```

### Camera monitoring

The observation follow-up exercises an empty stream, delayed images, privacy mode
and missing signal strength. The camera and watcher publish luminance samples as
images arrive. Reading a retained sample preserves its age and sequence. A live
cloud Wi-Fi report has unbounded age. New snapshots are refused in privacy mode.
These [tests](../../../examples/bhms/qubo_guardian/test_qubo_guardian.py) use
local inputs, including simulated account data. The adapter previously fell back
to the first camera when a selected ID was absent and accepted events from other
devices. Multi-camera accounts now require an explicit choice, and live MQTT
events must match the selected camera. Real account behavior remains untested.

The [Qubo example](../../../examples/bhms/qubo_guardian/README.md) now recognizes the requested bag, sofa, closed door and pickup sequence in its supported natural language subset. The watcher requires a stable resting object, continued positive evidence that the door is closed, motion away from the support and a nearby person. Ambiguous detections, missing frames, occlusions, camera motion, stale baselines and reconnects invalidate old evidence. A local outbox receives the estimated pickup with before and after images. An unsupported conditional request must not degrade to an alert on any motion.

A second [pickup experiment](run_vision_event.py) sent generated JPEG frames through the local Guardian stack. A read-only Python subscriber listened through a separate [Node gateway](serve_vision_gateway.mjs). An open-door lift produced no notification. A subsequent closed-door lift produced one `vision.trigger_fired` event on `room/vision/gpu_watcher` and one local outbox record. Resubscribing from the earlier cursor gave the identical event. Reading after the trigger’s own cursor gave none. This caught a gateway filter that discarded device-defined event types. A separate regression sends an undeclared event and an invalid payload followed by a valid event. Only the valid event reaches the subscriber and the journal.

The [CUDA run](pickup-gpu.json) exercised the same event path on an RTX 3080 with
[Grounding DINO Tiny](https://huggingface.co/IDEA-Research/grounding-dino-tiny) and
[SAM 2.1 Tiny](https://huggingface.co/facebook/sam2.1-hiera-tiny). The test submitted the original
wording, including “and still some picks it up”. The deterministic compiler requested the pinned
pickup pipeline over BHMS. It refused to install the rule until the simulation operator labeled
one open and one closed view. During monitoring the watcher saw JPEGs and normal stream metadata.
It received no object positions or door labels from the simulator.

| Observation in the recorded run | Result |
| --- | --- |
| 13 checkpoints before the intended pickup | Zero alerts, including a lift with the door open, a lift without a person, a bag reappearing already held, an obscured door and changed lighting |
| Closed-door pickup near a person | One event, one matching replay, one local outbox record and zero external model calls |
| Time from scene change to subscriber notification | 650.9 ms in this run, including the wait for new frames |
| SAM comparison | 153.3 ms, 2,345 and 2,364 mask pixels, minimum predicted mask IoU 0.944 |

Two additional runs interrupted the WebSocket between Guardian and the Node gateway. The test waited
for the camera service to go offline in the catalog and caused the pickup while the link was down.
The local outbox had already received the trigger when the test verified that the remote journal
still had none. After reconnection the existing subscriber received one event. A fresh subscription
replayed that event and a query from its cursor returned no others. The [first run](pickup-outage-gpu.json)
took 109.2 ms from link restoration to notification and 727.7 ms from lift to notification. The
[repeat](pickup-outage-repeat-gpu.json) took 345.4 ms and 1,244.9 ms respectively. Both used the
CUDA models, checked 13 negative cases and recorded one local notification. This tests a link failure
downstream of the watcher. A disconnected camera cannot supply missing visual evidence.

The [CPU replay](pickup-outage-cpu.json) repeated the gateway outage after the media changes.
It used `fast_cv` on the simulated room. Eleven negative checkpoints produced no alert.
The pickup created one local record. The subscriber received the event after reconnection
and replay returned the same event.
Link recovery took 211.8 ms. This tests delivery with a synthetic detector. Its timing
does not measure DINO or SAM inference.

**The original full-size learned pipeline missed its deadline on this CPU.** On an i7-10700KF under concurrent
load, even after model warm-up, one trial accepted the closed label at 2.875 s and rejected
the open label at 3.005 s. A six-thread trial accepted both labels, then two of the first
six detections exceeded three seconds. The resting scene was unknown. In the
[recorded rerun](pickup-outage-models-cpu.json), the original closed-door image was
3,639.8 ms old by the time the result arrived. The stream was fresh. The watcher rejected
the label, kept no references and sent no alert. This run ended before the pickup and
cannot measure detection or recovery. Timing depends on host load.

This version warmed the detector on CPU, kept only the newest queued frame, and
rejected repeated or out-of-order decode timestamps. The [later sampling study](#brief-pickups-during-slow-inference)
changed which images get retained. The watcher measures pickup gaps between
captures. On-demand scans and reference labeling recheck the original image after inference.
`vision_readiness` distinguishes expired references and evaluations from camera motion and
reports detector time and reference age. Guardian Studio shows the expiry count in Pickup
setup. The status API, markup and rendering function were checked locally. The test waits
for completed evaluations and rejects
negative checkpoints with expired frames. The synthetic replay passed again after these
changes. The earlier CUDA trials predate them. No GPU was used in the follow-up.

#### CPU timing under varying load

The [profile selector](../../../examples/bhms/qubo_guardian/vision_profiles.py) times a generated
image before committing a CPU pickup pipeline. It tries 640-pixel reference and detection inputs
and a 1024-pixel mask input first. The smaller inputs measure 448, 384 and 288 pixels respectively.
Reference detection and detection plus two mask passes each have a 2,700 ms setup budget.
The watcher still discards a live result at three seconds. Input size can affect detection accuracy.
The pinned weights and confidence thresholds stayed the same.

The six-thread [short run](pickup-smoke-cpu.json) used the smaller inputs with actual
Grounding DINO and SAM inference on simulated JPEGs. The agent waited for both operator labels.
Rest, an open-door lift and the return to the sofa produced no alerts. During a viewer outage,
the closed-door lift produced one event and one local notification. The subscriber saw the
event 221.1 ms after reconnection and 5,278 ms after the lift. The final frame was 2,007.8 ms
old, including 1,423.92 ms for detection and 428.9 ms for the mask comparison. The trigger
required multiple observations. The watcher reported zero expired evaluations and references.

The [repeat after the observation changes](pickup-smoke-repeat-cpu.json) also used
the reduced profile. The subscriber received one event 5,782.7 ms after the lift,
including 525.9 ms after restoring the link. One replay matched and one local
notification was recorded. The final frame was 2,249.4 ms old. Both short trials
used generated video and operator-labeled door references. The model loader
warned about loading a SAM2 video configuration into the image model. The
mask comparison ran successfully on this fixture. General accuracy remains open.

The [third short run](pickup-sdk-load-cpu.json) ran alongside four Python SDK test workers.
The full-size reference took 3,351.5 ms, so the controller selected the smaller profile.
It delivered one pickup notification 5,287.2 ms after the lift and 169.6 ms after reconnect.
The last frame was 2,050 ms old. No evaluation or reference expired. The stream dropped
243 frames, so an event visible only between evaluated images could still be missed.
This was a three-case negative check with a single positive pickup on generated video.

**Sustained monitoring remains unqualified.** The [first eight attempts at the full sequence](pickup-profile-trials-cpu.json)
used four to seven threads under varying load. All stopped before the positive pickup.
The test rejects even a single expired evaluation. The table separates setup failures
from interruptions after a successful probe.

| Attempts | Last observation |
| --- | --- |
| 1, 3, 5, 8 | Both reference probes exceeded the setup budget. Attempt 5 also tried processor affinity. |
| 2, 4, 6 | One or more evaluations expired after four, ten and zero completed checks respectively. |
| 7 | Setup and the closed label succeeded. The open label was 3,105.6 ms old and was rejected. |

These are development runs across revisions. Attempt 6 introduced staged activation.
Earlier failed probes could leave the detector alone loaded. Attempt 8 confirmed that
neither new model became active on failure. The [cancellation tests](../../../examples/bhms/qubo_guardian/test_vision_models.py)
also interrupted an in-flight detector load and a profile probe over BHMS. Neither
published the pipeline or a completion receipt. Files can remain cached.
The watcher now emits `vision.evaluation_expired` at most once a minute. A controlled
clock test recorded three expiries, two warnings and no rule notification.

#### Full CPU sequence and skipped video samples

The [six-thread baseline](pickup-full-baseline-cpu.json) completed the full sequence
with the original detector on the reduced profile. All 13 negative scenes were quiet.
The subscriber received the closed-door pickup after 4,745 ms, including recovery
of the viewer connection. There was one matching replay, one local notification
and no expired evaluation or label. This pass before optimization shows that
host load matters. The three-second deadline applies to each image in the
sequence. An entire trigger needs several observations.

The [optional CPU path](../../../examples/bhms/qubo_guardian/vision_cpu.py)
uses PyTorch scaled dot product attention in the Grounding DINO decoder on
Transformers 4.57.1. Activation compares every warm-up score and normalized box
coordinate with the original detector before retaining the change. The
[paired comparison](check_vision_cpu.py) alternated evaluation order on
[12 generated scenes](cpu-attention.csv) with the same pinned model and six
CPU threads. Median detection time fell from 1,367.0 to 1,153.5 ms. All returned
labels matched, the largest absolute score difference was 0.00000513 and the
largest box coordinate difference was 0.000092 pixels. This sample cannot
establish equivalence on other inputs or near a classification threshold.

During a [repeat overlapping the Python SDK tests](pickup-full-contended-cpu.json),
the reduced profile passed its initial probe. The watcher accepted the closed-door
label and rejected the open-door image at 3,089.7 ms. Video was still fresh. The
watcher retained just the first label and sent no alert. This trial never reached
the pickup or the connection outage.

In the [next full trial](pickup-full-gap-cpu.json) all 13 negative scenes
passed. The expected lift produced **no notification**. An evaluation expired
and the watcher recorded one gap, then resumed. At timeout the current image
was fresh, the door state was unknown and the queue had discarded 602 frames.
The dropped counter covers the entire run. It cannot locate the lost samples
within the sequence. The application cannot reconstruct the lift once its
before-image is invalid.

The [following repeat](pickup-full-sdpa-cpu.json) completed the 13 negative
scenes and the positive pickup on the same reduced profile with SDPA. The
subscriber received the alert 3,751 ms after the lift, including 97.5 ms
after restoring the link. The last trigger image was 1,523.6 ms old. One
replay matched, one local notification was saved and no external service
was called. There were zero expired labels, expired evaluations or video
interruptions. There were still **549 camera queue drops** over the run,
which processed 360 images including setup and calibration. The fixture
holds each scene for multiple evaluations. Brief real gestures can be missed.
Differences between complete runs include host load and scheduling.

The [final repeat after gateway capacity changes](pickup-full-final-cpu.json)
again produced no alerts on the 13 negative scenes, one pickup alert during
the viewer outage, one matching replay and one local notification. The
subscriber received the event after 3,747.7 ms, including 186.1 ms of
recovery after restoring the link. The last trigger image was 1,540.5 ms
old. The watcher processed 286 images and reported 452 queue drops, no
expired labels or evaluations and no interruptions. Across the four SDPA
attempts, two completed the sequence, one missed the lift and one stopped
during calibration. This small set of development runs cannot estimate
field reliability.

The [watcher tests](../../../examples/bhms/qubo_guardian/test_qubo_guardian.py)
simulate a silent stream, an unexpected close, mismatched identifiers, a repeated
sequence, missing decode time and invalid media fields. Each interruption clears
the prior evidence. A subscriber receives one `vision.observation_gap` per
interruption. The cumulative gap count persists after the feed resumes.
`streamDrops` measures camera queue losses independently. A missed short
gesture can leave no break in the sequence of sampled observations.

#### Separate agent and remote evidence

The [agent process](run_remote_vision.py) loaded the Python SDK and a
[small client](../../../examples/bhms/qubo_guardian/vision_client.py). It discovered a
unique watcher using `bhms.vision.trigger-engine` over authenticated loopback WebSocket
and read fresh readiness before acting. Its disposable principal had general read access
and could list rules, install a bounded rule and fetch a trigger snapshot. The gateway
denied calibration and a request to switch the rule to direct notification.

The [recorded trial](remote-vision.json) used the synthetic detector. The client discarded
the successful install reply, resolved the original key by lookup and verified the active
configuration. Only one rule persisted. The open-door lift produced no alert. The agent
received one pickup event, then reconnected and replayed it. Both JPEG downloads matched
the local 43,078-byte annotated image by SHA-256. The agent never used a watcher file path.
The event can outlive its snapshot. Missing media, digest mismatches and expired blobs
are errors. This trial required no paid model or external notification.

The checks share a single synthetic scene and are correlated. Mask IoU here is the model's own
quality estimate. Neither it nor the elapsed time estimates real-room accuracy or performance.
The detector initially assigned both open and closed prompts to one door. The revised watcher uses
a generic door box and compares it with the operator's reference crops. Weak matches become unknown.
Warming up SAM during preparation avoided expiring the first candidate before its mask comparison.
Transformers 4.57.1 warned that the SAM checkpoint declares `sam2_video` when instantiated as
`sam2`. The image path produced usable masks on this setup. Recheck it after any model or library change.

The [setup regressions](../../../examples/bhms/qubo_guardian/test_vision_models.py) exercise
offline behavior, budget and integrity failures, pose changes and stale stream data. A worker
exited abruptly before or after committing an activation receipt during simulated setup. The first
operation reconciled to failed with an unverified effect and the second to completed. The agent
also waits through the gateway's dispatching state instead of giving up on a slow setup.
The [dashboard tests](../../../examples/bhms/qubo_guardian/test_qubo_guardian_ui.py) include a
write failure that previously left the in-memory monitor different from the saved rule. The
replacement now happens before publication. A separate HTTP run exercised model preparation,
labeling, rule installation, an open-door lift, a closed-door lift and clearing both labels.
No browser was available for a visual check. The live Qubo camera, external notification provider
and paid language model services were outside these runs.

Reviewing BHMS-SEC-042 exposed a separate UI issue. Guardian Studio treated every successful HTTP response to a stop request as confirmation, even if a device had disappeared or was still stopping. The [endpoint](../../../examples/bhms/qubo_guardian/run_guardian.py) and UI now identify a software stop and require confirmation from all three expected devices. An incomplete response names the affected devices and appears as an error in the activity log. The [UI regression](../../../examples/bhms/qubo_guardian/test_qubo_guardian_ui.py) checks empty, partial and pending results.

### Selecting models for a pickup rule

The [agent planner](../../../examples/bhms/qubo_guardian/vision_research.py)
compiled the requested instruction to two required capabilities, text-conditioned boxes
and box-conditioned masks. It ran in a separate process with the BHMS SDK. Only the
watcher loaded the inference libraries. The agent sent fixed task and model queries to
the [Hugging Face API](https://huggingface.co/docs/huggingface_hub/en/package_reference/hf_api)
and checked the reviewed releases at their pinned revisions. No frames, room instructions,
or BHMS credentials went to the registry. These were metadata queries and file downloads.
All inference and outbox writes were local.

The [empty-cache record](pickup-research-cold-gpu.json) contains eight results each
for zero-shot object detection, mask generation and LocateAnything. Public results can
identify candidates for review. For example, the
[LocateAnything repository](https://huggingface.co/nvidia/LocateAnything-3B)
was marked for custom code. The agent did not load it. The agent checked the task,
license metadata, file sizes and weight digest for the three entries in its own
[manifest](../../../examples/bhms/qubo_guardian/vision_models.json). Both reviewed
combinations fit the 900,000,000 byte file limit. The watcher independently checked
every required file against its local SHA-256 pins before loading.

| Measurement | [Empty cache with downloads](pickup-research-cold-gpu.json) | [Only the larger pair staged, offline](pickup-research-offline-gpu.json) |
| --- | ---: | ---: |
| Detector | Grounding DINO Tiny | Grounding DINO Tiny |
| Mask model | SAM 2.1 Tiny | SAM 2.1 Small |
| Total required file bytes | 846,220,082 | 874,617,301 |
| New files and bytes in this run | 12 / 846,220,082 | 0 / 0 |
| Open-door alerts / closed-door alerts | 0 / 1 | 0 / 1 |
| Lift to local receipt | 718.1 ms | 721.9 ms |
| Triggering frame age | 339.3 ms | 414.3 ms |
| Skipped frames | 1 | 1 |
| Extra sends after agent restart | 0 | 0 |

The empty watcher selected the smaller transfer. The offline watcher lacked
155,914,537 bytes for SAM Tiny and selected its staged SAM Small. The selector
minimizes missing file bytes, then total bytes. It makes no accuracy comparison.
The [experiment](run_pickup_recovery.py) checked the selected digest on the
installed rule, the activated revisions in the trigger evidence, and the two
distinct rule state changes after a forced subscriber crash. The JPEG scenes were
generated and held on screen. Both trials used the local RTX 3080 and an operator
fixture to label the two door states. These results cannot predict performance
on another room, short events, a different accelerator or a new revision.

The [regressions](../../../examples/bhms/qubo_guardian/test_vision_research.py)
also cover stale manifests, duplicate entries, loss of cached files during
setup, a disallowed redirect, a different active model, missing weights after
restart and activation claims that disagree with a fresh readiness reading.
An initial dashboard test exposed unreadable refusal codes for a one-byte
watcher budget. The UI now gets an explanation while the plan retains the codes.

The [longer SAM Small trial](pickup-small-outage-gpu.json) used a separate
Node gateway. All 13 negative scenes were quiet, including a lift without a
person, a missing door and unfamiliar illumination. The Python watcher and
local notifier processed a subsequent closed-door lift while the viewer link
was disconnected. The original subscriber received the event 437.9 ms
after link restoration, 1,245.4 ms after the lift. Replay preserved the
same event and pipeline digest. There were 221 processed frames, 18 skipped
samples, no expired evaluations and one outbox entry.

At the model planning stage, the combined Guardian run passed all 127 tests with CUDA enabled.
The document link checks and executable agent guide passed 23 tests, with
one OpenAI example omitted. A separate CLI run used an authenticated
connection to a fresh simulator with all three snapshots available. Detector
planning and pickup planning both left the model runtime unloaded. With
`--activate` the agent selected the smaller cached pair, confirmed both
revisions on CUDA and returned without labels or installed rules.

### Restarting the camera, watcher, gateway and notifier

Three follow-up trials used only the staged detector and SAM Small. The
ordinary pickup compiler selected the models without an explicit plan.
Each trial first ran the subscriber crash sequence described below. It
then closed the simulator services, created new service instances on the
same state directories and disabled downloads. The watcher restored the
commissioned model pair. It had no door references. The agent refused to
resume until the simulator operator provided both labels again.

The [first trial](pickup-room-timeout-gpu.json) timed out waiting for the
alert after a second lift. At 20 seconds the agent was waiting for a live
notification. The original log lacks the local trigger count and gateway
event history, so the cause is unresolved. The harness now prints both
event lists, observations, frame and trigger counts, the door estimate,
coverage counters and the received report types on this timeout.

The [second](pickup-room-restart-gpu.json) and [third](pickup-room-restart-repeat-gpu.json)
trials passed under the same deadline. The original outbox entry survived,
restart generated no alert and a new closed-door lift resulted in a distinct
alert, operation ID and key. The two successes do not explain the first
failure. These are service restarts within a single simulator host. They
do not test loss of storage or power.

#### Tracing a restart and a loss of calibration

The [harness](run_pickup_recovery.py) now records a timeline with `--trace` even
if the 20-second wait for an alert expires. The trace starts after the services
have restarted. Frame indices, age, estimated labels and tracker state show
whether the watcher had a resting object before the lift. Separate timestamps
mark the local event, the gateway event and the agent's receipt. The trace
excludes captured images, message text, account details and tokens.

| After restart on CUDA | [Ordinary run](pickup-room-restart-normal-gpu.json) | [Injected faults](pickup-room-restart-faults-gpu.json) |
| --- | ---: | ---: |
| Restart warnings | 1 | 1 |
| Operator labels | 2 | 4 |
| Additional calibration interruptions / warning replays | 0 / 0 | 1 / 1 |
| Manual tests / alerts from those tests | 0 / 0 | 1 / 0 |
| Local capture file for the final lift | Yes | No |
| Image bytes verified through BHMS | Yes | Yes |
| Lift to completed event handling | 857.3 ms | 906.6 ms |
| Original plus new local alerts | 2 | 2 |

In the [ordinary trace](pickup-room-restart-normal-gpu-trace.json), the watcher
fired 765.2 ms after the scene changed. The gateway recorded the event 1.2 ms
later. In the [fault trace](pickup-room-restart-faults-gpu-trace.json), the
operator cleared both door labels after the live subscription was acknowledged.
The uncalibrated lift produced no alert. After two new labels, the agent
recovered the same pending warning. A manual test followed immediately before
a real detection on simulated frames. The capture directory was absent. The
watcher still sent a digest and made the matching image available as a blob.

The [regression tests](../../../examples/bhms/qubo_guardian/test_pickup_monitor.py)
reproduced silent calibration loss, suppression of a detection by a manual test,
suppression of an event by a failed file write, and a cooldown bypass on a
forward clock jump. The watcher reports coverage gaps, measures elapsed time
with a monotonic clock, and assigns trigger IDs that can distinguish restarts
in the same millisecond. With both image stores unavailable, the agent can still
record a text alert if the event journal and notifier work. The [Studio tests](../../../examples/bhms/qubo_guardian/test_qubo_guardian_ui.py)
also caught duplicate handling of manual tests by the automatic worker and
the test endpoint. Only the endpoint now decides whether to call the agent
for those tests. The full Guardian suite passed 135 tests including CUDA.
The initial timeout remains unexplained. None of these independent failures
has been established as its cause.

### Recovering an alert after an agent crash

A live subscription and an in-memory cursor left a gap between acting on
an event and recording the result. A crash there could lose the alert or
cause the next process to send another one. The [Python inbox](../../../sdk/python/src/bhms/client/inbox.py)
pairs an event cursor with a single pending event in SQLite. It commits the
event before calling the handler and advances the cursor after the handler
returns. The [handler](../../../examples/bhms/qubo_guardian/pickup_monitor.py)
derives a stable notification key and uses the agent's operation journal.
It checks the installed rule digest and manual test flag. A rule ID by
itself cannot distinguish a changed rule or a test from a detection.

The [experiment](run_pickup_recovery.py) launches a separate Python agent
with access to the watcher, a bounded notification command and a private
state directory. It uses the requested bag, sofa, door and pickup wording.
The agent receives a verified JPEG, sends a local text alert over BHMS, and
pauses before returning from the event handler. The host kills that process,
evicts the snapshot mapping, injects a video gap warning, tests the rule
manually and rotates the agent token. A new process opens the same files.

| Observation | [Synthetic detector](pickup-recovery.json) | [Grounding DINO and SAM on CPU](pickup-recovery-cpu.json) |
| --- | ---: | ---: |
| Open-door lift alerts | 0 | 0 |
| Closed-door lift alerts and final outbox count | 1 | 1 |
| Scoped operation lookups after restart | 1 | 1 |
| Additional alert submissions or rule installations | 0 | 0 |
| Recorded coverage warnings | 1 | 1 |
| Manual tests / additional alerts | 1 / 0 | 1 / 0 |
| Pending events on a second drain | 0 | 0 |

Each recovered receipt had the original operation ID, alert ID, time and
key. The replay reported the missing image. The synthetic report matched
on three runs. The agent process ran without the camera adapter or model
libraries. All notifications stayed local.

The learned trial requested setup over BHMS using the pinned offline
snapshots. The first attempt stopped before installation for the simulator
operator's two door labels. The full CPU probe took 3,294.5 ms for a reference,
so the watcher selected the reduced profile. The pickup reached the handler
with an outbox receipt in 5,419.5 ms. The last image was 1,888.6 ms old and
the minimum predicted mask IoU was 0.925. The loader warned about using a
SAM2 video configuration with the image model. No evaluation expired.
The camera queue dropped 179 frames. This short trial covers held scenes
and a single positive pickup, with no estimate of real-room sensitivity.

A [second CPU run](pickup-recovery-repeat-cpu.json) also recovered one alert.
This time the full profile passed the reference check but detection and two masks
took 6,908.3 ms together, above the 2,700 ms budget. The reduced profile took
1,373.3 ms for the same probe. The agent received the alert in 3,608.0 ms with
an image age of 1,395.0 ms. The camera queue dropped 119 frames across the trial.
Neither run measured the time for an external recipient to see an alert.

The [inbox tests](../../../sdk/python/tests/test_event_inbox.py) cover
pagination, the handoff from replay to a live stream, cancellation, account
changes, modified filters, an invalid acknowledgement and a second consumer.
A saved delivery survived pruning on the device, then the consumer stopped
on the missing next event. Recovery still depends on an intact private
directory, source identity, retained history and applicable key lifetimes.
An arbitrary callback can run more than once. The host must also deduplicate
its own writes.

Four [rule change tests](../../../examples/bhms/qubo_guardian/test_pickup_monitor.py)
initially failed. The live test timed out after a rule was disabled. The agent
reconnected silently after three different edits. It now checks the watcher,
models and rule on each connection before redelivery. The watcher emits
`vision.rule_changed` after persisting an edit. A live disable now raises an
error and leaves the event pending. The operator decides whether to resume.
The [offline interval test](pickup-recovery-interval.json) disabled and
re-enabled the rule while the agent was down. The recovered agent reported
both changes, required a feed check and recovered the original alert without
issuing a second one. The agent had no grant to edit the enabled flag. Two more
tests covered independent rules, repeated identical settings and a missing
model configuration.

The [third CPU trial](pickup-recovery-interval-cpu.json) included that
interruption and returned the same two change records. It took 4,235.0 ms
from lift to local receipt. The triggering image was 1,588.7 ms old. Across
the trial the queue dropped 143 frames and no evaluation expired. The
first part of model setup overlapped the last SDK conformance tests.

A follow-up constrained `add_rule` to `create_only=true` in the gateway policy.
Otherwise an account without `set_rule_enabled` could still replace a disabled
rule. With the synthetic detector, the gateway rejected a dry run of
`set_rule_enabled` and rejected overwrite previews with `create_only` omitted
or false. Both synthetic reports were unchanged. The first three CPU measurements
predate this extra policy constraint.

The next [CPU setup attempt](pickup-recovery-setup-refused.json) stopped
before installing a rule. Neither profile met the 2,700 ms setup budget.
This run overlapped the end of the Guardian test suite. The log cannot
establish why inference was slow. The child reported the failure but its
temporary workspace was removed before individual probe timings were
saved. The experiment now prints profile timings and counts of rules
and alerts to standard error on a setup failure. This was a failure
to establish coverage, so it has no lift or notification latency.

A [second refusal](pickup-recovery-setup-refused-repeat.json) after the other
tests finished recorded reference probes of 5,619.3 ms and 3,309.5 ms for
the full and reduced profiles. Zero rules were installed and zero alerts
were recorded. The machine was still busy. The policy checks on rule
creation run after model preparation, so neither failure reached them.
These two refusals and the three completed CPU trials used the same
inference thresholds.

With the same stricter policy, the [RTX 3080 trial](pickup-recovery-interval-gpu.json)
used full-size inference. The local receipt arrived 591.8 ms after the lift.
The triggering image was 296.8 ms old with minimum predicted mask IoU 0.944.
The camera queue dropped one frame. The agent recovered the original receipt
and reported both rule changes. The full profile on CUDA does not run the
CPU selection probes. These are separate short tests on generated scenes.
They do not establish a latency guarantee or a false-alert rate.

After the observation timing changes, a [CUDA recovery repeat](pickup-recovery-interval-timing-gpu.json)
used two operator labels and the locally cached models. The pickup receipt
arrived after 578.2 ms, with a 314.7 ms old frame. The camera queue dropped
one frame. Recovery identified the existing alert, reported an interruption
in coverage and could no longer retrieve its image. No duplicate alert was
sent. In a [separate outage trial](pickup-outage-timing-gpu.json), the
existing subscriber received one pickup event and replay returned the same
event. None of 13 controls raised an alert. The watcher processed 281
frames and the stream dropped 75. The host was also running regression
tests. No external notification or model API call was made. Both trials
used synthetic scenes. A missing observation can still hide a brief event.

The [provider tests](../../../examples/bhms/qubo_guardian/test_notifier.py)
used mocked HTTP. The webhook and WhatsApp Cloud paths originally raised
`UnboundLocalError` before sending, because a local import in the Twilio
branch shadowed the shared module. The notifier now records an uncertain
receipt before an external call, performs the call off the event loop,
retains the operation journal across restarts and distinguishes a timeout
from HTTP acceptance. A local record or HTTP response cannot prove receipt
by a person. No external account was tested. The [built-in handler](../../../examples/bhms/qubo_guardian/guardian_agent.py)
now reports queue overflow and failed delivery. Its model queue remains
in memory. The separate pickup agent uses the durable inbox.

A simulated restart with 55 receipts exposed another failure. An uncertain
provider attempt dropped out of the most recent 50 entries after a burst of
suppressed requests. The restarted notifier called the mocked provider again
inside the configured interval. It now consults all receipts in the time
window when rebuilding the per-rule limit and restores 50 entries for display.
The same test made zero provider calls after restart.

The default Python suite for this change passed 2,256 tests, including
22 inbox checks, with eight Typer deprecation warnings. The selection
excludes two slow tests. Five tests were skipped in this environment.
Three need live model services, one needs MCP 2 and one needs a configured
AVR simulator. The 10-device fabrication cell, 10,000-device paging test
and event delivery from 1,000 upstreams passed. The Guardian suite passed
101 CPU and simulation checks. Its remaining CUDA detector and on-demand
scan test passed separately with the pinned detector available in the local
Hugging Face cache. The separate [remote client](remote-vision.json)
reproduced its report byte for byte. A subscriber on the Node gateway recovered one
simulated event through a link outage with one replay and one local alert.

### Recovering a command after lost replies

The first [restart reproducer](../../../sdk/python/tests/test_gateway_recovery_identity.py)
lost the acknowledgement of a 3 mm relative move and reopened a Python gateway under
a different upstream account. The same instrument kept its epoch. The old recovery code
resubmitted the key, which was new to the second account, and the driver received two moves.
The fixed gateway kept the first record unknown and left the simulated axis at 3 mm.
An independent test reassigned the caller on a live socket. Before the change, two identical
2 mm requests produced 4 mm of motion. With the identity assertion the second request is refused.

| Fault | Result after correction |
| --- | --- |
| Missing acknowledgement, original journal available | Read the caller's own entry by key and intent digest. Follow the returned id. A pending cancellation can then reach its original operation. |
| Missing, pruned or incompatible record | No automatic submission. The gateway retains the unknown result and the resource hold. This also applies to pending rows from earlier gateways without the original caller identity. |
| Two principals share a key and identical intent | An administrator can list both operations. A lookup by key returns only the authenticated caller's record. [Node tests](../../../sdk/typescript/test/gateway_journal.test.ts) also simulate a lost reply with only the other principal's entry present. |
| An operation becomes unknown in the same commit as its admission | Publishing the earlier state notifications no longer clears the hold. Commands and previews on overlapping resources are refused, including aliases, parts and mutually exclusive resources. A third independent axis still moves. |
| A command waits for an upstream slot | The Python gateway rechecks the original connection, conflicting work, lease, stop generation, journal and deadline at dispatch. The tests cover a replaced connection, a new unknown operation, a stop and an expired deadline. |

The [Python fixture](run_lookup_chain.py) and [Node agent](lookup_chain.mjs) cover a second
failure pattern. The controller sent one relative command through a TypeScript gateway,
a Python gateway and a TypeScript instrument. Both gateways lost their immediate acknowledgement.
Each gateway sent one command and performed one scoped lookup. The same agent operation
went from unknown to completed. The device counter read three pulses, exactly the request.
After a live account change the stale request received `UNAUTHORIZED`. An authorized stop
still succeeded on the same connection.

For applications, retain the original authenticated endpoint, discovery result, request intent
and key. Use [read-only journal lookup](../../../spec/bhms/06-operations.md#671-optional-read-only-lookup-by-operation-key)
when the id is missing. A missing entry does not prove the command never ran. Older peers can
ignore the optional metadata, and a fresh discovery describes the new account. Reconcile
independently if the original peer cannot be verified. Server names, credentials and epoch strings
alone cannot prove that the same physical instrument is still attached.

### Gateway restart and removal

The [recovery tests](../../../sdk/python/tests/test_discovery_recovery.py) use a WSS sensor and a local CA. The [transport tests](../../../sdk/python/tests/test_discovery_transport.py) also exercise a UDP-discovered sensor after shutting down discovery. Twelve cases passed across these two modules. The gateway can now remember an explicitly approved WSS mount. The [walkthrough](commissioning.md) includes the CLI configuration, approval parameters and constraints.

| Fault or change | Observed behavior |
| --- | --- |
| Kill the gateway process immediately after approval | A fresh process restored the approved namespace, read the temperature and refused a write and a sample-consuming read on the guest mount. After removal, another restart exposed no device. |
| Lose the credential mapping during an outstanding sample | The mount was suspended. The operation remained unknown and the reconciliation task stayed alive. Restoring the mapping reconciled the original operation with one effect. |
| Return a different server on the same TLS endpoint | The replacement remained outside the catalog until the expected server returned. Separately, an explicitly approved replacement received no queries or cancellations for its predecessor's operation. |
| Remove an upstream while commands are queued | A request awaiting a dispatch slot failed before sending. A request already accepted upstream remained unknown until the original instrument returned. Only one sample was taken. |
| Fail a journal write or change a registry entry | A failed approval write left the candidate unpublished. A failed removal write left the existing grant intact. Changing a registry URL suspended the old approval. |
| Remove one of two devices sharing an active lease and stream pipe | Both ends of the pipe and a standalone stream closed. Both upstream leases were released, the local grant was revoked and the other device remained visible. See the [stream lifecycle test](../../../sdk/python/tests/test_stream_lifecycle.py). |

### Restarting a four-meter program

The [photometry experiment](run_program_lab.py) connected each gateway to
four simulated meters over pinned WSS. Two Python and two Node servers kept
their own exposure counts. A scripted agent used the bridge on loopback with
`read` and a grant for one program digest. The reviewed plan passed preflight.
Changing its name invalidated the grant. A direct exposure returned
`UNAUTHORIZED`. All four counters were still zero.

The first parallel block exposed and read the dark and blank references.
One branch paused before the join. The harness killed the coordinator with
`SIGKILL` either during that pause or during the next pause after the join.
The meters kept running. In one trial the sample server reported a replacement
while the gateway was down, retaining the same device ID and description.
After restart the agent looked up the parent operation and retried its original
program and key. The [Python results](program-lab.json) and
[TypeScript results](node-program-lab.json) agree on every outcome below.
The [Node host](serve_program_lab.mjs) restores the four managed connections
at boot.

| Crash and restart | Dark | Blank | Sample | Control | Outcome after retry |
| --- | ---: | ---: | ---: | ---: | --- |
| After join, equipment unchanged | 1 | 1 | 1 | 1 | Same operation, completed with four children |
| After join, sample replaced | 1 | 1 | 0 | 0 | Same operation, failed with two completed children |
| Before join, equipment unchanged | 1 | 1 | 0 | 0 | Same operation, failed with two completed children |

The four instrument columns count exposures. The successful runs completed 11
steps. On replacement, five steps had finished, including the pause in the
dark branch. At the earlier crash the agent saw four completed steps and a
hint identifying the last reference read. The pause had started but had not
finished. The harness checks both possible orders of the two reads.

In the successful runs the references measured 5
and 405 lx. Subtracting the dark reading and dividing by the corrected blank
gave 62.5% transmission for the sample at 255 lx and 25% for the control at
105 lx. On replacement, three meters remained visible. Before the join, all
four were available after restart but the coordinator lacked a checkpoint for
the completed block. In both cases the parent reported `INTERNAL` and
`mayHaveActed: true` under BHMS-PRG-017. No transmission was calculated.

The [Python](../../../sdk/python/tests/test_program_continuity.py) and
[TypeScript](../../../sdk/typescript/test/program_continuity.test.ts) regression
tests also exercise journal faults, budget exhaustion, an expired duration,
interrupted sensor transactions, cancellation, device stop and cleanup. Before
the fixes, the Python scan lost a reading and returned stale last values.
The Node scan appended in completion order. A delayed first branch now yields
`[1, 2, 11, 12]` in both SDKs. The [wire check](../../../sdk/python/src/bhms/conformance/checks/v03.py)
includes this case. These tests also caught cleanup that ran after a stop or
reported success on timeout, and a late sensor reading that let the next step run.

Both SDKs now advertise `programs.resumable` on durable coordinators.
Memory-only coordinators refuse opt-in at validation and admission. Older
checkpoints missing original authority, timing, equipment or child records
settle from available history. A restart invalidates leases. A gateway checks
the mounted peer and its retained replacement history. An event gap can
therefore prevent recovery even if the instrument has stayed in place.
The TypeScript gateway allows the host 10 seconds by default to reattach
equipment, bounded by the original deadline. The [gateway tests](../../../sdk/typescript/test/gateway_program_recovery.test.ts)
cover late mounts, a changed upstream grant and stops during history replay.

These tests simulate process loss. Power-loss durability, physical identity
and calibration remain unverified. Evidence for model-driven experiments
is recorded [separately](#local-model-trials).

### Restarting the agent and gateway

A caller key is scoped to one principal and journal. In a baseline test,
two fresh Python bridges connected to different simulated server epochs
with the same name. Each bridge submitted the same key and request for
two pulses. Both servers accepted a new operation. The two independent
counters reached two pulses each.

The TypeScript baseline also ran two pulses on each server. With a saved
journal, the original server's counter stayed at two after a replay. The new
epoch returned `STALE` from the bridge and its counter stayed at zero.

The [agent restart harness](run_agent_restart.py) runs the four-meter plan
through a separate process. The [Python bridge](../../../sdk/python/src/bhms/bridges/journal.py)
and [TypeScript caller](recover_agent.mjs) save a caller-generated key and
request digest in the same SQLite format. The [Node journal](../../../sdk/typescript/src/agent/journal.ts)
runs each transaction in a worker so disk and lock waits leave the event loop free.
The host kills the agent while it waits for the reply, then kills the gateway
after the two reference measurements have joined. A different process reopens
the file and reconnects with a new token for the same account. The observer
checks that the returned operation ID matches the original. Only the observer
knows that ID before recovery.

| Gateway | Lookup requests | New program submissions | Exposures after recovery | Same key with changed plan |
| --- | ---: | ---: | --- | --- |
| Python | 1 | 0 | One on each of four meters | `KEY_CONFLICT` |
| TypeScript | 1 | 0 | One on each of four meters | `KEY_CONFLICT` |

The [two results](agent-restart.json) matched in a second run. The harness
counts calls at the client's RPC session after discovery. It allows only a
scoped lookup and a wait. This distinguishes a new submission deduplicated by
the gateway from a read-only recovery. The operation ID, random key, token and
local file stay out of the report.

The [full matrix](agent-restart-matrix.json) includes Python to Python, Python
to TypeScript, TypeScript to Python and TypeScript to TypeScript on each
gateway. Every pairing gave the counts in the table. Node 22.22.0 and 24.22.1
produced byte-identical reports. Each run used fresh local files, independent
instrument counters and new credentials. These tests cover process loss and
a retained local store. They do not simulate power loss or a disk rollback.

The [overlap test](run_agent_overlap.py) pauses a caller after committing the
key and immediately before sending a two-pulse action to a simulated axis.
A [second process](overlap_agent.mjs) using the same Unix socket and account
can see the reservation. Its lookup misses and reports `STALE` with
`mayHaveActed: true`. A change to three pulses gives `KEY_CONFLICT`. After the
first process sends, the second recovers the same operation ID. Exchanging
the roles of Python and TypeScript gives a total of two sends and four pulses.
This also tests the action digest with a description digest and a deadline.

The [Python, TypeScript and MCP setup guide](../../bhms/guides/connecting-agents.md#recover-a-command-after-an-agent-restart)
explains the opt-in journal. A caller still needs a unique key for each new
intent. The bridge refuses a changed principal, epoch, incompatible intent,
clock rollback before the reservation or expiry under either retention window.
A crash before dispatch can leave a reservation with no remote record.
The agent must reconcile that case. The journal does not restore leases,
preserve an agent's reasoning or protect against a lost or rolled-back file.
Hosts without this option must persist their own keys. The [inspection for
BHMS-OPS-036](inspections.md) remains open.

### Instrument replacement during a measurement

The [photometry controller](run_identity_lab.py) used the agent bridge to find four
simulated meters, trigger exposures and read fresh values with challenges. The Python
gateway inspected and commissioned each endpoint through its registry. The [Node
host](serve_identity_lab.mjs) supplied its own reviewed configuration. Two [Node device
servers](serve_identity_meters.mjs) provided the blank and sample, and two Python device
servers provided the dark reading and control. Both gateways connected to the same
four loopback WSS endpoints with a temporary CA, bearer and independently
supplied public-key pin. The fixture deliberately shared one certificate and retained
the same server names, epochs, descriptions, permissions and addresses during the swaps.

The controller subtracted the dark reading of 5 lx from each signal and divided by
the corrected blank of 400 lx. It withheld both results while the channels were
unavailable. The [recorded run](identity-lab.json) reproduced byte for byte.

| Phase | Sample | Control | Device-side exposures across both gateways |
| --- | --- | --- | --- |
| Initial measurement | 255 lx, 62.5% | 105 lx, 25% | 8 |
| Restart after both replacements | Retained replacement event, blocked | Event pruned, blocked | 4 on dark and blank only |
| Restart and simulated operator review | 255 lx, 62.5% | 105 lx, 25% | 8 |

Each gateway received 37 agent tool calls, including two refused exposures during
the outage, ten same-key retries and two retries from the original run after review.
Python returned the original operation IDs when the operator reused the names.
Node returned `KEY_CONFLICT` when the host requested different names with the old keys.
The instrument counters recorded 20 exposures in total. The test models replacement
signals and lost records. It cannot detect a silent physical swap behind an unchanged server.

Before these changes, a fixed WSS mount could retain control across a replacement.
The [Python tests](../../../sdk/python/tests/test_discovery_recovery.py) also reproduced
an inventory change between inspection and approval, premature availability between
the history read and live subscription, and an old fault replayed after approval.
Both gateways now check replacement history again after the subscription starts.
A replacement or missing history suspends the grant for the whole upstream.
The [Node TLS tests](../../../sdk/typescript/test/v03_protocol.test.ts) verify that a
wrong key, untrusted certificate or wrong host cannot reach the test listener's bearer
check. A valid pinned connection reached it once.

For upgrades, [fixed WSS grants](commissioning.md#reconnect-approved-devices-across-gateway-restarts)
saved before inventory binding require removal and reapproval. [Managed Node mounts](../../bhms/guides/typescript.md#keep-an-upstream-connected)
with an older pin that omitted the scope set need review and a new namespace.
Servers without retained events offer weaker evidence. These checks concern discovered
Python WSS mounts and managed Node mounts. Static host connectors still depend on their host.

### Device discovery and address changes

The original Python discovery implementation kept stale network candidates, replaced an
unapproved entry when another key claimed the same ID and retried only the first URL after
approval. The [mobility tests](../../../sdk/python/tests/test_discovery_mobility.py) exercise
the repair over UDP and authenticated WSS. Operators choose the links and opt in to address
changes per device. See the [commissioning steps](commissioning.md#follow-an-approved-server-when-its-network-address-changes).

| Simulated change | Result |
| --- | --- |
| IPv4 to IPv6, followed by a gateway restart with scanning off | The gateway saved the verified IPv6 URL, read 24.5 °C and returned the same completed operation on retry. The exposure counter stayed at one until a new request. |
| Three of four separately keyed instruments change port together | One recovery scan restored all three. The fourth kept its connection. Two requests waiting for capacity failed before dispatch. A new four-device lease allowed one exposure per instrument. |
| Different advertised key, a trusted certificate with the wrong key, a changed epoch, principal or device contract | No new endpoint admitted and no exposure. Changing the active principal's scopes also took a session-only mount offline. |
| Address update fails to commit | The old URL stayed in the journal and the instrument remained unavailable until the write succeeded. A fixed-address grant did not scan. |
| Replacement while connected, during shutdown, or followed by pruning | Even with an unchanged description, a replacement event or missing event history suspended approval across restart. Removal and reapproval established a fresh grant. |
| Expiry, duplicate names and operator review | Expired candidates dropped out of quarantine, conflicts blocked admission and the CLI refreshed unchanged records while waiting for confirmation. |
| Service, pointer and metadata records arrive in separate UDP packets | Out-of-order packets from one loopback responder formed a quarantined candidate. After approval, the authenticated instrument recorded one exposure across two identical requests. Fragments from different responders, scans or services could not form a new candidate. |
| A responder returns only a service pointer until asked for details | Follow-up queries for the port and metadata produced one quarantined instrument. Approval, one exposure and a keyed replay passed through the gateway. |

The four-meter trial used a private IPv4 multicast group on Linux loopback. The dual-stack
trial used private unicast UDP ports on `127.0.0.1` and `::1`. The tests did not scan a lab LAN
or operate physical equipment. IPv6 link-local zone formatting was checked separately.

### Local ports and scoped agents

The [Linux serial tests](../../../sdk/python/tests/test_discovery_compact.py) ran C firmware simulators on pseudo-terminals. The operator installed a single sidecar profile for 12 independent boards, scanned their by-id links and approved separate namespaces. A second principal had read access and a single allowed action per station. Its scripted controller found the devices by capability and ran three parallel chains of four stations through the public agent tools.

| Chain | Starting simulated temperature | Requested levels (%) | Readback in tenths of a percent |
| --- | ---: | --- | --- |
| Stations 00–03 | 21.5 °C | 21.5, 22.5, 23.5, 24.5 | 215, 225, 235, 245 |
| Stations 04–07 | 21.5 °C | 25.5, 26.5, 27.5, 28.5 | 255, 265, 275, 285 |
| Stations 08–11 | 21.5 °C | 29.5, 30.5, 31.5, 32.5 | 295, 305, 315, 325 |

The test uses the numeric temperature plus a station offset as synthetic input. Each subsequent setpoint depends on the previous readback. The controller issued **40 tool calls**, including one identical-key retry for every write. The twelve independent endpoint logs recorded **12 writes**. Removing one mount left the other eleven visible. This exercise checks routing, ordering and deduplication. The reported level is a firmware value, without independent physical sensing.

Separate tests covered CLI acceptance and refusal, a gateway restart between a write and its retry, absence during startup, a renumbered terminal, changed firmware, a stale confirmation, serial setup failure, guest restrictions and removal. The gateway now waits for the board's HELLO before admitting a serial candidate. A device promising stop support in its sidecar but denying it in HELLO stayed out of the catalog. An advisory lock prevented a second cooperating bridge from taking over a live line.

The [MCP test](../../../sdk/python/tests/test_bridge_mcp.py) paged through 52 quarantined candidates with the optional `bhms_candidates` tool. No URL, fingerprint or approval action reached that tool. [Nested gateway tests](../../../sdk/python/tests/test_gateway_extension_policy.py) also confirmed that a discovery reader could list candidates without gaining authority to reject one. Forwarded extension methods without a delegated read rule now require a gateway administrator.

### Calibrating eight Bluetooth LE light sources

The [optical experiment](run_ble_lab.py) ran one central and eight simulated peripherals with
[Bumble](https://google.github.io/bumble/) virtual controllers. Each instrument had a different
ambient reading and gain. The fixture compared the two six-digit pairing displays and approved
each mount through a Unix socket. A restricted WebSocket client could discover the candidates
but all eight attempts to commission them were denied. The operator mounted them individually.

The scripted agent located the lights by capability, checked units and lease requirements,
acquired one lease and measured each baseline. A second sample at 20% output gave an estimate
of the gain. The agent calculated a level per light, applied it, repeated the same operation key,
measured the result, switched the light off and checked its original reading. It used the public
tools throughout. The simulator counted writes independently.

| [Eight-station result](ble-lab.json) | Observed |
| --- | --- |
| Target and final measurements | 360 lx target, 359.6–360.5 lx measured |
| Agent calls and samples | 76 calls including discovery, 32 illuminance readings |
| Actuation | 24 writes, zero additional writes for eight repeated requests |
| Cleanup | All eight baselines recovered, zero outstanding leases |

The [regressions](../../../sdk/python/tests/test_ble_discovery.py) exposed three recovery issues.
A rejected key could be mistaken for cancellation of the gateway's reconnect task. A dead HCI
transport could be cached across scans. Pairing could change the peripheral before discovering
that the local key directory was unsuitable. The gateway now distinguishes link loss from task
cancellation, reopens a terminated transport and checks local storage before pairing. A lost
write response remained `unknown` across reconnect, retry and gateway restart. Readback confirmed
exactly one simulated change. The CLI test covers the full path from pairing to a fresh reading
through a remembered grant. A Linux pseudo-terminal carried HCI packets in a separate test.
The serial controller had also appeared as an MCU candidate. Discovery now excludes its line
and the radio takes the same advisory lock as the Compact and SCPI bridges. An invalid random
address in one advertisement no longer aborts the scan.

A [mixed-device test](../../../sdk/python/tests/test_discovery_compact.py) used one lease for
a Bluetooth light and the axis of a C firmware simulator on a second transport. The scoped
client used an illuminance reading to select a position. The fixture disconnected the light
after the firmware logged the start of motion. The gateway revoked the lease and the firmware
confirmed cancellation. The old lease could not start a second move. A new lease after
reconnection allowed the client to return the axis to zero and the light to its initial setting.
This behavior depends on the axis declaring `onLeaseLoss: cancel` and implementing cancellation.
Equipment with `onLeaseLoss: finish` can keep operating.

The [BLE profile](../../../examples/bhms/ble/optical-tile.json) is an operator-installed adapter
for an existing GATT service. The experiment used no real RF link. The simple linear light model
omits noise, drift, saturation and interference. See [commissioning limits](commissioning.md#bluetooth-le-instruments).

### Two microcontrollers running compiled AVR firmware

The Arduino wrapper failed to compile against its own boot counter library. It used an obsolete
slot type and expected a different record layout. The [wrapper](../../../sdk/c/arduino/BHMS/src/BHMSDevice.h)
now calls the current ring API. Existing two-argument sketches keep their four-byte counter.
The LedAnalog example reserves 64 EEPROM bytes explicitly. Review existing board data before
changing layouts. The simulator used a fresh image per board.

| Target | Flash used | Static RAM | Serial checks | Gateway CLI | ADC reading |
| --- | ---: | ---: | ---: | --- | ---: |
| ATmega328P (Uno) | 15,180 bytes | 765 bytes | 7/7 | Passed | 341 |
| ATmega2560 (Mega) | 16,838 bytes | 777 bytes | 7/7 | Passed | 341 |

Both CLI tests used a simulated 1,667 mV input and a 500 ms maximum reading age. The compiled
firmware acquires a new ADC sample for each read. The native host executable returns an undated
preset. The serial test had incorrectly expected unknown age for both. It now checks the exact
wire value for each. On both simulated MCUs the four-slot ring held epochs 5, 6, 3 and 4 after
six boots. After corrupting the newest CRC, the board cleared its persistent epoch flag and left
the damaged image untouched. A fallback to the previous counter followed by incrementing it
would have reused epoch 6.

The [two-board run](run_avr_lab.py) put both compiled images on independent pseudo-terminals
with a shared sidecar. A simulated operator commissioned each through a Unix socket. A WebSocket
agent could read and drive the two status LEDs. Its attempts to commission devices were denied.
With the Mega input changed to 3,334 mV, the agent measured 682 and 341 counts, checked their sum
against 1,023 and signaled the higher reading first. After restarting the gateway it obtained
fresh readings and the same two operation IDs on retry. The [nine-call record](avr-lab.json)
includes independent simulator pin logs with exactly one transition per board. These checks
exercise firmware and protocol behavior. They do not establish real ADC accuracy or power-failure behavior.

### One experiment across the two SDKs

The [interoperability experiment](run_interop.py) runs a Python agent twice, once through each SDK’s gateway, with a Python axis and a TypeScript axis in separate processes. In **15 agent tool calls per run** it discovered both axes, checked units, acquired one lease across the two motion resources, and used each sample as a 1 mm step. The first encoder reading set the origin for the second move. Both motions returned measured verification at 1 mm and 2 mm respectively. The controller repeated each request with the same key. Independent counters on both processes showed one sample consumed and one move executed per axis. Neither server retained an active lease.

The first run found that the gateway applied the sample lease to a passive counter on another resource. It refused that read after consuming the sample. The [regression tests](../../../sdk/python/tests/test_agent_preflight.py) now cover mixed batches, duplicate sample names, incomplete results, a disconnect and a separate meter whose reading gates a stage action. Directly connected to the TypeScript peer without a lease, the Python bridge flagged the incomplete batch, preserved the successful counter observation and consumed zero samples.

The same tests cover projected charges, verification requirements and human resolution of an unknown outcome. A preview leaves the budget and sample queue intact. The Python gateway uses its own recent transaction observation for preview and returns `STALE` when it cannot establish freshness. A real admission still checks current upstream conditions. The [TypeScript client](../../../sdk/typescript/src/client.ts) validates the dedicated preview schema in strict mode. The Python, Node and browser clients refuse to send previews on older negotiated revisions. A human operator's recorded account of an event cannot establish a measured effect.

### TypeScript gateway findings

The [mixed stdio fixture](serve_ts_gateway.mjs) initially passed 61 checks and failed 24. It now passes 86 with zero failures. The 38 skipped checks need separate operator credentials, control of the upstream processes or direct fault injection. Ten checks are inapplicable. Across 239 requirement rows, 147 passed, 79 were skipped and 13 were inapplicable. That leaves 54 mandatory rows unproven on this binding. Exit status 3 is expected here.

The [WebSocket fixture](fixture_ts_gateway.mjs) runs the gateway in a separate Node process against two Python conformance devices on independent Unix sockets. The harness can disconnect a device, stall one server, reload the named access policy, terminate and restart the gateway, and check the device counters. It initially exposed 12 failures. The latest run passed 126 checks, skipped two and marked six inapplicable. That covered 209 of 242 requirement rows, with 25 skipped and eight inapplicable. The runner supports the eight tested profiles, with 19 mandatory rows still requiring review evidence. The two skipped checks have the same binding limitations as the Python WebSocket gateway.

The HTTP profile passed all three checks and four requirement rows after two initial failures. The transport now rejects malformed JSON-RPC frames and mismatched headers, tags event notifications, creates a fresh exchange ID for each subscription and releases listeners on disconnect. A separate regression checks that two simultaneous HTTP subscriptions can share a request ID without one cancellation ending the other.

The [check comparison](typescript-gateway-checks.csv) keeps the initial and final results of all three fixtures separate. Blank cells identify checks outside the selected run. The initial column for each fixture records its first run during this investigation. The fixes were incremental, so those columns are not a single source revision. These tests overlap the Python requirement ledger.

The [gateway regressions](../../../sdk/typescript/test/gateway_journal.test.ts) cover two callers using the same key, 16 concurrent duplicates, a lost reply, a replacement upstream, and a separate worker terminated after the effect but before acknowledgment. A retry recovered the original gateway operation ID with a single device-side effect. A different upstream epoch left the result unknown. Additional tests cover stop during a sleeping program, a stop while acquiring a spanning lease, and invalid changes on a paginated catalog.

#### Reconnection, storage and images

The [managed connection tests](../../../sdk/typescript/test/managed_gateway.test.ts) cut a link, retained
1,100 readings and restarted the gateway after the next live sample. All valid samples appeared once
in order. A separate retention test forced a missing interval and observed `UPSTREAM_EVENTS_GAP` before
the retained diagnostic fault. The station stayed offline across restart. A lost command reply led to a lookup and one simulated actuation. A stalled send,
a saturated station, a changed epoch, a changed control contract and a reported replacement with identical
descriptions each have regressions. Affected leases and streams ended while compatible passive observations
resumed. The first managed WebSocket run rejected an event-only description revision and failed
`devices.description-change`. The gateway now checks the complete digest and allows updated event declarations
while pinning the control contract. The managed WebSocket and HTTP reruns matched the check comparison above.

The [journal test](../../../sdk/typescript/test/journal_rotation.test.ts) forced compaction on every write.
A saved fence of 19 originally reopened as 0. Compaction was taking its snapshot before applying the record
that triggered it. The fix applies the record first, stores a forwarded event and its upstream checkpoint
together and keeps the cursor when the last retained event expires. Restart tests cannot establish durability
under a power failure during a filesystem write.

The [media tests](../../../sdk/typescript/test/gateway_blobs.test.ts) cover nested image references, a range
read, replay across restart, a new upstream principal and a replacement server. They also cover targeted
uploads consumed by an action and a corrupted frame that must never reach a second server's display.
Strict discovery caught a mismatch between chapter 16 and the scope grammar. Both SDKs and the shared
schema now accept `streams:write`. The [Python lifecycle tests](../../../sdk/python/tests/test_stream_lifecycle.py)
check that blob storage alone cannot send frames over RPC or HTTP and a sink grant alone cannot upload blobs.

The [Python camera tests](../../../sdk/python/tests/test_gateway_media.py) assign two cameras the
same local identifier, `blob-same`, for different bytes. The gateway used to look up unknown
IDs by trying other servers in sequence. A request could reach the wrong camera. Now each
forwarded image has a gateway ID associated with its original namespace, server, epoch,
upstream principal, commissioning identity and recipient. The gateway uses this binding for
range reads over RPC and HTTP, nested action results, observation notifications and targeted
uploads. An action result survived gateway restart and a keyed replay without a second capture.
A different source epoch, the wrong viewer, an expired reference and corrupted full contents
were refused. A slice alone cannot prove the digest of the complete image. References issued
by older gateways without a recorded route require a new capture or upload.

The Node gateway originally forwarded raw IDs in property values. The follow-up used a camera
with a consuming property and verified that two viewers received distinct references for one
sample. A second test filled the 4,096-entry table and showed that a denied read could change
eviction order. Only successful authorized reads now refresh a route. Both agent bridges share
one projection byte limit across an entire batch. They bound the number of image candidates
to 16 per tool call. The Node bridge no longer reads blobs from echoed command arguments.
These limits apply to additional projected images. The original structured response may
still contain inline data.

#### Timestamped video

The two SDKs originally passed separate round trips while a Python client rejected a timestamped
Node frame as truncated. Node sent a 21-byte v2 header, Python expected 22 and the text of chapter
16 described a third layout. The [wire table](../../../spec/bhms/16-streams-and-blobs.md#1631-binary-websocket-frames)
now specifies the Python layout with an explicit flags byte. The [cross-language test](../../../sdk/typescript/test/interop-python.test.ts)
compares encoded bytes for v1 and v2, including zero and the maximum unsigned 64-bit timestamp.
The Python session also lacked the transport accessor used to attach binary callbacks. Direct
device tests now verify delivery and revocation of a sink grant. Both gateways relay sources from
non-WebSocket connections using inline frames, which adds encoding overhead and limits frame size.
Use `streams/push` for gateway sinks. Upgrade old Node v2 senders and receivers together.

#### Camera feeds used by several operators

Two independent camera servers both issued `str-same`. The Python gateway originally
returned that same ID to the client twice. A second principal also consumed the first
viewer's frame through the HTTP listener. The [regression tests](../../../sdk/python/tests/test_gateway_media.py)
reproduced both failures. With separate gateway IDs, a pull on one feed returned
the expected bytes and closing it left the other feed available over HTTP. An
additional native WebSocket test checked translation of IDs while preserving
the absence of a timestamp, zero and the largest unsigned 64-bit timestamp.

Both gateways previously accepted the wrong device or channel under a correct
stream ID. The [Python](../../../sdk/python/tests/test_gateway_media.py) and
[TypeScript](../../../sdk/typescript/test/gateway_blobs.test.ts) tests change
the producer at open and on inline and blob frames without changing the payload
digest. Both gateways now validate the upstream device and source before
substituting a public ID or forwarding a pulled image. They leave a mismatched
open handle alone because it could belong to another viewer. That can leave
cleanup to the upstream. Native binary packets only carry a stream identifier,
so the binding there depends on the validated opening descriptor. An internally
consistent false claim by a device remains undetectable from those fields alone.

A repeated upstream opening reply also allowed a different viewer to take a
second handle on the same queue. Both gateways now reserve that identifier
within each upstream through close. The first viewer keeps the original feed.
In the Node gateway a delayed pull must still have a live route when the reply
arrives. A closed route cannot issue a new blob reference from a pending pull.

The [stream chapter](../../../spec/bhms/16-streams-and-blobs.md) now describes
the actual opening descriptor and cumulative drop counters. Neither SDK's
standard RPC connection transfers a shared-memory file descriptor. Both
advertised `unix-shm` on Linux and accepted a request that could leave a
remote client without the bytes. The standard RPC servers and gateways now
omit that choice and return `UNSUPPORTED` before allocating a queue. The
[low-level Python test](../../../sdk/python/tests/test_v03_streams_drivers_sbc.py)
still exercises a local ring and explicit file descriptor transfer over a Unix
socket pair. Integrated negotiation on a Unix RPC connection remains open.

#### Two viewers sharing the advertised capacity

Both gateways originally opened a two-ended pipe while only one stream slot
remained. They counted local queues independently of forwarded streams. The
[Python](../../../sdk/python/tests/test_stream_lifecycle.py) and
[TypeScript](../../../sdk/typescript/test/gateway_blobs.test.ts) tests now check
that a failed pipe releases its first endpoint, simultaneous opens compete for
one remaining slot and the budget is reusable after closing.

The [stream lab](run_stream_lab.py) mounted 24 simulated instruments on three
Unix sockets. Two principals connected over loopback WebSocket. One opened all
24 instruments with one-frame inline queues, keeping the latest sample. The
other opened eight overlapping instruments with one-frame blob queues, keeping
the first sample. The second group rotated every round. The lab pushed four
numbered samples per instrument, verified every retained payload, then closed
all streams before the next round.

| Result across 96 rounds | Python gateway | TypeScript gateway |
| --- | ---: | ---: |
| Maximum simultaneous streams | 32 | 32 |
| Extra opens rejected as busy | 96 | 96 |
| Other viewer's pulls, closes and blob reads refused | 960 | 960 |
| Inline payloads verified | 2,304 | 2,304 |
| Blob payloads verified | 768 | 768 |
| Deliberate drops confirmed by counters | 9,216 | 9,216 |
| Open upstream queues after each round | 0 | 0 |

The [ordered byte digests](stream-lab.json) agreed across both gateways. The
offline checker reconstructs the expected sequence from the sample labels.
This exercises routing and repeated allocation with small payloads. It does
not measure network throughput or prolonged high-resolution video load.

#### Ownership and cleanup

The reference servers and gateways now check the owner of RPC streams and pipes.
The Python gateway carries identity into the HTTP listener. Node's
[`authenticatePrincipal` option](../../bhms/guides/typescript.md) allows the device
server and its HTTP listener to share user identity, grant checks and lease checks.
Boolean callbacks on standalone HTTP helpers identify a trusted group only.
They provide no separation between users. A second principal should open a new
feed. Cross-principal transfer of a running session remains unsupported.

Explicit close now discards queued camera frames. The [Python](../../../sdk/python/tests/test_stream_lifecycle.py)
and [Node](../../../sdk/typescript/test/v03_gateway_agent_streams.test.ts) tests each ran
100 open and close cycles while keeping an unrelated feed active. Both device servers
retained the latest 64 closed stream records and let a consumer drain a final sink frame
marked `eos`. Python also closed 100 pipes and retained 64 records. The active stream
limit and the frame size limit still matter. A bounded record count alone cannot
guarantee a memory budget. A corrupted digest in the camera-to-display tests
closed each gateway's pipe without delivering the frame.

**Deployment limits** — The Node gateway defaults to volatile storage. Use a stable gateway ID, an exclusive `stateDir` and dedicated upstream gateway credentials. Retire or reconcile commands from older TypeScript deployments before upgrading. The new principal-specific upstream key derivation cannot deduplicate a retry against a pre-upgrade key. The new journal can look up an unanswered command by its upstream key and intent on a matching server, epoch and reported principal. It does not blindly reissue it. A missing record is inconclusive. Durability covers the operation journal, registry, events and fence counter. The host supplies trusted connection factories at each start. Recreate leases and sessions after restart. See the [Node gateway guide](../../bhms/guides/typescript.md#mount-several-servers-on-a-node-gateway).

## Protocol evidence

The Python-led [combined requirement ledger](requirements.csv) assigns each indexed ID to one of four local targets at seed 7 with strict schema validation. Across them, **257 passed, 31 require inspection, 8 were inapplicable and 0 failed**. The 31 inspection items include 23 MUST, 7 SHOULD and 1 MAY. This is a simulation audit with open review items. No individual implementation has demonstrated every requirement.

Strict repeats through the stream changes reproduced the previous ledger.
After adding Compact comparisons, the four primary targets ran again. The only
ledger change was the additional [wire check](filter-conformance.json) and
review guidance for BHMS-CMP-036. This inspection stays open. The [program rerun](verified-step-profiles.json) added one check for
BHMS-PRG-001, BHMS-PRG-010 and BHMS-PRG-011 to the gateway and all three
standalone comparisons. The [instrument binding run](program-binding-profiles.json)
also checked reviewed descriptions under BHMS-PRG-001, BHMS-PRG-007,
BHMS-PRG-022 and BHMS-PRG-025. The [unit checks](program-unit-profiles.json)
added coverage for BHMS-PRG-001, BHMS-PRG-005 and BHMS-PRG-010.
The [measurement quality check](quality-profiles.json) covers those three
requirements and BHMS-PRG-011 on both gateways and all three device targets.
It now includes sample expiry and validation of a reference to a later acquisition.
No requirement changed status. The [profile evidence](profile-evidence.json)
keeps protocol version, canonical schema digest, seed, implementation, transport and
unresolved items for each target. Only the WebSocket and HTTP transport profiles had all
applicable rows passed. The working tree contains uncommitted changes, so the run left
the build revision unknown. No profile in these reports is eligible for a formal claim.

| Fixture | Checks passed | Checks skipped / inapplicable | Requirement rows passed / skipped / inapplicable |
| --- | ---: | ---: | ---: |
| WebSocket gateway, core and advertised profiles | 127 | 2 / 6 | 209 / 25 / 8 |
| Compact gateway, compact profile | 17 | 0 / 0 | 22 / 5 / 0 |
| Agent bridge, agent profile | 12 | 0 / 0 | 22 / 1 / 0 |
| HTTP gateway, HTTP profile | 3 | 0 / 0 | 4 / 0 / 0 |
| [Python stdio server](python-requirements.csv), separate comparison | 104 | 0 / 8 | 172 / 24 / 7 |
| [TypeScript stdio server](typescript-requirements.csv), separate comparison | 104 | 0 / 8 | 172 / 24 / 7 |
| Python Unix socket server, separate comparison | 105 | 0 / 7 | 172 / 24 / 7 |

Each stdio server was tested against the same core, events, leases, programs and registry checks. Their 203 rows overlap with the gateway coverage. The gateway skipped malformed UTF-8 injection on WebSocket and a destructive device-journal recovery check that cannot target an upstream through the gateway. Other checks can pass a requirement referenced by a skipped check. The stdio harness covers those device cases separately.

The Unix socket comparison also exercised framing and socket file permissions (BHMS-TRN-020 and BHMS-TRN-022). They remain inapplicable on the WebSocket target in the combined ledger.

[Chapter 14](../../../spec/bhms/14-conformance.md) and the [packaged index](../../../sdk/python/src/bhms/conformance/requirements.json) now agree on 296 IDs, up from 285. The suite registers 166 checks. Checks and observers reference 265 IDs and [documented exemptions](../../../sdk/python/src/bhms/conformance/exemptions.py) account for the other 31. BHMS-CMP-036 has a wire check and still needs inspection. Registration counts describe the available test suite. The ledger records the actual run for each profile, including deployment-dependent omissions.

### Reading conformance claims

The [runner](../../../sdk/python/src/bhms/conformance/runner.py) used to report
`claimable: true` for a profile even with unresolved inspections. The revised report
uses `automatedMustPassed` for the automated mandatory checks. It withholds `claimable`
when there is a skipped or failed row, an unexplained exclusion, or an incomplete
prerequisite profile. The exit codes for automated test runs are unchanged. These
criteria apply to the assembled ledger as well. The two agent bridges need inspection
of AGT-033 and the gateway depends on core and authority.

The follow-up reproduced three reporting errors. An explicit HTTP run on a stdio
simulator originally qualified with all four requirements excluded. The same
simulator could be labeled physical by a flag. An MCP report credited the device
behind the bridge. Additionally, selecting only WebSocket missed the three checks
registered under core. The [runner regressions](../../../sdk/python/tests/test_conformance_runner.py)
now cover a binding mismatch, zero applicable rows, an incorrect physical label,
a missing build revision, duplicate or missing rows and a complete standalone
WebSocket run. Without a build revision, `missingEvidence` lists `implementation.commit`.
The default exit status continues to reflect automated tests.

The Python and Node MCP reruns identified the bridges as `bhms` and `bhms-agent-fixture`
respectively. Each named `conformance-device` separately and left AGT-033 open.
For CNF-006, the [Python](../../../sdk/python/tests/test_schema_examples.py) and
[TypeScript](../../../sdk/typescript/test/golden.test.ts) validators each exercised
119 valid examples and 50 invalid examples, including the expected reason for each
rejection. These checks support inspection of the named builds. They do not test a
third-party validator or convert an inspection into an automated pass.

The CLI also used to copy the command line, including an explicit bearer token, into
the report. It now reconstructs the reproducible options, records the generated seed
and identifies `BHMS_TOKEN` as the credential source when needed. A subprocess
regression used both forms of the token flag and found no copy of its test token in
the file or either output stream. Supply credentials separately from any device
launch command. Treat old reports containing credentials as sensitive.

### Evidence needed for the 23 mandatory inspections

The [inspection checklist](inspections.md) maps all 31 open rows, including the eight
non-mandatory rows, to code, tests or saved results and the remaining review for each.

The ID suffixes below refer to the `BHMS-` entries in [requirements.csv](requirements.csv). A successful unit test can support an inspection without resolving it for every deployment.

| Requirement IDs | What a reviewer should verify |
| --- | --- |
| LIF-053, OPS-036, ERR-002 | Follow a timed-out command through the client, reconciliation and key retention. Verify recovery uses the same intent and dispatches on the protocol error code. |
| LIF-071, TRN-021, TRN-050, SEC-002, SEC-004, SEC-007 | Review extension effects, custom transport behavior, credential handling, listener configuration and refusal to start an insecure listener. |
| DEV-031, DEV-050, DEV-051 | Check each driver against the actual acquisition effects and evidence it advertises. Include reads that change shared state. |
| CMP-036, CMP-052, CMP-053, SEC-050 | Verify endpoint evidence, completion bounds, token wrap handling and exclusive ownership of the physical link. |
| SEC-042 | Check all application interfaces and operator documentation for accurate software stop semantics. |
| CNF-001, CNF-002, CNF-003, CNF-005, CNF-006, CNF-007 | Inspect the validator, report fields, profile selection, evidence accounting and protocol-version gating. |

### Regression suites

| Suite | Result |
| --- | --- |
| [Saved sample age](#using-a-saved-measurement-after-a-wait) | Python passed 2,663 default tests with five skips and 16 warnings. Separate runs covered both emulated AVR boards and all 11 MCP 2 cases. Three paid provider checks remained disabled. TypeScript passed 673 tests, CTest passed 10 and the saved evidence suite passed 212. Each bridge passed 12 automated agent checks. |
| [Delayed Compact telemetry](#delayed-telemetry-on-compact-links) | Python passed 2,653 default tests with five skips and 16 warnings. Both emulated AVR boards and 11 MCP 2 tests passed separately. Three paid provider checks were not run. TypeScript passed 662 tests, CTest passed 10 and the saved evidence suite passed 209. |
| [Measurement quality](#checking-measurements-before-setting-another-instrument) | Python passed 2,639 default tests with 5 skips and 16 warnings. MCP 2 passed 11 tests, and both emulated AVR targets passed separately. Three paid provider checks were not run. TypeScript passed 658 tests. |
| [Recovery through two gateways](#recovering-a-program-through-two-gateways) | Python passed 2,620 default tests with 5 skips and 16 warnings. Separate runs covered all 11 MCP 2 cases and both simulated AVR boards, including CLI tests and the [joint result](avr-lab.json). Three live provider tests remained disabled. Node 24.22.1 passed all 654 tests. The 203 saved-evidence checks passed. Both bridges passed 12 automated agent checks. BHMS-AGT-033 and commit provenance remain open. |
| [Stopping an experiment at the instrument](#stopping-an-experiment-at-the-instrument) | Python passed 2,606 default tests with 5 skips and 16 warnings. Separate runs passed all 11 MCP 2 tests and both simulated AVR board suites, including the CLI and [joint result](avr-lab.json). Three live provider tests remained disabled. Node 24.22.1 passed all 642 tests. Both bridges passed 12 automated agent checks. All 201 saved-evidence checks passed. BHMS-AGT-033 and commit provenance remain open. |
| [Stopping a mixed rack](#stopping-a-rack-through-mixed-gateways) | Python passed 2,594 default tests with 5 skips and 16 Typer warnings. Separate runs covered all 11 MCP 2 cases and both simulated AVR boards, reproducing the [joint result](avr-lab.json). Three live provider tests remained disabled. Node 24.22.1 passed all 633 tests. Both bridges passed 12 automated agent checks. All 199 saved-evidence checks passed. BHMS-AGT-033 and commit provenance remain open. |
| Structured measurements and catalog paging | Python passed 2,588 default SDK tests with 5 skips and 16 Typer deprecation warnings. Both emulated AVR boards and all 11 MCP 2 cases passed separately. Three live provider tests stayed disabled. Node 24.22.1 passed all 630 tests. Both agent profiles passed 12 checks. Missing commit provenance and the open BHMS-AGT-033 review preclude a formal claim. |
| Calibration in different units | Python passed 2,578 default tests with 5 skips and 16 Typer deprecation warnings. MCP 2 passed 11 tests. Both emulated AVR boards passed their CLI tests and reproduced the [joint result](avr-lab.json). The three live provider tests stayed disabled. Node 24.22.1 passed 627 tests. Both bridges passed the 12 agent checks. Each of the 12 faulty bridge fixtures triggered its expected failure. |
| Modbus TCP and caller metadata | Python passed 2,555 default SDK tests with 5 skips and 14 Typer deprecation warnings. MCP 2 passed 11 tests. Both emulated boards passed the CLI check and reproduced the [joint result](avr-lab.json). Three live provider tests stayed disabled. Node 24.22.1 passed 623 tests. Node 20.20.1 passed 597 with 26 skips. SimLab passed 238 tests with 6 Home Assistant cases skipped. The [register trial](#integrating-light-with-modbus-tcp) reproduced all fourteen reports. |
| Reviewed instrument descriptions | Python passed 2,495 default tests with five skips and 14 Typer deprecation warnings. MCP 2 passed all 11 tests, including the skipped MCP case. Both emulated boards passed the skipped CLI test and reproduced [the joint result](avr-lab.json). Three paid provider tests stayed disabled. Node 24.22.1 passed all 623 tests. Node 20.20.1 passed 597 with 26 journal cases skipped. The [additional checks](#checking-that-the-suite-detects-incorrect-behavior) cover deliberately faulty servers. |
| Interruptions and action durability | Python passed 2,324 default tests in 328 seconds, with five skips and eight Typer warnings. MCP 2 and two simavr targets passed separately. The three paid-provider tests stayed disabled. Node 24.22.1 passed 564 tests. Node 20.20.1 passed 538 and skipped 26. Both agent profiles passed their 12 automated checks with one inspection outstanding. The 79 saved evidence checks and 15 offline model fixture tests passed. Both opt-in slow tests passed separately in 442 seconds, including the full check set against all 23 faulty devices. |
| Observation timing and shared buses | The final Python suite passed 2,297 tests with five skips and eight Typer warnings in 279 seconds. Separate runs covered MCP 2 and simulated AVR. Three live provider tests stayed off. Node 24.22.1 passed 548 tests. Node 20.20.1 passed 522 and skipped 26 journal tests. Both agent profiles passed 12 automated checks with inspection evidence outstanding. All 72 recorded-evidence checks, 13 optical checks and 10 MCP 2 tests passed. Qubo passed 134 offline tests and one separate CUDA test. Simulated ATmega328P and ATmega2560 boards reproduced the AVR measurements. |
| Controller restart and agent reads | The offline evidence suite passed 65 checks and the local optical lab passed 13. Python passed 2,272 default tests with 5 skips and 8 Typer deprecation warnings in 329 seconds. The 10 MCP 2 tests and both simulated AVR targets passed separately. Three paid model tests were skipped. Node 24.22.1 passed all 534 tests. Both bridges passed 12 automated agent checks. The expanded [MCP discovery and sampling test](../../../sdk/python/tests/test_bridge_mcp.py) passed on both SDK generations. |
| Mixed inspection and interrupted ownership | Node 24.22.1 passed 530 tests including session, discovery and SQLite checks. Both SDKs passed the 12 automated agent profile checks. The core profile leaves one inspection open. The default Bluetooth-enabled Python run passed 2,265 tests with five skips and eight Typer deprecation warnings in 321 seconds. Separate MCP 2.3.0 and simavr runs covered two skips. Three paid-provider tests remain unrun. |
| Session leases and room recovery | The Bluetooth-enabled Python SDK run passed 2,259 tests in 308 seconds with five skips and eight Typer deprecation warnings. This default selection excludes the two slow tests. The [lease regressions](../../../sdk/python/tests/test_agent_session_leases.py) passed. Guardian passed 135 tests including CUDA. The offline evidence and optical lab suites passed 56 and 13 tests respectively. |
| Python SDK | The Bluetooth-enabled three-worker run after operation recovery passed 2,096 tests with five skips and six Typer deprecation warnings in 394 seconds. An earlier run without Bumble passed 2,027 with 23 skips. Both used the default selection that excludes the two slow tests below. |
| Local optical lab | All 13 [scripted inference tests](test_local_agent_lab.py) passed. The separate CPU model outcomes appear above, including incomplete experiments. |
| Python media changes | 24 tests passed across camera references, stream lifecycle and driver integration. These were also covered in the final three-worker run. |
| Bluetooth and Compact discovery | 46 passed together, including the additional shared-lease cancellation test. The separate discovery and policy run without Bumble passed 90 with 15 Bluetooth cases skipped. A clean install of the SDK with the BLE extra reproduced the eight-light measurements. |
| Python gateway and agent follow-up | After the mixed-batch lease fix, 105 tests passed and 1 MCP 2 case was skipped under MCP 1. This includes the new narrow-lease regression. |
| Journal identity and recovery | 54 targeted Python tests passed across the restart, routing and queue fixtures. The [two-hop chain](run_lookup_chain.py), [agent MCP checks](../../../sdk/python/tests/test_bridge_mcp.py), mixed SDK experiments and lost microscope replies also passed. |
| Python slow suite | Both tests passed again in 449 seconds with two workers. The conformance guide ran end to end and all 22 intentionally faulty servers failed exactly their expected checks. |
| Python MCP bridge using MCP 2 | 10 passed after the session lease changes, including the case skipped in the default MCP 1 environment. The simavr case passed separately on each target and [the two-board experiment](avr-lab.json) matched its saved output. Three opt-in live model tests remain unrun. |
| TypeScript SDK including build | 428 passed. Includes agent preflight, scoped operation lookup, live principal changes, managed reconnection, journal compaction, cross-server media transfers, ownership, corrupted frames and binary interoperability. |
| Python conformance runner and fixtures | 30 passed with 1 slow test deselected. The new `--gateway-command` option runs another implementation with the same generated policy and simulator processes. |
| Conformance reporting follow-up | All 467 Python conformance and schema tests in the default selection passed. The executable guide passed again in 351 seconds. Both stdio servers reproduced their individual ledgers byte for byte. The TypeScript example suite passed 176 checks. All 13 offline evidence tests passed. |
| C SDK and host-built arm firmware | 10 and 12 passed respectively |
| Compiled AVR firmware | 14 serial tests passed across Uno and Mega, both CLI checks passed and the two-board agent run reproduced the saved result. |
| Mixed workcell, emulators and driver tests | 14 passed. The workcell also passed with freshly built host binaries. |
| SimLab | 238 passed, 6 Home Assistant integration tests skipped |
| Qubo Guardian | The earlier 35 tests included a CUDA detector smoke test. The later CPU suite covers setup cancellation, lost replies, remote image integrity, calibration, expired evaluations and stale scan results. |

The observation follow-up passed 2,126 Python tests in 271.49 seconds with five
skips and eight Typer deprecation warnings. It used the default selection, which
excludes the slow tests. Three opt-in external model tests remain unrun. The
other two skips were exercised separately with MCP 2 and simavr.

The observation follow-up also passed 438 TypeScript tests, 71 CPU Guardian tests, 19
offline evidence checks and 35 SimLab adapter tests across SCPI, Modbus, OPC UA,
Micro-Manager and MCP. The separate MCP 2 suite passed all nine tests. Both AVR
CLI tests ran against disposable emulator EEPROM files. The two-board firmware,
Bluetooth and inspection runs reproduced their original data files exactly.

After the stream changes, the four-worker Python SDK run passed 2,137 tests
in 405.63 seconds with the same five skips and eight deprecation warnings.
The 35 focused stream tests are included in this total. All 444 TypeScript
tests, 78 CPU Guardian tests and 26 offline evidence checks passed. The
separate agent reproduced its saved trigger snapshot and report. The
six-instrument focus controller recovered both lost replies in 116 calls,
matched all 34 live frames to the recorded image hashes and restored the stage
to zero. The learned CPU trials used generated video and cached weights.
After the final capacity patch, both the lightweight simulator and the
learned pipeline produced one alert and one matching replay in separate runs.
The GPU test was excluded from this follow-up.

#### Agent journal follow-up

The [agent key tests](../../../sdk/python/tests/test_agent_journal.py) reproduce
an interruption before send, two bridges competing on the same file, a failed
lookup, a different operation returned by a wait, account and epoch changes,
and both retention limits. All 92 selected Python bridge and recovery tests
passed. The [official MCP client tests](../../../sdk/python/tests/test_bridge_mcp.py)
reopened a stdio caller's key through a second stdio process and an authenticated
Streamable HTTP bridge. With MCP 1 and 2, all three returned the same operation
and anonymous HTTP was refused with status 401. The separate MCP 2 run passed
all ten cases. The agent profile still passed 12 automated checks and matched
the stored requirements ledger.

Seven [TypeScript checks](../../../sdk/typescript/test/agent_preflight.test.ts)
originally failed on missing or mismatched operation replies. The corrected
bridge reports an uncertain outcome. The next TypeScript run passed 491
tests and failed a lease timing test. Its simulated pressure sample exceeded
the 20 ms freshness budget while waiting for a lease change. The fixture now
holds the preceding action until admission and uses the cache invalidation
on settlement to force a new reading. Each lease case passed five repeats,
then all 492 tests passed with two test workers. Production freshness and
lease checks are unchanged by the fixture adjustment. All 32 offline evidence
checks passed.

#### Cross-language caller recovery

The [Python tests](../../../sdk/python/tests/test_agent_journal.py) and
[TypeScript tests](../../../sdk/typescript/test/agent_journal.test.ts)
first reproduced early lease release after a background wait returned the
wrong ID, key, key origin or digest. A matching reply was the control. Node
also released the lease before checking an incorrect initial receipt.

Changing the discovered epoch before delivering a reply reproduced four
more failures per SDK. The bridges accepted an invoke, scoped lookup, wait
and get from a superseded connection. They now report uncertainty and stop
automatic lease maintenance on that connection. A separate TypeScript
test counted two attempts on a version error after the epoch changed or
the first response indicated a possible effect. Both now stop at one
attempt. An ordinary version mismatch still negotiates successfully.

The first overlap harness kept its input pipe open after the last message
and timed out waiting for the child to exit. Closing the stream after the
last signal fixed shutdown. Both orders passed on Node 22.22.0 and 24.22.1,
as did the [restart matrix](agent-restart-matrix.json). The TypeScript
test command originally passed a directory that Node 24 treated as a
missing module. It now selects the compiled test files explicitly with
two workers, excluding three support modules that Node 20 counted as tests.

On the first full Node 24 run with the updated command, 516 tests passed
and one [lock test](../../../sdk/typescript/test/journal-fixes.test.ts)
failed. The test assumed that a child process would hold a journal lock
within 500 ms. The other server won the race and the assertion left the child
running. The test now waits for a discovery reply and stops the process on
failure as well as success. It passed on Node 20, 22 and 24 with an extra
900 ms delay before the child started. Production locking is unchanged.
The final `npm test` runs passed all 517 tests on Node 24.22.1 and 492 on
Node 20.20.1. Node 20 skipped 25 SQLite-dependent tests and exercised the
unsupported-runtime refusal. All 26 journal tests passed on Node 22.22.0.

An initial Python suite run caught the stale TypeScript API page. After
regeneration and the additional identity tests the four-worker run passed
2,234 tests in 346.52 seconds, with five skips and eight Typer deprecation
warnings. The separate MCP 2 run passed ten tests. The two simulated AVR
targets passed separately and reproduced the two-board report. Three live
model tests remain unrun. Both agent profiles passed their 12 automated
checks. Each still needs the review of BHMS-AGT-033 and a commit identifier
for a formal claim.

The eight-station CSV, both program recovery reports and the two original
agent restart records matched their baselines. In the microscope run with
two lost replies, all 34 frame hashes matched. Only the frame timestamps
differed. All 33 offline evidence checks passed.

#### Slow subscribers and changes to permissions

Two assertions in one Python suite run failed on the same report. The
runner counted 16 position updates and assumed an exact one-second window.
It did not record elapsed time, so the original timing is unknown. In a
[controlled reproduction](../../../sdk/python/tests/test_conformance_runner.py),
a 1.65 second delay inside the read produced the same failure on a compliant
simulator. The [runner](../../../sdk/python/src/bhms/conformance/checks/observations.py)
now measures the actual window using a monotonic clock. The 100 ms delivery
floor and three-message allowance are unchanged. A peer using 20 ms instead
still fails. The next default Python run passed 2,211 tests with five skips
and eight warnings. The subsequent runner suite passed 22 tests with one
slow case deselected. These counts overlap.

The runner also missed a single unintended FIFO read while opening a
subscription. It now compares the simulator's transaction counter before
subscribing and while the stream is live. The subscriber holds no lease and
uses a separate read-only account on the managed gateways. Both servers and
both gateways passed. Python permits passive notifications. The TypeScript
gateway explicitly refused the FIFO entry for the read-only account. Neither
gateway consumed a FIFO entry, and both delivered position updates. A fault
that consumes one entry during setup now fails the check.

The wire check measures delivery rate and device transactions. The following
tests separately exercise queue pressure and changes of authority.

| Test | Before the change | After the change |
| --- | --- | --- |
| [Python callback burst](../../../sdk/python/tests/test_server_observations_events.py) | The buffer before the RPC queue retained all 50,000 callbacks. | It keeps at most 1,024 pending items and the one that ends the stream. Older observations are discarded first. The connection remains usable after overflow. |
| [TypeScript callback burst](../../../sdk/typescript/test/server.test.ts) | A terminal operation arriving behind 1,024 device updates was lost. | The stream delivered the terminal operation before ending with `overflow`. |
| Stalled writer in each SDK | Two notifications went through even when access was removed while the first was in flight. | Only the notification already handed to the transport went through. The stream ended with `unauthorized`. |
| [Python gateway permissions](../../../sdk/python/tests/test_gateway_policy.py) | An account with only the stop scope could register for device-list and operation updates. | The gateway refused all four filters over Unix and HTTP. Losing permission to read other operators' records also stopped a queued stream. |

The first full Python run with the callback limit passed 2,220 tests and
failed three. Two were [account-change cases](../../../sdk/python/tests/test_gateway_recovery_identity.py).
A third [test](../../../sdk/python/tests/test_gateway_scale.py) sent five
events each from 1,000 upstream simulators. The gateway terminated a fast
reader's stream before it could receive the whole burst. The Python gateway
now allows 8,192 pending callbacks for subscriptions that include events.
Device servers and other gateway subscriptions use 1,024. Both retain one
extra item when an overflow ends a stream. The test received all 5,000
distinct cursors in order with the correct device IDs. The outbound RPC
queue limit is unchanged.

The [gateway supervisor](../../../sdk/python/src/bhms/gateway/upstreams.py)
closed the connection on a change of account. In one trace the simulator
executed one command. The gateway lost the refusal for a second request
already sent and reported the outcome as unknown. A separate test confirmed
that the mount could reconnect automatically under the replacement account.

The gateway now blocks new work when the monitor loses access. It waits
for outstanding replies for up to one second, capped by the upstream call
timeout. In the repeated trace the explicit refusal arrived and the counter
stayed at one. While access is revoked, an unresolved operation still blocks
overlapping commands with `STALE` and its operation ID. A live mount refuses
to adopt a different upstream account. Restoring the original account
allowed the next command. This check covers reconnects of the same mount.
A new mount still needs operator review.

The next full run passed 2,221 tests and caught three related regressions.
Two [isolation tests](../../../sdk/python/tests/test_gateway_isolation.py)
showed that a dead or stalled upstream returned `STALE` when an operation
was pending. A [mobility test](../../../sdk/python/tests/test_discovery_mobility.py)
also found that the new account check hid the existing discovery error.
Ordinary outages now report `DEVICE_UNAVAILABLE`. Commissioned connections
continue to validate the full approved contract, including the principal,
before publishing an address change. All 13 focused tests passed.

After [subscription overflow](../../bhms/guides/gateway.md#recover-a-subscription),
check the relevant operation records and use the last processed event cursor
to recover history. Budget separately for the size of each message. A policy
reload cannot recall data already accepted by a transport, proxy or client.

All four account transition tests passed five consecutive runs. Both
TypeScript regressions failed before the fix and all 494 TypeScript tests
passed afterwards. A separate run of the 45 Python session tests includes a
check that a timed-out drain leaves the original request alive and does not
wait for subscriptions.

The final default Python run with four workers passed **2,225 tests**
in 322.04 seconds. It included all 45 session tests, the 10,000-device
catalog and the 5,000-event burst. There were five skips and eight Typer
deprecation warnings. The separate MCP 2 environment passed all ten
bridge tests, and both ATmega328P and ATmega2560 CLI tests passed under
simavr. The [two-board report](avr-lab.json) matched byte for byte.
The three external model tests remained disabled.

After the reconnect changes, the 24-device ledger, both four-meter reports
and the two-process restart report matched the saved files byte for byte.
The six-device microscope repeated the two lost replies, 116 tool calls
and all 34 image hashes. Only the presentation timestamps differed. The
simulated camera used the lightweight vision backend in this repeat. It
ignored the open-door lift and reported one pickup while disconnected,
one matching replay and one local notification. The separate agent reproduced
[its report](remote-vision.json). All four Python-led profiles reproduced the
[combined ledger](requirements.csv) and [profile evidence](profile-evidence.json).

#### Cross-language restart tests

The expanded [restart check](../../../sdk/python/src/bhms/conformance/checks/programs.py)
exercises three process kills on these durable fixtures. A default program
stays failed after restarting between commands. An opted-in program keeps a
measurement, finishes the next command and preserves both children when
retried. The last trial interrupts two parallel branches while the first
sleeps and the second has finished reading. Both gateways and both device
servers originally identified the sleeping step as completed. All four now
record the actual completed index with progress and report the correct read.

Separate fault tests kept the parent progress and lost its matching saved
measurement. Both device servers originally resumed with an earlier snapshot.
The Python trace showed two reads followed by a command. Both SDKs now
stop after the first read when the checkpoint disagrees with progress.
Direct mounts also used to continue after a replacement event. Tests now
cover a live swap, replacement during downtime and missing event history.

The four-worker Python run passed 2,183 tests in 307.71 seconds with five
skips and eight deprecation warnings. A separate 150-test run includes
the last checkpoint change. These counts overlap. The MCP 2 environment
passed all nine bridge tests. Both AVR targets passed the CLI test and
reproduced the two-board record. Three external model tests stayed disabled.
All 485 TypeScript tests and 31 offline evidence tests passed.

The restart check passed on each of the four targets. Filtering to that one
check exits 3 because the other 16 program requirements are skipped. The full
stdio server runs passed all 100 applicable checks per SDK. The four Python
profiles reproduced the 296-row ledger. The managed TypeScript gateway passed
123 WebSocket and three HTTP checks. The separate mixed stdio target still
lacked evidence for 54 mandatory rows. The 24-device inspection, two
96-cycle stream trials, three focus planes, managed 34-frame recovery and
[six forced gateway restarts](#restarting-a-four-meter-program) reproduced
their records.

#### Program recovery follow-up

The first full Python run reported two stale generated API pages. After
regeneration the four-worker rerun passed 2,175 tests and skipped five in
313.99 seconds. The warnings concerned deprecated Click imports. The later
empty-cache and deadline changes, program conformance checks and executable
guides passed in a separate 115-test selection. These counts overlap.
The nine MCP 2 tests passed in a separate environment. Both AVR targets
passed their CLI case and reproduced the two-board record. Three live model
tests remained disabled.

All 466 TypeScript tests passed. The cleanup budget and late-read tests
passed five additional runs. The 30 offline evidence tests passed. Both
stdio servers passed all 100 applicable checks with the expanded parallel
scan. The four Python profiles reproduced the 296-row ledger. The managed
Node gateway passed 123 WebSocket and three HTTP checks. The separate mixed
stdio run still exited 3 for missing evidence. These checks leave the
[mandatory inspections](inspections.md) open.

The 24-device inspection reproduced the CSV across all 600 calls. Both
gateways repeated the 96-cycle stream record. Direct microscopy recovered
all three reference planes and the managed run matched all 34 image digests
after the two lost replies. The [four-meter restart](#restarting-a-four-meter-program)
adds coverage of a coordinator process loss between stages.

#### Instrument identity follow-up

The earlier four-worker Python run passed 2,150 tests, failed one and skipped five
in 300.65 seconds. The [executable guide](../../bhms/guides/conformance.md)
encountered `EACCES` reconnecting to a temporary Unix socket after a forced
Compact gateway restart (CMP-034). The same guide passed alone in 30.26 seconds.
Four additional restart checks in independent directories also passed. The
cause of that intermittent connection failure remains open. The strict Compact
profile passed separately. The ledger describes those profile runs, so the
passing row does not establish reliable recovery under all host conditions.

All 54 targeted Python discovery and late-device tests passed. A callback regression
and a generated reference mismatch found in earlier runs were corrected. The
eight reference checks, 446 Node tests, nine MCP 2 tests and 29 saved-evidence
checks passed. Each of the two emulated AVR boards passed its CLI test. MCP 2
and simavr account for two default skips. The three live model calls remained
disabled. The eight-light Bluetooth calibration, two-board run and 96-cycle
stream experiment matched the recorded results byte for byte. The focus
experiment matched all 34 image digests. All four Python conformance profiles
reproduced the combined ledger and the managed Node WebSocket and HTTP runs
matched the earlier check statuses.

Two failures in the first Python run identified stale generated API references.
After regeneration, a second run exposed a race in the executable Compact guide.
The fixture cut power on seeing a command in the native log. The bridge might
still be waiting for its first status reply. Under CMP-033 a persistent endpoint
can receive an identical command in the original session until the bridge learns
of a new epoch. The [conformance test](../../../sdk/python/src/bhms/conformance/checks/compact.py)
now waits for the running state before the cut and checks both the wire and the
native execution counter. Separate [power-cut tests](../../../sdk/python/tests/test_compact_epochs.py)
drop status replies before reboot. Both kinds of endpoint executed the command
once and the operation remained unknown. The nonpersistent endpoint received
only one invocation. The bridge sent no invocation after the reboot handshake.

The operation recovery follow-up ran the two-board firmware, eight-light Bluetooth and
24-device inspection experiments again. All three output files matched the original records
byte for byte. The additional microscope run matched all 34 saved image hashes. The CPU
camera suite passed 68 tests with the separate GPU smoke test excluded. These experiments
use simulated devices and previously staged models.

These runs overlap. Adding the pass counts would double-count tests. Earlier SDK runs caught two stale documentation examples and two client round-trip failures. Running in parallel also exposed interference from an sdist staging directory and a lease replay test that could expire before the first dispatch. The package test now stages its release in a temporary checkout. The replay test verifies a completed move, shortens the lease and checks that it expired before replay. The affected tests passed on rerun.

One Bluetooth-enabled SDK run passed 2,052 cases and skipped five, with one failure
in the Compact stop test. An endpoint can handle a new handshake before reporting
completion of a zero-duration stop. The fixture now waits for both native replies and
delivers them together in wire order to exercise the early completion case. The
separate long-duration test still exercises completion after a handshake. Both
orderings passed six consecutive runs. This changes only the test delivery schedule.

A subsequent run under contention produced five failures and one teardown error.
Cancellation during an injected hang left two simulator waiters alive. The simulator
now cancels and joins both before returning. The lease test observes actual successful
renewals and release. The catalog test permits periodic refresh while still checking
that only one description is fetched. The first discovery wait includes CLI startup.
The TypeScript guide also needed the new text for a claim with missing evidence.
All 48 targeted tests passed, followed by the three-worker run above.

The [negative control fixtures](../../../sdk/python/src/bhms/testing/broken_devices.py) originally missed four expected detections. Disabling lease checks also allowed a fresh transaction read. Stripping `mayHaveActed` also broke blob and stream refusals. Forcing every request to the latest protocol version exposed later capabilities to an older client. The [slow test](../../../sdk/python/tests/test_conformance_runner.py) now requires all four detections and reports every mismatch in a single run. The ordinary reference servers passed the corresponding checks.

A later full run expected the stale-read fixture to fail subscription
delivery as well. Three repeats showed that subscriptions continued to
receive fresh sensor updates. That fixture removes freshness constraints
from explicit reads. It leaves the server's subscription poller running.
A separate `lost-quality-change` fixture now drops only the invalid
position notifications. The [delivery check](../../../sdk/python/src/bhms/conformance/checks/observations.py)
attributes that failure to BHMS-OBS-021 and restores the sensor even
on failure. The stale-read control still has to fail all four affected
observation checks.

Installing Bumble also changed the CLI dependencies in the test environment. With Typer 0.20 and
Click 8.5.1 the generated command reference lost argument descriptions. The generator now recovers
missing help from the declared argument annotations. The reference check passed with both Click
8.3.1 and 8.5.1. The older Typer emitted deprecation warnings for two Click stream helpers.
In a separate environment with Typer 0.29.3, the CLI test runner echoed the simulated
confirmation into its captured output. The test now allows that one echoed line while
checking the JSON response. All 28 BLE tests and the mixed-device test passed against
the installed package with the checkout removed from `PYTHONPATH`.

### Documentation and lease checks during the timing investigation

The initial Python run passed 2,287 tests with three failures and five
skips. The agent guide lacked an execution marker on the tray example.
The TypeScript reference predated the new cross-device action syntax.
The gateway guide’s local WebSocket listener refused one connection.
The execution marker and regenerated reference fixed the first two
failures. All nine targeted documentation checks passed on rerun. The
listener failure did not recur there. The page harness now reserves
distinct loopback ports for its listeners together. The cause of the
failed connection was not established.

The next full run passed 2,292 tests with five skips. One expiry test
failed while acquiring a 100 ms grant across two upstreams. It passed
on its own. The [gateway lease tests](../../../sdk/python/tests/test_gateway_leases.py)
then forced expiry at four points. The gateway previously returned a
grant after its deadline in three cases and attributed expiry to an
unavailable peer in the fourth. It now checks the monotonic deadline
after upstream replies and journal writes. All four cases returned
`LEASE_EXPIRED`, with no local reservation or upstream grant left.

The normal expiry test now starts a 100 ms timer after both upstream
grants are active. Each upstream grant would otherwise last five seconds.
This distinguishes release by the gateway from expiry at the peers.
All 15 tests passed. In ten additional trials with the original 100 ms
request, both parts were acquired in 5.46 to 14.05 ms. At the 400 ms
check neither part remained and each renewal failed with `LEASE_EXPIRED`.
The final four-worker Python run passed the documentation and lease tests,
including all four forced expiry schedules. The default selection excludes
two opt-in slow tests. No full profile certification follows from these tests.

## Findings and changes by chapter

This is a crosswalk from the [17 specification chapters](../../../spec/bhms/README.md) to the implementation and the evidence collected. Statements about fixes describe this working tree. Inspection rows remain open until the implementation or deployment has independent review evidence.

| Chapter | Findings, changes and limits |
| --- | --- |
| 01 Overview | Traced the three paths from agent to device. A native server, gateway adapter and compact MCU have different hosting requirements. The MCU still needs a host to present the full agent surface. |
| 02 Transports | Tested stdio, loopback TCP, WebSocket, HTTP and simulated serial links. Corrected credential forwarding across upstream RPCs, preserved request metadata, and checked the actual WSS peer key before sending credentials. [Transport tests](../../../sdk/python/tests/test_discovery_transport.py) |
| 03 Lifecycle | Exercised discovery, reconnection, event flow and downgrade. Older requests must omit later manual and elicitation capabilities. Tested queue limits, overflow and policy changes during delivery in both SDKs. |
| 04 Devices | Aligned the [two-device freshness rule](#using-one-instruments-reading-to-control-another) across the specification, conformance runner and both SDKs. Verified batch observations, partial descriptions and capability discovery. The experiment rejects absent or ambiguous capability matches and unsupported travel units. |
| 05 Observations | [Checked delayed telemetry and link time](#delayed-telemetry-on-compact-links) for single and batch reads. [Checked groups of readings](#measuring-through-a-change-of-instrument-state) against a qualified station revision on both SDKs. Tested delivery age after waiting on other reads and dispatch after lease or evidence expiry. Separated passive resistance inspection from explicit measurement. Fixed late acquisitions, challenge handling and unbounded latency. [Fault trials](#what-the-agent-knew-before-each-move) checked 11 ways to invalidate a reading. |
| 06 Operations | Fixed verification from a cached encoder value and checked asynchronous comparisons. Added read-only lookup by key and identity assertions. Recovered across two lost replies without dispatching a second time. Unresolved effects retain the resource hold. |
| 07 Leases and authority | [Checked stop dispatch and confirmation across mixed racks](#stopping-a-rack-through-mixed-gateways), including a narrowed grant through two gateways. [Interrupted waiting controllers](#stopping-a-device-while-another-controller-waits) through the Python camera gateway and both TypeScript paths. [Tested stop](#stopping-a-measurement-during-a-journal-write) during lease and program writes. Closed gaps in action filtering and resource delegation. Child grants inherit the parent fence and cannot widen action sets or outlive the parent. Exercised gateway name translation, expiry, release and an empty action list. [Lease tests](../../../sdk/python/tests/test_gateway_leases.py) |
| 08 Programs | Added [sample age limits](#using-a-saved-measurement-after-a-wait), [measurement quality checks](#checking-measurements-before-setting-another-instrument), [unit checks and conversion](#calibrating-instruments-in-different-units), optional [verified effects](#requiring-verification-in-a-multi-instrument-program) and [reviewed descriptions](#replaying-a-program-after-an-instrument-changes-units). Aligned program grants at preflight and execution. Fixed [checkpoint recovery](#restarting-a-four-meter-program), parallel append order, cleanup, stop propagation and read deadlines. Both durable gateways recovered a reviewed program after process loss and refused to continue with a replaced meter. They now also check for [stops issued at an instrument](#stopping-an-experiment-at-the-instrument). |
| 09 Events and streams | Exercised subscriptions across a gateway, [durable event handling](#recovering-an-alert-after-an-agent-crash), camera event wakeup, [short gestures during inference](#when-motion-arrives-during-a-cpu-check) and stream reopening. [Stop events](#how-the-gateways-decide) distinguish new requests from later marked outcomes. [Two-hop recovery](#recovering-a-program-through-two-gateways) checks continuity back to the meter. Reconnection and expired visual evidence invalidate pickup sequences. The watcher samples the newest queued frame and can miss activity between samples. |
| 10 Errors | Exercised malformed messages, refused operations, unknown streams, failure and uncertainty. The gateway WebSocket fixture cannot directly carry the invalid UTF-8 vector. |
| 11 Compact binding | Built host and AVR firmware. Checked [unsolicited telemetry and retransmission timing](#delayed-telemetry-on-compact-links). Tested [command replay across boots](#commands-in-transit-during-a-reboot), [local hold on communication loss](#guarded-motion-during-a-link-outage) and [setpoint checks](#checking-a-measured-wavelength-before-sampling). Tested analog freshness, persistent epoch recovery, corrupt storage, replay and serial discovery. Physical board timing, line ownership and electrical faults remain open. |
| 12 Agent surface | Recovered a [lost agent and gateway](#restarting-the-agent-and-gateway) across Python and TypeScript using a shared caller journal. Both bridges check identity before acting on a lease wait. Exercised MCP, generated tools, manual sections, deterministic cascades and [local model trials](#local-model-trials). Both SDKs now share flattened core schemas. The [Node tests](../../../sdk/typescript/test/agent_preflight.test.ts) check measured-effect requirements, leases and replay. The [cross-language test](../../../sdk/typescript/test/interop-python.test.ts) turns one Python FIFO reading into a verified move with an independent encoder check. Generalization across tasks and models remains open. |
| 13 Security | Added bounded opt-in discovery, quarantined candidates, guest read restrictions and pinned commissioning. Tested an unexpected key and failed admission on loopback. Real network and credential lifecycle review remains open. |
| 14 Conformance | Synchronized the chapter index and packaged requirements. Added [five earlier-version checks](../../../sdk/python/src/bhms/conformance/checks/v03.py) and [six v0.4 checks](../../../sdk/python/src/bhms/conformance/checks/v04.py). Regenerated references and corrected stale quickstart and conformance examples. |
| 15 Mappings | Exercised synthetic SCPI, Modbus TCP, CANopen and Bluetooth GATT behavior along with the mixed-language workcell. SimLab includes OPC UA and other adapter tests. Home Assistant was unavailable. |
| 16 Streams and blobs | Tested [connection lifetime and abandoned streams](#recovering-streams-after-a-disconnect). Corrected sink acknowledgements, blob references, pipe routing, cancellation, producer checks, advertised transports and capacity accounting. Exercised [two concurrent viewers](#two-viewers-sharing-the-advertised-capacity) and [Python lifecycle regressions](../../../sdk/python/tests/test_stream_lifecycle.py). |
| 17 Drivers and topology | Preserved nested device IDs and checked each coupled device in a [260-device chain](#stopping-a-rack-through-mixed-gateways). Added [Modbus TCP profiles](#integrating-light-with-modbus-tcp), SCPI profile selection, watchdog stop latching and bus acknowledgement checks. Tested digest format, relations and challenged reads. Corrected stage overshoot and velocity after a captured frame disagreed with commanded position. Topology syntax alone cannot establish wiring or calibration. |

The schema contains 34 methods and 280 definitions. Seven previously incomplete method contracts now have examples and typed support across the SDKs, covering manual contents and reads, lease lists and delegation, program validation, stream push and piping. Python callers can still use keyed lookup. To serialize a typed reply with the protocol's field names use `bhms.protocol.types.to_wire(reply)`.

## Remaining work, in priority order

1. **Commission and recover real equipment under supervision.** Validate on an isolated network and physical serial links. Check device identity across reboots, unplug and replug, credential rotation, calibration and the actual state after loss of power or communication. Verify which changes the station revision covers, including uncommanded drift and return to the previous state. Reconcile unknown effects before retrying. Require independent equipment-specific limits and verification before enabling unattended control.
2. **Complete discovery and access control.** The [Python discovery extension](../../../sdk/python/src/bhms/extensions/discovery.py) supports a registry, opt-in IPv4 and IPv6 mDNS, local Linux Compact profiles, bonded Bluetooth LE instruments and SCPI identity matching on assigned endpoints. Qualify multicast on physical interfaces, IPv6 link-local TLS, late or proxied DNS-SD responses, coordinated key rotation and failover between gateways. Serial identity still depends on trusted link assignment and reviewed sidecars. Physical HCI controllers, rotating BLE addresses, additional legacy drivers and delegated ownership of forwarded media sessions remain open.
3. **Qualify multi-user streaming and long runs.** Test sustained device churn and retention, simultaneous journal and media pressure, connection loss during delegated media transfers, policy changes during long programs and upstreams that lose their own journal. Review source visibility and sideband authorization across transports. Managed Node connections require the host to supply trusted endpoints and credentials at startup. An event gap can hide a replacement. No continuity check can prove physical identity using only self-reported metadata.
4. **Validate general agent behavior.** Extend the first local trials to held-out device families, models and fault schedules. Test whether a model can construct a valid experiment with less task-specific guidance. Evaluate camera rules on labeled, consented room recordings with occlusion, variable light, door motion and multiple objects. Measure missed events, false alerts and notification latency. The agent can research public metadata and choose between two reviewed pipelines using three pinned models. Independent evaluation of new model families, unseen tasks, resource isolation and broader provider support remain open.

## Reproduce from the repository root

Use Bash on Linux, Python 3.12 with the [SDK extras](../../../sdk/python/pyproject.toml) for MCP, HTTP and OpenAI plus pytest, pytest-asyncio, pytest-xdist, pytest-timeout, cryptography, NumPy and Pillow, Node 20 or later with the SDK dependencies installed, CMake, Ninja and a C/C++ toolchain. The default SDK run used MCP 1.26.0. Use a separate environment with `simlab[test]` and the local Python SDK for MuJoCo and MCP 2. The Qubo tests use the example's existing GPU environment and cached model. The commands below write new test evidence under a temporary directory.

```bash
set -euo pipefail
D="$(mktemp -d)"
V=docs/validation/2026-12-12-bhms
mkdir -p "$D/profiles"
export PYTHONPATH="$PWD/sdk/python/src:$PWD/simlab/src:$PWD"
unset ANTHROPIC_API_KEY OPENAI_API_KEY BHMS_LIVE_OPENAI BHMS_TOKEN BHMS_GATEWAY_STATE_DIR
unset BHMS_SIMAVR_SSH BHMS_SIMAVR_COMMAND SIMLAB_HA_URL SIMLAB_HA_REFRESH
unset ALERT_WEBHOOK_URL TWILIO_AUTH_TOKEN WHATSAPP_ACCESS_TOKEN
cmake -S sdk/c -B "$D/c" -G Ninja
cmake --build "$D/c"
ctest --test-dir "$D/c" --output-on-failure
cmake -S hardware/actuator/firmware -B "$D/fw" -G Ninja
cmake --build "$D/fw"
ctest --test-dir "$D/fw" --output-on-failure
export BHMS_SIM_ARM="$D/fw/sim_arm" BHMS_SIM_BENCH="$D/c/sim_bench"
export BHMS_SIM_FILTER="$D/c/sim_filter"
export BHMS_SIM_DEVICE="$D/c/sim_device"
export BHMS_SIM_UNIVERSAL="$D/c/sim_universal_mcu"
(cd sdk/typescript && npm run gen-types && npm test)
python3 docs/bhms/tools/gen_reference.py --check
python3 "$V/check_servers.py" "$D/evidence"
# Simulated equipment only. The inline run is a negative control.
python3 "$V/run_stop_latency.py" --repeat 5 --check > "$D/stop-final.json"
# Build sdk/typescript first. The recorded version was Node 24.22.1.
node "$V/node_stop_latency.mjs" 5 --check > "$D/node-stop-restart.json"
node "$V/node_stop_latency.mjs" 1 --inline --check > "$D/node-stop-inline.json"
python3 "$V/run_stop_latency.py" --inline --phase action > "$D/stop-inline.json"
python3 -m pytest -q sdk/python/tests/{test_stop_during_sync,test_bus_dispatch,test_compact_gateway,test_compact_stop_tokens}.py
python3 -m bhms conformance conformance-device:unix --strict --seed 7 --json "$D/unix.json"
python3 -m bhms conformance gateway --strict --seed 7 --json "$D/profiles/gateway.json"
python3 -m bhms conformance compact-gateway -p compact --strict --seed 7 --json "$D/profiles/compact-gateway.json"
python3 -m bhms conformance agent-bridge -p agent --strict --seed 7 --json "$D/profiles/agent-bridge.json"
python3 -m bhms conformance gateway:http -p http --strict --seed 7 --json "$D/profiles/gateway-http.json"
python3 "$V/run_focus.py" "$D/focus.json"
python3 "$V/run_managed_lab.py" "$D/managed-focus.json"
python3 "$V/run_managed_lab.py" --video "$D/managed-focus-video.json"
python3 "$V/run_managed_lab.py" --video --lose-replies "$D/managed-focus-recovery.json"
python3 "$V/run_identity_lab.py" "$D/identity-lab.json"
cmp "$V/identity-lab.json" "$D/identity-lab.json"
python3 "$V/run_program_lab.py" "$D/program-lab.json"
cmp "$V/program-lab.json" "$D/program-lab.json"
python3 "$V/run_program_lab.py" --gateway node "$D/node-program-lab.json"
cmp "$V/node-program-lab.json" "$D/node-program-lab.json"
python3 "$V/run_agent_restart.py" "$D/agent-restart.json"
cmp "$V/agent-restart.json" "$D/agent-restart.json"
# Use a Node runtime with built-in SQLite for the cross-language cases.
if node -e 'process.exit(require("node:module").isBuiltin("node:sqlite") ? 0 : 1)'; then
  python3 "$V/run_agent_overlap.py"
  python3 "$V/run_agent_restart.py" --matrix "$D/agent-restart-matrix.json"
  cmp "$V/agent-restart-matrix.json" "$D/agent-restart-matrix.json"
fi
python3 "$V/run_stream_lab.py" "$D/stream-lab.json" --cycles 96
python3 "$V/run_observation_lab.py" "$D/observation-faults.json" --summarize \
  "$D/focus.json" "$D/managed-focus-recovery.json" "$D/challenged-focus.json"
diff -u "$V/observation-faults.json" "$D/observation-faults.json"
diff -u "$V/challenged-focus.json" "$D/challenged-focus.json"
python3 "$V/run_lookup_chain.py"
python3 "$V/run_interop.py"
# All three commands launch local simulators. The mixed stdio run should exit 3 for unproven checks.
stdio_status=0
python3 -m bhms conformance "stdio:node $PWD/$V/serve_ts_gateway.mjs" --strict --seed 7 --allow-effects \
  -p core -p gateway -p leases -p programs --json "$D/tsgw-check.json" || stdio_status=$?
test "$stdio_status" -eq 3
BHMS_TEST_MANAGED=1 python3 -m bhms conformance gateway --gateway-command "node $PWD/$V/fixture_ts_gateway.mjs" \
  --strict --seed 7 --json "$D/tsfleet.json"
BHMS_TEST_MANAGED=1 python3 -m bhms conformance gateway:http -p http --gateway-command "node $PWD/$V/fixture_ts_gateway.mjs" \
  --strict --seed 7 --json "$D/tshttp.json"
python3 "$V/check_ts_gateway.py" "$D/tsgw-check.json" "$D/tsfleet.json" "$D/tshttp.json"
```

Point `SIMLAB_ARM_MODEL` at the [Menagerie SO-ARM100 model](https://github.com/google-deepmind/mujoco_menagerie/tree/main/trs_so_arm100) with the adjacent `assets` folder containing its 18 meshes. The XML used here had SHA-256 `1901fe7e86d2458e2011390bf52014c1f6f4fcea79abef1788b3108ea9781955`. Continue in the same shell. Omit the two environment setup lines if an equivalent SimLab environment is already present at that path.

```bash
uv venv --python /usr/bin/python3 "$D/sim"
uv pip install --python "$D/sim/bin/python" './simlab[test]' ./sdk/python
"$D/sim/bin/python" "$V/run_legacy_lab.py" --stations 8 --csv "$D/legacy-inspection.csv"
diff -u "$V/legacy-inspection.csv" "$D/legacy-inspection.csv"
"$D/sim/bin/python" "$V/measure_legacy_clock.py" "$D/legacy-clock.json"
"$D/sim/bin/python" "$V/run_legacy_lab.py" --stations 26 --page-size 12 --lease-ms 4000 \
  --csv "$D/legacy-26.csv" --report "$D/legacy-26.json"
diff -u "$V/legacy-26.csv" "$D/legacy-26.csv"
"$D/sim/bin/python" "$V/run_legacy_lab.py" --stations 32 --page-size 10 --lease-ms 3000 \
  --csv "$D/legacy-32.csv" --report "$D/legacy-32.json"
diff -u "$V/legacy-32.csv" "$D/legacy-32.csv"
# Reuse the built Node SDK. These recovery tests need built-in node:sqlite (tested on Node 24.22.1).
if node -e 'process.exit(require("node:module").isBuiltin("node:sqlite") ? 0 : 1)'; then
  "$D/sim/bin/python" "$V/run_legacy_lab.py" --controller mixed --interrupt \
    --stations 32 --page-size 10 --lease-ms 3000 \
    --csv "$D/legacy-mixed-32.csv" --report "$D/legacy-mixed-32.json"
  cmp "$V/legacy-32.csv" "$D/legacy-mixed-32.csv"
  "$D/sim/bin/python" "$V/run_legacy_lab.py" --controller node --interrupt \
    --stations 26 --page-size 12 --lease-ms 4000 \
    --csv "$D/legacy-node-26.csv" --report "$D/legacy-node-26.json"
  cmp "$V/legacy-26.csv" "$D/legacy-node-26.csv"
  # Both substitution controls must suspend with zero routed parts.
  for point in gap route; do
    host=mixed
    if [ "$point" = route ]; then host=node; fi
    "$D/sim/bin/python" "$V/run_legacy_lab.py" --controller "$host" --interrupt \
      --swap-at "$point" --stations 1 --page-size 1 --lease-ms 2000 \
      --report "$D/legacy-swap-$point.json"
  done
fi
# Run these commands separately from other heavy suites.
export OPENBLAS_NUM_THREADS=1
python3 "$V/run_scpi_restore.py" --report "$D/scpi-restore.json"
python3 "$V/run_freshness_lab.py" > "$D/freshness-lab.json"
cmp "$V/freshness-lab.json" "$D/freshness-lab.json"
# Only static description checks and the passive wire observer run here.
for station in "python3 $PWD/$V/run_freshness_lab.py --station" \
               "node $PWD/$V/freshness_lab.mjs --station" \
               "node $PWD/$V/freshness_lab.mjs --gateway"; do
  python3 -m bhms conformance "stdio:$station" -p core --only descriptions.static-rules \
    --strict --seed 7 --allow-unproven
done
"$D/sim/bin/python" "$V/run_controller_restart.py" --stations 32 --lease-ms 4000 \
  --report "$D/controller-32.json" --csv "$D/controller-32.csv"
cmp "$V/legacy-32.csv" "$D/controller-32.csv"
"$D/sim/bin/python" "$V/run_controller_restart.py" --negative --lease-ms 1800 \
  --report "$D/controller-interruptions.json"
cmp "$V/controller-interruptions.json" "$D/controller-interruptions.json"
export MUJOCO_GL=egl
: "${SIMLAB_ARM_MODEL:?Set the absolute path to so_arm100.xml}"
export SIMLAB_ARM_MODEL
(
  export PATH="$D/sim/bin:$PATH"
  cd simlab
  tasks=$(python3 -c 'from simlab.agents.tasks import load_tasks; print(",".join(t for t,v in load_tasks().items() if not v.params.get("ha")))')
  python3 -m simlab.agents.runner --agent scripted --tasks "$tasks" --seeds 1,2,3 --out "$D/matrix"
  python3 -m simlab.agents.runner --agent scripted --seeds 4,5,6 --out "$D/recovery" \
    --tasks uc4-load-and-image,uc4-reply-loss,uc4-power-cut,uc4-load-and-image-drop
)
python3 "$V/summarize.py" "$D/matrix" "$D/focus.json" "$D/evidence" \
  --profiles "$D/profiles" --recovery-matrix "$D/recovery"
ls "$D/evidence"
```

The summary checks profile IDs against the index, scenario outcomes and seeds, measured violations, image counts and the three focus fixtures. Timing and captured bytes can vary. Inspect new digests within each run. For the broader regression suites use the same environment variables.

```bash
(cd sdk/python && python3 -m pytest -q -n 5 --dist=loadfile -rs --durations=8 --tb=short)
(cd sdk/python && python3 -m pytest -q -m slow -n 2 --dist=loadfile tests/test_docs_examples.py tests/test_conformance_runner.py)
(cd sdk/python && "$D/sim/bin/python" -m pytest -q tests/test_bridge_mcp.py)
(cd simlab && PATH="$D/sim/bin:$PATH" python3 -m pytest -q -rs)
python3 -m pytest -q -o asyncio_mode=auto examples/bhms/v04_universal_e2e/test*.py \
  sdk/python/tests/test_hifi_emulators.py sdk/python/tests/test_v05_v10_extensions_auth_drivers.py
HF_HUB_OFFLINE=1 examples/bhms/qubo_guardian/.venv/bin/python -m pytest -q examples/bhms/qubo_guardian/test_*.py
Q=examples/bhms/qubo_guardian
HF_HUB_OFFLINE=1 "$Q/.venv/bin/python" "$V/run_vision_event.py"
HF_HUB_OFFLINE=1 CUDA_VISIBLE_DEVICES="" "$Q/.venv/bin/python" "$V/run_vision_event.py" --outage --report "$D/pickup-outage-cpu.json"
HF_HUB_OFFLINE=1 CUDA_VISIBLE_DEVICES="" "$Q/.venv/bin/python" "$V/run_remote_vision.py" --report "$D/remote-vision.json"
HF_HUB_OFFLINE=1 CUDA_VISIBLE_DEVICES="" "$Q/.venv/bin/python" "$V/run_pickup_recovery.py" --report "$D/pickup-recovery.json"
cmp "$V/pickup-recovery.json" "$D/pickup-recovery.json"
HF_HUB_OFFLINE=1 CUDA_VISIBLE_DEVICES="" "$Q/.venv/bin/python" "$V/run_pickup_recovery.py" \
  --interrupt-rule --report "$D/pickup-recovery-interval.json"
cmp "$V/pickup-recovery-interval.json" "$D/pickup-recovery-interval.json"
CUDA_VISIBLE_DEVICES="" HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=1 \
  "$Q/.venv/bin/python" -m pytest -q "$Q"/test_*.py -k 'not real_gpu_inference'

# Optional CUDA experiment. Permit HTTPS only for initial staging when the pinned files are missing.
S="$HOME/.cache/bhms/guardian-sim"
"$Q/.venv/bin/python" "$Q/vision_models.py" pickup --work-dir "$S" --allow-download
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 OMP_WAIT_POLICY=PASSIVE OMP_NUM_THREADS=2 MKL_NUM_THREADS=2 \
  KMP_BLOCKTIME=0 OPENCV_FOR_THREADS_NUM=1 OPENBLAS_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false \
  "$Q/.venv/bin/python" "$V/run_pickup_recovery.py" --models "$S/models" --interrupt-rule \
  --report "$D/pickup-recovery-interval-gpu.json"
HF_HUB_OFFLINE=1 "$Q/.venv/bin/python" "$V/run_vision_event.py" \
  --models "$S/models" --report "$D/pickup-gpu.json"
HF_HUB_OFFLINE=1 "$Q/.venv/bin/python" "$V/run_vision_event.py" --outage \
  --models "$S/models" --report "$D/pickup-outage-gpu.json"

# Optional public research and cold-cache run. The two new directories must start empty.
# These commands contact Hugging Face for metadata and model files.
mkdir "$D/cold-models" "$D/small-room"
(
  unset HF_HUB_OFFLINE TRANSFORMERS_OFFLINE
  export OMP_NUM_THREADS=2 MKL_NUM_THREADS=2 OMP_WAIT_POLICY=PASSIVE OPENCV_FOR_THREADS_NUM=1
  export TOKENIZERS_PARALLELISM=false
  "$Q/.venv/bin/python" "$V/run_pickup_recovery.py" --interrupt-rule --research \
    --models "$D/cold-models" --max-download-bytes 900000000 --report "$D/pickup-research-cold-gpu.json"
  "$Q/.venv/bin/python" "$Q/vision_models.py" pickup_small --work-dir "$D/small-room" --allow-download
)
(
  export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 OMP_WAIT_POLICY=PASSIVE
  export OMP_NUM_THREADS=2 MKL_NUM_THREADS=2 KMP_BLOCKTIME=0 OPENCV_FOR_THREADS_NUM=1
  export OPENBLAS_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false
  "$Q/.venv/bin/python" "$V/run_pickup_recovery.py" --models "$D/small-room/models" --plan \
    --interrupt-rule --report "$D/pickup-research-offline-gpu.json"
  HF_HUB_CACHE="$D/empty-hub" "$Q/.venv/bin/python" "$V/run_vision_event.py" \
    --models "$D/small-room/models" --outage --report "$D/pickup-small-outage-gpu.json"
  HF_HUB_CACHE="$D/empty-hub" "$Q/.venv/bin/python" "$V/run_pickup_recovery.py" --models "$D/small-room/models" --restart-room \
    --interrupt-rule --report "$D/pickup-room-restart-normal-gpu.json" --trace "$D/pickup-room-restart-normal-gpu-trace.json"
  HF_HUB_CACHE="$D/empty-hub" "$Q/.venv/bin/python" "$V/run_pickup_recovery.py" --models "$D/small-room/models" --restart-room \
    --interrupt-rule --interrupt-coverage --report "$D/pickup-room-restart-faults-gpu.json" \
    --trace "$D/pickup-room-restart-faults-gpu-trace.json"
)

# Separate CUDA test using the pinned detector from the local Hugging Face hub cache.
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 OMP_NUM_THREADS=2 OPENCV_FOR_THREADS_NUM=1 TOKENIZERS_PARALLELISM=false \
  "$Q/.venv/bin/python" -m pytest -q "$Q/test_qubo_guardian.py" -k real_gpu_inference

# Optional timing test with the same snapshots. Exits nonzero on expiry and writes diagnostics.
CUDA_VISIBLE_DEVICES="" HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 OMP_WAIT_POLICY=PASSIVE \
  OMP_NUM_THREADS=6 MKL_NUM_THREADS=6 KMP_BLOCKTIME=0 OPENCV_FOR_THREADS_NUM=1 \
  OPENBLAS_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false "$Q/.venv/bin/python" \
  "$V/run_vision_event.py" --outage --models "$S/models" --pickup-profile full --report "$D/pickup-outage-models-cpu.json"

# Short adaptive run. Omit --smoke for all 13 checks. Host contention affects both runs.
CUDA_VISIBLE_DEVICES="" HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 OMP_WAIT_POLICY=PASSIVE \
  OMP_NUM_THREADS=6 MKL_NUM_THREADS=6 KMP_BLOCKTIME=0 OPENCV_FOR_THREADS_NUM=1 \
  OPENBLAS_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false "$Q/.venv/bin/python" \
  "$V/run_vision_event.py" --outage --models "$S/models" --smoke --report "$D/pickup-smoke-cpu.json"

# Compare decoder outputs and repeat the entire sequence, without other test jobs.
(
  export CUDA_VISIBLE_DEVICES="" HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 OMP_WAIT_POLICY=PASSIVE
  export OMP_NUM_THREADS=6 MKL_NUM_THREADS=6 KMP_BLOCKTIME=0 OPENCV_FOR_THREADS_NUM=1
  export OPENBLAS_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false
  "$Q/.venv/bin/python" "$V/run_pickup_recovery.py" --models "$S/models" --report "$D/pickup-recovery-cpu.json"
  "$Q/.venv/bin/python" "$V/run_pickup_recovery.py" --models "$S/models" --interrupt-rule \
    --report "$D/pickup-recovery-interval-cpu.json"
  "$Q/.venv/bin/python" "$V/check_vision_cpu.py" "$S/models" "$D/cpu-attention.csv"
  "$Q/.venv/bin/python" "$V/run_vision_event.py" --outage --models "$S/models" --report "$D/pickup-full-cpu.json"
)
```

### Optional Bluetooth LE run

Continue in the same shell with the SDK dependencies and test tools installed. The virtual
controllers use the pinned library from the SDK's `ble` extra. The tests and experiment run
locally without access to a system Bluetooth adapter.

```bash
uv venv --system-site-packages --python "$(command -v python3)" "$D/ble-env"
E="$D/ble-env/bin/python"
uv pip install --python "$E" 'bumble==0.0.236'
(cd sdk/python && "$E" -m pytest -q tests/test_ble_discovery.py tests/test_discovery_compact.py)
"$E" "$V/run_ble_lab.py" --count 8 --target 360 > "$D/ble-lab.json"
diff -u "$V/ble-lab.json" "$D/ble-lab.json"
```

### Optional local AVR run

Continue in the same shell with `D`, `V` and `PYTHONPATH` set above. This Ubuntu run used the
host C compiler and libelf development headers. The AVR packages can be extracted into the
temporary directory without installing them system-wide. Skip the package extraction and
leave `BHMS_AVR_PREFIX` unset when the toolchain is already installed under `/usr`.

```bash
mkdir -p "$D/avr/packages" "$D/avr/toolchain"
(
  cd "$D/avr/packages"
  apt-get download gcc-avr binutils-avr avr-libc libsimavr-dev libsimavr2 arduino-core-avr
  for archive in *.deb; do dpkg-deb -x "$archive" "$D/avr/toolchain"; done
)
export BHMS_AVR_PREFIX="$D/avr/toolchain/usr"
sdk/c/scripts/avr_sim_test.sh "$D/avr/out"
for board in atmega328p atmega2560; do
  pin=5
  if [ "$board" = atmega2560 ]; then pin=7; fi
  runner="$D/avr/out/runner --mcu $board --freq 16000000 --adc0-mv 1667 --led-pin $pin"
  BHMS_SIMAVR_COMMAND="$runner --eeprom $D/avr/$board.bin $D/avr/out/$board/$board.elf" \
    python3 -m pytest -q sdk/python/tests/test_compact_simavr.py
done
python3 "$V/run_avr_lab.py" "$D/avr/out" > "$D/avr/repeat.json"
diff -u "$V/avr-lab.json" "$D/avr/repeat.json"
```

Closing each gateway tears down two Compact links. The diagnostic messages about these
links ending go to standard error. The JSON on standard output contains only the observations,
tool count, command order, replay count and pin transitions.

## Finding a saved experiment across a large registry

An operator asked for a polarimetry scan in a named booth. The agent knew neither
the bench IDs nor the approved digest. The gateway allowed reads and one
`programs:run:<digest>` grant. A separate operator registered the procedures.
Two had the same name, one for a different booth. The requested one came last
in a registry of 73 entries. Three separately addressed instrument servers share a Python process and expose
36 devices across 12 booths over Unix sockets. The controllers connect to an
authenticated Python or Node gateway over loopback WebSocket.

### What failed and what changed

* **Discovery.** The original bridges searched only the first registry page and
  continued only the devices. The Python regression with seven programs and a
  page limit of two missed five entries. A filtered lookup of the last one came
  back empty. The Node result also leaked `devices/list` envelope fields into the
  closed `AgentFindData` schema. Both now expose independent opaque cursors,
  including on filtered pages without matches. They rank matches within a result
  by word overlap. The [agent guide](../../bhms/guides/connecting-agents.md#find-and-review-a-saved-procedure)
  shows how to continue the search.
* **Inspection.** `bhms_describe` now accepts a full `program_digest` and checks
  the canonical hash of the returned program, the advertised digest and the
  shared metadata. Device selectors cannot be mixed into this call. Registry
  descriptions are untrusted data. The digest alone conveys no authority.
  The [Python](../../../sdk/python/tests/test_agent_registry.py) and
  [TypeScript](../../../sdk/typescript/test/agent_registry.test.ts) tests
  include changed content, inconsistent metadata and stuck cursors. The
  [MCP test](../../../sdk/python/tests/test_bridge_mcp.py) continues a ranked
  result and confirms that inspection takes no measurement.
* **Model guidance.** In the [pilots](registry-pilots.json), the model first
  chose the wrong same-named program. Then it searched by device-only filters.
  After the tool description explained the text filter it found the right
  program but omitted a caller key. The application withheld dispatch and gave
  a concrete example of the missing key and empty arguments. The final pilot
  completed. The comparison below excludes these development attempts.

### Experiment and checks

The [lab](run_registry_lab.py) generates opaque instrument IDs and independent
light and dark levels for each seed. It reads a covered reference, sets an
analyzer angle, checks a fresh encoder measurement, then reads the photometer.
The procedure repeats this sequence at 0°, 30°, 60° and 90°. A cleanup step
commands zero. The simulator calculates light with a squared cosine and a dark
offset. The checker uses exact expected fractions of 1, 3/4, 1/4 and 0 after
subtracting the offset and dividing by the zero-degree signal. The Indigo
example returned 196, 152, 64 and 20 lx with a 20 lx dark reference. These are
synthetic measurements. The independent simulator trace checks the final stage
position, the order of every reading and the absence of work at other booths.

In the [24 scripted trials](registry-matrix.json), three seeds crossed two
gateways, two tool hosts and two encoder conditions. With seven entries per
page, each host enumerated all devices and programs without duplication over
11 calls. Searching by text returned one match, then zero, then one. The
controller read both procedures, checked the device tags and exact step
contract, and confirmed the other digest was refused. Twelve scans completed.
In the other twelve, a 60° request produced a 61° encoder reading. All failed
with `STALE` before taking another light reading. Cleanup returned the stage
to zero. All 24 same-key replays and operation lookups returned the original
operation without repeating the scan.

### Local model comparison before server search

The installed Qwen3 4B Instruct model issued native tool calls through the
Python Ollama adapter. Each row uses the same three simulator seeds and two
gateways. The user request supplies a booth and a procedure name. The host
checks the visible program against a known procedure template and requires
inspection and a key before dispatch. The gateway separately restricts execution
to the approved digest. A deterministic reviewer computes the answer from
the completed operation. It can request a correction if the model tries to
finish early. These are supervised, repeated fixtures with a known layout.

| Registry page size | Maximum pages searched per text call | Verified scans | Incomplete without effects |
| ---: | ---: | ---: | ---: |
| [24](registry-local.json) | 4 | 6/6 | 0 |
| [7](registry-small.json) | 4 | 0/6 | 6 |
| [7](registry-wide.json) | 12 | 6/6 | 0 |

The small-page default repeatedly surfaced only the other booth. The model
failed to continue through the empty page. All six sessions exhausted their
correction allowance without an instrument action. Raising the host limit
covered all eleven pages in one search. The prompt and authorization stayed
the same. The cap on model-visible matches stayed at 50. More pages cost
round trips, and a larger registry can still require continuation. Hosts that
must establish a unique match should walk both cursors deterministically and
verify the procedure against their own policy.

The [Python profile](registry-python-agent.json) and [Node profile](registry-node-agent.json)
each passed 12 automated checks covering 22 requirements. The Node fixture
included a registered procedure. Both reports leave BHMS-AGT-033 for manual
inspection and lack an implementation commit for a formal claim. Local command,
endpoint and session fields were omitted from these report copies.

### Rechecking the 96-device lab

A concurrent test run exposed [three expired stability polls](legacy-expired-stability.json).
One balance status arrived at 1,180 ms against the controller’s 1,000 ms limit.
The inspection stopped. The [controller](run_legacy_lab.py) now checks the
property contract and error before polling again. Only a passive stability
poll refused for age with `mayHaveActed: false` qualifies. Each attempt uses a
new challenge within the original 15-second settling timeout. This change
does not retry a transaction or relax the age limit. The [fault test](test_legacy_freshness.py)
injects this refusal before tare and checks the challenge, command and sample counts.

The [repeat](legacy-mixed-32-registry.json) used 16 Node hosts and 16 Python hosts,
with one interrupted Node process and takeover in Python. It completed 7,406
tool calls, 2,193 lease renewals, 544 mass readings and 384 resistance measurements.
All [128 decisions and measurements](legacy-mixed-32-registry.csv) matched
[the original CSV](legacy-32.csv) byte for byte. No leases remained. The repeat
did not measure the frequency of expired polls.

### Regression results before server search

Node 24 passed 566 tests. Node 20 passed 540 and skipped 26. The Python
run with the AVR simulator passed 2,330 tests and skipped four. One test
failed in setup when another socket took the released UDP test port before
the multicast responder bound it. The [fixture](../../../sdk/python/tests/test_discovery_mobility.py)
now reserves that port through startup and address changes. Ten parallelized
repetitions passed, as did the 51-test discovery, registry, token and
reference check. The complete Python suite was not rerun after that fixture
change. The MCP 2 environment passed all 11 bridge tests separately. The
three paid-provider tests stayed disabled. The offline evidence suite passed
86 checks. These counts describe this working tree and the local test environments.

### Searching before pagination

The [optional registry extension](../../../spec/bhms/08-programs.md#851-optional-search-of-a-large-registry)
lets the server rank matching names and descriptions across the whole registry
before returning a page. The same `bhms_find` tool uses it automatically.
Without it, the two bridges still support bounded local filtering. The control
hides the extension on every discovery response from the simulated gateways,
including refreshes during a session. It uses the current code on both paths.

The repeat used seven entries per page, the default budget of four registry
requests per text call and the same local model, three seeds and two gateways.
The requested digest sorted last. The model ran through the Python tool host.
The scripted controller also tested the Node tool host.

| Discovery path | Programs | Model runs verified | Registry requests for one complete scripted text search |
| --- | ---: | ---: | ---: |
| [List only](registry-list-model.json) | 73 | 0/6 | [11 across three tool calls](registry-list-control.json) |
| [Ranked search](registry-ranked.json) | 73 | 6/6 | [1](registry-ranked-matrix.json) |
| [Ranked search](registry-ranked-model-large.json) | 1,025 | 6/6 | [1](registry-ranked-large.json) |

Every successful model run received both procedures on the first search.
Each used four to six model requests overall. Four of six runs at each size
needed one correction from the host. The application still checked the steps,
required an operation key and calculated the final transmission from recorded
readings. Each incomplete control stopped without a measurement. A host that
needs exhaustive results must handle continuation even when the model fails to.

The scripted trials first enumerated both catalogs independently. This took
11 calls at 73 programs and 147 at 1,025. The table counts only filtered
registry requests, excluding enumeration, device lookup, inspection and
execution. All 24 ranked runs with 73 programs and eight with 1,025 matched
the corresponding instrument traces in the earlier matrix. Sixteen scans
completed and sixteen stopped on the 61° encoder reading. The other grant was
refused in every run. Replaying each operation key and looking it up produced
no additional readings.

In [six more model runs](registry-ranked-slip.json), the simulator returned
61° for a 60° request. Neither the user prompt nor the agent got advance
notice. The registered program stopped before the next light reading and
commanded zero. The simulator independently confirmed the final position.
The operation state was `failed`, with `STALE` and `mayHaveActed: true`.
The Ollama adapter stopped with `unknown` because the operation reported
possible effects. The host then used `bhms_operation` with the original key and found
the same failed operation in all six runs. No second run was sent and no
transmission value was reported. Looking up an operation alone cannot
verify the physical position of a stage.

The reference servers scan the metadata again on each search page. They yield
between batches of 32 and retain only a page plus one more match between
batches. This reduces network traffic for sparse matches. It still takes work
proportional to the registry size per page. These tests establish neither a
worst-case latency bound nor performance on a small physical device. The tests
also cover 75 matches across the 50-result tool limit, registrations between
pages, foreign cursors and an advertised method that becomes unavailable.

The [96-device repeat](legacy-mixed-32-search.json) used the same mixed lab and
crash point as the earlier restart trial. The two hosts made 7,349 tool calls
and renewed leases 2,078 times. Python recovered the Node host's interrupted
load by key. All [128 measurements and decisions](legacy-mixed-32-search.csv)
matched the original CSV byte for byte. The simulator recorded 128 loads,
32 tares and no outstanding leases.

A separate [simulated camera repeat](registry-pickup-outage.json) used generated
frames and the CPU test detector. Eleven control cases, including lifting
the bag with the door open, produced no alert. The closed-door pickup during a
gateway outage reached the existing subscriber after reconnect. Replay
returned the same event. There was one local notification, 332.2 ms after
the lift. This measures one simulated run. No real room, external notification
service or model API was involved.

The [strict profiles](registry-search-profiles.json) cover the registry and
agent surface on both implementations. The first full Python run found
a missing recovery hint on an invalid cursor (BHMS-ERR-003). The standalone
registry check had previously accepted the right code and field without the
hint. Both implementations now give a recovery step, and the profile checks
for it. The report copies omit local commands, endpoints and session IDs.
BHMS-AGT-033 remains an inspection. All four profiles lack a commit identifier
and the Node registry report also lacks a device classification.
The [core report extracts](registry-search-core.json) include the failing
observer and both repeats after the change. On each SDK, 100 checks passed
and eight did not apply. Across core, leases, events, programs and registry,
172 requirements passed, 24 were skipped and seven did not apply.

### Regression results with server search

The full Python SDK run passed 2,338 tests with four skips and eight deprecation
warnings from Typer and Click. It included the compiled AVR program under
simavr. The separate MCP 2 environment passed all 11 MCP tests, including
the one skipped on the default MCP version. Three live paid-provider tests
stayed disabled. Node 24 passed 570 tests. Node 20 passed 544 and skipped 26.
The [offline evidence checks](test_recorded_evidence.py) passed 97 tests.
The scripted ranked matrices at both sizes also matched a second run byte
for byte.

### Repeat the registry trials

Run from the repository root with the Python SDK test dependencies, a built
Node SDK and Node 24. The local model runs additionally require the installed
Ollama model and digest pinned in the script. They use no paid API. The script
stores the tool arguments and simulator traces for these disposable fixtures.
Use an empty output directory.

```bash
V=docs/validation/2026-12-12-bhms
D=$(mktemp -d)
export PYTHONPATH="$PWD/sdk/python/src:$PWD"
npm --prefix sdk/typescript run build
python3 "$V/run_registry_lab.py" "$D/control.json" --page-size 7 --list-only
python3 "$V/run_registry_lab.py" "$D/ranked.json" --page-size 7
python3 "$V/run_registry_lab.py" "$D/large.json" --page-size 7 --programs 1025 --seeds 5
python3 "$V/run_registry_lab.py" "$D/local.json" --model --list-only
python3 "$V/run_registry_lab.py" "$D/small.json" --model --page-size 7 --list-only
python3 "$V/run_registry_lab.py" "$D/wide.json" --model --page-size 7 --search-pages 12 --list-only
python3 "$V/run_registry_lab.py" "$D/model.json" --model --page-size 7
python3 "$V/run_registry_lab.py" "$D/model-large.json" --model --page-size 7 --programs 1025
python3 "$V/run_registry_lab.py" "$D/slip.json" --model --page-size 7 --programs 1025 --slip
python3 -m bhms conformance conformance-device --strict --seed 7 --json "$D/python-core.json"
python3 sdk/typescript/scripts/conformance.py conformance-device --strict --seed 7 --json "$D/node-core.json"
python3 -m bhms conformance conformance-device -p registry --strict --seed 7 --json "$D/python-registry.json"
python3 sdk/typescript/scripts/conformance.py conformance-device -p registry --strict --seed 7 --json "$D/node-registry.json"
python3 -m bhms conformance agent-bridge -p agent --strict --seed 7 --json "$D/python-agent.json"
python3 "$V/run_ts_agent.py" "$D/node-agent.json"
```


## Measuring an unfamiliar splitter

The [splitter simulator](run_splitter_lab.py) exposes 32 optical stations.
Each station has a selector and two power meters. Three independent BHMS
servers share a Python process and listen on separate Unix sockets. The
controller connects to a Python or Node gateway over loopback WebSocket
with a read-only account. There are no registered programs. The model
gets a station name, a question and the standard tool definitions. It gets
no device IDs, property names, formula, port selection or numbered procedure.

> What percentage of the Pine splitter's input power reaches its selected output port? Use only the Pine splitter. Report the selected port and percentage.

The selector determines which of the output meter's two properties must
be sampled next. A reading of the other port would give a plausible wrong
answer. The simulator holds the source level and selected port constant
during a trial. Pine routed 72 mW of 180 mW to the right port. On Fir, the
left channel measured 132 mW of 220 mW. Using it would report 60% when the
selected right port received 88 mW, or 40%.

### Discovery across three-item pages

The first experiment used a scripted controller and the same natural
language filter on both agent bridges and gateways. The name plus
`splitter` matches every device under the any-word rule. The three
requested devices occur at positions 32, 64 and 96 in ID order. Each
combination of three seeds, two gateways and two bridges walked 32 pages
of three devices in each condition.

| Condition | Core lists in ID order | Agent searches with all three devices on page one |
| --- | ---: | ---: |
| [Before the change](splitter-before.json) | 3/6 | 6/12 |
| [Current code with only core listing](splitter-list.json) | 6/6 | 0/12 |
| [Current code with ranked discovery](splitter-ranked.json) | 6/6 | 12/12 |

The earlier Node gateway sorted the underlying list by score, violating
BHMS-LIF-062 for text filters. The Python gateway preserved ID order and the
bridges ranked only within each page. The [optional device search](../../../spec/bhms/04-devices.md#421-optional-ranked-device-search)
ranks the visible catalog first. Core lists retain ID order. The bridges
choose the method at discovery. A new matched device or changed description
invalidates a ranked continuation. A client must start over in that case.

The first compatibility control revealed another problem. An upstream
search advertisement could survive even with gateway search disabled. The
gateway now omits forwarded host-local searches. Each reference implementation
also includes the serving epoch so clients can recognize advertisements
copied by older gateways. The list-only control suppresses advertisement
at the gateway on every discovery. It uses current server binaries.
The [Python](../../../sdk/python/tests/test_catalog_search.py) and
[Node](../../../sdk/typescript/test/catalog_search.test.ts) tests check
read visibility, request filters, method and account boundaries, catalog
changes and the old-peer path. The reference code scans metadata on every
page and keeps the matching summaries in memory. This trades server work
for fewer lookups to find a named device in a large catalog.

### An answer can be wrong even when discovery works

In [six initial runs](splitter-model-before.json) and [six runs with
ranked discovery alone](splitter-model-ranked.json), Qwen3 4B Instruct
collected neither power measurement. A Python trial reported that Fir had
selected left without a selector reading. The simulator was on right.
In the [first prompt pilot](splitter-pilot.json) the model collected the
three needed measurements for Pine and Chestnut, but read Fir's left
output without checking the selector. That produced the incorrect 60%.

The [local adapter](../../../sdk/python/src/bhms/bridges/ollama_tools.py)
now supports an application callback, `review_answer(steps, proposal)`,
when the model tries to finish. Here the host asks for a port name and
a percentage to make the proposed value unambiguous. The model has to
choose the instruments, use the selector, measure power and compute the
percentage. The reviewer knows the instrument roles and the physics.
It receives the requested station, the public tool history and the proposed
text. It never consults the simulator. It checks the station tag and role,
measurement sequence, valid quality, age of at most one second at the time
of each read and power units. It accepts only the observed port and a
percentage within 0.005 percentage points of its independent calculation.
The application renders the accepted values. No proposed answer goes
directly to the user.

Corrections can name a missing measurement and its ordering constraint.
They do not supply unseen readings, instrument IDs or the answer. There
are at most six retries. The optional `MEASUREMENT_PROMPT` adds general
instructions about channels, readings, units and calculations. The three
initial fixtures were Pine, Fir and Chestnut. The remaining four stations
were Cypress, Juniper, Linden and Yew. Each station ran once per gateway
through the Python tool host and the same pinned local model.

| Reviewed condition | Verified answers | Corrections | Model requests |
| --- | ---: | ---: | ---: |
| [Default prompt, ranked search](splitter-checked.json) | 5/6 | 21 | 66 |
| [Measurement prompt, ranked search](splitter-measure.json) | 6/6 | 20 | 70 |
| [Measurement prompt, list only](splitter-legacy.json) | 6/6 | 19 | 73 |
| [Four additional stations, ranked search](splitter-held.json) | 8/8 | 26 | 94 |
| [Invalid input power, ranked search](splitter-invalid.json) | 0/4 | 7 | 37 |

The incomplete run exhausted its corrections without reading the input
meter. Every verified run on the measurement prompt with ranked search
needed three or four corrections. All four injected invalid readings
ended in `abort`. The model proposed zero percent on each final attempt,
and the reviewer refused to release a number. No trial read a different
station. The simulator trace verifies which properties actually ran.

The first-page discovery improvement was consistent. With review, both
discovery paths achieved 6/6 on the original stations. Three fewer model
requests in one small comparison do not establish a speed or success-rate
advantage. The experiments use one model and one family of static,
simulated devices. The measurements do not establish simultaneous sampling,
calibration accuracy, long-term reliability or generalization to unrelated
equipment. Answer review cannot protect a device from a command already
sent. This experiment used only read authority.

### Regression results with ranked device discovery

The [strict conformance summaries](splitter-profiles.json) record both
implementations. Each passed 100 checks across core, leases, events,
programs and registry, with eight inapplicable. The agent profile passed
12 checks and still requires the BHMS-AGT-033 inspection. The reports
lack implementation commits. These runs are separate from the earlier
296-row ledger.

The Python SDK passed 2,343 tests and skipped four, with eight deprecation
warnings from Typer and Click. The separate MCP 2 run passed all 11 tests.
Three paid-provider tests remained disabled. Node 24 passed 573. Node 20
passed 547 and skipped 26. The [answer reviewer tests](test_splitter_lab.py)
and previous optical lab tests passed all 29 checks. The offline audit now
checks 105 results and invariants. The two scripted splitter matrices and
the two earlier ranked program matrices each matched a repeat byte for byte.

### Reproducing the splitter trials

Use the same environment as the registry trials. The first two checks use
the simulators without a model. The other commands require a trusted
local Ollama service with the pinned model already installed. The script
records proposed text, including guesses, only for this disposable lab.
The older broken gateway and prompt pilot are preserved as historical records.

```bash
V=docs/validation/2026-12-12-bhms
D=$(mktemp -d)
export PYTHONPATH="$PWD/sdk/python/src:$PWD"
npm --prefix sdk/typescript run build
python3 "$V/run_splitter_lab.py" "$D/list.json" --list-only
python3 "$V/run_splitter_lab.py" "$D/ranked.json"
python3 "$V/run_splitter_lab.py" "$D/raw.json" --model
python3 "$V/run_splitter_lab.py" "$D/checked.json" --model --checked
python3 "$V/run_splitter_lab.py" "$D/measure.json" --model --checked --measurement
python3 "$V/run_splitter_lab.py" "$D/legacy.json" --model --checked --measurement --list-only
python3 "$V/run_splitter_lab.py" "$D/held.json" --model --checked --measurement --seeds 1 3 5 11
python3 "$V/run_splitter_lab.py" "$D/invalid.json" --model --checked --measurement --invalid --seeds 7 42
python3 -m pytest -q "$V/test_splitter_lab.py" "$V/test_recorded_evidence.py"
```


## Measuring through a change of instrument state

**Finding.** A room of devices can give a model the wrong answer even when
every instrument tells the truth. In the optical lab, a 40% splitter received
180 mW and its right output measured 72 mW. During acquisition the source
dropped to 90 mW and the output fell to 36 mW. The ratio stayed at 40%.

| Acquisition order | Readings the host combined | Apparent transmission |
| --- | --- | ---: |
| Input then output, steady | 180 mW and 72 mW | 40% |
| Input then output, power drops between them | 180 mW and 36 mW | 20% |
| Output then input, power drops between them | 72 mW and 90 mW | 80% |

The [experiment](run_changing_lab.py) used the 32-station, 96-device
lab above, three Python instrument servers on Unix sockets, a Python or
Node gateway, a read-only principal on loopback WebSocket and a page size
of three. The target was Pine, seed 7. The simulator recorded actual
getter calls and state transitions. Every trial left the other stations
untouched. All 72 cases are saved, including the false acceptances.

### Two checks for different failure modes

* **At commissioning**, determine whether the equipment provides an
  authoritative revision covering every change relevant to the measurement.
  An immediate reversal also needs a new revision. Record the approved
  instrument IDs and description digests. Repeat qualification after a
  change. Device-specific review is still necessary.
* **At measurement**, the [Python](../../../sdk/python/src/bhms/client/consistent.py)
  and [TypeScript](../../../sdk/typescript/src/consistent.ts) clients pin
  the descriptions, read the revision, acquire the requested properties
  in order, then read the revision again. Each call uses its own challenge.
  Require the same revision and epoch, and an increasing sequence for the
  revision property. Check quality, evidence, schema, unit, descriptions
  and all ages together. Include local round trips, later acquisitions and
  final description checks. Recheck the ages before delayed use.

The SDK helpers use the existing BHMS v0.3 or later methods. They make
one attempt and refuse transactional or lease-requiring reads during
preflight. Use read-only authority as well. The
[agent guide](../../bhms/guides/connecting-agents.md#combine-measurements-from-several-instruments)
shows the Python API. The [Node client](capture_splitter.mjs) uses the same
sequence. No wire schema, scope or core agent tool changed in this study.

### What the scripted controls established

| Record | Trials | Observed outcome |
| --- | ---: | --- |
| [Static reviewer](changing-plain.json) | 8 | Two correct results, two obsolete port selections and four wrong 20% results accepted. All challenged readings were 2–3 ms old at response. |
| [Qualified revision contract](changing-checked.json) | 24 | Four stable groups returned. All 12 changes, four invalid inputs and four expired groups rejected. |
| [Missing or inadequate revision](changing-limits.json) | 12 | Four missing properties refused before any getter ran. Eight inadequate labels admitted a 20% calculation. |

The first control used the Python bridge on both gateways. The next two
crossed both clients with both gateways. The expiry control waited 300 ms
before use with a 250 ms budget. All 44 scripted cases reproduced the same
results and traces on a second run after excluding ages.

In one negative control the label reflected only the selected port.
In the other it encoded the port and power, but returned to its previous
value when power recovered. Both produced equal labels and increasing
acquisition sequences. A generic client cannot infer the physical coverage
of a signal from its name, data type or digest.

### Checking the model's proposed answer

The [18 local Qwen trials](changing-model.json) used the pinned model
from the previous study, `MEASUREMENT_PROMPT` and the same natural-language
question. A Python application ran the agent against each gateway. The
model searched the catalog and chose a channel. Its last three reads were
the selector, selected output and input. The host checked its proposed
answer against that history and then independently measured the requested
channel during a new interval. The asynchronous `review_answer` callback
released only its own report. The simulator scheduled changes externally.

| Schedule across both gateways | Trials | Decision |
| --- | ---: | --- |
| Stable, or power settled before the independent check with the same ratio | 4 | Reported 40% from the new readings, including 36 mW of 90 mW in two runs. |
| State changed during the independent check, including recovery after a previous drop | 8 | Withheld the ratio on revision mismatch. |
| Previously selected port was obsolete | 2 | Withheld the ratio on selector disagreement. |
| Power changed after the model read output, with or without a later reversal | 4 | The model proposed 80%. The preliminary arithmetic check accepted it. The new readings contradicted it and the host withheld the ratio. |

The 18 runs used 179 model requests. Seventeen needed three corrections
and one needed two. The observations establish results for one model
and one station design. The application knew the measurement contract
and checked the arithmetic. The model did not invent that procedure.

### Qualifying the signal before inference

In the [ten commissioning trials](changing-commissioned.json), the
fixture operator controlled the virtual equipment independently of the
read-only agent. A Python host took five groups at baseline, half input,
original input, changed port and original port. Each group included both
output meters. It checked the observed perturbations, revision uniqueness,
producer continuity and acquisition ordering. It compared the resulting
approved IDs and digests with the current catalog before invoking Qwen.

Both good stations produced five distinct revisions, ran the model and
reported 40%. The remaining eight cases made zero model requests. Two
stations lacked a revision, four missed changes or reused a label, and two
replacements kept the IDs but changed a selector description.

These checks cover only the exercised changes. They cannot detect every
unobserved physical disturbance, an identical replacement or a silent
driver fault. Sequential reads do not establish simultaneous sampling.
Where that matters, arrange synchronized instrument capture. Enforce any
condition needed at actuation at the equipment itself.

### Regression and reproduction

Python passed 2,361 tests with eight warnings. Three paid-provider tests
and one MCP 2 test were skipped. The separate MCP 2 environment passed
all 11 bridge tests. Node 24 passed 589 tests. Node 20 passed 563 and
skipped 26. All six strict runs matched the previous
[profile summaries](splitter-profiles.json) on check status, requirement
counts, selected configuration fields and missing evidence. Inspection
and build provenance gaps remain open.

Run from the repository root with the environment used for the splitter
trials. The last two modes need the pinned local Ollama model. The
[offline evidence tests](test_recorded_evidence.py) replay the changes
against the instrument logs without a model or hardware.

```bash
V=docs/validation/2026-12-12-bhms
D=$(mktemp -d)
export PYTHONPATH="$PWD/sdk/python/src:$PWD"
npm --prefix sdk/typescript run build
for mode in plain checked limits model commissioned
do
  python3 "$V/run_changing_lab.py" "$D/changing-$mode.json" --mode "$mode"
done
python3 -m pytest -q "$V/test_recorded_evidence.py" "$V/test_splitter_lab.py"
```


## Stopping a device while another controller waits

A controller waiting for a lease could receive control after a stop.
The issue surfaced in the [simulated camera stress test](../../../examples/bhms/qubo_guardian/test_qubo_guardian.py)
with three video consumers, an active camera patrol and a second principal
waiting on camera motion. The original test expected that request to succeed
as soon as the stop revoked the first lease. Python had already started
returning `FENCED` for interrupted acquisitions, and the test failed.

The [TypeScript probes](../../../sdk/typescript/test/lease_waiter_stop.test.ts)
then found the opposite behavior. Before the change both the server and
gateway granted an old request after a stop. The failure occurred with a
blocked waiter and with a waiter woken by a release in the same event loop
turn. The device server also granted a queued request after withdrawal of
that principal's lease permission. All five probes reproduced the problem.

The [server](../../../sdk/typescript/src/server/leases.ts) and
[gateway](../../../sdk/typescript/src/gateway/leases.ts) now retain each
[request](../../../sdk/typescript/src/lease-waiter.ts) until acquisition
resumes. A stop interrupts every waiting request overlapping the target
resources, including aliases and requests spanning several devices. Unrelated
waiters can still proceed. The gateway also discards late grants after
request cancellation and rolls back upstream leases. A stop leaves other
authorized users able to submit a fresh request.

The camera test now checks that the second request actually reached the
queue, the stop completed within the original 500 ms limit, the queue emptied,
the old lease could not renew, and only a new request obtained a higher
fence. This is a local simulator timing check. It makes no claim about the
latency or reliability of a physical emergency stop.

[Five repeats](lease-waiters.json) on each of Node 20.20.1 and 24.22.1
passed all 12 tests each time. They include two strict clients using
different principals with the simulated axis, directly and through a
gateway. After this change the full Node 24 run passed 601 tests. Node 20
passed 575 and skipped 26. The Node strict core, registry and agent runs
retained the check outcomes above. All 134 selected Guardian tests passed
with the GPU-specific case deselected. Both synthetic pickup recovery
records matched the prior runs byte for byte.

To repeat, use the same offline environments as the camera trials above.

```bash
Q=examples/bhms/qubo_guardian
CUDA_VISIBLE_DEVICES="" HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=1 \
  "$Q/.venv/bin/python" -m pytest -q "$Q"/test_*.py -k 'not real_gpu_inference'
npm --prefix sdk/typescript run build
node --test sdk/typescript/dist/test/lease_waiter_stop.test.js
```

### Rechecking the pickup rule with offline model selection

The [CPU run](pickup-recovery-planned-interval-cpu.json) used the same
agent interruption and rule suspension with learned perception. The agent
selected Grounding DINO Tiny and SAM 2.1 Hiera Tiny from two pinned local
options. The plan, active models and trigger agreed. There were no downloads
or external model calls. The simulator supplied the two labeled door
references. The SAM image loader again warned about the checkpoint's
`sam2_video` configuration. It produced masks on this setup.

The full profile measured 5,894.1 ms for detection and mask comparison
during setup. The reduced profile measured 1,228.8 ms and was selected.
One simulated closed-door lift reached the local outbox in 3,686 ms,
with a 1,526.2 ms old trigger frame. Open-door and manual tests produced
zero alerts. The replacement agent recovered the original alert and
reported the evicted image as unavailable. It recorded the gap and rule
suspension without submitting another alert. The watcher dropped 111
queued frames. This trial cannot establish coverage of short gestures
or accuracy in a real room.

Use the existing reviewed model directory and the CPU environment in the
reproduction section. This command keeps the network download budget at zero.

```bash
V=docs/validation/2026-12-12-bhms
Q=examples/bhms/qubo_guardian
D=$(mktemp -d)
export PYTHONPATH="$PWD/sdk/python/src:$PWD"
CUDA_VISIBLE_DEVICES="" HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 OMP_WAIT_POLICY=PASSIVE \
  OMP_NUM_THREADS=6 MKL_NUM_THREADS=6 KMP_BLOCKTIME=0 OPENCV_FOR_THREADS_NUM=1 \
  OPENBLAS_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false "$Q/.venv/bin/python" \
  "$V/run_pickup_recovery.py" --models "$HOME/.cache/bhms/guardian-sim/models" \
  --plan --interrupt-rule --report "$D/pickup-recovery-planned-interval-cpu.json"
```

## Brief pickups during slow inference

A pickup can fit entirely between two detector calls. More seriously, the
[original watcher](brief-control-gpu.json) skipped both images in which the
door opened at the start of a lift. Its first observation after the lift
began was image 2, with the door closed again and the bag already held.
It combined that observation with image 5 and sent an incorrect alert.

The [experiment](run_brief_pickups.py) ran the authenticated Qubo simulator
on loopback. The agent discovered the watcher, compiled the bag instruction
with the deterministic parser and loaded pinned Grounding DINO Tiny and SAM
2.1 Hiera Tiny from local storage. It first rejected an uncalibrated view.
The simulated operator supplied an open and a closed label. For each trial
the agent installed a fresh rule and waited for two confirmations of the
bag resting on the sofa. The stimulus then lasted a fixed number of camera
frames, independent of inference speed. The watcher received ordinary
JPEGs and stream metadata. Only the harness used the simulated scene state.

The five positive cases held the bag near a person for 2, 3, 5, 8 and 20
frames. Controls showed a one-frame lift, no person, an open door and the
two-frame opening during a 20-frame lift. Each event had to match its
agent trigger and local notification. The trace numbers the first lifted
image 0. Negative indices are before the lift. The harness uses the decoder's
frame count because rendering an initial still also advances the scene's
internal counter. These are image counts at a target frame rate, with no
guarantee of uniform camera intervals.

### What changed in the watcher

The [watcher](../../../examples/bhms/qubo_guardian/gpu_vision_engine.py)
keeps pulling camera images during learned pickup inference. It checks the
calibrated door region on arrival. A departure from the closed view clears
the sequence and invalidates late detector and mask results. The
[bounded queue](../../../examples/bhms/qubo_guardian/pickup_sampling.py)
retains up to two changed images and the newest frame. A return to rest
between changes breaks the lift. Older queued images are excluded from
other rules such as night vision. A quiet thumbnail and an unchanged
object region allow repeated resting checks to be skipped for up to
2.5 seconds. Neither test counts as a detection or extends evidence life.

The rule still requires two detections of the lift, localization of the
door, agreement with the operator's closed reference, a nearby person
and a matching mask comparison. A result that reaches the three-second
frame deadline is discarded. The [focused tests](../../../examples/bhms/qubo_guardian/test_pickup_sampling.py)
also cover an interrupted feed, reordered images, camera movement, privacy,
an unrecognizable door, separated flashes and disabling the rule during
inference.

### GPU observations at 15 fps

| Watcher and timing | Lift durations detected in frames | False alerts out of 4 | Camera queue losses | Expired evaluations |
| --- | --- | ---: | ---: | ---: |
| [Original](brief-control-gpu.json) | 5, 20 | 1 | 214 | 1 |
| [Bounded queue](brief-gpu.json) | 2, 3, 5, 8, 20 | 0 | 0 | 0 |
| [Start during a detector call](brief-refresh-gpu.json) | 3, 5, 8 | 0 | 0 | 2 |
| [Repeat with stage timings](brief-refresh-repeat-gpu.json) | 2, 5, 8, 20 | 0 | 0 | 1 |
| [Respect host GPU settings, start during a call](brief-refresh-final-gpu.json) | 2, 3, 5, 8, 20 | 0 | 0 | 0 |
| [Respect host GPU settings, ordinary start](brief-final-gpu.json) | 2, 3, 5, 8, 20 | 0 | 0 | 0 |

The original eight-frame evaluation expired. In the instrumented repeat,
the missed three-frame case spent 208.3 ms waiting, 181.8 ms detecting
objects and 4,097 ms comparing masks. The other four mask comparisons took
140.3–191 ms. This prompted a [controlled test](run_mask_workers.py)
of identical image pairs, serially, on one NVIDIA GeForce RTX 3080.
Both processes used PyTorch 2.10.0+cu128. Each started the model on the
setup thread and reused it on two additional threads.

| cuDNN policy | First and second comparisons on worker 1 | First and second on worker 2 |
| --- | ---: | ---: |
| [Forced benchmarking](mask-workers-benchmark.json) | 2,837.3 and 135.4 ms | 3,022.5 and 143.1 ms |
| [Benchmarking off](mask-workers-default.json) | 148.1 and 149.1 ms | 138.1 and 150.6 ms |

All twelve comparisons, including the setup thread, returned the same mask
areas, color difference and minimum predicted mask IoU of 0.944. The
detector now leaves the application-wide cuDNN setting alone. It was off
in the final test. The final busy-detector mask calls took 127.9–170.8 ms.
There were 490 received images during the case measurement windows, 96
discarded from the inference queue and 323 skipped stationary checks.
Zero camera queue losses does not imply a detector result for each frame.

### Outage and agent recovery

In the [full GPU scenario](pickup-sampling-outage-gpu.json), 13 negative
scenes produced no alerts. The viewer's Node gateway lost its link before
the pickup. The watcher and local outbox continued running. The existing
subscriber received the single event 511.2 ms after link restoration.
A new subscription from the saved cursor replayed the same event. The
trigger frame was 398.4 ms old. Neither references nor evaluations expired.

In a [separate recovery trial](pickup-sampling-interval-gpu.json), an agent
with limited BHMS scopes planned the pinned pipeline, activated existing
files with a zero download budget and verified the image. The receipt
arrived 687.8 ms after the scene changed. The process died before saving
the acknowledgment. After credential rotation and image eviction, its
replacement recovered the operation and alert, recorded the image as
unavailable and reported the interval when the rule was disabled. The
local outbox held one alert. No external notification or model API ran.

### CPU timing and incomplete trials

At 6 fps and six OpenMP and MKL threads, the [original](brief-control-partial-cpu.json)
and [revised](brief-partial-cpu.json) runs each finished the first seven cases.
Both timed out waiting for a confirmed resting view for the eighth case.
The original detected 0 of 4 completed lifts. The revision detected 2 of 4
(five and eight frames) with zero false alerts on three controls. It
retained both observations for the two- and three-frame lifts, but each
second image expired. The open-door test also had two expired evaluations.
There is no CPU result for the brief door opening or the 20-frame positive
case in those partial records. An earlier four-thread attempt stopped at
the CPU setup budget before any trials.

The reduced CPU probe measured 1,669 ms for detection and 479.8 ms for
both masks. Its 2,148.8 ms pickup time passed setup. Two detections and a
pair of masks would take roughly 3,817.8 ms at that rate. The automatic
profile now reports `twoFrameEstimateMs` and `twoFrameOverBudget` to
the agent and operator. This warning compares estimated work with the
2,700 ms setup budget. It excludes existing backlog and does not predict
the duration needed for reliable detection.

In a [complete CPU repeat](brief-final-cpu.json) at the same six-thread
settings, the reduced profile estimated 2,536 ms for two images. The
watcher detected all five lifts, sent no alerts for the four controls and
reported zero expirations. The five confirming frames were 1,488.8–2,073.5 ms
old. It discarded 284 of 355 received images before evaluation. Compute
load varied between runs, so these timings do not isolate the effect of the
queue on CPU performance.

In the [busy CPU run](brief-refresh-final-cpu.json) each lift began during
a resting-scene detection. The reduced profile passed setup with a
1,572.6 ms single evaluation, while `twoFrameOverBudget` was true at
2,756.9 ms. It detected only the 20-frame pickup. All four controls
stayed silent. In each shorter positive trial the watcher retained two
lifted images, but the second expired. In the two-frame case it had already
spent 1,897.2 ms waiting before another 1,103.2 ms of detection. No mask
comparison was attempted for that expired frame. All four expirations were
visible in readiness despite zero camera queue losses.

**Deployment implication.** Test the shortest required gesture during
active work on the intended host. A passing setup probe and a fresh
stream are insufficient for a continuous coverage claim. Where these
misses matter, use a host that meets the measured load, reduce contention
and repeat the checks before enabling unattended notifications.

### Reproducing the camera checks

Use the Guardian Python environment with the reviewed local model files and
the built TypeScript SDK from the [reproduction section](#reproduce-from-the-repository-root).
The mask worker test and the two CUDA runs require a local GPU. The CPU
test uses automatic profile selection. Save reports to a fresh directory.
The original and intermediate traces are historical controls. The commands
exercise the current watcher. The harness records misses as well as hits,
so check the rows even when the process exits successfully.

```bash
V=docs/validation/2026-12-12-bhms
Q=examples/bhms/qubo_guardian
D=$(mktemp -d)
M="$HOME/.cache/bhms/guardian-sim/models"
export PYTHONPATH="$PWD/sdk/python/src:$PWD"
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false
export OMP_WAIT_POLICY=PASSIVE KMP_BLOCKTIME=0 OPENCV_FOR_THREADS_NUM=1 OPENBLAS_NUM_THREADS=1
export OMP_NUM_THREADS=4 MKL_NUM_THREADS=4
"$Q/.venv/bin/python" -m pytest -q "$Q/test_pickup_sampling.py"
"$Q/.venv/bin/python" "$V/run_mask_workers.py" --models "$M" --benchmark --report "$D/benchmark.json"
"$Q/.venv/bin/python" "$V/run_mask_workers.py" --models "$M" --report "$D/default.json"
"$Q/.venv/bin/python" "$V/run_brief_pickups.py" --models "$M" --fps 15 --report "$D/ordinary.json"
"$Q/.venv/bin/python" "$V/run_brief_pickups.py" --models "$M" --fps 15 --during-refresh --report "$D/busy.json"
export OMP_NUM_THREADS=6 MKL_NUM_THREADS=6
"$Q/.venv/bin/python" "$V/run_vision_event.py" --models "$M" --outage --report "$D/outage.json"
"$Q/.venv/bin/python" "$V/run_pickup_recovery.py" --models "$M" --plan --interrupt-rule --report "$D/restart.json"
CUDA_VISIBLE_DEVICES="" "$Q/.venv/bin/python" "$V/run_brief_pickups.py" --models "$M" --fps 6 --report "$D/cpu.json"
CUDA_VISIBLE_DEVICES="" "$Q/.venv/bin/python" "$V/run_brief_pickups.py" --models "$M" --fps 6 --during-refresh --report "$D/cpu-busy.json"
```

Each timing is one observation on a shared host. The simulator uses fixed
geometry, one rule and two operator-labeled door views. Motion, lighting,
occlusion, multiple objects or rules, losses before decoding and deployment
on other hardware can change the results. Transformers emitted its existing
`sam2_video` / `sam2` compatibility warning. These checks establish behavior
for the pinned local inputs only. No live camera was accessed.

## Relaying measurements through a board reset

A recent sample can be wrong for the board that is online now. In the
[first run](compact-resets-before.json), six of twelve stations sent an
obsolete setting to a second device. Every command reported completion.
For example, a source returned 251 counts after restarting at zero. Its
gateway answered from memory, so no READ frame went to that board.

The [controller](run_compact_resets.py) starts 24 native C `sim_bench`
processes on isolated local sockets. A scoped principal can read and run
`set_level`. The scripted controller uses the Python agent tools to find
the 12 pairs, initialize each source, read it, copy the reported level and
read back both devices. The harness schedules resets between the first
read and the decision. It counts outgoing Compact READ frames and checks
each simulator's SET log independently. Each pair gets one source write
and one destination write. The value is reported by the simulator. No
physical sensor or model judgment enters this test.

Four stable sources are controls. Four increment a persistent boot counter.
The final four reuse the boot number. We ran the latter with a visible
disconnect and again with the connection held open. Each group uses all
four read forms once, covering the agent default, a 30-second age limit,
a two-property batch with that limit, and an explicit fresh read.

| State of the implementation | Reset on last four boards | Wrong relays per 12 pairs | Agent calls | Writes |
| --- | --- | ---: | ---: | ---: |
| [Original](compact-resets-before.json) | Visible | 6 | 73 | 24 |
| [After handling visible resets](compact-silent-before.json) | Silent | 3 | 73 | 24 |
| Final [Python](compact-resets.json) and [nested TypeScript](compact-resets-node.json) | Visible | 0 | 73 | 24 |
| Final [Python](compact-silent.json) and [nested TypeScript](compact-silent-node.json) | Silent | 0 | 77 | 24 |

We repeated each final route and reset condition five times. The 20 runs
gave 240 correct relays and exactly 480 writes. The five JSON reports
matched byte for byte within each condition. One report per condition is
linked above. The four extra calls in a silent run are deliberate reads
after a refusal and a new session. The counts exclude harness setup and
event history requests.

### What the controller can rely on

- The [Compact bridge](../../../sdk/python/src/bhms/gateway/compact_bridge.py)
  invalidates cached readings, pending deliveries and in-flight reads
  when continuity is lost. The suffix in `compact:1:3` distinguishes a
  later incarnation from `compact:1` even if the boot and sequence numbers
  both repeat. Compare the whole string. An epoch change alone cannot prove
  an earlier action stopped.
- The [Python tests](../../../sdk/python/tests/test_compact_observation_resets.py)
  and [TypeScript tests](../../../sdk/typescript/test/gateway_freshness.test.ts)
  cover late acquisition results and commands waiting for other readings.
  An instrument change during that wait blocks dispatch. Check
  `mayHaveActed` before requesting another transaction. A consuming
  acquisition can fail to deliver its reply after using the sample.
- The [outer gateway](serve_compact_gateway.mjs) connects by authenticated
  loopback WebSocket and serves a private stdio client. Its upstream
  principal has the gateway flag for forwarded operation keys. A first
  attempt as an ordinary client correctly failed the reserved-key check.
  A read racing the forwarded epoch event was also refused. On visible
  resets the nested experiment waits for that event at the outer gateway.

In the silent trial even the fresh read once reused the previous
`(epoch, sequence)` for a different value. The bridge now reacquires
age-limited passive properties and passive command prerequisites on boards
without a persistent counter. Reuse or regression of a property's VALUE
sequence prompts a new HELLO. The controller discards a refused or
incomplete batch, confirms the epoch event with no history gap, then
requests the passive values again. It sends no target command until that
succeeds. The stable persistent controls still used their warm level sample
for both the default and age-limited reads.

**Limits.** A board can reboot silently and advance past the last seen
sequence before the next read. That history is indistinguishable at this
interface. Delayed or duplicate frames can also prompt a conservative
session check. A raw unbounded retained read and a cached transaction
can still describe the previous boot until evidence of a change arrives.
The bridge never consumes another transaction merely to check continuity.
Prefer persistent boot counters. Budget for the additional wire reads on
volatile boards. Neither the digest nor the sequence authenticates a board.
The authenticated portion of this experiment ends at the gateway.

### Reproducing the board reset checks

From the repository root use a Python environment with the SDK and test
dependencies, CMake, a C compiler, and Node 24 with the TypeScript SDK
dependencies installed. The `--legacy` flag exercises untagged v2 framing for comparison with the original untagged results. The `--node` flag adds the outer gateway. The
`--silent` flag keeps the four volatile connections open through reboot.
The harness saves the report before exiting with an error on an incorrect
relay. The two historical failure reports require the earlier implementation.

```bash
V=docs/validation/2026-12-12-bhms
D=$(mktemp -d)
export PYTHONPATH="$PWD/sdk/python/src:$PWD/simlab/src:$PWD"
export BHMS_STATE_DIR="$D/state"
cmake -S sdk/c -B "$D/c" -DCMAKE_BUILD_TYPE=Debug -DBHMS_BUILD_TESTS=OFF
cmake --build "$D/c" --target sim_bench sim_device -j 4
export BHMS_SIM_BENCH="$D/c/sim_bench" BHMS_SIM_DEVICE="$D/c/sim_device"
npm --prefix sdk/typescript run build
for variant in resets silent; do
  for route in "" -node; do
    flags=()
    if [[ "$variant" == silent ]]; then flags+=(--silent); fi
    if [[ "$route" == -node ]]; then flags+=(--node); fi
    name="compact-$variant$route.json"
    python3 "$V/run_compact_resets.py" --binary "$BHMS_SIM_BENCH" --legacy "${flags[@]}" --report "$D/$name"
    cmp "$V/$name" "$D/$name"
  done
done
python3 -m bhms conformance compact-gateway -p compact --strict --seed 7 --json "$D/compact.json"
python3 -m pytest -q sdk/python/tests/test_compact_observation_resets.py "$V/test_recorded_evidence.py"
```

The [strict profile summary](compact-profiles.json) preserves results for
Compact, the agent bridge, both gateway implementations over WebSocket
and HTTP, and the TypeScript conformance device over stdio. Counts overlap
between fixtures. The strengthened
[Compact check](../../../sdk/python/src/bhms/conformance/checks/compact.py)
compares the post-reset observation with a new wire VALUE after both kinds
of visible restart. All 16 Compact checks passed, covering 22 requirements.
Five still require [inspection](inspections.md), including four MUST rows.
The runner lacked commit provenance and did not classify the external Node
device. These are local regression results. No conformance claim is issued.

The final SDK rerun passed 2,377 Python tests with five skips and eight
Typer deprecation warnings. Node 24 passed 603 tests. Node 20 passed 577
with 26 skips. Two Python skips were exercised separately. All 11 MCP 2
tests passed. Fresh ATmega328P and ATmega2560 builds each passed seven
firmware tests and one gateway integration test in simavr. In the
[two-board experiment](avr-lab.json) the controller read 682 and 341,
signaled the higher reading first, then restarted the gateway. Reusing the
two operation keys returned the original IDs. Each simulated pin switched
once. The three live provider tests stayed disabled.

## Commands in transit during a reboot

An operation key can prevent a duplicate write while still allowing the
first copy of a command to arrive at the wrong boot. An old request might
be in a serial adapter when a board loses power.

The [experiment](run_compact_inflight.py) uses six independent native C
`sim_bench` processes, each driven through the Python bridge and agent
tools. The harness holds one outgoing frame, restarts the board without
breaking the gateway connection, and schedules three other temperature
reads in the new boot. It withholds their replies from the bridge. The
next level sample is sequence 4, above the previous level sequence 1.
Finally it delivers the held frame. Separate trials delay a read or a
single `set_level` command. The stable controls have no power cut.

| Trial | [Original](compact-inflight-before.json) | [Tagged v3](compact-inflight.json) |
| --- | --- | --- |
| Stable control | Read accepted, one write of 317 | Same |
| Persistent counter advanced | Both refused, zero writes | Same |
| Volatile counter repeated | Read accepted under the old observation epoch, one unintended write of 317 | Both refused, zero writes |

The tagged trials returned `STALE` and a changed observation epoch after
recovery. Each new boot still reported zero. For the single command in
flight, the SESSION_MISMATCH answered its first and only transmission.
The bridge could therefore report `mayHaveActed: false`. That conclusion
does not generalize to a lost result or an earlier transmission whose
outcome is still uncertain. The harness checks the physical-effect log of
the simulator as well as the public readback. Six repeats matched the
tagged record. The newer bridge talking to the older v3 binary reproduced
the original result when fallback was allowed.

### Reconnection and command identity

The [reconnect tests](../../../sdk/python/tests/test_compact_session_tag.py)
exposed two further errors.

1. A completed write lost its reply. The bridge retried on the old, closed
   connection and reported an unknown outcome. With the same persistent
   boot confirmed, it now queries the recorded handle through the new
   connection and obtains the original result. The board logs one write.
2. A delayed RESULT for handle 1 arrived before the reconnect HELLO. The
   new operation also held handle 1 in a later session. Its outgoing
   command had been dropped. The bridge reported completion while the
   simulator logged zero writes for that setting. The bridge now ignores
   buffered operation replies until it admits the session. STOP remains
   available during negotiation. In this trial the same persistent boot
   and board handle history allowed the pending operation to finish once.

Changing a tag leaves operation history and fences intact. A new tag alone
never establishes that pending work was purged. A volatile board's HELLO
still identifies a possible reset. Inspect unresolved outcomes before
requesting more work.

### Tagged lab results and board footprint

The [24-device controller](run_compact_resets.py) now requires a tagged
connection by default. Three repeats of each of the following four
conditions produced 144 correct relays, exactly 288 writes and 288 tagged
INVOKE frames. Each condition had byte-identical reports across repeats.
The four v2 control runs reproduced the earlier untagged reports.

| Power cycle | Direct Python | Through TypeScript | Behavior |
| --- | --- | --- | --- |
| Visible | [Report](compact-tagged-resets.json) | [Report](compact-tagged-resets-node.json) | 73 calls, no wrong settings |
| Silent | [Report](compact-tagged-silent.json) | [Report](compact-tagged-silent-node.json) | 77 calls including four deliberate passive reads after recovery |

The tagged board refused each obsolete READ before calling its getter.
After a silent restart the first usable level had sequence 1, compared
with 2 after the earlier sequence-regression check. A separate discovery
trial commissioned 12 simulated serial boards and ran three concurrent
four-stage chains in both modes. The [Uno and Mega pair](compact-tagged-avr.json)
also negotiated tags over simulated serial ports. Both tags changed after
restarting the gateway. The boot numbers, analog measurements, operation
IDs and single output transitions all survived the reconnect.

For the [LedAnalog measurements](compact-tagged-size.json) we used
`avr-gcc 7.3.0`, `-Os` and link-time optimization. Both builds used the
same sketch, Arduino core and [build script](../../../sdk/c/scripts/avr_build.sh).
The before and after flash images matched the respective simulator inputs.
Static RAM counts data and BSS. It excludes the runtime stack and heap.

| Target | Flash before | Flash after | Static RAM before | Static RAM after |
| --- | ---: | ---: | ---: | ---: |
| ATmega328P | 15,180 B | 15,186 B | 765 B | 769 B |
| ATmega2560 | 16,838 B | 16,786 B | 777 B | 781 B |

### Choosing a connection policy

The [wire specification](../../../spec/bhms/11-compact-binding.md#tagged-sessions)
defines a v3 opt-in using the upper 32 bits of the existing HM session.
The earlier text assigned buffer size and resource count to the final
HELLO bytes. The actual C, Python and TypeScript HM codecs carry node ID
and feature flags. The specification now describes those bytes, the HOLD
mask and fence, and the challenge echo in VALUE.

- For a configured Compact upstream, `prefer_v3 = true` requests the
  feature and permits legacy fallback. An explicit
  `require_session_tag = true` refuses admission without the tag.
  Existing configurations keep their previous defaults.
- Use `require_session_tag = true` in a local
  [discovery profile](commissioning.md#connect-a-local-compact-instrument)
  to require it on each connection. Changes to this policy invalidate
  remembered approval. Rebuild the board firmware and the C objects using
  its endpoint structure. The firmware needs no extra EEPROM writes.
- A tag is visible, finite and can repeat. It gives neither device
  authentication nor proof of uninterrupted execution. An operator-owned
  local link and a persistent boot counter are still valuable. Without a
  new exchange, a cached reading alone cannot reveal a reset. Boards
  that lack the extension still have the earlier silent-reboot limitation.
  No physical hardware was connected for these tests.

### Reproducing tagged sessions

Continue in the same shell as the [board reset checks](#reproducing-the-board-reset-checks).
Use the current C and TypeScript sources. The TypeScript suite explicitly
skips native interop when it cannot locate the simulator. Pointing it at
the new binary exercises the real frame parser, a negotiated session
above the JavaScript safe integer range, refusal of an earlier frame,
and a new challenged reading.

```bash
cmake -S sdk/c -B "$D/c" -DCMAKE_BUILD_TYPE=Debug -DBHMS_BUILD_TESTS=ON -DBHMS_SANITIZE=ON
cmake --build "$D/c" -j 4
ctest --test-dir "$D/c" --output-on-failure
export BHMS_SIM_UNIVERSAL="$D/c/sim_universal_mcu"
node --test sdk/typescript/dist/test/v04_full_parity.test.js
python3 "$V/run_compact_inflight.py" --binary "$BHMS_SIM_BENCH" --report "$D/inflight.json"
cmp "$V/compact-inflight.json" "$D/inflight.json"
for variant in resets silent; do
  for route in "" -node; do
    flags=()
    if [[ "$variant" == silent ]]; then flags+=(--silent); fi
    if [[ "$route" == -node ]]; then flags+=(--node); fi
    name="compact-tagged-$variant$route.json"
    python3 "$V/run_compact_resets.py" --binary "$BHMS_SIM_BENCH" "${flags[@]}" --report "$D/$name"
    cmp "$V/$name" "$D/$name"
  done
done
python3 -m pytest -q sdk/python/tests/test_compact_session_tag.py sdk/python/tests/test_discovery_compact.py "$V/test_recorded_evidence.py"
# With the AVR toolchain and simavr installed or BHMS_AVR_PREFIX set as above
sdk/c/scripts/avr_sim_test.sh "$D/avr-tagged"
python3 "$V/run_avr_lab.py" "$D/avr-tagged" --tagged > "$D/avr-tagged.json"
cmp "$V/compact-tagged-avr.json" "$D/avr-tagged.json"
```

### Regression results for the tagged implementation

Python passed 2,394 tests with five skips and eight Typer warnings.
Node 24 passed 604 tests. Node 20 passed 578 and skipped 26. Both
Node runs exercised the compiled C simulator. CTest passed all 10
targets in the sanitizer build. Each AVR target passed seven firmware
tests plus the opt-in gateway integration. The separate MCP 2 environment
passed all 11 bridge tests. Three live provider tests remained disabled.
The 14 Python connection
tests passed five consecutive runs. The 143 evidence tests include
checks on the before and after data.

The first full Python run exposed an outdated configuration page,
a cached requirement index and an omitted STOP requirement in the
chapter edit. We restored BHMS-CMP-051, regenerated the gateway page
and verified the packaged 296-row index. All four failing checks
passed in the final clean run. The strict Compact runner still passed
16 checks covering 22 requirements, with five inspection rows open.
The new optional check exercises the tagged endpoint when negotiated.
A passing Compact result alone cannot establish support for the extension.

## Lease loss across a moving rack

**A failed operation can still be moving.** The [controller](run_compact_holds.py)
discovered twelve native C simulators, took one session lease covering the
twelve axes and started twelve four-second moves. Each declared
`onLeaseLoss: "hold"`. In one pair of runs the controller released the
lease. In the other it renewed for 1,200 ms and the harness canceled the
background renewal task. The gateway and device clocks remained live.
The test used the ordinary agent tools and an authenticated loopback
WebSocket. The second path added a TypeScript stdio gateway over the
Python gateway. Both used the Python Compact transport.

| Fault injected on four links per run | Axis effect per run | Agent result | Correlated fault events |
| --- | --- | --- | --- |
| None | 4 held | 4 failed with `LEASE_EXPIRED` | 0 |
| Discard the board's HOLD_ACK | 4 held | 4 failed with `LEASE_EXPIRED` | 4 |
| Discard the gateway's HOLD | 4 completed | 4 failed with `LEASE_EXPIRED` | 4 |

Each of the four runs took 39 tool calls. In all 48 operations the
gateway transmitted one INVOKE and one HOLD bound to the same command.
There were no additional CANCEL frames. The agent queried the outcome
before and after the device had finished. Neither a late completion nor
a local cancellation changed the failed result. The short tool summaries
preserved `HOLD unconfirmed` and `LEASE_EXPIRED`. The test read
`device.fault` through the public event API separately from those tools.
It matched every missing acknowledgement to the correct device and
operation at the outer gateway.

| Loss of authority | Python gateway | TypeScript gateway in front |
| --- | --- | --- |
| Controller released the lease | [12 records](compact-holds.json) | [12 records](compact-holds-node.json) |
| Controller ceased renewal | [12 records](compact-holds-expiry.json) | [12 records](compact-holds-expiry-node.json) |

The harness counted board-side effects independently from agent replies.
In the saved records, `reported` means the board emitted a positive
acknowledgement before simulated link loss. Only the harness has access
to the discarded frames. The simulator stops a timed transition and
records the last progress value. No independent encoder verified a
physical position. A controller must check relevant fresh measurements
before continuing. A failed HOLD does not automatically stop a device
and the protocol cannot deliver a command across a lost link.

### Problems reproduced and changes

- A C endpoint without a procedure advertised HOLD and acknowledged it
  with status zero. Two simultaneous resource requests produced two
  board replies, but the first waiter timed out and the second received
  the first mask. Passing mask 257 and fence 4,294,967,296 also sent
  mask 1 and fence 0. The bridge now rejects invalid ranges, serializes
  short exchanges and rejects ambiguous replies. A refused multi-slot
  fence check leaves all slots unchanged.
- The [scoped HOLD extension](../../../spec/bhms/11-compact-binding.md#hold-on-lease-loss)
  uses the active INVOKE handle and its original fence. The endpoint
  determines the resource mask from its own action table. A sidecar
  that promises automatic HOLD needs updated firmware. The bridge
  refuses just the affected actions before dispatch when these bits
  are absent. Release and expiry trigger the same policy.
- The first reconnect trial lost the HOLD even though the board
  retained its command. Rechecking the persistent boot and handle now
  allows that operation to use the new connection tag. An ambiguous
  restart does not qualify. The [arm firmware test](../../../hardware/actuator/firmware/tests/test_device.c)
  also rejected a delayed request after a later motion had started.
- The TypeScript server previously stated that the device had been
  held before the callback ran. Both SDKs now preserve uncertainty
  and publish a fault on handler failure. A successful controller
  report is evidence in the local Compact operation history. The
  public failure state remains unchanged. See the
  [gateway regressions](../../../sdk/python/tests/test_compact_holds.py).
- The I/O kit now enforces its documented output latch after HOLD,
  checks output driver return values and reports STOP without claiming
  electrical readback. A failed write leaves the latch set and the
  stop unconfirmed. Install the matching firmware and
  [sidecar](../../../sdk/c/firmware/bhms-io-kit/io_kit.sidecar.json).
  The I/O kit and generated host controller declare unknown disconnect
  behavior. Neither implements a link-loss watchdog.
- The [provisioning test](../../../sdk/python/tests/test_v05_v10_extensions_auth_drivers.py)
  verified two relay states, one lease spanning setup and write, a
  blocked relay setup, a refused display shutdown, and rejection of a
  build that failed re-verification. The synthesized C program models
  temperature and output internally and reports its state. It cannot
  establish pin voltage, contact position or physical temperature.

### Reproduce the four lease trials

Use a Python environment with the SDK test dependencies, CMake, a host
C compiler and Node 24 with the TypeScript SDK dependencies installed.
Run in Bash from the repository root.

```bash
set -e
D=$(mktemp -d)
V=docs/validation/2026-12-12-bhms
export PYTHONPATH="$PWD/sdk/python/src:$PWD/simlab/src:$PWD"
export BHMS_STATE_DIR="$D/state"
cmake -S sdk/c -B "$D/c" -DCMAKE_BUILD_TYPE=Debug -DBHMS_BUILD_TESTS=ON -DBHMS_SANITIZE=ON
cmake --build "$D/c" -j 4
ctest --test-dir "$D/c" --output-on-failure
export BHMS_SIM_BENCH="$D/c/sim_bench" BHMS_SIM_UNIVERSAL="$D/c/sim_universal_mcu"
export BHMS_SIM_DEVICE="$D/c/sim_device"
(cd sdk/typescript && npm run build)
for lease in "" -expiry; do
  for route in "" -node; do
    flags=()
    if [[ "$lease" == -expiry ]]; then flags+=(--expire); fi
    if [[ "$route" == -node ]]; then flags+=(--node); fi
    name="compact-holds$lease$route.json"
    python3 "$V/run_compact_holds.py" --binary "$BHMS_SIM_BENCH" "${flags[@]}" --report "$D/$name"
    cmp "$V/$name" "$D/$name"
  done
done
python3 -m pytest -q sdk/python/tests/test_compact_holds.py sdk/python/tests/test_server_leases.py
python3 -m pytest -q sdk/python/tests/test_v05_v10_extensions_auth_drivers.py -k mode_a
python3 -m bhms conformance compact-gateway -p compact --strict --seed 7
cmake -S hardware/actuator/firmware -B "$D/arm" -DARM_SANITIZE=ON
cmake --build "$D/arm" -j 4
ctest --test-dir "$D/arm" --output-on-failure
```

### Regression results for lease loss

Repeating the four trials produced byte-identical reports. All 147
offline audit checks passed. The C sanitizer builds passed 10 SDK tests
and 12 arm tests. The two AVR targets each passed seven firmware tests
and their separate gateway integration. Repeating the tagged two-board
experiment reproduced the previous pin transitions. LedAnalog used
15,676 bytes of flash and 769 static bytes on the ATmega328P, and
17,242 bytes of flash and 781 static bytes on the ATmega2560. These
measurements cover the shared firmware library in LedAnalog, which
does not install a HOLD procedure.

Node 24 passed 606 tests. Node 20 passed 580 with 26 skips. The separate
MCP 2 environment passed its 11 bridge tests. Eight strict profiles
covering Compact, agent tools, Python and TypeScript gateways, HTTP,
TypeScript core and registry reported no automated requirement failures.
The 16 Compact checks cover 22 passing requirements and leave five rows
for inspection. The optional bench check rejects a wrong fence, checks
the echoed handle and device result, then rejects a late request.
None of the profiles establishes physical holding performance.

The initial full Python run flagged a stale API reference for the
`hold` cancellation reason. After regenerating it and completing the
reconnect and provisioning checks, the full rerun passed 2,406 tests
with five skips and eight Typer deprecation warnings. The separate
MCP 2 and simavr runs covered two skips. Three paid provider tests
remained disabled. No physical instrument was operated.

## Guarded motion during a link outage

**Finding.** A controller cannot rely on a final HOLD command crossing a
broken link. In the [original four trials](#lease-loss-across-a-moving-rack)
16 of 48 simulated moves reached the target after the lease ended. The
[optional Compact extension](../../../spec/bhms/11-compact-binding.md#guarded-execution)
requires the gateway to give the board time-limited permission to run.
Across four matched trials all 48 guarded axes held. The agent used the
same tools and permissions. The harness observed board-side effects
separately, including when the gateway never received a reply.

| Twelve axes per trial | Python gateway | TypeScript gateway over Python | Held per route | Completed per route |
| --- | --- | --- | ---: | ---: |
| Release, ordinary HOLD | [record](compact-holds.json) | [record](compact-holds-node.json) | 8 | 4 |
| Expiry, ordinary HOLD | [record](compact-holds-expiry.json) | [record](compact-holds-expiry-node.json) | 8 | 4 |
| Release, guarded | [record](compact-guarded.json) | [record](compact-guarded-node.json) | 12 | 0 |
| Expiry, guarded | [record](compact-guarded-expiry.json) | [record](compact-guarded-expiry-node.json) | 12 | 0 |

The [rack harness](run_compact_holds.py) ran native C processes, one per axis,
with an authenticated loopback WebSocket and a scoped agent. The Python
Compact bridge supervised permits in both routes. The TypeScript SDK
also [exchanged HM frames directly](../../../sdk/typescript/test/v04_full_parity.test.ts)
with one native bench. No language model made timing decisions.

For explicit release the harness lost four commands and four replies.
Eight HOLD confirmations were missing. All eight faults identified the
operation. Each of the four lost commands also produced a later
`RUN_GUARD_EXPIRED` event linked to the original operation. Its terminal
`LEASE_EXPIRED` failure stayed intact. In the expiry runs the harness
shortened the lease to 1,200 ms and interrupted agent renewal. All boards
reported local expiry, and the gateway recorded failed operations.
The order can vary with scheduling. A board that ends first can report
cancellation before lease expiry reaches the operation.

### Losing either direction of a live link

Two more trials held the lease open. Each used 16 devices and 35 agent
tool calls. The [Python](compact-outage.json) and
[TypeScript relay](compact-outage-node.json) records agree.

| Fault | Axes per route | Board outcome | Operation |
| --- | ---: | --- | --- |
| Intact or first permit dropped once | 4 | Completed once | Completed |
| Every initial permit dropped | 2 | Never started | Failed with no effect |
| Refreshes lost in either direction | 4 | Held locally | Canceled |
| All outbound, all inbound or all traffic lost after start | 6 | Held locally | Canceled |

A repeated old grant and a repeated invocation could neither prolong
nor restart motion. The harness discarded queued return traffic before
restoring the wire. For inbound and two-way outages the gateway regained
the RESULT by QUERY. An early harness version reopened the wire as soon
as stderr showed a hold. The board could still be writing the RESULT.
The corrected trial waits for the trip frame and verifies that both
frames were discarded before testing recovery.

### Microcontroller and failure boundaries

[GuardedLed](../../../sdk/c/arduino/BHMS/examples/GuardedLed/GuardedLed.ino)
ran as compiled AVR firmware under simavr. The [pin records](compact-guard-avr.json)
come from the emulator's PORTB callbacks for bit 5 on the Uno and bit 7
on the Mega. Both showed no transition when the first permit never
arrived, then high and low for a normal pulse, then high and low during
a blackout. The harness discarded the trip and the initial cancellation
before reopening the wire. Both gateways recovered the cancellation
from the board. The [test](run_avr_guard.py) checks the emulated pins
independently of the status messages.

| Firmware | Uno flash | Uno static RAM | Mega flash | Mega static RAM |
| --- | ---: | ---: | ---: | ---: |
| LedAnalog before the guard | 15,676 B | 769 B | 17,242 B | 781 B |
| LedAnalog with the revised library | 17,218 B | 850 B | 18,840 B | 862 B |
| GuardedLed | 17,354 B | 855 B | 18,968 B | 867 B |

These are linked sizes. Stack headroom needs separate qualification.
A nominal 750 ms grant in the examples starts at challenge issue.
Its remaining time, clock accuracy, polling delay and driver response
determine the interruption time. The guard does not cover a stalled
firmware loop, power failure or ineffective hold procedure. An early
release can arrive before an outstanding permit expires. Keep sending
HOLD immediately. Even a successful controller report needs independent
physical verification before another step relies on it. A failed local
procedure inhibits new commands and generates a fault without claiming
a cancellation. No existing physical device was configured for this
behavior. A per-action guard alone cannot justify a device-wide
disconnect guarantee.

### Other defects found while testing

- Four C test binaries returned success on failed assertions. A counter
  shared by two test cases exposed the problem. All four now propagate the
  assertion count through the test harness. The Compact v3 binary checks
  117 assertions, including an exact deadline across a clock wrap,
  mask selection, stale rounds and a failed local hold.
- A restored SCPI meter could reject its first fresh observation after
  its original serial number returned. The local server had already
  begun the new epoch when the startup event caught up. A controlled
  [regression test](../../../sdk/python/tests/test_scpi_discovery.py)
  reproduced the refusal during a read. The gateway now pins the local
  SCPI and BLE observation epoch synchronously. A matching startup event
  preserves the read. A different epoch, replacement or event history gap
  still invalidates it. The [BLE test](../../../sdk/python/tests/test_ble_discovery.py)
  also checks that a consuming read is retained without acquiring twice.

### Reproduce the guard tests

Run the build and exports at the start of [the earlier rack test](#reproduce-the-four-lease-trials)
from the repository root. The following commands use its temporary
directory. The guarded expiry test accepts either order of the two
timers and checks the resulting motion and the original operation.
For AVR, use the [simavr setup](#optional-local-avr-run) and the same
`BHMS_AVR_PREFIX` if the tools are outside the system path.

```bash
set -e
for route in "" -node; do
  flags=()
  if [[ "$route" == -node ]]; then flags+=(--node); fi
  for trial in guarded guarded-expiry outage; do
    options=(--guarded)
    if [[ "$trial" == guarded-expiry ]]; then options+=(--expire); fi
    if [[ "$trial" == outage ]]; then options=(--outage); fi
    name="compact-$trial$route.json"
    python3 "$V/run_compact_holds.py" --binary "$BHMS_SIM_BENCH" \
      "${flags[@]}" "${options[@]}" --report "$D/$name"
    if [[ "$trial" != guarded-expiry ]]; then cmp "$V/$name" "$D/$name"; fi
  done
done
python3 -m pytest -q sdk/python/tests/test_compact_run_guard.py \
  sdk/python/tests/test_scpi_discovery.py "$V/test_recorded_evidence.py"
(cd sdk/typescript && node --test dist/test/v04_full_parity.test.js)
led=sdk/c/arduino/BHMS/examples/GuardedLed
python3 sdk/c/tools/bhms_digest.py "$led/guarded_led.sidecar.json" --check \
  --header "$D/guarded_led_digest.h"
cmp "$led/guarded_led_digest.h" "$D/guarded_led_digest.h"
sdk/c/scripts/avr_sim_test.sh "$D/led-baseline"
sdk/c/scripts/avr_build.sh "$D/led-guard" GuardedLed
cp "$D/led-baseline/runner" "$D/led-guard/runner"
python3 "$V/run_avr_guard.py" "$D/led-guard" > "$D/compact-guard-avr.json"
cmp "$V/compact-guard-avr.json" "$D/compact-guard-avr.json"
```

### Regression results for guarded motion

The six guarded rack reports and the AVR pin report reproduced byte
for byte in this run. The four earlier unguarded reports also reproduced.
An expiry race can change the order of the reports on another host.
The C sanitizer runs passed all ten SDK and twelve arm tests. A temporary
copy of each of the four repaired C test binaries with one deliberately
failing assertion returned exit status 1. The original binaries returned
0. Both LedAnalog targets passed the existing simavr checks.

The first Python run failed the SCPI restoration case. After the epoch
fix, 2,424 tests passed, five skipped and ten Typer deprecation warnings
remained. The separate MCP 2 environment passed eleven tests and the
simavr runs exercised the opt-in firmware test. The three paid-provider
tests stayed disabled. Node 24 passed 608 tests. Node 20 passed 582 and
skipped 26. Eight strict profiles reported no automated MUST failures.
The standard Compact profile checks the existing baseline. The guarded
extension has separate simulator and wire tests. Human inspection rows
and claim metadata remain outstanding.

The [64-meter restart](scpi-restore-epoch.json) admitted all healthy
instruments even with slow journal startup. One identity timeout, one
malformed identity and one changed identity withheld exactly three meters.
All 64 measurements passed after recovery. The [eight-light Bluetooth
calibration](ble-lab.json) reproduced the 76-call, 360 lux trial.

The [96-device inspection](legacy-mixed-32-epoch.json) repeated the
32-station interrupted mixed-controller run from [the lab instructions](#reproduce-from-the-repository-root).
The controller used 7,291 tool calls and 2,041 lease renewals. After
the Node host exited during a load, Python resumed the same operation
with one lookup. The run recorded 32 tares, 128 loads, 128 label scans,
544 mass readings and 384 resistance readings. The [128 rows](legacy-mixed-32-epoch.csv)
matched the [baseline](legacy-32.csv) byte for byte. There were 64 accepted
and 64 rejected samples and no outstanding leases.

## When motion arrives during a CPU check

A CPU watcher can miss an entire pickup even while every frame reaches
the gateway. The [new baseline](brief-refresh-baseline-cpu.json) repeated
the [busy CPU test](#brief-pickups-during-slow-inference) at 6 fps. The
setup estimate was 2,620.9 ms for two detections and a pair of masks,
within the 2,700 ms probe budget. The estimate excluded the detection
already running on the resting scene. In the two-frame pickup the first
image waited 908.4 ms in the queue. It took another 2,113 ms to process
and expired. Four of the five pickup trials lost coverage. The camera
queue reported no losses.

### Which work can yield

The [watcher](../../../examples/bhms/qubo_guardian/gpu_vision_engine.py)
first needs a confirmed resting object and a calibrated closed view.
While rechecking a quiet image it can receive a changed image of the
object from the authenticated camera stream. If the change was captured
less than three seconds after the last observation, the watcher can
stop the CPU refresh between Grounding DINO stages. It waits for the
worker to return before starting the next call. It skips the abandoned
result entirely. The original observation keeps its timestamp.

Only the CPU detector's periodic refresh can yield. The first resting
observations, lift confirmations, mask comparison and CUDA path run to
completion. A new door state or an observation gap still invalidates
the sequence. The [sampling tests](../../../examples/bhms/qubo_guardian/test_pickup_sampling.py)
also cover motion after the previous observation expired, one lifted
image, a door opening during refresh and cleanup of the model hooks.

At a fixed 2.5-second interval the first [checkpoint run](brief-refresh-yield-cpu.json)
and its [repeat](brief-refresh-yield-repeat-cpu.json) each detected all
five pickups. Queue time for the first lifted image was 16.5–76.4 ms.
Neither run had a false alert, a stream drop or a late evaluation.

Moving the lift [two frames later](brief-refresh-offset-cpu.json) left
the previous resting observation too old to interrupt the detector.
In the two-frame case the first lifted image waited 517.3 ms and the
confirming image was 2,935.7 ms old. One resting check expired during
the no-person trial. The absence of a false alert in that trial offers
little evidence about rejection because the watcher evaluated no lifted
image.

The automatic CPU profile now starts a quiet check after 2 to 2.5
seconds. It subtracts the measured detector time, bounded to 500–1,000 ms,
from the three-second limit. The scheduled frequency can rise from
24 to 30 checks per minute in a quiet room. The probe reports
`refreshAfterMs` and readiness counts actual interruptions in
`yieldedRefreshes`. These scheduling decisions never change the
image-size policy, confidence thresholds, evidence lifetime, two
required lift observations or two-mask comparison.

### From scene change to saved alert

The [test driver](run_brief_pickups.py) starts a monotonic timer when
it changes the simulated room, before the first lifted frame is
generated. It stops the timer when the local alert service reports that
it synced the JSON record and directory. It then reopens that record,
matches its rule and message, and verifies the JPEG fetched by a separate
BHMS client against the event digest and the local capture. It saves
only the digest and timing in these traces. The frame deadline applies
to evidence at evaluation. The alert can arrive later.

| Detector schedule | Frames of delay before lift | Pickups detected | False alerts | Expired evaluations | Lift to local outbox |
| --- | ---: | ---: | ---: | ---: | ---: |
| [CPU, original policy repeated](brief-refresh-original-cpu.json) | 0 | 3/5 | 0/4 | 2 | 3.30–3.60 s |
| [CPU with fixed interval and checkpoints](brief-refresh-offset-cpu.json) | 2 | 5/5 | 0/4 | 1 | 3.24–4.64 s |
| [CPU with automatic interval](brief-refresh-auto-cpu.json) | 0 | 5/5 | 0/4 | 0 | 2.64–3.06 s |
| [CPU with automatic interval](brief-refresh-auto-offset-cpu.json) | 2 | 5/5 | 0/4 | 0 | 2.68–2.88 s |
| [CUDA, full resolution profile](brief-refresh-outbox-gpu.json) | 0 | 5/5 | 0/4 | 0 | 0.58–0.82 s |

The repeat of the original policy missed the two- and eight-frame
pickups. The two-frame case waited 2,191.7 ms for its confirming
image to reach the detector. The eight-frame evaluation reached the
mask comparison and expired before it could accept the result. Of the
two trials with the original schedule, this repeat had the faster setup
estimate at 2,336 ms. Only detected events have an outbox time.

Delay zero starts motion in the next frame after a resting detector
call starts. Delay two waits two more camera frames. In the two-frame
pickup with delay two, the automatic interval cut the first image's
wait from 517.3 to 82.6 ms. The confirming image was 2,515.9 ms old.
Both automatic trials abandoned seven resting checks and evaluated the
no-person control. The four controls per trial were a single lifted
image, no visible person, an open door and a two-frame opening during a
longer lift.

The [incomplete CUDA run](brief-refresh-harness-gpu.json) ended in
setup. The new timing wrapper confused positional detector arguments
with command-line options. After correcting the wrapper, all nine
scenarios completed. The failed attempt contributes no detection
results.

The CPU trials used six threads, reduced resolution and 6 fps.
CUDA used the full profile and 15 fps. Both ran on a shared host with
the same cached Grounding DINO Tiny and SAM 2.1 Hiera Tiny revisions.
In one automatic CPU trial the probe estimated 2,979.6 ms for two
detections and a mask pair, above its 2,700 ms budget. This warning is
useful even when a particular trial succeeds. A single slow model call
can consume the entire deadline. These timings characterize the
simulated room and local outbox only. They cannot establish a detection
rate in a real room or delivery to a phone.

### Recovering a short pickup in a separate process

The [recovery test](run_pickup_recovery.py) gives the agent only the
SDK, a scoped gateway connection and the original pickup request. The
agent selects a reviewed local pipeline, asks the watcher to prepare it
and waits for the simulated operator's two door labels. The agent cannot
see the simulator's scene flags. Both the [CPU run](brief-recovery-interval-cpu.json)
and the [CUDA run](brief-recovery-interval-gpu.json) used 6 fps and
exactly two lifted frames during a resting check. The lift ended
329.7 ms after the scene changed. The agent verified the image and
received the local notification receipt after 2,763.7 ms on CPU and
648.0 ms on CUDA. The open-door test produced no alert.

The controller killed the agent after receipt and before it committed
its event cursor. It removed the snapshot reference, simulated a
coverage gap, ran a manual test and switched the rule off and back on.
The new process reconnected after credential rotation, reported the
interruption and recognized the manual test. It retrieved the original
operation with one lookup. In each run there was one outbox record,
no duplicate notification and no new rule. The replay explicitly
reported missing image evidence. The original receipt did not restore
the picture or establish uninterrupted coverage.

### Repeating the CPU comparison

Use the paths, offline settings and six-thread exports from
[the camera instructions](#reproducing-the-camera-checks). Run one
experiment at a time. The two historical scheduling modes affect only
the measurement process. `original` finishes every periodic check,
`checkpoints` allows interruptions at a fixed 2.5-second interval and
`auto` uses the watcher's selected interval. The test records misses
even when it exits successfully.

```bash
export CUDA_VISIBLE_DEVICES=""
for policy in original checkpoints auto; do
  for offset in 0 2; do
    "$Q/.venv/bin/python" "$V/run_brief_pickups.py" --models "$M" --fps 6 \
      --during-refresh --refresh-policy "$policy" --offset "$offset" \
      --report "$D/brief-$policy-$offset.json"
  done
done
"$Q/.venv/bin/python" "$V/run_pickup_recovery.py" --models "$M" --plan \
  --interrupt-rule --brief --report "$D/recover-brief-cpu.json"
unset CUDA_VISIBLE_DEVICES
export OMP_NUM_THREADS=4 MKL_NUM_THREADS=4
"$Q/.venv/bin/python" "$V/run_pickup_recovery.py" --models "$M" --plan \
  --interrupt-rule --brief --report "$D/recover-brief-gpu.json"
```

The full Guardian suite passed 163 tests, including CUDA inference on
the simulated stream. Six cases covering the timing of motion relative
to a resting check passed in three more consecutive runs. The offline
audit passed 162 saved-evidence checks and 14 splitter lab tests. The
schema, generated references and requirement index checks also passed.
The [31 inspection items](inspections.md) remain open.

```bash
"$Q/.venv/bin/python" -m pytest -q "$Q"
python3 -m pytest -q "$V/test_recorded_evidence.py"
```

## Recovering streams after a disconnect

[Three Python device servers](run_stream_lab.py) each exposed eight simulated
instruments over Unix sockets. A Python client connected by authenticated
WebSocket to the Python gateway and then to the [managed Node gateway](serve_managed_lab.mjs).
Both advertised 32 slots. We left one monitor running and rotated a second
connection of the same operator across banks of eight instruments. It opened
four inline and four blob streams per full batch, received data in the device
queues and disconnected without calling `streams/close`. The monitor was opened
on a third, already closed connection. This tests the ability to keep selected
streams across calls, including separate CLI invocations.

| [Controller trial](run_stream_disconnect.py) | Opens per controller | Device queues left behind | Monitor samples verified per gateway |
| --- | --- | --- | --- |
| [Ordinary handles](stream-disconnect-retained.json) | 8, 8, 8, 7, 0 | 31 until explicitly closed | 5 |
| [Connection lifetime](stream-disconnect-bound.json) | 8 on each of 96 connections | 0 after every disconnect | 96 |

The control reproduced after the change because cross-connection streams still
require an explicit close. With `closeOnDisconnect`, each gateway reclaimed 768
temporary streams. The test counts queues on the servers and checks the bytes
of each monitor sample. It allows up to five seconds to observe cleanup after
disconnect. Real link detection time depends on the transport.

We then kept the controller connected and dropped a bank's Unix socket while
it had 31 streams with buffered data. The remaining slot belonged to an
unaffected monitor. The [original Python gateway](stream-reopen-empty.json)
acknowledged a fresh open while the upstream was reconnecting. The device had
zero queues and the handle reported an open stream with zero frames produced.
The gateway had created an empty local queue. The TypeScript gateway completed
both control cycles. The Python router now reports the unavailable endpoint
for opens and pipes during the outage.

In [12 more interruptions per gateway](stream-reopen.json) we alternated the
two banks and lost 372 handles on each gateway. Each time we reopened before
trying an old ID, verified sequence one and the new payload, then confirmed
the old ID could supply no data. All 12 independent monitor samples arrived
and each gateway could fill all 32 slots again. The harness retries only
explicit unavailability during discovery. A full gateway, a lost open reply
or an empty successful open fails this trial.

The [lifetime rule](../../../spec/bhms/16-streams-and-blobs.md#163-streams-streamsopen-streamsclose-streamspull-streamsstats)
requires a persistent connection and takes effect once its loss is detected.
A gateway can explicitly close a legacy upstream on client departure. A lost
gateway link can still strand a queue there. A fresh sample does not establish
continuity with an interrupted experiment.

### Measuring eight filters from camera frames

The [Python controller](run_frame_lab.py) and [Node controller](frame_agent.mjs)
used the optional `bhms_capture_frame` tool as a read-only viewer on each gateway.
The three banks provided dark, reference and sample images for eight stations.
If any reference pixel reached 255 the controller repeated the reference
capture at the shorter exposure. The controller matched the dark and sample exposure to
the selected reference, decoded each 16 × 16 grayscale PNG and calculated
`100 × (mean sample − mean dark) / (mean reference − mean dark)`.

All [four agent and gateway combinations](frame-lab.json) returned 10%, 20%,
30%, 40%, 50%, 60%, 70% and 80% in order. That took 112 captures, including
16 changes of exposure, for 32 measurements. The harness compared every
image digest in order with the source and checked for leftover queues and
buffers.

In the first implementation the SDKs kept stream declarations inside the
driver. An agent could see that its server supported streams and still have
no way to discover the camera's source name. Both driver SDKs now put
source and sink tables in the device description. The full digest changes
when a declaration changes. Devices with no declarations can still send
frames through channels named in a manual.

For a [second layout](frame-lab-discovered.json) we permuted the station
assignments independently in each bank and replaced every image channel name
with an opaque ID. Both controllers paged through `bhms_find`, checked
`bhms_describe` against each listed digest and matched all 48 PNG sources by
role, station tag and exposure label. They ignored a binary trace channel.
Each pairing then used 28 of the sources. The 112 ordered payload hashes
matched the original run, as did all 32 answers. The rerun with readable
names also passed using discovery. These are scripted controllers with a
known tag vocabulary, exposure labels and formula. The trials leave model
reasoning, physical calibration and camera synchronization untested.

Run from the repository root with the Python SDK dependencies, Pillow and the
TypeScript dependencies installed. The last command repeats the original
two-viewer saturation test. The empty reopen record preserves a failure
from before the routing correction.

```sh
V=docs/validation/2026-12-12-bhms
D=$(mktemp -d)
export PYTHONPATH="$PWD/sdk/python/src:$PWD"
export BHMS_STATE_DIR="$D/state"
npm --prefix sdk/typescript run build
python3 "$V/run_stream_disconnect.py" "$D/retained.json" --retain
python3 "$V/run_stream_disconnect.py" "$D/bound.json" --cycles 96
python3 "$V/run_stream_disconnect.py" "$D/reopen.json" --links --cycles 12
python3 "$V/run_frame_lab.py" "$D/filters.json"
python3 "$V/run_frame_lab.py" "$D/remapped.json" --opaque
python3 "$V/run_stream_lab.py" "$D/streams.json" --cycles 96
```

### Camera recovery and reference device checks

The [simulated Qubo test](../../../examples/bhms/qubo_guardian/test_qubo_guardian_ui.py)
found a camera by capability, read its JPEG channel from `bhms_describe`
and verified an image using `bhms_capture_frame`. Closing a separate
preview connection left the running vision watcher's original queue
intact. The watcher continued processing frames.

The [CUDA pickup repeat](stream-recovery-interval-gpu.json) used the same
[local model setup and room calibration](#recovering-a-short-pickup-in-a-separate-process)
as the earlier trial. A two-frame pickup with the door closed reached
the local outbox in 1,113.3 ms in this run. The open-door control sent
nothing. The watcher received 157 frames, coalesced one and reported
zero stream drops. After the first receipt the harness killed the agent
and evicted the image. Its replacement recovered the one recorded alert,
reported the missing image and the interrupted rule coverage, and created
no duplicate. No physical camera or external messaging service took part.

[Strict reference-device results](stream-profiles.json) group each check
and requirement ID by status and retain the runner's profile decisions.
The Python and TypeScript stdio runs matched ID for ID across core, leases,
events, programs and registry. Each passed 100 executable checks with eight
inapplicable. Those checks map to 172 passed, 24 skipped and seven
inapplicable requirements. Both include the ordinary stream and sink/pipe
lifecycle checks. The new optional behavior is exercised separately by the
disconnect and camera tests. The runner uses the canonical JSON digest of
the schema. The file hash at the top of this page covers the file bytes.

Both runs lack an implementation commit for the local changes. The runner
also leaves the device classification unknown for the external Node command.
Neither result authorizes a conformance claim. The wider [inspection list](inspections.md)
remains open. For the same profiles, use the built TypeScript SDK and the
environment above.

```sh
python3 -m bhms conformance conformance-device --strict --seed 7 --json "$D/python.json"
python3 sdk/typescript/scripts/conformance.py conformance-device --strict --seed 7 --json "$D/node.json"
```

The default Python SDK suite passed 2,436 tests with five skips. Two
skipped cases passed separately under MCP 2 and local simavr, including
both ATmega328P and ATmega2560. Three live provider cases were left off.
The TypeScript suite passed 614 tests and the Guardian suite passed 164.
The [Python](../../../sdk/python/tests/test_stream_disconnect.py) and
[TypeScript](../../../sdk/typescript/test/gateway_blobs.test.ts) regressions
include delayed opens, cleanup after disconnect, channel changes, expired
pulls and mismatched producer or digest data.

## Finding a camera view for a pickup rule

The user asks for an alert when someone takes a bag from a sofa with a closed
door. Which camera frame can establish the starting condition? The
[separate survey agent](../../../examples/bhms/qubo_guardian/pickup_survey.py)
begins at an unsuitable angle. It must discover the watcher and the source,
select models, move the camera using a lease, and find the object, support
and door together. The simulator supplies pixels over BHMS. Only the test
operator can inspect the scene variables, verify frame hashes and provide
the door labels. The agent uses the Python SDK with a deterministic parser
for a limited set of pickup requests. It receives a list of approved
positions. It has no camera driver, model runtime or access to the
simulator's scene in its process.

### A stale frame and a wrong interpretation

The [stalled feed experiment](run_view_change.py) sent two absolute moves
to x=400 and x=800 without allowing any more camera images after x=0.
The [original](camera-view-original.json) reported that motion had stopped
and returned a bag, a sofa and a closed door from x=0. A canceled settle
timer cleared the next move's flag. Separately, the last decoded JPEG
was young enough to pass the watcher's age check.

The [camera](../../../examples/bhms/qubo_guardian/bhms_qubo_server.py) now
isolates the timers and stamps each decode with a view ID before yielding.
It discards a frame if the view changes before publication. An absolute
move returns a distinct ID after acknowledgement. The
[watcher](../../../examples/bhms/qubo_guardian/gpu_vision_engine.py) checks
the requested ID, pose, motion and age through inference. The
[guarded replay](camera-view-guarded.json) still showed x=0 in the watcher.
The scan failed and returned no labels. A view ID associates adapter reports
with a local decode interval. A delayed frame inside a physical camera or
decoder, a slipping mount, and a wrong hardware position report require
separate validation.

At the starting position x=700, the simulator placed the bag and sofa
entirely out of frame. The [first learned survey](pickup-survey-first.json)
selected it. Grounding DINO Tiny labeled the mug as a bag (0.723) and
the cropped desk as a sofa (0.594). The [revised survey](pickup-survey-gpu.json)
used the same JPEG digest and got the same original detections. The sofa
box began at x=0.1 pixels. A second query including a mug, desk, table,
window and laptop found a door and mug. At x=−480 a window could be
mistaken for a door. Both results were rejected.

The revised selection needs one object resting on the support, one door,
at least two pixels of clearance from the image edges and matching boxes
with at least 0.5 intersection over union across both queries. Both use
the same model, the same JPEG and one 3-second deadline. They can share
errors. Open and closed door images are both eligible for finding the
camera angle. Door state for a pickup requires separate calibration.

The [selection study](run_view_selection.py) keeps the [raw boxes, JPEG
hashes and decision totals](pickup-view-selection.json). The single-query
comparison uses the same boundary and spatial filters. The first 22 cases
guided development. Five settings rendered identical pixels at x=700,
giving 66 distinct JPEGs in 70 conditions. All 48 additional images were
distinct. These vary lighting, JPEG quality, camera angle and room contents
within one renderer.

| Conditions | Queries | Eligible | Selected correctly | False selections | Missed views |
| --- | ---: | ---: | ---: | ---: | ---: |
| Development, 22 | 1 | 3 | 3 | 2 | 0 |
| Development, 22 | 2 | 3 | 3 | 0 | 0 |
| Additional, 48 | 1 | 12 | 10 | 2 | 2 |
| Additional, 48 | 2 | 12 | 9 | 0 | 3 |

The additional false selections both involved absent doors. The extra
miss was an open door at x=5. Both methods missed two otherwise eligible
views at x=−4. The panel asks the operator to review a candidate. These
counts measure view selection only and cannot estimate real-room alert
accuracy.

### From a displaced camera to one recovered alert

The [recovery experiment](run_pickup_recovery.py) launches a separate SDK
process with scoped access over authenticated loopback WebSocket. The
agent reads the published camera and stream IDs, matches the described JPEG
source and checks the movement lease and scan arguments. The gateway
permits absolute positions (700, 0), (−480, 0) and (0, 0). A single PTZ
lease covers the three scans and two moves. The experiment independently
renders the expected JPEG at each angle and checks the SHA-256 digests.
It verifies lease release before labeling. The scoped agent cannot replace
a rule in place. The operator records one open and one closed reference
at the selected view. The installed rule binds both the model pipeline
and the selected camera view.

On every successful run the camera stayed at (0, 0). An open-door lift
produced no alert. A closed-door lift lasted two frames during a detector
refresh. With delivery recorded in the local outbox and the agent's
checkpoint pending, the test killed the agent, evicted the evidence image,
injected a gap, performed a manual test and disabled and enabled the rule.
After credential rotation the new process recovered the original operation,
reported unavailable imagery and the interruption, and created no duplicate
alert or rule. A second drain found no pending reports.

| Run | Lift duration (ms) | Trigger frame age (ms) | Lift to local receipt (ms) | Frames received | Stream drops | Expired evaluations |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [CUDA](pickup-survey-gpu.json) | 321.8 | 379.0 | 802.4 | 207 | 0 | 0 |
| [CUDA repeat](pickup-survey-repeat-gpu.json) | 329.4 | 411.3 | 1,180.4 | 195 | 0 | 0 |
| [CUDA final](pickup-survey-final-gpu.json) | 326.0 | 279.6 | 680.8 | 177 | 0 | 0 |
| [CPU reduced profile](pickup-survey-cpu.json) | 324.0 | 2,422.9 | 2,823.7 | 357 | 0 | 0 |

The [four earlier CPU attempts](pickup-survey-cpu-interruptions.json)
explain why the successful CPU row is insufficient to promise coverage.

1. Four threads took 2,806.3 ms for detection and masks on the reduced profile.
   The watcher declined activation before installing any rules.
2. With six threads a coverage event reached the experiment's callback first.
   The callback expected an alert receipt and failed looking for `replayed`.
   The event type and final outcome are unavailable. The experiment now
   reports interruptions explicitly and fails the trial.
3. A six-thread attempt spent 2,927.5 ms on the smaller reference probe.
   Setup again stopped at the 2,700 ms budget.
4. Six threads completed view selection and calibration. The probe predicted
   2,724.5 ms for two detections and masks and flagged the short-lift risk.
   An evaluation expired during the lift. The callback reported a coverage
   interruption and the outbox was empty at that point. The saved callback
   recorded a null reason. The harness now falls back to the event type.

The successful six-thread trial predicted 2,425.2 ms for two detections and
masks. All attempts used the same deadlines on a shared host. Grounding
DINO Tiny and SAM 2.1 Hiera Tiny came from the verified local cache. The
model loader warned about instantiating SAM 2 from a SAM 2 video configuration.
These runs checked the masks on generated images only. No public model
research, new file download, external notification, physical PTZ measurement
or real-room pickup was part of this experiment.

The [Studio test](run_survey_studio.py) uses a clean Chromium context and
the `fast_cv` simulator. [Recorded controls](pickup-survey-studio.json)
show the stationary check, a search that stops before an unused third
position, rejection of a malformed point, a changed request blocked
before deployment and a rule pinned to the final view. The first browser
run exposed an idle WebSocket waiting on an empty event queue after tab
closure. The server now watches disconnects while serving status and
events. Replays closed cleanly. The [regression tests](../../../examples/bhms/qubo_guardian/test_pickup_survey.py)
also check unknown and recovered move receipts, returning after a miss,
same-coordinate movement, changes during inference and mixed door labels.

### Repeating the survey

Use the [Guardian environment and model cache](../../../examples/bhms/qubo_guardian/README.md#run-the-same-rule-with-local-models).
The browser check uses a separate Python with Playwright and Chromium.
Set `STUDIO_CHROMIUM` to the executable if using a separately installed
Chromium. These commands run only local simulators.

```bash
V=docs/validation/2026-12-12-bhms
Q=examples/bhms/qubo_guardian
PY="$Q/.venv/bin/python"
M="$HOME/.cache/bhms/guardian-sim/models"
D=$(mktemp -d)
export PYTHONPATH="$PWD/sdk/python/src:$PWD/$Q:$PWD"
export BHMS_STATE_DIR="$D/state" HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
export TOKENIZERS_PARALLELISM=false OMP_WAIT_POLICY=PASSIVE KMP_BLOCKTIME=0
export OPENBLAS_NUM_THREADS=1 OPENCV_FOR_THREADS_NUM=1 OMP_NUM_THREADS=4 MKL_NUM_THREADS=4
unset ANTHROPIC_API_KEY
"$PY" "$V/run_view_change.py" "$D/view.json"
"$PY" "$V/run_view_selection.py" "$D/selection.json" --models "$M"
"$PY" "$V/run_pickup_recovery.py" --models "$M" --survey --brief --interrupt-rule \
  --report "$D/survey.json"
CUDA_VISIBLE_DEVICES="" OMP_NUM_THREADS=6 MKL_NUM_THREADS=6 \
  "$PY" "$V/run_pickup_recovery.py" --models "$M" --survey --brief --interrupt-rule \
  --report "$D/cpu.json"
python3 "$V/run_survey_studio.py" "$PY" "$D/studio.json"
"$PY" -m pytest -q "$Q"
python3 -m pytest -q "$V/test_recorded_evidence.py"
```

## Checking a measured wavelength before sampling

A valid measurement at the wrong wavelength used to verify a `tune` command.
At one station the filter was asked for 550 nm, returned a measured 600 nm
and reported lock. The gateway marked it verified. The controller then
recorded a 600 nm detector reading under the 550 nm label.

[The experiment](run_filter_lab.py) couples 12 [native C filters](../../../sdk/c/tests/host/sim_filter.c)
to 12 simulated photometers. Each filter has a tagged Compact session over a
local socket. Photometers use a separate Unix socket server. A scripted
controller uses only agent tools over an authenticated loopback WebSocket
gateway with read, lease and filter tuning permissions. One alternative path
adds a TypeScript stdio gateway. The other uses a TypeScript agent tool host.
All three paths use the Python Compact gateway for the device link.

The controller discovers the stations, pairs them by fixture slot, takes a
lease across the filters and interleaves five settings per station from 450
to 650 nm. Each invoke uses an operation key and requests a verified effect.
Only after a successful tune does it request fresh dark, reference and sample
counts. It computes transmission as `(sample − dark) / (reference − dark)`.
The detector model uses the simulator's actual output and lock state on a
separate channel. The controller cannot read the simulator log or case list.

| Run | Tune commands | Fresh verification reads | Detector triplets | Bad acquisitions | Complete spectra |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Original Python](filter-original-python.json) | 54 | 106 | 51 | 6 | 9 |
| [Original nested gateway](filter-original-node.json) | 54 | 106 | 51 | 6 | 9 |
| [Checked Python](filter-checked-python.json) | 42 | 82 | 33 | 0 | 3 |
| [Checked nested gateway](filter-checked-node.json) | 42 | 82 | 33 | 0 | 3 |
| [Checked TypeScript tools](filter-checked-node-tools.json) | 42 | 82 | 33 | 0 | 3 |

The original sidecar described the desired tolerance in prose. The gateway
required fresh, valid, measured observations but never compared the values
with the request. The first controller trusted the verdict. Four cases
produced equal minima at 500, 550 and 600 nm. The controller picked the first,
500 nm. Two unlocked cases produced a dark reading that looked like a minimum
at 550 nm. Invalid readings and reported evidence on either the VALUE or
RESULT already stopped the other three branches.

The [revised sidecar](../../../sdk/c/tests/host/filter.sidecar.json) declares
`compact.checks`. The [gateway](../../../sdk/python/src/bhms/gateway/compact_bridge.py)
requires both a measured peak within ±0.5 nm of the admitted target and a true
lock signal. It treats an eight-second-old or unknown-age peak as stale even
when the value matches. A separate [regression test](../../../sdk/python/tests/test_compact_checks.py)
reproduced an unrecognized evidence byte inheriting the property's declared
source. The decoder now rejects that reading.

The current controller describes each filter to check the contract and
obtain the resources to lease. It also checks the observations before
triggering the detector and leaves ties unresolved. Three stations including
both tolerance boundaries completed with a unique minimum at 550 nm. Nine
stopped on `UNVERIFIED` after two detector triplets each. The command may
have acted. No station repeated the command or sampled after that failure.
The controller released its lease. Two runs per route reproduced the saved
corrected reports byte for byte. The original reports are historical snapshots.
The [controller tests](test_filter_lab.py) show why checking numbers alone
cannot detect a cached value that a gateway labels valid.

The [strict Compact run](filter-conformance.json) passed all 17 checks,
including `compact.gateway-measured-effect`. That test inspects INVOKE, RESULT,
READ and VALUE frames in 12 scenarios and compares the recorded observations
and verdict with the wire. A failed probe fails BHMS-CMP-036. A passing
probe leaves it open for [device inspection](inspections.md). Firmware that
echoes a setpoint with a false age of zero can still mislead the gateway.
Legacy sidecars without checks retain evidence-only verification. The
[arm sidecar](../../../hardware/actuator/firmware/arm.sidecar.json), for
example, describes cached joint measurements. Applying this policy there
requires reviewing acquisition timing and each action's success conditions.

### Reproduce the checked filter runs

From the repository root with the Python SDK test dependencies and the
TypeScript dependencies installed, use Bash, CMake and Node 24. No camera,
physical serial port, model service or external account is needed.

```bash
set -euo pipefail
D="$(mktemp -d)"
V=docs/validation/2026-12-12-bhms
export BHMS_STATE_DIR="$D/state" PYTHONPATH="$PWD/sdk/python/src:$PWD"
cmake -S sdk/c -B "$D/c" -DBHMS_SANITIZE=ON
cmake --build "$D/c" --parallel 4
export BHMS_SIM_FILTER="$D/c/sim_filter" BHMS_SIM_BENCH="$D/c/sim_bench"
export BHMS_SIM_DEVICE="$D/c/sim_device" BHMS_SIM_UNIVERSAL="$D/c/sim_universal_mcu"
(cd sdk/typescript && npm run build)
python3 "$V/run_filter_lab.py" "$BHMS_SIM_FILTER" "$D/python.json"
python3 "$V/run_filter_lab.py" "$BHMS_SIM_FILTER" "$D/node.json" --node
python3 "$V/run_filter_lab.py" "$BHMS_SIM_FILTER" "$D/node-tools.json" --node-tools
for route in python node node-tools; do
    cmp "$D/$route.json" "$V/filter-checked-$route.json"
done
python3 -m bhms conformance compact-gateway -p compact --strict --seed 7 --json "$D/compact.json"
python3 -m pytest -q "$V/test_recorded_evidence.py" "$V/test_filter_lab.py"
(cd sdk/python && python3 -m pytest -q tests/test_compact_checks.py)
```

## Requiring verification in a multi-instrument program

A detector can sample before an agent sees a program's final status.
In the first trial the filter gateway correctly recorded that a 550 nm
command had produced 600 nm. Its action completed with effect `unverified`.
The program then took a sample and moved to 600 nm. The controller rejected
the spectrum at the end, after consuming the sample. The original step
grammar refused `require` before any execution.

[The controller](run_filter_lab.py) now gets the program grammar through
`bhms_describe`, discovers and describes the same 12 filter and meter pairs,
leases the filter resources and submits one program per station. Each
program contains five groups of four steps. The first step tunes the filter.
The next three take fresh dark, reference and sample readings from the
photometer. The controller resubmits each program with the same operation
key and checks that it gets the same operation. After lease release the
fixture compares the parent and child journals, Compact frames and detector
acquisitions. Only the fixture can see the physical truth trace.

| Mode and reports | Tune commands | Recorded steps | Detector triplets | After unverified tuning | Wrong wavelength or no lock |
| --- | ---: | ---: | ---: | ---: | ---: |
| Control · [Python](filter-program-control-python.json), [nested TypeScript gateway](filter-program-control-node.json), [TypeScript agent tools](filter-program-control-node-tools.json) | 60 | 240 | 60 | 9 | 6 |
| Required · [Python](filter-program-verified-python.json), [nested TypeScript gateway](filter-program-verified-node.json), [TypeScript agent tools](filter-program-verified-node-tools.json) | 42 | 141 | 33 | 0 | 0 |

Counts are per route. The control omits `require`, preserving the prior
behavior. Three of the nine unverified settings happened to be correct
in the simulator but lacked a valid independent measurement. All nine
were unsuitable for a workflow that requires verification.

With `"require": {"effect": "verified"}` on each tune, all three qualifying
stations completed with a unique minimum at 550 nm. The other nine stopped
on the ninth step, the third tune. Each failed child retained
`UNVERIFIED` and `mayHaveActed: true`. No later step ran in those sequences.
The failed parents returned no result, leaving the two earlier acquisitions
visible in the instrument log. The logs show one command per attempted
tune across the original and replayed requests. Two runs with the final
controller gave byte-identical outputs on each route. The distinct station
programs are independent. One failed station does not cancel unrelated runs.

### Changes and limits

- [Chapter 8](../../../spec/bhms/08-programs.md) defines the optional
  requirement for programs written for `2027-01-15` or later. The controller
  must choose where to require it. Existing programs keep their behavior.
  Refusal by an older peer means that step cannot run there. Removing
  the requirement changes the reviewed program and its digest.
- The [Python](../../../sdk/python/tests/test_server_programs.py) and
  [TypeScript](../../../sdk/typescript/test/programs.test.ts) tests cover
  registration, validation, child intents, failure and replay. A requirement
  on a later reported-only action prevents earlier work. The Python
  [gateway tests](../../../sdk/python/tests/test_gateway_routing.py) also
  reproduced one live forward after local preflight had refused the same
  unsupported requirement. The upstream refused it without acting. Both
  gateway paths now reject it locally.
- The [shared program vector](../../../spec/bhms/conformance/vectors/programs.json)
  requests 24 mm and permits a second command only after verification.
  With a 1 mm encoder offset the TypeScript server stopped correctly but
  discarded the observation. The [conformance check](../../../sdk/python/src/bhms/conformance/checks/programs.py)
  now retrieves the child and checks for the measured 25 mm. It passed
  [on both SDKs and the gateway](verified-step-profiles.json) after the fix.
- This is a scripted simulation. Each action's driver and any Compact
  comparison contract determine what a verified result proves. A program
  cannot establish whether a sensor is independent. Steps already running
  in parallel can have effects and cleanup can still run after failure.

### Reproduce the program comparison

Use the build and variables from [the checked filter setup](#reproduce-the-checked-filter-runs).
The control uses the same simulator, gateway and sidecar as the verified run.

```bash
for mode in control verified; do
    flag=--control
    if [[ "$mode" == verified ]]; then flag=--programs; fi
    for route in python node node-tools; do
        flags=()
        if [[ "$route" != python ]]; then flags+=("--$route"); fi
        report="$D/program-$mode-$route.json"
        python3 "$V/run_filter_lab.py" "$BHMS_SIM_FILTER" "$report" "$flag" "${flags[@]}"
        cmp "$report" "$V/filter-program-$mode-$route.json"
    done
done
python3 -m bhms conformance conformance-device --strict --seed 7 --json "$D/python-server.json"
python3 -m bhms conformance conformance-device --strict --seed 7 \
    --device-command "node $PWD/sdk/typescript/dist/src/testing/conformanceDevice.js" --json "$D/typescript-server.json"
python3 -m bhms conformance conformance-device:unix --strict --seed 7 --json "$D/unix-server.json"
python3 -m bhms conformance gateway --strict --seed 7 --json "$D/gateway.json"
python3 -m pytest -q "$V/test_recorded_evidence.py" "$V/test_filter_lab.py"
```

## Replaying a program after an instrument changes units

A 130 µW source reads 0.13 mW on a revised meter. A program that copies
`"${r.value}"` into a lamp setting expressed in µW then requests 0.13 µW.
The lamp can measure and confirm that output exactly. The experiment
still delivers only one thousandth of the intended power.

[The simulator](run_program_bindings.py) serves 12 meters and 12 lamps
through two Unix socket servers. The test runs once through a Python
gateway and once through a TypeScript gateway. Each gateway has its own
persistent journal and serves authenticated loopback WebSocket clients.

1. An operator reads the descriptions, checks both units and registers
   12 programs. Each reads the reference value, sets the lamp from that
   value and requires the lamp's measured emission to verify the setting.
2. The servers and gateway restart. A scripted agent with read access and
   one digest-specific grant per program runs each through
   `bhms_run_program`. The agent has no direct action scopes.
3. The stack restarts again. Device IDs stay fixed. Four meters now report
   milliwatts. Four lamps now take nanowatts. The remaining four pairs
   keep their descriptions. The agent retrieves the original operations
   by key and requests new runs with distinct keys.
4. The fixture compares the program results with the physical output
   simulated in microwatts and counts acquisitions. Replays must not
   sample a meter or operate a lamp.

| Fresh runs per gateway | Completed with target power | Completed with wrong power | Refused before sampling |
| --- | ---: | ---: | ---: |
| Original behavior · [Python](program-description-control-python.json), [TypeScript](program-description-control-node.json) | 4 | 8 | 0 |
| Reviewed descriptions · [Python](program-description-reviewed-python.json), [TypeScript](program-description-reviewed-node.json) | 4 | 0 | 8 |
| Current validation without pins · [Python](program-description-checked-python.json), [TypeScript](program-description-checked-node.json) | 4 | 0 | 8 |

The original control was recorded before direct unit validation. Both gateways
reproduced its results before the change. All eight wrong outputs were
marked verified. At station 01 the meter returned 0.13 mW and the lamp
confirmed 0.13 µW. At station 02 the meter returned 140 µW and the lamp
confirmed 140 nW. Every numeric setting remained within bounds. Simply
requiring verification on the lamp could not catch the unit mismatch.

### What changed

Programs written for `2027-01-15` can include a
[descriptionDigests map](../../../spec/bhms/08-programs.md#reviewed-device-descriptions)
with the full reviewed digest of every explicitly addressed device.
The map changes the program digest. Use the descriptions served under the
intended caller's bounds. For pinned programs, validation, registration
and new runs refuse a changed description with `STALE` and the current
digest. The old operation key still returns the original result. The
[conformance probe](../../../sdk/python/src/bhms/conformance/checks/programs.py)
tested all four paths against a changing simulated axis.

Separate [Python](../../../sdk/python/tests/test_program_description_digests.py)
and [TypeScript](../../../sdk/typescript/test/programs.test.ts) tests
change a description during an acquisition. Neither a read nor a wait
can pass that result to the following command. In a second test both
SDKs originally called a simulated balance after its description changed
during a shared bus wait. The [Python](../../../sdk/python/tests/test_bus_dispatch.py)
and [TypeScript](../../../sdk/typescript/test/bus_dispatch.test.ts) executors
now check again immediately before the handler. For a direct command
and a program child, both recorded `STALE`, `effect: "none"` and
`mayHaveActed: false`. No handler ran.

A description digest does not attest to a physical device's identity.
Replacements advertising identical descriptions, unreported calibration
changes and incorrect units in an original program still need independent
checks. This trial models declared changes to the instruments. A name or
documentation change also changes the full digest and requires review.

### Checking that the suite detects incorrect behavior

We also ran the two program checks against all 23
[deliberately faulty servers](../../../sdk/python/src/bhms/testing/broken_devices.py).
Four altered replies caused the program checks themselves to fail.

| Fault | How the check detected it |
| --- | --- |
| A replay is reported as a new operation | The reviewed program check requires the old operation ID and the replay flag. |
| The published description digest is wrong | Registration rejected the digest just returned by the server. |
| A failed measurement is reported as verified | The verified step check expects a failed program after the simulated position sensor disagrees. |
| The error omits `mayHaveActed` | Both checks require an explicit false value for a refusal before dispatch. |

The [regression tests](../../../sdk/python/tests/test_conformance_runner.py)
check the exact set of failures for each defective server. The focused
test now runs the new checks for these four cases by default. The slow
test also runs the other applicable checks. A new detection changes the
expected set and needs investigation, just as a missed detection does.

The full run also reproduced two catalog faults. A server returning a
successful page for the wrong search cursor failed both catalog filtering
and registry search. A refusal without `mayHaveActed` failed the catalog
check. We added these detections to the expected failure sets. Every
previously required detection remains in the test. The final focused run
took 5.24 seconds and the full run took 125.81 seconds. Both passed with
exactly the expected failures on all 23 fixtures. The separate slow
documentation test passed the Python and TypeScript conformance examples.

One [fixture](../../../sdk/python/src/bhms/testing/broken_devices.py) was
meant to delay a stop by three seconds while a lease was active. It counted
acquisitions but never removed expired, released or revoked leases.
[Stopping after release](../../../sdk/python/tests/test_conformance_device.py)
timed out at two seconds. The fixture now queries the simulated lease
manager. In one local run, a stop during a lease took 3,003 ms and revoked
the lease. Stops after release, expiry and revocation took under 1 ms each.
These times measure an injected delay on a local simulator. They say
nothing about mechanical stopping time.

To run all the deliberately faulty servers with a focused check followed
by every applicable check, use the same Python test environment as the
[full run](#reproduce-from-the-repository-root).

```bash
(cd sdk/python && python3 -m pytest -q -m "" tests/test_conformance_runner.py tests/test_conformance_device.py -k 'every_broken_server or delayed_stop_fixture')
```

### Reproduce the unit change trial

Run from the repository root with the Python SDK test dependencies,
the TypeScript SDK dependencies and Node 24. Each run uses fresh local
state, disposable principals and simulated equipment. The current code
reproduces the reviewed and checked rows. The original control remains
available for offline comparison. `--control` omits the description pins
and exercises the current unit checks.

```bash
set -euo pipefail
V=docs/validation/2026-12-12-bhms
D="$(mktemp -d)"
export BHMS_STATE_DIR="$D/state" PYTHONPATH="$PWD/sdk/python/src:$PWD"
(cd sdk/typescript && npm run build)
for route in python node; do
    flags=()
    if [[ "$route" == node ]]; then flags+=(--node); fi
    for mode in reviewed checked; do
        opts=("${flags[@]}")
        if [[ "$mode" == checked ]]; then opts+=(--control); fi
        out="program-description-$mode-$route.json"
        python3 "$V/run_program_bindings.py" "$D/$out" "${opts[@]}"
        cmp "$D/$out" "$V/$out"
    done
done
(cd sdk/python && python3 -m pytest -q tests/test_program_description_digests.py tests/test_bus_dispatch.py)
(cd sdk/typescript && node --test dist/test/programs.test.js dist/test/bus_dispatch.test.js)
python3 -m pytest -q "$V/test_recorded_evidence.py"
```

## Integrating light with Modbus TCP

A [24-device experiment](run_modbus_lab.py) asked each of twelve optical
stations to report a photon count at a specified exposure. Each station
had a timer and an independent counter. The timers shared one simulated
Modbus TCP endpoint with twelve unit IDs on loopback. A separate BHMS
server hosted the counters. The controller discovered the devices by
capability, described them, leased the timer resources and submitted
twelve programs. Each program pinned both descriptions, set one timer
and then took a fresh reading. The controller repeated every operation
key, checked the result and released the lease.

A timer tick is 0.5 ms. The counter integrates 50 simulated photons per
tick. A 10 ms exposure should yield 1,000 photons. The simulator logged
every write and every sample independently of the operation results.
The controller had no access to those logs or to the schedule of faults.
This was a scripted agent using public BHMS tools. No real equipment,
external model or light source was used.

### What happened at each station

| Timer behavior | Original SimLab adapter | Revised adapter |
| --- | --- | --- |
| Accepted 20 ticks | 1,000 photons | 1,000 photons |
| Returned 21 or 19 ticks after acknowledging 20 | 1,050 or 950 photons under the 10 ms label | Both failed before sampling. The timer may have changed. |
| Asked for 10.25 ms | Rounded to 10 ms and acquired 1,000 photons | Refused before any write or acquisition |
| Wrong echoed value, address, transaction ID or readback function | All four triggered acquisitions | All four outcomes were uncertain and no sample was acquired. |
| Explicit write refusal | Failed without a sample | Failed without a sample |
| Lost the reply after setting 20, 19 or 16 ticks | No samples. Reconciliation marked 20 and 19 complete. | No samples. Only 20 settled on exact readback. |

The old adapter accepted a difference up to and including one whole
register count. It also rounded an unrepresentable exposure and masked
out-of-range words to 16 bits. A matching reply confirmed too little
about which register was addressed. The original
[Python](modbus-original-python.json) and [TypeScript](modbus-original-node.json)
gateway runs took eight samples each. Three used the wrong exposure.
The revised [Python](modbus-exact-python.json) and
[TypeScript](modbus-exact-node.json) runs took only the one valid sample.

We used the same current gateways and agent tools for both versions.
The original adapter came from `3494473`. The Python and TypeScript tool
hosts reproduced the same records through both gateways, with the
original adapter, the revised SimLab wrapper and the standalone SDK
adapter. Two more runs used the Python gateway's TOML configuration to
mount all twelve units in process. Their records matched the Python
gateway results. No retry duplicated a register write or exposure.
No grant remained active on the gateway or the timer servers.

### Semantics and limits

The [SDK driver](../../../sdk/python/src/bhms/drivers/modbus_tcp.py)
publishes the increment as `multipleOf`. It rejects unrepresentable
bounds and ambiguous mappings. It checks TCP transaction and unit IDs,
function, lengths, write echo and exact readback. A timeout or malformed
reply discards the connection. The next read opens a fresh connection.
A driver waiting on a connection rechecks whether dispatch is still
allowed before writing.

The trial enabled optional readback reconciliation. Three incorrect
acknowledgments were followed by a valid independent register read of
20. The corresponding actions could then settle as completed with
**unverified** effects. A perpetually wrong readback function kept the
fourth action unknown. Readback cannot prove who set the value or that
the physical exposure occurred. The interrupted programs never resumed
sampling. A separate sensor is needed to verify the physical result.

The [driver tests](../../../sdk/python/tests/test_modbus_tcp.py) exercise
reconnection, lease release during a blocked read, read-only operation,
signed conversion, sentinel values and recovery after restart. Recovery
of a pinned action requires the same description and an exact value.
Changing the address or count offset prevented recovery. An unpinned
action stayed unknown after restart. A gateway restart followed by a
same-key retry returned the original result with one write in total.

Two additional checks caught faults during setup and restart. With a scale
of 0.1, a minimum computed as `0.1 + 0.2` could be encoded as three ticks,
but the returned 0.3 was below that minimum. Bounds must now survive
conversion to a register and back exactly. Reusing a loaded gateway
configuration also reused a closed TCP link. The connector now opens a
new server session for that case. Both a fresh configuration and a reused
one returned the second sensor value after restart.

The [pymodbus simulator](../../../simlab/src/simlab/instruments/modbus_thermal.py)
also needed to return its last command tag when forming a single-register
write reply. It previously returned zero for every tag. The existing
SimLab test of interrupted writes and command attribution now passes.

The [commissioning example](../../bhms/guides/wrap-an-instrument.md#modbus-tcp)
requires an assigned IP address, unit ID and reviewed register profile.
There is no network search, proof of hardware identity or inference of
a vendor's register map. A replacement on the same endpoint with the
same profile cannot be detected by this binding alone. Multiword values,
shared serial lines and non-idempotent commands need separate adapters.

### Caller metadata during the SimLab run

Two broader SimLab checks expected a refusal when a request supplied an
unqualified caller field. The reference dispatcher previously allowed
the operation under the actual caller. The result established a mismatch
with the simulator's refusal rule. It did not establish any change of
authority. The [reference SDK behavior](../../../spec/bhms/03-lifecycle.md#32-_meta)
now returns `INVALID_ARGUMENT` for bare `principal` or `scopes` metadata.
Use application-prefixed metadata for unrelated fields. These checks
run independently of the register tests.

The strict `lifecycle.meta-keys` and traffic observation checks passed
on the Python and TypeScript servers and both gateways at seed 7. The
filtered runs returned status 3 because other mandatory checks were
outside the selection. They do not change the full requirement ledger.

### Reproduce the register trial

Use Bash at the repository root with the SDK and SimLab test dependencies,
the TypeScript dependencies and Node 24. The original adapter uses
pymodbus 3.8.6. The new SDK adapter uses the standard library and can
also be tested alone with `python3 -m pytest -q sdk/python/tests/test_modbus_tcp.py`.
All 59 tests passed both from source and with the SDK installed from a
locally built wheel in a separate directory. Each comparison below uses
disposable local state. Warnings about lost
replies are expected.

```bash
set -euo pipefail
V=docs/validation/2026-12-12-bhms
D=$(mktemp -d)
export BHMS_STATE_DIR="$D/state" PYTHONPATH="$PWD/sdk/python/src:$PWD/simlab/src:$PWD"
unset BHMS_GATEWAY_STATE_DIR BHMS_TOKEN
(cd sdk/typescript && npm run build)
mkdir "$D/old"
git archive 3494473 simlab/src/simlab | tar -x -C "$D/old"
for gateway in python node; do
    gw=()
    if [[ $gateway == node ]]; then gw+=(--node); fi
    for agent in python node; do
        opts=("${gw[@]}")
        if [[ $agent == node ]]; then opts+=(--node-tools); fi
        out="$D/$gateway-$agent"
        PYTHONPATH="$D/old/simlab/src:$PYTHONPATH" python3 "$V/run_modbus_lab.py" \
          "$out-old.json" --simlab --expect-original "${opts[@]}"
        cmp "$out-old.json" "$V/modbus-original-$gateway.json"
        python3 "$V/run_modbus_lab.py" "$out.json" "${opts[@]}"
        python3 "$V/run_modbus_lab.py" "$out-sim.json" --simlab "${opts[@]}"
        cmp "$out.json" "$V/modbus-exact-$gateway.json"
        cmp "$out.json" "$out-sim.json"
        if [[ $gateway == python ]]; then
            python3 "$V/run_modbus_lab.py" "$out-config.json" --configured "${opts[@]}"
            cmp "$out-config.json" "$out.json"
        fi
    done
done
python3 -m pytest -q sdk/python/tests/test_modbus_tcp.py
python3 -m pytest -q simlab/tests/test_modbus_adapter.py simlab/tests/test_judge_round2.py -k modbus
python3 -m pytest -q "$V/test_recorded_evidence.py" -k modbus
```


## Calibrating instruments in different units

A [scripted agent](run_unit_lab.py) matched 16 sources to 16 references
and checked each result with an independent meter. All 48 instruments
were simulated. The agent used the public grammar, discovered the
instruments by capability, read their descriptions and acquired the
16 source resources under one lease. It built one program per station,
pinned all three descriptions and requested measured completion of each
setting. It had read, lease, program and source-setting permissions.
The fault schedule and instrument logs were private to the simulator.

Each program first tried to copy the raw value into a different unit.
All 16 programs were refused with `UNIT_MISMATCH` before acquisition,
including for pairs of compatible units. The agent then submitted a
new program with an explicit [conversion step](../../../spec/bhms/08-programs.md#units-across-instruments).
The independent meter used a separate rational scale and offset supplied
by the simulator. It returned readings in the original reference unit.
A final assertion compared the measurement with the original sample.

| Stations | Observed behavior |
| --- | --- |
| Ten valid pairs | The source and independent meter agreed. Examples include 0.13 mW to 130 µW, 32 °F to 0 °C, 25 °C to 77 °F and 20% to 0.2. |
| Over the source limit | 0.8 mW converted to 800 µW. The 200 µW maximum prevented a write. |
| Stale and invalid references | Both stopped during conversion with `STALE`. Neither issued a command. |
| Incorrect source feedback | A request for 160 µW yielded 161 µW. The child failed with `UNVERIFIED` before sampling the meter. |
| Independent meter discrepancy | The source confirmed 170 µW. The external meter read 1.17 mW instead of 0.17 mW. The assertion failed with `STALE` while the action effect remained verified. |
| Incompatible dimensions | The millisecond to volt conversion was refused before any acquisition. |

The four combinations of Python and TypeScript tool hosts and gateways
produced [the same report](calibration-units.json). Each run made 15
reference acquisitions, issued 12 commands, acquired 12 feedback readings
and sampled 11 independent meters. Repeating each admitted key returned
the original operation without repeating work. No leases remained on the
gateway or instruments. Python device servers used Unix sockets and the
agent used authenticated WebSocket on loopback.

### What the checks cover

The [Python](../../../sdk/python/src/bhms/runtime/programs.py) and
[TypeScript](../../../sdk/typescript/src/server/programs.ts) validators
track units declared on direct numeric references, including saved
measurements, action results and the converted number. A compatible
unit still needs explicit conversion. For `let.convertTo`, supply the
whole observation so the executor can check quality and the actual unit.
The [guide](../../bhms/guides/programs.md#convert-a-measurement-before-passing-it-on)
includes an executable example. The eight core tools use 1,494 tokens
with `o200k_base`. The on-demand grammar took 597 tokens at that revision. The Python
bridge now returns the complete grammar in a separate text block on
malformed programs, avoiding truncation inside the bounded error hint.
The agent checks now detect both an omitted conversion rule and a
truncated text block even if the structured copy is complete. The test
fixture for a false completion now changes only operation responses.
Previously it could also rewrite a word in the grammar.

The original TypeScript converter produced 130.00000000000003 µW for
0.13 mW and 5.68 × 10⁻¹⁴ °C at 32 °F. A valid setpoint could therefore
exceed an exact upper bound. For fixed registry pairs, the SDKs now use
rational arithmetic and round once. The [comparison](check_unit_conversions.py)
tested 15 inputs for each of 766 compatible ordered pairs among 140 units.
All 11,490 results matched, including refusals for overflow and nonzero
values that would round to zero. This comparison tests agreement between
SDKs that share a unit registry. The ten station fixtures test separately
specified conversion factors.

A successful conversion establishes no new evidence about the measurement
time or instrument identity. Arbitrary formulas, vendor-defined units,
coordinate transforms and calibration errors still require independent
review. The direct reference rule starts at v0.4. Revalidate old programs
before reuse and pin reviewed descriptions when the contract matters.
A verified action alone does not establish a successful experiment.

### Reproduce the calibration trial

Run from the repository root with Bash, the Python SDK test dependencies,
the TypeScript SDK dependencies and Node 24.

```bash
set -euo pipefail
V=docs/validation/2026-12-12-bhms
outdir=$(mktemp -d)
export PYTHONPATH="$PWD/sdk/python/src:$PWD" BHMS_STATE_DIR="$outdir/state"
unset BHMS_GATEWAY_STATE_DIR BHMS_TOKEN
(cd sdk/typescript && npm run build)
for gateway in python node; do
    flags=()
    if [[ $gateway == node ]]; then flags+=(--node); fi
    for tools in python node; do
        opts=("${flags[@]}")
        if [[ $tools == node ]]; then opts+=(--node-tools); fi
        out="$outdir/$gateway-$tools.json"
        python3 "$V/run_unit_lab.py" "$out" "${opts[@]}"
        cmp "$out" "$V/calibration-units.json"
    done
    for mode in reviewed checked; do
        opts=("${flags[@]}")
        if [[ $mode == checked ]]; then opts+=(--control); fi
        name="program-description-$mode-$gateway.json"
        python3 "$V/run_program_bindings.py" "$outdir/$name" "${opts[@]}"
        cmp "$outdir/$name" "$V/$name"
    done
done
python3 "$V/check_unit_conversions.py"
python3 -m pytest -q sdk/python/tests/test_program_units.py sdk/python/tests/test_units.py
(cd sdk/typescript && node --test dist/test/programs.test.js dist/test/unit_conversion.test.js)
```

### Can a local model write the program?

A [local model](run_unit_agent.py) received one request at a time. For
example, “At station s00, use a BHMS program to measure the reference once
and report it in microwatts.” The same 48 simulated devices were available.
The model had to discover the device ID and property, propose an inline
program and submit it through the Python tool host. The host held only
`read` and `programs:run`. Each trial used a new gateway and instrument
state. We tested Python and Node gateways with one request per station
and condition. The other two tasks requested degrees Celsius and degrees
Fahrenheit.

The host required discovery and description of the correct device,
one fresh read, one explicit conversion to the requested unit and an
output referencing the converted number. It withheld other proposals
without rewriting tool arguments. It supplied the final report from
a completed operation. The simulator separately checked the expected
result and the exact device call count. A model's answer alone could
never earn credit. The [trial records](unit-agent.json) include
unsuccessful proposals and the simulator traces.

| Cumulative help supplied by the host | Python verified | Node verified |
| --- | ---: | ---: |
| Default tool instructions | 0/3 | 0/3 |
| Describe the two steps and call fields in words | 0/3 | 0/3 |
| After an empty search, suggest a text query using the station and role | 0/3 | 0/3 |
| Include a worked length example and a small unit glossary | 1/3 | 1/3 |
| Name the requested unit code when a two-step proposal has the wrong conversion | 1/3 | 1/3 |
| Explain why chaining two conversions fails | 2/3 | 2/3 |

In the 36 trials, eight programs completed. Each took one sample and
returned the correct value. Fourteen trials stopped incomplete and
fourteen stopped with an invalid model response. None of these 28
trials took a sample. A guessed `measurement.*` filter often yielded
an empty page. Some later proposals lacked a fresh read or used
unregistered unit codes.

The length example enabled 32 °F to 0 °C. For 25 °C to Fahrenheit the
model tried converting the observation to Celsius and then converting
the resulting number to Fahrenheit. Its program had three steps, so
feedback specific to a two-step proposal never fired. When told that
only an observation carries unit and quality, the model removed the
first conversion and returned 77 °F on both gateways.

The microwatt request succeeded in an [earlier trial](unit-agent-pilot.json)
with the length example and seed 7. It returned 130 µW. In the later
matrix that condition stopped with an invalid model response on both
gateways. Fixing the seed did not reproduce the model decisions.
[Replaying the tool calls](replay_unit_agent.py) from all 39 trials
on **each** gateway reproduced the host decisions, measurements and
reports without model inference. Both gateways independently rejected
all 17 chained conversion proposals during validation.

This is a test of assisted program construction on three fixed tasks.
The example and feedback were developed after observing earlier attempts
on these tasks. We used one small model and one seed. These counts do
not estimate the success rate on unseen requests or autonomous control
of the 16 sources.

After the calibration setup above, run with the pinned
`qwen3:4b-instruct-2507-q4_K_M` already installed on local Ollama.
The runner checks the model digest and does not pull models. Allow up
to 12 tools and three answer corrections per trial. Model responses
can vary across runs. The offline check verifies the saved evidence.

```bash
python3 "$V/run_unit_agent.py" "$outdir/model-trials.json" --matrix
python3 "$V/replay_unit_agent.py"
python3 -m pytest -q "$V/test_recorded_evidence.py" -k local_model_calibration
```

## Choosing measurements in a changing lab

The [earlier local trials](#can-a-local-model-write-the-program) asked the
model to write inline BHMS JSON. The next experiment split the work.
A local Qwen model chose the device, property and destination unit for
each measurement. The Python [measurement catalog](../../../sdk/python/src/bhms/client/measurements.py)
checked the selection against the devices’ descriptions and constructed
an ordinary v0.4 program. This design gives the same selection interface
to other model providers. The [guide](../../bhms/guides/programs.md#build-a-measurement-program-from-a-selection)
runs a two-unit measurement without any model dependency.

The host reviewed each proposal against an independent task policy.
It pinned the approved descriptions, issued a fresh challenge per
distinct read, checked the plan digest returned by `programs/validate`
and used a keyed run. It accepted a report only from a completed operation
with matching observations and conversions. The principal had `read` and
`programs:run` on a temporary gateway. All device servers were simulators.
The adapter sent the task and catalog to the local model. It sent no
expected readings or approved selection.

### The effect of catalog order

The [controller](run_measurement_agent.py) discovered all 48 numeric
channels through eight pages of six devices. In the first condition it
presented them in list order. In the second it used the words of the
request in `bhms_find`, followed all matching device pages and moved
the returned devices to the front in rank order. Every other channel
remained available. A separate model call selected from the full catalog
on each task. The model, seed 7 and task wording were the same.

| Outcome per gateway | List order | Ranked order |
| --- | ---: | ---: |
| Valid requests completed | 9 of 12 | 12 of 12 |
| Valid requests withheld for wrong device role | 3 | 0 |
| Invalid or stale acquisitions rejected | 3 | 3 |
| Unsupported or ambiguous requests with no acquisition | 4 | 4 |

The records for [Python list order](measurement-listed-python.json) and
[Node list order](measurement-listed-node.json) show the same three
errors. The model chose a meter instead of the requested reference for
duration, current and one dual-unit temperature request. For
[Python ranked](measurement-ranked-python.json) and
[Node ranked](measurement-ranked-node.json), it selected the reference
on all three. The 25 °C and 77 °F outputs came from one sample. A request
for voltage and current used two instruments. Retrying the original key
replayed every admitted program without another sample.

A valid selection alone is insufficient. When asked for a reference in
microwatts with no station name the model guessed in both conditions.
In list order it also proposed a reading for a request to change a
setting. The independent policy withheld those proposals. An incompatible
request led to an invalid selection in list order and an abstention in
ranked order. A program with a valid voltage sample followed by an invalid
power sample failed with `STALE`. The host released no partial result.
Repeated runs with one model and seed are limited evidence. The results
do not demonstrate autonomous interpretation of arbitrary user requests.

### A port selected by a live reading

A [second controller](run_measurement_splitters.py) used 32 optical
stations. Each station had an input meter, a two-channel output meter
and a selector. Device identifiers changed with the simulator seed.
The host used a station tag and the advertised splitter capabilities
to identify the selector and the two authorized meters. It read the
selected port between station revision reads, then asked the model to
select input and output channels in microwatts. Three ranked pages
supplied the candidate descriptions. The application compared the
proposal with the requested station, the measured port and the catalog
digests. It checked the revision and port again immediately before the
program and after acquisition. The host computed the percentage from
the resulting pair.

Both gateways agreed on [all 18 trials](measurement-splitters.json).
A second run with local inference reproduced the records of all 38
ranked selection trials and all 18 splitter trials. Two splitter trials
ended during the first selector read, before any model request.

| Situation | Trials per gateway | Outcome |
| --- | ---: | --- |
| Stable station | 4 | Yew 65%, Cherry 60%, Walnut 80%, Fir 40%. |
| Port changed during its read or after planning | 2 | Stopped before sampling either power meter. |
| Power changed after the input reading | 2 | Both programs completed. The host discarded both pairs. |
| Invalid input power | 1 | The program failed before the output meter was sampled. |

At Fir, power fell from 220 to 110 mW and recovered before the last
check. The input meter read 220 mW and the output meter read 44 mW.
The pair implied 20% transmission. Stable operation gave 40%. The
revision advanced from `r0` to `r2` even though the selector and final
input setting matched their original values. A trusted station revision
that covers every relevant change is essential. A reused setting label
can miss the excursion. These checks do not make samples simultaneous.

### Paging failures

The Python and TypeScript bridges previously treated an empty initial
device page as a search miss even when the peer returned a continuation.
Both now preserve the cursor and omit the misleading fallback. Their
host options `catalog_page_size` and `catalogPageSize` independently bound
the number of devices and programs by requesting smaller pages. The
client iterators stop with `STALE` before yielding a page with an already
seen cursor. Before the fix they would accept a cycle such as A, B, A.
The [Python](../../../sdk/python/tests/test_catalog_search.py) and
[TypeScript](../../../sdk/typescript/test/catalog_search.test.ts) tests
exercise these conditions, including an empty page followed by a match.

### Reproduce channel selection

Use Bash from the repository root, the Python SDK test dependencies,
Node 24 and the TypeScript dependencies. The commands below replay the
stored selections and exercise both live simulator gateways. Invalid
model replies are recorded only by outcome. Replay skips inference and
cannot reproduce a model's decision to abstain or emit an invalid reply.

```bash
set -euo pipefail
V=docs/validation/2026-12-12-bhms
outdir=$(mktemp -d)
export PYTHONPATH="$PWD/sdk/python/src:$PWD" BHMS_STATE_DIR="$outdir/state"
unset BHMS_GATEWAY_STATE_DIR BHMS_TOKEN
(cd sdk/typescript && npm run build)
for g in python node; do
    opts=()
    if [[ $g == node ]]; then opts+=(--node); fi
    for method in listed ranked; do
        if [[ $method == ranked ]]; then opts+=(--ranked); fi
        python3 "$V/run_measurement_agent.py" "$outdir/$method-$g.json" "${opts[@]}" \
            --replay "$V/measurement-$method-$g.json"
    done
done
python3 "$V/run_measurement_splitters.py" "$outdir/split.json" --replay "$V/measurement-splitters.json"
python3 -m pytest -q sdk/python/tests/test_{measurements,ollama_tools,agent_registry,catalog_search}.py
(cd sdk/typescript && node --test dist/test/{agent_registry,catalog_search}.test.js)
python3 -m pytest -q "$V/test_recorded_evidence.py" -k 'channel_selections or selected_ports'
```

To repeat inference, omit the `--replay` arguments and their file names.
Both runners require the pinned `qwen3:4b-instruct-2507-q4_K_M` model
on local Ollama. Each runner checks the installed digest. Responses can
vary across runs.

## Stopping a rack through mixed gateways

The [simulator](run_stop_fanout.py) calls `bhms_find` through every page,
then calls `bhms_stop` over authenticated loopback WebSockets. It pairs
each Python or TypeScript agent bridge with each Python or TypeScript
gateway. Python instrument servers on Unix sockets record the requested
confirmation waits and count entries into each simulated stop procedure.
An additional Python gateway sits between the two hops in the nested
trial. These are scripted tool calls. No physical instruments were used.

### What failed

- In the [48-device control](stop-fanout-control.json) all four combinations
  sent a 5,000 ms wait to each of four instrument servers. Three servers
  rejected it before dispatch. Only 12 procedures ran. Both bridges also
  called a fully confirmed two-device stop incomplete when the agent had
  named just one member of the pair.
- The [rack control](stop-fanout-rack-control.json) discovered 260 devices.
  A single upstream request exceeded the 256-ID wire limit. Zero stop
  procedures ran.
- With [permission for three devices](stop-fanout-partial-control.json),
  the agent saw three confirmations and **four** procedures ran. The
  instrument server expanded the cascade again under the gateway's wider
  grant. After fixing the single hop, the [two-hop control](stop-fanout-nested-control.json)
  reproduced the extra action on the outer Python gateway. It left IDs
  containing a slash unchanged when rewriting topology edges. Prefixing
  every peer ID preserved the link to the inner gateway.

### What the repeat established

Each row below ran on all four combinations. The [40 saved trials](stop-fanout-matrix.json)
include procedure counts, outcomes, confirmation waits, relevant later
events and agent summaries. A second run produced identical JSON.

| Trial | Callbacks and reports in each run |
| --- | --- |
| Four names across four servers | Eight procedures ran once each. Seven confirmed immediately in the reply and one confirmed later. |
| One coupled pair | Both procedures ran and both confirmations reached the agent. |
| All 48 devices | All 48 procedures ran. The waits were 0, 40, 300 and 5,000 ms. The reply contained 47 confirmations and one pending result. |
| 130 coupled pairs | Two concurrent requests named 256 and 4 devices. All 260 procedures ran once each. |
| One chain of 260 | The agent named one endpoint. The gateway sent 256 seeds and checked all 260 individual confirmations. |
| One permitted namespace | Only the 12 devices in the permitted namespace ran. |
| Missing and contradictory reports | Four procedures ran. Two valid confirmations survived. The two other outcomes were failed with `mayHaveActed: true`. |
| Permission for one pair and one other device | Only the three permitted procedures ran. |
| Same permission with an older peer | The pair stopped. The isolated target returned `UNSUPPORTED` with `mayHaveActed: false`. Its unauthorized neighbor stayed untouched. |
| Same permission across two gateways | The three permitted procedures ran once each and the reply used the complete device paths. |

In each delayed trial the harness held the small server's first carriage
until the initial reply arrived, then released it. Both gateways exposed
`initiated` followed by `confirmed` through `events/read`. Both bridges
recommended `bhms_read`. Python preserves its CLI and MCP convention of
returning a pending outcome without a tool error. TypeScript flags that
same pending outcome as an error. Use the device outcomes and evidence
when deciding whether to resume.

[Forwarding guidance](../../../spec/bhms/07-leases-and-authority.md#forwarding-stops-through-gateways)
describes the optional `io.bhms/stop-scope.v1` capability. The gateway
uses the peer's published topology and current discovery epoch. A
commissioning check still needs to verify the actual couplings, startup
limits, correct upstream gateway identity, independent controls and
physical stop evidence. These trials cover declared symmetric couplings
and a stable catalog. They do not establish bounds for arbitrarily small
message limits, hidden links, a changing topology during dispatch or
real-time response. BHMS-AGT-033 remains an inspection item.

### Repeat the rack trials

From the repository root in the SDK test environment, use Node 24 and
the Python SDK dependencies.

```bash
V=docs/validation/2026-12-12-bhms
outdir=$(mktemp -d)
export PYTHONPATH="$PWD/sdk/python/src:$PWD/simlab/src:$PWD"
(cd sdk/typescript && npm run build)
python3 "$V/run_stop_fanout.py" "$outdir/stops.json" \
    --modes mixed pair all rack chain scoped damaged partial legacy nested
cmp "$V/stop-fanout-matrix.json" "$outdir/stops.json"
python3 -m pytest -q "$V/test_recorded_evidence.py" -k stop_fanout
python3 -m pytest -q sdk/python/tests/test_{gateway_stop,bridge_core,stop_during_sync}.py
(cd sdk/typescript && node --test dist/test/{gateway_journal,agent_preflight,interop-python}.test.js)
```

## Stopping an experiment at the instrument

An operator stopped one meter after the first two readings of a four-meter
experiment. In [all 12 affected runs before the fix](operator-stop-control.json)
both gateways continued, taking **24 extra simulated exposures**. The
[repeat](operator-stop-checked.json) preserved the two readings already
taken in each run and recorded **zero extra exposures**. This held even
when the operator stopped a meter that had already finished its work.

The [simulator](run_operator_stop.py) connects a scripted agent through
`AgentBridge` to either a commissioned Python gateway or a managed TypeScript
gateway. Two Python and two TypeScript servers run on loopback with TLS
and temporary credentials. The agent can read and run only the reviewed
[photometry program](run_program_lab.py). An independent client with only
`stop:meter` contacts one server directly. Each instrument counts its own
exposures. The simulator also counts calls to its stop procedure.

In each run the agent discovers all four meters and starts a resumable
program. It obtains the dark and blank readings in parallel. The harness
waits for the join at step five. The next part checks the signal and takes
the sample and control readings in parallel. For the live and downtime
trials, the operator selects the sample, the control or the dark meter.
For downtime, the harness kills the gateway process before the stop and
restarts it with the same durable state afterward.

| Operator timing | Runs | Result after the fix | Exposures per run |
| --- | ---: | --- | --- |
| During the pause, gateway online | 6 | Parent canceled with a stop entry in its history | One dark and one blank |
| During the pause, gateway down | 6 | Recovery refused. Parent failed with `INTERNAL` and `mayHaveActed: true` | One dark and one blank |
| Before admission, followed by a restart at the pause | 2 | Program resumed and completed all 11 steps | One per meter |

The first two groups kept two completed children and returned no measurement
result. In the second group the retained events show the interruption.
The original parent has no live stop entry. The two controls returned
5, 405, 255 and 105 lx for dark, blank, sample and control respectively.
Retrying the same key returned the original operation without another
exposure in every trial.

The sample and control meters confirmed the request and each received
exactly one stop callback when targeted. The dark meter has no stop
procedure. It returned `unsupported` and received no callback. The gateway
still suppressed later steps on other meters. A canceled program alone
cannot establish a physical stop.

### Losing a participating meter

In a separate [control run](operator-link-control.json) after the first
stop fix, the harness disconnected the dark meter or reported its
replacement at the join. The commissioned Python gateway still completed
both programs. The managed TypeScript gateway already interrupted them.
The [four repeated cases](operator-link-checked.json) all canceled at
step five with two completed children. No operator issued a stop.
A [separate TypeScript test](../../../sdk/typescript/test/gateway_program_recovery.test.ts)
also reproduced a missed interruption when the host supplied its own
client. The gateway now marks those devices offline if its live event
subscription ends unexpectedly.

### How the gateways decide

Both gateways interrupt a program on a live stop request for a participating
instrument. On restart they check retained events since admission across
all pages before dispatching again. The [program rules](../../../spec/bhms/08-programs.md)
and [event definition](../../../spec/bhms/09-events-and-streams.md) distinguish
a new request from its later marked outcome. An unmarked terminal event can
be the first notice of a stop and is treated conservatively. An older peer
may therefore interrupt a later run with a delayed, unmarked confirmation.

Additional checks cover a relevant stop behind 101 unrelated events, a
late marked outcome, a stop without a device ID and a separate connection
that must remain usable. The [Python continuity tests](../../../sdk/python/tests/test_program_continuity.py)
also inject a simulated Compact `STOP_ACK` with token zero. The coordinator
suppresses the next action, read and cleanup without sending a second
stop to the endpoint. A [pending write](../../../sdk/python/tests/test_stop_during_sync.py)
cannot pass a stop observed while it waits for persistence. That write
was rejected before admission. A fresh request with its key can still run,
unlike a retry of an already admitted program. A lease spanning
two instruments is released on both, while an unrelated lease survives
([Python](../../../sdk/python/tests/test_gateway_stop.py),
[TypeScript](../../../sdk/typescript/test/gateway_journal.test.ts)).

These trials rely on the gateway receiving the event, detecting a broken
connection or reading retained history. They cannot establish what happens
between a physical intervention and its first observable indication.
An action already delivered can still have an effect. Equipment without
usable events needs independent monitoring. The experiment measures
software behavior in simulators and places no bound on hardware response.

### Repeat the operator trials

From the repository root with the SDK test dependencies and Node 24, run

```bash
V=docs/validation/2026-12-12-bhms
outdir=$(mktemp -d)
export PYTHONPATH="$PWD/sdk/python/src:$PWD/simlab/src:$PWD"
(cd sdk/typescript && npm run build)
python3 "$V/run_operator_stop.py" "$outdir/stops.json"
python3 "$V/run_operator_stop.py" "$outdir/links.json" --links
cmp "$V/operator-stop-checked.json" "$outdir/stops.json"
cmp "$V/operator-link-checked.json" "$outdir/links.json"
python3 -m pytest -q "$V/test_recorded_evidence.py" -k interrupted_photometry
python3 -m pytest -q sdk/python/tests/test_{program_continuity,stop_during_sync,gateway_stop,server_stop}.py
(cd sdk/typescript && node --test dist/test/{gateway_program_recovery,gateway_journal}.test.js)
```

## Recovering a program through two gateways

**A failed experiment can still consume a sample.** In two runs, the lab
gateway sent a sample command before discovering that the control meter
was unavailable. The sample counter advanced, the control counter stayed
at zero and the agent saw `failed`. Inspecting the parent state alone
would have missed both exposures.

The [relay simulator](run_relay_lab.py) and its [Node host](serve_relay_lab.mjs)
place a rack gateway between the [photometry program](run_program_lab.py)
and five simulated meters. The lab gateway runs in a separate process.
Both gateways have independent durable state. The local WebSocket connections
use disposable credentials. The instrument operator can only stop the meter.
A scripted agent with `read` and a grant for one program digest discovers
the exact five paths through `bhms_find` and starts the experiment through
`bhms_run_program`. All readings and exposure counts come from simulators.

The program depends on four meters. The fifth is a spare. The intervention
occurs at the parallel join after one dark and one blank exposure, with
five steps complete. The harness can kill the lab process alone or both
processes, keeping the instrument servers running. A direct stop on the
control meter runs its simulated shutter callback once. For a retention
fault the harness deliberately prunes that meter's event log, including
the stop. A quiet meter sends no new event after the rack connects and
before the interruption. Other trials send a diagnostic before admission
so the rack already has a cursor from live traffic.

### Results by intervention

Each group covers Python and managed TypeScript lab gateways paired with
three rack configurations. The rack uses Python with fixed connections,
TypeScript with `manage` or TypeScript with a host-supplied `mountClient`.
The automatic reconnect case excludes the host-supplied client because
its host owns reconnection. Each baseline and repeat used the same cases.

| Intervention after the join | Runs | Extra exposures before | Extra exposures after |
| --- | ---: | ---: | ---: |
| Dark meter disconnects while both gateways remain online | 6 | 12 | 0 |
| Dark meter disconnects and returns while the lab is down | 4 | 8 | 0 |
| Operator stops the control meter with both gateways online | 6 | 0 | 0 |
| Operator stops the control meter while both gateways are down | 6 | 4 | 0 |
| Same stop during downtime, control history pruned | 6 | 9 | 0 |
| Same stop on a quiet control meter | 6 | 8 | 0 |
| Same stop on a quiet meter, control history pruned | 6 | 9 | 0 |
| Dark meter reports a new epoch over the same connection | 6 | 12 | 0 |
| Dark meter reports a new epoch while the lab is down | 6 | 12 | 0 |
| **Total for affected programs** | **52** | **74** | **0** |

The first seven rows use the [original 58 trials](relay-control.json)
and [checked trials](relay-checked.json). The last two use a separate
[18-trial epoch control](relay-epoch-control.json) recorded after the
disconnect and stop changes, followed by the [epoch repeat](relay-epoch-checked.json).
The epoch trials inject a `device.epoch` event with a new persistent boot
number. The separate Compact test below restarts a compiled board simulator.

The remaining **24 controls** all completed with exactly four exposures.
They cover a clean restart of both gateways, a spare disconnect, missing
spare history and a spare epoch change. The meters returned 5, 405, 255
and 105 lx respectively for dark, blank, sample and control. The spare
was never exposed. All 76 checked runs returned the same operation ID
on retry with no change to any exposure counter.

After the changes, 18 affected live programs were canceled. The 34 affected
programs interrupted during downtime failed at recovery with `INTERNAL`
under BHMS-PRG-017. All 52 retained exactly two completed children at
step five and returned no measurement result. A stop, lost connection,
epoch change or missing history on an instrument already used by a program
can invalidate subsequent steps on other instruments.

### What crossed the gateway boundary

- A rack can stay reachable while one of its devices becomes unavailable.
  Both coordinators now check the participating device IDs on live events
  and when checking retained events across pages. A later online status
  cannot restore the interrupted sequence.
- Python fixed mounts previously waited for an event before saving a cursor.
  A durable TypeScript gateway using `mountClient` previously opened a fresh
  subscription without recovering missed events. Both now save a baseline
  and read retained history on reconnection. Reading a short page allows
  the relay to subscribe from that cursor even while new events arrive.
- The local `gap` flag can be false after an upstream gap. Both relays now
  identify affected instruments through `device.fault` records with code
  `UPSTREAM_EVENTS_GAP`. A generic diagnostic does not invalidate the run.
  The TypeScript managed connection also suspends a peer that lost history.
  The Python coordinator now checks the status of each required instrument
  before resuming across a reachable relay.
- The [Python tests](../../../sdk/python/tests/test_program_continuity.py)
  and [TypeScript tests](../../../sdk/typescript/test/gateway_program_recovery.test.ts)
  repeat the relay restart, including a stop after 251 diagnostics and a
  source that generates telemetry on every history read. The stop appears
  once in the receiving journal. The [mixed cell test](../../../sdk/python/tests/test_e2e_chaos_and_edge_cases.py)
  uses the compiled C bench simulator. With the board still connected, a
  restarted gateway completes both level commands. When the board also
  restarts, its offline and epoch records prevent the second command.

The experiment covers observable events and explicitly missing history.
It cannot detect a physical change that the device never reports, or
recover a missing event if a relay conceals the gap. The tests use
loopback connections, local disks and simulated shutter callbacks.
They establish no hardware stopping time. A host supplying its own
connection still has to reconnect it. Saturation beyond the relay's
replay capacity can prevent admission.

### Repeat the relay trials

Use the SDK test environment with Node 24. From the repository root, run

```bash
V=docs/validation/2026-12-12-bhms
outdir=$(mktemp -d)
export PYTHONPATH="$PWD/sdk/python/src:$PWD/simlab/src:$PWD"
(cd sdk/typescript && npm run build)
python3 "$V/run_relay_lab.py" "$outdir/relay.json" --racks python node static
python3 "$V/run_relay_lab.py" "$outdir/epochs.json" --racks python node static \
    --modes epoch savedEpoch spareEpoch
cmp "$V/relay-checked.json" "$outdir/relay.json"
cmp "$V/relay-epoch-checked.json" "$outdir/epochs.json"
python3 -m pytest -q "$V/test_recorded_evidence.py" -k relay_history
python3 -m pytest -q sdk/python/tests/test_{program_continuity,gateway_scale}.py
(cd sdk/typescript && node --test dist/test/{gateway_program_recovery,managed_gateway}.test.js)
```

The mixed cell uses the C simulators described in the
[repository reproduction instructions](#reproduce-from-the-repository-root).
With those binaries configured, run
`python3 -m pytest -q sdk/python/tests/test_e2e_chaos_and_edge_cases.py -k continuous_board`.


## Checking measurements before setting another instrument

A scripted agent matched the output of a simulated light source to a
reference measurement. An independent meter then measured the result.
At station 04 the reference returned 34 mW with `quality: "invalid"`.
The source took the 34 mW setting. The meter confirmed 34 mW, and the
experiment completed. That last check verified the transfer while missing
the problem with its input.

The [fixture](run_quality_lab.py) mounts 16 stations on three servers.
Each station has a reference, a source and a meter. Thirteen references
use a consuming action. Three expose a property. The fixtures deliberately
include drivers that violate the [measurement guidance](../../../spec/bhms/04-devices.md)
by retaining plausible numbers after a bad exposure. A long diagnostic
field precedes the number and its indicators.

The [original run](quality-original.json) reproduced the same outcomes
with a Python agent bridge and gateway and with a TypeScript bridge and
gateway. Neither bridge reliably warned the caller in the short operation
summary. After the changes, all four combinations produced identical
[plain](quality-plain.json) and [guarded](quality-guarded.json) records.
The comparison covers 128 program executions plus a replay of each key.

| Reference result | Stations | Source settings without a check | Source settings with `requireQuality` |
| --- | ---: | ---: | ---: |
| Explicitly valid action or property | 4 | 4 | 4 |
| Stale, invalid or unknown action, including `valid: false` | 4 | 4 | 0 |
| Conflicting indicators | 2 | 2 | 0 |
| Malformed or missing indicators | 4 | 4 | 0 |
| Stale property with a number | 1 | 1 | 0 |
| Invalid property with a null value | 1 | 0 | 0 |

The [program option](../../bhms/guides/programs.md#check-a-measurement-before-using-it)
requires explicit valid quality before the executor saves or uses a result.
All 12 rejected stations ended with `STALE`. All ten completed exposures
remained visible as completed children. Their failed parents retained
`mayHaveActed: true`. The two read-only failures had no effectful child.
The plain program still rejected a null property at the source argument
with `INVALID_ARGUMENT`. Replays never repeated a sample, setting or
meter read. Each tool host also attempted to run two recipes with the
check removed under grants restricted to the reviewed program digests.
Both gateways refused those requests before sampling.

The revised bridges warn on the nine action results with explicitly bad,
inconsistent or malformed indicators. A result with no indicators may be
an ordinary action result. It receives no generic warning and fails a
guarded step. The full structured values remain available for diagnosis.
The eight tools still total 1,494 tokens and the on-demand grammar uses
594 tokens with `o200k_base`.

The full fault run caught an outdated expectation for the simulator
that omits `mayHaveActed` on refusals. Both the unit check and the new
quality check detect that defect. The [fault fixture](../../../sdk/python/src/bhms/testing/broken_devices.py)
now records both detections. The focused and full reruns matched every
expected failure across all 23 faulty simulators. The four agent and gateway combinations
also reproduced the earlier [calibration traces](calibration-units.json).
The SDKs agreed on 11,490 conversion results across 766 compatible pairs.

The [Python](../../../sdk/python/tests/test_program_quality.py) and
[TypeScript](../../../sdk/typescript/test/program_quality.test.ts) tests
also cover a verified effect with a bad measurement, consuming property
reads, cleanup, replay, older programs and long diagnostics. This checks
how the recipient treats indicators. A driver could mislabel a reading
as valid. The [inspection](inspections.md) of the producer still matters.

### Reproduce the transfer experiment

From the repository root, use the SDK environment described in the
[reproduction guide](#reproduce-from-the-repository-root). The script uses
loopback and temporary Unix sockets. The original record predates the
new summaries. The commands compare the two current modes.

```bash
V=docs/validation/2026-12-12-bhms
D=$(mktemp -d)
export PYTHONPATH="$PWD/sdk/python/src:$PWD/simlab/src:$PWD"
(cd sdk/typescript && npm run build)
for host in '' --node-tools; do
  for gateway in '' --node; do
    python3 "$V/run_quality_lab.py" "$D/plain.json" $host $gateway
    cmp "$D/plain.json" "$V/quality-plain.json"
    python3 "$V/run_quality_lab.py" "$D/guarded.json" $host $gateway --guard
    cmp "$D/guarded.json" "$V/quality-guarded.json"
  done
done
```

For the [wire comparison](quality-profiles.json), run the following with
the same environment. The TypeScript gateway fixture uses the managed
simulator. The two gateway runs must agree on every check and requirement.

```bash
python3 -m bhms conformance conformance-device --strict --seed 7 --json "$D/python.json"
python3 sdk/typescript/scripts/conformance.py conformance-device --simulated --strict --seed 7 --json "$D/typescript.json"
python3 -m bhms conformance conformance-device:unix --strict --seed 7 --json "$D/unix.json"
python3 -m bhms conformance gateway --strict --seed 7 --json "$D/gateway.json"
BHMS_TEST_MANAGED=1 python3 -m bhms conformance gateway --gateway-command "node $PWD/$V/fixture_ts_gateway.mjs" \
  --strict --seed 7 --json "$D/tsgateway.json"
PYTHONPATH="$V:$PYTHONPATH" python3 - "$D" <<'PY'
import sys
from pathlib import Path
from summarize import export_quality_profiles
folder = Path(sys.argv[1])
export_quality_profiles(folder, folder)
PY
cmp "$D/quality-profiles.json" "$V/quality-profiles.json"
```


## Delayed telemetry on Compact links

A source went from 222 to 742 counts. An older frame announcing 222
arrived after the change. The gateway retained it as a recent reading.
The agent asked for a sample at most 120 ms old and copied 222 to
another instrument. The source still read 742. A fresh read of 742
before delivery of the delayed frame did not prevent the error either.

The [experiment](run_compact_timing.py) uses 14 independent source and
target pairs. Each board runs the [native C endpoint](../../../sdk/c/tests/host/sim_bench.c).
The optional `--publish-level` mode emits an unsolicited level alongside
a temperature read. The simulator holds those exact bytes for at least
210 ms before delivery. Requested readings use the ordinary READ and
VALUE messages. Each source reports its level in tenths of a percent.
The scripted controller uses discovery, reads and keyed invocations.
It converts the count to percent before setting the other board. Every
write is replayed with the same key. Endpoint logs count executions,
and separate fresh reads check both boards after the fault is removed.

We compared three routes, using a Python bridge and gateway, a TypeScript
tool host on that gateway, and a Python bridge through a TypeScript
gateway in front of the Python rack. Each route ran every case as both
an individual and a batch read. All three produced identical records
within each revision. These are counts per route, with two stations per row.

| Condition | [Original behavior](compact-timing-original.json) | [After changes](compact-timing-checked.json) |
| --- | --- | --- |
| Buffered telemetry, stable source | Accepted both old frames as recent | Kept the age unknown and requested two new samples |
| Buffered across a setting change | Two wrong settings | Both plain reads acquired the changed level |
| Buffered across a setting change and a newer read | Two wrong settings | Both newer samples survived without another acquisition |
| Buffered and subsequent replies suppressed | Two writes based on the old frames | Both attempts to obtain a recent sample failed at each station. Neither target ran |
| Requested replies held 210 ms with a 530 ms limit | Both refused | Both accepted |
| Requested replies held 210 ms with a 120 ms limit | Both refused | Both refused |
| First reply held 440 ms with a retry at 350 ms and a 310 ms limit | Both refused | Both refused |

Across the 42 revised trials, all 24 applied settings matched independent
readback. All 18 failed transfers left the target at zero. The original
trials produced 12 incorrect settings, six settings without fresh evidence
when new replies were unavailable, and six unnecessary refusals.

### Why the timing changed

The Compact endpoint reports the age of a measurement when it sends
it. A pushed VALUE has no request start at the receiver. Treating its
delivery time as acquisition time gave a buffered frame an apparently
fresh timestamp. The [bridge](../../../sdk/python/src/bhms/gateway/compact_bridge.py)
now reports unknown age for those frames. A bounded request for a passive
property can acquire another sample. Plain reads can still inspect an
unbounded update when it is eligible for retention.

The opposite error affected a requested VALUE. Its latency had already
been measured from acquisition start. The adapter added the wait again
and the in-process gateway added another round trip. The revised code
uses the original monotonic start, including retries, plus the endpoint's
age. The in-process gateway checks the exact device, property, epoch and
sequence before sharing that clock. A separate gateway still adds its
own conservative transit bound.

Both [Python](../../../sdk/python/tests/test_observation_integrity.py)
and [TypeScript](../../../sdk/typescript/test/observation_integrity.test.ts)
servers now compare delayed pushes on passive, readable properties with
the time of the latest effect. The [Compact tests](../../../sdk/python/tests/test_compact_observation_age.py)
cover same-boot reconnects, repeated or decreasing sequences, a transaction
that consumed a sample, and a dependent command requiring fresh evidence.
A later sequence in the same epoch can establish order after a new
acquisition. It does not prove the sample meets an age limit.

All eight previous board-reset matrices and the in-flight command
comparison matched their saved records. All 17 automated Compact checks
passed. Five Compact inspections remain open. Real boards still need a
review of the acquisition callback, the age it reports and actual link
delays. The [inspection checklist](inspections.md) covers those limits.

### Reproduce the timing trials

From the repository root with the Python SDK test environment, CMake,
a C compiler and Node dependencies installed, run the following on Linux.

```bash
set -euo pipefail
V=docs/validation/2026-12-12-bhms
D=$(mktemp -d)
export PYTHONPATH="$PWD/sdk/python/src:$PWD/simlab/src:$PWD"
export BHMS_STATE_DIR="$D/state"
unset BHMS_TOKEN BHMS_GATEWAY_STATE_DIR
cmake -S sdk/c -B "$D/c" -DCMAKE_BUILD_TYPE=Debug -DBHMS_BUILD_TESTS=ON
cmake --build "$D/c" -j 4
ctest --test-dir "$D/c" --output-on-failure
export BHMS_SIM_BENCH="$D/c/sim_bench"
npm --prefix sdk/typescript run build
for route in python node node-tools; do
  flags=()
  if [[ $route != python ]]; then flags+=("--$route"); fi
  python3 "$V/run_compact_timing.py" --binary "$BHMS_SIM_BENCH" \
    --report "$D/$route.json" "${flags[@]}"
  cmp "$D/$route.json" "$V/compact-timing-checked.json"
done
python3 -m pytest -q sdk/python/tests/{test_compact_observation_age,test_observation_integrity}.py "$V/test_recorded_evidence.py"
node --test sdk/typescript/dist/test/observation_integrity.test.js
```


## Using a saved measurement after a wait

A 250 ms limit on a reference reading did not prevent a source from
using that reading 600 ms later. The program had asked for a fresh,
valid reading and checked `"${r.ageMs}"` immediately before acting.
That field describes the saved observation. It stayed unchanged while
the coordinator waited. The meter confirmed the requested setting,
so every run appeared to succeed.

The [experiment](run_sample_age_lab.py) paired eight references with
eight sources and eight independent meters across three Unix socket
servers. The agent bridge discovered all 24 instruments and ran an
approved program at each station. Each of the four Python and TypeScript
bridge and gateway combinations reproduced the same [control](sample-age-plain.json)
and [guarded](sample-age-guarded.json) traces. The table totals all
four combinations. Each program was also replayed by key.

| Acquisition | Wait | Settings with the saved age assertion | Settings with the assertion and `maxSampleAgeMs` |
| --- | --- | ---: | ---: |
| `read` | 0 or 25 ms | 8 | 8 |
| `read` | 425 or 600 ms | 8 | 0 |
| `waitUntil` | 0 or 25 ms | 8 | 8 |
| `waitUntil` | 425 or 600 ms | 8 | 0 |

All 16 expired runs with the new check ended with `STALE`, one reference
read, no child action and no meter read. Removing the guard changed the
digest and both gateways refused the altered program under the original
grant. No replay repeated a measurement or a source setting.

Use [`maxSampleAgeMs`](../../bhms/guides/programs.md#limit-the-age-of-a-saved-observation)
on the action that depends on a saved observation. The coordinator adds
elapsed time to the reported age without altering the original record.
The earliest expiry limits the child deadline. Both SDKs withheld a
command delayed behind a busy bus. In that case the parent conservatively
reported possible action because the child had entered dispatch. The child
recorded that the handler had never run. In eight restart cases, both
servers and gateways refused to start the timer again for a restored
sample. Only an explicit new acquisition permitted a setting.

### A second measurement during admission

A [second experiment](run_sample_admission.py) adds a readiness monitor
on the source server. Its acquisition runs during action admission.
The TypeScript gateway originally returned `DEVICE_UNAVAILABLE` even
with a 10 ms check and no stop request. The caller had released its
stop registration before the durable journal finished writing. The
[in-memory tests](../../../sdk/typescript/test/gateway_freshness.test.ts)
had no wait there. A file-backed regression reproduced the error on
a direct action as well. The gateway now retains the registration until
the send finishes and accounts for time spent on the prerequisite.

In the [rerun](sample-admission.json), a 10 ms check allowed one setting
and measurement on each gateway. A 450 ms check exhausted the 250 ms
budget. Both gateways reported `DEADLINE_EXCEEDED` before creating a
child or calling the source. The upstream request carries a relative
deadline. A slow link or a later relay can still delay a physical effect.
A strict deadline at the instrument requires local enforcement there.
The on-demand grammar measured 600 tokens with `o200k_base`.

### Reproduce the age checks

Use the Python simulator and Node build environment from the
[measurement quality run](#checking-measurements-before-setting-another-instrument).

```bash
set -e
V=docs/validation/2026-12-12-bhms
D=$(mktemp -d)
export PYTHONPATH="$PWD/sdk/python/src:$PWD/simlab/src:$PWD"
npm --prefix sdk/typescript run build
for flags in '' '--node' '--node-tools' '--node --node-tools'; do
  python3 "$V/run_sample_age_lab.py" "$D/plain.json" $flags
  python3 "$V/run_sample_age_lab.py" "$D/guarded.json" $flags --guard
  cmp "$D/plain.json" "$V/sample-age-plain.json"
  cmp "$D/guarded.json" "$V/sample-age-guarded.json"
done
python3 "$V/run_sample_admission.py" "$D/admission.json"
cmp "$D/admission.json" "$V/sample-admission.json"
python3 -m pytest -q sdk/python/tests/{test_program_quality,test_program_continuity,test_bus_dispatch}.py "$V/test_recorded_evidence.py"
node --test sdk/typescript/dist/test/{program_quality,program_continuity,bus_dispatch,gateway_program_recovery,gateway_freshness}.test.js
```
