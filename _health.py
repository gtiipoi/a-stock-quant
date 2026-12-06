# -*- coding: utf-8 -*-
"""全接口健康检查：找出真正用不了的"""
import io
import json
import time
import warnings
warnings.filterwarnings("ignore")

import requests

BASE = "http://127.0.0.1:5000"
CODE = "002943"

out = []
def log(s): out.append(str(s))

# (路径, 方法, 参数, 超时, 说明)
TESTS = [
    # ── 核心 ──
    ("/api/status", "GET", None, 30, "状态"),
    ("/api/index", "GET", None, 60, "大盘指数"),
    ("/api/search", "GET", {"q": "茅台"}, 30, "搜索"),
    ("/api/analyze", "GET", {"code": CODE}, 200, "单股分析"),
    ("/api/sources", "GET", None, 30, "数据源状态"),

    # ── 技术面 ──
    ("/api/pattern", "GET", {"code": CODE}, 200, "形态诊断"),
    ("/api/drawlines", "GET", {"code": CODE}, 200, "画线"),
    ("/api/forecast", "GET", {"code": CODE}, 200, "盲测"),
    ("/api/forecast20", "GET", {"code": CODE}, 120, "20日展望"),
    ("/api/plan", "GET", {"code": CODE, "capital": 100000, "risk": 2}, 120, "交易计划"),
    ("/api/blindtest", "GET", {"code": CODE, "periods": 3}, 200, "盲测滚动"),
    ("/api/outlook", "GET", {"code": CODE}, 120, "未来走势"),
    ("/api/minute", "GET", {"code": CODE, "period": "5"}, 120, "分钟线"),

    # ── 消息面 ──
    ("/api/news", "GET", {"code": CODE}, 200, "消息面"),
    ("/api/debate", "GET", {"code": CODE}, 300, "多空辩论"),
    ("/api/sentiment/stock", "GET", {"code": CODE}, 200, "个股人气"),
    ("/api/sentiment/follow", "GET", {"top": 5}, 250, "雪球关注榜"),
    ("/api/sentiment/comment", "GET", None, 250, "千股千评"),

    # ── 筹码面 ──
    ("/api/cyq", "GET", {"code": CODE}, 200, "筹码分布"),
    ("/api/holders", "GET", {"code": CODE}, 250, "股东户数"),
    ("/api/holders/board", "GET", {"sort": "concentrate", "limit": 5}, 200, "户数排行"),
    ("/api/grid", "GET", {"code": CODE}, 200, "网格"),

    # ── 资金与公司 ──
    ("/api/sector/board", "GET", None, 120, "板块排行"),
    ("/api/sector/list", "GET", None, 120, "板块列表"),
    ("/api/sector/stock", "GET", {"code": CODE}, 300, "板块归属"),
    ("/api/capital/northbound", "GET", None, 200, "北向"),
    ("/api/capital/margin", "GET", None, 200, "两融"),
    ("/api/capital/blocks", "GET", {"code": CODE, "days": 30}, 200, "大宗"),
    ("/api/capital/all", "GET", {"code": CODE}, 250, "资金面汇总"),
    ("/api/corporate/unlock", "GET", {"code": CODE}, 200, "解禁"),
    ("/api/corporate/calendar", "GET", {"days": 30}, 250, "解禁日历"),
    ("/api/corporate/sharechange", "GET", {"code": CODE}, 250, "股本变动"),
    ("/api/calendar/fin", "GET", {"codes": CODE}, 250, "财报日历"),
    ("/api/calendar/upcoming", "GET", {"days": 60}, 250, "披露名单"),

    # ── 选股 ──
    ("/api/screen", "GET", {"code": CODE}, 200, "技术筛选"),
    ("/api/screener/fields", "GET", None, 30, "选股字段"),
    ("/api/formula/examples", "GET", None, 30, "公式示例"),
    ("/api/recommend", "GET", None, 300, "智能推荐"),
    ("/api/batch", "GET", {"codes": "002943,600519"}, 300, "批量"),

    # ── 持仓 ──
    ("/api/account", "GET", None, 30, "账户"),
    ("/api/positions", "GET", None, 30, "持仓列表"),
    ("/api/positions/report", "GET", None, 250, "持仓报告"),
    ("/api/positions/monitor", "GET", None, 250, "盯盘"),
    ("/api/positions/review", "GET", None, 250, "复盘"),
    ("/api/positions/closed", "GET", None, 30, "已清仓"),
    ("/api/alerts", "GET", None, 250, "到价提醒"),
    ("/api/correlation", "GET", None, 250, "相关性"),
    ("/api/journal", "GET", None, 30, "交易日志"),
    ("/api/review", "GET", None, 250, "决策复盘"),

    # ── 雪球 ──
    ("/api/xueqiu/status", "GET", None, 30, "雪球状态"),
    ("/api/xueqiu/quote", "GET", {"code": CODE}, 60, "雪球行情"),
    ("/api/xueqiu/kline", "GET", {"code": CODE, "days": 30}, 60, "雪球K线"),
    ("/api/xueqiu/watchlist", "GET", None, 60, "雪球自选"),
    ("/api/xueqiu/hot", "GET", None, 60, "雪球热度"),

    # ── 通知 ──
    ("/api/notify/status", "GET", None, 30, "推送状态"),
    ("/api/notify/schedule", "GET", None, 30, "定时任务"),

    # ── 其他 ──
    ("/api/profile", "GET", {"code": CODE}, 120, "公司资料"),
    ("/api/financials", "GET", {"code": CODE}, 120, "财务"),
    ("/api/fundflow", "GET", {"code": CODE}, 200, "资金流"),
    ("/api/candlestick/list", "GET", {"code": CODE}, 200, "K线形态"),
    ("/api/summary", "GET", {"code": CODE}, 250, "总结"),
    ("/api/tdx_status", "GET", None, 30, "通达信状态"),
    ("/api/export", "GET", {"code": CODE}, 200, "导出"),
]

ok_list, fail_list = [], []
for path, method, params, timeout, desc in TESTS:
    t0 = time.time()
    try:
        if method == "GET":
            r = requests.get(BASE + path, params=params, timeout=timeout)
        else:
            r = requests.post(BASE + path, json=params, timeout=timeout)

        el = time.time() - t0
        body = r.text[:400]

        # 判断成功
        ok = False
        err = ""
        try:
            j = r.json()
            if isinstance(j, dict):
                if "ok" in j:
                    ok = bool(j["ok"])
                    err = str(j.get("error") or j.get("note") or "")[:120]
                elif "error" in j:
                    ok = False
                    err = str(j["error"])[:120]
                else:
                    ok = r.status_code == 200
            else:
                ok = r.status_code == 200
        except Exception:
            ok = r.status_code == 200 and not body.startswith("<")
            if not ok:
                err = body[:100]

        status = f"{'✅' if ok else '❌'} {desc:<12} {path:<28} {el:>6.1f}s"
        if not ok:
            status += f"  ← {err}"
            fail_list.append((desc, path, err))
        else:
            ok_list.append((desc, path, el))
        log(status)

    except requests.exceptions.Timeout:
        log(f"⏱ {desc:<12} {path:<28} 超时（{timeout}s）")
        fail_list.append((desc, path, f"超时>{timeout}s"))
    except Exception as e:
        log(f"💥 {desc:<12} {path:<28} {type(e).__name__}: {str(e)[:60]}")
        fail_list.append((desc, path, f"{type(e).__name__}: {str(e)[:60]}"))

log("")
log("=" * 60)
log(f"通过 {len(ok_list)} / {len(TESTS)}")
if fail_list:
    log("")
    log("失败清单：")
    for desc, path, err in fail_list:
        log(f"  ❌ {desc}  {path}")
        log(f"     {err}")

open("_health.txt", "w", encoding="utf-8").write("\n".join(out))
print("done")
