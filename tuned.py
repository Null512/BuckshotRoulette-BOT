"""Parameterised version of the hand-written rules, plus a search that tunes them in the simulator."""
import random
from br_engine import Batch, play_batch

DEFAULT = dict(cig_gap=1, med_hp=2, med_gap=2, cuff_n=2, burner_n=3, beer_lo=0.30, beer_hi=0.70,
               inv_p=0.25, dealer_p=0.50, saw_p=0.67, saw_hp=2, hp1_self_p=0.0, inv_blank=0, adr_order=0)

ADR_ORDERS = [('magnifying glass', 'cigarettes', 'handcuffs'),
              ('cigarettes', 'magnifying glass', 'handcuffs'),
              ('handcuffs', 'magnifying glass', 'cigarettes'),
              ('magnifying glass', 'handcuffs', 'handsaw', 'cigarettes', 'beer')]


def make_heuristic(P):
    def h(o):
        items, p, n = o.items_p, o.p_live(), o.n
        has = items.__contains__
        kl, kb = p == 1.0, p == 0.0
        if has('cigarettes') and o.maxhp - o.hp_p >= P['cig_gap']:
            return ('use', 'cigarettes')
        if has('expired medicine') and o.hp_p >= P['med_hp'] and o.maxhp - o.hp_p >= P['med_gap']:
            return ('use', 'expired medicine')
        if has('handcuffs') and not o.d_cuffed and n >= P['cuff_n']:
            return ('use', 'handcuffs')
        if not (kl or kb):
            if has('magnifying glass') and n >= 2:
                return ('use', 'magnifying glass')
            if has('burner phone') and n >= P['burner_n']:
                return ('use', 'burner phone')
            if has('adrenaline'):
                for want in ADR_ORDERS[P['adr_order']]:
                    a = ('use', 'adrenaline', want)
                    if a in o.actions and (want != 'cigarettes' or o.maxhp - o.hp_p >= P['cig_gap']) \
                            and (want != 'handcuffs' or n >= P['cuff_n']):
                        return a
        if kl:
            if has('handsaw') and not o.sawed and o.hp_d >= P['saw_hp']:
                return ('use', 'handsaw')
            return ('shoot', 'dealer')
        if kb:
            if P['inv_blank'] and has('inverter') and o.hp_d <= P['inv_blank']:
                return ('use', 'inverter')
            return ('shoot', 'self')
        if has('beer') and P['beer_lo'] <= p <= P['beer_hi'] and n >= 2:
            return ('use', 'beer')
        if has('inverter') and p <= P['inv_p']:
            return ('use', 'inverter')
        if p > P['dealer_p']:
            if has('handsaw') and not o.sawed and o.hp_d >= P['saw_hp'] and p >= P['saw_p']:
                return ('use', 'handsaw')
            return ('shoot', 'dealer')
        if o.hp_p == 1 and p > P['hp1_self_p']:
            return ('shoot', 'dealer')
        return ('shoot', 'self')
    return h


def score(P, n=4000, seed=5):
    pol = make_heuristic(P)
    w = 0
    for i in range(n):
        w += play_batch(pol, random.Random(seed * 1000003 + i)).status == 'won'
    return w / n


GRID = dict(cig_gap=[1, 2], med_hp=[2, 3, 4], med_gap=[1, 2, 3], cuff_n=[2, 3, 4], burner_n=[3, 4, 5],
            beer_lo=[0.2, 0.3, 0.4], beer_hi=[0.6, 0.7, 0.8], inv_p=[0.0, 0.15, 0.25, 0.34, 0.45],
            dealer_p=[0.34, 0.4, 0.5, 0.6], saw_p=[0.5, 0.6, 0.67, 0.8, 1.0], saw_hp=[2, 3],
            hp1_self_p=[0.0, 0.15, 0.3, 0.45], inv_blank=[0, 1, 2, 4], adr_order=[0, 1, 2, 3])

if __name__ == '__main__':
    import json, time
    P = dict(DEFAULT)
    best = score(P)
    print(f"start {best:.1%}", flush=True)
    t0 = time.time()
    for rnd in range(2):
        for k, vals in GRID.items():
            for v in vals:
                if v == P[k]:
                    continue
                Q = dict(P); Q[k] = v
                s = score(Q)
                if s > best + 0.003:
                    best, P = s, Q
                    print(f"[{time.time()-t0:3.0f}s] {k}={v} -> {best:.1%}", flush=True)
        print(f"round {rnd} done: {best:.1%}", flush=True)
    json.dump(P, open('tuned_params.json', 'w'))
    print("TUNED", P)
