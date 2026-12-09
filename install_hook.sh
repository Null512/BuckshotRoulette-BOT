#!/usr/bin/env bash
# Buckshot Roulette bot hook installer (Linux, native build).
#   ./install_hook.sh              install
#   ./install_hook.sh status       show what is installed + the hook's log
#   ./install_hook.sh click-on     allow the bot to click
#   ./install_hook.sh click-off    forbid clicking again
#   ./install_hook.sh uninstall    remove everything this script installed
# Optional overrides:  GAME_DIR=... EXE_DIR=... BR_BOT_DIR=...
#
# The hook script lives in  $BR_BOT_DIR (default ~/.local/share/br_bot)  and the game is told
# about it through an override.cfg placed next to the game executable.
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
MARKTXT="installed by br_bot install_hook.sh"
MARK="; $MARKTXT"      # NOTE: Godot config files use ";" for comments ("#" breaks the whole file)
BASE="${BR_BOT_DIR:-$HOME/.local/share/br_bot}"
CMD="install"
for a in "$@"; do case "$a" in --abs) ;; *) CMD="$a";; esac; done

find_game_dir() {
  find "$HOME/.local/share/Steam" "$HOME/.steam" "$HOME/.var/app/com.valvesoftware.Steam" \
       -maxdepth 8 -type d -name "Buckshot Roulette" 2>/dev/null | grep "steamapps/common" | head -1
}
GAME_DIR="${GAME_DIR:-$(find_game_dir)}"

need_game() {
  [ -n "$GAME_DIR" ] && [ -d "$GAME_DIR" ] || { echo "Could not find the game folder. Run:  GAME_DIR='/path/to/Buckshot Roulette' $0"; exit 1; }
}
exe_dir() {
  # override.cfg must sit next to the game executable (may be in a subfolder)
  if [ -n "${EXE_DIR:-}" ]; then echo "$EXE_DIR"; return; fi
  local f
  f="$(find "$GAME_DIR" -maxdepth 3 -type f -name '*.x86_64' 2>/dev/null | head -1)"
  [ -z "$f" ] && f="$(find "$GAME_DIR" -maxdepth 3 -type f -name '*.pck' 2>/dev/null | head -1)"
  if [ -n "$f" ]; then dirname "$f"; else echo "$GAME_DIR"; fi
}
remove_stray() {   # our override.cfg in a wrong folder (older installer versions)
  local good="$1" d
  for d in "$GAME_DIR" "$GAME_DIR"/*/; do
    d="${d%/}"
    [ "$d" = "$good" ] && continue
    if [ -f "$d/override.cfg" ] && grep -q "$MARKTXT" "$d/override.cfg"; then
      rm -f "$d/override.cfg"; echo "removed misplaced override.cfg from $d"
    fi
  done
}

case "$CMD" in
install)
  need_game
  EXE="$(exe_dir)"
  remove_stray "$EXE"
  mkdir -p "$BASE" || exit 1
  if [ -f "$EXE/override.cfg" ] && ! grep -q "$MARKTXT" "$EXE/override.cfg"; then
    cp "$EXE/override.cfg" "$EXE/override.cfg.bak_before_br_bot"
    echo "(an existing override.cfg was backed up to override.cfg.bak_before_br_bot)"
  fi
  cp "$HERE/bot_hook.gd" "$BASE/bot_hook.gd" || exit 1
  rm -f "$BASE/bot_hook_hello.txt" "$BASE/bot_hook.log"
  printf '%s\n[autoload]\n\nBotHook="*%s/bot_hook.gd"\n' "$MARK" "$BASE" > "$EXE/override.cfg"
  echo "Game folder      : $GAME_DIR"
  echo "Executable folder: $EXE   (override.cfg is here)"
  echo "Hook folder      : $BASE"
  echo
  echo "Installed. Clicking is OFF by default."
  echo "Now QUIT the game completely (if it is running), start it from Steam, wait for the main menu,"
  echo "then run:  $0 status"
  ;;
uninstall)
  need_game
  EXE="$(exe_dir)"
  remove_stray "$EXE"
  if [ -f "$EXE/override.cfg" ] && grep -q "$MARKTXT" "$EXE/override.cfg"; then rm -f "$EXE/override.cfg"; echo "removed override.cfg"; fi
  if [ -f "$EXE/override.cfg.bak_before_br_bot" ]; then mv "$EXE/override.cfg.bak_before_br_bot" "$EXE/override.cfg"; echo "restored your previous override.cfg"; fi
  rm -rf "$BASE"
  echo "uninstalled"
  ;;
click-on)  mkdir -p "$BASE"; touch "$BASE/bot_allow_click"; echo "clicking ENABLED (takes effect immediately)";;
click-off) rm -f "$BASE/bot_allow_click"; echo "clicking DISABLED";;
status)
  need_game
  EXE="$(exe_dir)"
  echo "override.cfg : $( [ -f "$EXE/override.cfg" ] && echo present || echo MISSING )  ($EXE)"
  [ -f "$EXE/override.cfg" ] && sed 's/^/                /' "$EXE/override.cfg"
  echo "bot_hook.gd  : $( [ -f "$BASE/bot_hook.gd" ] && echo present || echo MISSING )  ($BASE)"
  echo "clicking     : $( [ -f "$BASE/bot_allow_click" ] && echo ENABLED || echo disabled )"
  if [ -f "$BASE/bot_hook_hello.txt" ]; then
    echo "hook has run : YES"
  else
    echo "hook has run : not yet"
    echo "               -> quit the game completely and start it again from Steam, wait for the main menu, re-check."
  fi
  [ -f "$BASE/bot_hook.log" ] && { echo "--- hook log"; tail -n 12 "$BASE/bot_hook.log"; }
  ;;
*) echo "unknown command: $CMD"; sed -n 2,9p "$0"; exit 1;;
esac
