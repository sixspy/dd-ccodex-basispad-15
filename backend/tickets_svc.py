"""委托单。"""
from __future__ import annotations

import sqlite3
import threading
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from auth import current_user, require_roles
from db import audit, connect, row_to_dict
from locks import (
    Contention,
    acquire_sleeve_inst_open_lock,
    record_contention,
    release_lock,
    sleeve_inst_open_resource,
)
from models import ORDER_TYPES, SIDES
from policies import assert_writable_role, notional, round_px, round_qty

router = APIRouter(prefix="/api/tickets", tags=["tickets"])

# 争用复现对齐点：仅测试期注入 threading.Barrier，生产恒为 None。
_test_race_barrier: threading.Barrier | None = None


class TicketBody(BaseModel):
    code: str
    sleeve_id: int
    instrument_id: int
    side: str
    order_type: str = "limit"
    price: float | None = None
    qty: float
    leverage: float = 1
    note: str = ""


@router.get("")
def list_tickets(status: str | None = None, sleeve_id: int | None = None, user=Depends(current_user)):
    sql = "SELECT * FROM tickets WHERE 1=1"
    args: list = []
    if status:
        sql += " AND status=?"
        args.append(status)
    if sleeve_id:
        sql += " AND sleeve_id=?"
        args.append(sleeve_id)
    sql += " ORDER BY id DESC"
    with connect() as conn:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]


@router.get("/{tid}")
def get_ticket(tid: int, user=Depends(current_user)):
    with connect() as conn:
        row = conn.execute("SELECT * FROM tickets WHERE id=?", (tid,)).fetchone()
        if not row:
            raise HTTPException(404, "委托不存在")
        fills = [dict(r) for r in conn.execute("SELECT * FROM fills WHERE ticket_id=?", (tid,)).fetchall()]
        return {**dict(row), "fills": fills}


@router.post("")
def create_ticket(body: TicketBody, user=Depends(require_roles("admin", "trader"))):
    assert_writable_role(user["role"])
    if body.side not in SIDES:
        raise HTTPException(400, "side 非法")
    if body.order_type not in ORDER_TYPES:
        raise HTTPException(400, "order_type 非法")
    # 会话号即锁持有者标识：两路会话抢同一锁键时可区分胜负
    session = user["token"]
    resource = sleeve_inst_open_resource(body.sleeve_id, body.instrument_id)
    # 测试并发对齐点：两路会话在抢锁前同步，复刻同时下单的真实竞态
    if _test_race_barrier is not None:
        _test_race_barrier.wait(timeout=10)
    with connect() as conn:
        try:
            # basispad-15 甲路径：同簿同标的新开委托互斥，锁与正式写入同事务核销。
            acquire_sleeve_inst_open_lock(conn, body.sleeve_id, body.instrument_id, session)
            try:
                ticket = _create_ticket_locked(conn, body, user, session)
                conn.commit()
                return ticket
            finally:
                # 无论成功还是业务校验失败，请求结束即释放同簿同标锁，不残留
                try:
                    release_lock(conn, resource, session)
                    conn.commit()
                except sqlite3.Error:
                    conn.rollback()
        except Contention as lost:
            # 败方：正式委托整笔拒写（tickets 零增），只留争用痕 + 审计，绝不伪造成功
            record_contention(
                conn,
                lost.resource,
                body.sleeve_id,
                body.instrument_id,
                body.code,
                lost.winner,
                session,
                f"落败会话={session}；胜方会话={lost.winner.get('session')}；"
                f"胜方正式委托={lost.winner.get('ticket_code') or lost.winner.get('ticket_id')}",
            )
            audit(
                conn, user["username"], "contention_lost", "ticket", body.code,
                f"同簿同标争用拒写 lock={lost.resource} winner={lost.winner.get('session')}",
            )
            conn.commit()
            raise HTTPException(
                409,
                "同簿同标的委托互斥争用落败：该资源已有未完成正式委托，本笔整笔拒写，仅记争用痕",
            )
        except sqlite3.IntegrityError as exc:
            # 库内兜底（部分唯一索引）被触发：同样按败方留痕，正式零增
            conn.rollback()
            record_contention(
                conn, resource, body.sleeve_id, body.instrument_id, body.code,
                {"session": "", "ticket_id": None, "ticket_code": ""}, session,
                f"唯一性兜底拒写: {exc}",
            )
            audit(conn, user["username"], "contention_lost", "ticket", body.code,
                  f"同簿同标唯一索引兜底 lock={resource}")
            conn.commit()
            raise HTTPException(
                409, "同簿同标的委托互斥：正式委托唯一性兜底拒写，仅记争用痕"
            )


def _create_ticket_locked(conn, body: TicketBody, user: dict, session: str) -> dict:
    sleeve = conn.execute("SELECT * FROM sleeves WHERE id=?", (body.sleeve_id,)).fetchone()
    if not sleeve:
        raise HTTPException(404, "策略簿不存在")
    if sleeve["status"] != "active":
        raise HTTPException(409, "策略簿非 active，禁止下单")
    inst = conn.execute("SELECT * FROM instruments WHERE id=?", (body.instrument_id,)).fetchone()
    if not inst or inst["status"] != "active":
        raise HTTPException(404, "标的不可用")
    if body.leverage > inst["max_leverage"]:
        raise HTTPException(400, "杠杆超限")
    qty = round_qty(body.qty, inst["lot_size"])
    if qty <= 0:
        raise HTTPException(400, "数量无效")
    price = body.price
    if body.order_type != "market":
        if price is None:
            raise HTTPException(400, "限价单须给 price")
        price = round_px(price, inst["tick_size"])
    mark = conn.execute(
        "SELECT mark FROM mark_prices WHERE instrument_id=?", (body.instrument_id,)
    ).fetchone()
    ref = price if price is not None else (mark["mark"] if mark else 0)
    lim = conn.execute(
        "SELECT * FROM risk_limits WHERE sleeve_id=? AND (instrument_id IS NULL OR instrument_id=?)",
        (body.sleeve_id, body.instrument_id),
    ).fetchone()
    if lim and notional(ref, qty) > lim["max_order_notional"]:
        raise HTTPException(409, "超过单笔名义限额")
    if conn.execute("SELECT 1 FROM tickets WHERE code=?", (body.code,)).fetchone():
        raise HTTPException(409, "code 已存在")
    # 锁联查：拿锁后再确认无并存正式 open/partial（防御锁 TTL 失效等边角）
    dup = conn.execute(
        "SELECT id, code, mutex_session FROM tickets WHERE sleeve_id=? AND instrument_id=?"
        " AND status IN ('open','partial') ORDER BY id LIMIT 1",
        (body.sleeve_id, body.instrument_id),
    ).fetchone()
    if dup:
        raise Contention(sleeve_inst_open_resource(body.sleeve_id, body.instrument_id),
                         {"session": dup["mutex_session"], "ticket_id": dup["id"],
                          "ticket_code": dup["code"]})
    now = time.time()
    cur = conn.execute(
        "INSERT INTO tickets(code,sleeve_id,instrument_id,side,order_type,price,qty,filled_qty,"
        "status,leverage,created_by,created_at,mutex_session,note)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            body.code,
            body.sleeve_id,
            body.instrument_id,
            body.side,
            body.order_type,
            price,
            qty,
            0,
            "open",
            body.leverage,
            user["username"],
            now,
            session,
            body.note,
        ),
    )
    tid = cur.lastrowid
    audit(conn, user["username"], "create", "ticket", tid, body.code)
    return row_to_dict(conn.execute("SELECT * FROM tickets WHERE id=?", (tid,)).fetchone())


@router.post("/{tid}/cancel")
def cancel_ticket(tid: int, user=Depends(require_roles("admin", "trader"))):
    assert_writable_role(user["role"])
    with connect() as conn:
        row = conn.execute("SELECT * FROM tickets WHERE id=?", (tid,)).fetchone()
        if not row:
            raise HTTPException(404, "委托不存在")
        if row["status"] not in ("open", "partial"):
            raise HTTPException(409, "当前状态不可撤")
        conn.execute("UPDATE tickets SET status='cancelled' WHERE id=?", (tid,))
        audit(conn, user["username"], "cancel", "ticket", tid, row["code"])
        conn.commit()
        return {"ok": True, "status": "cancelled"}
