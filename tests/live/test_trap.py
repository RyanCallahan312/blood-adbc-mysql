"""What a failure inside the driver itself leaves behind. trap.sh builds a driver that fails on purpose
for specific queries, since the real one has no way to ask for it."""

import os
import time

import adbc_driver_manager
import pytest
from conftest import connect, official

E = adbc_driver_manager.Error


def sessions(port, known):
    r = official(port)
    k = r.cursor()
    k.execute("SELECT id FROM information_schema.processlist WHERE id <> CONNECTION_ID() AND user = 'root'")
    ids = {row[0] for row in k.fetchall()} - known
    r.close()
    return ids


@pytest.mark.parametrize("sql", ["SELECT 'trap'", "SELECT 1 AS trap_later"])
def test_the_connection_goes_at_once(port, sql):
    known = sessions(port, set())
    c = connect(port)
    k = c.cursor()
    k.execute("SELECT GET_LOCK('held', 1)")
    k.fetchall()
    assert len(sessions(port, known)) == 1
    start = time.time()
    with pytest.raises(E, match="failed internally|Input/output"):
        k.execute(sql)
        k.fetchall()
    # The server has dropped the session, and with it the lock.
    while sessions(port, known):
        assert time.time() - start < 5
        time.sleep(0.02)
    with pytest.raises(E, match="closed because the driver failed internally"):
        k.execute("SELECT 1")
    k.close()
    c.close()
    assert time.time() - start < 5
    with connect(port) as again, again.cursor() as k:
        k.execute("SELECT 1")
        assert k.fetchall() == [(1,)]


def test_other_connections_go_on(port):
    with connect(port) as other, other.cursor() as o:
        o.execute("SELECT 1 n UNION ALL SELECT 2")
        c = connect(port)
        k = c.cursor()
        with pytest.raises(E):
            k.execute("SELECT 'trap'")
        k.close()
        c.close()
        assert o.fetchall() == [(1,), (2,)]


def test_trap_while_releasing_an_unread_result(port):
    c = connect(port)
    k = c.cursor()
    k.execute("SELECT 1 AS trap_release UNION ALL SELECT 2")
    k.close()  # The stream release callback has no status return.
    with pytest.raises(E, match="closed because the driver failed internally"):
        c.cursor()
    c.close()


def test_traps_do_not_leak_sockets_or_pollers(port):
    def lose_one(sql):
        with connect(port) as c, c.cursor() as k:
            with pytest.raises(E, match="failed internally|Input/output"):
                k.execute(sql)
                k.fetchall()

    lose_one("SELECT 'trap'")  # Exclude one-time driver and thread setup.
    before = len(os.listdir("/dev/fd"))
    for _ in range(10):
        lose_one("SELECT 'trap'")
        lose_one("SELECT 1 AS trap_later")
    assert len(os.listdir("/dev/fd")) == before
