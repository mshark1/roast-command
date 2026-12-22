"""Stand-in for rtl_433 in tests: prints a fixture file to stdout then exits.

usage: python fake_rtl433.py FIXTURE [EXIT_CODE [MODE]]

MODE "hang" prints the fixture, then sleeps without exiting (a dongle that failed on USB); MODE "drip" prints
one line every 0.15 s instead of all at once; MODE "quiet" prints nothing for 2 s (a radio with no probe on), then exits.
"""
import sys
import time

print("rtl_433 version fake", file=sys.stderr)
mode = sys.argv[3] if len(sys.argv) > 3 else ""
if mode == "quiet":
    time.sleep(2)
    sys.exit(0)
with open(sys.argv[1], encoding="utf-8") as f:
    for line in f:
        sys.stdout.write(line)
        if mode == "drip":
            sys.stdout.flush()
            time.sleep(0.15)
sys.stdout.flush()
if mode == "hang":
    time.sleep(600)
sys.exit(int(sys.argv[2]) if len(sys.argv) > 2 else 0)
