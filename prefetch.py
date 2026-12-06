# -*- coding: utf-8 -*-
"""
prefetch.py —— 全市场 K 线后台预取
================================================================
用途：把全市场 5200 只的日线慢慢拉进本地缓存（约 20~40 分钟），
之后「全市场扫描」就是秒开，能抓到「缓慢阴跌半年、最近悄悄止跌」的票。

特点：
- 后台线程跑，不阻塞任何接口
- 断点续传：已经拉过的（3 天内）跳过
- 进度可查、可中断
"""

import os
import time
import threading

_STATE = {
    "running": False,
    "done": 0,
    "total": 0,
    "skip": 0,
    "fail": 0,
    "started": None,
    "finished": None,
    "current": "",
    "elapsed": 0,
}
_LOCK = threading.Lock()
_STOP = {"flag": False}


def status() -> dict:
    """查进度"""
    with _LOCK:
        d = dict(_STATE)
    if d["running"] and d["started"]:
        d["elapsed"] = round(time.time() - d["started"], 1)
        if d["done"]:
            per = d["elapsed"] / d["done"]
            d["eta"] = round(per * (d["total"] - d["done"]), 1)
    return d


def stop() -> dict:
    _STOP["flag"] = True
    return {"ok": True, "msg": "已请求停止，当前批次跑完就停"}


def _cached(code: str, ttl: int) -> bool:
    """3 天内拉过的算已缓存"""
    try:
        import config
        p = os.path.join(config.CACHE_DIR, f"{code}_qfq.pkl")
        return os.path.exists(p) and time.time() - os.path.getmtime(p) < ttl
    except Exception:
        return False


def _run(codes, workers, ttl):
    global _STATE
    from concurrent.futures import ThreadPoolExecutor
    import quant as Q

    with _LOCK:
        _STATE.update({
            "running": True, "done": 0, "total": len(codes),
            "skip": 0, "fail": 0, "started": time.time(),
            "finished": None, "current": "", "elapsed": 0,
        })
    _STOP["flag"] = False

    def one(code):
        if _STOP["flag"]:
            return "stop"
        with _LOCK:
            _STATE["current"] = code
        if _cached(code, ttl):
            with _LOCK:
                _STATE["skip"] += 1
                _STATE["done"] += 1
            return "skip"
        try:
            Q.load_data(code)      # 内部自动写磁盘缓存
            with _LOCK:
                _STATE["done"] += 1
            return "ok"
        except Exception:
            with _LOCK:
                _STATE["fail"] += 1
                _STATE["done"] += 1
            return "fail"

    try:
        with ThreadPoolExecutor(max_workers=workers) as ex:
            list(ex.map(one, codes))
    except Exception:
        pass
    finally:
        with _LOCK:
            _STATE["running"] = False
            _STATE["finished"] = time.time()
            _STATE["current"] = ""
            _STATE["elapsed"] = round(time.time() - _STATE["started"], 1)


def start(workers: int = 12, ttl: int = 3 * 86400, limit: int = 0) -> dict:
    """启动后台预取

    workers: 并发数（默认 12，太高容易被数据源限流）
    ttl:     多少天内的缓存算「已拉过」（默认 3 天）
    limit:   只拉前 N 只（调试用，0=全部）
    """
    with _LOCK:
        if _STATE["running"]:
            return {"ok": False, "error": "已经在跑了", "status": dict(_STATE)}

    # 拿全市场代码
    try:
        import market
        snap = market.market_snapshot()
        rows = snap[0] if isinstance(snap, tuple) else snap
        codes = []
        for x in rows:
            c = str(x.get("code") or "").zfill(6)
            if c.isdigit() and len(c) == 6:
                codes.append(c)
        codes = list(dict.fromkeys(codes))
    except Exception as e:
        return {"ok": False, "error": f"拿不到全市场代码：{type(e).__name__}"}

    if not codes:
        return {"ok": False, "error": "全市场代码为空"}

    if limit:
        codes = codes[:limit]

    t = threading.Thread(target=_run, args=(codes, workers, ttl), daemon=True)
    t.start()
    return {"ok": True, "total": len(codes), "msg": f"已启动，共 {len(codes)} 只"}


def local_codes() -> list:
    """本地缓存里已有的所有代码"""
    out = []
    try:
        import config
        for f in os.listdir(config.CACHE_DIR):
            if f.endswith("_qfq.pkl"):
                c = f.replace("_qfq.pkl", "")
                if c.isdigit() and len(c) == 6:
                    out.append(c)
    except Exception:
        pass
    return sorted(out)


def coverage() -> dict:
    """本地覆盖率：已缓存多少 / 全市场多少"""
    local = local_codes()
    try:
        import market
        snap = market.market_snapshot()
        rows = snap[0] if isinstance(snap, tuple) else snap
        total = len({str(x.get("code") or "").zfill(6) for x in rows
                     if str(x.get("code") or "").isdigit()})
    except Exception:
        total = 5223
    return {
        "local": len(local),
        "total": total,
        "pct": round(len(local) / total * 100, 1) if total else 0,
    }
