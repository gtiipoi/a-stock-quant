# -*- coding: utf-8 -*-
"""
sizing.py —— 仓位计算器
================================================================
规矩不是"想买多少买多少"，是先算清楚：

    ① 单票不超过总资金 30%（纪律第 1 条）
    ② 单笔亏损不超过总资金 3%（纪律第 6 条）
    ③ 买 100 股的整数倍
    ④ 扣掉手续费（万0.86 + 印花税 + 过户费）

给你三个数：
    · 最多能买几股（受上面规则限制）
    · 止损价在哪
    · 真跌到止损，亏多少钱（占总资金几个点）
"""

FEE_RATE = 0.000086     # 佣金 万0.86
STAMP = 0.001           # 印花税（卖出）
TRANSFER = 0.00001      # 过户费
MIN_FEE = 5.0           # 佣金最低 5 元


def _buy_fee(amount):
    """买入手续费"""
    comm = max(amount * FEE_RATE, MIN_FEE)
    transfer = amount * TRANSFER
    return round(comm + transfer, 2)


def calc(capital: float, price: float, stop: float = None,
         max_pos_pct: float = 30.0, max_loss_pct: float = 3.0) -> dict:
    """算仓位

    capital: 总资金
    price:   买入价
    stop:    止损价（不填则按 8% 估算）
    """
    out = {"ok": True}

    if capital <= 0 or price <= 0:
        return {"ok": False, "error": "总资金和买入价必须大于 0"}

    if stop is None:
        stop = round(price * 0.92, 2)
        out["stop_estimated"] = True
    if stop >= price:
        return {"ok": False, "error": f"止损价 {stop} 必须低于买入价 {price}"}

    # ── 规则 ①：单票仓位上限 ──
    max_amount = capital * max_pos_pct / 100
    shares_by_pos = int(max_amount / price / 100) * 100

    # ── 规则 ②：单笔亏损上限 ──
    max_loss = capital * max_loss_pct / 100
    per_share_loss = price - stop
    shares_by_loss = int(max_loss / per_share_loss / 100) * 100

    # ── 取两个限制里更严的 ──
    shares = min(shares_by_pos, shares_by_loss)
    # 减掉手续费后还能买得起
    while shares > 0:
        cost = shares * price
        fee = _buy_fee(cost)
        if cost + fee <= capital:
            break
        shares -= 100

    if shares < 100:
        return {
            "ok": False,
            "error": f"资金不够买 100 股（买 100 股要 {round(price*100, 2)} 元，"
                     f"你的规则允许的上限是 {round(max_amount, 0)} 元）",
            "max_amount": round(max_amount, 2),
            "shares_by_pos": shares_by_pos,
            "shares_by_loss": shares_by_loss,
        }

    cost = shares * price
    fee = _buy_fee(cost)
    total = cost + fee
    real_loss = shares * per_share_loss

    # 卖出成本（涨到目标或止损卖出）
    sell_fee_at_cost = round(cost * (FEE_RATE + STAMP + TRANSFER), 2)
    sell_fee_at_cost = max(sell_fee_at_cost, MIN_FEE + cost * TRANSFER)

    out.update({
        "shares": shares,
        "cost": round(cost, 2),
        "fee": fee,
        "total": round(total, 2),
        "stop": round(stop, 2),
        "stop_pct": round((stop / price - 1) * 100, 2),
        "real_loss": round(real_loss, 2),
        "real_loss_pct": round(real_loss / capital * 100, 2),
        "position_pct": round(total / capital * 100, 2),
        "cash_left": round(capital - total, 2),
        "cash_left_pct": round((capital - total) / capital * 100, 2),
        # 保本价（含买+卖手续费）
        "breakeven": round((cost + fee + sell_fee_at_cost) / shares, 3),
        "breakeven_pct": round(((cost + fee + sell_fee_at_cost) / shares / price - 1) * 100, 2),
        # 限制来源
        "limited_by": "仓位上限 30%" if shares_by_pos <= shares_by_loss else "亏损上限 3%",
        "shares_by_pos": shares_by_pos,
        "shares_by_loss": shares_by_loss,
        "max_amount": round(max_amount, 2),
        "max_loss": round(max_loss, 2),
    })
    return out


def batch(capital: float, items: list) -> dict:
    """一次算多只（看资金怎么分）"""
    out = []
    remain = capital
    for it in items:
        r = calc(remain, it.get("price", 0), it.get("stop"),
                 it.get("max_pos_pct", 30), it.get("max_loss_pct", 3))
        r["code"] = it.get("code")
        r["name"] = it.get("name")
        out.append(r)
        if r.get("total"):
            remain -= r["total"]
    return {
        "ok": True,
        "capital": capital,
        "items": out,
        "remain": round(remain, 2),
        "note": "按顺序分配，每只都按「剩余资金」重新算，所以后面会越来越少。",
    }
