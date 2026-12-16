"""Cartridge-local construction datums (mm). Bores and shafts use the native +Z spindle."""

STROKE = 2.35
FACE = 14.0
BACK = 13.2
HEAD_Y = 4.20
HEAD_Z = (31.45, 33.80)
HEAD_HOLES = ((8.60, 29.35), (8.60, 35.0))  # Y, Z
FOOT_HOLES = ((14.70, 4.40), (14.70, 9.65))  # X, Y
WINDOW_HEIGHT = 0.24
SHEET = 0.34
WINDOW_Z = HEAD_Z[0]
FORK_NAME = "Spindle | 03 Tapped selector fork"
DECK_NAME = "Cartridge | Seat with four-way lead comb"
NATIVE_SHA = "65bd6d2da5ca8c914fdf488ce355f57f51e7120fc2872ee7006ced517c4727ad"
