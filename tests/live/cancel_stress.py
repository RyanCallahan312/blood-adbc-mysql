"""cancel_stress.py COUNT [SEED]: cancels COUNT queries at random moments. Each must stop, or the cancel must have said it was too early."""

import sys, time, threading, random, collections
from conftest import *
import adbc_driver_manager as m

port = PORT
N = int(sys.argv[1])
random.seed(int(sys.argv[2]) if len(sys.argv) > 2 else 5)
tally = collections.Counter()
lost = []
SLEEP = "SELECT SLEEP(20) /* cxl9 */"
Q = "SELECT COUNT(*) FROM information_schema.columns a, information_schema.columns b, information_schema.columns c /* cxl9 */ WHERE a.table_name<b.table_name"
r = official(port, autocommit=True)
mon = r.cursor()
for i in range(N):
    delay = random.choice((0, random.uniform(0, 0.002), random.uniform(0, 0.01), random.uniform(0, 0.05), random.uniform(0.05, 0.4)))
    with connect(port) as c, c.cursor() as q:
        res = []
        began = threading.Event()

        def go():
            began.set()
            try:
                q.execute(Q if i % 2 else SLEEP)
                q.fetchall()
                res.append("finished")
            except Exception as e:
                res.append("cancelled" if "cancelled" in str(e).lower() else str(e))

        t = threading.Thread(target=go)
        t.start()
        began.wait()
        time.sleep(delay)
        a = time.time()
        early = 0
        while True:  # a cancel before the query begins must say so, never claim success
            try:
                q.adbc_cancel()
                err = None
                break
            except m.Error as e:
                assert e.status_code == m.AdbcStatusCode.INVALID_STATE, e
                early += 1
                time.sleep(0.0002)
        tally["told it was too early"] += early > 0
        took = time.time() - a
        t.join(3)
        if t.is_alive():
            mon.execute(
                "SELECT command,time,state,LEFT(info,30) FROM information_schema.processlist WHERE info LIKE '%cxl9%' AND id<>CONNECTION_ID()"
            )
            lost.append((round(delay * 1000, 1), round(took * 1000, 1), err, mon.fetchall()))
            q.adbc_cancel()
            t.join(20)
            tally["lost, second cancel: " + str(res)] += 1
        else:
            tally[(res[0], err)] += 1
print(dict(tally))
for x in lost[:12]:
    print("  LOST delay_ms,cancel_ms,err,server", x)
sys.exit(bool(lost) or tally[("cancelled", None)] != N)
