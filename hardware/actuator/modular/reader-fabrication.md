# Microscope reader PCB manufacturing check

Use the board-specific fabrication ZIPs listed in `../bare-board-order.csv`. The small sensor head uses an 11-via layout. The return connection for capacitor C1 reaches the existing ground via at X 101.496, Y −102.624 mm. Component placements, the Hall center and the six hand-soldered wire lands retain their mechanical datums.

An earlier 12-via head had a 0.25 mm ground drill centered inside the paste and solder-mask openings at C1 pad 2, at X 100.750, Y −103.395 mm. An open hole under the land could draw solder out of the 0402 joint during reflow. The current routing removes that drill. The design calls for ordinary tented vias with the nominal plotted openings supplied in the fabrication ZIP. [Fabricator's via-in-pad assembly guidance](https://www.eurocircuits.com/technical-guidelines/pcb-assembly-guidelines/via-in-pad/)

## Reading the manufacturing evidence

`board-plots.json` identifies the exact ZIP for each board by SHA-256, its via and component drill totals, and the number of openings in each mask and paste layer. `via-clearance.csv` lists each via and the nearest opening on every nonempty layer. Coordinates are absolute metric CAM coordinates viewed from above. The nominal gap is the shortest distance from the edge of the Excellon hole to the Gerber opening. GTS and GBS are front and back mask. GTP and GBP are front and back paste. Negative distances flag overlap. The check uses a 0.100 mm design allowance. Fabricator drill and mask registration, mask expansion used in CAM and finished dimensions determine the actual margin.

Run this command from the extracted electrical directory using Python 3.9 or newer.

```sh
python3 pcb-manufacturing/reader_fab_clearance.py . my-cam-check
```

The checker reads the released metric Excellon and KiCad Gerber X2 flashes, including rounded rectangles, and matches each via and component drill to copper. It checks every plotted mask and paste opening against the actual copper lands. The six head wire lands and all through-hole pins use hand soldering and have no paste aperture. The bridge GH connector includes both mechanical solder tabs in its paste plot.

For the first manufactured set, record the lot and board revision, confirm the fabricator's drill-to-mask registration capability against the supplied CAM geometry, and inspect C1 for lifted ends and incomplete joints after assembly. Use `../reader-first-article.csv` and `../reader-powered-first-article.csv` for continuity, rail and bus measurements. Physical solder joint quality and production yield require sample boards.
