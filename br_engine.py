"""
Buckshot Roulette - Double or Nothing batch simulator.

Rules are transcribed from the game's own scripts (RoundManager, ItemManager,
DealerIntelligence, ShotgunShooting, ...).  One "batch" is what the game calls a
round: both sides start at the same HP and play reloads until someone hits 0.
A "set" is 3 batches.  The player always acts first in every reload.

The player only gets to see an Observation (public information + a belief over
the hidden shell order), never the true chamber.
"""
import itertools
import random
from collections import Counter
from functools import lru_cache

ITEMS = ['handsaw', 'magnifying glass', 'beer', 'cigarettes', 'handcuffs',
         'expired medicine', 'burner phone', 'adrenaline', 'inverter']
# amount_don from main.tscn: max copies one side may hold at a time
CAP = {'handsaw': 3, 'magnifying glass': 3, 'beer': 2, 'cigarettes': 1,
       'handcuffs': 1, 'expired medicine': 1, 'burner phone': 1,
       'adrenaline': 2, 'inverter': 8}
GRID = 8          # item slots per side
RELOADS = 5       # reload definitions per batch (the 5th repeats forever)


@lru_cache(maxsize=None)
def arrangements(live, blank):
    n = live + blank
    out = []
    for comb in itertools.combinations(range(n), live):
        s = set(comb)
        out.append(tuple('L' if i in s else 'B' for i in range(n)))
    return tuple(out)


class Obs:
    """What the player can see."""
    __slots__ = ('hp_p', 'hp_d', 'maxhp', 'items_p', 'items_d', 'belief', 'n',
                 'p_cuffed', 'd_cuffed', 'p_break', 'd_break', 'sawed', 'reload_i', 'actions')

    def p_live(self, pos=0):
        tot = sum(self.belief.values())
        return sum(c for w, c in self.belief.items() if w[pos] == 'L') / tot


class DealerMem:
    """Dealer variables that live for one BeginDealerTurn()."""
    def __init__(self):
        self.target = ""
        self.known = ""
        self.knows = False
        self.saw = False
        self.med = False
        self.mainfin = False


class Batch:
    def __init__(self, rng=None):
        self.rng = rng or random.Random()
        r = self.rng
        # GenerateRandomBatches() in RoundManager.gd
        self.maxhp = r.randint(2, 4)
        self.hp_p = self.hp_d = self.maxhp
        self.reloads = []
        for _ in range(RELOADS):
            total = r.randint(2, 8)
            live = max(1, total // 2)
            self.reloads.append((live, total - live, r.randint(2, 5)))
        self.reload_i = -1
        self.items_p = []
        self.items_d = []
        self.sawed = False
        self.status = 'play'
        self.steps = 0
        self.next_reload()

    # ------------------------------------------------------------ reloads
    def next_reload(self):
        if self.reload_i < RELOADS - 1:
            self.reload_i += 1
        live, blank, n_items = self.reloads[self.reload_i]
        ch = ['L'] * live + ['B'] * blank
        self.rng.shuffle(ch)                  # insertingInRandomOrder = true
        self.chamber = ch
        self.dmem = [False] * len(ch)
        self.belief = Counter({a: 1 for a in arrangements(live, blank)})
        self.p_cuffed = self.p_break = self.d_cuffed = self.d_break = False
        # item dealing: player first, then dealer
        no_saw = (self.reload_i == 0 and self.maxhp == 2)
        for _ in range(n_items):
            avail = [i for i in ITEMS if self.items_p.count(i) != CAP[i]
                     and not (no_saw and i == 'handsaw')]
            it = self.rng.choice(avail)
            if len(self.items_p) >= GRID:
                break                           # "NO SPACE" ends grabbing
            self.items_p.append(it)
        for _ in range(n_items):
            if len(self.items_d) != GRID:
                avail = [i for i in ITEMS if self.items_d.count(i) != CAP[i]
                         and not (no_saw and i == 'handsaw')]
                self.items_d.append(self.rng.choice(avail))

    # ------------------------------------------------------- shell helpers
    def eject_front(self):
        shell = self.chamber.pop(0)
        self.dmem.pop(0)
        nb = Counter()
        for w, c in self.belief.items():
            if w[0] == shell:
                nb[w[1:]] += c
        self.belief = nb
        return shell

    def reveal(self, pos):
        v = self.chamber[pos]
        self.belief = Counter({w: c for w, c in self.belief.items() if w[pos] == v})

    def invert_front(self):
        self.chamber[0] = 'B' if self.chamber[0] == 'L' else 'L'
        flip = {'L': 'B', 'B': 'L'}
        self.belief = Counter({(flip[w[0]],) + w[1:]: c for w, c in self.belief.items()})

    # ------------------------------------------------------------ observe
    def observe(self):
        o = Obs()
        o.hp_p, o.hp_d, o.maxhp = self.hp_p, self.hp_d, self.maxhp
        o.items_p, o.items_d = list(self.items_p), list(self.items_d)
        o.belief = self.belief
        o.n = len(self.chamber)
        o.p_cuffed, o.d_cuffed, o.sawed = self.p_cuffed, self.d_cuffed, self.sawed
        o.p_break, o.d_break = self.p_break, self.d_break
        o.reload_i = self.reload_i
        o.actions = self.actions()
        return o

    def actions(self):
        acts = [('shoot', 'dealer'), ('shoot', 'self')]
        seen = set()
        for it in self.items_p:
            if it in seen:
                continue
            seen.add(it)
            if it == 'handsaw' and self.sawed:
                continue
            if it == 'handcuffs' and self.d_cuffed:
                continue
            if it == 'adrenaline':
                tg = {x for x in self.items_d if x != 'adrenaline'
                      and not (x == 'handsaw' and self.sawed)
                      and not (x == 'handcuffs' and self.d_cuffed)}
                for x in sorted(tg):
                    acts.append(('use', 'adrenaline', x))
                continue
            acts.append(('use', it))
        return acts

    # ------------------------------------------------------------- player
    def player_item(self, name):
        r = self.rng
        if name == 'magnifying glass':
            self.reveal(0)
        elif name == 'beer':
            self.eject_front()
            if not self.chamber:
                self.next_reload()
        elif name == 'cigarettes':
            self.hp_p = min(self.maxhp, self.hp_p + 1)
        elif name == 'handsaw':
            self.sawed = True
        elif name == 'handcuffs':
            self.d_cuffed, self.d_break = True, False
        elif name == 'expired medicine':
            if r.random() < 0.5:
                self.hp_p = min(self.maxhp, self.hp_p + 2)
            else:
                self.hp_p -= 1
                if self.hp_p <= 0:
                    self.hp_p = 0
                    self.status = 'lost'
        elif name == 'burner phone':
            n = len(self.chamber)
            if n > 1:
                idx = r.randint(1, n - 1)
                if idx in (7, 8):
                    idx -= 1
                self.reveal(idx)
        elif name == 'inverter':
            self.invert_front()

    def apply(self, act):
        assert self.status == 'play'
        self.steps += 1
        if act[0] == 'use':
            if act[1] == 'adrenaline':
                self.items_p.remove('adrenaline')
                self.items_d.remove(act[2])
                self.player_item(act[2])
            else:
                self.items_p.remove(act[1])
                self.player_item(act[1])
            return
        who = act[1]
        shell = self.chamber[0]
        dmg = 2 if self.sawed else 1
        self.eject_front()
        again = False
        if who == 'dealer':
            if shell == 'L':
                self.hp_d = max(0, self.hp_d - dmg)
                if self.hp_d == 0:
                    self.status = 'won'
                    return
        else:
            if shell == 'L':
                self.hp_p = max(0, self.hp_p - dmg)
                if self.hp_p == 0:
                    self.status = 'lost'
                    return
            else:
                again = True
        # EndTurn()
        self.sawed = False
        if not self.chamber:
            self.next_reload()
            return
        if again:
            return
        if self.d_cuffed:
            if not self.d_break:
                self.d_break = True      # dealer skipped; player again
                return
            self.d_cuffed = self.d_break = False
        self.dealer_turn()

    # ------------------------------------------------------------- dealer
    def coinflip(self):
        cl = self.chamber.count('L')
        cb = len(self.chamber) - cl
        if cl == cb:
            return self.rng.randint(0, 1)
        return 1 if cl > cb else 0

    def figure_out_shell(self):
        if self.dmem[0]:
            return True
        cl = self.chamber.count('L')
        cb = len(self.chamber) - cl
        if cl == 0 or cb == 0:
            return True
        for i, m in enumerate(self.dmem):
            if m:
                if self.chamber[i] == 'L':
                    cl -= 1
                else:
                    cb -= 1
        return cl == 0 or cb == 0

    def dealer_turn(self):
        while True:
            while True:
                again = self.dealer_cycle()
                if self.status != 'play':
                    return
                if not (again and self.chamber):
                    break
            self.sawed = False
            if not self.chamber:
                self.next_reload()
                return
            if self.p_cuffed:
                if not self.p_break:
                    self.p_break = True
                    continue            # player skipped; dealer goes again
                self.p_cuffed = self.p_break = False
            return

    def dealer_cycle(self):
        """One BeginDealerTurn(): item loop (DealerChoice recursion) + one shot.
        Returns True if the dealer may go again (blank at himself)."""
        d = DealerMem()
        r = self.rng
        while True:
            if not d.knows:
                d.knows = self.figure_out_shell()
                if d.knows:
                    if self.chamber[0] == 'B':
                        d.known, d.target = 'blank', 'self'
                    else:
                        d.known, d.target = 'live', 'player'
            if len(self.chamber) == 1:
                d.known = 'live' if self.chamber[0] == 'L' else 'blank'
                d.target = 'player' if d.known == 'live' else 'self'
                d.knows = True
            has_cigs = 'cigarettes' in self.items_d
            lst = list(self.items_d)
            if 'adrenaline' in self.items_d:
                lst += self.items_p            # dealer may steal these
            want = None
            for name in lst:
                if name == 'magnifying glass' and not d.knows and len(self.chamber) != 1:
                    want = name
                    d.known = 'live' if self.chamber[0] == 'L' else 'blank'
                    d.target = 'player' if d.known == 'live' else 'self'
                    d.knows = True
                    break
                if name == 'cigarettes' and self.hp_d < self.maxhp:
                    want = name
                    break
                if (name == 'expired medicine' and self.hp_d < self.maxhp
                        and not has_cigs and not d.med and self.hp_d != 1):
                    want = name
                    d.med = True
                    break
                if name == 'beer' and d.known != 'live' and len(self.chamber) != 1:
                    want = name
                    d.knows, d.known = False, ""        # target is NOT reset (game quirk)
                    break
                if name == 'handcuffs' and not self.p_cuffed and len(self.chamber) != 1:
                    want = name
                    self.p_cuffed, self.p_break = True, False
                    break
                if name == 'handsaw' and not self.sawed and d.known == 'live':
                    want = name
                    d.saw = True
                    self.sawed = True
                    break
                if name == 'burner phone' and len(self.chamber) > 2:
                    idx = r.randint(1, len(self.chamber) - 1)
                    if idx == 8:
                        idx -= 1
                    self.dmem[idx] = True
                    want = name
                    break
                if name == 'inverter' and d.knows and d.known == 'blank':
                    want = name
                    d.known, d.target = 'live', 'player'
                    self.invert_front()
                    break
            if want is None:
                d.mainfin = True
            has_saw = 'handsaw' in lst
            if (d.mainfin and not d.saw and has_saw and not self.sawed
                    and d.known != 'blank'):
                if self.coinflip() == 0:
                    d.target = 'self'
                else:
                    want = 'handsaw'
                    d.saw = True
                    d.target = 'player'
                    self.sawed = True
            if want is None:
                break
            # --- use the item (own copy preferred, else steal with adrenaline)
            if want in self.items_d:
                self.items_d.remove(want)
            else:
                self.items_d.remove('adrenaline')
                self.items_p.remove(want)
            if want == 'cigarettes':
                self.hp_d = min(self.maxhp, self.hp_d + 1)
            elif want == 'expired medicine':
                if r.random() < 0.5:
                    self.hp_d = min(self.maxhp, self.hp_d + 2)
                else:
                    self.hp_d -= 1
            elif want == 'beer':
                self.eject_front()
        # --- shoot
        if d.target == "":
            tgt = 'self' if self.coinflip() == 0 else 'player'
        else:
            tgt = d.target
        shell = self.chamber[0]
        dmg = 2 if self.sawed else 1
        self.eject_front()
        if tgt == 'self':
            if shell == 'L':
                self.hp_d = max(0, self.hp_d - dmg)
                if self.hp_d == 0:
                    self.status = 'won'
                return False
            return True
        if shell == 'L':
            self.hp_p = max(0, self.hp_p - dmg)
            if self.hp_p == 0:
                self.status = 'lost'
        return False


def play_batch(policy, rng, max_steps=400):
    b = Batch(rng)
    while b.status == 'play' and b.steps < max_steps:
        act = policy(b.observe())
        b.apply(act)
    return b


def evaluate(policy, n=5000, seed=1):
    wins = 0
    for i in range(n):
        wins += play_batch(policy, random.Random(seed * 1000003 + i)).status == 'won'
    return wins / n


def world_from_obs(o, rng):
    """Build a simulated Batch consistent with what the player knows.
    Hidden things are sampled: true shell order (from the belief), the order of
    the dealer's items, the dealer's burner-phone memory (assumed empty) and all
    future reloads."""
    b = Batch.__new__(Batch)
    b.rng = rng
    b.maxhp, b.hp_p, b.hp_d = o.maxhp, o.hp_p, o.hp_d
    b.reloads = []
    for _ in range(RELOADS):
        total = rng.randint(2, 8)
        live = max(1, total // 2)
        b.reloads.append((live, total - live, rng.randint(2, 5)))
    b.reload_i = o.reload_i
    b.items_p = list(o.items_p)
    b.items_d = list(o.items_d)
    rng.shuffle(b.items_d)
    b.sawed = o.sawed
    b.p_cuffed, b.d_cuffed, b.p_break, b.d_break = o.p_cuffed, o.d_cuffed, o.p_break, o.d_break
    worlds = list(o.belief.keys())
    weights = list(o.belief.values())
    b.chamber = list(rng.choices(worlds, weights)[0])
    b.dmem = [False] * len(b.chamber)
    b.belief = o.belief
    b.status = 'play'
    b.steps = 0
    return b
