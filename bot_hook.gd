extends Node
## Buckshot Roulette bot hook (autoload).
##
## - Listens on 127.0.0.1:PORT and speaks newline-delimited JSON.
## - Publishes ONLY information a human player can see: HP, both item sets,
##   what is clickable right now, shells that were fired/ejected, and reveals
##   caused by the player's own magnifying glass / burner phone.
## - Clicks go through the game's own InteractionManager.MainInteractionEvent(),
##   so the game's "is this allowed right now" checks still apply.
## - Clicking is OFF unless a file named bot_allow_click exists next to this script.

const PORT := 47777

var base := ""            # folder this script lives in (falls back to user:// if loaded from res://)
var log_path := ""
var allow_click_path := ""
const WANT := ["RoundManager", "ItemManager", "ShellSpawner", "InteractionManager",
		"DealerIntelligence", "DialogueManager", "DecisionTextManager"]

var server := TCPServer.new()
var peers: Array = []
var bufs := {}
var found := {}                 # script basename -> node
var static_branches: Array = [] # InteractionBranch nodes present at scene load
var scene_iid := 0
var scene_path := ""
var discover_tries := 0
var next_discover_ms := 0
var log_file: FileAccess
var last_state_json := ""
var last_send_ms := 0

# shell tracking (hidden array is only used to report what became visible)
var prev_chamber: Array = []

# bookkeeping for reveals caused by the bot's own item use
var pending_item := ""
var pending_since_ms := 0
var pending_done := false


func _ready() -> void:
	var sp := String(get_script().resource_path)
	base = sp.get_base_dir()
	if not base.begins_with("/"):
		base = "user:/"                       # loaded from res:// (tests) -> use user://
	log_path = base + "/bot_hook.log"
	allow_click_path = base + "/bot_allow_click"
	log_file = FileAccess.open(log_path, FileAccess.WRITE)
	_log("bot_hook starting. script=%s  base=%s" % [sp, base])
	_log("game user dir = %s" % OS.get_user_data_dir())
	_log("godot = %s" % Engine.get_version_info().get("string", "?"))
	var hello := FileAccess.open(base + "/bot_hook_hello.txt", FileAccess.WRITE)
	if hello:
		hello.store_line("bot_hook was loaded at unix time %d" % int(Time.get_unix_time_from_system()))
		hello.store_line("game user dir: %s" % OS.get_user_data_dir())
		hello.close()
	var err := server.listen(PORT, "127.0.0.1")
	if err != OK:
		_log("FAILED to listen on port %d (error %d)" % [PORT, err])
	else:
		_log("listening on 127.0.0.1:%d" % PORT)


func _log(msg: String) -> void:
	var line := "[bot_hook %s] %s" % [Time.get_time_string_from_system(), msg]
	print(line)
	if log_file:
		log_file.store_line(line)
		log_file.flush()


func _g(obj, prop: String, default = null):
	if obj == null or not is_instance_valid(obj):
		return default
	var v = obj.get(prop)
	return default if v == null else v


# ------------------------------------------------------------ discovery
func _script_base(n: Node) -> String:
	var s = n.get_script()
	if s == null:
		return ""
	return String(s.resource_path).get_file().get_basename()


func _walk(n: Node) -> void:
	var b := _script_base(n)
	if b != "":
		if b in WANT and not found.has(b):
			found[b] = n
		elif b == "InteractionBranch":
			static_branches.append(n)
	for c in n.get_children():
		_walk(c)


func _discover() -> void:
	found.clear()
	static_branches.clear()
	var scene := get_tree().current_scene
	if scene == null:
		return
	var t0 := Time.get_ticks_msec()
	_walk(scene)
	_log("discovery of '%s': found=%s, branches=%d (%d ms)" % [
		scene_path, str(found.keys()), static_branches.size(), Time.get_ticks_msec() - t0])


# ------------------------------------------------------------ snapshot
func _item_nodes() -> Array:
	## Returns [{name, player(bool), branch}] for every item currently on the table.
	var out: Array = []
	var im = found.get("ItemManager")
	if im == null:
		return out
	var parent = _g(im, "itemSpawnParent")
	if parent == null:
		return out
	var active = _g(im, "activeItem")
	for c in parent.get_children():
		if c.get_child_count() < 2:
			continue
		var br = c.get_child(1)
		if br == null or br.get("itemName") == null:
			continue
		var is_player: bool = bool(br.get("isPlayerSide"))
		if c == active and not is_player:
			continue   # item still in hand, not yet placed
		out.append({"name": String(br.get("itemName")), "player": is_player, "branch": br})
	return out


func _branch_entry(b: Node, side: String) -> Dictionary:
	return {
		"id": str(b.get_instance_id()),
		"alias": String(_g(b, "interactionAlias", "")),
		"item": String(_g(b, "itemName", "")),
		"side": side,
		"grid": int(_g(b, "gridIndex", -1)) if bool(_g(b, "isGrid", false)) else -1,
		"invalid": bool(_g(b, "interactionInvalid", false)),
		"key": String(_g(b, "signatureButton_letterAlias", "")) + String(_g(b, "signatureButton_specialAlias", "")),
	}


func _decision_open() -> bool:
	## The "shoot dealer / shoot yourself" choice is only really clickable while the game has
	## switched its colliders on (the branches themselves are always flagged as allowed).
	var dm = found.get("DecisionTextManager")
	var arr = _g(dm, "colliderArray", [])
	for c in arr:
		if is_instance_valid(c) and int(c.get("collision_layer")) != 0:
			return true
	return false


func _clickables(items: Array) -> Array:
	var out: Array = []
	var seen := {}
	var decision := _decision_open()
	for it in items:
		var br = it["branch"]
		if bool(_g(br, "interactionAllowed", false)):
			out.append(_branch_entry(br, "player" if it["player"] else "dealer"))
			seen[br.get_instance_id()] = true
	for b in static_branches:
		if not is_instance_valid(b) or seen.has(b.get_instance_id()):
			continue
		if bool(_g(b, "interactionAllowed", false)):
			var al := String(_g(b, "interactionAlias", ""))
			if (al == "text dealer" or al == "text you") and not decision:
				continue
			out.append(_branch_entry(b, ""))
	return out


func _snapshot() -> Dictionary:
	var d := {"ev": "state", "scene": scene_path, "ready": false}
	var rm = found.get("RoundManager")
	if rm == null:
		return d
	d["ready"] = true
	var rounds = _g(rm, "roundArray", [])
	var cur := int(_g(rm, "currentRound", 0))
	d["hp_p"] = int(_g(rm, "health_player", 0))
	d["hp_d"] = int(_g(rm, "health_opponent", 0))
	d["maxhp"] = int(_g(rounds[0], "startingHealth", 0)) if rounds.size() > 0 else 0
	d["reload"] = cur
	d["reload_live"] = int(_g(rounds[cur], "amountLive", 0)) if cur < rounds.size() else 0
	d["reload_blank"] = int(_g(rounds[cur], "amountBlank", 0)) if cur < rounds.size() else 0
	d["batch"] = int(_g(_g(rm, "playerData"), "currentBatchIndex", -1))
	d["p_cuffed"] = bool(_g(rm, "playerCuffed", false))
	d["d_cuffed"] = bool(_g(rm, "dealerCuffed", false))
	d["p_break"] = bool(_g(rm, "playerAboutToBreakFree", false))
	d["d_break"] = bool(_g(_g(rm, "dealerAI"), "dealerAboutToBreakFree", false))
	d["sawed"] = bool(_g(rm, "barrelSawedOff", false))
	d["endless"] = bool(_g(rm, "endless", false))
	d["endscore"] = _g(rm, "endscore", 0)
	d["doubled"] = bool(_g(rm, "doubled", false))
	var ss = found.get("ShellSpawner")
	d["chamber"] = (ss.get("sequenceArray") as Array).size() if ss != null and ss.get("sequenceArray") != null else 0
	var items := _item_nodes()
	var ip: Array = []
	var idl: Array = []
	for it in items:
		if it["player"]:
			ip.append(it["name"])
		else:
			idl.append(it["name"])
	d["items_p"] = ip
	d["items_d"] = idl
	d["upload_block"] = block_upload
	d["overwriting"] = bool(_g(_ending_node(), "endless_overwriting", false))
	d["decision"] = _decision_open()
	d["click"] = _clickables(items)
	d["stealing"] = bool(_g(_g(found.get("ItemManager"), "interaction"), "stealing", false))
	return d


# --------------------------------------------------------------- events
func _track_chamber() -> void:
	var ss = found.get("ShellSpawner")
	var rm = found.get("RoundManager")
	if ss == null or rm == null:
		return
	var cur_v = ss.get("sequenceArray")
	if cur_v == null:
		return
	var cur: Array = (cur_v as Array).duplicate()
	if cur == prev_chamber:
		return
	var removed := prev_chamber.size() - cur.size()
	if removed == 1 and cur == prev_chamber.slice(1):
		_broadcast({"ev": "shell_removed", "shell": String(prev_chamber[0])})
	elif removed > 1:
		# several shells vanished at once = the game cleared the chamber (batch over). Nobody
		# sees those shells, so report only that it happened, never what they were.
		_broadcast({"ev": "chamber_cleared", "n": removed})
	elif cur.size() > prev_chamber.size():
		var rounds = _g(rm, "roundArray", [])
		var idx := int(_g(rm, "currentRound", 0))
		var live := 0
		var blank := 0
		if idx < rounds.size():
			live = int(_g(rounds[idx], "amountLive", 0))
			blank = int(_g(rounds[idx], "amountBlank", 0))
		_broadcast({"ev": "reload", "live": live, "blank": blank, "n": cur.size(), "round": idx})
	# same size but different content = inverter; players learn that by watching, not from us
	prev_chamber = cur


func _find_burner_reveal(text: String) -> Array:
	## Decode the burner phone dialogue into [position, "live"/"blank"] using the game's own translations.
	var blank_s := String(tr("BLANKROUND")).replace("%s", "")
	var live_s := String(tr("LIVEROUND")).replace("%s", "")
	for k in range(1, 7):
		var first := String(tr(String(tr("SEQUENCE%d" % (k + 1)))))
		if first != "" and text.begins_with(first):
			if text.ends_with(String(tr(blank_s))):
				return [k, "blank"]
			if text.ends_with(String(tr(live_s))):
				return [k, "live"]
	return []


var block_upload := false     # leaderboard guard: keep the game's "post this score" flag switched off
var block_logged := false
var last_dialogue_text := ""
var prev_magnifiers := -1


func _track_pending() -> void:
	var now := Time.get_ticks_msec()
	var ss = found.get("ShellSpawner")
	# --- burner phone: the dialogue text is public (it is shown to the player), decode it whenever it appears
	var ui = _g(found.get("DialogueManager"), "dialogueUI")
	if ui != null:
		var text := String(ui.get("text"))
		if text != last_dialogue_text:
			last_dialogue_text = text
			if text != "":
				var r: Array = _find_burner_reveal(text)
				if r.size() == 2:
					_broadcast({"ev": "reveal", "pos": r[0], "shell": r[1], "src": "burner"})
	# --- magnifier: attribute only to the player's own use (the bot's click, or in observe mode a vanished item)
	if not FileAccess.file_exists(allow_click_path):
		var n := 0
		for it in _item_nodes():
			if it["player"] and it["name"] == "magnifying glass":
				n += 1
		if prev_magnifiers >= 0 and n == prev_magnifiers - 1 and not bool(_g(found.get("RoundManager"), "dealerCuffed", false) and false):
			pending_item = "magnifying glass"
			pending_since_ms = now
			pending_done = false
		prev_magnifiers = n
	if pending_item == "magnifying glass" and not pending_done:
		if now - pending_since_ms > 1500 and ss != null and (ss.get("sequenceArray") as Array).size() > 0:
			var has_shotgun := false
			for c in _clickables(_item_nodes()):
				if c["alias"] == "shotgun":
					has_shotgun = true
			if has_shotgun:
				_broadcast({"ev": "reveal", "pos": 0, "shell": String((ss.get("sequenceArray") as Array)[0]), "src": "magnifier"})
				pending_done = true
		if now - pending_since_ms > 20000:
			pending_done = true


# -------------------------------------------------------------- network
func _send(p: StreamPeerTCP, obj: Dictionary) -> void:
	p.put_data((JSON.stringify(obj) + "\n").to_utf8_buffer())


func _broadcast(obj: Dictionary) -> void:
	var line := (JSON.stringify(obj) + "\n").to_utf8_buffer()
	for p in peers:
		p.put_data(line)


func _handle_command(p: StreamPeerTCP, line: String) -> void:
	var parsed = JSON.parse_string(line)
	if typeof(parsed) != TYPE_DICTIONARY:
		return
	var cmd := String(parsed.get("cmd", ""))
	match cmd:
		"ping":
			_send(p, {"ev": "pong"})
		"snapshot":
			last_state_json = ""
		"block_upload":
			block_upload = bool(parsed.get("on", true))
			block_logged = false
			_log("leaderboard guard %s" % ("ON" if block_upload else "OFF"))
			_send(p, {"ev": "block_upload", "on": block_upload, "supported": true})
			last_state_json = ""
		"click":
			_send(p, _do_click(String(parsed.get("id", ""))))
		_:
			_send(p, {"ev": "error", "msg": "unknown command: " + cmd})


func _do_click(id: String) -> Dictionary:
	var res := {"ev": "click_result", "id": id, "ok": false, "why": ""}
	if not FileAccess.file_exists(allow_click_path):
		res["why"] = "clicking disabled (create the file bot_allow_click next to bot_hook.gd)"
		return res
	var b = instance_from_id(int(id))
	var im = found.get("InteractionManager")
	if b == null or not is_instance_valid(b) or im == null:
		res["why"] = "target or InteractionManager missing"
		return res
	if not bool(_g(b, "interactionAllowed", false)) or bool(_g(b, "interactionInvalid", false)):
		res["why"] = "not clickable right now"
		return res
	var alias := String(_g(b, "interactionAlias", ""))
	var item := String(_g(b, "itemName", ""))
	if alias == "item":
		pending_item = item
		pending_since_ms = Time.get_ticks_msec()
		pending_done = false
	im.set("activeInteractionBranch", b)
	im.call("MainInteractionEvent")
	res["ok"] = true
	res["alias"] = alias
	res["item"] = item
	return res


func _poll_net() -> void:
	if server.is_listening() and server.is_connection_available():
		var p := server.take_connection()
		peers.append(p)
		bufs[p] = ""
		_send(p, {"ev": "hello", "version": 1, "allow_click": FileAccess.file_exists(allow_click_path)})
		last_state_json = ""
		_log("client connected")
	for p in peers.duplicate():
		p.poll()
		if p.get_status() != StreamPeerTCP.STATUS_CONNECTED:
			peers.erase(p)
			bufs.erase(p)
			_log("client disconnected")
			continue
		var n: int = p.get_available_bytes()
		if n > 0:
			var r: Array = p.get_data(n)
			if r[0] == OK:
				bufs[p] += (r[1] as PackedByteArray).get_string_from_utf8()
				while bufs[p].find("\n") >= 0:
					var i: int = bufs[p].find("\n")
					var line: String = bufs[p].substr(0, i)
					bufs[p] = bufs[p].substr(i + 1)
					if line.strip_edges() != "":
						_handle_command(p, line)


func _ending_node():
	return _g(_g(found.get("RoundManager"), "brief"), "ending")


func _enforce_upload_block() -> void:
	## The game posts a Double-or-Nothing score to the Steam leaderboard only while
	## EndingManager.endless_overwriting is true. Achievements do not depend on that flag.
	if not block_upload:
		return
	var ending = _ending_node()
	if ending != null and bool(ending.get("endless_overwriting")):
		ending.set("endless_overwriting", false)
		if not block_logged:
			block_logged = true
			_log("leaderboard upload blocked (endless_overwriting forced off)")


# ----------------------------------------------------------------- loop
func _process(_delta: float) -> void:
	var scene := get_tree().current_scene
	var now := Time.get_ticks_msec()
	var iid: int = scene.get_instance_id() if scene != null else 0
	if iid != scene_iid:
		scene_iid = iid
		scene_path = scene.scene_file_path if scene != null else ""
		prev_chamber = []
		discover_tries = 0
		next_discover_ms = now + 300
		found.clear()
		static_branches.clear()
	if scene != null and not found.has("RoundManager") and discover_tries < 6 and now >= next_discover_ms:
		discover_tries += 1
		next_discover_ms = now + 1000
		_discover()

	_enforce_upload_block()
	_poll_net()
	if peers.is_empty():
		return
	_track_chamber()
	_track_pending()
	var st := _snapshot()
	var js := JSON.stringify(st)
	if js != last_state_json or now - last_send_ms > 1000:
		last_state_json = js
		last_send_ms = now
		_broadcast(st)
