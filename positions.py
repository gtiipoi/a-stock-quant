# -*- coding: utf-8 -*-
"""
positions.py —— 持仓台账 + 账户
================================================================
回答两个问题：
    「我的账户整体怎么样」  ← 本金 / 可用资金 / 总资产 / 总盈亏 / 仓位
    「我手里的票该怎么办」  ← 浮亏 / 距止损 / 评级 / 信号 / 建议

存储：positions.json
    {
      "account": {"capital": 100000, "cash": 20000},
      "items":   [{code,name,cost,shares,buy_date,note}],      # 当前持仓
      "closed":  [{code,name,cost,shares,sell_price,sell_date,pnl,note}]  # 已平仓
    }

兼容旧格式（顶层直接是数组，或只有 items）。
"""

import json
from pathlib import Path
from datetime import date

POS_FILE = Path(__file__).parent / "positions.json"

EMPTY_DB = {"account": {"capital": 0, "cash": 0}, "items": [], "closed": []}


# ══════════════════════════════════════════════════════════════
#  存储（统一读写一个 DB 结构）
# ══════════════════════════════════════════════════════════════
def load_db() -> dict:
    if not POS_FILE.exists():
        return dict(EMPTY_DB, account=dict(EMPTY_DB["account"]), items=[], closed=[])

    try:
        raw = json.loads(POS_FILE.read_text(encoding="utf-8-sig"))
    except Exception:
        return dict(EMPTY_DB, account=dict(EMPTY_DB["account"]), items=[], closed=[])

    # 旧格式兼容：顶层是数组
    if isinstance(raw, list):
        return {"account": dict(EMPTY_DB["account"]),
                "items": [x for x in raw if isinstance(x, dict) and x.get("code")],
                "closed": []}

    account = raw.get("account") or {}
    db = {
        "account": {
            "capital": float(account.get("capital") or 0),
            "cash": float(account.get("cash") or 0),
        },
        "items": [x for x in (raw.get("items") or []) if isinstance(x, dict) and x.get("code")],
        "closed": [x for x in (raw.get("closed") or []) if isinstance(x, dict) and x.get("code")],
    }
    return db


def save_db(db: dict) -> bool:
    try:
        db["updated_at"] = date.today().isoformat()
        POS_FILE.write_text(json.dumps(db, ensure_ascii=False, indent=2), encoding="utf-8")
        return True
    except Exception:
        return False


# ══════════════════════════════════════════════════════════════
#  账户
# ══════════════════════════════════════════════════════════════
def get_account() -> dict:
    return load_db()["account"]


def set_account(capital=None, cash=None) -> dict:
    db = load_db()
    if capital is not None:
        db["account"]["capital"] = float(capital)
    if cash is not None:
        db["account"]["cash"] = float(cash)
    save_db(db)
    return db["account"]


# ══════════════════════════════════════════════════════════════
#  持仓增删改
# ══════════════════════════════════════════════════════════════
def load_items() -> list:
    return load_db()["items"]


# 兼容旧接口名
def load() -> list:
    return load_items()


def upsert(code: str, cost: float, shares: int, name: str = "",
           buy_date: str = "", note: str = "") -> dict:
    """新增或整体覆盖一只持仓"""
    code = str(code).strip().zfill(6)
    db = load_db()
    for it in db["items"]:
        if it["code"] == code:
            it.update({"cost": float(cost), "shares": int(shares)})
            if name:
                it["name"] = name
            if buy_date:
                it["buy_date"] = buy_date
            if note != "":
                it["note"] = note
            save_db(db)
            return it
    item = {"code": code, "name": name or code, "cost": float(cost),
            "shares": int(shares), "buy_date": buy_date or date.today().isoformat(),
            "note": note}
    db["items"].append(item)
    save_db(db)
    return item


def update_item(code: str, **fields) -> dict | None:
    """局部修改：成本 / 股数 / 买入日 / 备注 / 名称"""
    code = str(code).strip().zfill(6)
    db = load_db()
    for it in db["items"]:
        if it["code"] != code:
            continue
        if "cost" in fields and fields["cost"] is not None:
            it["cost"] = float(fields["cost"])
        if "shares" in fields and fields["shares"] is not None:
            it["shares"] = int(fields["shares"])
        if "buy_date" in fields and fields["buy_date"]:
            it["buy_date"] = str(fields["buy_date"])[:10]
        if "note" in fields and fields["note"] is not None:
            it["note"] = str(fields["note"])
        if "name" in fields and fields["name"]:
            it["name"] = str(fields["name"])
        save_db(db)
        return it
    return None


def remove(code: str) -> bool:
    code = str(code).strip().zfill(6)
    db = load_db()
    left = [x for x in db["items"] if x["code"] != code]
    if len(left) == len(db["items"]):
        return False
    db["items"] = left
    save_db(db)
    return True


def sell(code: str, sell_price: float, sell_shares: int, sell_date: str = "",
         note: str = "") -> dict:
    """卖出（部分或全部）。已实现盈亏记入 closed，同时减少持仓。"""
    code = str(code).strip().zfill(6)
    db = load_db()
    for it in db["items"]:
        if it["code"] != code:
            continue
        cost = float(it["cost"])
        held = int(it["shares"])
        sell_shares = int(sell_shares)
        if sell_shares <= 0 or sell_shares > held:
            return {"ok": False, "error": f"卖出股数需在 1~{held} 之间"}

        sp = float(sell_price)
        pnl = (sp - cost) * sell_shares
        pnl_pct = (sp / cost - 1) * 100 if cost else 0
        rec = {
            "code": code, "name": it.get("name") or code,
            "cost": round(cost, 2), "shares": sell_shares,
            "sell_price": round(sp, 2),
            "sell_date": sell_date or date.today().isoformat(),
            "pnl": round(pnl, 2), "pnl_pct": round(pnl_pct, 2),
            "note": note,
        }
        db["closed"].append(rec)

        if sell_shares >= held:
            db["items"] = [x for x in db["items"] if x["code"] != code]
            cleared = True
        else:
            it["shares"] = held - sell_shares
            cleared = False

        # 卖出回款进可用资金
        db["account"]["cash"] = float(db["account"].get("cash") or 0) + sp * sell_shares

        save_db(db)
        return {"ok": True, "record": rec, "cleared": cleared,
                "remaining_shares": 0 if cleared else held - sell_shares}

    return {"ok": False, "error": f"{code} 不在持仓里"}


def clear_closed() -> bool:
    db = load_db()
    db["closed"] = []
    return save_db(db)


def get_closed() -> list:
    return load_db()["closed"]


# ══════════════════════════════════════════════════════════════
#  单只持仓计算
# ══════════════════════════════════════════════════════════════
def calc_item(pos: dict, quote: dict, plan: dict = None,
              analysis: dict = None, summary: dict = None) -> dict:
    code = pos["code"]
    cost = float(pos["cost"])
    shares = int(pos["shares"])
    price = quote.get("price")
    if not price:
        return {"code": code, "name": pos.get("name") or code, "cost": cost,
                "shares": shares, "error": "取不到现价", "ok": False}

    price = float(price)
    value = price * shares
    total_cost = cost * shares
    pnl = value - total_cost
    pnl_pct = (price / cost - 1) * 100 if cost else 0

    item = {
        "ok": True, "code": code, "name": pos.get("name") or code,
        "cost": round(cost, 2), "shares": shares,
        "price": round(price, 2), "pct": quote.get("pct"),
        "data_date": quote.get("date"),
        "value": round(value, 0), "total_cost": round(total_cost, 0),
        "pnl": round(pnl, 0), "pnl_pct": round(pnl_pct, 2),
        "day_pnl": round(value * (quote.get("pct") or 0) / 100, 0) if quote.get("pct") is not None else None,
        "buy_date": pos.get("buy_date"), "hold_days": None,
        "note": pos.get("note", ""),
    }

    if pos.get("buy_date"):
        try:
            d0 = date.fromisoformat(str(pos["buy_date"])[:10])
            item["hold_days"] = (date.today() - d0).days
        except Exception:
            pass

    if plan and plan.get("ok"):
        stop = plan.get("stop", {})
        tgt = plan.get("primary_target", {})
        if stop.get("price"):
            sp = float(stop["price"])
            item["stop"] = round(sp, 2)
            item["stop_distance_pct"] = round((sp / price - 1) * 100, 2)
            item["stop_loss_amount"] = round((sp - price) * shares, 0)
            item["broke_stop"] = price <= sp
        if tgt.get("price"):
            tp = float(tgt["price"])
            item["target"] = round(tp, 2)
            item["target_distance_pct"] = round((tp / price - 1) * 100, 2)
            item["target_name"] = tgt.get("name", "目标")

    if analysis and analysis.get("levels"):
        lv = analysis["levels"]
        item["support"] = lv.get("support", [])[:2]
        item["resistance"] = lv.get("resistance", [])[:2]

    if summary and summary.get("ok"):
        item["level"] = summary.get("level")
        item["rating"] = summary.get("rating")
        item["score"] = summary.get("score")
        item["headline"] = summary.get("headline")

    signals = []
    if analysis and analysis.get("indicators"):
        ind = analysis["indicators"]
        j = ind.get("j")
        if j is not None and float(j) > 90:
            signals.append(f"KDJ 的 J 值 {float(j):.0f}（超买）")
        if j is not None and float(j) < 10:
            signals.append(f"KDJ 的 J 值 {float(j):.0f}（超卖）")
        ma20 = ind.get("ma20")
        if ma20 and price < float(ma20) * 0.995:
            signals.append(f"跌破 MA20（{ma20}）")
        if ma20 and price < float(ma20) * 0.98:
            signals.append("已明显跌破 20 日线，中线走弱")
        ma60 = ind.get("ma60")
        if ma60 and price < float(ma60):
            signals.append(f"跌破 MA60（{ma60}）")
        rsi = ind.get("rsi")
        if rsi is not None and float(rsi) > 75:
            signals.append(f"RSI {float(rsi):.0f}（超买区）")

    advice, advice_level = _advise(item, signals)
    item["signals"] = signals
    item["advice"] = advice
    item["advice_level"] = advice_level
    return item


def _advise(item: dict, signals: list) -> tuple:
    price = item["price"]
    pnl_pct = item["pnl_pct"]
    level = item.get("level")
    broke_stop = item.get("broke_stop")

    if broke_stop:
        return (f"已跌破止损位 {item.get('stop')}，按纪律应该走 —— 现在亏 {pnl_pct:+.1f}%，"
                f"再拖下去没有下限", "danger")

    if level == "avoid" and pnl_pct < -3:
        sd = item.get("stop_distance_pct")
        extra = f"，距止损还有 {sd:.1f}%" if sd is not None else ""
        return (f"评级偏空、浮亏 {pnl_pct:.1f}%{extra} —— 反弹到压力位先减仓，别等破位", "danger")

    if pnl_pct < -20:
        return (f"浮亏 {pnl_pct:.1f}%，已经超出单笔 2% 风控的十倍 —— "
                f"该做的是控制剩余风险，不是等回本", "danger")

    td = item.get("target_distance_pct")
    if td is not None and td > -1.5 and pnl_pct > 0:
        return (f"已接近目标位 {item.get('target')}（还差 {abs(td):.1f}%），可以考虑止盈", "warn")

    if any("超买" in s for s in signals):
        return ("短线超买，别在这个位置加仓；有浮盈可以考虑减一点", "warn")

    if level in ("buy", "watch") and pnl_pct > 5:
        return (f"评级{'看多' if level == 'buy' else '偏多'}、浮盈 {pnl_pct:.1f}% —— "
                f"持有，把止损上移到成本价附近保护利润", "ok")

    if level == "hold":
        return ("评级中性，没有明确方向 —— 按预设的止损位拿着，别加仓", "info")

    return ("没有触发任何规则的信号，按原计划持有", "info")


# ══════════════════════════════════════════════════════════════
#  账户汇总
# ══════════════════════════════════════════════════════════════
def aggregate(items: list, account: dict = None, closed: list = None) -> dict:
    """汇总：总资产 / 总盈亏 / 已实现 / 浮动 / 仓位"""
    account = account or {"capital": 0, "cash": 0}
    closed = closed or []
    ok_items = [x for x in items if x.get("ok")]

    total_cost = sum(x["total_cost"] for x in ok_items)
    total_value = sum(x["value"] for x in ok_items)
    float_pnl = total_value - total_cost
    float_pnl_pct = (total_value / total_cost - 1) * 100 if total_cost else 0

    capital = float(account.get("capital") or 0)
    cash_raw = float(account.get("cash") or 0)
    realized = sum(float(x.get("pnl") or 0) for x in closed)

    # 账目应有现金 = 本金 - 持仓成本 + 已实现盈亏
    expected_cash = (capital - total_cost + realized) if capital else None

    # 没填可用资金 → 自动推算；填了但偏差大 → 保留用户值并给出核对提醒
    if capital and (cash_raw == 0 or abs(cash_raw) < 1):
        cash = max(0.0, expected_cash)
        cash_source = "auto"
        cash_gap = 0.0
    else:
        cash = cash_raw
        cash_source = "manual"
        cash_gap = (cash - expected_cash) if expected_cash is not None else 0.0

    total_assets = total_value + cash
    total_pnl = total_assets - capital if capital else float_pnl + realized
    total_pnl_pct = (total_assets / capital - 1) * 100 if capital else 0

    # 账目不平提醒（偏差超过本金 1% 就提示）
    cash_warning = None
    if expected_cash is not None and abs(cash_gap) > max(1000, capital * 0.01):
        cash_warning = (f"可用资金与账目不符：你填 {cash:,.0f}，按「本金 − 持仓成本 + 已实现」应为 "
                        f"{expected_cash:,.0f}，差 {cash_gap:+,.0f}。"
                        f"若不是漏记资金，请核对本金或可用资金")
    day_pnl = sum(x.get("day_pnl") or 0 for x in ok_items)

    for x in ok_items:
        x["weight"] = round(x["value"] / total_value * 100, 1) if total_value else 0
        x["account_weight"] = round(x["value"] / total_assets * 100, 1) if total_assets else 0

    order = {"danger": 0, "warn": 1, "ok": 2, "info": 3}
    ok_items.sort(key=lambda x: (order.get(x.get("advice_level"), 9), -abs(x["pnl"])))

    return {
        "account": {
            "capital": round(capital, 0),
            "cash": round(cash, 0),
            "total_assets": round(total_assets, 0),
            "position_value": round(total_value, 0),
            "position_pct": round(total_value / total_assets * 100, 1) if total_assets else 0,
            "total_pnl": round(total_pnl, 0),
            "total_pnl_pct": round(total_pnl_pct, 2),
            "float_pnl": round(float_pnl, 0),
            "float_pnl_pct": round(float_pnl_pct, 2),
            "realized_pnl": round(realized, 0),
            "day_pnl": round(day_pnl, 0),
            "closed_count": len(closed),
            "expected_cash": round(expected_cash, 0) if expected_cash is not None else None,
            "cash_source": cash_source,
            "cash_gap": round(cash_gap, 0),
            "cash_warning": cash_warning,
        },
        "count": len(ok_items),
        "total_cost": round(total_cost, 0),
        "total_value": round(total_value, 0),
        "total_pnl": round(total_pnl, 0),
        "pnl_pct": round(total_pnl_pct, 2),
        "danger_count": sum(1 for x in ok_items if x.get("advice_level") == "danger"),
        "warn_count": sum(1 for x in ok_items if x.get("advice_level") == "warn"),
        "items": ok_items,
        "closed": sorted(closed, key=lambda x: x.get("sell_date") or "", reverse=True)[:30],
    }
