import sys, time, os
sys.path.insert(0, '/home/claude/br_bot')
from hook_client import HookClient

GATE_DIR = os.environ.get('GATE_DIR', '/root/.local/share/godot/app_userdata/mockbr')
ok = True
def check(name, cond, extra=""):
    global ok
    print(("PASS " if cond else "FAIL ") + name, extra)
    ok = ok and cond

c = HookClient(timeout=15)
hello = c.wait(lambda e: e["ev"] == "hello", 5)
check("hello received", hello is not None, str(hello))
ev = c.wait(lambda e: e["ev"] == "state" and e.get("ready"), 5)
check("state ready", ev is not None)
check("public fields", ev and ev["hp_p"] == 3 and ev["maxhp"] == 3 and ev["batch"] == 1, str({k: ev[k] for k in ('hp_p','hp_d','maxhp','batch','reload')}) if ev else "")

# reload event when the mock fills the chamber
rl = c.wait(lambda e: e["ev"] == "reload", 6)
check("reload event with public counts", rl is not None and rl["live"] == 2 and rl["blank"] == 2, str(rl))

# wait until things become clickable
st = c.wait(lambda e: e["ev"] == "state" and len(e.get("click", [])) >= 5, 6)
check("clickables listed", st is not None, str([(x['alias'], x['item'], x['side']) for x in st['click']]) if st else "")
check("items split by side", st and sorted(st["items_p"]) == ["burner phone","handsaw","magnifying glass"] and st["items_d"] == ["beer"], str((st["items_p"], st["items_d"])) if st else "")
check("chamber length published (not contents)", st and st["chamber"] == 4 and "sequence" not in str(st).lower())

check("text buttons hidden while decision menu closed", not c.clickable(alias="text dealer") and st["decision"] is False)

# 1. click is refused while the gate file is absent
shot = c.clickable(alias="shotgun")[0]
r = c.click(shot)
check("click refused without gate file", r is not None and r["ok"] is False, str(r))

# enable gate
os.makedirs(GATE_DIR, exist_ok=True)
open(os.path.join(GATE_DIR, 'bot_allow_click'), 'w').write('1')

# 2. shoot flow: shotgun -> text dealer -> shell_removed event
r = c.click(shot)
check("shotgun click accepted", r is not None and r["ok"] is True, str(r))
td = c.wait(lambda e: e["ev"] == "state" and any(x["alias"] == "text dealer" for x in e.get("click", [])), 3)
check("decision button becomes clickable once menu opens", td is not None and td["decision"] is True)
r = c.click(c.clickable(alias="text dealer")[0])
check("text dealer click accepted", r and r["ok"])
sr = c.wait(lambda e: e["ev"] == "shell_removed", 3)
check("shell_removed reports the fired shell (live)", sr is not None and sr["shell"] == "live", str(sr))

# 3. burner phone reveal decoded from dialogue text (mock puts SEQUENCE3 + LIVEROUND => position 2 live)
c.wait(lambda e: e["ev"] == "state" and c.clickable(alias="item", item="burner phone"), 3)
r = c.click(c.clickable(alias="item", item="burner phone")[0])
check("burner click accepted", r and r["ok"])
rv = c.wait(lambda e: e["ev"] in ("reveal", "reveal_none"), 3)
check("burner reveal decoded", rv is not None and rv["ev"] == "reveal" and rv["pos"] == 2 and rv["shell"] == "live", str(rv))

# 4. magnifier reveal: front shell is now 'blank'
r = c.click(c.clickable(alias="item", item="magnifying glass")[0])
check("magnifier click accepted", r and r["ok"])
rv = c.wait(lambda e: e["ev"] == "reveal" and e.get("src") == "magnifier", 5)
check("magnifier reveal reports front shell", rv is not None and rv["pos"] == 0 and rv["shell"] == "blank", str(rv))

# 4b. batch end: chamber cleared in one go -> only a 'chamber_cleared' event, never the shells' contents
c.events()
r = c.click(c.clickable(alias="clear")[0])
cc = c.wait(lambda e: e["ev"] in ("chamber_cleared", "shell_removed"), 3)
check("cleared chamber reported without contents", cc is not None and cc["ev"] == "chamber_cleared" and "shell" not in cc, str(cc))
extra = [e for e in c.events() if e["ev"] == "shell_removed"]
check("no shell_removed leaked for cleared shells", not extra, str(extra))

# 4c. leaderboard guard
c.events()
setow = c.clickable(alias="setow")[0]
c.click(setow)
st2 = c.wait(lambda e: e["ev"] == "state" and e.get("overwriting") is True, 3)
time.sleep(0.5)
check("guard OFF: the game's post-score flag stays on", st2 is not None and c.state.get("overwriting") is True and c.state.get("upload_block") is False)
c.send(cmd="block_upload", on=True)
ack = c.wait(lambda e: e["ev"] == "block_upload", 3)
check("guard command acknowledged", ack is not None and ack["on"] is True and ack.get("supported") is True, str(ack))
st3 = c.wait(lambda e: e["ev"] == "state" and e.get("upload_block") is True and e.get("overwriting") is False, 3)
check("guard ON: flag forced off", st3 is not None)
c.click(setow)
st4 = c.wait(lambda e: e["ev"] == "state" and e.get("overwriting") is True, 2)
st5 = c.wait(lambda e: e["ev"] == "state" and e.get("overwriting") is False and e.get("upload_block") is True, 3)
check("flag set again by the game is switched off again", st5 is not None)

# 5. stale / bad id
r = c.click({"id": "123456789"})
check("bad id rejected cleanly", r is not None and r["ok"] is False, str(r))
print("\nALL PASS" if ok else "\nSOME FAILED")
sys.exit(0 if ok else 1)
