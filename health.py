# -*- coding: utf-8 -*-
"""
health.py —— 数据源健康监控
================================================================
9 个数据源，哪个挂了、哪个慢，一眼看清。
之前只能从报错信息猜，现在直接测。
"""

import time
import threading
import warnings

warnings.filterwarnings("ignore")

_LOCK = threading.Lock()
_CACHE = {"ts": 0, "data": None}


def _probe(name, fn, timeout_hint="", category=""):
    """测一个数据源：能通吗、多快、返回什么"""
    t0 = time.time()
    try:
        r = fn()
        el = round(time.time() - t0, 2)
        ok = r is not None and (not hasattr(r, "__len__") or len(r) > 0)
        return {
            "name": name, "category": category,
            "ok": bool(ok), "ms": int(el * 1000),
            "detail": f"{len(r)} 条" if hasattr(r, "__len__") else "OK",
            "error": None if ok else "返回空数据",
        }
    except Exception as e:
        el = round(time.time() - t0, 2)
        return {
            "name": name, "category": category,
            "ok": False, "ms": int(el * 1000),
            "detail": "",
            "error": f"{type(e).__name__}: {str(e)[:80]}",
        }


def check_all(force: bool = False) -> dict:
    """测所有数据源（结果缓存 5 分钟）"""
    with _LOCK:
        if not force and _CACHE["data"] and time.time() - _CACHE["ts"] < 300:
            c = _CACHE["data"]
            c["cached"] = True
            return c

    import akshare as ak

    CODE = "002943"
    results = []

    # ── 行情类 ──
    try:
        from quant import load_data
        results.append(_probe("腾讯/新浪（日线主源）", lambda: load_data(CODE),
                              category="行情"))
    except Exception as e:
        results.append({"name": "腾讯/新浪（日线主源）", "category": "行情", "ok": False,
                        "ms": 0, "detail": "", "error": str(e)[:80]})

    # 东财 push2 的两个接口（容易被限流，合并成一项更清晰）
    results.append(_probe("东财 push2（实时报价+资料）",
                          lambda: ak.stock_individual_info_em(symbol=CODE),
                          category="行情"))

    # 新浪实时（不是东财）
    results.append(_probe("新浪（实时报价）",
                          lambda: ak.stock_zh_a_spot_sina(),
                          category="行情"))

    results.append(_probe("新浪（分钟线）",
                          lambda: ak.stock_zh_a_hist_min_sina(symbol="sz002943", period="5"),
                          category="行情"))

    # ── 板块 ──
    results.append(_probe("同花顺（板块排行）",
                          lambda: ak.stock_board_industry_summary_ths(),
                          category="板块"))

    results.append(_probe("新浪（板块列表）",
                          lambda: ak.stock_sector_spot(indicator="新浪行业"),
                          category="板块"))

    # ── 资金 ──
    results.append(_probe("上交所（两融）",
                          lambda: ak.stock_margin_sse(start_date="20261101", end_date="20261205"),
                          category="资金"))

    results.append(_probe("东财（大宗交易）",
                          lambda: ak.stock_dzjy_mrmx(symbol="A股", start_date="20261101",
                                                     end_date="20261205"),
                          category="资金"))

    # ── 公司 ──
    results.append(_probe("巨潮（预约披露）",
                          lambda: ak.stock_report_disclosure(market="沪深京", period="2026三季"),
                          category="公司"))

    results.append(_probe("东财（业绩报表）",
                          lambda: ak.stock_yjbb_em(date="20260930"),
                          category="公司"))

    # ── 本地 ──
    try:
        import os
        cdir = "cache"
        n = len([f for f in os.listdir(cdir) if f.endswith(".csv")]) if os.path.isdir(cdir) else 0
        size = sum(os.path.getsize(os.path.join(cdir, f))
                   for f in os.listdir(cdir)) / 1e6 if os.path.isdir(cdir) else 0
        results.append({"name": "本地缓存", "category": "本地", "ok": True, "ms": 0,
                        "detail": f"{n} 个文件 / {size:.1f} MB", "error": None})
    except Exception as e:
        results.append({"name": "本地缓存", "category": "本地", "ok": False, "ms": 0,
                        "detail": "", "error": str(e)[:80]})

    # ── 雪球 ──
    try:
        import xueqiu as XQ
        st = XQ.status()
        results.append({"name": "雪球（Cookie）", "category": "第三方",
                        "ok": bool(st.get("configured")),
                        "ms": 0,
                        "detail": st.get("uid") or "",
                        "error": None if st.get("configured") else "没配 cookie"})
    except Exception as e:
        results.append({"name": "雪球（Cookie）", "category": "第三方", "ok": False,
                        "ms": 0, "detail": "", "error": str(e)[:80]})

    # ── 汇总 ──
    ok_n = sum(1 for x in results if x["ok"])
    slow = [x for x in results if x["ok"] and x["ms"] > 5000]
    bad = [x for x in results if not x["ok"]]

    if not bad:
        verdict = f"全部 {len(results)} 个数据源正常"
    elif len(bad) <= 2:
        verdict = f"{len(bad)} 个数据源异常：{'、'.join(x['name'] for x in bad)}"
    else:
        verdict = f"{len(bad)} 个数据源异常，可能网络有问题"

    if slow:
        verdict += f"；{len(slow)} 个响应偏慢（>5s）"

    out = {
        "ok": True,
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "total": len(results), "healthy": ok_n, "broken": len(bad),
        "verdict": verdict,
        "items": results,
        "slow": [x["name"] for x in slow],
        "cached": False,
    }

    with _LOCK:
        _CACHE["ts"] = time.time()
        _CACHE["data"] = out

    return out
