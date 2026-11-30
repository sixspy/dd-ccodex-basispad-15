"""双单辰互 · 争用失败测：两路会话抢「同簿同标的委托互斥」，无锁则双成。

复现链：同簿同标的双会话同时下单。两路线程在进入委托写事务处对齐并发，
要求同锁核销 —— 一成一拒，败方正式委托零增、只留争用痕且不得伪造成功。
"""
from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("BASISPAD_TEST", "1")

import db as dbmod  # noqa: E402

DB = ROOT / "data" / "test_duo_race.db"
dbmod.DB_PATH = DB
if DB.exists():
    DB.unlink()

from app import app  # noqa: E402
import tickets_svc  # noqa: E402

pytestmark = pytest.mark.双单辰互


@pytest.fixture(scope="module")
def client():
    dbmod.init_db()
    with TestClient(app) as c:
        yield c


def _token(client, username, password):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _race_once(client, sleeve_id, instrument_id, code_a, code_b):
    token_a = _token(client, "trader", "trader123")
    token_b = _token(client, "admin", "admin123")
    assert token_a != token_b, "两路须为不同会话号"

    barrier = threading.Barrier(2)
    tickets_svc._test_race_barrier = barrier
    outcomes: list[dict] = []
    errors: list[dict] = []

    def worker(token, code):
        headers = {"Authorization": f"Bearer {token}"}
        body = {
            "code": code,
            "sleeve_id": sleeve_id,
            "instrument_id": instrument_id,
            "side": "buy",
            "order_type": "limit",
            "price": 67000,
            "qty": 0.1,
            "leverage": 2,
        }
        try:
            barrier.wait(timeout=10)
            r = client.post("/api/tickets", headers=headers, json=body)
            outcomes.append({"token": token, "code": code, "status": r.status_code,
                             "detail": r.json().get("detail", "")})
        except Exception as exc:  # pragma: no cover - 并发异常须显性化
            errors.append({"token": token, "code": code, "err": repr(exc)})

    t1 = threading.Thread(target=worker, args=(token_a, code_a))
    t2 = threading.Thread(target=worker, args=(token_b, code_b))
    t1.start(); t2.start()
    t1.join(timeout=30); t2.join(timeout=30)
    tickets_svc._test_race_barrier = None
    assert not errors, errors
    return outcomes, token_a, token_b


def test_concurrent_same_sleeve_inst_only_one_wins(client):
    outcomes, token_a, token_b = _race_once(client, 1, 3, "DUO-RACE-A1", "DUO-RACE-B1")
    assert len(outcomes) == 2
    statuses = sorted(o["status"] for o in outcomes)
    # 无锁双成时这里会是 [200, 200]
    assert statuses == [409, 409] or statuses == [200, 409], outcomes
    assert statuses == [200, 409], f"必须一成一拒，实际 {statuses}"

    winner = next(o for o in outcomes if o["status"] == 200)
    loser = next(o for o in outcomes if o["status"] == 409)
    assert "争用" in loser["detail"]

    with dbmod.connect() as conn:
        opens = conn.execute(
            "SELECT code FROM tickets WHERE sleeve_id=1 AND instrument_id=3"
            " AND status IN ('open','partial')"
        ).fetchall()
        assert len(opens) == 1, "同资源仅一笔正式 open"
        assert opens[0]["code"] == winner["code"]
        # 败方整笔拒写：正式委托零增
        assert conn.execute(
            "SELECT 1 FROM tickets WHERE code=?", (loser["code"],)
        ).fetchone() is None
        mark = conn.execute(
            "SELECT * FROM ticket_contention WHERE requested_code=?", (loser["code"],)
        ).fetchone()
        assert mark is not None, "败方须留争用痕"
        assert mark["lock_resource"] == "sleeve_inst_open:1:3"
        assert mark["loser_session"] in (token_a, token_b)
        assert mark["winner_session"] in (token_a, token_b)
        assert mark["loser_session"] != mark["winner_session"]
        assert mark["winner_ticket_id"] is not None
        # 同锁核销：争用处理完锁应释放，不残留
        left = conn.execute(
            "SELECT 1 FROM write_locks WHERE resource=?", ("sleeve_inst_open:1:3",)
        ).fetchone()
        assert left is None, "事务结束须释放同簿同标锁"


def test_second_race_round_independent_resource(client):
    # 换一组同簿同标资源再打一轮，验证锁键按资源隔离且可重入
    outcomes, _, _ = _race_once(client, 2, 1, "DUO-RACE-A2", "DUO-RACE-B2")
    assert sorted(o["status"] for o in outcomes) == [200, 409]
    with dbmod.connect() as conn:
        n = conn.execute(
            "SELECT COUNT(*) c FROM tickets WHERE sleeve_id=2 AND instrument_id=1"
            " AND status IN ('open','partial')"
        ).fetchone()["c"]
        assert n == 1
        traces = conn.execute(
            "SELECT COUNT(*) c FROM ticket_contention"
        ).fetchone()["c"]
        assert traces >= 2, "两轮争用均须留痕"
