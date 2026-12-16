# One-cartridge shop handoff

[Download the first-article ZIP](../review/Cartridge-shop.zip) · [Archive digest and counts](archive.json). Start with `START-HERE.md` inside it, then select one of the three receiver/cuff sizes in the [62-line purchasing and fabrication list](parts.csv). The same transmission, motor and populated controller serve all nine installations. The fitted workstation uses one fine cuff, one coarse and seven small cuffs, plus a separate two-hole jacket and bolted fork on AX09. [Fitted workstation](../../distal-reader/review/Distal-reader-workstation.blend) · [Editable single cartridge](../review/Low-play-cartridge.blend) · [Internal PCB](../../../electronics/pod-internal/README.md)

The archive has 22 checked STEP files including the complete 45-solid transmission, the two working gauges and two AX09 jacket-interface references. The 29 shell, keeper and attachment meshes come from the saved installed workstation. PrusaSlicer found one manifold body in each. All 19 fit-print candidates produced extrusion through every layer. The other 10 meshes carry the metal or sheet-cut profiles. The current motor deck had a near-coincident Boolean seam. Welding to 0.0001 mm and splitting one long edge at its existing intermediate vertex changed its enclosed volume by 0.0000121 mm³ and preserved all three exterior dimensions. The archive records both deck digests.

The shop can quote the drive's machined components and print the first trial enclosure. Before ordering nine, select and qualify the body jack and cup spring, close the standard stay-to-shell and closure joints, measure the host knobs and ground mounts and test actual rotation, pull and manual release. The condenser attachment has a distinct, bolted load path. The [current cost worksheet](../../../electronics/TriAct-build-cost-INR.xlsx) prices one tighter cartridge built alone in row 183 and nine in rows 184–185. The manufacturing packet adds no priced part or verified installation charge.

## Rebuild

From the repository root, use Blender 4.5.16, PrusaSlicer 2.7.2, Python with trimesh/NumPy for the print audit and CadQuery/OCP for the STEP audit. Use a scratch export directory. Native and electrical source hashes, STEP validity and individual ZIP payload digests are embedded in the archive. The slicer settings are diagnostic; choose and qualify the actual printer, material, speeds, supports and postprocessing for the first articles.

```sh
shop=triAct/design/service-fit/shop
scratch=$(mktemp -d)
blender -b triAct/design/distal-reader/review/Distal-reader-workstation.blend \
  --python-exit-code 1 -P "$shop/export_native.py" -- "$scratch"
blender -b triAct/design/service-fit/review/Low-play-cartridge.blend \
  --python-exit-code 1 -P "$shop/assembly_check.py" -- "$scratch/joints.json"
python3 "$shop/check_prints.py" "$scratch" "$(command -v prusa-slicer)"
python3 "$shop/pack.py" "$scratch" "$scratch/Cartridge-shop.zip"
```
