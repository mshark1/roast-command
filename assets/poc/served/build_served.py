# Sear -> served: the finished roast comes out of the hot oven. How to run it: ../README.md.
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import transition_kit as k  # noqa: E402

OPEN0, OPEN1 = 8, 36            # door swings down, camera pulls back
LIFT0, OUT0, OUT1 = 34, 42, 86  # roast lifts off the rack, then glides out over the door
DOWN0, DOWN1 = 82, 100          # and is set down, only once it is past the door
SHUT0, SHUT1 = 98, 122          # door swings up
COOL0, COOL1 = 104, 142         # oven goes dark
DONE0, DONE1 = 124, 142         # brackets lock on, wire turns green; the phase flips halfway
EMBER0 = 112                    # embers start once the roast is down
FLY = 0.195                     # height that clears both the rack and the open door

k.door_keys([(1, 0), (OPEN0, 0), (OPEN1 - 6, 1.03), (OPEN1, 1), (SHUT0, 1), (SHUT1 - 4, 0), (SHUT1, 0)])
k.oven_heat([(1, 2), (COOL0, 2), (COOL1, 0)], pulse=[(COOL0, 1), (COOL0 + 16, 0)])

k.board()
load = k.roast([(1, *k.SEARED), (OUT1, *k.SEARED), (DONE1, *k.SERVED)])
k.keys(load, "location", [(1, k.ON_RACK[1]), (OUT0, k.ON_RACK[1]), (OUT1, k.ON_BOARD[1])], index=1)
k.keys(load, "location", [(1, k.ON_RACK[2]), (LIFT0, k.ON_RACK[2]), (OUT0 + 4, FLY), (DOWN0, FLY), (DOWN1, k.ON_BOARD[2])], index=2)
k.keys(load, "rotation_euler", [(1, 0.0), (OUT0 + 14, 0.0), (OUT1 + 4, k.BOARD_TURN)], index=2)

k.roast_brackets(load, [(1, 0.0), (DONE0, 0.0), (DONE1 - 4, 1.06), (DONE1, 1.0)])
# the wire is amber, as `sear` left it, so that cyan does not wash out the reds
k.wire_color([(1, k.AMBER), (DONE0, k.AMBER), (DONE1, k.GREEN_DONE)], mats=(k.M_WIRE,))
k.wire_color([(1, k.CYAN), (DONE0, k.CYAN), (DONE1, k.GREEN_DONE)], mats=(k.M_EDGE_STILL,))
k.embers(load, EMBER0, k.END + 40, n=20)             # runs past the end so that some still rise on the last frame
k.display([(1, "SEAR", k.HOT), ((DONE0 + DONE1) // 2, "SERVED", k.GREEN_DONE)])
k.camera([(1, *k.VIEW_OVEN), (OPEN0, *k.VIEW_OVEN), (OPEN1 + 6, *k.VIEW_WIDE), (SHUT0 + 6, *k.VIEW_WIDE), (170, *k.VIEW_SERVED), (k.END, *k.VIEW_SERVED)])
k.finish("served")
