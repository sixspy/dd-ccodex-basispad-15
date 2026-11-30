"""双单辰互 · 红测甲：同簿同标的两行正式 open 不得并存。

复现链起笔：同簿同标的双会话同时下单，无锁时两笔 open 并存、敞口翻倍。
甲路径口径（当日闸口封死，禁止混用乙）：第二笔正式委托整笔拒写并记争用，
tickets 正式表零增，只允许在争用痕表留痕，且不得伪造成功。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("BASISPAD_TEST", "1")

import db as dbmod  # noqa: E402

DB = ROOT / "data" / "test_duo_write.db"
dbmod.DB_PATH = DB
if DB.exists():
    DB.unlink()

from app import app  # noqa: E402

pytestmark = pytest.mark.双单辰互


@pytest.fixture(scope="module")
def client():
    dbmod.init_db()
    with TestClient(app) as c:
        yield c


def _h(client, username="trader", password="trader123"):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _body(code: str) -> dict:
    # 同簿（sleeve 1）同标的（instrument 1），种子内该组合无 open/partial
    return {
        "code": code,
        "sleeve_id": 1,
        "instrument_id": 1,
        "side": "buy",
        "order_type": "limit",
        "price": 67000,
        "qty": 0.1,
        "leverage": 2,
    }


def test_same_sleeve_inst_second_open_rejected(client):
    h = _h(client)
    r1 = client.post("/api/tickets", headers=h, json=_body("DUO-W-0001"))
    assert r1.status_code == 200, r1.text
    assert r1.json()["status"] == "open"

    r2 = client.post("/api/tickets", headers=h, json=_body("DUO-L-0002"))
    # 甲路径：整笔拒写，不得伪造成功
    assert r2.status_code == 409, r2.text
    assert "争用" in r2.json()["detail"]

    with dbmod.connect() as conn:
        rows = conn.execute(
            "SELECT id FROM tickets WHERE sleeve_id=1 AND instrument_id=1"
            " AND status IN ('open','partial')"
        ).fetchall()
        # 同资源仅一笔正式
        assert len(rows) == 1
        # 败方 code 不得进入正式委托表 —— 正式委托零增
        assert conn.execute(
            "SELECT 1 FROM tickets WHERE code=?", ("DUO-L-0002",)
        ).fetchone() is None
        # 争用痕必须留下，且记录两路会话号与锁键
        mark = conn.execute(
            "SELECT * FROM ticket_contention WHERE requested_code=?", ("DUO-L-0002",)
        ).fetchone()
        assert mark is not None, "败方须留争用痕"
        assert mark["sleeve_id"] == 1 and mark["instrument_id"] == 1
        assert mark["lock_resource"] == "sleeve_inst_open:1:1"
        assert mark["loser_session"]
        assert mark["winner_session"]
        assert mark["winner_session"] != mark["loser_session"] or mark["winner_ticket_id"]
    # 败方失败后，胜方撤单释放资源，后续新委托应能正常成为唯一正式 open
    client.post(f"/api/tickets/{r1.json()['id']}/cancel", headers=h)
    r3 = client.post("/api/tickets", headers=h, json=_body("DUO-W-0003"))
    assert r3.status_code == 200, r3.text
    with dbmod.connect() as conn:
        n = conn.execute(
            "SELECT COUNT(*) c FROM tickets WHERE sleeve_id=1 AND instrument_id=1"
            " AND status IN ('open','partial')"
        ).fetchone()["c"]
        assert n == 1


def test_lock_released_after_business_validation_failure(client):
    h = _h(client)
    admin = _h(client, "admin", "admin123")
    # sleeve 4（SLV-COLD）种子内为 frozen；instrument 1 上它尚无 open
    bad = client.post("/api/tickets", headers=h, json={
        "code": "DUO-FROZEN-1", "sleeve_id": 4, "instrument_id": 1, "side": "buy",
        "order_type": "limit", "price": 67000, "qty": 0.1, "leverage": 1,
    })
    assert bad.status_code == 409, bad.text
    with dbmod.connect() as conn:
        left = conn.execute(
            "SELECT 1 FROM write_locks WHERE resource=?", ("sleeve_inst_open:4:1",)
        ).fetchone()
        assert left is None, "业务失败也须即时释放同簿同标锁"

    # 解冻后同资源立刻可下单，不受 TTL 残留影响
    r = client.patch("/api/sleeves/4", headers=admin, json={"status": "active"})
    assert r.status_code == 200, r.text
    ok = client.post("/api/tickets", headers=h, json={
        "code": "DUO-FROZEN-2", "sleeve_id": 4, "instrument_id": 1, "side": "buy",
        "order_type": "limit", "price": 67000, "qty": 0.1, "leverage": 1,
    })
    assert ok.status_code == 200, ok.text
    client.post(f"/api/tickets/{ok.json()['id']}/cancel", headers=h)
    client.patch("/api/sleeves/4", headers=admin, json={"status": "frozen"})
