"""Candidate station guide coordinates in mm along the installed radial axis."""

# Axial coordinates are relative to the front face of the arbor post.
ENTRY = -30.0
THROAT = -25.0
EXIT = -21.5
LAND_CENTER = (THROAT + EXIT) / 2
JOURNAL_RADIUS = 6.0
BORE_RADIUS = 6.04
ENTRY_RADIUS = 7.8
CURVATURE = (ENTRY_RADIUS - BORE_RADIUS) / (THROAT - ENTRY) ** 2
