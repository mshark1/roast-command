# Rest -> sear preheat: the empty oven climbs to searing heat while the roast rests outside. How to run it: ../README.md.
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import transition_kit as k  # noqa: E402

LEAVE0, LEAVE1 = 10, 26         # attention leaves the roast: its brackets shrink away
WARM0, WARM1 = 24, 36           # first step: the coils light to roasting heat
SCAN0, SCAN1 = 74, 108          # scan sweep; the phase flips halfway
FLIP = (SCAN0 + SCAN1) // 2
SEAR0, SEAR1 = FLIP - 5, FLIP + 5   # second step: the coils flare to searing heat as the text flips
LOCK0, LOCK1 = 110, 130         # brackets close in on the oven
PUSH0, PUSH1, BACK0, BACK1 = 14, 82, 112, 168   # camera moves in on the oven and returns

# each step overshoots and flickers before it holds
k.oven_heat([(1, 0), (WARM0, 0), (WARM1, 1.25), (WARM1 + 5, 0.8), (WARM1 + 10, 1.08), (WARM1 + 16, 1), (SEAR0, 1),
             (SEAR1, 2.5), (SEAR1 + 5, 1.75), (SEAR1 + 10, 2.2), (SEAR1 + 16, 1.95), (SEAR1 + 24, 2), (k.END, 2)])

k.board()
load = k.roast([(1, *k.ROASTED), (8, *k.ROASTED), (172, *k.RESTED), (k.END, *k.RESTED)])
load.location, load.rotation_euler[2] = k.ON_BOARD, k.BOARD_TURN
# the roast's waves are already rising at frame 1 and fade to a faint few; the oven's take over
k.heat_waves(load, -40, 84)
k.heat_waves(load, 70, k.END + 40, n=3, width=0.09, strength=0.35)
# in the oven: waves off the coils, seen through the window, then stronger and also off the top; gone before the clip ends
cavity = k.empty("Cavity_Heat", (0, -0.06, k.RACK_Z))
k.heat_waves(cavity, WARM1 - 10, SEAR1 + 20, n=6, width=0.32, z=0.0, rise=0.15, strength=2.0)
k.heat_waves(cavity, SEAR1 - 14, 172, n=9, width=0.36, z=0.0, rise=0.17, strength=6.0)
top = k.empty("Top_Heat", (0, -0.10, k.TOP))
top.scale = (1, 1, 0.55)        # low, to stay inside the frame
k.heat_waves(top, SEAR1 - 10, 172, k.HOT, n=8, width=0.46, z=0.01, rise=0.03, strength=5.0)

k.roast_brackets(load, [(LEAVE0, 1.0), (LEAVE1, 0.0)])
k.scan_oven(SCAN0, SCAN1)
k.display([(1, "REST", k.CYAN), (FLIP, "SEAR PREHEAT", k.AMBER)])
k.oven_brackets(LOCK0, LOCK1)
CLOSE = ((0.98, -2.02, 0.78), (0.0, -0.40, 0.212))   # lower and nearer: more window, with the board still in frame
k.camera([(1, *k.VIEW_WIDE), (PUSH0, *k.VIEW_WIDE), (PUSH1, *CLOSE), (BACK0, *CLOSE), (BACK1, *k.VIEW_WIDE), (k.END, *k.VIEW_WIDE)])
k.finish("preheat")
