# -*- coding: utf-8 -*-
"""
monitor.py —— 每日盯盘清单 + 决策复盘
================================================================
② 盯盘清单：回答「今天我该注意什么」
    把持仓里所有"今天有异常"的点抽出来，按严重程度排好，
    而不是让你一只只点开看。

③ 决策复盘：回答「我这个工具/我自己的判断准不准」
    平仓记录统计（胜率、盈亏比、总盈亏）
    + 评级快照对比（昨天偏空、今天变看空这种变化）
"""

import json
from pathlib import Path
from datetime import date, datetime

SNAP_FILE = Path(__file__).parent / "rating_snapshots.json"


# ══════════════════════════════════════════════════════════════
#  ② 每日盯盘
# ══════════════════════════════════════════════════════════════
def daily_check(items: list, account: dict) -> dict:
    """把持仓里的异常抽成清单，按严重度排序。

    返回 {
      critical: [...],   # 必须处理
      warning:  [...],   # 该留意
      info:     [...],   # 一般信息
      summary:  "一句话"
    }
    """
    critical, warning, info = [], [], []

    for it in items:
        if not it.get("ok"):
            warning.append({
                "code": it["code"], "name": it.get("name"),
                "type": "数据缺失",
                "text": it.get("error", "取不到行情"),
                "action": "检查代码是否正确，或稍后刷新",
            })
            continue

        code, name = it["code"], it["name"]
        pnl_pct = it.get("pnl_pct")

        # ① 跌破止损 —— 最严重
        if it.get("broke_stop"):
            critical.append({
                "code": code, "name": name, "type": "跌破止损",
                "text": f"现价 {it['price']} 已跌破止损位 {it['stop']}"
                        f"（浮亏 {pnl_pct:+.1f}%，{it.get('pnl', 0):+,.0f} 元）",
                "action": "按纪律止损，别扛",
            })
            continue   # 已是最严重，不再叠加其他提醒

        # ② 浮亏超 20%
        if pnl_pct is not None and pnl_pct < -20:
            critical.append({
                "code": code, "name": name, "type": "深度亏损",
                "text": f"浮亏 {pnl_pct:.1f}%（{it.get('pnl', 0):+,.0f} 元），"
                        f"已超出单笔 2% 风控的十倍",
                "action": "控制剩余风险，不要等回本",
            })

        # ③ 接近止损（3% 内）
        sd = it.get("stop_distance_pct")
        if sd is not None and -5 < sd < 0:
            critical.append({
                "code": code, "name": name, "type": "接近止损",
                "text": f"距止损位 {it['stop']} 只剩 {abs(sd):.1f}%（{it.get('stop_loss_amount', 0):+,.0f} 元）",
                "action": "提前想好止损还是减仓，别到价了才犹豫",
            })

        # ④ 单日大跌
        pct = it.get("pct")
        if pct is not None and pct <= -5:
            warning.append({
                "code": code, "name": name, "type": "单日大跌",
                "text": f"今日 {pct:+.2f}%，日内市值缩水 {it.get('day_pnl', 0):+,.0f} 元",
                "action": "看是错杀还是破位，别急着补",
            })

        # ⑤ 接近目标位
        td = it.get("target_distance_pct")
        if td is not None and -3 < td < 0 and (pnl_pct or 0) > 0:
            warning.append({
                "code": code, "name": name, "type": "接近目标",
                "text": f"距目标 {it.get('target')} 只剩 {abs(td):.1f}%，浮盈 {pnl_pct:+.1f}%",
                "action": "考虑止盈一部分",
            })

        # ⑥ 评级偏空
        if it.get("level") == "avoid":
            warning.append({
                "code": code, "name": name, "type": "评级偏空",
                "text": f"{it.get('rating')}（{it.get('score', 0):+.1f}），"
                        f"{it.get('headline', '')[:48]}",
                "action": "反弹到压力位减仓",
            })

        # ⑦ 技术信号
        for s in (it.get("signals") or []):
            if "超买" in s:
                warning.append({
                    "code": code, "name": name, "type": "超买",
                    "text": s, "action": "别加仓，有浮盈可减",
                })
            elif "跌破 MA" in s or "跌破 20 日线" in s:
                info.append({
                    "code": code, "name": name, "type": "均线走弱",
                    "text": s, "action": "观察是否持续",
                })

    # 账户层面
    acc = account or {}
    pnl_pct = acc.get("total_pnl_pct")
    if pnl_pct is not None and pnl_pct < -10:
        critical.insert(0, {
            "code": "ACCOUNT", "name": "账户", "type": "账户回撤",
            "text": f"总盈亏 {pnl_pct:+.2f}%（{acc.get('total_pnl', 0):+,.0f} 元），回撤超过 10%",
            "action": "整体降仓位，不是只盯单只票",
        })
    pos_pct = acc.get("position_pct")
    if pos_pct is not None and pos_pct > 90:
        warning.insert(0, {
            "code": "ACCOUNT", "name": "账户", "type": "满仓",
            "text": f"仓位 {pos_pct:.0f}%，几乎没有现金应对回撤",
            "action": "考虑留 20% 现金",
        })

    total = len(critical) + len(warning) + len(info)
    if not total:
        summary = "✅ 今天没有需要特别处理的事"
    elif critical:
        summary = f"🔴 {len(critical)} 件必须处理，{len(warning)} 件留意"
    elif warning:
        summary = f"🟡 {len(warning)} 件需要留意"
    else:
        summary = f"🔵 {len(info)} 条一般信息"

    return {
        "date": date.today().isoformat(),
        "summary": summary,
        "critical": critical,
        "warning": warning,
        "info": info,
        "total": total,
    }


# ══════════════════════════════════════════════════════════════
#  评级快照（记录 + 变化检测）
# ══════════════════════════════════════════════════════════════
def _load_snaps() -> dict:
    if not SNAP_FILE.exists():
        return {}
    try:
        return json.loads(SNAP_FILE.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}


def _save_snaps(d: dict) -> bool:
    try:
        SNAP_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
        return True
    except Exception:
        return False


def snapshot_ratings(items: list) -> list:
    """记录今天的评级，并返回「相比上次的变化」。同一天重复调用不重复记录。"""
    today = date.today().isoformat()
    snaps = _load_snaps()
    changes = []

    for it in items:
        if not it.get("ok") or not it.get("level"):
            continue
        code = it["code"]
        prev = snaps.get(code)
        cur = {"date": today, "level": it["level"], "rating": it.get("rating"),
               "score": it.get("score"), "price": it.get("price")}

        if prev and prev.get("date") != today and prev.get("level") != cur["level"]:
            order = {"buy": 4, "watch": 3, "hold": 2, "avoid": 1}
            delta = order.get(cur["level"], 0) - order.get(prev["level"], 0)
            changes.append({
                "code": code, "name": it["name"],
                "from": prev.get("rating"), "to": cur["rating"],
                "from_date": prev.get("date"), "to_date": today,
                "direction": "转好" if delta > 0 else "转差",
                "from_score": prev.get("score"), "to_score": cur.get("score"),
                "price_then": prev.get("price"), "price_now": cur.get("price"),
            })

        snaps[code] = cur

    _save_snaps(snaps)
    return changes


def rating_history(code: str = None, limit: int = 60) -> list:
    """查评级快照（目前每人每天一条，只保留最后一次）"""
    snaps = _load_snaps()
    if code:
        s = snaps.get(str(code).zfill(6))
        return [{"code": code, **s}] if s else []
    rows = [{"code": k, **v} for k, v in snaps.items()]
    rows.sort(key=lambda x: x.get("date") or "", reverse=True)
    return rows[:limit]


# ══════════════════════════════════════════════════════════════
#  ③ 决策复盘：平仓统计
# ══════════════════════════════════════════════════════════════
def review_closed(closed: list) -> dict:
    """对已平仓记录做统计：胜率、盈亏比、平均持有收益、最大赢/亏"""
    if not closed:
        return {"count": 0, "note": "还没有平仓记录 —— 卖出一次后这里就会有数据"}

    wins = [x for x in closed if float(x.get("pnl") or 0) > 0]
    losses = [x for x in closed if float(x.get("pnl") or 0) <= 0]
    total_pnl = sum(float(x.get("pnl") or 0) for x in closed)
    win_sum = sum(float(x.get("pnl") or 0) for x in wins)
    loss_sum = abs(sum(float(x.get("pnl") or 0) for x in losses))

    avg_win = win_sum / len(wins) if wins else 0
    avg_loss = loss_sum / len(losses) if losses else 0
    profit_factor = (win_sum / loss_sum) if loss_sum > 0 else (999 if win_sum > 0 else 0)

    pnls = sorted(closed, key=lambda x: float(x.get("pnl") or 0))
    best = pnls[-1] if pnls else None
    worst = pnls[0] if pnls else None

    # 按股票汇总
    by_code = {}
    for x in closed:
        c = x["code"]
        d = by_code.setdefault(c, {"code": c, "name": x.get("name"), "count": 0,
                                   "pnl": 0.0, "wins": 0})
        d["count"] += 1
        d["pnl"] += float(x.get("pnl") or 0)
        if float(x.get("pnl") or 0) > 0:
            d["wins"] += 1
    for d in by_code.values():
        d["pnl"] = round(d["pnl"], 0)
        d["win_rate"] = round(d["wins"] / d["count"] * 100, 1) if d["count"] else 0
    by_code_list = sorted(by_code.values(), key=lambda x: -x["pnl"])

    return {
        "count": len(closed),
        "win_count": len(wins),
        "loss_count": len(losses),
        "win_rate": round(len(wins) / len(closed) * 100, 1),
        "total_pnl": round(total_pnl, 0),
        "avg_win": round(avg_win, 0),
        "avg_loss": round(avg_loss, 0),
        "profit_factor": round(profit_factor, 2),
        "best": {"name": best.get("name"), "code": best.get("code"),
                 "pnl": round(float(best.get("pnl") or 0), 0)} if best else None,
        "worst": {"name": worst.get("name"), "code": worst.get("code"),
                  "pnl": round(float(worst.get("pnl") or 0), 0)} if worst else None,
        "by_code": by_code_list,
        "verdict": _review_verdict(len(wins), len(losses), profit_factor, total_pnl),
    }


def _review_verdict(wins: int, losses: int, pf: float, total: float) -> str:
    n = wins + losses
    if n == 0:
        return "还没有交易记录"
    wr = wins / n * 100

    if total > 0:
        if wr >= 55 and pf >= 1.2:
            return f"胜率 {wr:.0f}%、盈亏比 {pf:.1f} —— 正期望，这套做法可以继续"
        if wr < 50:
            return f"胜率 {wr:.0f}% 偏低，靠盈亏比 {pf:.1f} 撑住 —— 不能出现连续亏损"
        if pf < 1.2:
            return f"胜率 {wr:.0f}% 不错，但盈亏比只有 {pf:.1f} —— 赢的幅度和亏的差不多，赚得很薄"
        return f"胜率 {wr:.0f}%、盈亏比 {pf:.1f}，总账盈利"

    if pf >= 1.5:
        return f"盈亏比 {pf:.1f} 尚可，但胜率只有 {wr:.0f}% —— 亏损笔数太多把利润吃光了"
    return f"胜率 {wr:.0f}%、盈亏比 {pf:.1f}，总账亏损 —— 先查止损纪律有没有执行"
