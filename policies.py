import random
from br_engine import evaluate


def random_policy(o):
    return random.choice(o.actions)


def shoot_dealer_policy(o):
    return ('shoot', 'dealer')


def heuristic(o):
    """Hand-written baseline: heal, cuff, gather info, then act on odds."""
    items, p, n = o.items_p, o.p_live(), o.n
    has = items.__contains__
    known_live, known_blank = p == 1.0, p == 0.0

    if has('cigarettes') and o.hp_p < o.maxhp:
        return ('use', 'cigarettes')
    if has('expired medicine') and o.hp_p >= 2 and o.maxhp - o.hp_p >= 2:
        return ('use', 'expired medicine')
    if has('handcuffs') and not o.d_cuffed and n >= 2:
        return ('use', 'handcuffs')

    if not (known_live or known_blank):
        if has('magnifying glass') and n >= 2:
            return ('use', 'magnifying glass')
        if has('burner phone') and n >= 3:
            return ('use', 'burner phone')
        if has('adrenaline'):
            for want in ('magnifying glass', 'cigarettes', 'handcuffs'):
                a = ('use', 'adrenaline', want)
                if a in o.actions and (want != 'cigarettes' or o.hp_p < o.maxhp) \
                        and (want != 'handcuffs' or n >= 2):
                    return a

    if known_live:
        if has('handsaw') and not o.sawed and o.hp_d >= 2:
            return ('use', 'handsaw')
        return ('shoot', 'dealer')
    if known_blank:
        return ('shoot', 'self')

    if has('beer') and 0.3 <= p <= 0.7 and n >= 2:
        return ('use', 'beer')
    if has('inverter') and p <= 0.25:
        return ('use', 'inverter')
    if p > 0.5:
        if has('handsaw') and not o.sawed and o.hp_d >= 2 and p >= 0.67:
            return ('use', 'handsaw')
        return ('shoot', 'dealer')
    return ('shoot', 'self')


if __name__ == '__main__':
    import sys
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 3000
    for name, pol in [('random', random_policy), ('always shoot dealer', shoot_dealer_policy),
                      ('heuristic', heuristic)]:
        w = evaluate(pol, n)
        print(f"{name:22s} batch win rate {w:6.1%}   18 in a row: {w**18:7.3%}")


# ---------------------------------------------------------------- rollouts
import random as _random
from br_engine import world_from_obs, play_batch, evaluate


import json as _json, os as _os
from tuned import make_heuristic as _make_heuristic, DEFAULT as _DEFAULT
_pp = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), 'tuned_params.json')
heuristic_tuned = _make_heuristic(_json.load(open(_pp)) if _os.path.exists(_pp) else _DEFAULT)


def prune_actions(o, acts, force_info=False):
    """Drop moves that are clearly useless or harmful so sampling noise cannot pick them."""
    p, n = o.p_live(), o.n
    unknown = 0.0 < p < 1.0
    has_mag = 'magnifying glass' in o.items_p
    has_burner = 'burner phone' in o.items_p
    keep = []
    for a in acts:
        if a[0] == 'use':
            it = a[1]
            if it == 'magnifying glass' and not unknown:
                continue
            if it == 'burner phone' and n <= 2:
                continue
            if it == 'beer' and not unknown:
                continue
            if it == 'inverter' and (p == 1.0 or 0.5 <= p < 1.0):
                continue
            if it == 'handsaw' and o.hp_d <= 1:
                continue
            if it == 'cigarettes' and o.hp_p >= o.maxhp:
                continue
            if it == 'expired medicine' and (o.hp_p <= 1 or o.hp_p >= o.maxhp):
                continue
            if it == 'handcuffs' and n <= 1:
                continue
        elif force_info and unknown and a[0] == 'shoot':
            if (has_mag and n >= 2) or (has_burner and n >= 3):
                continue                       # free information first
        keep.append(a)
    return keep or acts


def make_rollout_policy(n_rollouts=60, base=None, seed=0, margin=0.06, guards=True, force_info=False):
    """Choose the move whose simulated futures win most often (same sampled worlds for every move).
    guards:  remove clearly useless moves first.
    margin:  only leave the base rules' move if another move beats it by this much (win-rate units)."""
    if base is None:
        base = heuristic_tuned
    counter = [seed]

    def policy(o):
        acts = prune_actions(o, o.actions, force_info) if guards else o.actions
        if len(acts) == 1:
            return acts[0]
        counter[0] += 1
        base_seed = counter[0] * 7919
        score = {a: 0 for a in acts}
        for k in range(n_rollouts):
            for a in acts:
                w = world_from_obs(o, _random.Random(base_seed + k))
                w.rng = _random.Random(base_seed * 31 + k * 17 + 1)
                w.apply(a)
                while w.status == 'play' and w.steps < 300:
                    w.apply(base(w.observe()))
                score[a] += (w.status == 'won')
        best = max(acts, key=lambda a: score[a])
        if margin > 0:
            a0 = base(o)
            if a0 in score and score[best] - score[a0] < margin * n_rollouts:
                return a0
        return best
    return policy
