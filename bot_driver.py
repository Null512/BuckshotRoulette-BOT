#!/usr/bin/env python3
"""Plays Buckshot Roulette (Double or Nothing) through the in-game hook.

  python3 bot_driver.py --dry                 suggest moves only, never clicks (play by hand and compare)
  python3 bot_driver.py                       play (needs:  ./install_hook.sh click-on)
  python3 bot_driver.py --goal cashout        stop at the first score above $1,000,000 (achievement 1)
  python3 bot_driver.py --goal die            at $1,000,000+ say Yes, then lose on purpose (achievement 2)

Stop with Ctrl+C.  A decision log is written to play_log.jsonl.
"""
import argparse
import json
import sys
import time
from collections import Counter

from br_engine import Obs, arrangements
from hook_client import HookClient
import policies

SIGN_NAME = ["b", "o", "t"]      # never "god" / "dealer" (special-cased by the game)
MILLION = 1_000_000


def legal_actions(o):
    acts = [('shoot', 'dealer'), ('shoot', 'self')]
    seen = set()
    for it in o.items_p:
        if it in seen:
            continue
        seen.add(it)
        if it == 'handsaw' and o.sawed:
            continue
        if it == 'handcuffs' and o.d_cuffed:
            continue
        if it == 'adrenaline':
            tg = {x for x in o.items_d if x != 'adrenaline'
                  and not (x == 'handsaw' and o.sawed)
                  and not (x == 'handcuffs' and o.d_cuffed)}
            for x in sorted(tg):
                acts.append(('use', 'adrenaline', x))
            continue
        acts.append(('use', it))
    return acts


def arm_guard(client, on=True, timeout=3.0):
    """Ask the hook to keep the game's 'post this score to the Steam leaderboard' flag switched off.
    Returns True only if the hook confirms (an older hook does not know the command)."""
    client.send(cmd="block_upload", on=on)
    ack = client.wait(lambda e: e["ev"] in ("block_upload", "error"), timeout)
    return bool(ack and ack["ev"] == "block_upload" and ack.get("supported"))


class Tracker:
    """What the player knows about the hidden shells, rebuilt from the hook's public events."""

    def __init__(self):
        self.belief = None
        self.live_total = self.blank_total = 0
        self.removed_live = self.removed_blank = 0
        self.inv_prev = None
        self.inv_key = None
        self.expected_inv_drop = 0
        self.notes = []

    # -- events
    def on_reload(self, live, blank):
        self.live_total, self.blank_total = live, blank
        self.removed_live = self.removed_blank = 0
        self.belief = Counter({a: 1 for a in arrangements(live, blank)}) if live + blank > 0 else None

    def on_removed(self, shell):
        s = 'L' if shell == 'live' else 'B'
        if s == 'L':
            self.removed_live += 1
        else:
            self.removed_blank += 1
        if self.belief is None:
            return
        nb = Counter()
        for w, c in self.belief.items():
            if w[0] == s:
                nb[w[1:]] += c
        self.belief = nb if nb else None
        if self.belief is None:
            self.notes.append("belief became inconsistent after a removed shell; will resync")

    def on_reveal(self, pos, shell):
        if self.belief is None:
            return
        s = 'L' if shell == 'live' else 'B'
        nb = Counter({w: c for w, c in self.belief.items() if len(w) > pos and w[pos] == s})
        if nb:
            self.belief = nb

    def flip_front(self):
        if self.belief is None:
            return
        flip = {'L': 'B', 'B': 'L'}
        self.belief = Counter({(flip[w[0]],) + w[1:]: c for w, c in self.belief.items()})

    def fallback(self, ch):
        """Last resort: rebuild a belief from the remaining shell count and the reload's totals."""
        if ch <= 0:
            return False
        if self.live_total + self.blank_total > 0:
            rem_l = max(0, min(ch, self.live_total - self.removed_live))
        else:
            rem_l = ch // 2
        self.belief = Counter({a: 1 for a in arrangements(rem_l, ch - rem_l)})
        return True

    # -- state
    def on_state(self, st):
        if not st.get('ready') or st.get('maxhp', 0) == 0:
            return
        ch = st['chamber']
        active = st['hp_p'] > 0 and st['hp_d'] > 0
        # late join / resync: nothing fired yet -> counts alone describe the belief
        if self.belief is None and active and ch > 0:
            rl, rb = st.get('reload_live', 0), st.get('reload_blank', 0)
            if rl + rb == ch and self.removed_live == self.removed_blank == 0:
                self.on_reload(rl, rb)
            else:
                rem_l, rem_b = self.live_total - self.removed_live, self.blank_total - self.removed_blank
                if rem_l >= 0 and rem_b >= 0 and rem_l + rem_b == ch and ch > 0 and self.live_total + self.blank_total > 0:
                    self.belief = Counter({a: 1 for a in arrangements(rem_l, rem_b)})
        if self.belief is not None and active and ch > 0:
            n = len(next(iter(self.belief)))
            if n != ch:
                self.belief = None
        # somebody used an inverter (dealer, or our own steal) -> front shell flipped
        key = (st['batch'], st['reload'])
        inv = st['items_p'].count('inverter') + st['items_d'].count('inverter')
        if self.inv_key == key and self.inv_prev is not None and inv < self.inv_prev and active and ch > 0:
            drops = (self.inv_prev - inv) - self.expected_inv_drop
            for _ in range(max(0, drops)):
                self.flip_front()
            self.expected_inv_drop = 0
        elif self.inv_key != key:
            self.expected_inv_drop = 0
        self.inv_prev, self.inv_key = inv, key


def build_obs(st, belief):
    o = Obs()
    o.hp_p, o.hp_d, o.maxhp = st['hp_p'], st['hp_d'], st['maxhp']
    o.items_p, o.items_d = list(st['items_p']), list(st['items_d'])
    o.belief = belief
    o.n = st['chamber']
    o.p_cuffed, o.d_cuffed = st['p_cuffed'], st['d_cuffed']
    o.p_break, o.d_break = st['p_break'], st['d_break']
    o.sawed = st['sawed']
    o.reload_i = st['reload']
    o.actions = legal_actions(o)
    return o


class Driver:
    def __init__(self, client, policy, dry=False, goal="cashout", log_path="play_log.jsonl", verbose=True,
                 allow_upload=False):
        self.c = client
        self.allow_upload = allow_upload
        self.policy = policy
        self.dry = dry
        self.goal = goal
        self.tr = Tracker()
        self.log = open(log_path, "a") if log_path else None
        self.verbose = verbose
        self.pending_shoot = None
        self.pending_steal = None
        self.pending_since = 0.0
        self.sign_ready_at = None
        self.sign_idx = 0
        self.suicide = False
        self.last_turn_key = None
        self.in_game = False
        self.last_score = 0
        self.stats = Counter()
        self.last_wait_msg = None
        self.lost_belief_since = None
        self.goal_done = False
        self.prev_hp_d = None
        self.last_activity = time.time()
        self.last_key = None
        self.last_stall_warn = 0.0
        self.last_status = time.time()
        self.started = time.time()

    # ---------------------------------------------------------------- plumbing
    def say(self, msg):
        if self.verbose:
            print(time.strftime("%H:%M:%S"), msg, flush=True)

    def jlog(self, **kw):
        if self.log:
            self.log.write(json.dumps({"t": round(time.time(), 2), **kw}) + "\n")
            self.log.flush()

    def pump(self):
        for ev in self.c.events():
            k = ev["ev"]
            if k == "reload":
                self.tr.on_reload(ev["live"], ev["blank"])
            elif k == "shell_removed":
                self.tr.on_removed(ev["shell"])
            elif k == "chamber_cleared":
                self.tr.belief = None
            elif k == "reveal":
                self.tr.on_reveal(ev["pos"], ev["shell"])
                self.say(f"   (reveal: shell #{ev['pos'] + 1} is {ev['shell']})")
            elif k == "state":
                self.tr.on_state(ev)
                self._track_run(ev)

    def _track_run(self, st):
        if st.get("ready") and st.get("maxhp", 0) > 0:
            self.in_game = True
            self.last_score = st.get("endscore", 0) or self.last_score
            if self.prev_hp_d is not None and self.prev_hp_d > 0 and st["hp_d"] == 0 and st["hp_p"] > 0:
                self.stats["batches_won"] += 1
                self.say(f"   batch won (HP {st['hp_p']} left)")
                self.jlog(ev="batch_won", hp_left=st["hp_p"], score=st.get("endscore"))
            self.prev_hp_d = st["hp_d"]
        elif st.get("ready") and self.in_game and st.get("maxhp", 0) == 0 and st["hp_p"] == 0:
            was_suicide = self.suicide
            self.stats["runs"] += 1
            self.stats["batches_lost"] += 1
            self.say(f"=== run over (last score {self.last_score}) - starting again ===")
            self.jlog(ev="batch_lost")
            self.jlog(ev="run_over", score=self.last_score, deliberate=was_suicide)
            if was_suicide and self.last_score > MILLION:
                self.say(f"*** GOAL REACHED: died on purpose with {self.last_score} (> 1,000,000). The 'die with a million' "
                         f"achievement should unlock - check Steam. ***")
                self.jlog(ev="goal_reached", goal="die", score=self.last_score)
                self.goal_done = True
            self.in_game = False
            self.prev_hp_d = None
            self.tr = Tracker()
            self.pending_shoot = self.pending_steal = None
            self.sign_ready_at, self.sign_idx, self.suicide = None, 0, False
            self.last_score = 0

    def state(self):
        return self.c.state

    def wait_for(self, pred, timeout):
        end = time.time() + timeout
        while time.time() < end:
            self.pump()
            if pred(self.state()):
                return True
            time.sleep(0.03)
        return False

    @staticmethod
    def entries(st, alias=None, item=None, side=None, grid=None, key=None):
        out = []
        for c in st.get("click", []):
            if c.get("invalid"):
                continue
            if alias is not None and c["alias"] != alias:
                continue
            if item is not None and c["item"] != item:
                continue
            if side is not None and c["side"] != side:
                continue
            if grid is not None and (c["grid"] >= 0) != grid:
                continue
            if key is not None and c.get("key") != key:
                continue
            out.append(c)
        return out

    def click(self, entry, why=""):
        label = entry["alias"] + (f":{entry['item']}" if entry["item"] else "") + (f"#{entry['grid']}" if entry["grid"] >= 0 else "") \
            + (f"[{entry['key']}]" if entry.get("key") else "")
        if self.dry:
            return False
        res = self.c.click(entry)
        ok = bool(res and res.get("ok"))
        if not ok:
            self.say(f"   click on {label} refused: {res.get('why') if res else 'no reply'}")
        self.jlog(ev="click", target=label, ok=ok, why=why)
        return ok

    # ---------------------------------------------------------------- one step
    def step(self):
        st = self.state()
        if not st.get("ready"):
            return False
        if st.get("maxhp", 0) == 0:
            return self.intro(st)
        # in game ------------------------------------------------------------
        if self.pending_shoot or self.pending_steal:
            if time.time() - self.pending_since > 15:
                self.say("   (gave up waiting on a pending action; resetting)")
                self.pending_shoot = self.pending_steal = None
        e = self.entries(st, alias="double yes")
        if e:
            return self.double_prompt(st)
        e = self.entries(st, alias="briefcase intake")
        if e:
            self.click(e[0], "grab item")
            self.wait_for(lambda s: not self.entries(s, alias="briefcase intake"), 3)
            return True
        g = [c for c in self.entries(st) if c["grid"] >= 0]
        if g:
            g.sort(key=lambda c: c["grid"])
            self.click(g[0], "place item")
            self.wait_for(lambda s: not [c for c in self.entries(s) if c["grid"] >= 0], 3)
            return True
        if st.get("stealing") and self.pending_steal:
            e = self.entries(st, alias="item", item=self.pending_steal, side="dealer")
            if e:
                self.click(e[0], f"steal {self.pending_steal}")
                self.pending_steal = None
                self.wait_for(lambda s: not s.get("stealing"), 4)
                return True
            return False
        if st.get("decision") and self.pending_shoot:
            alias = "text dealer" if self.pending_shoot == "dealer" else "text you"
            e = self.entries(st, alias=alias)
            if e:
                self.click(e[0], "shoot " + self.pending_shoot)
                self.pending_shoot = None
                self.wait_for(lambda s: not s.get("decision"), 4)
                return True
            return False
        if self.entries(st, alias="shotgun") and not st.get("stealing") and not st.get("decision"):
            return self.my_turn(st)
        return False

    # ---------------------------------------------------------------- phases
    def double_prompt(self, st):
        score = st.get("endscore", 0)
        if score > MILLION and self.goal == "cashout":
            choice, why = "double no", f"score {score} > 1,000,000 -> cash out"
        else:
            choice = "double yes"
            why = f"score {score}"
            if score > MILLION and self.goal == "die":
                self.suicide = True
                why += " > 1,000,000 -> say yes, then lose on purpose"
        self.say(f"DOUBLE OR NOTHING prompt ({why}) -> {choice}")
        self.jlog(ev="double", score=score, choice=choice)
        if self.dry:
            return False
        if choice == "double no" and not self.allow_upload and not st.get("upload_block"):
            # cashing out ends in the game posting the score to the Steam leaderboard unless the guard is on
            arm_guard(self.c)
            if not self.wait_for(lambda s: s.get("upload_block"), 3):
                self.say("!! The leaderboard guard is not active, so I will NOT cash out. Update the hook "
                         "(./install_hook.sh, then restart the game) or use --allow-upload.")
                self.jlog(ev="refused_cashout", reason="guard inactive")
                self.goal_done = True
                return True
        e = self.entries(st, alias=choice)
        if e:
            ok = self.click(e[0], "double prompt")
            self.wait_for(lambda s: not self.entries(s, alias="double yes"), 5)
            if ok and choice == "double no" and score > MILLION:
                self.say(f"*** GOAL REACHED: cashed out with {score} (> 1,000,000). The cash-out achievement should unlock "
                         f"after the ending - check Steam. ***")
                self.jlog(ev="goal_reached", goal="cashout", score=score)
                self.goal_done = True
        return True

    def intro(self, st):
        al = {c["alias"] for c in st["click"] if not c.get("invalid")}
        endless = st.get("endless")
        if self.dry:
            return False
        if "pill choice yes" in al:
            self.click(self.entries(st, alias="pill choice yes")[0], "take the pill (Double or Nothing)")
        elif "pill bottle" in al and not endless:
            self.click(self.entries(st, alias="pill bottle")[0], "pill bottle")
        elif "bathroom door" in al and endless:
            self.click(self.entries(st, alias="bathroom door")[0], "leave bathroom")
        elif "backroom door" in al and endless:
            self.click(self.entries(st, alias="backroom door")[0], "enter backroom")
        elif "release form on table" in al and endless:
            self.click(self.entries(st, alias="release form on table")[0], "pick up waiver")
            self.sign_ready_at = time.time() + 4.0
            self.sign_idx = 0
        elif self.sign_ready_at is not None and time.time() >= self.sign_ready_at and endless:
            keys = SIGN_NAME + ["enter"]
            if self.sign_idx < len(keys):
                e = self.entries(st, alias="signature machine button", key=keys[self.sign_idx])
                if e and self.click(e[0], "sign " + keys[self.sign_idx]):
                    self.sign_idx += 1
                    time.sleep(0.45)
                    if self.sign_idx == len(keys):
                        self.sign_ready_at = None
                    return True
                return False
        else:
            return False
        time.sleep(0.5)
        return True

    # ---------------------------------------------------------------- my turn
    def my_turn(self, st):
        o = build_obs(st, self.tr.belief)
        key = (st["batch"], st["reload"], st["chamber"], st["hp_p"], st["hp_d"],
               tuple(st["items_p"]), tuple(st["items_d"]), st["p_cuffed"], st["d_cuffed"], st["sawed"])
        if self.tr.belief is None:
            if self.lost_belief_since is None:
                self.lost_belief_since = time.time()
            if time.time() - self.lost_belief_since > 3 and st["chamber"] > 0:
                self.tr.fallback(st["chamber"])
                self.say("   (lost track of the shells; rebuilt a best-guess belief from the counts)")
                self.stats["belief_fallbacks"] += 1
                self.lost_belief_since = None
                return False
            msg = "waiting for the next reload to learn the shell counts..."
            if self.last_wait_msg != msg:
                self.say(msg)
                self.last_wait_msg = msg
            return False
        self.lost_belief_since = None
        self.last_wait_msg = None
        if self.dry and key == self.last_turn_key:
            return False
        if self.suicide:
            action = ('shoot', 'self')
        else:
            action = self.policy(o)
        self.last_turn_key = key
        self.describe(o, action)
        self.jlog(ev="decision", batch=st["batch"], reload=st["reload"], hp=[st["hp_p"], st["hp_d"]],
                  chamber=st["chamber"], p_live=round(o.p_live(), 3), items_p=o.items_p, items_d=o.items_d,
                  action=list(action), score=st.get("endscore"))
        if self.dry:
            return False
        return self.execute(st, action)

    def describe(self, o, action):
        pl = o.p_live()
        known = "KNOWN live" if pl == 1.0 else "KNOWN blank" if pl == 0.0 else f"P(live)={pl:.0%}"
        self.say(f"reload {o.reload_i}  HP {o.hp_p}-{o.hp_d}/{o.maxhp}  shells {o.n} ({known})  "
                 f"you {o.items_p} dealer {o.items_d}  ->  {' '.join(action)}")

    def execute(self, st, action):
        self.stats["actions"] += 1
        if action[0] == 'shoot':
            e = self.entries(st, alias="shotgun")
            if not e:
                return False
            self.pending_shoot = 'dealer' if action[1] == 'dealer' else 'self'
            self.pending_since = time.time()
            self.click(e[0], "grab shotgun")
            self.wait_for(lambda s: s.get("decision") or not self.entries(s, alias="shotgun"), 4)
            return True
        name = action[1]
        e = self.entries(st, alias="item", item=name, side="player")
        if not e:
            self.say(f"   cannot find item {name} to click; skipping")
            return False
        if name == 'inverter':
            self.tr.flip_front()
            self.tr.expected_inv_drop += 1
        if name == 'adrenaline':
            self.pending_steal = action[2]
            self.pending_since = time.time()
            if action[2] == 'inverter':
                self.tr.flip_front()          # we will use the stolen inverter on the front shell
                self.tr.expected_inv_drop += 1
        self.click(e[0], "use " + name)
        if name == 'adrenaline':
            self.wait_for(lambda s: s.get("stealing"), 4)
        else:
            self.wait_for(lambda s: not self.entries(s, alias="shotgun"), 4)
        return True

    # ---------------------------------------------------------------- main loop
    def watchdog(self):
        st = self.state()
        key = (st.get("scene"), st.get("batch"), st.get("reload"), st.get("hp_p"), st.get("hp_d"), st.get("chamber"),
               tuple(st.get("items_p", [])), tuple(st.get("items_d", [])), st.get("endscore"),
               tuple(sorted(c["alias"] for c in st.get("click", []) if c["alias"] != "signature machine button")))
        now = time.time()
        if key != self.last_key:
            self.last_key, self.last_activity = key, now
        elif now - self.last_activity > 240 and now - self.last_stall_warn > 240:
            self.last_stall_warn = now
            al = sorted({c["alias"] for c in st.get("click", []) if c["alias"] != "signature machine button"})
            self.say(f"!! nothing has changed for {int(now - self.last_activity)} s. clickable now: {al}  "
                     f"(belief={'ok' if self.tr.belief else 'none'}, pending shoot={self.pending_shoot}, steal={self.pending_steal})")
            self.jlog(ev="stall", seconds=int(now - self.last_activity), clickable=al, scene=st.get("scene"),
                      hp=[st.get("hp_p"), st.get("hp_d")])
        if now - self.last_status > 600:
            self.last_status = now
            s = self.stats
            self.say(f"[status] {int((now - self.started) / 60)} min | runs {s['runs']} | batches won {s['batches_won']} "
                     f"lost {s['batches_lost']} | clicks/actions {s['actions']} | best score so far {self.best_score}")

    @property
    def best_score(self):
        return max(self.last_score, getattr(self, "_best", 0))

    def run(self, stop=lambda: False):
        while not stop() and not self.goal_done:
            self.pump()
            self._best = max(getattr(self, "_best", 0), self.last_score)
            self.watchdog()
            acted = False
            try:
                acted = self.step()
            except ConnectionError:
                raise
            if not acted:
                time.sleep(0.05)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true", help="only suggest moves, never click")
    ap.add_argument("--goal", choices=["cashout", "die"], default="cashout")
    ap.add_argument("--rollouts", type=int, default=60, help="simulated futures per legal move")
    ap.add_argument("--margin", type=float, default=0.06,
                    help="only deviate from the base rules when a move wins this much more often in simulation")
    ap.add_argument("--allow-upload", action="store_true",
                    help="do NOT block the leaderboard upload (a cash-out run would then post its score publicly)")
    ap.add_argument("--port", type=int, default=47777)
    ap.add_argument("--log", default="play_log.jsonl")
    a = ap.parse_args()
    print("Waiting for the game (start it from Steam)...")
    client = HookClient(port=a.port, timeout=3600)
    hello = client.wait(lambda e: e["ev"] == "hello", 5)
    allow = bool(hello and hello.get("allow_click"))
    if not a.dry and not allow:
        print("Clicking is disabled. Run  ./install_hook.sh click-on  first (or use --dry).")
        sys.exit(1)
    print(f"Connected ({'DRY RUN - no clicks' if a.dry else 'LIVE - the bot will click'}), goal={a.goal}, "
          f"rollouts={a.rollouts}. Ctrl+C to stop.")
    if not a.dry:
        if a.allow_upload:
            arm_guard(client, on=False)
            print("Leaderboard guard OFF (--allow-upload): a cash-out will post its score to the Steam leaderboard.\n")
        elif arm_guard(client, on=True):
            print("Leaderboard guard ON: this game session will not post scores to the Steam leaderboard "
                  "(achievements are unaffected).\n")
        else:
            print("WARNING: your installed hook is too old to block the leaderboard upload "
                  "(run ./install_hook.sh and restart the game).")
            if a.goal == "cashout":
                print("Refusing to start the cash-out goal without the guard. Use --allow-upload to override.")
                sys.exit(1)
            print("Continuing: the 'die' goal never reaches the leaderboard.\n")
    d = Driver(client, policies.make_rollout_policy(a.rollouts, margin=a.margin), dry=a.dry, goal=a.goal, log_path=a.log,
               allow_upload=a.allow_upload)
    try:
        d.run()
    except KeyboardInterrupt:
        print("\nstopped.", dict(d.stats))
    else:
        if d.goal_done:
            print("\nGoal reached - the bot has stopped. Final stats:", dict(d.stats))


if __name__ == "__main__":
    main()
