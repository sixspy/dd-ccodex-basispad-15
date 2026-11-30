# 永续纸面基差台（basispad）

**所属领域：其它垂类行业 · 子方向：web3 区块链 量化交易**

全栈产品：永续标的台账 → 策略纸面簿 → 委托与撮合 → 成交回写 → 资金费率计提 → 标记价盯市 → 保证金与强平队列 → 结算封批 → 链上出入金纸面台账 → 风控限额。

## 骨架一句话

量化纸面台按永续标的与策略簿下单撮合，资金费率与标记价同源入账，结算封批与强平队列互锁，链上出入金只记账不直连主网。

## H3 切口候选（写路径互斥 · 须择一）

1. **结算封批**：同事务写入正式结算批次并锁住费率/盯市快照，或只写影子结算草案、升正时原子落正式区（正式区升正前零改）。
2. **强平执行**：同事务立即写正式强平成交并扣减保证金，或影子强平草案确认后原子落正式强平。
3. **资金费率计提**：同事务写正式费率台账行，或影子计提草案升正。

正确性口径只能走甲乙中的一种且两边不得混用。

## 一键起环境

```bash
docker compose up -d --build
```

浏览器：http://localhost:11740

- `admin` / `admin123`（管理员）
- `trader` / `trader123`（交易员）
- `viewer` / `viewer123`（只读）

## 本地开发

```powershell
cd projects/19-basispad
$env:PYTHONPATH="backend"
python -m uvicorn app:app --app-dir backend --reload --port 8040
python -m pytest
python scripts/count_loc.py
```

## 空桩

- 链上预言机桥（`chain_oracle`）
- 中心化所行情桥（`cex_bridge`）

接口固定返回 501，题面可点名。

## basispad-15 同簿同标的双委托争用（甲路径，闸口封死）

口径唯一、禁止与乙路径混用：同簿同标的**新开委托互斥**，第二笔正式委托**整笔拒写**
（`tickets` 正式表零增），只在 `ticket_contention` 争用痕表与 `audit_logs` 留痕，绝不伪造成功；
不设影子委托草案（乙路径）。

- 锁键：`sleeve_inst_open:{sleeve_id}:{instrument_id}`，互斥判定、正式写入与锁释放同事务核销；
  会话号（登录 token）即锁持有者，争用痕同时记录胜方/败方两路会话号与胜方正式委托 ID。
- 库内兜底：`tickets` 上 `(sleeve_id, instrument_id)` 对 `open/partial` 的部分唯一索引，
  锁被绕过也无法双开。
- 风控服务独立联查 `GET /api/risk/duo-check`：双开红灯、有争用痕黄灯、唯一绿灯，
  禁止把双开仓当单笔合规假绿；争用信号不并入正确性口径。
- 对打命令行（两路真实会话并发）：

```bash
python -I scripts/race_sleeve_inst_order.py --base http://127.0.0.1:8040 \
  --sleeve-id 1 --instrument-id 1
```

- 红测指纹（测试器标记〈双单辰互〉）：
  `tests/feat_duo_order_write.py`、`tests/feat_duo_risk_fake.py`、`tests/feat_duo_race.py`。

