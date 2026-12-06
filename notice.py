# -*- coding: utf-8 -*-
"""
notice.py —— 个股公告
================================================================
数据源：东财 stock_individual_notice_report（002943 实测 1190 条）

自动判断利好/利空：靠公告标题 + 类型关键词
    利好  回购、增持、中标、订单、预增、解除质押、获得批准
    利空  减持、解禁、质押、终止、亏损、诉讼、处罚、问询、退市
    中性  其余
"""

import time
import threading

_LOCK = threading.Lock()
_CACHE = {}

# 利好关键词（按优先级）
GOOD_WORDS = [
    "回购", "增持", "中标", "订单", "预增", "扭亏", "盈利", "签约",
    "获批", "批准", "解除质押", "分红", "派息", "送股", "转增",
    "战略合作", "重大合同", "业绩增长", "上调",
]
# 利空关键词
BAD_WORDS = [
    "减持", "解禁", "质押", "终止", "亏损", "预减", "下滑", "诉讼",
    "处罚", "问询", "退市", "警示", "违规", "立案", "调查", "冻结",
    "延期", "失败", "下调", "商誉减值", "计提", "担保", "关联交易",
    "诉讼", "仲裁", "强制执行", "失信",
]

# 公告类型 → 标签（用于筛选）
TYPE_MAP = {
    "回购": ["回购"],
    "增持减持": ["增持", "减持", "持股变动"],
    "业绩": ["业绩", "预增", "预减", "快报", "年报", "季报", "中报"],
    "股权": ["质押", "解禁", "股权", "激励", "员工持股"],
    "重组": ["重组", "收购", "出售", "合并", "分立", "增发", "发行"],
    "风险": ["诉讼", "处罚", "问询", "警示", "违规", "立案", "调查", "退市"],
    "分红": ["分红", "派息", "送股", "转增"],
}


def _judge(title: str, ntype: str) -> dict:
    """判断利好/利空"""
    text = (title or "") + " " + (ntype or "")

    good = [w for w in GOOD_WORDS if w in text]
    bad = [w for w in BAD_WORDS if w in text]

    # 回购里带"终止"的算利空
    if "终止" in text and "回购" in text:
        return {"sentiment": "bad", "label": "利空", "color": "#4ade80",
                "reason": "回购终止"}
    # 回购专项贷款 / 回购方案 = 强利好
    if "回购" in text and not bad:
        return {"sentiment": "good", "label": "利好", "color": "#f87171",
                "reason": "回购（" + "、".join(good[:2]) + "）"}
    if len(good) > len(bad):
        return {"sentiment": "good", "label": "利好", "color": "#4ade80",
                "reason": "、".join(good[:3])}
    if len(bad) > len(good):
        return {"sentiment": "bad", "label": "利空", "color": "#f87171",
                "reason": "、".join(bad[:3])}
    return {"sentiment": "neutral", "label": "中性", "color": "#8b98ac", "reason": ""}


def _match_type(ntype: str, title: str) -> list:
    """返回这条公告属于哪些筛选分类"""
    text = (ntype or "") + " " + (title or "")
    hits = []
    for cat, kws in TYPE_MAP.items():
        if any(k in text for k in kws):
            hits.append(cat)
    return hits


def fetch(code: str, limit: int = 200, ttl: int = 600) -> dict:
    """拉个股公告"""
    key = f"nt_{code}_{limit}"
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and time.time() - hit[0] < ttl:
            d = dict(hit[1])
            d["cached"] = True
            return d

    import akshare as ak
    try:
        df = ak.stock_individual_notice_report(symbol=code, indicator="全部")
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:150]}"}

    if df is None or len(df) == 0:
        return {"ok": True, "count": 0, "items": [], "note": "这只票没有公告记录"}

    rows = []
    for _, r in df.iterrows():
        title = str(r.get("公告标题") or "")
        ntype = str(r.get("公告类型") or "")
        j = _judge(title, ntype)
        rows.append({
            "date": str(r.get("公告日期") or "")[:10],
            "type": ntype,
            "title": title,
            "url": str(r.get("网址") or ""),
            "cat": _match_type(ntype, title),
            **j,
        })

    # 按日期倒序
    rows.sort(key=lambda x: x["date"], reverse=True)

    # 统计
    good = sum(1 for x in rows if x["sentiment"] == "good")
    bad = sum(1 for x in rows if x["sentiment"] == "bad")

    # 筛选分类
    cats = {}
    for x in rows:
        for c in x["cat"]:
            cats[c] = cats.get(c, 0) + 1

    # 最近 30 天
    try:
        import datetime as dt
        cutoff = (dt.date.today() - dt.timedelta(days=30)).isoformat()
        recent30 = [x for x in rows if x["date"] >= cutoff]
    except Exception:
        recent30 = rows[:20]

    out = {
        "ok": True,
        "code": code,
        "total": len(rows),
        "count": min(limit, len(rows)),
        "items": rows[:limit],
        "recent30": recent30[:20],
        "stat": {"good": good, "bad": bad, "neutral": len(rows) - good - bad},
        "cats": cats,
        "cached": False,
        "note": "利好/利空是按标题关键词自动判断的，仅供参考，点标题看原文",
    }
    with _LOCK:
        _CACHE[key] = (time.time(), out)
    return out


def repurchase(code: str, ttl: int = 3600) -> dict:
    """查这只票的回购方案（全市场表筛出来）"""
    key = f"rp_{code}"
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and time.time() - hit[0] < ttl:
            d = dict(hit[1])
            d["cached"] = True
            return d

    import akshare as ak
    try:
        df = ak.stock_repurchase_em()
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:150]}"}

    if df is None or len(df) == 0:
        return {"ok": True, "has": False}

    sub = df[df["股票代码"].astype(str).str.zfill(6) == code]
    if len(sub) == 0:
        out = {"ok": True, "has": False, "note": "没有回购记录"}
        with _LOCK:
            _CACHE[key] = (time.time(), out)
        return out

    rows = []
    for _, r in sub.iterrows():
        rows.append({
            "price_high": _n(r.get("计划回购价格区间")),
            "vol_low": _n(r.get("计划回购数量区间-下限")),
            "vol_high": _n(r.get("计划回购数量区间-上限")),
            "pct_low": _n(r.get("占公告前一日总股本比例-下限")),
            "pct_high": _n(r.get("占公告前一日总股本比例-上限")),
            "amt_low": _n(r.get("计划回购金额区间-下限")),
            "amt_high": _n(r.get("计划回购金额区间-上限")),
            "start": str(r.get("回购起始时间") or "")[:10],
            "progress": str(r.get("实施进度") or ""),
            "price_now": _n(r.get("最新价")),
        })

    # 取金额最大的一条
    best = max(rows, key=lambda x: x.get("amt_high") or 0)
    out = {"ok": True, "has": True, "items": rows, "main": best,
           "cached": False}
    with _LOCK:
        _CACHE[key] = (time.time(), out)
    return out


def _n(v):
    try:
        f = float(v)
        return f if f == f else None
    except Exception:
        return None
