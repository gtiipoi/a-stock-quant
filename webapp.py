# -*- coding: utf-8 -*-
"""
webapp.py —— Flask 路由层（薄层：只做参数解析 + 组装返回）
================================================================
运行: py webapp.py  →  http://127.0.0.1:5000
注意: 不要给本文件加 #! shebang，Windows py 启动器会因此切到无依赖的解释器。

接口分组（按前端页签排）：
  【单股分析】
    GET /api/search      名称/代码模糊搜索
    GET /api/analyze     单股全量：指标 + 4 策略回测 + 关键价位 + 新鲜度
    GET /api/outlook     展望：波动区间 + 历史同形态统计
    GET /api/predict     趋势外推（交易日口径 + 波动率通道）
    GET /api/minute      分钟线 + 日内回测（ma / orb 两策略）
  【公司资料】
    GET /api/profile     公司名片（巨潮+同花顺）
    GET /api/financials  财报摘要 + 同比
    GET /api/fundflow    资金与量价（日线自算）
  【全市场筛选】
    GET /api/screen      全市场条件筛选（可带技术面）
    GET /api/refresh_snapshot  强制刷新全市场快照
  【批量 / 推荐 / 自选】
    GET /api/batch       批量评分
    GET /api/recommend   核心池扫描推荐
    GET /api/export      导出 CSV
  【运维】
    GET /api/status      自检（数据源、缓存数、快照时间）

业务逻辑都在 quant.py / market.py / fundamental.py，这里不写算法。
"""
import sys
sys.stdout.reconfigure(encoding="utf-8")

import os
import io
import csv
import json
import time
import pickle
import threading

import numpy as np
from concurrent.futures import ThreadPoolExecutor

from flask import Flask, render_template, jsonify, request, Response

import config
from quant import (load_data, compute_indicators, gen_signal, run_backtest,
                   key_levels, freshness, predict_price, search_stocks,
                   stock_name, _norm_code, ensure_columns, STRATEGIES, em_available,
                   PREDICT_METHODS)
import market as mk
import fundamental as fd
import blindtest as bt

app = Flask(__name__)


# ── 全局错误处理：把技术异常翻译成人话 ──
@app.errorhandler(Exception)
def humanize_error(e):
    """所有接口的兜底：不让 Flask 默认的 HTML 错误页和技术堆栈抛给用户"""
    from werkzeug.exceptions import HTTPException
    if isinstance(e, HTTPException):
        return e
    try:
        import errors as E
        r = E.wrap_result(e, request.path)
    except Exception:
        r = {"ok": False, "error": f"出错了：{type(e).__name__}",
             "detail": str(e)[:200], "hint": "告诉我这个错误，我来定位"}
    # 服务端留完整堆栈，便于排查
    try:
        import traceback
        print(f"[ERROR] {request.method} {request.path} → {type(e).__name__}: {str(e)[:300]}")
        traceback.print_exc()
    except Exception:
        pass
    return jsonify(r), 200


BASE_DIR = config.BASE_DIR
CACHE_DIR = config.CACHE_DIR

_lock = threading.Lock()
_data_cache = {}
_index_cache = {"at": 0, "data": None}
INDEX_TTL = config.INDEX_TTL

DEFAULT_YEARS = config.DEFAULT_YEARS
POOL_LIMIT = 50
TAIL_BARS = config.TAIL_BARS

CORE_POOL = config.CORE_POOL
INDEXES = config.INDEXES


# ---------------- 缓存层 ----------------
def _cache_path(code):
    return os.path.join(CACHE_DIR, f"{code}.pkl")


def cached_load(code, force=False, max_age=config.DATA_CACHE_TTL):
    """带磁盘缓存的日线加载。force=True 强制重新拉取。"""
    code = _norm_code(code)
    with _lock:
        if not force and code in _data_cache:
            return _data_cache[code]

    path = _cache_path(code)
    if not force and os.path.exists(path) and time.time() - os.path.getmtime(path) < max_age:
        try:
            with open(path, "rb") as f:
                obj = pickle.load(f)
            df = obj.get("df") if isinstance(obj, dict) else obj
            if df is not None and len(df) > 0:
                with _lock:
                    _data_cache[code] = df
                return df
        except Exception:
            pass

    df = load_data(code)
    with _lock:
        _data_cache[code] = df
    try:
        with open(path, "wb") as f:
            pickle.dump({"df": df, "fetched_at": time.time(),
                         "source": df.attrs.get("source", "")}, f)
    except Exception:
        pass
    return df


def fresh_info(df):
    fr = freshness(df)
    return fr


def prepare(code, force=False):
    """加载 + 计算指标，返回 DataFrame"""
    df = cached_load(code, force=force)
    df = ensure_columns(df.copy())
    df = compute_indicators(df)
    return df


def bt_slice(df, years):
    """回测区间：近 years 年（指标在全历史上算好再截断，避免预热不足）"""
    if not years or years <= 0:
        return df
    bars = int(years * 244)
    if len(df) <= bars:
        return df
    return df.iloc[-bars:].reset_index(drop=True)


def build_analysis(code, strategy="ma", years=DEFAULT_YEARS, force=False, tail_n=TAIL_BARS):
    df = prepare(code, force=force)
    fr = fresh_info(df)
    score, action, reason = gen_signal(df)
    last = df.iloc[-1]
    tail = df.iloc[-tail_n:]

    def _l(col, nd=3):
        return [round(float(x), nd) if x == x else None for x in tail[col].tolist()]

    indicators = {
        "code": _norm_code(code),
        "name": stock_name(code),
        "date": str(last["date"])[:10],
        "close": round(float(last["close"]), 2),
        "pct": round(float(last["pct"]), 2) if last["pct"] == last["pct"] else None,
        "score": int(score),
        "action": action,
        "reason": reason,
        "ma5": round(float(last["ma5"]), 2), "ma10": round(float(last["ma10"]), 2),
        "ma20": round(float(last["ma20"]), 2), "ma60": round(float(last["ma60"]), 2),
        "dif": round(float(last["dif"]), 3),
        "dea": round(float(last["dea"]), 3),
        "macd": round(float(last["macd"]), 3),
        "rsi": round(float(last["rsi"]), 1),
        "k": round(float(last["k"]), 1),
        "d": round(float(last["d"]), 1),
        "j": round(float(last["j"]), 1),
        "boll_up": round(float(last["boll_up"]), 2),
        "boll_mid": round(float(last["boll_mid"]), 2),
        "boll_low": round(float(last["boll_low"]), 2),
        "vol_ratio": round(float(last["vol_ratio"]), 2) if last["vol_ratio"] == last["vol_ratio"] else None,
        "atr_pct": round(float(last["atr"]) / float(last["close"]) * 100, 2),
        "volume": int(last["volume"]) if last["volume"] == last["volume"] else None,
    }
    # 流通市值（新浪日线自带的流通股本）
    if "outstanding_share" in df.columns:
        try:
            sh = float(df["outstanding_share"].iloc[-1])
            indicators["float_cap_yi"] = round(sh * float(last["close"]) / 1e8, 2)
        except Exception:
            pass

    # 策略回测（含买入持有基准）
    df_bt = bt_slice(df, years)
    backtests = {}
    for key, (label, kwargs) in STRATEGIES.items():
        bt = run_backtest(df_bt, **kwargs)
        if not bt:
            continue
        backtests[key] = {
            "name": label,
            "ret": bt["ret"], "annual": bt["annual"], "dd": bt["dd"],
            "sharpe": bt["sharpe"], "final": bt["final"],
            "trade_count": bt["trade_count"], "round_trips": bt["round_trips"],
            "win_rate": bt["win_rate"], "bench": bt["bench"], "excess": bt["excess"],
            "range": bt["range"], "bars": bt["bars"],
            "no_cash_skips": bt["no_cash_skips"],
            "concentration": bt.get("concentration"),
            "trades": bt["trades"],
            "equity": bt["equity"][::5],
            "bench_equity": bt["bench_equity"][::5],
            "equity_dates": bt["equity_dates"][::5],
        }

    # 公司名片（精简版，走缓存几乎不增加耗时；失败就不带，前端自动隐藏）
    company = {}
    try:
        company = fd.profile_brief(_norm_code(code))
        company["float_cap_yi"] = indicators.get("float_cap_yi")
    except Exception:
        company = {}

    return {
        "ok": True,
        "code": _norm_code(code),
        "name": indicators["name"],
        "strategy": strategy if strategy in STRATEGIES else "ma",
        "years": years,
        "fresh": fr,
        "company": company,
        "indicators": indicators,
        "levels": key_levels(df),
        "backtests": backtests,
        "kline": [[round(float(r["open"]), 2), round(float(r["close"]), 2),
                   round(float(r["low"]), 2), round(float(r["high"]), 2)] for _, r in tail.iterrows()],
        "dates": [str(d)[:10] for d in tail["date"].tolist()],
        "volume": _l("volume", 0),
        "macd": _l("macd"), "dif": _l("dif"), "dea": _l("dea"),
        "ma5": _l("ma5", 2), "ma20": _l("ma20", 2), "ma60": _l("ma60", 2),
    }


def quick_row(code, years=DEFAULT_YEARS):
    """批量场景用的轻量行"""
    df = prepare(code)
    score, action, reason = gen_signal(df)
    last = df.iloc[-1]
    df_bt = bt_slice(df, years)
    bt = run_backtest(df_bt, **STRATEGIES["ma"][1])
    return {
        "code": _norm_code(code),
        "name": stock_name(code),
        "close": round(float(last["close"]), 2),
        "pct": round(float(last["pct"]), 2) if last["pct"] == last["pct"] else None,
        "date": str(last["date"])[:10],
        "score": int(score),
        "action": action,
        "reason": reason[:3],
        "rsi": round(float(last["rsi"]), 1),
        "to_ma20": round(float(last["close"] / last["ma20"] - 1) * 100, 1),
        "vol_ratio": round(float(last["vol_ratio"]), 2) if last["vol_ratio"] == last["vol_ratio"] else None,
        "bt_ret": bt["ret"] if bt else None,
        "bt_dd": bt["dd"] if bt else None,
        "fresh": fresh_info(df)["status"],
    }


# ---------------- 路由 ----------------

# ══════════════════ 访问鉴权 ══════════════════
@app.before_request
def check_auth():
    """本机免密；外部设备要密码（存 cookie）"""
    try:
        import config as _cfg
        pwd_need = getattr(_cfg, "ACCESS_PASSWORD", "") or ""
    except Exception:
        pwd_need = ""

    # 没设密码就全放行
    if not pwd_need:
        return

    # 本机免密
    remote = request.remote_addr or ""
    if remote in ("127.0.0.1", "::1", "localhost"):
        return

    # 登录接口 / 静态资源放行
    if request.path in ("/api/login",):
        return
    if request.path.startswith("/static/"):
        return

    # 查 cookie
    got = request.cookies.get("qt_pwd", "")
    if got == pwd_need:
        return

    # 没登录
    if request.path.startswith("/api/"):
        return jsonify({"ok": False, "need_login": True,
                        "error": "需要密码"}), 401
    # 页面请求：返回一个极简登录页
    return """<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>量化工具 · 登录</title>
<style>
body{background:#0b0f16;color:#d7dee8;font-family:-apple-system,"Microsoft YaHei";
     display:flex;align-items:center;justify-content:center;height:100vh;margin:0}
.box{background:#161d2b;border:1px solid #232d3f;border-radius:12px;padding:32px 28px;
     min-width:280px;text-align:center}
h1{font-size:16px;margin:0 0 6px;color:#fff}
p{font-size:12px;color:#8b98ac;margin:0 0 18px}
input{width:100%;padding:11px 13px;background:#0b111a;border:1px solid #2a3444;
      border-radius:8px;color:#d7dee8;font-size:14px;box-sizing:border-box}
button{width:100%;margin-top:12px;padding:11px;background:#2b7aee;border:none;
       border-radius:8px;color:#fff;font-size:14px;cursor:pointer}
.err{color:#f87171;font-size:12px;margin-top:10px;min-height:16px}
</style></head><body>
<div class="box">
  <h1>🔒 量化工具</h1>
  <p>这台设备需要密码</p>
  <input id="p" type="password" placeholder="输入密码" autofocus>
  <button onclick="go()">进入</button>
  <div class="err" id="e"></div>
</div>
<script>
async function go(){
  var p = document.getElementById('p').value;
  var r = await fetch('/api/login', {method:'POST',
    headers:{'Content-Type':'application/json'},
    body: JSON.stringify({password: p})});
  var d = await r.json();
  if (d.ok) { location.reload(); }
  else { document.getElementById('e').textContent = d.error || '密码不对'; }
}
document.getElementById('p').addEventListener('keydown', function(e){
  if (e.key === 'Enter') go();
});
</script></body></html>"""


@app.route("/api/login", methods=["POST"])
def api_login():
    """登录：密码对了种 cookie"""
    try:
        import config as _cfg
        pwd_need = getattr(_cfg, "ACCESS_PASSWORD", "") or ""
    except Exception:
        pwd_need = ""
    data = request.get_json(silent=True) or {}
    got = (data.get("password") or "").strip()
    if not pwd_need:
        return jsonify({"ok": True, "msg": "没设密码"})
    if got != pwd_need:
        return jsonify({"ok": False, "error": "密码不对"}), 401
    resp = jsonify({"ok": True})
    # 30 天有效
    resp.set_cookie("qt_pwd", pwd_need, max_age=30 * 86400,
                    httponly=True, samesite="Lax")
    return resp


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/search")
def api_search():
    q = request.args.get("q", "").strip()
    if not q:
        return jsonify({"ok": True, "results": []})
    try:
        return jsonify({"ok": True, "results": search_stocks(q, limit=int(request.args.get("limit", 12)))})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


@app.route("/api/analyze")
def analyze():
    code = request.args.get("code", "600519").strip()
    strategy = request.args.get("strategy", "ma").strip()
    force = request.args.get("force", "0") in ("1", "true", "yes")
    try:
        years = float(request.args.get("years", DEFAULT_YEARS))
    except Exception:
        years = DEFAULT_YEARS
    if not code:
        return jsonify({"ok": False, "error": "请输入股票代码或名称"})

    # 支持输入名称
    if not _norm_code(code).isdigit():
        hits = search_stocks(code, limit=1)
        if not hits:
            return jsonify({"ok": False, "error": f"找不到「{code}」，试试输入代码或公司名关键字"})
        code = hits[0]["code"]

    try:
        return jsonify(build_analysis(code, strategy, years, force))
    except Exception as e:
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {e}"})


def resolve_codes(raw_list):
    """把代码/名称混合列表统一解析成 6 位代码"""
    out = []
    for c in raw_list:
        c = c.strip()
        if not c:
            continue
        n = _norm_code(c)
        if n.isdigit() and len(n) == 6:
            out.append(n)
            continue
        hits = search_stocks(c, limit=1)
        out.append(hits[0]["code"] if hits else c)
    # 去重保序
    seen, uniq = set(), []
    for c in out:
        if c not in seen:
            seen.add(c)
            uniq.append(c)
    return uniq


@app.route("/api/batch")
def batch():
    raw = request.args.get("codes", "")
    parts = [c.strip() for c in raw.replace("，", ",").replace(" ", ",").replace("、", ",").split(",") if c.strip()]
    codes = resolve_codes(parts)[:40]
    if not codes:
        return jsonify({"ok": False, "error": "请输入股票代码或名称，用逗号分隔"})
    force = request.args.get("force", "0") in ("1", "true")
    try:
        years = float(request.args.get("years", DEFAULT_YEARS))
    except Exception:
        years = DEFAULT_YEARS

    results = [None] * len(codes)

    def work(i, c):
        try:
            results[i] = quick_row(c, years)
        except Exception as e:
            results[i] = {"code": _norm_code(c), "error": f"{type(e).__name__}: {e}"}

    # 适度并发，兼顾速度与限流
    with ThreadPoolExecutor(max_workers=4) as ex:
        list(ex.map(lambda t: work(*t), list(enumerate(codes))))

    good = [r for r in results if r and "error" not in r]
    good.sort(key=lambda x: x["score"], reverse=True)
    bad = [r for r in results if r and "error" in r]
    return jsonify({"ok": True, "results": good + bad, "total": len(good), "failed": len(bad)})


@app.route("/api/index")
def index_overview():
    """三大指数实时行情（新浪实时接口，一次拿全部）"""
    now = time.time()
    if _index_cache["data"] and now - _index_cache["at"] < 120:
        return jsonify({"ok": True, "indexes": _index_cache["data"], "cached": True})

    import akshare as ak
    out = []
    try:
        df = ak.index_zh_spot_sina()
    except Exception as e:
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {str(e)[:100]}"})

    if df is None or len(df) == 0:
        return jsonify({"ok": False, "error": "指数行情为空"})

    for sym, name in INDEXES.items():
        try:
            row = df[df["代码"] == sym]
            if len(row) == 0:
                out.append({"name": name, "error": "没这只指数"})
                continue
            r = row.iloc[0]
            out.append({
                "name": name,
                "code": sym,
                "close": round(float(r["最新价"]), 2),
                "chg": round(float(r["涨跌幅"]), 2),
                "amount": float(r.get("成交额") or 0),
            })
        except Exception as e:
            out.append({"name": name, "error": f"{type(e).__name__}"})

    if any(not x.get("error") for x in out):
        _index_cache["data"] = out
        _index_cache["at"] = now

    return jsonify({"ok": True, "indexes": out})


@app.route("/api/recommend")
def recommend():
    limit = min(int(request.args.get("limit", POOL_LIMIT)), len(CORE_POOL))
    codes = CORE_POOL[:limit]
    results = [None] * len(codes)

    def work(i, c):
        try:
            results[i] = quick_row(c)
        except Exception as e:
            results[i] = {"code": c, "error": f"{type(e).__name__}: {e}"}

    with ThreadPoolExecutor(max_workers=4) as ex:
        list(ex.map(lambda t: work(*t), list(enumerate(codes))))

    good = sorted([r for r in results if r and "error" not in r],
                  key=lambda x: x["score"], reverse=True)
    return jsonify({"ok": True, "results": good[:15], "total": len(good),
                    "scanned": len(codes), "failed": len([r for r in results if r and "error" in r])})


@app.route("/api/predict")
def predict():
    code = request.args.get("code", "600519").strip()
    try:
        days = max(1, min(int(request.args.get("days", config.PREDICT_DAYS)),
                          config.PREDICT_MAX_DAYS))
    except Exception:
        days = config.PREDICT_DAYS
    if not code:
        return jsonify({"ok": False, "error": "请输入股票代码"})
    if not _norm_code(code).isdigit():
        hits = search_stocks(code, limit=1)
        if not hits:
            return jsonify({"ok": False, "error": f"找不到「{code}」"})
        code = hits[0]["code"]
    try:
        df = prepare(code)
        method = request.args.get("method", "momentum")
        return jsonify({"ok": True, "code": _norm_code(code), "name": stock_name(code),
                        "pred": predict_price(df, days=days, code=_norm_code(code), method=method)})
    except Exception as e:
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {e}"})


@app.route("/api/export")
def export():
    """导出批量结果为 CSV（Excel 可直接打开，带 BOM）"""
    raw = request.args.get("codes", "")
    parts = [c.strip() for c in raw.replace("，", ",").replace(" ", ",").replace("、", ",").split(",") if c.strip()][:100]
    codes = resolve_codes(parts) if parts else []
    if not codes:
        # 没给代码就导出全部缓存的股票
        codes = sorted({f[:-4] for f in os.listdir(CACHE_DIR) if f.endswith(".pkl")})[:60]
    rows = []
    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = list(ex.map(lambda c: _safe_row(c), codes))
    for r in futs:
        if r and "error" not in r:
            rows.append(r)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["代码", "名称", "最新价", "涨跌幅%", "数据日期", "评分", "信号",
                "RSI", "距MA20%", "量比", "均线回测收益%", "均线最大回撤%", "依据"])
    for r in rows:
        w.writerow([r["code"], r["name"], r["close"], r["pct"], r["date"], r["score"],
                    r["action"], r["rsi"], r["to_ma20"], r["vol_ratio"],
                    r["bt_ret"], r["bt_dd"], "、".join(r["reason"])])
    data = "\ufeff" + buf.getvalue()
    fname = f"quant_export_{time.strftime('%Y%m%d_%H%M%S')}.csv"
    return Response(data, mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename={fname}"})


def _safe_row(code):
    try:
        return quick_row(code)
    except Exception as e:
        return {"code": _norm_code(code), "error": str(e)}


# ---------------- 盲测验证（预测段对模型完全不可见） ----------------
@app.route("/api/blindtest")
def api_blindtest():
    """前 N 天拟合 → 盲测后 M 天 → 与真实 K 线逐根对比
    参数: code, train(默认60), horizon(默认30), segment(第几段,1=最近), roll=1 走多段汇总
    """
    code, err = _one_code(request.args.get("code"))
    if err:
        return jsonify({"ok": False, "error": err})

    def _int(k, d, lo, hi):
        try:
            return max(lo, min(int(request.args.get(k, d)), hi))
        except Exception:
            return d

    train = _int("train", 60, 20, 250)
    horizon = _int("horizon", 30, 5, 120)
    segment = _int("segment", 1, 1, 10)
    roll = request.args.get("roll", "0") in ("1", "true")
    segments = _int("segments", 5, 2, 10)

    try:
        df = prepare(code)
        r = bt.rolling_blindtest(df, train, horizon, segments) if roll \
            else bt.blind_test(df, train, horizon, segment)
        r["code"] = code
        r["name"] = stock_name(code)
        return jsonify(r)
    except Exception as e:
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"})


# ---------------- 盲测推演：一条时间轴上「过去盲测 + 现在外推」 ----------------
@app.route("/api/forecast")
def api_forecast():
    """把盲测段和当前外推拼到同一条时间轴上。
    返回：训练段K线 → 盲测段（真实 + 当时的预测） → 最新之后的当前外推
    """
    code, err = _one_code(request.args.get("code"))
    if err:
        return jsonify({"ok": False, "error": err})

    def _int(k, d, lo, hi):
        try:
            return max(lo, min(int(request.args.get(k, d)), hi))
        except Exception:
            return d

    train = _int("train", 60, 20, 250)
    horizon = _int("horizon", 30, 5, 120)
    pred_days = _int("pred_days", 20, 5, 60)
    segment = _int("segment", 1, 1, 10)
    method = request.args.get("method", "momentum")

    try:
        df = prepare(code)
        n = len(df)
        end = n - horizon * (segment - 1)
        start_h = end - horizon
        start_t = start_h - train
        if start_t < 5:
            return jsonify({"ok": False,
                            "error": f"数据不足：需要 {train + horizon * segment + 5} 根日线，实际 {n} 根"})

        # 1) 盲测段：用同一种方法在当时做预测，再与真实对比
        bres = bt.blind_test(df, train=train, horizon=horizon, segment=segment)
        if method not in bres["methods"]:
            method = "momentum" if "momentum" in bres["methods"] else list(bres["methods"])[0]
        m = bres["methods"][method]

        # 2) 当前外推（同方法，从最新数据往后）
        fc = predict_price(df, days=pred_days, code=code, method=method)

        # 3) 时间轴：从训练段起点直到最新（含训练段 + 盲测段 + 之后所有真实数据）
        seg = df.iloc[start_t:]
        timeline_dates = [str(d)[:10] for d in seg["date"].tolist()]
        ohlc = [[round(float(r["open"]), 2), round(float(r["close"]), 2),
                 round(float(r["low"]), 2), round(float(r["high"]), 2)]
                for _, r in seg.iterrows()]
        volume = [int(v) if v == v else None for v in seg["volume"].tolist()]
        split_idx = start_h - start_t          # 盲测段在时间轴中的起点

        return jsonify({
            "ok": True,
            "code": code, "name": stock_name(code),
            "train": train, "horizon": horizon, "pred_days": pred_days,
            "segment": segment, "method": method,
            "method_label": PREDICT_METHODS.get(method, method),
            "timeline_dates": timeline_dates,
            "ohlc": ohlc,
            "volume": volume,
            "split_idx": split_idx,
            "split_date": timeline_dates[split_idx] if split_idx < len(timeline_dates) else None,
            "base_date": bres["base_date"],
            "base_price": bres["base_price"],
            "blind": {
                "pred": m["pred"],
                "actual": [round(float(v), 2) for v in
                           df["close"].iloc[start_h:start_h + horizon].tolist()],
                "score": m["score"],
                "actual_change_pct": bres["actual_change_pct"],
                "methods": {k: {"label": v["label"], "mape": v["score"]["mape"],
                                "dir_hit": v["score"]["dir_hit"],
                                "dir_day_rate": v["score"]["dir_day_rate"]}
                            for k, v in bres["methods"].items()},
                "best_method": bres["best_method"],
            },
            "forecast": {
                "dates": fc["pred_dates"],
                "prices": fc["pred_prices"],
                "band_up1": fc["band_up1"], "band_dn1": fc["band_dn1"],
                "band_up2": fc["band_up2"], "band_dn2": fc["band_dn2"],
                "target": fc["target"], "current": fc["current"],
                "start_date": fc["start_date"], "end_date": fc["end_date"],
                "lower": fc["lower"], "upper": fc["upper"],
                "lower2": fc["lower2"], "upper2": fc["upper2"],
                "vol": fc["vol"], "note": fc["note"],
            },
            "eval": fc.get("eval"),
            "note": "左段为历史真实K线（盲测段的预测在拟合时看不到该段），右段为从最新数据往后用同一方法的当前外推",
        })
    except Exception as e:
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {str(e)[:220]}"})


# ---------------- 交易计划（不预测方向，只算赔率与仓位） ----------------
@app.route("/api/plan")
def api_plan():
    code, err = _one_code(request.args.get("code"))
    if err:
        return jsonify({"ok": False, "error": err})

    def _f(k, d, lo, hi):
        try:
            return max(lo, min(float(request.args.get(k, d)), hi))
        except Exception:
            return d

    capital = _f("capital", 100000, 1000, 1e9)
    risk_pct = _f("risk_pct", 2.0, 0.1, 20.0)
    try:
        df = prepare(code)
        from quant import trade_plan
        r = trade_plan(df, capital=capital, risk_pct=risk_pct)
        r["code"] = code
        r["name"] = stock_name(code)
        return jsonify(r)
    except Exception as e:
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"})


# ---------------- 20日展望（方向 = 技术信号，价格 = 动量外推，两者独立标注） ----------------
@app.route("/api/forecast20")
def api_forecast20():
    """把技术信号（超买超卖/MACD/KDJ/均线/量能）与动量外推合成一个「展望」。
    诚实原则：方向来自技术评分，目标价来自外推，两者独立说明，不合并成一个假精度数字。
    """
    code, err = _one_code(request.args.get("code"))
    if err:
        return jsonify({"ok": False, "error": err})
    try:
        days = max(5, min(int(request.args.get("days", 20)), 60))
    except Exception:
        days = 20

    try:
        df = prepare(code)
        score, action, reason = gen_signal(df)
        p = predict_price(df, days=days, code=code, method="momentum")

        # ── 动量方向（外推斜率）──
        mom_up = (p.get("slope") or 0) > 0
        sig_up = score > 0
        target = p.get("target")
        cur = p.get("current")
        target_up = (target is not None and cur is not None and target > cur)
        consistency = ("信号与趋势一致" if mom_up == sig_up else "信号与趋势背离")
        cons_level = "good" if mom_up == sig_up else "warn"

        # ── 方向：技术信号 + 动量，两者都看，不再自相矛盾 ──
        # 技术评分
        if score >= 3:
            tech_dir, tech_level = "看涨", "up"
        elif score >= 1:
            tech_dir, tech_level = "偏多", "up_weak"
        elif score <= -3:
            tech_dir, tech_level = "看跌", "down"
        elif score <= -1:
            tech_dir, tech_level = "偏空", "down_weak"
        else:
            tech_dir, tech_level = "震荡", "flat"

        if mom_up == sig_up:
            # 一致：直接用技术方向
            direction, d_level = tech_dir, tech_level
        else:
            # 背离：标题必须说清，不能只写"看涨"然后目标价往下
            if sig_up and not mom_up:
                direction, d_level = "信号转强·趋势未跟", "up_weak"
            elif (not sig_up) and mom_up:
                direction, d_level = "趋势回暖·信号偏弱", "down_weak"
            else:
                direction, d_level = tech_dir, tech_level

        # 目标价方向和技术方向是否一致（给前端提示）
        target_conflict = (target_up != sig_up) if (target is not None) else False

        # 技术信号的分解（给用户看依据，来自 gen_signal 的 reason）
        factors = []
        r = df.iloc[-1]
        def _v(k):
            v = r.get(k)
            return None if v is None or v != v else float(v)
        if _v("rsi") is not None:
            rsi = _v("rsi")
            factors.append({"name": "RSI", "value": round(rsi, 1),
                            "state": "超买" if rsi > 70 else "超卖" if rsi < 30 else "中性",
                            "bias": -1 if rsi > 70 else 1 if rsi < 30 else 0})
        if _v("k") is not None and _v("d") is not None:
            factors.append({"name": "KDJ", "value": f"K{round(_v('k'),1)} D{round(_v('d'),1)}",
                            "state": "金叉" if _v("k") > _v("d") else "死叉",
                            "bias": 1 if _v("k") > _v("d") else -1})
        if _v("dif") is not None and _v("dea") is not None:
            factors.append({"name": "MACD", "value": f"{round(_v('dif'),2)}/{round(_v('dea'),2)}",
                            "state": "金叉状态" if _v("dif") > _v("dea") else "死叉状态",
                            "bias": 1 if _v("dif") > _v("dea") else -1})
        if _v("ma5") is not None and _v("ma20") is not None:
            factors.append({"name": "均线", "value": f"MA5 {round(_v('ma5'),2)} / MA20 {round(_v('ma20'),2)}",
                            "state": "多头排列" if _v("ma5") > _v("ma20") else "空头排列",
                            "bias": 1 if _v("ma5") > _v("ma20") else -1})
        if _v("vol_ratio") is not None:
            vr = _v("vol_ratio")
            factors.append({"name": "量能", "value": f"量比 {round(vr,2)}",
                            "state": "放量" if vr > 1.5 else "缩量" if vr < 0.7 else "平稳",
                            "bias": 0})

        ev = p.get("eval") or {}
        return jsonify({
            "ok": True, "code": code, "name": stock_name(code),
            "price": p["current"],
            "days": p["days"],
            "start_date": p["start_date"], "end_date": p["end_date"],
            "direction": direction, "direction_level": d_level,
            "score": score, "action": action, "reasons": reason,
            "factors": factors,
            "target": p["target"], "target_basis": f"动量外推（{p['days']} 个交易日）",
            "target_up": target_up, "target_conflict": target_conflict,
            "tech_direction": tech_dir, "tech_score": score,
            "band1": [p["lower"], p["upper"]],
            "band2": [p["lower2"], p["upper2"]],
            "vol": p["vol"],
            "momentum_trend": p["trend"],
            "consistency": consistency, "consistency_level": cons_level,
            "history": {
                "mape": (ev.get("summary", {}).get("momentum", {}) or {}).get("avg_mape"),
                "dir_rate": (ev.get("summary", {}).get("momentum", {}) or {}).get("dir_rate"),
                "samples": ev.get("segments"),
                "best": ev.get("best"),
            },
            "caveats": [
                "方向来自技术评分（RSI/KDJ/MACD/均线/量能），历史上方向准确率约 50%，仅作参考",
                "主力资金（超大单净流入）接口当前限流，量能因子用成交额/换手率替代",
                "目标价是外推结果，不是承诺；请优先看区间，再看点位",
            ],
            "note": p["note"],
        })
    except Exception as e:
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {str(e)[:220]}"})


# ---------------- 盲测体检报告（直接给结论，不用用户自己解读） ----------------
@app.route("/api/blindtest_report")
def api_blindtest_report():
    """一次跑多段盲测，输出：一句话结论 + 每段明细 + 方法排名。
    窗口预设：short(30/10) / mid(60/30) / long(120/30)
    """
    code, err = _one_code(request.args.get("code"))
    if err:
        return jsonify({"ok": False, "error": err})

    preset = request.args.get("window", "mid")
    presets = {"short": (30, 10), "mid": (60, 30), "long": (120, 30)}
    train, horizon = presets.get(preset, presets["mid"])
    try:
        train = max(20, min(int(request.args.get("train", train)), 250))
        horizon = max(5, min(int(request.args.get("horizon", horizon)), 120))
    except Exception:
        pass
    method = request.args.get("method", "momentum")
    segments = 6

    try:
        df = prepare(code)
        segs = []
        for i in range(1, segments + 1):
            try:
                r = bt.blind_test(df, train=train, horizon=horizon, segment=i)
            except ValueError:
                break
            if method not in r["methods"]:
                method = r["best_method"]
            m = r["methods"][method]
            # 训练段只回传尾部 25 个点，够画趋势
            segs.append({
                "seg": i,
                "window": f"{r['actual_dates'][0]} ~ {r['actual_dates'][-1]}",
                "base_date": r["base_date"],
                "base_price": r["base_price"],
                "actual_change": r["actual_change_pct"],
                "pred_change": round((m["pred"][-1] / r["base_price"] - 1) * 100, 2),
                "mape": m["score"]["mape"],
                "dir_hit": m["score"]["dir_hit"],
                "hist_prices": r["hist_prices"][-25:],
                "pred": m["pred"],
                "actual": r["actual_prices"],
            })
        if not segs:
            return jsonify({"ok": False, "error": "数据不足，无法做盲测"})

        # 各方法在全部段上的平均误差
        rank = []
        for k, label in bt.METHOD_LABELS.items():
            mapes, hits = [], []
            for i in range(1, len(segs) + 1):
                try:
                    rr = bt.blind_test(df, train=train, horizon=horizon, segment=i)
                except ValueError:
                    break
                if k in rr["methods"]:
                    mapes.append(rr["methods"][k]["score"]["mape"])
                    hits.append(1 if rr["methods"][k]["score"]["dir_hit"] else 0)
            if mapes:
                rank.append({
                    "key": k, "label": label,
                    "avg_mape": round(float(np.mean(mapes)), 2),
                    "dir_rate": round(float(np.mean(hits) * 100), 1),
                    "samples": len(mapes),
                })
        rank.sort(key=lambda x: x["avg_mape"])
        flat = next((x for x in rank if x["key"] == "flat"), None)

        # 结论
        cur = next((x for x in rank if x["key"] == method), rank[0])
        avg_mape = round(float(np.mean([s["mape"] for s in segs])), 2)
        dir_hits = sum(1 for s in segs if s["dir_hit"])
        n = len(segs)
        gap = None
        if flat:
            gap = round(cur["avg_mape"] - flat["avg_mape"], 2)

        if gap is None:
            level, verdict = "warn", "缺少「啥也不猜」这个对照，无法判断优劣"
        elif gap > 2:
            level, verdict = "bad", f"比「啥也不猜」差 {gap} 个百分点，方向判断不可用"
        elif gap > 0.5:
            level, verdict = "warn", f"比「啥也不猜」略差（差 {gap} 个百分点），参考价值有限"
        elif gap > -0.5:
            level, verdict = "warn", "与「啥也不猜」基本持平，别指望它给出超额信息"
        else:
            level, verdict = "good", f"比「啥也不猜」好 {abs(gap)} 个百分点，有一定参考价值"

        dir_rate = round(dir_hits / n * 100, 1)
        conclusion = {
            "avg_mape": avg_mape,
            "dir_hits": dir_hits, "segments": n, "dir_rate": dir_rate,
            "current_mape": cur["avg_mape"],
            "flat_mape": flat["avg_mape"] if flat else None,
            "gap": gap,
            "level": level,
            "verdict": verdict,
            "advice": ("建议：只把它当区间参考，不要用来判断方向"
                       if dir_rate < 60 else
                       "建议：方向有一定命中率，但仍需配合止损使用"),
        }

        return jsonify({
            "ok": True, "code": code, "name": stock_name(code),
            "train": train, "horizon": horizon, "method": method,
            "method_label": bt.METHOD_LABELS.get(method, method),
            "window_preset": preset,
            "conclusion": conclusion,
            "segments": segs,
            "methods_rank": rank,
            "note": f"已经考了 {n} 次试：每次用前面 {train} 天的历史来学，然后让它猜后面 {horizon} 天（考试时不给它看答案）",
        })
    except Exception as e:
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {str(e)[:220]}"})


# ---------------- 形态诊断（K线形态 + 六路信息交叉验证） ----------------
_MARKET_CACHE = {"at": 0, "df": None}


def market_df():
    """上证指数日线（形态验证用，缓存 10 分钟）"""
    now = time.time()
    if _MARKET_CACHE["df"] is not None and now - _MARKET_CACHE["at"] < 600:
        return _MARKET_CACHE["df"]
    try:
        import akshare as ak
        try:
            df = ak.index_zh_daily_sina(symbol="sh000001")
        except AttributeError:
            df = ak.stock_zh_index_daily(symbol="sh000001")
        if df is not None and len(df):
            df = df.rename(columns={"date": "date"})
            for c in ("close", "open", "high", "low"):
                if c in df.columns:
                    df[c] = df[c].astype(float)
            df["date"] = df["date"].astype(str).str.slice(0, 10)
            _MARKET_CACHE["df"] = df
            _MARKET_CACHE["at"] = now
            return df
    except Exception:
        pass
    return None


@app.route("/api/pattern")
def api_pattern():
    code, err = _one_code(request.args.get("code"))
    if err:
        return jsonify({"ok": False, "error": err})
    try:
        import pattern as pt
        df = prepare(code)
        # 主力资金（限流时传 None，验证会标"不可用"）
        fund = None
        try:
            fund = fd.main_fund(code)
        except Exception:
            fund = None
        try:
            mk = market_df()
        except Exception:
            mk = None

        r = pt.scan_patterns(df, market_df=mk, fund=fund)
        r["code"] = code
        r["name"] = stock_name(code)

        # 附带绘图用的 K 线（近 150 天）
        tail = df.tail(150)
        r["kline"] = [[round(float(x["open"]), 2), round(float(x["close"]), 2),
                       round(float(x["low"]), 2), round(float(x["high"]), 2)]
                      for _, x in tail.iterrows()]
        r["dates"] = [str(x)[:10] for x in tail["date"].tolist()]
        r["current"] = round(float(df["close"].iloc[-1]), 2)
        r["fund_available"] = bool(fund and fund.get("available"))
        return jsonify(r)
    except Exception as e:
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {str(e)[:220]}"})


# ---------------- 画线（智能自动 + 手动画） ----------------
@app.route("/api/drawlines")
def api_drawlines():
    code, err = _one_code(request.args.get("code"))
    if err:
        return jsonify({"ok": False, "error": err})
    try:
        lookback = max(60, min(int(request.args.get("lookback", 200)), 400))
    except Exception:
        lookback = 200
    try:
        import drawlines as dl
        df = prepare(code)
        r = dl.smart_lines(df, lookback=lookback)
        r["code"] = code
        r["name"] = stock_name(code)
        return jsonify(r)
    except Exception as e:
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {str(e)[:220]}"})


# ---------------- 股票总结（一页看完 + 可复制/下载） ----------------
@app.route("/api/summary")
def api_summary():
    code, err = _one_code(request.args.get("code"))
    if err:
        return jsonify({"ok": False, "error": err})
    try:
        import summary as sm
        import quant as quant_mod
        import pattern as pattern_mod

        df = prepare(code)
        # 同形态历史统计
        stats = None
        try:
            ps = mk.pattern_stats(df)
            if ps and ps.get("stats"):
                s5 = next((x for x in ps["stats"] if x.get("horizon") == 5), None)
                b5 = next((x for x in (ps.get("baseline") or []) if x.get("horizon") == 5), None)
                if s5 and b5:
                    stats = {"win_rate": s5.get("win_rate"), "baseline": b5.get("win_rate"),
                             "samples": ps.get("match_count") or s5.get("samples")}
        except Exception:
            stats = None

        try:
            mkdf = market_df()
        except Exception:
            mkdf = None

        r = sm.build_summary(code, stock_name(code), df, quant_mod, pattern_mod, fd,
                             market_df=mkdf, stats=stats)
        return jsonify(r)
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {str(e)[:220]}"})


# ---------------- 持仓台账 + 账户 ----------------
@app.route("/api/account", methods=["GET", "POST"])
def api_account():
    import positions as pos_mod
    if request.method == "GET":
        return jsonify({"ok": True, "account": pos_mod.get_account()})
    try:
        body = request.get_json(force=True, silent=True) or {}
        capital = body.get("capital")
        cash = body.get("cash")
        acc = pos_mod.set_account(
            capital=float(capital) if capital not in (None, "") else None,
            cash=float(cash) if cash not in (None, "") else None)
        return jsonify({"ok": True, "account": acc})
    except Exception as e:
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {str(e)[:160]}"})


@app.route("/api/positions/<code>", methods=["PUT", "DELETE"])
def api_position_item(code):
    """局部修改 / 删除一只持仓"""
    import positions as pos_mod
    code = _norm_code(code)
    if request.method == "DELETE":
        return jsonify({"ok": pos_mod.remove(code), "code": code})
    try:
        body = request.get_json(force=True, silent=True) or {}
        fields = {}
        for k in ("cost", "shares", "buy_date", "note", "name"):
            if k in body:
                fields[k] = body[k]
        if "cost" in fields and fields["cost"] is not None and float(fields["cost"]) <= 0:
            return jsonify({"ok": False, "error": "成本价必须大于 0"})
        if "shares" in fields and fields["shares"] is not None:
            sh = int(fields["shares"])
            if sh <= 0:
                return jsonify({"ok": False, "error": "股数必须大于 0"})
            if sh % 100 != 0:
                return jsonify({"ok": False, "error": "股数必须是 100 的整数倍"})
            fields["shares"] = sh
        if "cost" in fields and fields["cost"] is not None:
            fields["cost"] = float(fields["cost"])
        item = pos_mod.update_item(code, **fields)
        if item is None:
            return jsonify({"ok": False, "error": f"{code} 不在持仓里"})
        return jsonify({"ok": True, "item": item})
    except Exception as e:
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {str(e)[:160]}"})


@app.route("/api/positions/sell", methods=["POST"])
def api_position_sell():
    """卖出（部分/全部）：结算已实现盈亏，回款进可用资金"""
    import positions as pos_mod
    try:
        body = request.get_json(force=True, silent=True) or {}
        code = _norm_code(str(body.get("code") or ""))
        if not code:
            return jsonify({"ok": False, "error": "缺少 code"})
        price = float(body.get("price") or 0)
        shares = int(body.get("shares") or 0)
        if price <= 0:
            return jsonify({"ok": False, "error": "卖出价必须大于 0"})
        if shares <= 0:
            return jsonify({"ok": False, "error": "卖出股数必须大于 0"})
        r = pos_mod.sell(code, price, shares, body.get("sell_date") or "",
                         body.get("note") or "")
        return jsonify(r)
    except Exception as e:
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {str(e)[:160]}"})


@app.route("/api/positions/closed", methods=["GET", "DELETE"])
def api_position_closed():
    import positions as pos_mod
    if request.method == "DELETE":
        return jsonify({"ok": pos_mod.clear_closed()})
    return jsonify({"ok": True, "items": pos_mod.get_closed()})


@app.route("/api/positions", methods=["GET", "POST", "DELETE"])
def api_positions():
    import positions as pos_mod

    if request.method == "GET":
        return jsonify({"ok": True, "items": pos_mod.load()})

    if request.method == "DELETE":
        code = (request.args.get("code") or "").strip()
        if not code:
            return jsonify({"ok": False, "error": "缺少 code"})
        return jsonify({"ok": pos_mod.remove(code), "code": code})

    # POST：新增/更新
    try:
        body = request.get_json(force=True, silent=True) or {}
        code = str(body.get("code") or "").strip()
        if not code:
            return jsonify({"ok": False, "error": "缺少股票代码"})
        code = _norm_code(code)
        cost = float(body.get("cost") or 0)
        shares = int(body.get("shares") or 0)
        if cost <= 0 or shares <= 0:
            return jsonify({"ok": False, "error": "成本价和股数必须大于 0"})
        if shares % 100 != 0:
            return jsonify({"ok": False, "error": "A股一次至少 100 股，股数必须是 100 的整数倍"})
        name = body.get("name") or stock_name(code)
        item = pos_mod.upsert(code, cost, shares, name=name,
                              buy_date=body.get("buy_date") or "",
                              note=body.get("note") or "")
        return jsonify({"ok": True, "item": item})
    except Exception as e:
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {str(e)[:160]}"})


@app.route("/api/positions/report")
def api_positions_report():
    """每只持仓都拉实时数据算盈亏和建议 —— 并发拉，避免串行等待"""
    import positions as pos_mod
    import summary as sm
    import quant as quant_mod
    import pattern as pattern_mod

    raw = pos_mod.load_items()
    if not raw:
        return jsonify({"ok": True, "count": 0, "items": [],
                        "note": "还没有登记持仓，先在下面添加"})

    def build(p):
        code = p["code"]
        out = {"code": code, "name": p.get("name") or code,
               "cost": p.get("cost"), "shares": p.get("shares"),
               "buy_date": p.get("buy_date"), "note": p.get("note", "")}
        try:
            df = prepare(code)
            last = float(df["close"].iloc[-1])
            prev = float(df["close"].iloc[-2]) if len(df) > 1 else last
            quote = {"price": last, "pct": round((last / prev - 1) * 100, 2),
                     "date": str(df["date"].iloc[-1])[:10]}
        except Exception as e:
            return {**out, "ok": False, "error": f"取不到行情：{str(e)[:80]}"}

        # 交易计划（止损/目标）
        plan = None
        try:
            plan = {
                "ok": True,
                "stop": {"price": None},
                "primary_target": {"price": None},
            }
            pl = quant_mod.trade_plan(df, 100000, 2.0)
            plan["stop"]["price"] = pl["stop"]["price"]
            plan["primary_target"]["price"] = pl["primary_target"]["price"]
            plan["primary_target"]["name"] = pl["primary_target"]["name"]
        except Exception:
            plan = None

        # 技术指标
        analysis = None
        try:
            d2 = quant_mod.compute_indicators(df.copy())
            r = d2.iloc[-1]
            analysis = {
                "indicators": {
                    "j": _f(r.get("j")), "rsi": _f(r.get("rsi")),
                    "ma20": _f(r.get("ma20")), "ma60": _f(r.get("ma60")),
                    "close": _f(r.get("close")),
                },
                "levels": quant_mod.key_levels(df),
            }
        except Exception:
            analysis = None

        # 评级（复用 summary 的六维打分）
        summary = None
        try:
            stats = None
            try:
                ps = mk.pattern_stats(df)
                if ps and ps.get("stats"):
                    s5 = next((x for x in ps["stats"] if x.get("horizon") == 5), None)
                    b5 = next((x for x in (ps.get("baseline") or []) if x.get("horizon") == 5), None)
                    if s5 and b5:
                        stats = {"win_rate": s5.get("win_rate"), "baseline": b5.get("win_rate"),
                                 "samples": ps.get("match_count") or s5.get("samples")}
            except Exception:
                pass
            sr = sm.build_summary(code, out["name"], df, quant_mod, pattern_mod, fd,
                                  market_df=None, stats=stats)
            summary = {"ok": True, "level": sr["level"], "rating": sr["rating"],
                       "score": sr["score"], "headline": sr["headline"],
                       "dims": sr["dims"]}
        except Exception:
            summary = None

        item = pos_mod.calc_item(p, quote, plan, analysis, summary)
        if summary:
            item["dims"] = summary.get("dims", [])
        return item

    try:
        with ThreadPoolExecutor(max_workers=min(4, len(raw))) as ex:
            items = list(ex.map(build, raw))
    except Exception as e:
        return jsonify({"ok": False, "error": f"并发组装失败：{str(e)[:160]}"})

    agg = pos_mod.aggregate(items, account=pos_mod.get_account(),
                            closed=pos_mod.get_closed())
    agg["ok"] = True
    return jsonify(agg)


def _f(v, nd=2):
    try:
        if v is None or (isinstance(v, float) and np.isnan(v)):
            return None
        return round(float(v), nd)
    except Exception:
        return None


@app.route("/api/positions/monitor")
def api_positions_monitor():
    """每日盯盘清单 + 评级变化（复用 report 的数据）"""
    import positions as pos_mod
    import monitor as mon
    try:
        rep = api_positions_report().get_json()
        if not rep.get("ok"):
            return jsonify(rep)
        items = rep.get("items", [])
        acc = rep.get("account", {})
        check = mon.daily_check(items, acc)
        try:
            changes = mon.snapshot_ratings(items)
        except Exception:
            changes = []
        check["rating_changes"] = changes
        check["ok"] = True
        return jsonify(check)
    except Exception as e:
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"})


@app.route("/api/positions/review")
def api_positions_review():
    """决策复盘：平仓统计 + 评级快照历史"""
    import positions as pos_mod
    import monitor as mon
    try:
        closed = pos_mod.get_closed()
        rv = mon.review_closed(closed)
        rv["ok"] = True
        rv["closed"] = sorted(closed, key=lambda x: x.get("sell_date") or "", reverse=True)[:40]
        rv["ratings"] = mon.rating_history(limit=30)
        return jsonify(rv)
    except Exception as e:
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"})


# ---------------- 筹码分布 / 网格 / 通达信 ----------------
@app.route("/api/cyq")
def api_cyq():
    code, err = _one_code(request.args.get("code"))
    if err:
        return jsonify({"ok": False, "error": err})
    try:
        import cyq
        df = prepare(code)
        try:
            lookback = max(60, min(int(request.args.get("lookback", 500)), 1200))
        except Exception:
            lookback = 500
        r = cyq.compute_chips(df, lookback=lookback)
        if r.get("ok"):
            r["zones"] = cyq.cost_zones(r)
        r["code"] = code
        r["name"] = stock_name(code)
        return jsonify(r)
    except Exception as e:
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"})


@app.route("/api/grid")
def api_grid():
    code, err = _one_code(request.args.get("code"))
    if err:
        return jsonify({"ok": False, "error": err})
    try:
        import grid as g
        df = prepare(code)

        # 参数：不传就用推荐值
        sug = g.suggest(df, capital=float(request.args.get("capital", 100000)),
                        grids=int(request.args.get("count", 8)))
        days = int(request.args.get("days", 250))
        mode = request.args.get("mode", "pct")
        base = float(request.args.get("base") or sug["base"])
        step = float(request.args.get("step") or sug["step_pct"])
        count = int(request.args.get("count") or sug["count"])
        shares = int(request.args.get("shares") or sug["shares_per_grid"])
        atr = float(request.args.get("atr") or sug["atr"])

        d = df.tail(days).reset_index(drop=True)
        r = g.backtest_grid(d, base=base, step_pct=step, count=count,
                            shares_per_grid=shares, mode=mode, atr=atr,
                            init_position=int(request.args.get("init_position", 0)))
        r["suggest"] = sug
        r["code"] = code
        r["name"] = stock_name(code)
        r["current"] = round(float(df["close"].iloc[-1]), 2)
        return jsonify(r)
    except Exception as e:
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"})


@app.route("/api/tdx_status")
def api_tdx_status():
    try:
        import tdx
        st = tdx.status()
        st["ok"] = True
        return jsonify(st)
    except Exception as e:
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {str(e)[:160]}"})


@app.route("/api/sources")
def api_sources():
    """数据源状态：每个源是否可用、最近用哪个"""
    out = {"ok": True, "sources": []}
    try:
        import tdx
        st = tdx.status()
        out["sources"].append({
            "name": "通达信本地", "key": "tdx_local",
            "available": st.get("available"),
            "detail": (f"已找到 {len(st.get('homes', []))} 处安装，"
                       f"共 {sum(st.get('markets', {}).values())} 个 .day 文件"
                       if st.get("available") else "本机未安装通达信（不影响使用）"),
            "note": "离线、不复权",
        })
    except Exception as e:
        out["sources"].append({"name": "通达信本地", "key": "tdx_local",
                               "available": False, "detail": str(e)[:60]})
    out["sources"] += [
        {"name": "腾讯", "key": "tencent", "available": True,
         "detail": "主源，唯一带换手率（CYQ 依赖）", "note": "前复权"},
        {"name": "新浪", "key": "sina", "available": True,
         "detail": "次选，稳定但无换手率", "note": "前复权"},
        {"name": "东方财富", "key": "em", "available": bool(em_available()),
         "detail": "备源，push2 接口常限流（已熔断保护）", "note": "前复权"},
    ]
    return jsonify(out)


# ---------------- 工具箱：公式 / 条件选股 / 人气 / 形态表 ----------------
@app.route("/api/formula/examples")
def api_formula_examples():
    import formula as F
    return jsonify({"ok": True, "examples": F.FORMULA_EXAMPLES,
                    "vars": list(F.VARS.keys())})


@app.route("/api/formula/eval", methods=["POST"])
def api_formula_eval():
    """对单只票求值，给出历史命中情况"""
    import formula as F
    try:
        body = request.get_json(force=True, silent=True) or {}
        code = _norm_code(str(body.get("code") or ""))
        expr = str(body.get("expr") or "").strip()
        if not code or not expr:
            return jsonify({"ok": False, "error": "需要 code 和 expr"})
        df = prepare(code)
        r = F.evaluate(df, expr)
        r["code"] = code
        r["name"] = stock_name(code)
        return jsonify(r)
    except Exception as e:
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {str(e)[:180]}"})


@app.route("/api/formula/scan", methods=["POST"])
def api_formula_scan():
    """批量扫描：对股票池跑公式，返回命中的"""
    import formula as F
    try:
        body = request.get_json(force=True, silent=True) or {}
        expr = str(body.get("expr") or "").strip()
        codes = body.get("codes") or []
        limit = int(body.get("limit") or 40)
        if not expr:
            return jsonify({"ok": False, "error": "需要 expr"})
        if not codes:
            # 没给池子就用自选股 + 核心池
            codes = [x.get("code") for x in (get_watch_codes() or [])]
            if not codes:
                from config import CORE_POOL
                codes = list(CORE_POOL)[:50]

        def provider(c):
            try:
                return prepare(c)
            except Exception:
                return None

        r = F.scan(provider, codes, expr, max_n=limit)
        r["pool_size"] = len(codes)
        return jsonify(r)
    except Exception as e:
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {str(e)[:180]}"})


def get_watch_codes():
    """服务端没有自选股数据（在前端 localStorage），返回空让调用方用核心池"""
    return []


@app.route("/api/screener/fields")
def api_screener_fields():
    import screener as SC
    return jsonify(SC.fields())


@app.route("/api/screener", methods=["POST"])
def api_screener_run():
    import screener as SC
    try:
        body = request.get_json(force=True, silent=True) or {}
        criteria = body.get("criteria") or {}
        tech = body.get("tech") or None
        limit = int(body.get("limit") or 100)

        def provider(c):
            try:
                return prepare(c)
            except Exception:
                return None

        r = SC.screen(criteria=criteria, limit=limit, tech=tech,
                      tech_pool=int(body.get("tech_pool") or 80),
                      df_provider=provider if tech else None)
        return jsonify(r)
    except Exception as e:
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {str(e)[:180]}"})


@app.route("/api/sentiment/follow")
def api_sentiment_follow():
    import sentiment as S
    try:
        top = int(request.args.get("top", 50))
        return jsonify(S.follow_board(top=top))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:180]})


@app.route("/api/sentiment/stock")
def api_sentiment_stock():
    import sentiment as S
    code, err = _one_code(request.args.get("code"))
    if err:
        return jsonify({"ok": False, "error": err})
    try:
        r = S.stock_sentiment(code)
        r["name"] = stock_name(code)
        return jsonify(r)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:180]})


@app.route("/api/sentiment/comment")
def api_sentiment_comment():
    import sentiment as S
    try:
        return jsonify(S.comment_board())
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:180]})


@app.route("/api/candlestick/list")
def api_candlestick_list():
    """39 种 K 线形态清单 + 单只票当前命中"""
    import candlestick as CS
    code, err = _one_code(request.args.get("code"))
    items = [{"key": k, "name": n, "bias": b, "max_freq": round(m * 100, 1)}
             for k, n, b, m in CS.MEANINGFUL]
    out = {"ok": True, "count": len(items), "items": items,
           "noisy": list(CS.NOISY.values())}
    if not err:
        try:
            df = prepare(code)
            r = CS.detect_candlesticks(df, recent_days=30)
            out["scan"] = r
            out["code"] = code
            out["name"] = stock_name(code)
        except Exception as e:
            out["scan_error"] = str(e)[:120]
    return jsonify(out)


# ---------------- 消息面 / 多空辩论 / 推送 ----------------
@app.route("/api/news")
def api_news():
    code, err = _one_code(request.args.get("code"))
    if err:
        return jsonify({"ok": False, "error": err})
    try:
        import news as N
        r = N.news_digest(code)
        r["name"] = stock_name(code)
        return jsonify(r)
    except Exception as e:
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {str(e)[:180]}"})


@app.route("/api/debate")
def api_debate():
    """多空辩论：把各维度的证据汇总成看多/看空两方，加权裁决"""
    import debate as D
    import summary as sm
    import quant as quant_mod
    import pattern as pattern_mod
    import news as N

    code, err = _one_code(request.args.get("code"))
    if err:
        return jsonify({"ok": False, "error": err})
    try:
        df = prepare(code)
        name = stock_name(code)

        # 六维打分
        summary = None
        try:
            stats = None
            try:
                ps = mk.pattern_stats(df)
                if ps and ps.get("stats"):
                    s5 = next((x for x in ps["stats"] if x.get("horizon") == 5), None)
                    b5 = next((x for x in (ps.get("baseline") or []) if x.get("horizon") == 5), None)
                    if s5 and b5:
                        stats = {"win_rate": s5.get("win_rate"), "baseline": b5.get("win_rate"),
                                 "samples": ps.get("match_count") or s5.get("samples")}
            except Exception:
                pass
            sr = sm.build_summary(code, name, df, quant_mod, pattern_mod, fd,
                                  market_df=None, stats=stats)
            summary = {"name": name, "level": sr["level"], "rating": sr["rating"],
                       "score": sr["score"], "dims": sr["dims"]}
        except Exception:
            summary = None

        # 形态
        pattern = None
        try:
            pattern = pattern_mod.scan_patterns(df)
        except Exception:
            pass

        # K线形态
        cs = None
        try:
            import candlestick as CS
            cs = CS.detect_candlesticks(df)
        except Exception:
            pass

        # 筹码
        cyq = None
        try:
            import cyq as CY
            cyq = CY.compute_chips(df, lookback=500)
        except Exception:
            pass

        # 消息面
        nd = None
        try:
            nd = N.news_digest(code)
        except Exception:
            pass

        # 人气
        senti = None
        try:
            import sentiment as S
            senti = S.stock_sentiment(code)
        except Exception:
            pass

        # 交易计划
        plan = None
        try:
            pl = quant_mod.trade_plan(df, 100000, 2.0)
            plan = {"ok": True, "rr": pl.get("rr"),
                    "stop": pl.get("stop"), "primary_target": pl.get("primary_target")}
        except Exception:
            pass

        r = D.run_all(code, summary=summary, pattern=pattern, candlestick=cs,
                      cyq=cyq, news_digest=nd, sentiment=senti, plan=plan)
        r["name"] = name
        r["score_summary"] = summary
        return jsonify(r)
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"})


@app.route("/api/notify/status")
def api_notify_status():
    import notify as NT
    return jsonify(NT.status())


@app.route("/api/notify/config", methods=["POST"])
def api_notify_config():
    import notify as NT
    try:
        b = request.get_json(force=True, silent=True) or {}
        return jsonify(NT.save_cfg(
            b.get("channel", "email"),
            b.get("webhook", ""), b.get("secret", ""),
            smtp_user=b.get("smtp_user"), smtp_pass=b.get("smtp_pass"),
            to=b.get("to"), smtp_host=b.get("smtp_host")))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:160]})


@app.route("/api/notify/test", methods=["POST"])
def api_notify_test():
    import notify as NT
    try:
        return jsonify(NT.test())
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:160]})


@app.route("/api/notify/daily", methods=["POST"])
def api_notify_daily():
    """立即推送今日持仓日报"""
    import notify as NT
    try:
        rep = api_positions_report().get_json()
        if not rep.get("ok"):
            return jsonify(rep)
        try:
            chk = api_positions_monitor().get_json()
        except Exception:
            chk = None
        text = NT.build_daily_report(rep, chk)
        r = NT.send(f"持仓日报 {__import__('time').strftime('%m-%d')}", text)
        r["preview"] = text
        return jsonify(r)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:160]})


# ---------------- 筹码集中度（股东户数 + 机构调研） ----------------
@app.route("/api/holders")
def api_holders():
    code, err = _one_code(request.args.get("code"))
    if err:
        return jsonify({"ok": False, "error": err})
    try:
        import holders as H
        r = H.chip_concentration(code)
        r["name"] = stock_name(code)
        return jsonify(r)
    except Exception as e:
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {str(e)[:180]}"})


@app.route("/api/holders/board")
def api_holders_board():
    try:
        import holders as H
        sort = request.args.get("sort", "concentrate")
        limit = int(request.args.get("limit", 40))
        return jsonify(H.gdhs_board(sort=sort, limit=limit))
    except Exception as e:
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {str(e)[:180]}"})


@app.route("/api/holders/jgdy")
def api_holders_jgdy():
    try:
        import holders as H
        days = int(request.args.get("days", 15))
        return jsonify(H.jgdy_recent(days=days))
    except Exception as e:
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {str(e)[:180]}"})


# ---------------- 定时推送（Windows 任务计划） ----------------
TASK_NAME = "A股量化日报"


@app.route("/api/notify/schedule")
def api_notify_schedule_status():
    """查定时任务是否已注册"""
    import subprocess
    try:
        r = subprocess.run(["schtasks", "/Query", "/TN", TASK_NAME, "/FO", "LIST"],
                           capture_output=True, text=True, timeout=10,
                           encoding="gbk", errors="ignore")
        if r.returncode == 0:
            info = {}
            for line in (r.stdout or "").splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    info[k.strip()] = v.strip()
            return jsonify({"ok": True, "registered": True, "task": TASK_NAME,
                            "next_run": info.get("下次运行时间") or info.get("Next Run Time"),
                            "status": info.get("状态") or info.get("Status"),
                            "log": _tail_log()})
        return jsonify({"ok": True, "registered": False, "task": TASK_NAME, "log": _tail_log()})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:160]})


def _tail_log(n: int = 12) -> list:
    p = (__import__("pathlib").Path(__file__).parent) / "daily_push.log"
    if not p.exists():
        return []
    try:
        lines = p.read_text(encoding="utf-8", errors="ignore").splitlines()
        return lines[-n:]
    except Exception:
        return []


@app.route("/api/notify/schedule", methods=["POST"])
def api_notify_schedule_create():
    """注册每日定时推送"""
    import subprocess
    from pathlib import Path as _P
    try:
        b = request.get_json(force=True, silent=True) or {}
        hh = int(b.get("hour", 9))
        mm = int(b.get("minute", 0))
        if not (0 <= hh <= 23 and 0 <= mm <= 59):
            return jsonify({"ok": False, "error": "时间不合法"})

        base = _P(__file__).parent
        script = base / "daily_push.py"
        if not script.exists():
            return jsonify({"ok": False, "error": "找不到 daily_push.py"})

        # 找 pythonw（无窗口）
        pyw = sys.executable.replace("python.exe", "pythonw.exe")
        if not _P(pyw).exists():
            pyw = sys.executable

        cmd = f'"{pyw}" "{script}"'
        t = f"{hh:02d}:{mm:02d}"
        r = subprocess.run(
            ["schtasks", "/Create", "/TN", TASK_NAME, "/TR", cmd,
             "/SC", "DAILY", "/ST", t, "/F"],
            capture_output=True, text=True, timeout=20,
            encoding="gbk", errors="ignore")
        if r.returncode == 0:
            return jsonify({"ok": True, "time": t, "cmd": cmd,
                            "msg": f"已注册：每天 {t} 自动推送（{TASK_NAME}）"})
        return jsonify({"ok": False, "error": (r.stdout or r.stderr or "创建失败")[:200]})
    except Exception as e:
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {str(e)[:180]}"})


@app.route("/api/notify/schedule", methods=["DELETE"])
def api_notify_schedule_delete():
    import subprocess
    try:
        r = subprocess.run(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"],
                           capture_output=True, text=True, timeout=15,
                           encoding="gbk", errors="ignore")
        return jsonify({"ok": r.returncode == 0,
                        "msg": "已取消定时推送" if r.returncode == 0 else (r.stderr or "")[:160]})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:160]})




# ---------------- 关键位提醒 ----------------
@app.route("/api/alerts")
def api_alerts():
    """检查所有持仓是否触及关键位（止损/减仓/压力）"""
    import alerts as AL
    import quant as quant_mod

    def provider(code):
        df = prepare(code)
        lv = quant_mod.key_levels(df) or {}
        # 止损/目标在 trade_plan 里；压力/支撑在 key_levels 里
        plan = {}
        try:
            plan = quant_mod.trade_plan(df, 100000, 2.0) or {}
        except Exception:
            pass
        res = (lv.get("resistance") or [{}])
        sup = (lv.get("support") or [{}])
        levels = {
            "stop": (plan.get("stop") or {}).get("price"),
            "reduce": (plan.get("primary_target") or {}).get("price"),
            "pressure": res[0].get("price") if res else None,
            "support": sup[0].get("price") if sup else None,
        }
        rating = ""
        try:
            sc, act, _ = quant_mod.gen_signal(df)
            rating = act
        except Exception:
            pass
        return df, levels, rating

    try:
        r = AL.check_all(provider)
        r["markdown"] = AL.to_markdown(r)
        return jsonify(r)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:200]})




# ---------------- 板块联动 ----------------
@app.route("/api/sector/board")
def api_sector_board():
    import sector as S
    try:
        return jsonify(S.board_rank())
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:180]})


@app.route("/api/sector/list")
def api_sector_list():
    import sector as S
    try:
        return jsonify(S.sector_list())
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:180]})


@app.route("/api/sector/stocks")
def api_sector_stocks():
    import sector as S
    label = (request.args.get("label") or "").strip()
    if not label:
        return jsonify({"ok": False, "error": "需要 label 参数"})
    try:
        return jsonify(S.sector_stocks(label))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:180]})


@app.route("/api/sector/stock")
def api_sector_stock():
    import sector as S
    code, err = _one_code(request.args.get("code"))
    if err:
        return jsonify({"ok": False, "error": err})
    try:
        r = S.context(code)
        r["name"] = stock_name(code)
        return jsonify(r)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:180]})


# ---------------- 资金面 ----------------
@app.route("/api/capital/northbound")
def api_cap_north():
    import capital as C
    try:
        return jsonify(C.northbound())
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:180]})


@app.route("/api/capital/margin")
def api_cap_margin():
    import capital as C
    try:
        return jsonify(C.margin())
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:180]})


@app.route("/api/capital/blocks")
def api_cap_blocks():
    import capital as C
    code = request.args.get("code")
    if code:
        code, err = _one_code(code)
        if err:
            return jsonify({"ok": False, "error": err})
    try:
        return jsonify(C.block_trade(code=code, days=int(request.args.get("days", 30))))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:180]})


@app.route("/api/capital/all")
def api_cap_all():
    import capital as C
    code = request.args.get("code")
    if code:
        code, _ = _one_code(code)
    try:
        return jsonify(C.summary(code))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:180]})


# ---------------- 公司行为 ----------------
@app.route("/api/corporate/unlock")
def api_corp_unlock():
    import corporate as CO
    code, err = _one_code(request.args.get("code"))
    if err:
        return jsonify({"ok": False, "error": err})
    try:
        r = CO.unlock(code)
        r["name"] = stock_name(code)
        return jsonify(r)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:180]})


@app.route("/api/corporate/calendar")
def api_corp_calendar():
    import corporate as CO
    try:
        return jsonify(CO.unlock_calendar(days=int(request.args.get("days", 60))))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:180]})


@app.route("/api/corporate/sharechange")
def api_corp_sharechange():
    import corporate as CO
    code, err = _one_code(request.args.get("code"))
    if err:
        return jsonify({"ok": False, "error": err})
    try:
        return jsonify(CO.share_change(code))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:180]})


# ---------------- 持仓相关性 ----------------
@app.route("/api/correlation")
def api_correlation():
    import portfolio_extra as PE
    import positions as pos_mod

    codes = request.args.get("codes")
    if codes:
        code_list = [c.strip() for c in codes.split(",") if c.strip()]
    else:
        code_list = [x.get("code") for x in pos_mod.load_items()]

    def prov(c):
        return prepare(c)

    try:
        return jsonify(PE.correlation(code_list, df_provider=prov))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:180]})


# ---------------- 交易日志 ----------------
@app.route("/api/journal", methods=["GET"])
def api_journal_list():
    import portfolio_extra as PE
    code = request.args.get("code")
    try:
        return jsonify(PE.journal_list(code=code, limit=int(request.args.get("limit", 100))))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:180]})


@app.route("/api/journal", methods=["POST"])
def api_journal_add():
    import portfolio_extra as PE
    try:
        b = request.get_json(force=True, silent=True) or {}
        code, err = _one_code(b.get("code"))
        if err:
            return jsonify({"ok": False, "error": err})
        return jsonify(PE.journal_add(
            code=code,
            action=b.get("action", "买入"),
            price=float(b["price"]) if b.get("price") not in (None, "") else None,
            shares=int(float(b["shares"])) if b.get("shares") not in (None, "") else None,
            reason=b.get("reason", ""),
            mood=b.get("mood", ""),
            date=b.get("date"),
        ))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:180]})


@app.route("/api/journal/<int:entry_id>", methods=["DELETE"])
def api_journal_delete(entry_id):
    import portfolio_extra as PE
    try:
        return jsonify(PE.journal_delete(entry_id))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:180]})


# ---------------- CSV 导入 / Excel 导出 ----------------
@app.route("/api/import/csv", methods=["POST"])
def api_import_csv():
    """解析 CSV 内容（不直接写库，先给用户核对）"""
    import portfolio_extra as PE
    try:
        b = request.get_json(force=True, silent=True) or {}
        text = b.get("text") or ""
        return jsonify(PE.parse_positions_csv(text))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:180]})


@app.route("/api/export/excel")
def api_export_excel():
    import portfolio_extra as PE
    try:
        rep = api_positions_report().get_json()
        try:
            jr = PE.journal_list(limit=500)
        except Exception:
            jr = None
        data, fname = PE.export_excel(rep, jr)
        if data is None:
            return jsonify({"ok": False, "error": fname})
        from flask import send_file
        import io as _io
        return send_file(_io.BytesIO(data), as_attachment=True, download_name=fname,
                         mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:180]})




# ---------------- 雪球（需登录 cookie） ----------------
@app.route("/api/xueqiu/status")
def api_xq_status():
    import xueqiu as X
    try:
        return jsonify(X.status())
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:160]})


@app.route("/api/xueqiu/quote")
def api_xq_quote():
    import xueqiu as X
    codes = request.args.get("codes", "")
    code_list = [c.strip() for c in codes.split(",") if c.strip()]
    if not code_list:
        code, err = _one_code(request.args.get("code"))
        if err:
            return jsonify({"ok": False, "error": err})
        code_list = [code]
    try:
        return jsonify(X.quote(code_list))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:160]})


@app.route("/api/xueqiu/kline")
def api_xq_kline():
    import xueqiu as X
    code, err = _one_code(request.args.get("code"))
    if err:
        return jsonify({"ok": False, "error": err})
    try:
        return jsonify(X.kline(code, days=int(request.args.get("days", 250))))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:160]})


@app.route("/api/xueqiu/watchlist")
def api_xq_watchlist():
    import xueqiu as X
    try:
        return jsonify(X.watchlist())
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:160]})


@app.route("/api/xueqiu/hot")
def api_xq_hot():
    import xueqiu as X
    try:
        return jsonify(X.hot_stocks())
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:160]})




# ---------------- 财报日历 ----------------
@app.route("/api/calendar/fin")
def api_cal_fin():
    """持仓/自选股的财报披露计划"""
    import calendar_fin as CF
    import positions as pos_mod

    codes = request.args.get("codes")
    if codes:
        code_list = [c.strip() for c in codes.split(",") if c.strip()]
    else:
        code_list = [x.get("code") for x in pos_mod.load_items()]
    try:
        return jsonify(CF.for_stocks(code_list))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:180]})


@app.route("/api/calendar/upcoming")
def api_cal_upcoming():
    import calendar_fin as CF
    try:
        return jsonify(CF.upcoming(days=int(request.args.get("days", 60))))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:180]})


@app.route("/api/calendar/performance")
def api_cal_perf():
    import calendar_fin as CF
    try:
        r = CF.performance(request.args.get("date", "20260930"))
        # by_code 太大，只返回统计
        if r.get("by_code"):
            byc = r.pop("by_code")
            r["sample"] = dict(list(byc.items())[:5])
        return jsonify(r)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:180]})


# ---------------- 决策复盘 ----------------
@app.route("/api/review")
def api_review():
    import portfolio_extra as PE

    def prov(c):
        return prepare(c)

    try:
        return jsonify(PE.review_journal(df_provider=prov))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:180]})




# ---------------- 金融知识库 ----------------




@app.route("/api/knowledge/beginner")
def api_kb_beginner():
    import knowledge as KB
    try:
        return jsonify(KB.beginner())
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:200]})


@app.route("/api/knowledge/about")
def api_kb_about():
    import knowledge as KB
    try:
        return jsonify(KB.about())
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:200]})


@app.route("/api/knowledge/overview")
def api_kb_overview():
    import knowledge as KB
    try:
        return jsonify(KB.overview())
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:160]})


@app.route("/api/knowledge/quotes")
def api_kb_quotes():
    import knowledge as KB
    try:
        return jsonify(KB.quotes(who=request.args.get("who"),
                                 tag=request.args.get("tag")))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:160]})


@app.route("/api/knowledge/daily")
def api_kb_daily():
    import knowledge as KB
    try:
        return jsonify(KB.daily_quote())
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:160]})


@app.route("/api/knowledge/strategies")
def api_kb_strategies():
    import knowledge as KB
    try:
        return jsonify(KB.strategies(q=request.args.get("q"),
                                     type_=request.args.get("type")))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:160]})


@app.route("/api/knowledge/terms")
def api_kb_terms():
    import knowledge as KB
    try:
        return jsonify(KB.terms(q=request.args.get("q"),
                                cat=request.args.get("cat")))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:160]})


@app.route("/api/knowledge/sites")
def api_kb_sites():
    import knowledge as KB
    try:
        return jsonify(KB.sites(cat=request.args.get("cat")))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:160]})




# ---------------- 数据源健康 ----------------
@app.route("/api/health/sources")
def api_health_sources():
    import health as H
    try:
        return jsonify(H.check_all(force=request.args.get("force") == "1"))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:200]})


# ---------------- 持仓成本统计 ----------------
@app.route("/api/cost/summary")
def api_cost_summary():
    import cost as C
    try:
        return jsonify(C.summary())
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:200]})


@app.route("/api/cost/calc")
def api_cost_calc():
    """单笔费用计算器"""
    import cost as C
    try:
        amt = float(request.args.get("amount", 0))
        side = request.args.get("side", "buy")
        return jsonify({"ok": True, **C._fee(amt, side)})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:160]})




# ---------------- AI 助手 ----------------


@app.route("/api/ai/memory", methods=["GET", "POST", "DELETE"])
def api_ai_memory():
    import ai as AI
    try:
        if request.method == "GET":
            return jsonify(AI.memory_list())
        if request.method == "POST":
            d = request.get_json(silent=True) or {}
            return jsonify(AI.add_memory(d.get("text")))
        idx = int(request.args.get("idx", -1))
        return jsonify(AI.del_memory(idx))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:200]})


@app.route("/api/ai/context")
def api_ai_context():
    """看 AI 现在知道的背景"""
    import ai as AI
    try:
        return jsonify({"ok": True, "context": AI.build_context()})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:200]})


@app.route("/api/ai/status")
def api_ai_status():
    import ai as AI
    try:
        return jsonify(AI.status())
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:200]})


@app.route("/api/ai/config", methods=["POST", "GET"])
def api_ai_config():
    import ai as AI
    if request.method == "GET":
        return jsonify(AI.status())
    d = request.get_json(silent=True) or {}
    try:
        return jsonify(AI.save_cfg(
            provider=d.get("provider"),
            api_key=d.get("api_key"),
            model=d.get("model"),
            base=d.get("base"),
        ))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:200]})


@app.route("/api/ai/chat", methods=["POST"])
def api_ai_chat():
    import ai as AI
    d = request.get_json(silent=True) or {}
    msg = (d.get("message") or "").strip()
    if not msg:
        return jsonify({"ok": False, "error": "空消息"})
    try:
        return jsonify(AI.chat(msg))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:300]})


@app.route("/api/ai/history")
def api_ai_history():
    import ai as AI
    try:
        return jsonify({"ok": True, "messages": AI._load_hist()})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:160]})


@app.route("/api/ai/clear", methods=["POST"])
def api_ai_clear():
    import ai as AI
    return jsonify(AI.clear_history())




# ---------------- 交易纪律 ----------------
@app.route("/api/discipline")
def api_discipline():
    import discipline as D
    try:
        return jsonify(D.check())
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:250]})




@app.route("/api/discipline/chapters")
def api_disc_chapters():
    import discipline as D
    try:
        return jsonify(D.chapters())
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:200]})

@app.route("/api/discipline/rules")
def api_discipline_rules():
    """只看铁律清单，不做判定"""
    import discipline as D
    return jsonify({"ok": True, "rules": D.RULES, "cats": D.CATS})




# ---------------- 公告 / 回购 ----------------
@app.route("/api/notice")
def api_notice():
    import notice as NT
    code, err = _one_code(request.args.get("code"))
    if err:
        return jsonify({"ok": False, "error": err})
    try:
        r = NT.fetch(code, limit=int(request.args.get("limit", 200)))
        cat = request.args.get("cat")
        if cat and r.get("ok"):
            r["items"] = [x for x in r["items"] if cat in (x.get("cat") or [])]
            r["count"] = len(r["items"])
        return jsonify(r)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:200]})


@app.route("/api/repurchase")
def api_repurchase():
    import notice as NT
    code, err = _one_code(request.args.get("code"))
    if err:
        return jsonify({"ok": False, "error": err})
    try:
        return jsonify(NT.repurchase(code))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:200]})




# ---------------- 人生 K 线 ----------------
@app.route("/api/life")
def api_life():
    import life as L
    try:
        return jsonify(L.kline())
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:250]})


@app.route("/api/life/events", methods=["GET", "POST", "DELETE"])
def api_life_events():
    import life as L
    try:
        if request.method == "GET":
            return jsonify(L.list_events())
        if request.method == "POST":
            d = request.get_json(silent=True) or {}
            return jsonify(L.add_event(
                d.get("date"), d.get("title"), d.get("change", 0),
                d.get("icon", ""), d.get("note", "")))
        idx = int(request.args.get("idx", -1))
        return jsonify(L.del_event(idx))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:250]})






@app.route("/api/sizing")
def api_sizing():
    """仓位计算器：按纪律算最多能买几股"""
    import sizing as SZ

    def _f(name, default=None):
        v = request.args.get(name)
        if v is None or v == "":
            return default
        try:
            return float(v)
        except Exception:
            return default

    capital = _f("capital")
    price = _f("price")
    stop = _f("stop")

    # 不填资金就自己算总资产 = 现金 + 持仓市值（拿不到现价用成本）
    if capital is None:
        try:
            import positions as P
            import quant as Q
            acc = P.get_account() or {}
            total = float(acc.get("cash") or 0)
            for it in P.load_items():
                sh = int(it.get("shares") or 0)
                if sh <= 0:
                    continue
                px = float(it.get("cost") or 0)
                try:
                    q = Q.load_data(it.get("code"))
                    px = float(q.iloc[-1]["close"])
                except Exception:
                    pass
                total += sh * px
            capital = total if total > 0 else float(acc.get("capital") or 0)
        except Exception:
            capital = 0

    # 不填价格/止损就用当前股票的
    code = (request.args.get("code") or "").strip()
    if code and (price is None or stop is None):
        try:
            import quant as Q
            df = Q.compute_indicators(Q.ensure_columns(Q.load_data(code)))
            last = df.iloc[-1]
            if price is None:
                price = float(last["close"])
            if stop is None:
                try:
                    plan = Q.trade_plan(df, 100000, 2.0) or {}
                    stop = float((plan.get("stop") or {}).get("price") or 0) or None
                except Exception:
                    stop = None
        except Exception:
            pass

    if price is None:
        return jsonify({"ok": False, "error": "要买哪只票？给我代码或买入价"})

    max_pos = _f("max_pos_pct", 30.0)
    max_loss = _f("max_loss_pct", 3.0)
    try:
        return jsonify(SZ.calc(capital, price, stop, max_pos, max_loss))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:250]})




@app.route("/api/stopcheck")
def api_stopcheck():
    """检查所有持仓是否跌破止损"""
    import stopcheck as SC
    try:
        return jsonify(SC.check(force=request.args.get("force") == "1"))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:250]})


@app.route("/api/stopcheck/push", methods=["POST", "GET"])
def api_stopcheck_push():
    """把止损情况推到企业微信（只推需要处理的）"""
    import stopcheck as SC
    try:
        return jsonify(SC.push())
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:250]})




@app.route("/api/backtest")
def api_backtest():
    """底部反转信号回测（验证这个信号准不准）"""
    import backtest as BT
    import prefetch as PF

    codes_arg = request.args.get("codes", "").strip()
    if codes_arg:
        codes = [c.strip() for c in codes_arg.replace("，", ",").split(",") if c.strip()]
    else:
        codes = PF.local_codes()          # 默认用本地库

    threshold = int(request.args.get("threshold", 50))
    start = request.args.get("start", "2020-01-01")
    gap = int(request.args.get("gap", 15))

    try:
        return jsonify(BT.run(codes, threshold=threshold, min_gap=gap,
                              start_date=start, workers=6))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:250]})


@app.route("/api/status")
def api_status():
    """自检：数据源可用性 / 本地缓存数 / akshare 版本"""
    out = {"ok": True}
    try:
        import akshare
        out["akshare"] = getattr(akshare, "__version__", "?")
    except Exception:
        out["akshare"] = "未安装"

    try:
        import quant as Q
        out["eastmoney_available"] = bool(Q.em_available())
    except Exception:
        out["eastmoney_available"] = False

    try:
        import prefetch as PF
        cov = PF.coverage()
        out["cached_codes"] = cov["local"]
        out["total_codes"] = cov["total"]
    except Exception:
        try:
            import os
            import config
            n = 0
            for f in os.listdir(config.CACHE_DIR):
                if f.endswith("_qfq.pkl"):
                    n += 1
            out["cached_codes"] = n
        except Exception:
            out["cached_codes"] = 0

    return jsonify(out)


@app.route("/api/today")
def api_today():
    import today as T
    try:
        return jsonify(T.build(force=request.args.get("force") == "1"))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:250]})




@app.route("/api/compare")
def api_compare():
    import compare as C
    codes = request.args.get("codes", "")
    lst = [x.strip() for x in codes.split(",") if x.strip()]
    if not lst:
        return jsonify({"ok": False, "error": "没指定股票"})
    try:
        return jsonify(C.run(lst))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:250]})




@app.route("/api/report")
def api_report():
    import report as R
    code, err = _one_code(request.args.get("code"))
    if err:
        return jsonify({"ok": False, "error": err})
    try:
        return jsonify(R.build(code))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:250]})




@app.route("/api/radar")
def api_radar():
    """持仓预警雷达：按紧急程度排序"""
    import alerts as AL
    import quant as Q
    import positions as P

    def prov(code):
        df = Q.compute_indicators(Q.ensure_columns(Q.load_data(code)))
        lv = Q.key_levels(df) or {}
        try:
            plan = Q.trade_plan(df, 100000, 2.0) or {}
        except Exception:
            plan = {}
        res = (lv.get("resistance") or [{}])
        sup = (lv.get("support") or [{}])
        return df, {
            "stop": (plan.get("stop") or {}).get("price"),
            "reduce": (plan.get("primary_target") or {}).get("price"),
            "pressure": res[0].get("price") if res else None,
            "support": sup[0].get("price") if sup else None,
        }, ""

    try:
        r = AL.check_all(prov)
        items = [x for x in (r.get("items") or []) if x.get("ok")]
        order = {"critical": 0, "danger": 1, "warning": 2, "normal": 3, "good": 4}
        items.sort(key=lambda x: order.get(x.get("level"), 9))

        # 每只票补充：距止损/压力多少
        for x in items:
            price = x.get("price")
            stop = x.get("stop")
            pres = x.get("pressure")
            x["gap_stop"] = round((price / stop - 1) * 100, 1) if price and stop else None
            x["gap_pressure"] = round((pres / price - 1) * 100, 1) if price and pres else None
            # 补充仓位占比
            x["shares"] = 0
            for it in P.load_items():
                if it.get("code") == x.get("code"):
                    x["shares"] = it.get("shares")
                    break

        return jsonify({
            "ok": True,
            "count": len(items),
            "urgent": len([x for x in items if x.get("level") in ("critical", "danger", "warning")]),
            "items": items,
            "summary": r.get("summary"),
        })
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:250]})




@app.route("/api/timeline")
def api_timeline():
    import timeline as T
    try:
        return jsonify(T.build(force=request.args.get("force") == "1"))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:250]})




@app.route("/api/bottom")
def api_bottom():
    """底部反转扫描（纯 K 线）"""
    import bottom as B
    codes = request.args.get("codes", "").strip()
    min_score = int(request.args.get("min_score", 40))
    mode = request.args.get("mode", "").strip()

    # 本地库模式：扫所有已缓存的票（能抓缓慢阴跌型）
    if mode == "local" and not codes:
        try:
            return jsonify(B.scan_local(min_score=min_score))
        except Exception as e:
            return jsonify({"ok": False, "error": str(e)[:250]})

    # 全市场模式：先用跌幅榜粗筛
    if mode == "market" and not codes:
        top_n = int(request.args.get("top", 300))
        try:
            return jsonify(B.scan_market(top_n=top_n, min_score=min_score))
        except Exception as e:
            return jsonify({"ok": False, "error": str(e)[:250]})

    if codes:
        lst = [x.strip() for x in codes.replace("，", ",").replace(" ", ",").split(",") if x.strip()]
    else:
        lst = B.default_pool()
        # 池子太小就补全市场跌幅榜
        if len(lst) < 10:
            try:
                import market
                uni = market._universe()
                if uni is not None and len(uni):
                    uni = uni.copy()
                    if "pct" in uni.columns:
                        uni = uni.sort_values("pct").head(120)
                        lst += [str(c).zfill(6) for c in uni["code"].tolist()]
                    lst = list(dict.fromkeys(lst))
            except Exception:
                pass
    try:
        return jsonify(B.scan(lst, min_score=min_score))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:250]})


@app.route("/api/bottom/one")
def api_bottom_one():
    import bottom as B
    code, err = _one_code(request.args.get("code"))
    if err:
        return jsonify({"ok": False, "error": err})
    try:
        return jsonify({"ok": True, "data": B.scan_one(code)})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:250]})




@app.route("/api/breadth")
def api_breadth():
    """全市场涨跌家数 + 涨跌停（顶部指标用）"""
    try:
        import market
        snap = market.market_snapshot()
        rows = snap[0] if isinstance(snap, tuple) else snap
        if not rows:
            return jsonify({"ok": False, "error": "快照为空"})
        up = sum(1 for x in rows if (x.get("pct") or 0) > 0)
        down = sum(1 for x in rows if (x.get("pct") or 0) < 0)
        lu = sum(1 for x in rows if (x.get("pct") or 0) >= 9.8)
        ld = sum(1 for x in rows if (x.get("pct") or 0) <= -9.8)
        return jsonify({"ok": True, "up": up, "down": down,
                        "limit_up": lu, "limit_down": ld,
                        "total": len(rows)})
    except Exception as e:
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {str(e)[:120]}"})




@app.route("/api/bottom/prefetch", methods=["POST", "GET"])
def api_bottom_prefetch():
    """后台预取全市场 K 线"""
    import prefetch as PF
    act = request.args.get("action", "start")
    if act == "stop":
        return jsonify(PF.stop())
    if act == "status":
        return jsonify({"ok": True, "status": PF.status(), "coverage": PF.coverage()})
    workers = int(request.args.get("workers", 12))
    limit = int(request.args.get("limit", 0))
    return jsonify(PF.start(workers=workers, limit=limit))


@app.route("/status")
def status():
    """自检：数据源可用性、缓存数量、东财熔断状态"""
    cached = sorted([f[:-4] for f in os.listdir(CACHE_DIR) if f.endswith(".pkl")])
    import akshare as ak
    snap_at = mk._SNAP["at"]
    return jsonify({
        "ok": True,
        "akshare": getattr(ak, "__version__", "?"),
        "eastmoney_available": em_available(),
        "cached_codes": len(cached),
        "cached": cached[:200],
        "strategies": {k: v[0] for k, v in STRATEGIES.items()},
        "market_snapshot_at": time.strftime("%H:%M:%S", time.localtime(snap_at)) if snap_at else None,
        "market_snapshot_cached": mk._SNAP["data"] is not None,
    })


# ---------------- 公司资料 / 财务 / 资金 ----------------
def _one_code(raw):
    """单个代码或名称 -> 6 位代码；失败返回 (None, error)"""
    raw = (raw or "").strip()
    if not raw:
        return None, "请输入股票代码或名称"
    n = _norm_code(raw)
    if n.isdigit() and len(n) == 6:
        return n, None
    hits = search_stocks(raw, limit=1)
    if not hits:
        return None, f"找不到「{raw}」"
    return hits[0]["code"], None


@app.route("/api/profile")
def api_profile():
    code, err = _one_code(request.args.get("code"))
    if err:
        return jsonify({"ok": False, "error": err})
    try:
        prof = fd.company_profile(code)
        prof["name"] = stock_name(code)
        # 补充流通市值（新浪日线带 outstanding_share）
        try:
            df = ensure_columns(cached_load(code).copy())
            if "outstanding_share" in df.columns:
                sh = float(df["outstanding_share"].iloc[-1])
                px = float(df["close"].iloc[-1])
                prof["float_cap_yi"] = round(sh * px / 1e8, 2)
            prof["last_close"] = round(float(df["close"].iloc[-1]), 2)
            prof["last_pct"] = round(float(df["pct"].iloc[-1]), 2) if df["pct"].iloc[-1] == df["pct"].iloc[-1] else None
            prof["last_date"] = str(df["date"].iloc[-1])[:10]
        except Exception:
            pass
        return jsonify({"ok": True, "profile": prof})
    except Exception as e:
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"})


@app.route("/api/financials")
def api_financials():
    code, err = _one_code(request.args.get("code"))
    if err:
        return jsonify({"ok": False, "error": err})
    try:
        try:
            periods = max(4, min(int(request.args.get("periods", 8)), 20))
        except Exception:
            periods = 8
        data = fd.financials(code, periods=periods)
        data["name"] = stock_name(code)
        return jsonify(data)
    except Exception as e:
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"})


@app.route("/api/fundflow")
def api_fundflow():
    code, err = _one_code(request.args.get("code"))
    if err:
        return jsonify({"ok": False, "error": err})
    try:
        df = prepare(code)
        data = fd.fund_flow(df, code=code)
        data["name"] = stock_name(code)
        data["code"] = code
        return jsonify(data)
    except Exception as e:
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"})


# ---------------- 展望：波动区间 + 历史同形态胜率 ----------------
@app.route("/api/outlook")
def api_outlook():
    code, err = _one_code(request.args.get("code"))
    if err:
        return jsonify({"ok": False, "error": err})
    try:
        df = prepare(code)
        vol = mk.volatility_bands(df, 20)
        pat = mk.pattern_stats(df)
        return jsonify({"ok": True, "code": code, "name": stock_name(code),
                        "bands": vol, "pattern": pat})
    except Exception as e:
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"})


# ---------------- 分钟线 / 日内回测 ----------------
@app.route("/api/minute")
def api_minute():
    code, err = _one_code(request.args.get("code"))
    if err:
        return jsonify({"ok": False, "error": err})
    period = str(request.args.get("period", "5"))
    if period not in ("1", "5", "15", "30", "60"):
        period = "5"
    try:
        df = mk.load_minute(code, period)
        bt_ma = mk.intraday_backtest(df, mode="ma")
        bt_orb = mk.intraday_backtest(df, mode="orb")
        df2 = compute_indicators(df.copy())
        # days 参数：取最近 N 天（用于 5 日分时图）
        _days = int(request.args.get("days", 0) or 0)
        if _days > 0:
            _dfd = df2.copy()
            _dfd["_d"] = _dfd["date"].astype(str).str.slice(0, 10)
            _keep = sorted(_dfd["_d"].unique())[-_days:]
            tail = _dfd[_dfd["_d"].isin(_keep)].drop(columns=["_d"])
        else:
            tail = df2.iloc[-config.MINUTE_TAIL_BARS:]
        return jsonify({
            "ok": True, "code": code, "name": stock_name(code), "period": period,
            "bars": len(df),
            "trading_days": int(df["date"].astype(str).str.slice(0, 10).nunique()),
            "dates": [str(x) for x in tail["date"].tolist()],
            "kline": [[round(float(r["open"]), 2), round(float(r["close"]), 2),
                       round(float(r["low"]), 2), round(float(r["high"]), 2)]
                      for _, r in tail.iterrows()],
            "volume": [int(v) if v == v else None for v in tail["volume"].tolist()],
            "ma5": [round(float(v), 2) if v == v else None for v in tail["ma5"].tolist()],
            "ma20": [round(float(v), 2) if v == v else None for v in tail["ma20"].tolist()],
            "intraday": {"ma": bt_ma, "orb": bt_orb},
        })
    except Exception as e:
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"})


# ---------------- 全市场筛选 ----------------
@app.route("/api/screen")
def api_screen():
    def _f(k):
        v = request.args.get(k)
        if v is None or v == "":
            return None
        try:
            return float(v)
        except Exception:
            return None

    conds = {
        "pct_min": _f("pct_min"), "pct_max": _f("pct_max"),
        "price_min": _f("price_min"), "price_max": _f("price_max"),
        "amount_min": _f("amount_min"), "amplitude_min": _f("amplitude_min"),
        "sort_by": request.args.get("sort_by", "pct"),
        "sort_desc": request.args.get("sort_desc", "1") == "1",
        "limit": int(_f("limit") or 100),
        "keyword": request.args.get("keyword", ""),
    }
    try:
        res = mk.screen(conds)
    except Exception as e:
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"})

    with_tech = request.args.get("with_tech", "0") in ("1", "true")
    tech_n = min(int(_f("tech_n") or 15), 20)
    if with_tech and res["rows"]:
        codes = [r["code"] for r in res["rows"][:tech_n]]
        enrich = [None] * len(codes)

        def w(i, c):
            try:
                enrich[i] = quick_row(c)
            except Exception as e:
                enrich[i] = {"code": c, "error": str(e)[:60]}

        with ThreadPoolExecutor(max_workers=4) as ex:
            list(ex.map(lambda t: w(*t), list(enumerate(codes))))
        by_code = {e["code"]: e for e in enrich if e}
        for r in res["rows"]:
            e = by_code.get(r["code"])
            if e and "error" not in e:
                r.update({"score": e["score"], "action": e["action"], "rsi": e["rsi"],
                          "bt_ret": e["bt_ret"], "to_ma20": e["to_ma20"], "reason": e["reason"]})
    res["ok"] = True
    res["with_tech"] = with_tech
    return jsonify(res)


@app.route("/api/refresh_snapshot")
def api_refresh_snapshot():
    """强制刷新全市场快照"""
    rows, at = mk.market_snapshot(force=True)
    return jsonify({"ok": True, "count": len(rows),
                    "as_of": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(at))})


if __name__ == "__main__":
    try:
        import config as _cfg0
        _lan = bool(getattr(_cfg0, "ALLOW_LAN", False))
    except Exception:
        _lan = False
    _host = "0.0.0.0" if _lan else "127.0.0.1"
    if _lan:
        print("量化工具已启动（局域网模式）")
        print("  本机:   http://127.0.0.1:5000")
        import socket as _sk
        try:
            _s = _sk.socket(_sk.AF_INET, _sk.SOCK_DGRAM)
            _s.connect(("8.8.8.8", 80))
            _ip = _s.getsockname()[0]
            _s.close()
            print("  手机:   http://" + _ip + ":5000   （同一 WiFi 下）")
            print("  密码见 config.py 里的 ACCESS_PASSWORD")
        except Exception:
            print("  手机:   http://<电脑IP>:5000")
    else:
        print("量化工具已启动: http://127.0.0.1:5000（仅本机）")
    import threading as _th
    import webbrowser
    _th.Timer(1.5, lambda: webbrowser.open("http://127.0.0.1:5000")).start()
    app.run(host=_host, port=5000, debug=False, threaded=True)