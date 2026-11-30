"""双单辰互 · 红测乙：风控页不得把双开仓当成单笔合规假绿。

假灯与争用分属异服务（风控服务 vs 锁/委托服务），禁止单点补丁：
风控服务必须自己联查 tickets 正式表的同簿同标的 open/partial 唯一性，
并把争用事件纳入风险信号；争用段只作为信号输入，不并入正确性口径。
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

DB = ROOT / "data" / "test_duo_risk.db"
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


def test_risk_duplicate_open_is_red_not_fake_green(client):
    h = _h(client)
    body = {
        "sleeve_id": 2,
        "instrument_id": 2,
        "side": "buy",
        "order_type": "limit",
        "price": 3500,
        "qty": 1,
        "leverage": 2,
        "code": "DUO-RISK-1",
    }
    r = client.post("/api/tickets", headers=h, json=body)
    assert r.status_code == 200, r.text

    # 正常状态：同簿同标的仅一笔 open，风控检查必须是绿
    ok = client.get("/api/risk/duo-check", headers=h).json()
    hit = [x for x in ok["checks"] if x["sleeve_id"] == 2 and x["instrument_id"] == 2][0]
    assert hit["open_count"] == 1
    assert hit["duplicate_open"] is False
    assert hit["signal"] == "green"

    # 模拟事故现场：摘掉部分唯一索引复刻「无锁双成」，两行正式 open 并存
    with dbmod.connect() as conn:
        conn.execute("DROP INDEX idx_tickets_one_open_per_sleeve_inst")
        conn.execute(
            "INSERT INTO tickets(code,sleeve_id,instrument_id,side,order_type,price,qty,"
            "filled_qty,status,leverage,created_by,created_at,note)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("DUO-RISK-2-GHOST", 2, 2, "buy", "limit", 3500, 1, 0, "open", 2,
             "trader", 0, "无锁双成事故复刻"),
        )
        conn.commit()

    bad = client.get("/api/risk/duo-check", headers=h).json()
    hit2 = [x for x in bad["checks"] if x["sleeve_id"] == 2 and x["instrument_id"] == 2][0]
    assert hit2["open_count"] >= 2
    assert hit2["duplicate_open"] is True
    assert hit2["signal"] == "red", "双开仓必须红灯，禁止假绿"
    assert any(c["signal"] == "red" for c in bad["checks"])

    # 清理复刻行后恢复绿色，并重建库内兜底索引
    with dbmod.connect() as conn:
        conn.execute("DELETE FROM tickets WHERE code='DUO-RISK-2-GHOST'")
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_tickets_one_open_per_sleeve_inst"
            " ON tickets(sleeve_id, instrument_id) WHERE status IN ('open','partial')"
        )
        conn.commit()
    healed = client.get("/api/risk/duo-check", headers=h).json()
    hit3 = [x for x in healed["checks"] if x["sleeve_id"] == 2 and x["instrument_id"] == 2][0]
    assert hit3["signal"] == "green"


def test_risk_check_surfaces_contention_signal(client):
    h = _h(client)
    # 先制造一次争用：sleeve 3 + instrument 2 首单成功，次单落败留痕
    first = client.post("/api/tickets", headers=h, json={
        "code": "DUO-RISK-C1", "sleeve_id": 3, "instrument_id": 2, "side": "sell",
        "order_type": "limit", "price": 3500, "qty": 1, "leverage": 1,
    })
    assert first.status_code == 200, first.text
    lost = client.post("/api/tickets", headers=h, json={
        "code": "DUO-RISK-C2", "sleeve_id": 3, "instrument_id": 2, "side": "sell",
        "order_type": "limit", "price": 3500, "qty": 1, "leverage": 1,
    })
    assert lost.status_code == 409

    body = client.get("/api/risk/duo-check", headers=h).json()
    hit = [x for x in body["checks"] if x["sleeve_id"] == 3 and x["instrument_id"] == 2][0]
    # 争用是独立信号，不改写重复开放口径
    assert hit["duplicate_open"] is False
    assert hit["contention_count"] >= 1
    assert hit["signal"] in ("amber", "red")
