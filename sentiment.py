# -*- coding: utf-8 -*-
"""
sentiment.py —— 人气指标（散户情绪）
================================================================
逻辑：人气是**反向指标**。
    股吧排名冲到前 100、关注数暴增、新晋粉丝占比骤升 —— 往往是短期见顶信号；
    没人讨论、排名掉到 3000 名开外 —— 反而可能是底部区域。

三个数据源：
    ① 雪球关注榜      ak.stock_hot_follow_xq      全市场 5660 只的关注数
    ② 东财个股人气    ak.stock_hot_rank_detail_em 单只票 366 天的排名 + 粉丝结构
    ③ 千股千评        ak.stock_comment_em         5209 只用综合得分/关注指数/机构参与度

⚠️ 这些接口偏慢（千股千评约 30-40 秒），全部带本地缓存。
"""

import time
import threading

import numpy as np
import pandas as pd

# ── 缓存 ──
_CACHE = {}
_LOCK = threading.Lock()


def _cache_get(key, ttl):
    with _LOCK:
        hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    return None


def _cache_set(key, val):
    with _LOCK:
        _CACHE[key] = (time.time(), val)
    return val


# ══════════════════════════════════════════════════════════════
#  ① 雪球关注榜
# ══════════════════════════════════════════════════════════════
def follow_board(top: int = 50, ttl: int = 3600) -> dict:
    """雪球关注人数排行"""
    hit = _cache_get("follow_board", ttl)
    if hit is not None:
        return {**hit, "cached": True}

    try:
        import akshare as ak
        df = ak.stock_hot_follow_xq(symbol="最热门")
    except Exception as e:
        return {"ok": False, "error": f"雪球关注榜获取失败：{str(e)[:100]}"}

    if df is None or len(df) == 0:
        return {"ok": False, "error": "雪球返回空数据"}

    df = df.rename(columns={"股票代码": "code", "股票简称": "name",
                            "关注": "followers", "最新价": "price"})
    df["code"] = df["code"].astype(str).str.replace(r"^(SH|SZ|BJ)", "", regex=True)
    df["followers"] = pd.to_numeric(df["followers"], errors="coerce")
    df = df.dropna(subset=["followers"]).sort_values("followers", ascending=False)

    rows = df.head(max(10, min(top, 300))).to_dict("records")
    for i, r in enumerate(rows):
        r["rank"] = i + 1
        r["followers"] = int(r["followers"])

    out = {
        "ok": True,
        "total": len(df),
        "items": rows,
        "note": f"共 {len(df)} 只在榜；关注数来自雪球，越多说明散户关注度越高（反向指标）",
    }
    return _cache_set("follow_board", out)


# ══════════════════════════════════════════════════════════════
#  ② 个股人气历史
# ══════════════════════════════════════════════════════════════
def stock_sentiment(code: str, ttl: int = 1800) -> dict:
    """单只票的人气排名历史 + 粉丝结构"""
    code = str(code).zfill(6)
    hit = _cache_get(f"rank_{code}", ttl)
    if hit is not None:
        return {**hit, "cached": True}

    mk = "SH" if code.startswith(("6", "5", "9")) else ("BJ" if code.startswith(("8", "4")) else "SZ")
    sym = f"{mk}{code}"

    try:
        import akshare as ak
        df = ak.stock_hot_rank_detail_em(symbol=sym)
    except Exception as e:
        return {"ok": False, "error": f"人气数据获取失败：{str(e)[:100]}"}

    if df is None or len(df) == 0:
        return {"ok": False, "error": "人气数据为空"}

    df = df.rename(columns={"时间": "date", "排名": "rank",
                            "新晋粉丝": "new_fans", "铁杆粉丝": "loyal_fans"})
    df["date"] = df["date"].astype(str).str.slice(0, 10)
    for c in ("rank", "new_fans", "loyal_fans"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.dropna(subset=["rank"]).sort_values("date").reset_index(drop=True)
    if len(df) == 0:
        return {"ok": False, "error": "人气数据无有效记录"}

    last = df.iloc[-1]
    rank_now = int(last["rank"])

    # 变化
    def chg(days):
        if len(df) <= days:
            return None
        return int(df["rank"].iloc[-1 - days])

    r5, r20 = chg(5), chg(20)
    total = int(df["rank"].max())

    # 分位（排名越小越热）
    better = float((df["rank"] < rank_now).mean() * 100)

    new_fans = float(last["new_fans"]) if pd.notna(last["new_fans"]) else None
    loyal = float(last["loyal_fans"]) if pd.notna(last["loyal_fans"]) else None

    # 判断
    if rank_now <= 100:
        heat = "极热"
        advice = f"人气排名 {rank_now}（前 100），散户扎堆 —— 这种位置通常是情绪高点，别追"
    elif rank_now <= 500:
        heat = "很热"
        advice = f"人气排名 {rank_now}，关注度明显偏高，警惕短期冲高回落"
    elif rank_now <= 2000:
        heat = "中等"
        advice = f"人气排名 {rank_now}，关注度正常"
    elif rank_now <= 3500:
        heat = "偏冷"
        advice = f"人气排名 {rank_now}，关注度偏低，没人讨论时反而安全"
    else:
        heat = "极冷"
        advice = f"人气排名 {rank_now}，几乎无人问津 —— 冷门股，风险与机会都大"

    # 粉丝结构变化
    fan_note = ""
    if new_fans is not None and new_fans > 0.6:
        fan_note = f"新晋粉丝占 {new_fans*100:.0f}%，散户在涌入 —— 短期见顶的典型特征"
    elif loyal is not None and loyal > 0.7:
        fan_note = f"铁杆粉丝占 {loyal*100:.0f}%，筹码相对稳定"

    out = {
        "ok": True,
        "code": code,
        "rank_now": rank_now,
        "rank_5d": r5,
        "rank_20d": r20,
        "change_5d": (rank_now - r5) if r5 else None,
        "change_20d": (rank_now - r20) if r20 else None,
        "better_than_pct": round(better, 1),
        "new_fans": round(new_fans * 100, 1) if new_fans is not None else None,
        "loyal_fans": round(loyal * 100, 1) if loyal is not None else None,
        "heat": heat,
        "advice": advice,
        "fan_note": fan_note,
        "days": len(df),
        "history": [{"date": r["date"], "rank": int(r["rank"])}
                    for _, r in df.tail(60).iterrows()],
        "note": "排名越小 = 人气越高。人气是反向指标：极热警惕见顶，极冷可能是底部",
    }
    return _cache_set(f"rank_{code}", out)


# ══════════════════════════════════════════════════════════════
#  ③ 千股千评（全市场综合数据）
# ══════════════════════════════════════════════════════════════
def comment_board(ttl: int = 1800) -> dict:
    """千股千评：全市场综合得分 / 关注指数 / 机构参与度"""
    hit = _cache_get("comment_board", ttl)
    if hit is not None:
        return {**hit, "cached": True}

    try:
        import akshare as ak
        df = ak.stock_comment_em()
    except Exception as e:
        return {"ok": False, "error": f"千股千评获取失败：{str(e)[:100]}"}

    if df is None or len(df) == 0:
        return {"ok": False, "error": "千股千评为空"}

    col_map = {
        "代码": "code", "名称": "name", "最新价": "price", "涨跌幅": "pct",
        "换手率": "turnover", "市盈率": "pe", "主力成本": "main_cost",
        "机构参与度": "inst_pct", "综合得分": "score", "目前排名": "rank",
        "关注指数": "attention", "交易日": "date",
    }
    df = df.rename(columns={k: v for k, v in col_map.items() if k in df.columns})
    for c in ("price", "pct", "turnover", "pe", "main_cost", "inst_pct",
              "score", "rank", "attention"):
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")

    date = str(df["date"].iloc[0])[:10] if "date" in df.columns else ""

    out = {
        "ok": True,
        "date": date,
        "total": len(df),
        "note": f"共 {len(df)} 只；综合得分越高越好，关注指数反映散户热度（反向指标）",
        # 分档统计
        "score_dist": _dist(df, "score", [90, 80, 70, 60, 50]),
        "attention_dist": _dist(df, "attention", [90, 80, 70, 60, 50]),
        # 榜单
        "top_score": _top(df, "score", 20, True),
        "low_score": _top(df, "score", 20, False),
        "top_attention": _top(df, "attention", 20, True),
        "low_attention": _top(df, "attention", 20, False),
        "high_inst": _top(df, "inst_pct", 20, True),
    }
    return _cache_set("comment_board", out)


def _dist(df, col, bins):
    if col not in df.columns:
        return []
    out = []
    prev = 101
    for b in bins:
        n = int(((df[col] < prev) & (df[col] >= b)).sum())
        out.append({"label": f"{b}~{prev-1 if prev <= 100 else '100'}", "count": n})
        prev = b
    n = int((df[col] < bins[-1]).sum())
    out.append({"label": f"<{bins[-1]}", "count": n})
    return out


def _top(df, col, n, desc=True):
    if col not in df.columns:
        return []
    d = df.dropna(subset=[col]).sort_values(col, ascending=not desc).head(n)
    cols = [c for c in ("code", "name", "price", "pct", "score", "attention",
                        "inst_pct", "main_cost", "turnover", "pe") if c in d.columns]
    rows = d[cols].to_dict("records")
    for r in rows:
        for k, v in list(r.items()):
            if isinstance(v, (float, np.floating)):
                r[k] = round(float(v), 2) if not pd.isna(v) else None
    return rows


def stock_in_comment(code: str) -> dict:
    """从千股千评里取单只票的记录"""
    b = comment_board()
    if not b.get("ok"):
        return b
    code = str(code).zfill(6)
    for key in ("top_score", "low_score", "top_attention", "low_attention", "high_inst"):
        for r in b.get(key, []):
            if str(r.get("code")).zfill(6) == code:
                return {"ok": True, "data": r, "date": b.get("date")}
    return {"ok": False, "error": f"{code} 不在千股千评榜单里（不影响其他功能）"}
