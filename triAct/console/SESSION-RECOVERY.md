# Reconnect to an agent run

If an HTTP reply is lost or a stdio client restarts, call `list_sessions()` and match the run ID and goal. Call `session_history(run_id)` to see the accepted keys, exact arguments, timestamps and current states. Each page contains up to 20 commands by default. Pass its `next_after` as `after` to read subsequent acceptances. To update a previously listed key or recover its result, call `recover_command(run_id,key)`. For a saved acquisition, set `include_preview=true` to retrieve the original attached preview PNG. The receipt also retains the immutable source acquisition ID, raw path and pixel digest where the original command supplied them. History and preview inspection acquire no instrument lease and send no device commands.

| Reported state | Interpretation and next action |
|---|---|
| `queued` | Accepted by the current worker. Poll this key. |
| `dispatched` | The worker entered this intention. It can still be executing guards, motion or post-move observations. Poll the same key. |
| `completed` | The original receipt committed before the console returned success. Use the saved receipt and its evidence. |
| `reported_error` | The operation returned an application error. A compound action may already have taken observations or moved. Check the error, event trace and fresh instruments before any new motion. |
| `outcome_unknown` | The worker lost a final result or the console died after its dispatch marker. Inspect the physical state before deciding any new action. |
| `never_dispatched` | The previous console accepted the key but its worker ended before the dispatch marker. It cannot execute from the archived run. |

A missing key has `command:null`. An earlier run that predates the journal also has `journal_available:false`. Review its original trace and any raw exposures. A history page shows acceptance order, so fetch unresolved keys individually as they settle. Use fresh `read_pose`, `read_inventory`, and the installed objective/slide identity reader when appropriate to establish the actual current instrument and specimen. Custody labels come from the commissioning journal and contacts unless an independent slide-mark observation is available.

If the console process survived, `session_open:true` means its owner can receive additional intentions. Existing exact-key retries share one result in that run. A stopped or interrupted run remains viewable and cannot drive the microscope. After resolving the previous outcome, explicitly open a new installed run. Its actual guard reacquires the configured services and validates current instrument identity and witnesses. In the new run the same key represents a separate intention; keep any prior ambiguous command out of it. A fresh journal never schedules an old queued command. The local instrument and gateway can finish or inhibit a command already in flight while the console is down.

## HTTP and persistence

Read `GET /api/runs/{run_id}/command-history?after=0&limit=20` for a page, or `GET /api/runs/{run_id}/command-history?key={key}` for a receipt. A maximum of 100 records per page applies. History is read-only under the same trusted local console access as the existing trace and acquisition endpoints. This facility identifies the owning **run**. It does not provide separate user authentication among local clients.

Each agent run has a local SQLite command journal. The console commits acceptance before queue submission, commits dispatch before executing the action, and commits final result before acknowledging success. Updates use full SQLite synchronization. Keep the run directory and its original raw/image files together. Exactly-once physical motion cannot be established if a device acts and the console disappears before it records completion. That gap stays explicitly unknown even when a later reading is consistent with the requested travel.

## Reproduce the interruption

The regression uses the installed service entry point, actual stdio MCP, local HTTP, compiled hub/pod/loader processes, the independent OR1 fixture and a camera SDK fixture. It closes a TCP connection after sending a real AX03 move, discovers the lost key from a new stdio client, and recovers the original receipt. A second move begins emitting native steps; the test kills the console process with SIGKILL while another exposure is queued. It opens the same run directory with a new console, verifies the two distinct interruption states, recovers the previous image bytes and starts a fresh session. That session independently reads the stage, disabled motor rail and existing cassette custody before taking a fresh image. No command is resent to reconcile the interrupted move. The sensors, camera SDK and mechanics in this checkout are fixtures. [Recorded run and acquisition hashes](review/session-recovery/recovery.json) · [Executable test](test_session_history.py)

```sh
python -m unittest triAct.console.test_session_history -v
```

Set `TRIACT_SESSION_RECOVERY_REVIEW` to an empty directory when fresh raw NPY files, PNG previews and the JSON receipt are wanted.
