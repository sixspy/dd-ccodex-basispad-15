"""写路径资源锁。"""
from __future__ import annotations

import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from auth import current_user
from db import connect

router = APIRouter(prefix="/api/locks", tags=["locks"])

# basispad-15 锁键：同簿同标的新开委托互斥。口径甲，全链路只认这一个键格式。
SLEEVE_INST_OPEN_PREFIX = "sleeve_inst_open"


def sleeve_inst_open_resource(sleeve_id: int, instrument_id: int) -> str:
    return f"{SLEEVE_INST_OPEN_PREFIX}:{sleeve_id}:{instrument_id}"


class LockBody(BaseModel):
    resource: str
    reason: str = ""
    ttl_sec: int = 120


class Contention(BaseException):
    """同簿同标新开委托争用落败信号（甲路径：整笔拒写，仅留争用痕）。

    继承 BaseException 以免被业务代码里宽泛的 except Exception 吞掉。
    """

    def __init__(self, resource: str, winner: dict):
        self.resource = resource
        self.winner = winner
        super().__init__(f"同簿同标的委托互斥争用落败: {resource}")


def acquire_lock(conn, resource: str, holder: str, reason: str = "", ttl_sec: int = 120) -> None:
    now = time.time()
    conn.execute("DELETE FROM write_locks WHERE expires_at < ?", (now,))
    row = conn.execute("SELECT * FROM write_locks WHERE resource=?", (resource,)).fetchone()
    if row and row["holder"] != holder and row["expires_at"] > now:
        raise HTTPException(409, f"资源锁定中: {resource} by {row['holder']}")
    conn.execute("DELETE FROM write_locks WHERE resource=?", (resource,))
    conn.execute(
        "INSERT INTO write_locks(resource,holder,reason,expires_at) VALUES(?,?,?,?)",
        (resource, holder, reason, now + ttl_sec),
    )


def release_lock(conn, resource: str, holder: str) -> None:
    conn.execute("DELETE FROM write_locks WHERE resource=? AND holder=?", (resource, holder))


def acquire_sleeve_inst_open_lock(conn, sleeve_id: int, instrument_id: int, session: str) -> str:
    """同簿同标的新开委托互斥锁。争用落败抛 Contention，由委托服务记痕后拒写。

    互斥判定与锁写入在同一连接/同一事务内完成，配合 tickets 部分唯一索引
    形成「锁联查 + 跨表正式零增」双保险。
    """
    resource = sleeve_inst_open_resource(sleeve_id, instrument_id)
    now = time.time()
    conn.execute("DELETE FROM write_locks WHERE expires_at < ?", (now,))
    lock_row = conn.execute(
        "SELECT * FROM write_locks WHERE resource=?", (resource,)
    ).fetchone()
    if lock_row and lock_row["holder"] != session and lock_row["expires_at"] > now:
        winner_ticket = conn.execute(
            "SELECT id, code, mutex_session, created_by FROM tickets"
            " WHERE sleeve_id=? AND instrument_id=? AND status IN ('open','partial')"
            " ORDER BY id LIMIT 1",
            (sleeve_id, instrument_id),
        ).fetchone()
        winner = {
            "session": (winner_ticket["mutex_session"] if winner_ticket else "")
            or lock_row["holder"],
            "ticket_id": winner_ticket["id"] if winner_ticket else None,
            "ticket_code": winner_ticket["code"] if winner_ticket else "",
        }
        raise Contention(resource, winner)
    # 同会话重入：先删后插，刷新 TTL
    conn.execute("DELETE FROM write_locks WHERE resource=?", (resource,))
    conn.execute(
        "INSERT INTO write_locks(resource,holder,reason,expires_at) VALUES(?,?,?,?)",
        (resource, session, "sleeve_inst_open_mutex", now + 120),
    )
    return resource


def record_contention(conn, resource: str, sleeve_id: int, instrument_id: int,
                      requested_code: str, winner: dict, loser_session: str, detail: str) -> int:
    """败方只落争用痕，不触碰 tickets 正式表。"""
    cur = conn.execute(
        "INSERT INTO ticket_contention(lock_resource,sleeve_id,instrument_id,requested_code,"
        "winner_session,loser_session,winner_ticket_id,detail,created_at)"
        " VALUES(?,?,?,?,?,?,?,?,?)",
        (
            resource,
            sleeve_id,
            instrument_id,
            requested_code,
            winner.get("session", ""),
            loser_session,
            winner.get("ticket_id"),
            detail,
            time.time(),
        ),
    )
    return cur.lastrowid


@router.get("")
def list_locks(user=Depends(current_user)):
    with connect() as conn:
        rows = conn.execute("SELECT * FROM write_locks ORDER BY id DESC").fetchall()
        return [dict(r) for r in rows]


@router.get("/contention")
def list_contention(sleeve_id: int | None = None, user=Depends(current_user)):
    """同簿同标争用痕（甲路径：败方正式委托零增，仅此处与审计可查）。"""
    sql = "SELECT * FROM ticket_contention"
    args: list = []
    if sleeve_id is not None:
        sql += " WHERE sleeve_id=?"
        args.append(sleeve_id)
    sql += " ORDER BY id DESC LIMIT 200"
    with connect() as conn:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]


@router.post("/acquire")
def api_acquire(body: LockBody, user=Depends(current_user)):
    with connect() as conn:
        acquire_lock(conn, body.resource, user["username"], body.reason, body.ttl_sec)
        conn.commit()
    return {"ok": True, "resource": body.resource, "holder": user["username"]}


@router.post("/release")
def api_release(body: LockBody, user=Depends(current_user)):
    with connect() as conn:
        release_lock(conn, body.resource, user["username"])
        conn.commit()
    return {"ok": True}
