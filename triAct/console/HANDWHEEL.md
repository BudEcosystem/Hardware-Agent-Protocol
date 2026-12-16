# Handwheel use and optical handback

An agent can observe a manual clutch while the motor supply is off. After the wheel is released and re-engaged, the agent can still locate a permanent mark on a continuously held slide. It compares two new specimen images with the last image in a saved calibration. The reported displacement is in native camera columns and rows. Resuming powered control requires its own motor datum, including electrical phase. [Sensor and firmware](../firmware/stm32/CLUTCH.md) · [Installed nine-cartridge design](../design/clutch-reader/CURRENT.md)

## Register and observe a drive

Use the matched Rev D motor board and sensor head. On the rotary gateway, set `clutch_epoch` to the event counter read at physical commissioning alongside the UID, boot, encoder, phase and absolute position. Set `"clutch_required": true` for that axis in the installed stand profile. A missing reader, a non-engaged fork or a conflicting reference makes that axis ineligible for motion. An installed stand with a mixture of fitted and earlier cartridges can report each axis independently. The firmware guide describes the independent hardware and bench measurements needed to commission the drive.

Call `read_pose` to see each fitted clutch. Call `observe_handwheel` with an axis such as AX03 and a duration between 100 and 15,000 ms to monitor one wheel without a motion lease. The response contains the pod identity, boot, before/after state, reference validity and a sequence of fresh sensor readings with motor voltage, permit, signed encoder count and the clutch event counter. Each observed change also appears in the activity trace. Events that fall between polls can advance the counter even when the signed encoder returns to its original value. It reports invalidation history, so it cannot serve as a count of human interventions. The first and last spindle observations are also archived. A command key recovers the original observation after a lost client reply. [Passive observation](manual_control.py) · [Archived console view](review/handwheel/console.png)

A stage move can name its source exposure using `drive_pod` with `from_frame_key`. The stationary axis, other fitted spindles, objective and slide custody must agree with that photo. The console checks the stationary controls before dispatch, during the operation and after release. The selected Rev D pod checks its own identity and epoch locally.

On an installation with a guarded stationary control, the console sends at most eight motor pulses per train during a frame-bound stage move. It checks the other controls again before authorizing each later train. A successful −19-pulse move produced three separately acknowledged and released trains of −8, −8 and −3 pulses. Replaying its command key returned the same receipt without powering the drive again.

Two trials released and re-engaged Y during a requested +70-pulse X move. X stopped after eight pulses in each trial. Six pulses followed the release request in the first trial and three in the second. The measured motor supply settled to 0 mV in the native fixture. The earlier controller sequence allowed 42 and 56 further pulses in two trials. Physical travel includes contact response, rail discharge and coast, which require measurement on a loaded stand. [Current traces](review/handwheel/bounded-trains.json) · [Earlier long-train observations](review/handwheel/cross-axis.json)

## Locate the stage after manual use

A camera watching targets on the microscope can measure carriage X and Y with the stage empty or holding unmarked glass. The public `measure_stage_datum` tool returns two original photographs and an uncertainty in millimetres. An optional motor head at AX03 or AX04 also reports the rotor phase before and after the photographs. These instruments measure the carriage and the motor separately. The spindle encoder remains available for detecting clutch events. [Installed configuration and measured example](STAGE-DATUM.md)

## Locate the specimen after manual use

With the two stage motor readers and a surveyed carriage camera, the agent can also drive to a physical X/Y waypoint after a manual release, then attach the measured location to a specimen exposure. This works on ordinary, unmarked glass. The installed travel calibration sets the allowed bounds. [Position the carriage and capture a specimen](STAGE-DATUM.md#position-the-carriage-and-capture-a-specimen)

This operation needs a registered dry objective, fixed camera settings, an existing stage calibration containing a unique permanent field mark, and the same slide continuously under the clip. Both stage motors must be off. An X or Y spindle with an invalid reference qualifies for this optical check when its guarded clutch has re-engaged. Other axes require their stationary references.

Use `photograph_stage_landmark` with the run and command key of the saved `calibrate_stage` result. The console reserves motion, checks stage and loader state, and takes two separate native exposures. Each exposure is bracketed by checks of the stage pose, clutch event counters, motor voltage and permit. It decodes the mark in both photographs and estimates displacement from surrounding texture with the marked area excluded. The mark corners must move by the same amount and both acquisitions must agree. The receipt identifies all three source images, reports the X/Y offset and preserves the motor reference state, including any invalid axis. In the browser, each exposure button opens the corresponding source frame. [Image analysis and offline replay](manual_stage.py) · [Stage mark design and calibration](STAGE-RECOVERY.md)

For a previously interrupted X/Y move, this MCP client reads the durable command outcome, recovers or opens a session, observes the clutch and attempts the optical location when the drive is settled. It waits through up to five 900 ms observation windows. It records the result in instrument memory. The previous motion remains under its original command key.

```sh
python -m triAct.console.handback_experiment PREVIOUS_RUN MOVE_KEY REGISTRATION_KEY
```

Use `--registration-run` when a different session holds the calibration. Use `--run-id` to operate in an existing live session. Each invocation takes fresh observations, including a second call about the same interrupted move. The result includes the command keys for retrieving those original readings with `recover_command`. After a lost reply, `session_history` lists the keys. The CLI closes a new session that it opens on completion. [External agent client](handback_experiment.py) · [Command recovery semantics](SESSION-RECOVERY.md)

## Recorded tests

In the idle handover fixture, the X encoder moved from 5 edges to 8 and back to 5. The motor stayed at 0 mV. The clutch event counter advanced from 0 to 2. The old frame-bound and direct motor commands were refused. With both stage motors off, two camera exposures placed the mark **5.62 pixels right and 1.72 pixels down** from the last registration photograph. The independent optical fixture had displaced it by 5.60 and 1.70 pixels. Replacing the optical mark with a different code was refused. [Handwheel and optical result](review/handwheel/handover.json) · [Full native run](review/handwheel/session.zip)

In a separate run, release occurred during a requested +70-pulse X move. The compiled fixture emitted 5 pulses before stopping. The original command retained an unknown outcome. The agent opened another session, observed re-engagement, acquired two photographs and retained the new field location. Its new session issued zero motor moves. Motor travel and the optical scene in these tests come from separately controlled fixtures. Physical torque, wet or unmarked specimens, and loaded stopping distances require their own evidence. [Interrupted command and new observations](review/handwheel/interruption.json) · [Both session archives](review/handwheel/interrupted-sessions.zip)

To replay an existing result, extract its archive and run the following from the repository root. For a cross-session result, extract both run directories into the same parent, then pass the later run and its location command key.

```sh
python -m triAct.console.manual_stage /path/to/extracted/RUN_ID found
python -m unittest -v triAct.console.test_manual_control
```
