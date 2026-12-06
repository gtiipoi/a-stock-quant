# -*- coding: utf-8 -*-
"""
blindtest.py —— 预测方法的盲测验证（walk-forward blind test）
================================================================
核心思想（一句话）：把历史切成两段，前段喂给模型，后段**完全不给模型看**，
让它预测，然后拿真实 K 线逐根对比。

  历史窗口 (train)          预测窗口 (horizon) —— 模型盲区
  ├─────────────────┤      ├──────────────────┤
  用这段拟合                  预测这段，再与真实对比

特点：
  · 预测段的日期直接用**真实交易日**的日期，天然不会有周末/节假日；
  · 同时比较多种预测方法，看哪种真的更准；
  · 支持多段滚动（最近 1/2/3/5 段），看结论是否稳定，而不是挑一段好看的。

方法清单（都只依赖历史窗口内的数据）：
  linear       线性最小二乘外推（当前外推功能用的就是它）
  flat         随机游走：就赌价格不动（最朴素的基准）
  momentum     动量衰减：用最近 20 日对数收益均值，按 √t 衰减
  mean_revert  外推 + 向 20 日均线部分回归
"""
import numpy as np
import pandas as pd

METHOD_LABELS = {
    "linear": "线性外推",
    "flat": "随机游走（价格不动）",
    "momentum": "动量衰减",
    "mean_revert": "外推+均值回归",
}


def fit_methods(hist, horizon, revert_strength=0.3):
    """给定历史价格序列，返回各方法的未来 horizon 期预测（np.array）"""
    hist = np.asarray(hist, dtype=float)
    n = len(hist)
    out = {}
    if n < 5 or horizon < 1:
        return out

    x = np.arange(n)
    slope, icpt = np.polyfit(x, hist, 1)
    lin = np.array([slope * (n + i) + icpt for i in range(horizon)])
    out["linear"] = lin

    out["flat"] = np.full(horizon, hist[-1], dtype=float)

    r = np.diff(np.log(hist))[-20:] if n > 2 else np.array([0.0])
    drift = float(np.mean(r)) if len(r) else 0.0
    out["momentum"] = np.array([hist[-1] * np.exp(drift * np.sqrt(i + 1)) for i in range(horizon)])

    ma20 = float(np.mean(hist[-20:])) if n >= 20 else float(np.mean(hist))
    mr = []
    for i in range(horizon):
        w = revert_strength * (i + 1) / horizon
        mr.append(lin[i] * (1 - w) + ma20 * w)
    out["mean_revert"] = np.array(mr)
    return out


def _score(pred, actual, base):
    """单方法评分"""
    pred = np.asarray(pred, dtype=float)
    actual = np.asarray(actual, dtype=float)
    err = pred / actual - 1
    ape = np.abs(err) * 100
    # 方向：终点相对起点
    pred_dir = 1 if pred[-1] > base else 0
    act_dir = 1 if actual[-1] > base else 0
    # 逐日方向一致率
    dp = np.sign(np.diff(np.concatenate([[base], pred])))
    da = np.sign(np.diff(np.concatenate([[base], actual])))
    return {
        "mape": round(float(np.mean(ape)), 2),
        "end_err": round(float(err[-1] * 100), 2),
        "max_dev": round(float(np.max(ape)), 2),
        "dir_hit": bool(pred_dir == act_dir),
        "dir_day_rate": round(float(np.mean(dp == da) * 100), 1),
        "bias": round(float(np.mean(err) * 100), 2),
    }


def blind_test(df, train=60, horizon=30, segment=1):
    """单段盲测。
    train   : 训练窗口交易日数（模型可见）
    horizon : 预测窗口交易日数（模型盲区）
    segment : 1=最近的一段（预测段紧贴数据末尾），2=往前一段，依此类推
    """
    close = df["close"].values.astype(float)
    dates = [str(d)[:10] for d in df["date"].tolist()]
    n = len(close)

    end = n - horizon * (segment - 1)
    start_h = end - horizon          # 预测段起点
    start_t = start_h - train        # 训练段起点
    if start_t < 10 or start_h < 0 or end > n:
        raise ValueError(f"数据不足：需要至少 {train + horizon * segment + 10} 根日线，实际 {n} 根")

    hist = close[start_t:start_h]
    actual = close[start_h:end]
    hist_dates = dates[start_t:start_h]
    actual_dates = dates[start_h:end]

    preds = fit_methods(hist, horizon)
    base = float(hist[-1])

    methods = {}
    for k, p in preds.items():
        methods[k] = {
            "label": METHOD_LABELS.get(k, k),
            "pred": [round(float(v), 2) for v in p],
            "score": _score(p, actual, base),
        }

    # 真实段的波动率区间（作为"参考通道"看真实值是否落在历史波动范围内）
    rets = np.diff(np.log(hist))
    vol = float(np.std(rets)) if len(rets) else 0.0
    sd = vol * (horizon ** 0.5)

    best = min(methods.items(), key=lambda kv: kv[1]["score"]["mape"]) if methods else (None, None)

    return {
        "ok": True,
        "train": train,
        "horizon": horizon,
        "segment": segment,
        "base_date": hist_dates[-1] if hist_dates else None,
        "base_price": round(base, 2),
        "actual_end": round(float(actual[-1]), 2),
        "actual_change_pct": round(float(actual[-1] / base - 1) * 100, 2),
        "hist_dates": hist_dates,
        "hist_prices": [round(float(v), 2) for v in hist],
        "actual_dates": actual_dates,
        "actual_prices": [round(float(v), 2) for v in actual],
        "methods": methods,
        "best_method": best[0],
        "volatility_band": {
            "sigma_period": round(sd * 100, 2),
            "upper": round(base * float(np.exp(sd)), 2),
            "lower": round(base * float(np.exp(-sd)), 2),
        },
        "note": "预测段（后 %d 个交易日）在拟合时完全不可见，日期取自真实交易日" % horizon,
    }


def rolling_blindtest(df, train=60, horizon=30, segments=5):
    """多段滚动盲测：从最近一段往前连做 segments 段，看结论是否稳定"""
    rows = []
    for seg in range(1, segments + 1):
        try:
            r = blind_test(df, train=train, horizon=horizon, segment=seg)
        except ValueError:
            break
        rows.append({
            "segment": seg,
            "window": f"{r['base_date']} → {r['actual_dates'][-1]}",
            "actual_change_pct": r["actual_change_pct"],
            "methods": {k: v["score"] for k, v in r["methods"].items()},
            "best": r["best_method"],
        })
    if not rows:
        return {"ok": False, "error": "数据不足，无法滚动盲测"}

    summary = {}
    for key in METHOD_LABELS:
        mapes = [r["methods"][key]["mape"] for r in rows if key in r["methods"]]
        hits = [1 if r["methods"][key]["dir_hit"] else 0 for r in rows if key in r["methods"]]
        if mapes:
            summary[key] = {
                "label": METHOD_LABELS[key],
                "avg_mape": round(float(np.mean(mapes)), 2),
                "dir_rate": round(float(np.mean(hits) * 100), 1),
                "samples": len(mapes),
            }
    ranked = sorted(summary.items(), key=lambda kv: kv[1]["avg_mape"])
    return {
        "ok": True,
        "train": train,
        "horizon": horizon,
        "segments": rows,
        "summary": summary,
        "rank": [k for k, _ in ranked],
        "note": f"共 {len(rows)} 段，每段训练 {train} 日 → 盲测 {horizon} 日",
    }


# ---------------- 带缓存的成绩单（给外推图用） ----------------
_EVAL_CACHE = {}


def quick_eval(df, code="", train=60, horizon=30, segments=6):
    """该股「外推方法」的历史成绩单（缓存：同股票 + 同数据末日期只算一次）"""
    key = (code, train, horizon, segments, len(df), str(df["date"].iloc[-1])[:10])
    if key in _EVAL_CACHE:
        return _EVAL_CACHE[key]
    try:
        r = rolling_blindtest(df, train, horizon, segments)
    except Exception as e:
        return {"ok": False, "error": str(e)}

    sm = r.get("summary") or {}
    flat = sm.get("flat", {}).get("avg_mape")
    verdict = {}
    for k, v in sm.items():
        if flat is not None:
            verdict[k] = round(v["avg_mape"] - flat, 2)   # 正数=比赌不动更差
    out = {
        "ok": True,
        "segments": len(r.get("segments") or []),
        "train": train,
        "horizon": horizon,
        "summary": sm,
        "rank": r.get("rank"),
        "best": (r.get("rank") or [None])[0],
        "vs_flat": verdict,
        "conclusion": _conclude(sm, verdict),
    }
    _EVAL_CACHE[key] = out
    return out


def _conclude(sm, vs_flat):
    """把成绩单翻译成一句人话"""
    if not sm:
        return "样本不足，无法评估"
    best = min(sm.items(), key=lambda kv: kv[1]["avg_mape"])
    flat = sm.get("flat")
    parts = [f"{best[1]['label']} 平均误差 {best[1]['avg_mape']}%"]
    if flat:
        parts.append(f"「赌不动」{flat['avg_mape']}%")
    lin = sm.get("linear")
    if lin and flat:
        d = lin["avg_mape"] - flat["avg_mape"]
        parts.append(f"线性外推{'差' if d > 0 else '好'} {abs(round(d, 2))} 个百分点")
    dirs = [v["dir_rate"] for v in sm.values() if v.get("dir_rate") is not None]
    if dirs:
        parts.append(f"方向命中率 {min(dirs):.0f}%~{max(dirs):.0f}%")
    return "；".join(parts) + "。结论：任何单一方法的方向判断都不可靠，请把外推当区间参考而非点位预测。"
