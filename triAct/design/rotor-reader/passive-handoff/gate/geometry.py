"""World millimetres at cassette no. 04 with the gripper at the end of its approach."""
from math import asin,atan2,degrees,hypot
SLOTS=tuple(156+(i-4)*7.5 for i in range(1,7))
TX=-105.0; TY=-100.55; TZ=156.0
ROLLER_X=-114.0; ROLLER_Y=-92.0; STROKE=3.8
CAM_START=.30; CAM_END=3.75; CAM_EXIT=6.10
GATE_STROKE=3.75
SERVO=(-71.29,-113.20,182.125)
SHA_VENDOR='cd23f95482504eef098a54ec8590808fd11529e9fe3baa795bd8f74b44908bd8'
def unlock(withdrawal):
    return STROKE * min(1.,max(0.,(CAM_END-withdrawal)/(CAM_END-CAM_START)))
def arm_angle(h):
    return degrees(asin((1.875-h)/hypot(6.64,1.09))-atan2(1.09,6.64))
def z_index(slot):
    return (4-slot)*7.5

# Local cassette datum center is world X=-80, Y=-144 when the 04 slot is
# registered. +X points toward the rear stop; the head withdraws toward -X.
CASSETTE_CENTER_X=-80.0
CLOSED_TOOTH_INBOARD_X=-37.870
KEEPER_INBOARD_X=-37.500
REAR_STOP_INBOARD_X=37.900
SQUARE_CENTER_X_CLOSED=(CLOSED_TOOTH_INBOARD_X+37.5,REAR_STOP_INBOARD_X-37.5)
FULL_DOCK_X=-80.0
RETRACTED_X=-174.0
CASSETTE_Y_TRAVEL=-112.0
KEY_WELL_WIDTH=1.680
PRIMARY_KEY_WIDTH=1.600
GRIP_ONLY_KEY_WIDTH=1.570
GRIP_EXIT_TRAVEL=3.750
MAX_QUALIFIED_SWITCHABLE_RETREAT=.095
def shutter_angle_deg(lift):
    return 42.*min(1.,max(0.,(lift-2.00)/1.61))
