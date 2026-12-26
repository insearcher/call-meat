"""Stands in for a call. The brief decides what happens."""
import json
import sys
import time

brief = json.loads(sys.stdin.readline())["news"]


def emit(**event):
    print(json.dumps(event), flush=True)


print("noise that is not JSON", flush=True)
emit(event="ringing")
if "crash" in brief:
    sys.exit(3)
if "missed" in brief:
    emit(event="messaged")
    emit(event="outcome", outcome="no_answer")
else:
    emit(event="answered")
    time.sleep(0.3)
    emit(event="ended", seconds=7, by="owner")
    emit(event="outcome", outcome="answered")
