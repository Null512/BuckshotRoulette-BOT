import json, time
import tuned
from tuned import score
P = json.load(open('tuned_params.json'))
GRID = dict(dealer_p=[0.2, 0.25, 0.3, 0.34, 0.38, 0.42], inv_p=[0.34, 0.4, 0.45, 0.5, 0.6, 0.7],
            saw_p=[0.34, 0.4, 0.5, 0.6], saw_hp=[2, 3], inv_blank=[0, 1, 2, 3],
            beer_lo=[0.2, 0.25, 0.3, 0.35], beer_hi=[0.5, 0.6, 0.7, 0.8], hp1_self_p=[0.0, 0.1, 0.2, 0.3],
            med_hp=[2, 3], med_gap=[1, 2, 3], cuff_n=[2, 3], burner_n=[3, 4], cig_gap=[1, 2], adr_order=[0, 1, 2, 3])
N, SEED = 8000, 91
best = score(P, N, SEED); print(f"start {best:.1%}", flush=True)
t0 = time.time()
for rnd in range(3):
    changed = False
    for k, vals in GRID.items():
        for v in vals:
            if v == P[k]:
                continue
            Q = dict(P); Q[k] = v
            s = score(Q, N, SEED)
            if s > best + 0.002:
                best, P, changed = s, Q, True
                print(f"[{time.time()-t0:3.0f}s] {k}={v} -> {best:.1%}", flush=True)
    print(f"round {rnd}: {best:.1%}", flush=True)
    if not changed:
        break
json.dump(P, open('tuned_params2.json', 'w'))
print("TUNED2", P, flush=True)
