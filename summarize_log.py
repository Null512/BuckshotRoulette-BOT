#!/usr/bin/env python3
"""Summarise a play_log.jsonl written by bot_driver.py.

  python3 summarize_log.py play_log.jsonl            overview, per-run table, questionable-move counts
  python3 summarize_log.py play_log.jsonl --deaths   also show the last decisions before every loss
"""
import json
import math
import sys
from collections import Counter

MILLION = 1_000_000


def load(path):
    return [json.loads(l) for l in open(path) if l.strip()]


def split_runs(evs):
    runs, cur = [], []
    for e in evs:
        cur.append(e)
        if e["ev"] == "run_over":
            runs.append(cur)
            cur = []
    if any(e["ev"] in ("decision", "double") for e in cur):
        runs.append(cur)        # a run still in progress when the log ended
    return runs


def fmt(e):
    pl = e["p_live"]
    k = "LIVE" if pl == 1 else "blank" if pl == 0 else f"{pl:.0%}"
    return (f"HP {e['hp'][0]}-{e['hp'][1]} shells={e['chamber']} p(live)={k:>5}  you{e['items_p']}  "
            f"dealer{e['items_d']}  ->  {' '.join(e['action'])}")


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return
    evs = load(sys.argv[1])
    show_deaths = "--deaths" in sys.argv
    dec = [e for e in evs if e["ev"] == "decision"]
    runs = split_runs(evs)
    minutes = (evs[-1]["t"] - evs[0]["t"]) / 60 if evs else 0
    print(f"{len(evs)} log lines, {len(dec)} decisions, {minutes:.0f} minutes, "
          f"{sum(1 for e in evs if e['ev'] == 'click' and not e['ok'])} refused clicks\n")

    won = lost = 0
    best = 0
    print("run | sets cleared | died in batch | first payout (clock) | score at end | batches won")
    for i, r in enumerate(runs, 1):
        doubles = [e for e in r if e["ev"] == "double"]
        d = [e for e in r if e["ev"] == "decision"]
        over = [e for e in r if e["ev"] == "run_over"]
        sets = len(doubles)
        died = d[-1]["batch"] if (d and over) else None
        w = 3 * sets + (died or 0)
        won += w
        lost += 1 if over else 0
        fp = doubles[0]["score"] if doubles else None
        clock = f"{round((70000 - fp) * 600 / 40000)} s" if fp else "-"
        end_score = doubles[-1]["score"] if doubles else 0
        best = max(best, end_score)
        status = f"died in batch {died}" if over else "(still running)"
        need = ""
        if fp and fp < 31250:
            need = "  <- slow first set: needs 6 doublings"
        print(f"{i:3d} | {sets:^12d} | {status:^13s} | {str(fp) if fp else '-':>7s} ({clock:>6s}) | {end_score:>10d} | {w:>3d}{need}")
    n = won + lost
    if n:
        p = won / n
        se = math.sqrt(p * (1 - p) / n)
        print(f"\nBATCH RECORD: won {won}, lost {lost}  ->  {p:.1%}  (95% range {max(0, p - 1.96 * se):.0%}-{min(1, p + 1.96 * se):.0%}, n={n})")
        print(f"Chance to chain 18 batches at this rate: {p ** 18:.1%}   (simulator expectation: about 87% per batch)")
    print(f"Best score reached: {best:,}   ({'>= 1M!' if best >= MILLION else f'{best / MILLION:.0%} of the way'})")

    # questionable-move counters
    flags, examples = Counter(), {}
    for e in dec:
        a, p, n_, hp = e["action"], e["p_live"], e["chamber"], e["hp"][0]
        P = e["items_p"]

        def flag(k):
            flags[k] += 1
            examples.setdefault(k, []).append(e)
        if a == ["use", "inverter"] and 0 < p < 1 and p >= 0.5:
            flag("inverter used when live odds are 50% or more")
        if a == ["use", "burner phone"] and n_ <= 2:
            flag("burner phone with 2 or fewer shells")
        if a == ["use", "magnifying glass"] and p in (0.0, 1.0):
            flag("magnifier on an already-known shell")
        if a == ["shoot", "self"] and p >= 0.5:
            flag("shot self with live odds of 50% or more")
        if a == ["shoot", "dealer"] and p == 0.0 and n_ > 1:
            flag("shot dealer with a known blank")
        if a[0] == "shoot" and 0 < p < 1 and "magnifying glass" in P:
            flag("shot at unknown odds while holding a magnifier")
        if a == ["use", "beer"] and p in (0.0, 1.0):
            flag("beer on a known shell")
        if a == ["use", "handsaw"] and e["hp"][1] == 1:
            flag("handsaw against a 1-HP dealer")
        if a == ["use", "expired medicine"] and hp == 1:
            flag("expired medicine at 1 HP (50% death)")
    if dec:
        print("\nMoves that look questionable (many are harmless near-ties):")
        for k, v in flags.most_common():
            print(f"  {v:4d} ({v / len(dec):5.1%})  {k}")

    if show_deaths:
        print("\nLast decisions before each loss:")
        for i, r in enumerate(runs, 1):
            d = [e for e in r if e["ev"] == "decision"]
            if d and any(e["ev"] == "run_over" for e in r):
                print(f"\n run {i} (died in batch {d[-1]['batch']}):")
                for e in d[-5:]:
                    print("   ", fmt(e))


if __name__ == "__main__":
    main()
