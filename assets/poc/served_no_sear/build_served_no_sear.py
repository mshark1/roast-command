# Rest -> served, for a cook with no sear: the rested roast is finished on its board. How to run it: ../README.md.
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import transition_kit as k  # noqa: E402

OPEN0, OPEN1 = 10, 34           # brackets open out to let the scan through
SCAN0, SCAN1 = 38, 86           # scan sweep over the roast; the phase flips halfway
LIFT0, LIFT1, DOWN = 86, 108, 136   # roast lifts a little, then settles
SNAP0, SNAP1 = 130, 146         # brackets close in again
PUSH0, PUSH1 = 70, 168          # camera moves in on the roast
HALF = (SCAN0 + SCAN1) // 2
SX, SY, SZ = 0.19, 0.165, 0.215     # half width, half depth and height of the scan: just past the board and roast


def scan_roast(parent):
    """The kit's scan sweep, sized to the board and turned with it."""
    fill, edge = k.emission("Scan", k.CYAN, 1.0, alpha=0.10), k.emission("Scan_Edge", k.CYAN, 5.0)
    piv = k.empty("Scan_Plane", (-SX, 0, 0), parent)
    sq = [(0, -SY, 0.003), (0, SY, 0.003), (0, SY, SZ), (0, -SY, SZ)]
    k.keys(piv, "location", [(SCAN0, -SX), (SCAN1, SX)], index=0)
    for ob in (k.mesh("Scan_Fill", sq, [(0, 1, 2, 3)], fill, piv), k.tubes("Scan_Edges", [sq], 0.0014, edge, piv, cyclic=True)):
        k.show(ob, [(1, False), (SCAN0, True), (SCAN1 + 1, False)])


k.oven_heat([(1, 0), (k.END, 0)])
board = k.board()
load = k.roast([(1, *k.ROASTED), (k.END, *k.ROASTED)])      # stays warm in color: the green wire turns yellow meat lime
load.location, load.rotation_euler[2] = k.ON_BOARD, k.BOARD_TURN
z = k.ON_BOARD[2]
k.keys(load, "location", [(1, z), (LIFT0, z), (LIFT1, z + 0.035), (DOWN, z), (k.END, z)], index=2)

# waves start before frame 1 and run past the end, so they are already rising when the clip is cut in
k.heat_waves(load, -72, 110)
k.heat_waves(load, 80, k.END + 72, strength=0.5)

scan_roast(board)
k.wire_color([(1, k.CYAN), (HALF - 6, k.CYAN), (SCAN1 + 4, k.GREEN_DONE), (k.END, k.GREEN_DONE)])
k.keys(k.strength_of(k.M_WIRE), "default_value", [(SCAN1 - 10, 1.5), (SCAN1 + 6, 3.0), (DOWN, 1.5)])
k.roast_brackets(load, [(1, 1.0), (OPEN0, 1.0), (OPEN1, 1.35), (SNAP0, 1.35), (SNAP1 - 5, 0.96), (SNAP1, 1.0)])
k.keys(k.strength_of(k.M_BRACKET), "default_value", [(SNAP0, 2.2), (SNAP1 - 4, 5.0), (SNAP1 + 18, 2.2)])
k.display([(1, "REST", k.CYAN), (HALF, "SERVED", k.GREEN_DONE)])
k.camera([(1, *k.VIEW_WIDE), (PUSH0, *k.VIEW_WIDE), (PUSH1, *k.VIEW_SERVED), (k.END, *k.VIEW_SERVED)])
k.finish("served_no_sear")
