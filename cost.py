# -*- coding: utf-8 -*-
"""
cost.py —— 持仓成本统计
================================================================
你的费率：佣金万 0.86，印花税千 1（卖出），过户费万 0.1（沪深都收）

统计：
    已发生成本   从交易日志算（买卖都算）
    预估成本     如果要清掉全部持仓，还需要多少钱
    历史累计     所有交易的手续费总和
"""

import time

import config

# 用户的真实费率
FEE_RATE = 0.000086      # 佣金 万 0.86（双边）
STAMP_RATE = 0.001       # 印花税 千 1（卖出单边）
TRANSFER_RATE = 0.00001  # 过户费 万 0.1（双边，沪深都收）
MIN_FEE = 5.0            # 最低佣金（元，多数券商）


def _fee(amount, side="buy", min_fee=None):
    """单笔交易的费用明细

    amount: 成交金额（元）
    side:   buy / sell
    """
    mf = MIN_FEE if min_fee is None else min_fee
    commission = max(amount * FEE_RATE, mf)
    stamp = amount * STAMP_RATE if side == "sell" else 0.0
    transfer = amount * TRANSFER_RATE
    total = commission + stamp + transfer
    return {
        "commission": round(commission, 2),
        "stamp": round(stamp, 2),
        "transfer": round(transfer, 2),
        "total": round(total, 2),
        "rate": round(total / amount * 100, 4) if amount > 0 else 0,
    }


def summary() -> dict:
    """当前持仓的成本统计"""
    import portfolio_extra as PE
    import positions as pos_mod

    items = pos_mod.load_items()
    if not items:
        return {"ok": True, "available": False, "note": "还没有持仓"}

    # 拉实时价（positions.json 里只有成本，没有现价）
    try:
        from quant import load_data
        for it in items:
            if it.get("price"):
                continue
            try:
                df = load_data(it.get("code"))
                if df is not None and len(df):
                    it["price"] = float(df.iloc[-1]["close"])
            except Exception:
                pass
    except Exception:
        pass

    rows = []
    total_value = 0.0
    total_sell_cost = 0.0
    total_fee_paid = 0.0  # 买入时已经付的

    for it in items:
        code = it.get("code")
        shares = int(it.get("shares") or 0)
        cost = float(it.get("cost") or 0)
        price = float(it.get("price") or 0) or cost

        if shares <= 0:
            continue

        buy_amt = cost * shares
        sell_amt = price * shares
        buy_fee = _fee(buy_amt, "buy")
        sell_fee = _fee(sell_amt, "sell")

        # 保本价：卖出后不亏本的价格
        # 需要 sell_amt - sell_fee >= buy_amt + buy_fee
        # sell_amt * (1 - STAMP - TRANSFER) - commission = buy_amt + buy_fee
        net_ratio = 1 - STAMP_RATE - TRANSFER_RATE
        breakeven_amt = (buy_amt + buy_fee["total"])
        # 反解价格（假设佣金按比例，不低于最低）
        be_price = breakeven_amt / (shares * net_ratio)
        # 如果最低佣金主导，迭代修正
        for _ in range(3):
            f = _fee(be_price * shares, "sell")
            be_price = (breakeven_amt + f["total"]) / (shares * net_ratio)

        rows.append({
            "code": code,
            "name": it.get("name") or "",
            "shares": shares,
            "cost": round(cost, 3),
            "price": round(price, 3),
            "value": round(sell_amt, 2),
            "buy_fee": buy_fee,
            "sell_fee": sell_fee,
            "breakeven": round(be_price, 3),
            "gap_to_breakeven": round((be_price / price - 1) * 100, 2) if price else None,
        })

        total_value += sell_amt
        total_sell_cost += sell_fee["total"]
        total_fee_paid += buy_fee["total"]

    # 交易日志里的历史成本
    hist = _history_cost()

    # 汇总
    all_in = total_value + total_sell_cost
    return {
        "ok": True,
        "available": bool(rows),
        "rates": {
            "commission": "万 0.86（双边，最低 5 元）",
            "stamp": "千 1（卖出）",
            "transfer": "万 0.1（双边）",
            "round_trip": f"约 {round((FEE_RATE * 2 + STAMP_RATE + TRANSFER_RATE * 2) * 100, 3)}%",
        },
        "items": rows,
        "count": len(rows),
        "total_value": round(total_value, 2),
        "if_sell_all_cost": round(total_sell_cost, 2),
        "buy_fee_already": round(total_fee_paid, 2),
        "net_after_sell": round(total_value - total_sell_cost, 2),
        "history": hist,
        "verdict": _verdict(rows, total_sell_cost, total_value),
    }


def _history_cost() -> dict:
    """从交易日志统计历史手续费"""
    import portfolio_extra as PE
    try:
        d = PE.journal_list()
    except Exception:
        return {"available": False, "note": "交易日志读取失败"}

    entries = d.get("entries") or []
    if not entries:
        return {"available": False, "note": "交易日志还是空的，记几笔就能统计"}

    total_comm = 0.0
    total_stamp = 0.0
    total_transfer = 0.0
    n_buy = n_sell = 0
    total_amount = 0.0

    for e in entries:
        price = float(e.get("price") or 0)
        shares = int(e.get("shares") or 0)
        if not price or not shares:
            continue
        amt = price * shares
        side = "sell" if "卖" in str(e.get("action")) else "buy"
        f = _fee(amt, side)
        total_comm += f["commission"]
        total_stamp += f["stamp"]
        total_transfer += f["transfer"]
        total_amount += amt
        if side == "sell":
            n_sell += 1
        else:
            n_buy += 1

    total = total_comm + total_stamp + total_transfer
    return {
        "available": True,
        "count": len(entries),
        "buy": n_buy, "sell": n_sell,
        "total_amount": round(total_amount, 2),
        "commission": round(total_comm, 2),
        "stamp": round(total_stamp, 2),
        "transfer": round(total_transfer, 2),
        "total": round(total, 2),
        "pct_of_amount": round(total / total_amount * 100, 3) if total_amount else 0,
    }


def _verdict(rows, sell_cost, total_value):
    if not rows:
        return "没有持仓"
    pct = sell_cost / total_value * 100 if total_value else 0
    worst = max(rows, key=lambda x: x.get("gap_to_breakeven") or 0)
    parts = [f"清仓要花 {sell_cost:.0f} 元（占市值 {pct:.2f}%）"]
    if worst.get("gap_to_breakeven") and worst["gap_to_breakeven"] > 0:
        parts.append(f"保本最难的是 {worst['name'] or worst['code']}，"
                     f"要涨 {worst['gap_to_breakeven']}% 才回本（保费 {worst['breakeven']}）")
    else:
        parts.append("所有持仓都在保本价之上")
    return "；".join(parts)
