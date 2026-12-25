# Setup -> low roast: the cold roast goes into the hot oven. How to run it: ../README.md.
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import transition_kit as k  # noqa: E402

OPEN0, OPEN1 = 8, 38            # door swings down
IN0, IN1 = 40, 96               # roast glides in
SHUT0, SHUT1 = 98, 124          # door swings up
SCAN0, SCAN1 = 126, 156         # scan sweep; the phase flips halfway

k.door_keys([(1, 0), (OPEN0, 0), (OPEN1 - 6, 1.03), (OPEN1, 1), (SHUT0, 1), (SHUT1 - 4, 0), (SHUT1, 0)])
k.keys(k.strength_of(k.M_WALL), "default_value", [(1, 0.8), (OPEN1, 1.0), (SHUT1, 0.75), (k.END, 1.0)])

load = k.roast([(1, 46, 6), (IN0 + 25, 46, 6), (SCAN0, 52, 38), (k.END, 62, 78)])
y0, y1, z1 = k.ON_BOARD[1], k.ON_RACK[1], k.ON_RACK[2]
k.keys(load, "location", [(1, y0), (IN0, y0), (IN1, y1)], index=1)
k.keys(load, "location", [(1, 0.16), (12, 0.172), (24, 0.16), (IN0, 0.168), (IN0 + 14, 0.19), (IN1 - 12, 0.185), (IN1, z1)], index=2)
k.keys(load, "rotation_euler", [(1, -0.5), (IN0 + 16, 0.0)], index=2)

k.chevrons(4, IN1 - 22, IN1 + 10)
k.roast_brackets(load, [(IN0 + 6, 1.0), (IN0 + 20, 0.0)])
k.oven_brackets(SHUT1 - 8, SHUT1 + 10)
k.scan_oven(SCAN0, SCAN1)
k.display([(1, "SETUP", k.CYAN), ((SCAN0 + SCAN1) // 2, "LOW ROAST", k.AMBER)])
k.camera([(1, (1.10, -1.86, 0.98), (0.0, -0.27, 0.225)), (IN0, (1.03, -1.84, 0.92), (0.0, -0.26, 0.225)),
          (IN1, (0.80, -1.76, 0.72), (0.0, -0.17, 0.255)), (SHUT1 + 6, (0.60, -1.72, 0.62), (0.0, -0.06, 0.285)),
          (k.END, (0.48, -1.64, 0.57), (0.0, -0.05, 0.288))])
k.finish("oven_entry")
