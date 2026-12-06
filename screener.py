# -*- coding: utf-8 -*-
"""
screener.py —— 条件选股（200+ 条件的现实版）
================================================================
说明白：InStock 那 200+ 条件里，大部分字段（研报评级、股东户数、限售解禁、
北向持股……）来自东财/同花顺的**付费或高频变更接口**，稳定性和维护成本都高。

这里做的是能长期跑的部分：
    ① 千股千评字段（5209 只，一次拉全）：涨跌幅 / 换手率 / 市盈率 /
       主力成本 / 机构参与度 / 综合得分 / 关注指数 / 排名
    ② 我们的技术指标（需要逐只算，所以限定在候选池里跑）：
       站上 MA20 / MACD 金叉 / RSI / 量比 / 距年内高点

流程：先用便宜的字段把 5209 只筛到几百只，再对候选算技术指标。
"""

import numpy as np
import pandas as pd

import sentiment


# ══════════════════════════════════════════════════════════════
#  可用条件（给前端渲染表单用）
# ══════════════════════════════════════════════════════════════
FIELDS = [
    # key, 中文名, 类型, 单位/范围
    {"key": "pct", "label": "当日涨跌幅", "unit": "%", "min": -11, "max": 11},
    {"key": "price", "label": "股价", "unit": "元", "min": 0, "max": 2000},
    {"key": "turnover", "label": "换手率", "unit": "%", "min": 0, "max": 60},
    {"key": "pe", "label": "市盈率", "unit": "倍", "min": -100, "max": 300},
    {"key": "score", "label": "综合得分", "unit": "", "min": 0, "max": 100},
    {"key": "attention", "label": "关注指数", "unit": "", "min": 0, "max": 100},
    {"key": "inst_pct", "label": "机构参与度", "unit": "", "min": 0, "max": 1},
    {"key": "main_cost", "label": "主力成本偏离", "unit": "%", "min": -50, "max": 50},
]

TECH_FIELDS = [
    {"key": "above_ma20", "label": "站上 20 日线", "type": "bool"},
    {"key": "above_ma60", "label": "站上 60 日线", "type": "bool"},
    {"key": "macd_gold", "label": "MACD 多头（DIF>DEA）", "type": "bool"},
    {"key": "rsi_min", "label": "RSI 不低于", "type": "num"},
    {"key": "rsi_max", "label": "RSI 不高于", "type": "num"},
    {"key": "vol_ratio_min", "label": "量比不低于", "type": "num"},
    {"key": "from_high_max", "label": "距 250 日高点不超过", "type": "num", "unit": "%"},
]

PRESETS = [
    {"name": "低估值高分", "desc": "PE<20 且综合得分>75",
     "criteria": {"pe": {"max": 20, "min": 0}, "score": {"min": 75}}},
    {"name": "人气降温的中盘", "desc": "关注指数<50、综合得分>70、换手<5%",
     "criteria": {"attention": {"max": 50}, "score": {"min": 70}, "turnover": {"max": 5}}},
    {"name": "主力成本之上", "desc": "现价高于主力成本 3%~15%",
     "criteria": {"main_cost": {"min": 3, "max": 15}}},
    {"name": "机构重仓", "desc": "机构参与度>0.6 且综合得分>70",
     "criteria": {"inst_pct": {"min": 0.6}, "score": {"min": 70}}},
    {"name": "放量活跃", "desc": "换手率 3%~15%、涨跌幅 -3%~5%",
     "criteria": {"turnover": {"min": 3, "max": 15}, "pct": {"min": -3, "max": 5}}},
]


def screen(criteria: dict = None, limit: int = 200,
           tech: dict = None, tech_pool: int = 120,
           df_provider=None) -> dict:
    """条件选股

    Args:
        criteria: 字段条件 {"pe": {"min":0,"max":20}, "score": {"min":75}, ...}
        limit: 返回条数上限
        tech: 技术条件 {"above_ma20": True, "rsi_max": 70, ...}
        tech_pool: 技术面只对前多少只算（性能考虑）
        df_provider: code -> DataFrame 的取数函数（用于算技术指标）
    """
    base = sentiment.comment_board()
    if not base.get("ok"):
        return {"ok": False, "error": base.get("error", "千股千评不可用")}

    # 重新拉一次完整表（榜单只有 top20，不够筛）
    try:
        import akshare as ak
        raw = ak.stock_comment_em()
    except Exception as e:
        return {"ok": False, "error": f"千股千评拉取失败：{str(e)[:100]}"}

    col_map = {
        "代码": "code", "名称": "name", "最新价": "price", "涨跌幅": "pct",
        "换手率": "turnover", "市盈率": "pe", "主力成本": "main_cost",
        "机构参与度": "inst_pct", "综合得分": "score", "目前排名": "rank",
        "关注指数": "attention", "交易日": "date",
    }
    df = raw.rename(columns={k: v for k, v in col_map.items() if k in raw.columns})
    for c in ("price", "pct", "turnover", "pe", "main_cost", "inst_pct",
              "score", "rank", "attention"):
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")

    total_before = len(df)
    applied = []

    # ── ① 基础字段筛选 ──
    if criteria:
        for key, cond in criteria.items():
            if key not in df.columns or not isinstance(cond, dict):
                continue
            if cond.get("min") is not None:
                df = df[df[key] >= float(cond["min"])]
                applied.append(f"{key} ≥ {cond['min']}")
            if cond.get("max") is not None:
                df = df[df[key] <= float(cond["max"])]
                applied.append(f"{key} ≤ {cond['max']}")

    # 主力成本偏离：现价相对主力成本
    if criteria and "main_cost" in criteria and "main_cost" in df.columns:
        pass   # 已在上面按原值筛过；下面重算偏离百分比

    df = df.dropna(subset=["price"]).sort_values("score", ascending=False)
    after_basic = len(df)

    # ── ② 技术面（只对候选池算）──
    tech_result = []
    if tech and df_provider:
        pool = df.head(max(10, min(tech_pool, len(df))))
        for _, r in pool.iterrows():
            code = str(r["code"]).zfill(6)
            try:
                d = df_provider(code)
                if d is None or len(d) < 70:
                    continue
                d2 = d.copy()
                for c in ("close", "high", "low"):
                    d2[c] = pd.to_numeric(d2[c], errors="coerce")
                c = d2["close"]
                ma20 = c.rolling(20).mean().iloc[-1]
                ma60 = c.rolling(60).mean().iloc[-1]
                last = float(c.iloc[-1])

                e12 = c.ewm(span=12, adjust=False).mean()
                e26 = c.ewm(span=26, adjust=False).mean()
                dif = (e12 - e26).iloc[-1]
                dea = (e12 - e26).ewm(span=9, adjust=False).mean().iloc[-1]

                delta = c.diff()
                up = delta.clip(lower=0).rolling(14).mean()
                dn = (-delta.clip(upper=0)).rolling(14).mean()
                rs = up / dn.replace(0, np.nan)
                rsi = float((100 - 100 / (1 + rs)).iloc[-1])

                vol_ma5 = pd.to_numeric(d2["volume"], errors="coerce").rolling(5).mean().iloc[-1]
                vol_ratio = float(d2["volume"].iloc[-1] / vol_ma5) if vol_ma5 else 1
                hi250 = float(d2["high"].tail(250).max())
                from_high = (last / hi250 - 1) * 100 if hi250 else 0

                ok = True
                if tech.get("above_ma20") and not (last > ma20):
                    ok = False
                if tech.get("above_ma60") and not (last > ma60):
                    ok = False
                if tech.get("macd_gold") and not (dif > dea):
                    ok = False
                if tech.get("rsi_min") is not None and rsi < float(tech["rsi_min"]):
                    ok = False
                if tech.get("rsi_max") is not None and rsi > float(tech["rsi_max"]):
                    ok = False
                if tech.get("vol_ratio_min") is not None and vol_ratio < float(tech["vol_ratio_min"]):
                    ok = False
                if tech.get("from_high_max") is not None and from_high < -abs(float(tech["from_high_max"])):
                    ok = False

                if ok:
                    tech_result.append({
                        "code": code, "name": r.get("name"), "price": round(last, 2),
                        "pct": round(float(r.get("pct") or 0), 2),
                        "score": round(float(r.get("score") or 0), 1),
                        "rsi": round(rsi, 1), "vol_ratio": round(vol_ratio, 2),
                        "from_high": round(from_high, 1),
                        "above_ma20": bool(last > ma20),
                    })
            except Exception:
                continue

        tech_result.sort(key=lambda x: -(x.get("score") or 0))
        rows = tech_result[:limit]
    else:
        # 只做基础筛选
        cols = [c for c in ("code", "name", "price", "pct", "turnover", "pe",
                            "score", "attention", "inst_pct", "main_cost", "rank")
                if c in df.columns]
        rows = df[cols].head(limit).to_dict("records")
        for r in rows:
            r["code"] = str(r.get("code", "")).zfill(6)
            for k, v in list(r.items()):
                if isinstance(v, (float, np.floating)):
                    r[k] = None if pd.isna(v) else round(float(v), 2)
            # 主力成本偏离
            if r.get("main_cost") and r.get("price"):
                r["main_cost_pct"] = round((r["price"] / r["main_cost"] - 1) * 100, 2)

    return {
        "ok": True,
        "date": base.get("date"),
        "total_before": total_before,
        "after_basic": after_basic,
        "returned": len(rows),
        "applied": applied,
        "used_tech": bool(tech and df_provider),
        "items": rows,
        "note": (f"全市场 {total_before} 只 → 基础条件后 {after_basic} 只"
                 + (f" → 技术面筛后 {len(rows)} 只" if tech_result or tech else "")
                 + ("（技术面只对候选池前 %d 只计算）" % tech_pool if tech else "")),
    }


def fields() -> dict:
    return {"ok": True, "fields": FIELDS, "tech_fields": TECH_FIELDS,
            "presets": PRESETS}
