# -*- coding: utf-8 -*-
"""
news.py —— 消息面（新闻 / 公告 / 业绩预告）
================================================================
补上工具最大的空白：之前 100% 是技术面（量价、形态、筹码），
但 A 股短线是消息驱动的 —— 龙虎榜、减持、重组、业绩预亏，
这些在 K 线上要几天后才反映出来。

三个数据源（akshare，均已实测可用）：
    stock_news_em        个股新闻，带完整正文
    stock_notice_report  公告（按日期拉全市场）
    stock_yjyg_em        业绩预告

关键处理：**情绪判断**（利好/利空关键词）
    这是规则匹配，不是 LLM 猜 —— 每条命中哪个词都列出来，可复核。
"""

import re
import time

# ── 情绪词库（宁可漏判，不要瞎判）──
BULL_WORDS = [
    "增持", "回购", "中标", "签订", "签约", "战略合作", "获批", "通过", "高增长",
    "超预期", "扭亏", "预增", "净利润增长", "营收增长", "订单", "扩产", "投产",
    "突破", "创新高", "分红", "送转", "定增获批", "重组获批", "提价", "涨价",
]
BEAR_WORDS = [
    "减持", "清仓", "质押", "违规", "处罚", "立案", "调查", "问询", "警示",
    "退市", "亏损", "预亏", "下滑", "下降", "商誉减值", "计提", "诉讼",
    "终止", "失败", "延期", "停牌", "冻结", "失信", "被诉", "解除",
]
NEUTRAL_WORDS = ["股东大会", "董事会", "监事会", "业绩说明会", "章程", "变更"]

_CACHE = {}


def _cached(key, ttl, fn):
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    v = fn()
    _CACHE[key] = (time.time(), v)
    return v


def judge(text: str) -> dict:
    """按关键词判断一条消息的倾向"""
    t = text or ""
    bull = [w for w in BULL_WORDS if w in t]
    bear = [w for w in BEAR_WORDS if w in t]
    neutral = [w for w in NEUTRAL_WORDS if w in t]

    score = len(bull) - len(bear)
    if score > 0:
        tone = "利好"
    elif score < 0:
        tone = "利空"
    elif neutral:
        tone = "中性"
    else:
        tone = "无关"

    return {"tone": tone, "score": score, "bull_words": bull, "bear_words": bear}


def stock_news(code: str, limit: int = 20, ttl: int = 1800) -> dict:
    """个股新闻（含正文）"""
    code = str(code).zfill(6)

    def fetch():
        import akshare as ak
        try:
            df = ak.stock_news_em(symbol=code)
        except Exception as e:
            return {"ok": False, "error": f"新闻接口失败：{str(e)[:80]}"}
        if df is None or len(df) == 0:
            return {"ok": True, "items": [], "note": "近期没有新闻"}

        items = []
        for _, r in df.head(limit).iterrows():
            title = str(r.get("新闻标题") or "")
            content = str(r.get("新闻内容") or "")
            j = judge(title + " " + content[:200])
            items.append({
                "title": title,
                "content": content[:300],
                "time": str(r.get("发布时间") or ""),
                "source": str(r.get("文章来源") or ""),
                "url": str(r.get("新闻链接") or ""),
                "tone": j["tone"],
                "score": j["score"],
                "words": (j["bull_words"] + j["bear_words"])[:4],
            })
        return {"ok": True, "items": items, "count": len(items)}

    r = _cached(f"news_{code}", ttl, fetch)
    r["code"] = code
    return r


def notices(code: str = None, date: str = None, ttl: int = 3600) -> dict:
    """公告：给 code 就只看这只票的；给 date 就拉那天的全市场

    注意：stock_notice_report 必须给日期，默认取最近一个有数据的交易日。
    """
    code = str(code).zfill(6) if code else None
    key_date = date or "auto"

    def fetch():
        import akshare as ak
        import datetime as dt

        dates = []
        if date:
            dates = [date]
        else:
            # 从今天往前试 8 天
            today = dt.date.today()
            for i in range(8):
                d = today - dt.timedelta(days=i)
                dates.append(d.strftime("%Y%m%d"))

        last_err = ""
        for d in dates:
            try:
                df = ak.stock_notice_report(symbol="全部", date=d)
                if df is None or len(df) == 0:
                    continue
                df["代码"] = df["代码"].astype(str).str.zfill(6)
                if code:
                    df = df[df["代码"] == code]
                if len(df) == 0:
                    continue

                items = []
                for _, r in df.head(60).iterrows():
                    title = str(r.get("公告标题") or "")
                    j = judge(title)
                    items.append({
                        "code": str(r.get("代码") or ""),
                        "name": str(r.get("名称") or ""),
                        "title": title,
                        "type": str(r.get("公告类型") or ""),
                        "date": str(r.get("公告日期") or "")[:10],
                        "url": str(r.get("网址") or ""),
                        "tone": j["tone"],
                        "words": (j["bull_words"] + j["bear_words"])[:4],
                    })
                return {"ok": True, "date": d, "items": items, "count": len(items)}
            except Exception as e:
                last_err = str(e)[:80]
                continue
        return {"ok": False, "error": f"公告拉取失败（试了 {len(dates)} 天）：{last_err}"}

    r = _cached(f"notice_{code}_{key_date}", ttl, fetch)
    r["code"] = code
    return r


def forecast(code: str = None, ttl: int = 3600) -> dict:
    """业绩预告"""
    code = str(code).zfill(6) if code else None

    def fetch():
        import akshare as ak
        import datetime as dt

        # 试最近几个季报期
        periods = []
        today = dt.date.today()
        for y in (today.year, today.year - 1):
            for md in ("1231", "0930", "0630", "0331"):
                periods.append(f"{y}{md}")

        last_err = ""
        for p in periods[:6]:
            try:
                df = ak.stock_yjyg_em(date=p)
                if df is None or len(df) == 0:
                    continue
                df["股票代码"] = df["股票代码"].astype(str).str.zfill(6)
                sub = df
                if code:
                    sub = df[df["股票代码"] == code]
                    if len(sub) == 0:
                        continue
                items = []
                for _, r in sub.head(40).iterrows():
                    chg = r.get("业绩变动幅度")
                    try:
                        chg = round(float(chg), 2)
                    except Exception:
                        chg = None
                    items.append({
                        "code": str(r.get("股票代码") or ""),
                        "name": str(r.get("股票简称") or ""),
                        "indicator": str(r.get("预测指标") or ""),
                        "text": str(r.get("业绩变动") or "")[:160],
                        "change_pct": chg,
                        "type": str(r.get("预告类型") or ""),
                    })
                return {"ok": True, "period": p, "items": items, "count": len(items)}
            except Exception as e:
                last_err = str(e)[:80]
                continue
        return {"ok": False, "error": f"业绩预告拉取失败：{last_err}"}

    r = _cached(f"yjyg_{code}", ttl, fetch)
    r["code"] = code
    return r


def news_digest(code: str) -> dict:
    """给单只票的消息面汇总：新闻 + 公告 + 业绩预告 + 综合倾向"""
    n = stock_news(code, limit=15)
    a = notices(code=code, limit=20) if False else notices(code=code)
    f = forecast(code=code)

    bull, bear = [], []
    if n.get("ok"):
        for x in n.get("items", []):
            if x["tone"] == "利好":
                bull.append(f"新闻：{x['title'][:40]}")
            elif x["tone"] == "利空":
                bear.append(f"新闻：{x['title'][:40]}")
    if a.get("ok"):
        for x in a.get("items", []):
            if x["tone"] == "利好":
                bull.append(f"公告：{x['title'][:40]}")
            elif x["tone"] == "利空":
                bear.append(f"公告：{x['title'][:40]}")
    if f.get("ok") and f.get("items"):
        for x in f["items"]:
            chg = x.get("change_pct")
            if chg is None:
                continue
            if chg > 30:
                bull.append(f"业绩预告：{x['name']} 净利变动 {chg:+.0f}%")
            elif chg < -30:
                bear.append(f"业绩预告：{x['name']} 净利变动 {chg:+.0f}%")

    net = len(bull) - len(bear)
    if net > 0:
        tone, verdict = "偏多", f"消息面偏多：{len(bull)} 条利好 vs {len(bear)} 条利空"
    elif net < 0:
        tone, verdict = "偏空", f"消息面偏空：{len(bear)} 条利空 vs {len(bull)} 条利好"
    else:
        tone, verdict = "中性", "消息面多空相当，或没有明显倾向的消息"

    return {
        "ok": True, "code": code, "tone": tone, "verdict": verdict,
        "bull_count": len(bull), "bear_count": len(bear),
        "bull": bull[:8], "bear": bear[:8],
        "news": n, "notices": a, "forecast": f,
        "note": "情绪判断是关键词匹配，每条命中的词都列出来了，可自行复核",
    }
