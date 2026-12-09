import sys, time
from collections import Counter
from fake_game import FakeGame
from hook_client import HookClient
from bot_driver import Driver
import policies

def main(n_batches=40, rollouts=20, seed=3, port=47792):
    g = FakeGame(seed=seed, port=port)
    time.sleep(0.3)
    c = HookClient(port=port, timeout=5)
    stats = Counter()

    class D(Driver):
        def describe(self, o, action):
            stats["turns"] += 1
            if g.b is not None and dict(o.belief) != dict(g.b.belief):
                stats["belief_mismatch"] += 1
                if stats["belief_mismatch"] <= 3:
                    print("BELIEF MISMATCH: driver", sorted(o.belief.items())[:3], "truth", sorted(g.b.belief.items())[:3], "action", action)
            super().describe(o, action)

    d = D(c, policies.make_rollout_policy(rollouts), dry=False, goal="cashout", log_path=None, verbose=False)
    t0 = time.time()
    seen = [0]
    def stop():
        if len(g.results) != seen[0]:
            seen[0] = len(g.results)
            if seen[0] % 5 == 0:
                w = g.results.count('won')
                print(f"[{time.time()-t0:4.0f}s] {seen[0]} batches, won {w} ({w/seen[0]:.0%}), mismatches {stats['belief_mismatch']}, bad clicks {g.counters['bad_clicks']}, fallbacks {d.stats['belief_fallbacks']}", flush=True)
        return len(g.results) >= n_batches or g.stop or time.time() - t0 > 900
    d.run(stop=stop)
    w = g.results.count('won'); l = g.results.count('lost')
    print(f"\nbatches played: {len(g.results)}  won {w}  lost {l}  win rate {w/max(1,len(g.results)):.1%}")
    print(f"runs started: {g.counters['runs']}  sets won: {g.counters['sets_won']}  max score: {g.counters['max_score']}")
    print(f"driver turns: {stats['turns']}  belief mismatches vs ground truth: {stats['belief_mismatch']}")
    print(f"bad clicks (clicks the game would have refused): {g.counters['bad_clicks']}")
    print(f"belief fallbacks: {d.stats['belief_fallbacks']}")
    print(f"elapsed {time.time()-t0:.0f}s", flush=True)
    return stats, g

if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 40, int(sys.argv[2]) if len(sys.argv) > 2 else 20)
