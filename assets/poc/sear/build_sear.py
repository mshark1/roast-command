# Sear preheat -> sear: the rested roast goes back into the very hot oven. How to run it: ../README.md.
# The same trip as oven_entry in about two thirds of the time, so the color run under the hot coils gets the rest.
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import transition_kit as k  # noqa: E402

OPEN0, OPEN1 = 8, 22            # door drops
LIFT0, LIFT1 = 16, 32           # roast rises off the board
IN0, IN1 = 28, 60               # roast glides in
DOWN1 = 66                      # roast is on the rack
SHUT0, SHUT1 = 62, 74           # door slams
SCAN0, SCAN1 = 82, 104          # scan sweep; the phase flips halfway
FLIP = (SCAN0 + SCAN1) // 2
LOCK = 146                      # brackets close, coils flare, surface is fully seared
SETTLED = 170

k.board()
# the door bounces once when it lands and once when it slams
k.door_keys([(1, 0), (OPEN0, 0), (OPEN1, 1), (OPEN1 + 4, 0.96), (OPEN1 + 8, 1), (SHUT0, 1), (SHUT1, 0), (SHUT1 + 3, 0.035),
             (SHUT1 + 6, 0), (k.END, 0)])
k.oven_heat([(1, 2), (OPEN0, 2), (OPEN1, 2.6), (SHUT1, 2), (FLIP, 2), (LOCK - 8, 2.4), (LOCK, 7), (LOCK + 8, 3.5), (SETTLED, 2), (k.END, 2)])

load = k.roast([(1, *k.RESTED), (FLIP, *k.RESTED), (FLIP + 22, 114, 30), (LOCK, *k.SEARED), (k.END, *k.SEARED)])
(_, y0, z0), (_, y1, z1) = k.ON_BOARD, k.ON_RACK
k.keys(load, "location", [(1, y0), (IN0, y0), (IN1, y1), (k.END, y1)], index=1)
k.keys(load, "location", [(1, z0), (LIFT0, z0), (LIFT1, 0.20), (IN1 - 4, 0.185), (DOWN1, z1), (k.END, z1)], index=2)
k.keys(load, "rotation_euler", [(1, k.BOARD_TURN), (LIFT0 + 6, k.BOARD_TURN), (IN0 + 18, 0.0), (k.END, 0.0)], index=2)

# the wire turns hot with the meat, so the reds are not washed out by cyan; `served` starts with it amber too
k.wire_color([(1, k.CYAN), (FLIP, k.CYAN), (LOCK - 20, k.AMBER), (LOCK, k.HOT), (LOCK + 6, k.HOT), (SETTLED, k.AMBER)], mats=(k.M_WIRE,))

k.heat_waves(load, SCAN1 - 16, SETTLED, rgb=k.HOT, z=0.13, rise=0.045, strength=3.0)     # low rise: stays under the roof

k.oven_brackets(LOCK - 12, LOCK)
k.scan_oven(SCAN0, SCAN1)
k.display([(1, "SEAR PREHEAT", k.AMBER), (FLIP, "SEAR", k.HOT)])
# push in with the roast, get close for the color run, then snap back to the shared view at lock-in
k.camera([(1, *k.VIEW_WIDE), (OPEN0, *k.VIEW_WIDE), (SHUT1, (0.60, -1.66, 0.62), (0.0, -0.08, 0.285)),
          (FLIP, (0.50, -1.60, 0.57), (0.0, -0.05, 0.288)), (LOCK - 14, (0.41, -1.46, 0.52), (0.0, -0.04, 0.285)),
          (LOCK + 6, *k.VIEW_OVEN), (k.END, *k.VIEW_OVEN)])
k.finish("sear")
