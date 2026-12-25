# Low roast -> rest: the roast comes out of the oven onto the board. How to run it: ../README.md.
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import transition_kit as k  # noqa: E402

OPEN0, OPEN1 = 10, 40           # door swings down while the camera pulls back
OUT0, OUT1 = 44, 98             # roast glides out over the door
LAND = 112                      # roast touches the board; the phase flips
SHUT0, SHUT1 = 114, 140         # door swings up and the oven goes dark
MARK0, MARK1 = 136, 154         # brackets close in on the roast
CARRY_Z = 0.19                  # high enough to clear the rack and the open door

k.board()
k.door_keys([(1, 0), (OPEN0, 0), (OPEN1 - 6, 1.03), (OPEN1, 1), (SHUT0, 1), (SHUT1 - 4, 0), (SHUT1, 0)])
k.oven_heat([(1, 1), (SHUT0, 1), (SHUT1 + 12, 0)])

load = k.roast([(1, *k.ROASTED), (k.END, *k.ROASTED)])
(_, y0, z0), (_, y1, z1) = k.ON_RACK, k.ON_BOARD
k.keys(load, "location", [(1, y0), (OUT0, y0), (OUT1, y1)], index=1)
# comes down only once it is past the door
k.keys(load, "location", [(1, z0), (OUT0 - 6, z0), (OUT0 + 8, CARRY_Z), (OUT1 - 6, CARRY_Z), (LAND, z1)], index=2)
k.keys(load, "rotation_euler", [(1, 0.0), (OUT0 + 20, 0.0), (OUT1, k.BOARD_TURN)], index=2)

# runs past the end so the waves are still rising on the last frame
k.heat_waves(load, OUT1, k.END + 60)
marks = k.roast_brackets(load, [(MARK0, 1.6), (MARK1, 1.0)])
k.show(marks, [(1, False), (MARK0, True)])
k.display([(1, "LOW ROAST", k.AMBER), (LAND, "REST", k.CYAN)])
k.camera([(1, *k.VIEW_OVEN), (8, *k.VIEW_OVEN), (OUT0 + 22, *k.VIEW_WIDE), (k.END, *k.VIEW_WIDE)])
k.finish("pull")
