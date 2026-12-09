Built and tested against the Steam Linux build dated 2026-04-09
Made by Claude Sonnet 5.5

Buckshot Roulette bot (Linux, native Steam build)

SETUP (once, and again after updating the files)
  ./install_hook.sh                 then fully quit the game and start it again from Steam
  ./install_hook.sh status          should say "hook has run : YES"

RUNNING
  ./install_hook.sh click-on        allow the bot to click   (./install_hook.sh click-off stops all clicking at once)
  python3 bot_driver.py --goal die        achievement 1: at $1,000,000+ say Yes, then lose on purpose
  python3 bot_driver.py --goal cashout    achievement 2: stop at the first score above $1,000,000 (cash out)
  Start the game from the menu yourself; the bot takes over once the table scene loads.
  The bot STOPS by itself when it reaches the goal. Do "die" first: after it dies the game is back at the start
  and you can immediately run the cashout goal. Cashing out plays the ending, so do that one last.

LEADERBOARD
  Dying (--goal die) never touches the Steam leaderboard. Cashing out does: when the briefcase lid is opened the
  game posts the score. So the bot arms a "leaderboard guard" in the hook at startup (it prints whether it is on)
  and REFUSES to cash out if the guard is not confirmed. With the guard on, the score is not posted and the
  achievements still unlock (they do not depend on the posting flag). --allow-upload turns the guard off.
  After "GOAL REACHED: cashed out", the bot stops. YOU finish it: click the left latch, the right latch, then the lid.
  The hook log (./install_hook.sh status) should then contain "leaderboard upload blocked".
  The guard needs the NEW hook: run ./install_hook.sh again and restart the game once after updating.

LEAVING IT RUNNING UNATTENDED
  systemd-inhibit --what=idle:sleep --why="bot" python3 bot_driver.py --goal die 2>&1 | tee -a bot_console.log
    - the inhibit part stops the PC sleeping / the screen locking mid-run
    - bot_console.log keeps everything it prints; play_log.jsonl keeps every decision (written automatically)
    - it prints a status line every 10 minutes and a warning if nothing changes for 4 minutes
  Keep the game window open (not minimised).

LOOKING AT HOW IT DID
  python3 summarize_log.py play_log.jsonl            win rate, per-run table, best score, odd-looking moves
  python3 summarize_log.py play_log.jsonl --deaths   plus the last decisions before every loss
  python3 observe.py                                 optional second terminal: full game-state recording

OPTIONS
  --rollouts N   simulated futures per move (default 60, about 0.3 s/move; 40-120 is the useful range)
  --margin M     only deviate from the built-in rules when a move wins M more often in simulation (default 0.06)
  --dry          suggest moves only, never click

  ./install_hook.sh uninstall       remove everything
  dev/                              test tools (not needed to play)
