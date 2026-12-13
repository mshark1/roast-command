"""Stand-in for rtl_433 in tests: prints a fixture file to stdout then exits.

usage: python fake_rtl433.py FIXTURE [EXIT_CODE]
"""
import sys

print("rtl_433 version fake", file=sys.stderr)
with open(sys.argv[1], encoding="utf-8") as f:
    for line in f:
        sys.stdout.write(line)
sys.stdout.flush()
sys.exit(int(sys.argv[2]) if len(sys.argv) > 2 else 0)
