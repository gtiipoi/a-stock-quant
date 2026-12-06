# -*- coding: utf-8 -*-
"""
grid.py —— 网格交易
================================================================
把「高抛低吸」变成规则：价格跌一格买一份，涨一格卖一份，
不预测方向，只赚波动。适合日均振幅大、长期横盘或宽幅震荡的票。

两种网格：
    固定比例   base × (1+step)^i        —— 简单直观
    ATR 动态   base ± ATR × k × i       —— 波动大时自动放宽（EasyXT 的做法）

回测是**真实逐日模拟**：
    用当日 high/low 判断是否触及网格价，
    触及就按网格价成交（保守：不看盘中路径，只看是否够到），
    计佣金 + 印花税 + 滑点，和 quant.run_backtest 同口径。

⚠️ 网格的前提假设：价格在区间内来回，不出现单边趋势。
   单边下跌会一路接飞刀，单边上涨会卖飞 —— 回测里能看出这个风险。
"""

import numpy as np
import pandas as pd

import config


def build_grids(base: float, step_pct: float, count: int,
                mode: str = "pct", atr: float = 0) -> list:
    """生成网格价位表

    Args:
        base: 基准价（通常用现价）
        step_pct: 固定模式下每格间距（%），如 2 表示 2%
        count: 单边格数（下方 count 格买入，上方 count 格卖出）
        mode: "pct" 固定比例 / "atr" ATR 动态
        atr: ATR 值（mode="atr" 时必填）

    Returns:
        [{level, price, side}]  level 为负表示下方买入档
    """
    grids = []
    if mode == "atr" and atr > 0:
        for i in range(-count, count + 1):
            price = base - atr * abs(i) if i < 0 else base + atr * abs(i)
            if price <= 0:
                continue
            grids.append({"level": i, "price": round(price, 2),
                          "side": "buy" if i < 0 else ("sell" if i > 0 else "base")})
    else:
        s = step_pct / 100.0
        for i in range(-count, count + 1):
            price = base * ((1 + s) ** i)
            grids.append({"level": i, "price": round(price, 2),
                          "side": "buy" if i < 0 else ("sell" if i > 0 else "base")})
    grids.sort(key=lambda x: x["price"])
    return grids


def backtest_grid(df: pd.DataFrame, base: float, step_pct: float, count: int,
                  shares_per_grid: int, mode: str = "pct", atr: float = 0,
                  init_position: int = 0, fee: float = None, stamp: float = None,
                  slip: float = None, min_fee: float = None) -> dict:
    """网格回测（标准网格逻辑）

    规则：
      · 每个价位档只能持有 1 份 —— 买入后该档标记为"已持有"，卖出后才可再买
      · 一天最多触发 1 次买入 + 1 次卖出（用 high/low 判断是否够到）
      · 卖出只能卖掉"已买入的档位"，不会裸卖空
      · 计佣金 + 印花税 + 滑点

    收益口径（网格专用）：
      已实现 = Σ(卖出价 − 买入成本) × 股数 − 费用
      浮动   = (现价 − 持仓成本) × 持仓
      总收益 = 已实现 + 浮动
      收益率 = 总收益 / 最大资金占用
    """
    fee = config.DEFAULT_FEE if fee is None else fee
    stamp = config.DEFAULT_STAMP if stamp is None else stamp
    slip = config.DEFAULT_SLIP if slip is None else slip
    min_fee = config.MIN_FEE if min_fee is None else min_fee

    d = df.copy().reset_index(drop=True)
    for c in ("open", "high", "low", "close"):
        d[c] = d[c].astype(float)

    grids = build_grids(base, step_pct, count, mode=mode, atr=atr)
    buy_levels = sorted([g["price"] for g in grids if g["side"] == "buy"], reverse=True)
    sell_levels = sorted([g["price"] for g in grids if g["side"] == "sell"])

    held_lots = []            # [(买入价, 股数)]  ← 已买入未卖出的批次（网格卖最便宜的）
    realized = 0.0            # 已实现收益
    cash_out = 0.0            # 累计投入现金（用于算最大资金占用）
    trades = []
    init_cost = init_position * base
    init_avg_cost = base
    pos = int(init_position)
    total_cost_basis = init_cost    # 当前持仓的总成本

    def do_buy(price, date):
        nonlocal pos, cash_out, total_cost_basis
        px = price * (1 + slip)
        amt = px * shares_per_grid
        comm = max(amt * fee, min_fee)
        cash_out += amt + comm
        pos += shares_per_grid
        total_cost_basis += amt + comm
        held_lots.append((price, shares_per_grid, amt + comm))
        trades.append({"date": date, "side": "buy", "price": round(px, 2),
                       "shares": shares_per_grid, "fee": round(comm, 1),
                       "level": round(price, 2), "pnl": None})

    def do_sell(price, date):
        """卖出：卖掉**成本最低**的那一批（网格的正常做法）"""
        nonlocal pos, realized, total_cost_basis
        if not held_lots:
            return False
        # 找成本最低的一批
        held_lots.sort(key=lambda x: x[0])
        buy_px, n, cost_basis = held_lots[0]
        if pos < n:
            return False

        px = price * (1 - slip)
        amt = px * n
        comm = max(amt * fee, min_fee)
        tax = amt * stamp
        pnl = amt - comm - tax - cost_basis
        realized += pnl
        pos -= n
        total_cost_basis -= cost_basis
        held_lots.pop(0)
        trades.append({"date": date, "side": "sell", "price": round(px, 2),
                       "shares": n, "fee": round(comm + tax, 1),
                       "level": round(buy_px, 2), "pnl": round(pnl, 1)})
        return True

    for _, row in d.iterrows():
        date, hi, lo = row["date"], float(row["high"]), float(row["low"])

        # ── 买入：从高到低找第一个"够得到、且该价位还没买过"的档 ──
        held_prices = {x[0] for x in held_lots}
        for lv in buy_levels:
            if lo <= lv and lv not in held_prices:
                do_buy(lv, date)
                break

        # ── 卖出：从低到高找第一个"够得到、且有持仓可卖"的档 ──
        if held_lots:
            for lv in sell_levels:
                if hi >= lv:
                    if do_sell(lv, date):
                        break

    # ── 结算 ──
    last_close = float(d["close"].iloc[-1])
    pos_value = pos * last_close
    float_pnl = pos_value - total_cost_basis if pos > 0 else 0.0
    total_pnl = realized + float_pnl
    max_capital = max(cash_out, init_cost, 1.0)
    pnl_pct = total_pnl / max_capital * 100

    buys = [t for t in trades if t["side"] == "buy"]
    sells = [t for t in trades if t["side"] == "sell"]

    # ── 回撤：按"已实现 + 浮动"权益曲线，基准从最大资金占用起 ──
    equity, peak, mdd = [], max_capital, 0.0
    ti, cur_realized, cur_shares, cur_cost = 0, 0.0, 0, 0.0
    for _, row in d.iterrows():
        while ti < len(trades) and trades[ti]["date"] == row["date"]:
            t = trades[ti]
            if t["side"] == "buy":
                cur_shares += t["shares"]
                cur_cost += t["price"] * t["shares"] + t["fee"]
            else:
                cur_realized += (t.get("pnl") or 0)
                cur_shares -= t["shares"]
                # 成本按均价扣减
                if cur_shares >= 0:
                    cur_cost = cur_cost * (cur_shares / max(cur_shares + t["shares"], 1))
            ti += 1
        eq = max_capital + cur_realized + (cur_shares * float(row["close"]) - cur_cost if cur_shares > 0 else 0)
        peak = max(peak, eq)
        if peak > 0:
            mdd = min(mdd, (eq - peak) / peak)
        equity.append(eq)

    in_range = ((d["close"] >= min(buy_levels + sell_levels)) &
                (d["close"] <= max(buy_levels + sell_levels))).mean() * 100

    return {
        "ok": True,
        "grids": grids,
        "base": round(base, 2),
        "mode": mode,
        "step_pct": step_pct if mode == "pct" else round(atr / base * 100, 2),
        "count": count,
        "shares_per_grid": shares_per_grid,
        "buy_count": len(buys),
        "sell_count": len(sells),
        "trade_count": len(trades),
        "realized_pnl": round(realized, 0),
        "float_pnl": round(float_pnl, 0),
        "total_pnl": round(total_pnl, 0),
        "total_pnl_pct": round(pnl_pct, 2),
        "final_position": pos,
        "final_position_value": round(pos_value, 0),
        "max_capital_used": round(max_capital, 0),
        "max_drawdown_pct": round(mdd * 100, 2),
        "in_range_pct": round(in_range, 1),
        "start": str(d["date"].iloc[0]), "end": str(d["date"].iloc[-1]),
        "days": len(d),
        "trades": trades[-40:],
        "avg_buy": round(float(np.mean([t["price"] for t in buys])), 2) if buys else None,
        "avg_sell": round(float(np.mean([t["price"] for t in sells])), 2) if sells else None,
        "win_sells": sum(1 for t in sells if (t.get("pnl") or 0) > 0),
        "verdict": _verdict(len(trades), pnl_pct, in_range, d),
    }


def _verdict(trade_count: int, pnl_pct: float, in_range: float, d: pd.DataFrame) -> str:
    chg = (float(d["close"].iloc[-1]) / float(d["close"].iloc[0]) - 1) * 100
    amp = float(((d["high"] - d["low"]) / d["close"].shift(1)).mean() * 100)

    parts = []
    if trade_count < 5:
        parts.append("触发次数太少，网格间距设得太宽或区间不合适")
    if in_range < 40:
        parts.append(f"只有 {in_range:.0f}% 的日子在网格区间内，说明价格跑出去了，网格失效")
    if abs(chg) > 30:
        parts.append(f"区间内单边涨跌 {chg:+.0f}%，网格最怕单边 —— 要么一路接飞刀，要么一路卖飞")
    if amp < 2:
        parts.append(f"日均振幅仅 {amp:.1f}%，波动太小，网格赚的钱盖不住手续费")
    if not parts:
        if pnl_pct > 0:
            parts.append(f"区间内 {trade_count} 次成交、收益 {pnl_pct:+.1f}%，"
                         f"日均振幅 {amp:.1f}%、{in_range:.0f}% 时间在区间内 —— 这只票适合跑网格")
        else:
            parts.append(f"{trade_count} 次成交但收益 {pnl_pct:+.1f}%，手续费或滑点吃掉了利润")
    return "；".join(parts)


def suggest(df: pd.DataFrame, capital: float = 100000, grids: int = 10) -> dict:
    """根据近期波动自动推荐网格参数"""
    d = df.tail(120).reset_index(drop=True)
    last = float(d["close"].iloc[-1])
    amp = float(((d["high"] - d["low"]) / d["close"].shift(1)).mean() * 100)
    atr = float((d["high"] - d["low"]).rolling(14).mean().iloc[-1])

    # 间距建议：日均振幅的 60%，夹在 1.5%~6% 之间
    step = max(1.5, min(6.0, amp * 0.6))
    # 每格资金：总资金 / 格数，留一半做底仓
    per_grid_cash = capital * 0.5 / grids
    shares = max(100, int(per_grid_cash / last // 100 * 100))

    return {
        "base": round(last, 2),
        "step_pct": round(step, 2),
        "count": grids,
        "shares_per_grid": shares,
        "atr": round(atr, 2),
        "amp_pct": round(amp, 2),
        "reason": (f"近 120 日日均振幅 {amp:.2f}%，建议间距取 {step:.2f}%"
                   f"（振幅的 60%）；ATR {atr:.2f} 可作为动态网格的间距基准"),
    }
