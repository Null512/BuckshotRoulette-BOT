#!/usr/bin/env python3
"""Watch the game through the hook. Never clicks anything.

Usage:  python3 observe.py            (leave it running while you play normally)
Stop with Ctrl+C.  Everything is also saved to observe_log.jsonl - send me that file.
"""
import json
import sys
import time
from hook_client import HookClient

LOG = "observe_log.jsonl"


def brief(st):
    if not st.get("ready"):
        return f"scene={st.get('scene')}  (game logic not found in this scene yet)"
    clicks = ", ".join(sorted({f"{c['alias']}" + (f":{c['item']}" if c['item'] else "")
                               + (f"@{c['side']}" if c['side'] else "")
                               + (f"#{c['grid']}" if c['grid'] >= 0 else "")
                               for c in st["click"]})) or "-"
    return (f"batch {st['batch']} reload {st['reload']}  HP you {st['hp_p']}/{st['maxhp']} dealer {st['hp_d']}  "
            f"shells {st['chamber']}  you:{st['items_p']} dealer:{st['items_d']}  "
            f"cuffs(p/d) {int(st['p_cuffed'])}/{int(st['d_cuffed'])} sawed {int(st['sawed'])}  "
            f"score {st['endscore']}  CLICKABLE: {clicks}")


def main():
    print("Waiting for the game (start it from Steam)...")
    c = HookClient(timeout=3600)
    print("Connected. Play normally; Ctrl+C to stop.\n")
    last = None
    with open(LOG, "a") as f:
        try:
            while True:
                for ev in c.events():
                    f.write(json.dumps({"t": round(time.time(), 3), **ev}) + "\n")
                    f.flush()
                    if ev["ev"] == "state":
                        line = brief(ev)
                        key = line.replace(f"score {ev.get('endscore')}", "")
                        if key != last:
                            print(time.strftime("%H:%M:%S"), line)
                            last = key
                    elif ev["ev"] not in ("hello",):
                        print(time.strftime("%H:%M:%S"), "EVENT", {k: v for k, v in ev.items() if k != "ev"}, ev["ev"])
                time.sleep(0.02)
        except KeyboardInterrupt:
            print("\nstopped.")


if __name__ == "__main__":
    main()
