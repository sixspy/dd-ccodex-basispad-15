#!/usr/bin/env python3
"""对打命令行 race_sleeve_inst_order（basispad-15 双单辰互）。

两路会话对同一策略簿、同一永续标的同时下新开委托，验证：
  1. 同簿同标的委托互斥 —— 一成一拒；
  2. 败方正式委托零增，只留争用痕（ticket_contention / audit_logs）；
  3. 交班信息：锁键与两路会话号齐备。

用法：
  python -I scripts/race_sleeve_inst_order.py --base http://127.0.0.1:8040 \
      --sleeve-id 1 --instrument-id 1
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import urllib.error
import urllib.request


def _post(base: str, path: str, body: dict, token: str | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(base.rstrip("/") + path, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        try:
            payload = json.loads(exc.read().decode("utf-8") or "{}")
        except json.JSONDecodeError:
            payload = {}
        return exc.code, payload


def _get(base: str, path: str, token: str) -> dict:
    req = urllib.request.Request(base.rstrip("/") + path, method="GET")
    req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _login(base: str, username: str, password: str) -> str:
    _, body = _post(base, "/api/auth/login", {"username": username, "password": password})
    return body["token"]


def main() -> int:
    ap = argparse.ArgumentParser(description="同簿同标的双会话委托争用对打")
    ap.add_argument("--base", default="http://127.0.0.1:8040")
    ap.add_argument("--sleeve-id", type=int, required=True)
    ap.add_argument("--instrument-id", type=int, required=True)
    ap.add_argument("--user-a", default="trader")
    ap.add_argument("--user-b", default="admin")
    ap.add_argument("--password-a", default="trader123")
    ap.add_argument("--password-b", default="admin123")
    ap.add_argument("--tag", default="RACECLI")
    args = ap.parse_args()

    token_a = _login(args.base, args.user_a, args.password_a)
    token_b = _login(args.base, args.user_b, args.password_b)
    lock_resource = f"sleeve_inst_open:{args.sleeve_id}:{args.instrument_id}"
    print(f"[race_sleeve_inst_order] 锁键={lock_resource}")
    print(f"[race_sleeve_inst_order] 会话号A({args.user_a})={token_a}")
    print(f"[race_sleeve_inst_order] 会话号B({args.user_b})={token_b}")

    barrier = threading.Barrier(2)
    results: list[dict] = []

    def worker(token: str, username: str, code: str) -> None:
        body = {
            "code": code,
            "sleeve_id": args.sleeve_id,
            "instrument_id": args.instrument_id,
            "side": "buy",
            "order_type": "limit",
            "price": 67000,
            "qty": 0.1,
            "leverage": 2,
        }
        barrier.wait(timeout=15)
        status, payload = _post(args.base, "/api/tickets", body, token)
        results.append({"user": username, "session": token, "code": code,
                        "http": status, "payload": payload})

    t1 = threading.Thread(
        target=worker, args=(token_a, args.user_a, f"{args.tag}-A"), daemon=True
    )
    t2 = threading.Thread(
        target=worker, args=(token_b, args.user_b, f"{args.tag}-B"), daemon=True
    )
    t1.start(); t2.start()
    t1.join(); t2.join()

    ok = [r for r in results if r["http"] == 200]
    lost = [r for r in results if r["http"] == 409]
    for r in results:
        print(f"[result] user={r['user']} code={r['code']} http={r['http']} "
              f"detail={r['payload'].get('detail', '')}")

    # 争用痕与正式零增联查
    traces = _get(args.base, "/api/locks/contention", token_a)
    recent = [t for t in traces
              if t["sleeve_id"] == args.sleeve_id and t["instrument_id"] == args.instrument_id][:2]
    for t in recent:
        print(f"[contention] id={t['id']} requested={t['requested_code']} "
              f"lock={t['lock_resource']} winner_session={t['winner_session']} "
              f"loser_session={t['loser_session']} winner_ticket_id={t['winner_ticket_id']}")

    tickets = _get(
        args.base,
        f"/api/tickets?sleeve_id={args.sleeve_id}",
        token_a,
    )
    open_count = [
        x for x in tickets
        if x["instrument_id"] == args.instrument_id and x["status"] in ("open", "partial")
    ]
    print(f"[verify] 同簿同标 open/partial 正式委托数={len(open_count)}（要求=1）")

    passed = len(ok) == 1 and len(lost) == 1 and len(open_count) == 1 and bool(recent)
    print("[verdict]", "PASS 一成一拒、败方零正式、争用痕齐备" if passed else "FAIL 互斥口径被破坏")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
