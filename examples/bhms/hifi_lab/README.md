# Finding focus through BHMS

The [controller](focus_experiment.py) characterizes a simulated printed resistor
and searches for its focal plane. It has access to BHMS tools and the images
returned by the camera. A separate fixture sets the hidden plane, checks the
estimate and verifies the final stage position. The controller is deterministic.
No camera, model API or physical instrument is needed.

## Run the six-device fixture

Run from the repository root on Linux with Python 3.12, the Python SDK and
its test dependencies, NumPy and Pillow installed.

```bash
export PYTHONPATH="$PWD/sdk/python/src:$PWD"
python3 -m pytest -q sdk/python/tests/test_hifi_emulators.py -k feedback_focus
```

The controller selects one microscope, source meter and thermal instrument by
capability and simulator tag. It reads the output state, passive resistance and
temperature. It checks the output again before acquiring a stage lease. It
previews a move, then runs three sweeps and an independent repeat at the peak.
Each exposure requires a completed move and a new encoder observation within
0.15 µm of the target. The score comes from the squared brightness gradient
of each returned PNG.

## Add the C endpoints and TypeScript carousel

With CMake, Ninja, C and C++ compilers and Node.js installed, build the local
simulators. The carousel uses the built TypeScript SDK and its dependencies.

```bash
set -e
D="$(mktemp -d)"
cmake -S sdk/c -B "$D/c" -G Ninja
cmake --build "$D/c"
cmake -S hardware/actuator/firmware -B "$D/fw" -G Ninja
cmake --build "$D/fw"
(cd sdk/typescript && npm run build)
export PYTHONPATH="$PWD/sdk/python/src:$PWD"
export BHMS_SIM_ARM="$D/fw/sim_arm" BHMS_SIM_BENCH="$D/c/sim_bench"
V=docs/validation/2026-12-12-bhms
python3 "$V/run_focus.py" "$D/focus.json"
python3 "$V/run_managed_lab.py" --video --lose-replies "$D/managed.json"
python3 "$V/run_observation_lab.py" "$D/faults.json" \
  --summarize "$D/focus.json" "$D/managed.json" "$D/summary.json"
```

The first command after the build runs three nine-device searches. Each uses
114 calls, including 40 challenged observations and 34 exposures. The second
experiment runs six devices through a Node gateway. It loses two replies and
checks recovery against the journal and an independent video subscription.
The last experiment injects 11 bad readings. No faulty trial should take an
exposure. A failure after motion releases the lease and leaves the stage
position uncertain. The controller sends no automatic return command in that case.

The fixture uses loopback services and disposable test credentials. Its
`verified` field compares a result to synthetic ground truth. A physical
device needs its own commissioning, readback and recovery procedures.
See the [recorded results](../../../docs/validation/2026-12-12-bhms/README.md#what-the-agent-knew-before-each-move)
and [commissioning guide](../../../docs/validation/2026-12-12-bhms/commissioning.md).
