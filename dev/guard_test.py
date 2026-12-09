import sys, time
sys.path.insert(0,'/home/claude/br_bot')
from fake_game import FakeGame
from hook_client import HookClient
from bot_driver import Driver, arm_guard
import policies
res=[]
# 1) hook that supports the guard: cash-out must happen only with the guard on
g=FakeGame(seed=4, port=47811, first_score=1_200_000); time.sleep(0.3)
c=HookClient(port=47811, timeout=5)
ok=arm_guard(c); res.append(("new hook: guard armed", ok))
d=Driver(c, policies.make_rollout_policy(10), goal="cashout", log_path=None, verbose=False)
t0=time.time(); d.run(stop=lambda: time.time()-t0>200)
res.append(("cash-out reached its goal", d.goal_done))
res.append(("game saw guard ON when 'No' was pressed", g.cashed_out_with_guard is True))
# 2) old hook (no support): arm_guard must report failure quickly, and the driver must refuse to cash out
g2=FakeGame(seed=4, port=47812, first_score=1_200_000, supports_guard=False); time.sleep(0.3)
c2=HookClient(port=47812, timeout=5)
t=time.time(); ok2=arm_guard(c2, timeout=2); res.append(("old hook: arm_guard reports failure", ok2 is False and time.time()-t<4))
d2=Driver(c2, policies.make_rollout_policy(10), goal="cashout", log_path=None, verbose=True)
t0=time.time(); d2.run(stop=lambda: time.time()-t0>200)
res.append(("old hook: driver refused to cash out", g2.cashed_out_with_guard is None and d2.goal_done))
for n,v in res: print(("PASS " if v else "FAIL ")+n)
