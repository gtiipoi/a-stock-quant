# -*- coding: utf-8 -*-
"""
quant.py —— 技术面核心
================================================================
职责：日线拉取 / 技术指标 / 信号打分 / 日线回测 / 关键价位 / 趋势外推 / 交易日历
不负责：全市场行情(market.py)、公司财报(fundamental.py)、HTTP 路由(webapp.py)
常量都在 config.py，改参数别改这里。

注意: 本文件不要加 #! shebang —— Windows 的 py 启动器会按 shebang 切到
      未装依赖的其它解释器，导致 ModuleNotFoundError。
依赖: pip install akshare pandas numpy

用法:
    py quant.py 600519                # 看信号
    py quant.py 600519 -b             # 回测(含手续费印花税滑点)
    py quant.py 600519 -b -s macd     # 指定策略回测
    py quant.py 600519 -p             # 画图
    py quant.py 600519 -d 20230101 -e 20251231 -a qfq

数据源策略（重要）:
    主源 = 新浪 stock_zh_a_hist_sina（稳定、不限流）
    备源 = 东财 push2（易限流，触发后进入冷却，冷却期内不再尝试）
    名称库 = stock_info_a_code_name 落盘缓存
    交易日历 = calendar_trade_date_hist_sina 落盘缓存（外推日期必须用它）
"""
import os
import sys
import json
import time
import datetime as dt

import numpy as np

import config

BASE_DIR = config.BASE_DIR
CACHE_DIR = config.CACHE_DIR

# 内存缓存：{key: (时间戳, DataFrame)}，最多 200 只
_MEM_CACHE = {}
_MEM_CACHE_MAX = 200
_MEM_TTL = 300          # 5 分钟
EM_COOLDOWN_SEC = config.EM_COOLDOWN_SEC
DEFAULT_FEE = config.DEFAULT_FEE
DEFAULT_STAMP = config.DEFAULT_STAMP
DEFAULT_SLIP = config.DEFAULT_SLIP
MIN_FEE = config.MIN_FEE
INIT_CASH = config.INIT_CASH

# 东财限流熔断：触发后这段时间内不再调用东财接口
_EM_COOLDOWN = {"until": 0.0, "reason": ""}


def em_available():
    return time.time() >= _EM_COOLDOWN["until"]


def _em_trip(err):
    _EM_COOLDOWN["until"] = time.time() + EM_COOLDOWN_SEC
    _EM_COOLDOWN["reason"] = str(err)[:200]


# ---------- 1. 数据 ----------
def _with_prefix(code):
    """600519 -> sh600519, 000001 -> sz000001, 830000 -> bj830000"""
    code = str(code).strip().lower()
    if code[:2] in ("sh", "sz", "bj"):
        return code
    if code.startswith("6"):
        return "sh" + code
    if code.startswith(("0", "3")):
        return "sz" + code
    if code.startswith(("4", "8")):
        return "bj" + code
    return "sh" + code


def _norm_code(code):
    """sh600519 / 600519 / SH600519 -> 600519"""
    c = str(code).strip().lower()
    if c[:2] in ("sh", "sz", "bj"):
        c = c[2:]
    return c


_RENAME = {
    "日期": "date", "开盘": "open", "收盘": "close", "最高": "high",
    "最低": "low", "成交量": "volume", "成交额": "amount",
    "涨跌幅": "pct", "换手率": "turnover", "股票代码": "code",
}


def _slice_df(df, start, end):
    """按日期切片（缓存存的是全量）"""
    if df is None or len(df) == 0:
        return df
    out = df
    if start:
        s = str(start)
        s = f"{s[:4]}-{s[4:6]}-{s[6:8]}" if len(s) == 8 and s.isdigit() else s
        out = out[out["date"] >= s]
    if end:
        e = str(end)
        e = f"{e[:4]}-{e[4:6]}-{e[6:8]}" if len(e) == 8 and e.isdigit() else e
        out = out[out["date"] <= e]
    return out.reset_index(drop=True)


def load_data(code, start=None, end=None, adjust="qfq", use_cache=True):
    """拉日线。返回 DataFrame: date/open/high/low/close/volume/amount/turnover(+pct)

    两级缓存：内存 5 分钟 / 磁盘 3 天（config.DATA_CACHE_TTL）
    传 use_cache=False 强制刷新。
    """
    import akshare as ak
    symbol = _with_prefix(code)
    raw_code = _norm_code(code)

    # ══════════════ 缓存检查 ══════════════
    if use_cache:
        mkey = raw_code + "_" + adjust

        # ① 内存缓存
        try:
            if mkey in _MEM_CACHE:
                _ts, _cdf = _MEM_CACHE[mkey]
                if time.time() - _ts < _MEM_TTL:
                    return _slice_df(_cdf.copy(), start, end)
        except Exception:
            pass

        # ② 磁盘缓存（整段 try，任何一步失败都静默降级到拉取）
        try:
            cpath = os.path.join(CACHE_DIR, mkey + ".pkl")
            _age = time.time() - os.path.getmtime(cpath)
            if _age < config.DATA_CACHE_TTL:
                import pandas as _pd
                _cdf = _pd.read_pickle(cpath)
                if _cdf is not None and len(_cdf) > 0:
                    _MEM_CACHE[mkey] = (time.time(), _cdf)
                    if len(_MEM_CACHE) > _MEM_CACHE_MAX:
                        _old = min(_MEM_CACHE.items(), key=lambda x: x[1][0])[0]
                        _MEM_CACHE.pop(_old, None)
                    return _slice_df(_cdf.copy(), start, end)
        except Exception:
            pass

    df, used = None, ""
    errors = []

    # ── 主源：腾讯（唯一带换手率的免费源，CYQ 需要）──
    try:
        df = ak.stock_zh_a_hist_tx(
            symbol=symbol,
            start_date=(start or "19900101"),
            end_date=(end or dt.date.today().strftime("%Y%m%d")),
            adjust=adjust)
        if df is None or len(df) == 0:
            raise RuntimeError("空数据")
        used = "tencent"
    except Exception as e:
        errors.append(f"tencent: {type(e).__name__}: {str(e)[:60]}")
        df = None

    # ── 次选：新浪（无换手率，但稳定）──
    if df is None:
        try:
            df = ak.stock_zh_a_hist_sina(symbol=symbol, adjust=adjust)
            used = "sina"
        except Exception as e:
            errors.append(f"sina: {type(e).__name__}: {str(e)[:60]}")
            df = None

    # ── 三选：东财（带熔断）──
    if df is None and em_available():
        try:
            df = ak.stock_zh_a_hist_em(
                symbol=raw_code, period="daily",
                start_date=(start or "19900101"),
                end_date=(end or dt.date.today().strftime("%Y%m%d")),
                adjust=adjust)
            used = "em"
        except Exception as e:
            errors.append(f"em: {type(e).__name__}: {e}")
            _em_trip(e)
    elif df is None:
        errors.append("em: 熔断中(限流冷却)，已跳过")

    # ── 最后兜底：通达信本地 .day（离线、不复权）──
    if df is None or len(df) == 0:
        try:
            import tdx
            df = tdx.load_tdx(raw_code)
            used = "tdx_local"
            errors.append("tdx_local: 已使用本地文件（不复权，除权日有跳空）")
        except Exception as e:
            errors.append(f"tdx_local: {type(e).__name__}: {str(e)[:50]}")

    if df is None or len(df) == 0:
        raise RuntimeError("拉不到数据：" + " | ".join(errors[-3:]) if errors else "拉不到数据，检查代码/网络")

    df = df.rename(columns=_RENAME)
    need = ["open", "close", "high", "low"]
    for c in need:
        if c not in df.columns:
            raise RuntimeError(f"数据缺列 {c}，实际列: {list(df.columns)}")
        df[c] = df[c].astype(float)
    if "volume" not in df.columns:
        df["volume"] = np.nan
    df["volume"] = df["volume"].astype(float)
    if "amount" not in df.columns:
        df["amount"] = np.nan
    if "turnover" not in df.columns:
        df["turnover"] = np.nan

    df["date"] = df["date"].astype(str).str.slice(0, 10)
    df = df.sort_values("date").drop_duplicates("date").reset_index(drop=True)

    # 涨跌幅（新浪源无此列，自算）
    df["pct"] = (df["close"].pct_change() * 100).round(2)

    if start:
        s = str(start)
        s = f"{s[:4]}-{s[4:6]}-{s[6:8]}" if len(s) == 8 and s.isdigit() else s
        df = df[df["date"] >= s]
    if end:
        e = str(end)
        e = f"{e[:4]}-{e[4:6]}-{e[6:8]}" if len(e) == 8 and e.isdigit() else e
        df = df[df["date"] <= e]
    df = df.reset_index(drop=True)
    df.attrs["source"] = used
    df.attrs["code"] = raw_code

    # ══════════════ 写缓存 ══════════════
    if use_cache and df is not None and len(df):
        try:
            os.makedirs(CACHE_DIR, exist_ok=True)
            _mkey = raw_code + "_" + adjust
            df.to_pickle(os.path.join(CACHE_DIR, _mkey + ".pkl"))
            _MEM_CACHE[_mkey] = (time.time(), df)
            if len(_MEM_CACHE) > _MEM_CACHE_MAX:
                _o = min(_MEM_CACHE.items(), key=lambda x: x[1][0])[0]
                _MEM_CACHE.pop(_o, None)
        except Exception:
            pass

    return df


def ensure_columns(df):
    """兼容旧版缓存：补齐后续新增的列（pct/amount/turnover/volume）"""
    if "volume" not in df.columns:
        df["volume"] = np.nan
    for c in ("amount", "turnover"):
        if c not in df.columns:
            df[c] = np.nan
    if "pct" not in df.columns:
        df["pct"] = (df["close"].pct_change() * 100).round(2)
    if "date" in df.columns:
        df["date"] = df["date"].astype(str).str.slice(0, 10)
    return df


def last_trading_date():
    """启发式的“期望的最新交易日”（不考虑法定节假日）"""
    now = dt.datetime.now()
    d = now.date()
    if now.hour < 15:
        d -= dt.timedelta(days=1)
    while d.weekday() >= 5:
        d -= dt.timedelta(days=1)
    return d.strftime("%Y-%m-%d")


def freshness(df):
    """返回数据新鲜度信息"""
    if df is None or len(df) == 0:
        return {"last_date": None, "expected": last_trading_date(), "status": "empty", "note": "无数据", "lag_days": None}
    last = str(df["date"].iloc[-1])[:10]
    exp = last_trading_date()
    status, note = "fresh", "最新"
    lag = None
    try:
        d_last = dt.date.fromisoformat(last)
        d_exp = dt.date.fromisoformat(exp)
        lag = (d_exp - d_last).days
        if lag <= 0:
            status, note = "fresh", "已是最新交易日"
        elif lag == 1:
            status, note = "t1", "比最新交易日慢1天（可能未更新）"
        elif lag <= 4:
            status, note = "stale", f"比最新交易日旧 {lag} 天（注意节假日）"
        else:
            status, note = "old", f"数据过期 {lag} 天"
    except Exception:
        pass
    return {"last_date": last, "expected": exp, "status": status, "note": note, "lag_days": lag}


# ---------- 1.5 名称库 / 搜索 ----------
_NAME_CACHE = {"map": None, "at": 0}
NAME_CACHE_FILE = os.path.join(CACHE_DIR, "code_name.json")
NAME_TTL = config.NAME_CACHE_TTL

# 内置兜底（网络全挂时也有名字可用）
_FALLBACK_NAMES = {
    "600519": "贵州茅台", "000858": "五粮液", "600036": "招商银行", "601318": "中国平安",
    "600030": "中信证券", "601398": "工商银行", "000001": "平安银行", "600900": "长江电力",
    "601088": "中国神华", "601899": "紫金矿业", "002594": "比亚迪", "300750": "宁德时代",
    "000333": "美的集团", "000651": "格力电器", "601012": "隆基绿能", "002415": "海康威视",
    "600941": "中国移动", "601728": "中国电信", "002475": "立讯精密", "600276": "恒瑞医药",
    "300760": "迈瑞医疗", "600887": "伊利股份", "601888": "中国中免", "000002": "万科A",
    "601668": "中国建筑", "601857": "中国石油", "600028": "中国石化", "601988": "中国银行",
    "601288": "农业银行", "600000": "浦发银行", "600016": "民生银行", "601166": "兴业银行",
    "002304": "洋河股份", "000568": "泸州老窖", "600809": "山西汾酒", "603288": "海天味业",
    "002714": "牧原股份", "000725": "京东方A", "002230": "科大讯飞", "600031": "三一重工",
    "601766": "中国中车", "600050": "中国联通", "601633": "长城汽车", "600104": "上汽集团",
    "002027": "分众传媒", "600585": "海螺水泥", "601225": "陕西煤业", "600438": "通威股份",
    "300059": "东方财富", "002460": "赣锋锂业", "600690": "海尔智家", "601601": "中国太保",
}


def _load_name_cache():
    now = time.time()
    if _NAME_CACHE["map"] is not None and now - _NAME_CACHE["at"] < 3600:
        return _NAME_CACHE["map"]
    m = {}
    # 本地文件
    try:
        if os.path.exists(NAME_CACHE_FILE) and now - os.path.getmtime(NAME_CACHE_FILE) < NAME_TTL:
            with open(NAME_CACHE_FILE, "r", encoding="utf-8") as f:
                m = json.load(f)
    except Exception:
        m = {}
    if not m:
        m = dict(_FALLBACK_NAMES)
        # 尝试在线刷新（慢，25s 左右，失败就算了）
        try:
            import akshare as ak
            df = ak.stock_info_a_code_name()
            online = {str(r["code"]).zfill(6): str(r["name"]).replace(" ", "") for _, r in df.iterrows()}
            if len(online) > 1000:
                m = online
                os.makedirs(CACHE_DIR, exist_ok=True)
                with open(NAME_CACHE_FILE, "w", encoding="utf-8") as f:
                    json.dump(m, f, ensure_ascii=False)
        except Exception:
            pass
    _NAME_CACHE["map"] = m
    _NAME_CACHE["at"] = now
    return m


def stock_name(code):
    m = _load_name_cache()
    return _clean_name(m.get(_norm_code(code), ""))


def _clean_name(n):
    """清掉名称里的空格（东财库里 '万  科Ａ' 这种）"""
    return str(n).replace(" ", "").replace("\u3000", "").replace("\xa0", "").strip()


def _subseq(q, text):
    """q 的字符是否按顺序出现在 text 里（中石油 -> 中国石油）"""
    it = iter(text)
    return all(ch in it for ch in q)


def search_stocks(q, limit=20):
    """按代码或名称模糊搜索，返回 [{code,name}]
    匹配优先级：代码前缀 > 名称前缀 > 名称子串 > 名称子序列 > 代码包含
    """
    q = (q or "").strip()
    if not q:
        return []
    m = _load_name_cache()
    ql = q.lower()
    hits = []
    for code, name in m.items():
        name_c = _clean_name(name)
        # 纯数字按代码优先
        if ql.isdigit():
            if code.startswith(ql):
                hits.append((0, code, name_c))
            elif ql in code:
                hits.append((3, code, name_c))
            continue
        if name_c.startswith(q):
            hits.append((1, code, name_c))
        elif q in name_c:
            hits.append((2, code, name_c))
        elif _subseq(q, name_c):
            hits.append((4, code, name_c))
        elif ql in code:
            hits.append((5, code, name_c))
    hits.sort(key=lambda x: (x[0], x[1]))
    return [{"code": c, "name": n} for _, c, n in hits[:limit]]


# ---------- 2. 指标 ----------
def compute_indicators(df):
    c = df["close"]
    for n in (5, 10, 20, 60, 120):
        df[f"ma{n}"] = c.rolling(n).mean()
    # MACD
    ema12 = c.ewm(span=12, adjust=False).mean()
    ema26 = c.ewm(span=26, adjust=False).mean()
    df["dif"] = ema12 - ema26
    df["dea"] = df["dif"].ewm(span=9, adjust=False).mean()
    df["macd"] = (df["dif"] - df["dea"]) * 2
    # RSI(14)
    delta = c.diff()
    up = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    dn = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    rs = up / dn.replace(0, 1e-9)
    df["rsi"] = 100 - 100 / (1 + rs)
    # KDJ
    low9 = df["low"].rolling(9).min()
    high9 = df["high"].rolling(9).max()
    rsv = (c - low9) / (high9 - low9).replace(0, 1e-9) * 100
    df["k"] = rsv.ewm(com=2, adjust=False).mean()
    df["d"] = df["k"].ewm(com=2, adjust=False).mean()
    df["j"] = 3 * df["k"] - 2 * df["d"]
    # BOLL
    mid = c.rolling(20).mean()
    std = c.rolling(20).std()
    df["boll_mid"] = mid
    df["boll_up"] = mid + 2 * std
    df["boll_low"] = mid - 2 * std
    # ATR(14) / 量比
    tr = np.maximum(df["high"] - df["low"],
                    np.maximum((df["high"] - c.shift()).abs(), (df["low"] - c.shift()).abs()))
    df["atr"] = tr.ewm(alpha=1 / 14, adjust=False).mean()
    vma5 = df["volume"].rolling(5).mean()
    df["vol_ratio"] = df["volume"] / vma5.replace(0, np.nan)
    return df


# ---------- 3. 信号 ----------
def gen_signal(df):
    """多指标共振打分：越正越看多，越负越看空（范围约 -9 ~ +9）"""
    r = df.iloc[-1]
    score, reason = 0, []

    def ok(*vals):
        return all(v is not None and not (isinstance(v, float) and np.isnan(v)) for v in vals)

    # 均线排列
    if ok(r.get("ma5"), r.get("ma10"), r.get("ma20")):
        if r["ma5"] > r["ma10"] > r["ma20"]:
            score += 2; reason.append("均线多头排列")
        elif r["ma5"] < r["ma10"] < r["ma20"]:
            score -= 2; reason.append("均线空头排列")
    # 中期趋势（60日线）
    if ok(r.get("ma60")):
        if r["close"] > r["ma60"]:
            score += 1; reason.append("站上60日线")
        else:
            score -= 1; reason.append("跌破60日线")
    # MACD
    if ok(r.get("dif"), r.get("dea")):
        if r["dif"] > r["dea"]:
            score += 1; reason.append("MACD金叉状态")
        else:
            score -= 1; reason.append("MACD死叉状态")
    # RSI
    if ok(r.get("rsi")):
        if r["rsi"] < 30:
            score += 2; reason.append("RSI超卖")
        elif r["rsi"] > 70:
            score -= 2; reason.append("RSI超买")
    # KDJ
    if ok(r.get("k"), r.get("d")):
        if r["k"] > r["d"]:
            score += 1; reason.append("KDJ金叉")
        else:
            score -= 1; reason.append("KDJ死叉")
    # BOLL 位置
    if ok(r.get("boll_up"), r.get("boll_low")):
        if r["close"] > r["boll_up"]:
            score -= 1; reason.append("突破布林上轨（过热）")
        elif r["close"] < r["boll_low"]:
            score += 1; reason.append("跌破布林下轨（超跌）")
    # 量能
    if ok(r.get("vol_ratio")):
        if r["vol_ratio"] > 1.5:
            if ok(r.get("pct")) and r["pct"] > 0:
                score += 1; reason.append("放量上涨")
            elif ok(r.get("pct")) and r["pct"] < 0:
                score -= 1; reason.append("放量下跌")

    if score >= 5:
        action = "强烈看多 / 可考虑买入"
    elif score >= 3:
        action = "偏多"
    elif score >= 1:
        action = "弱偏多"
    elif score <= -5:
        action = "强烈看空 / 谨慎"
    elif score <= -3:
        action = "偏空"
    elif score <= -1:
        action = "弱偏空"
    else:
        action = "震荡 / 观望"
    return score, action, reason


# ---------- 4. 回测 ----------
# 回测参数集中在 config.py（DEFAULT_FEE / DEFAULT_STAMP / DEFAULT_SLIP / MIN_FEE / INIT_CASH）


def _signals(df, mode="ma", fast=5, slow=20, buy=30, sell=70):
    """生成买卖信号数组（当天收盘产生信号，次日开盘成交）"""
    n = len(df)
    bs = np.zeros(n, dtype=bool)
    ss = np.zeros(n, dtype=bool)
    if mode == "ma":
        a, b = df[f"ma{fast}"].values, df[f"ma{slow}"].values
        for i in range(1, n):
            if np.isnan(a[i]) or np.isnan(b[i]) or np.isnan(a[i - 1]) or np.isnan(b[i - 1]):
                continue
            if a[i - 1] <= b[i - 1] and a[i] > b[i]:
                bs[i] = True
            elif a[i - 1] >= b[i - 1] and a[i] < b[i]:
                ss[i] = True
    elif mode == "macd":
        a, b = df["dif"].values, df["dea"].values
        for i in range(1, n):
            if np.isnan(a[i]) or np.isnan(b[i]) or np.isnan(a[i - 1]) or np.isnan(b[i - 1]):
                continue
            if a[i - 1] <= b[i - 1] and a[i] > b[i]:
                bs[i] = True
            elif a[i - 1] >= b[i - 1] and a[i] < b[i]:
                ss[i] = True
    elif mode == "rsi":
        a = df["rsi"].values
        for i in range(1, n):
            if np.isnan(a[i]) or np.isnan(a[i - 1]):
                continue
            if a[i - 1] >= buy and a[i] < buy:
                bs[i] = True
            elif a[i - 1] <= sell and a[i] > sell:
                ss[i] = True
    elif mode == "boll":
        c = df["close"].values
        lo, up = df["boll_low"].values, df["boll_up"].values
        for i in range(1, n):
            if np.isnan(lo[i]) or np.isnan(up[i]) or np.isnan(lo[i - 1]) or np.isnan(up[i - 1]):
                continue
            if c[i - 1] >= lo[i - 1] and c[i] < lo[i]:
                bs[i] = True
            elif c[i - 1] <= up[i - 1] and c[i] > up[i]:
                ss[i] = True
    return bs, ss


def run_backtest(df, mode="ma", init_cash=INIT_CASH, fast=5, slow=20,
                 buy_th=30, sell_th=70, fee_rate=DEFAULT_FEE,
                 stamp_rate=DEFAULT_STAMP, slippage=DEFAULT_SLIP):
    """统一回测引擎：信号次日开盘成交，计佣金+印花税+滑点，净值口径统计"""
    opens = df["open"].values.astype(float)
    closes = df["close"].values.astype(float)
    dates = df["date"].values
    n = len(df)
    if n < 30:
        return None

    bs, ss = _signals(df, mode, fast, slow, buy_th, sell_th)

    cash, shares, cost_basis = float(init_cash), 0, 0.0
    equity = np.full(n, float(init_cash), dtype=float)
    trades = []
    wins = closed = 0
    hold_days = []
    no_cash_skips = 0

    for i in range(n):
        sig_i = i - 1  # 昨天的信号，今天开盘执行
        if sig_i >= 0:
            if bs[sig_i] and shares == 0:
                px = opens[i] * (1 + slippage)
                if px > 0 and cash > 0:
                    qty = int(cash / (px * (1 + fee_rate)) / 100) * 100
                    bought = False
                    while qty > 0:
                        gross = qty * px
                        fee = max(gross * fee_rate, MIN_FEE)
                        if gross + fee <= cash:
                            cash -= gross + fee
                            shares, cost_basis = qty, gross + fee
                            trades.append({"date": str(dates[i])[:10], "side": "买入",
                                           "price": round(px, 2), "shares": qty, "fee": round(fee, 2)})
                            bought = True
                            break
                        qty -= 100
                    if not bought:
                        no_cash_skips += 1  # 资金不够一手
            elif ss[sig_i] and shares > 0:
                px = opens[i] * (1 - slippage)
                gross = shares * px
                fee = max(gross * fee_rate, MIN_FEE) + gross * stamp_rate
                cash += gross - fee
                pnl = gross - fee - cost_basis
                closed += 1
                if pnl > 0:
                    wins += 1
                if trades:
                    hold_days.append(i - _idx_of(df, trades[-1]["date"], i))
                trades.append({"date": str(dates[i])[:10], "side": "卖出",
                               "price": round(px, 2), "shares": shares,
                               "fee": round(fee, 2), "pnl": round(pnl, 2)})
                shares, cost_basis = 0, 0.0
        equity[i] = cash + shares * closes[i]

    # 期末清仓
    if shares > 0:
        px = closes[-1] * (1 - slippage)
        gross = shares * px
        fee = max(gross * fee_rate, MIN_FEE) + gross * stamp_rate
        cash += gross - fee
        pnl = gross - fee - cost_basis
        closed += 1
        if pnl > 0:
            wins += 1
        trades.append({"date": str(dates[-1])[:10], "side": "卖出(清仓)",
                       "price": round(px, 2), "shares": shares,
                       "fee": round(fee, 2), "pnl": round(pnl, 2)})
        shares = 0
        equity[-1] = cash

    final = float(equity[-1])
    total_ret = final / init_cash - 1
    days = max(len(df), 1)
    years = days / 252.0
    annual = (1 + total_ret) ** (1 / years) - 1 if years > 0 and total_ret > -1 else -1

    # 最大回撤（净值口径 —— 这是原版用股价算错的坑）
    peak = np.maximum.accumulate(equity)
    dd_series = (equity - peak) / peak
    mdd = float(dd_series.min()) if len(dd_series) else 0.0

    # 夏普（日频，rf=0）
    rets = np.diff(equity) / equity[:-1]
    rets = rets[np.isfinite(rets)]
    sharpe = float(rets.mean() / rets.std() * np.sqrt(252)) if len(rets) > 1 and rets.std() > 0 else 0.0

    # 基准：买入持有（净值曲线，与策略同起点同长度）
    bench = float(closes[-1] / closes[0] - 1)
    bench_equity = (closes / closes[0] * init_cash).tolist()

    # ── 收益集中度：看这个策略是靠稳定盈利还是靠几笔大赚 ──
    pnls = [t["pnl"] for t in trades if "pnl" in t]
    conc = {"top1_pct": None, "top3_pct": None, "winners": 0, "losers": 0,
            "avg_win": None, "avg_loss": None, "verdict": "", "risk": ""}
    if pnls:
        win_p = sorted([p for p in pnls if p > 0], reverse=True)
        loss_p = [p for p in pnls if p < 0]
        total_win = sum(win_p)
        conc["winners"] = len(win_p)
        conc["losers"] = len(loss_p)
        if win_p:
            conc["avg_win"] = round(total_win / len(win_p), 0)
            if total_win > 0:
                conc["top1_pct"] = round(win_p[0] / total_win * 100, 1)
                conc["top3_pct"] = round(sum(win_p[:3]) / total_win * 100, 1)
        if loss_p:
            conc["avg_loss"] = round(sum(loss_p) / len(loss_p), 0)

        t3 = conc["top3_pct"]
        wr = round(wins / closed * 100, 1) if closed else None
        if t3 is not None and t3 >= 80:
            rest = max(0, len(win_p) - 3)
            tail = (f"其余 {rest} 笔都在磨" if rest > 0
                    else f"而且总共就 {len(win_p)} 笔盈利，其余全是亏的")
            conc["verdict"] = (f"收益高度集中：前 3 笔贡献了 {t3}% 的总盈利，{tail}。"
                                f"这不是一个稳定策略，而是靠抓到了几波大行情")
            conc["risk"] = "换个时间段可能就不灵了 —— 要确认那几笔是信号抓到的，还是运气撞上的"
        elif t3 is not None and t3 >= 55:
            conc["verdict"] = f"收益还算均匀：前 3 笔贡献 {t3}%，其余交易也有贡献"
            conc["risk"] = "收益主要来自少数几笔，但分布可以接受"
        elif t3 is not None:
            conc["verdict"] = f"收益分布均匀：前 3 笔只占 {t3}%，说明多笔都能赚到"
            conc["risk"] = "这是好现象，策略的可靠性更高"

        if wr is not None and wr < 45 and total_ret > 0:
            conc["risk"] += (f"；注意胜率只有 {wr}%，赚钱靠的是盈亏比不是命中率 —— "
                              f"一旦连续几笔止损没扛住，回撤会很难受")

        if conc["avg_win"] and conc["avg_loss"]:
            pf = abs(conc["avg_win"] / conc["avg_loss"]) if conc["avg_loss"] else 0
            conc["profit_factor"] = round(pf, 2)

    return {
        "final": round(final, 0),
        "ret": round(total_ret * 100, 1),
        "concentration": conc,
        "annual": round(annual * 100, 1),
        "dd": round(mdd * 100, 1),
        "sharpe": round(sharpe, 2),
        "trade_count": len(trades),
        "round_trips": closed,
        "win_rate": round(wins / closed * 100, 1) if closed else None,
        "bench": round(bench * 100, 1),
        "excess": round((total_ret - bench) * 100, 1),
        "avg_hold_days": round(float(np.mean(hold_days)), 1) if hold_days else None,
        "init_cash": init_cash,
        "no_cash_skips": no_cash_skips,
        "range": f"{str(dates[0])[:10]} ~ {str(dates[-1])[:10]}",
        "bars": n,
        "trades": trades,
        "equity": [round(float(x), 0) for x in equity],
        "bench_equity": [round(float(x), 0) for x in bench_equity],
        "equity_dates": [str(d)[:10] for d in dates],
    }


def _idx_of(df, date, default):
    try:
        return int(df.index[df["date"] == date][0])
    except Exception:
        return default


STRATEGIES = {
    "ma":   ("双均线 5/20",   {"mode": "ma", "fast": 5, "slow": 20}),
    "macd": ("MACD 金叉死叉", {"mode": "macd"}),
    "rsi":  ("RSI 超买超卖",  {"mode": "rsi", "buy_th": 30, "sell_th": 70}),
    "boll": ("布林带 超跌/超涨", {"mode": "boll"}),
}


def max_drawdown(df):
    """[兼容旧接口] 价格口径回撤 —— 新的请用 run_backtest 里的净值回撤"""
    c = df["close"]
    peak = c.cummax()
    dd = (c - peak) / peak
    return float(dd.min())


# ---------- 4.5 关键价位 ----------
def key_levels(df):
    _need_k = ("ma20", "ma60", "boll_up")
    _miss_k = [c for c in _need_k if c not in df.columns]
    if _miss_k:
        return {"ok": False, "error": f"数据缺指标列：{', '.join(_miss_k)}"}
    r = df.iloc[-1]
    close = float(r["close"])

    def h(k):
        v = df[k].iloc[-20:].max()
        return round(float(v), 2) if not np.isnan(v) else None

    def lo(k):
        v = df[k].iloc[-20:].min()
        return round(float(v), 2) if not np.isnan(v) else None

    def g(k):
        v = r.get(k)
        return round(float(v), 2) if v is not None and not np.isnan(v) else None

    levels = {
        "close": round(close, 2),
        "high20": h("high"), "low20": lo("low"),
        "high60": round(float(df["high"].iloc[-60:].max()), 2),
        "low60": round(float(df["low"].iloc[-60:].min()), 2),
        "ma20": g("ma20"), "ma60": g("ma60"),
        "boll_up": g("boll_up"), "boll_mid": g("boll_mid"), "boll_low": g("boll_low"),
        "atr": g("atr"),
    }
    # 压力位 / 支撑位（取最近的上方压力、下方支撑）
    ups = [(k, v) for k, v in [("布林上轨", levels["boll_up"]), ("20日高", levels["high20"]),
                               ("60日高", levels["high60"]), ("MA20", levels["ma20"])]
           if v and v > close]
    downs = [(k, v) for k, v in [("布林下轨", levels["boll_low"]), ("20日低", levels["low20"]),
                                 ("60日低", levels["low60"]), ("MA20", levels["ma20"])]
             if v and v < close]
    ups.sort(key=lambda x: x[1])
    downs.sort(key=lambda x: -x[1])
    levels["resistance"] = [{"name": n, "price": v} for n, v in ups[:3]]
    levels["support"] = [{"name": n, "price": v} for n, v in downs[:3]]
    levels["atr_pct"] = round(levels["atr"] / close * 100, 2) if levels["atr"] else None
    return levels


# ---------- 4.8 交易日历（外推日期必须走它，否则会推出周末/节假日） ----------
_CAL = {"set": None, "at": 0.0}
CALENDAR_FILE = os.path.join(CACHE_DIR, "trade_calendar.json")


def trade_calendar(force=False):
    """交易日历 set('YYYY-MM-DD')。磁盘缓存 config.CALENDAR_TTL。拿不到返回 None。"""
    now = time.time()
    if not force and _CAL["set"] and now - _CAL["at"] < 3600:
        return _CAL["set"]
    dates = None
    if not force and os.path.exists(CALENDAR_FILE) and \
            now - os.path.getmtime(CALENDAR_FILE) < config.CALENDAR_TTL:
        try:
            with open(CALENDAR_FILE, "r", encoding="utf-8") as f:
                dates = json.load(f)
        except Exception:
            dates = None
    if not dates:
        try:
            import akshare as ak
            df = ak.calendar_trade_date_hist_sina()
            dates = [str(x)[:10] for x in df.iloc[:, 0].astype(str)]
            with open(CALENDAR_FILE, "w", encoding="utf-8") as f:
                json.dump(dates, f)
        except Exception:
            dates = None
    if dates:
        _CAL["set"] = set(dates)
        _CAL["at"] = now
    return _CAL["set"]


# 固定日期节假日（农历节日仍需日历，这里拦住最常见的三个）
_FIXED_HOLIDAYS = set()
for _y in range(2024, 2041):
    _FIXED_HOLIDAYS.add(f"{_y}-01-01")                      # 元旦
    _FIXED_HOLIDAYS.add(f"{_y}-05-01")                      # 劳动节
    _FIXED_HOLIDAYS.update(f"{_y}-10-{_d:02d}" for _d in range(1, 8))  # 国庆


def next_trading_days(last_date, n):
    """返回 last_date 之后的 n 个交易日（升序），以及口径说明 meta。

    规则：
      1. 日历内 → 精确（跳过周末 + 法定节假日/调休）；
      2. 日历用尽（新浪日历只给到当年年底）→ 继续按「跳过周末」补齐，
         并把这段标记为 estimated，界面会提示「X 之后为推算」；
      3. 完全没有日历 → 全段按跳过周末，标记 degraded。
    """
    last = str(last_date)[:10]
    cal = trade_calendar()

    if cal:
        avail = sorted(d for d in cal if d > last)
        if len(avail) >= n:
            return avail[:n], {"source": "calendar", "truncated": False,
                               "degraded": False, "calendar_end": avail[-1],
                               "estimated_from": None}
        # 日历不够长：日历部分 + 跳过周末补齐
        out = list(avail)
        seen = set(out)
        d = dt.date.fromisoformat(out[-1]) if out else dt.date.fromisoformat(last)
        while len(out) < n:
            d += dt.timedelta(days=1)
            ds = d.strftime("%Y-%m-%d")
            if d.weekday() < 5 and ds not in seen and ds not in _FIXED_HOLIDAYS:
                out.append(ds)
                seen.add(ds)
        return out[:n], {
            "source": "calendar+weekday",
            "truncated": False,
            "degraded": True,
            "calendar_end": avail[-1] if avail else None,
            "estimated_from": avail[-1] if avail else last,
            "estimated_count": max(0, n - len(avail)),
        }

    # 完全没有日历
    out = []
    d = dt.date.fromisoformat(last)
    while len(out) < n:
        d += dt.timedelta(days=1)
        if d.weekday() < 5 and d.strftime("%Y-%m-%d") not in _FIXED_HOLIDAYS:
            out.append(d.strftime("%Y-%m-%d"))
    return out[:n], {"source": "weekday_fallback", "truncated": False,
                     "degraded": True, "calendar_end": None,
                     "estimated_from": last}


def is_trading_day(date_str):
    cal = trade_calendar()
    if cal:
        return str(date_str)[:10] in cal
    d = dt.date.fromisoformat(str(date_str)[:10])
    return d.weekday() < 5


# ---------- 4.9 交易计划（不预测方向，只算赔率与仓位） ----------
def trade_plan(df, capital=100000.0, risk_pct=2.0, atr_mult=1.5, hold_days=10):
    """给出一份可执行的交易计划：入场位 / 止损 / 目标 / 风险回报比 / 仓位 / 历史验证。

    设计原则：**不预测涨跌**。只回答「如果错了亏多少、赚能赚多少、该买多少股」。
    历史验证用「过去处在相似位置时，同样止损与目标谁先被打到」来统计。
    """
    # 指标列缺失时给出人话错误，而不是 KeyError
    _need = ("atr", "ma20", "ma60", "boll_up")
    _miss = [c for c in _need if c not in df.columns]
    if _miss:
        return {"ok": False,
                "error": f"数据还没算指标（缺 {', '.join(_miss)}），请先刷新数据再生成计划"}
    if df is None or len(df) < 80:
        return {"ok": False, "error": "数据不足（至少 80 根日线）"}
    r = df.iloc[-1]
    close = float(r["close"])
    atr = float(r["atr"]) if r.get("atr") == r.get("atr") else None
    if not atr or atr <= 0:
        atr = close * 0.02   # 兜底：按 2% 波动估

    lv = key_levels(df)

    # 1) 入场参考位（回调买入思路）：从现价往下的支撑
    entries = []
    for name, price in [("回踩 MA20", lv.get("ma20")),
                        ("布林下轨", lv.get("boll_low")),
                        ("20日低点", lv.get("low20"))]:
        if price and price < close:
            entries.append({
                "name": name,
                "price": round(float(price), 2),
                "distance_pct": round((float(price) / close - 1) * 100, 2),
            })
    if not entries:
        entries.append({"name": "当前价（无更低支撑）", "price": round(close, 2), "distance_pct": 0.0})

    # 2) 止损：现价 − N×ATR，同时参考最近支撑（取更靠近现价的那个，避免止损过紧）
    stop_atr = close - atr_mult * atr
    stop = round(max(stop_atr, lv.get("low20") or 0) if lv.get("low20") and lv["low20"] < close
                 else stop_atr, 2)
    if stop >= close:
        stop = round(close - atr, 2)
    risk_per_share = close - stop

    # 3) 目标：现价上方的压力位（取最近的一个）
    targets = []
    for name, price in [("布林上轨", lv.get("boll_up")),
                        ("20日高点", lv.get("high20")),
                        ("60日高点", lv.get("high60"))]:
        if price and price > close:
            targets.append({"name": name, "price": round(float(price), 2),
                            "gain_pct": round((float(price) / close - 1) * 100, 2)})
    # 持仓期波动上限：目标是 10 天，就不该喊 25% 这种 3σ 级别的目标
    day_sigma = float(df["pct"].tail(60).std()) / 100 if "pct" in df.columns else 0.02
    if not (day_sigma == day_sigma) or day_sigma <= 0:
        day_sigma = atr / close
    period_sigma = day_sigma * (hold_days ** 0.5)
    max_gain_pct = min(0.15, 1.5 * period_sigma)      # 最多 1.5σ 或 15%

    targets = sorted(targets, key=lambda x: x["price"]) if targets else []
    if targets and (targets[0]["price"] / close - 1) >= 0.02 \
            and (targets[0]["price"] / close - 1) <= max_gain_pct:
        primary = targets[0]
        primary["basis"] = "最近压力位"
    elif targets and (targets[0]["price"] / close - 1) > max_gain_pct:
        # 压力位太远（超过持仓期 1.5σ）→ 按波动上限给现实目标
        p = close * (1 + max_gain_pct)
        primary = {"name": f"波动上限（{hold_days}日 {round(max_gain_pct*100,1)}%）",
                   "price": round(p, 2),
                   "gain_pct": round(max_gain_pct * 100, 2),
                   "basis": f"最近压力位 {targets[0]['price']} 超出 {hold_days} 日波动上限，已按 1.5σ 截断"}
    else:
        rr_target = close + 2 * risk_per_share
        if (rr_target / close - 1) > max_gain_pct:
            rr_target = close * (1 + max_gain_pct)
        primary = {"name": "按 2R 测算", "price": round(rr_target, 2),
                   "gain_pct": round((rr_target / close - 1) * 100, 2),
                   "basis": "前高太近，按风险倍数反推目标"}
    rr = round((primary["price"] - close) / risk_per_share, 2) if risk_per_share > 0 else None

    # 4) 仓位：单笔最大亏损 = 总资金 × risk_pct%
    risk_amount = capital * risk_pct / 100.0
    shares = int(risk_amount / risk_per_share / 100) * 100 if risk_per_share > 0 else 0
    cost = shares * close
    lot_cost = close * 100
    if shares > 0:
        pos_note = (f"最多亏 {risk_amount:,.0f} 元（总资金 {risk_pct}%），"
                    f"对应 {shares} 股（{shares//100} 手），占用资金 {cost:,.0f} 元")
    else:
        need = round(lot_cost * (100 / risk_pct) / risk_per_share / 1000 * 1000) if risk_per_share > 0 else 0
        pos_note = (f"当前资金买不足 1 手（1 手成本 {lot_cost:,.0f} 元）。"
                    f"若买 1 手，按止损价亏损 {round(lot_cost/100*risk_per_share,0):,.0f} 元，"
                    f"占总资金 {round(lot_cost/100*risk_per_share/capital*100,1)}%。"
                    f"要让风险控制在 {risk_pct}% 以内，资金需约 {need:,.0f} 元")

    # 5) 历史验证：过去处在「距 MA20 ±2%」的相似位置时，hold_days 内目标/止损谁先到
    out_hist = _verify_plan(df, close, stop, primary["price"], hold_days)

    # 6) 结论：按期望值给判断（这是计划的落点）
    ev = out_hist.get("expectancy_r")
    if ev is None:
        verdict, v_level = "历史样本不足，无法判断这套设置是否值得执行", "warn"
    elif ev >= 0.3:
        verdict, v_level = f"历史期望 +{ev}R，这套设置值得执行", "good"
    elif ev >= 0.05:
        verdict, v_level = f"历史期望 +{ev}R，优势很小，可做但别重仓", "warn"
    elif ev > -0.1:
        verdict, v_level = f"历史期望 {ev}R，基本白做（交易成本会吃掉）", "warn"
    else:
        verdict, v_level = f"历史期望 {ev}R，按此设置入场是负期望，建议放弃或等更好的位置", "bad"

    if out_hist.get("win_rate") is not None and out_hist["win_rate"] < 35 and rr and rr >= 2:
        verdict += f"（胜率仅 {out_hist['win_rate']}%，目标太远）"

    entry_hint = None
    if v_level == "bad" and entries:
        best = entries[0]
        entry_hint = (f"可等回踩到 {best['name']}（约 {best['price']}，{best['distance_pct']}%）"
                      f"再评估：那里止损更近，R:R 会改善")

    return {
        "ok": True,
        "price": round(close, 2),
        "atr": round(atr, 2),
        "atr_pct": round(atr / close * 100, 2),
        "day_sigma_pct": round(day_sigma * 100, 2),
        "period_sigma_pct": round(period_sigma * 100, 2),
        "max_gain_pct": round(max_gain_pct * 100, 2),
        "entries": entries,
        "stop": {"price": stop, "distance_pct": round((stop / close - 1) * 100, 2),
                 "basis": f"现价 −{atr_mult}×ATR（并参考 20 日低点）"},
        "targets": targets[:3],
        "primary_target": primary,
        "rr": rr,
        "verdict": verdict,
        "verdict_level": v_level,
        "entry_hint": entry_hint,
        "position": {
            "capital": capital, "risk_pct": risk_pct,
            "risk_amount": round(risk_amount, 2),
            "risk_per_share": round(risk_per_share, 2),
            "shares": shares, "lots": shares // 100,
            "cost": round(cost, 2),
            "lot_cost": round(lot_cost, 2),
            "note": pos_note,
        },
        "history": out_hist,
        "note": "本计划不含方向预测：止损决定你亏多少，目标决定你赚多少，仓位决定你活得久不久。",
    }


def _verify_plan(df, close, stop, target, hold_days=10, lookback=600):
    """历史验证：找出「收盘距 MA20 在 ±2% 以内」的历史位置，
    看往后 hold_days 天里是先到目标还是先到止损（用高低点近似）。
    """
    d = df.tail(lookback).reset_index(drop=True)
    n = len(d)
    if n < hold_days + 30 or "ma20" not in d.columns:
        return {"samples": 0, "note": "样本不足"}
    ratio = d["close"] / d["ma20"]
    mask = (ratio > 0.98) & (ratio < 1.02)

    up_pct = target / close - 1     # 到目标需要涨多少
    dn_pct = stop / close - 1       # 到止损会跌多少

    hit_t = hit_s = 0
    for i in range(n - hold_days):
        if not bool(mask.iloc[i]) or not (d["ma20"].iloc[i] == d["ma20"].iloc[i]):
            continue
        base = float(d["close"].iloc[i])
        if base <= 0:
            continue
        tp = base * (1 + up_pct)
        sl = base * (1 + dn_pct)
        win = lose = 0
        for j in range(i + 1, i + 1 + hold_days):
            hi, lo = float(d["high"].iloc[j]), float(d["low"].iloc[j])
            # 同一天两个都碰到时，保守算止损先成交
            if lo <= sl:
                lose = 1
                break
            if hi >= tp:
                win = 1
                break
        hit_t += win
        hit_s += lose

    total = hit_t + hit_s
    if total < 5:
        return {"samples": total, "note": "历史相似样本不足，无法给出可靠胜率"}
    wr = hit_t / total * 100
    return {
        "samples": total,
        "win": hit_t,
        "lose": hit_s,
        "win_rate": round(wr, 1),
        "hold_days": hold_days,
        "expectancy_r": round(wr / 100 * (up_pct / abs(dn_pct)) - (1 - wr / 100), 2),
        "note": (f"过去 {total} 次相似位置中，{hold_days} 天内先到目标 {hit_t} 次、"
                 f"先到止损 {hit_s} 次；按当前 R:R 计算，期望值 "
                 f"{round(wr/100*(up_pct/abs(dn_pct)) - (1-wr/100), 2)}R"),
    }
# ---------- 5. 趋势外推（交易日口径 + 方法可选 + 自带成绩单） ----------
PREDICT_METHODS = {
    "momentum": "动量衰减",
    "linear": "线性外推",
    "flat": "赌不动（价格不变）",
    "mean_revert": "外推+均值回归",
}


def predict_price(df, days=config.PREDICT_DAYS, code=None, method="momentum"):
    """趋势外推。

    方法（默认 momentum）：实测 6 段滚动盲测中，线性外推误差最大（三只股票平均
    8.73%，而动量衰减 4.89%、「赌不动」4.91%），所以默认不再用线性外推。
    所有方法都会同时返回「赌不动」基线，方便对比。

    日期走交易日历；同时附上该股各方法的历史成绩单（eval），让用户看到这条线有多不准。
    """
    days = max(1, min(int(days), config.PREDICT_MAX_DAYS))
    tail = df.iloc[-60:]
    y = tail["close"].values.astype(float)
    hist_dates = [str(d)[:10] for d in tail["date"].tolist()]
    hist_prices = [round(float(p), 2) for p in tail["close"].tolist()]

    # 外推日期：交易日口径
    pred_dates, cal_meta = next_trading_days(hist_dates[-1], days)
    if not pred_dates:
        pred_dates = []
    n_out = len(pred_dates)

    # 各方法预测值
    try:
        import blindtest as _bt
        preds = _bt.fit_methods(y, n_out)
    except Exception:
        preds = {}
    if method not in preds or n_out == 0:
        method = "momentum" if "momentum" in preds else "linear"
    if not preds:
        # 极端兜底：沿用最后价格
        preds = {"flat": np.full(max(n_out, 1), y[-1])}
        method = "flat"

    p_arr = preds[method]
    flat_arr = preds.get("flat", np.full(n_out, y[-1]))

    # 波动率通道（围绕所选方法的预测）
    rets = np.diff(y) / y[:-1]
    vol = float(np.std(rets)) if len(rets) else 0.0
    current = round(float(y[-1]), 2)

    pred_prices, up1, dn1, up2, dn2 = [], [], [], [], []
    for i in range(n_out):
        p = float(p_arr[i])
        sd = vol * ((i + 1) ** 0.5)
        pred_prices.append(round(p, 2))
        up1.append(round(p * float(np.exp(sd)), 2))
        dn1.append(round(p * float(np.exp(-sd)), 2))
        up2.append(round(p * float(np.exp(2 * sd)), 2))
        dn2.append(round(p * float(np.exp(-2 * sd)), 2))

    # 线性拟合斜率（只用于展示趋势方向，不作为默认预测）
    x = np.arange(len(y))
    slope = float(np.polyfit(x, y, 1)[0]) if len(y) > 2 else 0.0

    target = pred_prices[-1] if pred_prices else current
    sd_end = vol * (n_out ** 0.5) if n_out else 0.0
    r = tail.iloc[-1]

    # 该股成绩单（缓存，几乎零开销）
    ev = None
    try:
        import blindtest as _bt
        ev = _bt.quick_eval(df, code=str(code or df.attrs.get("code", "")),
                            train=60, horizon=min(days, 30), segments=6)
    except Exception:
        ev = None

    note = "外推日期按交易日历推进，不会出现周末与法定节假日"
    if cal_meta.get("estimated_from") and cal_meta.get("estimated_count"):
        note += (f"；官方日历只到 {cal_meta['calendar_end']}，之后 {cal_meta['estimated_count']} "
                 f"个交易日按「跳过周末」推算")
    elif cal_meta.get("source") == "weekday_fallback":
        note += "；交易日历接口不可用，已退化为跳过周末"

    return {
        "method": method,
        "method_label": PREDICT_METHODS.get(method, method),
        "methods_available": {k: PREDICT_METHODS.get(k, k) for k in preds},
        "slope": round(slope, 3),
        "slope_pct": round(slope / current * 100, 2) if current else None,
        "vol": round(vol * 100, 2),
        "trend": "上行" if slope > 0 else "下行",
        "ma_trend": "多头排列" if (r.get("ma5") or 0) > (r.get("ma20") or 0) else "空头排列",
        "rsi": round(float(r["rsi"]), 1) if not np.isnan(r["rsi"]) else None,
        "current": current,
        "start_date": pred_dates[0] if pred_dates else None,
        "end_date": pred_dates[-1] if pred_dates else None,
        "days": n_out,
        "calendar": cal_meta,
        "target": round(target, 2),
        "upper": round(target * (1 + sd_end), 2),
        "lower": round(target * (1 - sd_end), 2),
        "upper2": round(target * (1 + 2 * sd_end), 2),
        "lower2": round(target * (1 - 2 * sd_end), 2),
        "hist_dates": hist_dates, "hist_prices": hist_prices,
        "pred_dates": pred_dates, "pred_prices": pred_prices,
        "baseline_flat": [round(float(v), 2) for v in flat_arr],
        "band_up1": up1, "band_dn1": dn1, "band_up2": up2, "band_dn2": dn2,
        "eval": ev,
        "note": note,
    }


# ---------- 6. CLI ----------
def report(df, code, do_bt, do_plot, strategy="ma"):
    df = compute_indicators(df)
    score, action, reason = gen_signal(df)
    last = df.iloc[-1]
    name = stock_name(code)
    lv = key_levels(df)
    fr = freshness(df)
    print("=" * 60)
    print(f"  {name} ({_norm_code(code)})  最新 {last['close']:.2f}  {last['date']}  [{fr['note']}]")
    print("=" * 60)
    print(f"  综合评分 {score:+d}  ->  {action}")
    if reason:
        print("  依据: " + "、".join(reason))
    print("-" * 60)
    print(f"  MA5={last['ma5']:.2f} MA10={last['ma10']:.2f} MA20={last['ma20']:.2f} MA60={last['ma60']:.2f}")
    print(f"  MACD DIF={last['dif']:.3f} DEA={last['dea']:.3f} 柱={last['macd']:.3f}")
    print(f"  RSI={last['rsi']:.1f}  K={last['k']:.1f} D={last['d']:.1f} J={last['j']:.1f}")
    print(f"  BOLL 上={last['boll_up']:.2f} 中={last['boll_mid']:.2f} 下={last['boll_low']:.2f}")
    print(f"  量比={last['vol_ratio']:.2f}  ATR={lv['atr']} ({lv['atr_pct']}%)")
    print("-" * 60)
    print("  关键价位  支撑: " + "、".join(f"{x['name']}{x['price']}" for x in lv["support"]) or "无")
    print("            压力: " + ("、".join(f"{x['name']}{x['price']}" for x in lv["resistance"]) or "无"))
    if do_bt:
        bt = run_backtest(df, **STRATEGIES[strategy][1])
        print("-" * 60)
        print(f"  [回测] {STRATEGIES[strategy][0]}  {bt['range']}（{bt['bars']} 根日线）")
        print(f"  初始 {bt['init_cash']/10000:.0f}万 -> {bt['final']:,.0f}")
        print(f"  总收益 {bt['ret']:+.1f}%  年化 {bt['annual']:+.1f}%  最大回撤 {bt['dd']:.1f}%  夏普 {bt['sharpe']}")
        print(f"  交易 {bt['trade_count']} 笔  完整 {bt['round_trips']} 轮  胜率 {bt['win_rate']}%")
        print(f"  买入持有基准 {bt['bench']:+.1f}%  超额 {bt['excess']:+.1f}%")
        if bt["no_cash_skips"]:
            print(f"  [注意] 有 {bt['no_cash_skips']} 次信号因资金不足一手被跳过，可加大初始资金")
        for t in bt["trades"][-10:]:
            extra = f"  盈亏 {t['pnl']:+.0f}" if "pnl" in t else ""
            print(f"    {t['date']}  {t['side']:<6} @{t['price']:.2f}  {t['shares']}股{extra}")
    print("=" * 60)
    if do_plot:
        plot(df, code, name)
    return df


def plot(df, code, name):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    df = df.iloc[-250:]
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(12, 8), sharex=True,
                                   gridspec_kw={"height_ratios": [3, 1]})
    ax1.plot(df["date"], df["close"], lw=1, color="k", label="close")
    for n, col in [(5, "orange"), (20, "blue"), (60, "purple")]:
        ax1.plot(df["date"], df[f"ma{n}"], lw=1, color=col, label=f"MA{n}")
    ax1.set_title(f"{name} ({code})")
    ax1.legend(loc="best", fontsize=8)
    ax1.grid(alpha=0.3)
    ax2.bar(df["date"], df["macd"], color=["r" if v >= 0 else "g" for v in df["macd"]])
    ax2.set_title("MACD")
    ax2.grid(alpha=0.3)
    plt.xticks(rotation=45)
    plt.tight_layout()
    out = f"{code}_chart.png"
    plt.savefig(out, dpi=110)
    print(f"  图表已保存: {out}")


def main():
    import argparse
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="A股量化工具")
    ap.add_argument("code", help="股票代码或名称，如 600519 / 茅台")
    ap.add_argument("-b", "--backtest", action="store_true", help="跑回测")
    ap.add_argument("-s", "--strategy", default="ma", choices=list(STRATEGIES), help="策略")
    ap.add_argument("-p", "--plot", action="store_true", help="画图")
    ap.add_argument("-d", "--start", default=None, help="开始日期 YYYYMMDD")
    ap.add_argument("-e", "--end", default=None, help="结束日期 YYYYMMDD")
    ap.add_argument("-a", "--adjust", default="qfq", help="复权: qfq/hfq/空")
    args = ap.parse_args()

    code = args.code
    if not code.isdigit():
        hits = search_stocks(code, limit=1)
        if hits:
            print(f"匹配: {hits[0]['name']} {hits[0]['code']}")
            code = hits[0]["code"]
        else:
            print(f"找不到 {code}")
            return
    df = load_data(code, args.start, args.end, args.adjust)
    report(df, code, args.backtest, args.plot, args.strategy)


if __name__ == "__main__":
    main()
