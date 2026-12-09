"""A fake game that speaks the hook protocol, with the real simulator rules behind it.
Used to test the driver end to end (intro, item grabbing, shooting, steals, Double prompt, death)."""
import json, random, select, socket, string, threading, time
import br_engine as E


class LoggedList(list):
    """Item list that records removals (items leaving the table are visible to a player at once)."""
    def __init__(self, it, side, log):
        super().__init__(it)
        self.side, self.log = side, log

    def remove(self, x):
        super().remove(x)
        self.log.append(('gone', self.side, x))


class FBatch(E.Batch):
    """Simulator batch that also records what a human would see happen."""
    def __init__(self, rng):
        self.log = []
        self.new_p = self.new_d = 0
        super().__init__(rng)

    def next_reload(self):
        bp, bd = len(getattr(self, 'items_p', [])), len(getattr(self, 'items_d', []))
        super().next_reload()
        self.new_p, self.new_d = len(self.items_p) - bp, len(self.items_d) - bd
        if not isinstance(self.items_p, LoggedList):
            self.items_p = LoggedList(self.items_p, 'p', self.log)
            self.items_d = LoggedList(self.items_d, 'd', self.log)

    def eject_front(self):
        sh = super().eject_front()
        self.log.append(('removed', 'live' if sh == 'L' else 'blank'))
        return sh

    def reveal(self, pos):
        super().reveal(pos)
        self.log.append(('reveal', pos, 'live' if self.chamber[pos] == 'L' else 'blank'))


KEYS = list(string.ascii_lowercase) + ['enter', 'backspace']


class FakeGame:
    def __init__(self, seed=0, port=47792, sign_delay=3.0, first_score=39061, supports_guard=True):
        self.rng = random.Random(seed)
        self.port, self.sign_delay, self.first_score = port, sign_delay, first_score
        self.supports_guard, self.upload_block, self.cashed_out_with_guard = supports_guard, False, None
        self.stop = False
        self.results = []                 # 'won' / 'lost' per batch
        self.counters = {"bad_clicks": 0, "premature_text": 0, "runs": 0, "sets_won": 0, "max_score": 0}
        self.belief_mismatch = 0
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.reset_run()
        self.thread.start()

    # ------------------------------------------------------------ run state
    def reset_run(self):
        self.scene_ready = True
        self.phase = 'intro'
        self.stage = 0
        self.endless = False
        self.score = 0
        self.doubled = False
        self.sets_done = 0
        self.batches_done = 0
        self.b = None
        self.vis_p, self.vis_d = [], []
        self.grab_left = 0
        self.grab_mode = None
        self.decision = False
        self.replay = None
        self.name = []
        self.sign_ready_at = None
        self.counters["runs"] += 1

    def new_batch(self):
        self.b = FBatch(self.rng)
        self.marker = id(self.b.chamber)
        self.begin_grab()

    def begin_grab(self):
        b = self.b
        self.vis_p = list(b.items_p[:len(b.items_p) - b.new_p])
        self.vis_d = list(b.items_d[:len(b.items_d) - b.new_d])
        self.phase = 'grab'
        self.grab_left = b.new_p
        self.grab_mode = 'intake'
        if self.grab_left == 0:
            self.finish_grab()

    def finish_grab(self):
        b = self.b
        self.vis_p, self.vis_d = list(b.items_p), list(b.items_d)
        self.phase = 'turn'
        live, blank, _ = b.reloads[b.reload_i]
        self.send({"ev": "reload", "live": live, "blank": blank, "n": len(b.chamber), "round": b.reload_i})

    # ------------------------------------------------------------ public view
    def clickables(self):
        out = []
        if self.scene_ready:
            for k in KEYS:
                out.append({"id": "key:" + k, "alias": "signature machine button", "item": "", "side": "", "grid": -1, "invalid": False, "key": k})
        b = self.b
        if self.phase == 'intro':
            names = {0: ['bathroom door', 'crt', 'pill bottle'], 1: ['pill choice no', 'pill choice yes'],
                     2: ['bathroom door'], 3: ['backroom door'], 4: ['release form on table']}.get(self.stage, [])
            for n in names:
                out.append({"id": "intro:" + n, "alias": n, "item": "", "side": "", "grid": -1, "invalid": False, "key": ""})
        elif self.phase == 'grab':
            if self.grab_mode == 'intake':
                out.append({"id": "intake", "alias": "briefcase intake", "item": "", "side": "", "grid": -1, "invalid": False, "key": ""})
            else:
                used = len(self.vis_p)
                for g in range(8):
                    if g >= used:
                        out.append({"id": f"grid:{g}", "alias": "", "item": "", "side": "", "grid": g, "invalid": False, "key": ""})
        elif self.phase == 'turn':
            if self.decision:
                for al in ('text dealer', 'text you'):
                    out.append({"id": al, "alias": al, "item": "", "side": "", "grid": -1, "invalid": False, "key": ""})
            else:
                out.append({"id": "shotgun", "alias": "shotgun", "item": "", "side": "", "grid": -1, "invalid": False, "key": ""})
                for i, it in enumerate(self.vis_p):
                    inv = (it == 'handsaw' and b.sawed) or (it == 'handcuffs' and b.d_cuffed)
                    out.append({"id": f"p:{i}", "alias": "item", "item": it, "side": "player", "grid": -1, "invalid": inv, "key": ""})
        elif self.phase == 'steal':
            for i, it in enumerate(self.vis_d):
                inv = it == 'adrenaline' or (it == 'handsaw' and b.sawed) or (it == 'handcuffs' and b.d_cuffed)
                out.append({"id": f"d:{i}", "alias": "item", "item": it, "side": "dealer", "grid": -1, "invalid": inv, "key": ""})
        elif self.phase == 'prompt':
            for al in ('double no', 'double yes'):
                out.append({"id": al, "alias": al, "item": "", "side": "", "grid": -1, "invalid": False, "key": ""})
        return out

    def state(self):
        if not self.scene_ready:
            return {"ev": "state", "ready": False, "scene": "res://scenes/main.tscn"}
        b = self.b
        st = {"ev": "state", "ready": True, "scene": "res://scenes/main.tscn", "endless": self.endless,
              "endscore": self.score, "doubled": self.doubled, "stealing": self.phase == 'steal',
              "decision": self.decision and self.phase == 'turn', "upload_block": self.upload_block}
        if b is None:
            st.update(hp_p=0, hp_d=0, maxhp=0, reload=0, reload_live=0, reload_blank=0, batch=0, p_cuffed=False,
                      d_cuffed=False, p_break=False, d_break=False, sawed=False, chamber=0, items_p=[], items_d=[])
        else:
            live, blank, _ = b.reloads[b.reload_i]
            loaded = self.phase in ('turn', 'steal')
            hp_p, hp_d, ch = b.hp_p, b.hp_d, len(b.chamber) if loaded else 0
            if self.replay is not None:
                hp_p, hp_d = self.replay["hp"]
                ch = self.replay["ch"]
            st.update(hp_p=hp_p, hp_d=hp_d, maxhp=b.maxhp, reload=self.replay["reload"] if self.replay else b.reload_i,
                      reload_live=live, reload_blank=blank,
                      batch=self.batches_done, p_cuffed=b.p_cuffed, d_cuffed=b.d_cuffed, p_break=b.p_break,
                      d_break=b.d_break, sawed=b.sawed, chamber=ch,
                      items_p=list(self.vis_p), items_d=list(self.vis_d))
        st["click"] = self.clickables()
        return st

    # ------------------------------------------------------------ click handling
    def on_click(self, cid):
        cl = {c["id"]: c for c in self.clickables()}
        c = cl.get(cid)
        if c is None or c["invalid"]:
            self.counters["bad_clicks"] += 1
            return False, "not clickable right now"
        b = self.b
        if self.phase == 'intro':
            self.intro_click(c)
        elif self.phase == 'grab':
            if c["alias"] == 'briefcase intake':
                self.grab_mode = 'grid'
            else:
                self.vis_p.append(b.items_p[len(self.vis_p)])
                self.grab_left -= 1
                self.grab_mode = 'intake'
                if self.grab_left == 0:
                    self.finish_grab()
        elif self.phase == 'prompt':
            if c["alias"] == 'double yes':
                self.doubled = self.sets_done >= 2
                self.batches_done = 0
                self.new_batch()
            else:
                self.cashed_out_with_guard = self.upload_block
                self.stop = True
                self.scene_ready = False
        elif self.phase == 'steal':
            self.apply(('use', 'adrenaline', c["item"]))
        elif self.phase == 'turn':
            if c["alias"] == 'shotgun':
                self.decision = True
            elif c["alias"] in ('text dealer', 'text you'):
                self.decision = False
                self.apply(('shoot', 'dealer' if c["alias"] == 'text dealer' else 'self'))
            elif c["item"] == 'adrenaline':
                self.phase = 'steal'
            else:
                self.apply(('use', c["item"]))
        return True, ""

    def intro_click(self, c):
        a = c["alias"]
        if a == 'pill bottle':
            self.stage = 1
        elif a == 'pill choice yes':
            self.endless, self.stage = True, 2
        elif a == 'pill choice no':
            self.endless, self.stage = False, 2
        elif a == 'bathroom door':
            self.stage = 3 if self.stage == 2 else 2
        elif a == 'backroom door':
            self.stage = 4
        elif a == 'release form on table':
            self.stage = 5
            self.sign_ready_at = time.time() + self.sign_delay

    def key_press(self, k):
        if self.sign_ready_at is None or time.time() < self.sign_ready_at:
            return
        if k == 'enter':
            nm = ''.join(self.name)
            if nm and nm not in ('god', 'dealer'):
                self.phase = 'game_start'
                self.new_batch()
        elif k == 'backspace':
            self.name = self.name[:-1]
        elif len(self.name) < 6:
            self.name.append(k)

    # ------------------------------------------------------------ rules
    def apply(self, action):
        b = self.b
        self.phase = 'turn'
        b.log.clear()
        self.replay = {"ch": len(b.chamber), "hp": (b.hp_p, b.hp_d), "reload": b.reload_i}
        b.apply(action)
        for ev in list(b.log):
            if ev[0] == 'removed':
                self.send({"ev": "shell_removed", "shell": ev[1]})
                self.replay["ch"] = max(0, self.replay["ch"] - 1)
                self.send(self.state())
            elif ev[0] == 'reveal':
                self.send({"ev": "reveal", "pos": ev[1], "shell": ev[2], "src": "fake"})
            elif ev[0] == 'gone':
                lst = self.vis_p if ev[1] == 'p' else self.vis_d
                if ev[2] in lst:
                    lst.remove(ev[2])
                self.send(self.state())
        b.log.clear()
        self.replay = None
        if b.status == 'won':
            if b.chamber:
                self.send({"ev": "chamber_cleared", "n": len(b.chamber)})
            self.results.append('won')
            self.batches_done += 1
            if self.batches_done == 3:
                self.sets_done += 1
                self.counters["sets_won"] += 1
                self.score = self.first_score if self.sets_done == 1 else self.score * 2
                self.counters["max_score"] = max(self.counters["max_score"], self.score)
                self.phase = 'prompt'
            else:
                self.new_batch()
        elif b.status == 'lost':
            self.results.append('lost')
            self.scene_ready = False
            self.send(self.state())
            time.sleep(0.2)
            self.reset_run()
        elif id(b.chamber) != self.marker:        # chamber emptied -> reload
            self.marker = id(b.chamber)
            self.begin_grab()
        else:                                      # same reload: items may have been used or stolen
            self.vis_p, self.vis_d = list(b.items_p), list(b.items_d)

    # ------------------------------------------------------------ networking
    def send(self, obj):
        data = (json.dumps(obj) + "\n").encode()
        for p in list(getattr(self, 'peers', [])):
            try:
                p.sendall(data)
            except OSError:
                self.peers.remove(p)

    def serve(self):
        srv = socket.socket()
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", self.port))
        srv.listen(2)
        self.peers, bufs = [], {}
        last_hb = 0
        while True:
            r, _, _ = select.select([srv] + self.peers, [], [], 0.05)
            for s in r:
                if s is srv:
                    p, _ = srv.accept()
                    self.peers.append(p)
                    bufs[p] = b""
                    p.sendall((json.dumps({"ev": "hello", "version": 1, "allow_click": True}) + "\n").encode())
                    self.send(self.state())
                else:
                    try:
                        d = s.recv(65536)
                    except OSError:
                        d = b""
                    if not d:
                        self.peers.remove(s)
                        continue
                    bufs[s] += d
                    while b"\n" in bufs[s]:
                        line, bufs[s] = bufs[s].split(b"\n", 1)
                        cmd = json.loads(line)
                        if cmd.get("cmd") == "block_upload" and self.supports_guard:
                            self.upload_block = bool(cmd.get("on", True))
                            s.sendall((json.dumps({"ev": "block_upload", "on": self.upload_block, "supported": True}) + "\n").encode())
                            self.send(self.state())
                        elif cmd.get("cmd") == "click":
                            cid = cmd["id"]
                            if cid.startswith("key:"):
                                self.key_press(cid[4:])
                                ok, why = True, ""
                            else:
                                ok, why = self.on_click(cid)
                            s.sendall((json.dumps({"ev": "click_result", "id": cid, "ok": ok, "why": why}) + "\n").encode())
                            self.send(self.state())
            if time.time() - last_hb > 0.5:
                last_hb = time.time()
                self.send(self.state())
