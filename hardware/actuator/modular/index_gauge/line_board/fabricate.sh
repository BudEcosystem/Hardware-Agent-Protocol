#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")"
kicad-cli sch erc --exit-code-violations -o erc.rpt index-line.kicad_sch
kicad-cli pcb drc --schematic-parity --exit-code-violations -o drc.rpt index-line.kicad_pcb
mkdir -p fab
kicad-cli sch export pdf -o schematic.pdf index-line.kicad_sch
kicad-cli sch export netlist --format kicadxml -o fab/netlist.xml index-line.kicad_sch
kicad-cli pcb export gerbers --layers F.Cu,B.Cu,F.Mask,B.Mask,F.Silkscreen,B.Silkscreen,F.Paste,B.Paste,Edge.Cuts -o fab/ index-line.kicad_pcb
kicad-cli pcb export drill -o fab/ index-line.kicad_pcb
kicad-cli pcb export pos --units mm --format csv --side both -o fab/placement.csv index-line.kicad_pcb
kicad-cli pcb export step --force --user-origin 100x100mm --component-filter J1,R1,R2,R4 -o field.step index-line.kicad_pcb
kicad-cli pcb export step --force --user-origin 100x100mm -o cabinet.step index-line.kicad_pcb
