# Fitting the common drive to another knob

The small, fine and coarse receivers take removable keyed TPU cuffs. Start with the receiver that fits the surrounding stand and the existing stock cuff. If a smaller cylindrical knob needs another bore, the generator changes the cuff's inside profile and checks its existing exterior bead and six keys against the rigid cup in the current Blender assembly. The motor, gear train and electronics stay in the assembly. [Original three-size fit kit](../review/TriAct-cup-fit-kit.zip) · [Generator](../cuff_transfer.py)

Record the following measurements for each proposed control. Use millimetres. The cuff's axial coordinates are in the native cup frame. Its bottom begins at 0.35 mm and its upper edge lies at 11.70 mm.

- Confirm at least 11.70 mm of available depth from the cup datum. Check the complete approach, adjacent concentric knobs, handle travel, clearance through rotation, clutch access and a stationary mounting surface.
- Survey the peak diameters around the knob at the four grip ribs, at 2.20, 4.55, 6.90 and 9.25 mm. Supply lower and upper bounds on the peak envelope at each rib and a separate maximum over the full engagement length. A single caliper reading over two flutes cannot establish these bounds on a noncircular knob.
- Identify the stand, control and gauge. Bound the diameter measurement error, radial print error and radial centring error. Include eccentricity, mounting tilt and travel-dependent runout across the full engagement in the centring bound. Make the print bound specific to the material, machine and build orientation.

With Blender 4.5 and PrusaSlicer installed, run from the repository root. Supply a new destination filename.

```sh
blender -b triAct/design/distal-reader/cable-dress/review/Dressed-distal-workstation.blend \
  --python-exit-code 1 -P triAct/design/cuff_transfer.py -- \
  triAct/design/cuff-transfer/fine-control-example.json fine-control-fit.zip \
  --slicer prusa-slicer
```

The ZIP contains the relaxed STL and a fit report with the source assembly hash, survey, checked mesh sections, cup retention checks and slicer result. The 33.6 mm worked example uses a **synthetic survey** in the fine receiver. Its predicted minimum radial rib engagement is 0.077 mm after the stated allowances, with 0.284 mm minimum valley clearance. Its one-piece print sliced into 57 extrusion layers at 0.2 mm. [Example survey](fine-control-example.json) · [Example STL and fit report](review/fine-control-fit.zip)

This is a fit article for a bounded cylindrical envelope. With the drive released, measure installation and pull-off force, transmitted torque and slip under reversal on the real control. Verify that the neighbouring controls operate freely and that the reaction mount stays fixed. A fitted drive requires new instrument calibration and independently observed travel limits before automatic use. Gear, linkage and lever interfaces need their own physical geometry.

The same generator selected stock inserts for the 16.0, 37.1 and 55.1 mm reference fixtures. All three exported triangle sets matched the original fit kit and each sliced to 57 layers. [Stock reference comparison](review/stock-check.json)
