# -*- coding: utf-8 -*-
"""
portfolio_extra.py —— 持仓相关性 / 交易日志 / CSV 导入 / Excel 导出
================================================================
四个纯本地功能，不依赖外部接口。

    相关性    持有的几只票是不是同涨同跌（以为分散了其实重仓一个方向）
    交易日志  每笔交易记下"当时为什么买"，事后复盘看自己错在哪
    导入      从券商导出的 CSV 批量录入持仓
    导出      Excel 导出持仓和交易记录
"""

import csv
import io
import json
import time
from pathlib import Path

import numpy as np
import pandas as pd

BASE = Path(__file__).parent
JOURNAL_FILE = BASE / "journal.json"


# ══════════════════════════════════════════════════════════════
#  ① 持仓相关性
# ══════════════════════════════════════════════════════════════
def correlation(codes: list, days: int = 120, df_provider=None) -> dict:
    """算两两相关系数 + 风险提示

    df_provider(code) -> DataFrame（带 date/close）
    """
    codes = [str(c).zfill(6) for c in codes if c]
    if len(codes) < 2:
        return {"ok": True, "available": False,
                "note": "至少要有 2 只持仓才能算相关性"}

    series = {}
    for c in codes:
        try:
            df = df_provider(c)
            if df is None or len(df) < 30:
                continue
            d = df.tail(days)[["date", "close"]].copy()
            d["date"] = d["date"].astype(str).str[:10]
            d = d.drop_duplicates("date").set_index("date")["close"]
            series[c] = pd.to_numeric(d, errors="coerce")
        except Exception:
            continue

    if len(series) < 2:
        return {"ok": True, "available": False, "note": "凑不出两只票的数据"}

    mat = pd.DataFrame(series).dropna()
    if len(mat) < 30:
        return {"ok": True, "available": False, "note": "重叠的交易日太少（不足 30 天）"}

    # 用日收益率算（用价格算会虚高）
    rets = mat.pct_change().dropna()
    corr = rets.corr()

    pairs = []
    ks = list(corr.columns)
    for i in range(len(ks)):
        for j in range(i + 1, len(ks)):
            v = corr.iloc[i, j]
            if pd.isna(v):
                continue
            pairs.append({"a": ks[i], "b": ks[j], "corr": round(float(v), 3)})
    pairs.sort(key=lambda x: -x["corr"])

    high = [p for p in pairs if p["corr"] >= 0.8]
    neg = [p for p in pairs if p["corr"] <= -0.3]

    if high:
        verdict = (f"有 {len(high)} 对相关系数超过 0.8 —— 这几只基本同涨同跌，"
                   f"你以为分散了，其实是同一个仓位押注")
    elif pairs and pairs[0]["corr"] >= 0.6:
        verdict = f"相关性偏高（{pairs[0]['a']} vs {pairs[0]['b']} = {pairs[0]['corr']}），分散效果有限"
    elif neg:
        verdict = f"有 {len(neg)} 对负相关，能起到对冲作用"
    else:
        verdict = "持仓之间相关性不高，分散得还行"

    return {
        "ok": True, "available": True,
        "codes": ks, "matrix": [[round(float(v), 3) if not pd.isna(v) else None
                                 for v in row] for row in corr.values],
        "pairs": pairs,
        "high_pairs": high,
        "samples": len(mat),
        "verdict": verdict,
        "note": "用日收益率算的相关系数；0.8 以上视为高度同向，-0.3 以下视为反向",
    }


# ══════════════════════════════════════════════════════════════
#  ② 交易日志
# ══════════════════════════════════════════════════════════════
def _load_journal() -> dict:
    if not JOURNAL_FILE.exists():
        return {"entries": []}
    try:
        return json.loads(JOURNAL_FILE.read_text(encoding="utf-8-sig"))
    except Exception:
        return {"entries": []}


def _save_journal(d: dict):
    JOURNAL_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")


def journal_add(code: str, action: str, price: float = None, shares: int = None,
                reason: str = "", mood: str = "", date: str = None) -> dict:
    """记一条交易日志

    reason 是核心：当时为什么买/卖，一句话。事后复盘就看这个。
    """
    d = _load_journal()
    entry = {
        "id": int(time.time() * 1000),
        "date": date or time.strftime("%Y-%m-%d"),
        "code": str(code).zfill(6),
        "action": action,
        "price": price,
        "shares": shares,
        "reason": (reason or "").strip(),
        "mood": (mood or "").strip(),
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    d["entries"].append(entry)
    _save_journal(d)
    return {"ok": True, "entry": entry, "total": len(d["entries"])}


def journal_list(code: str = None, limit: int = 100) -> dict:
    d = _load_journal()
    items = d.get("entries", [])
    if code:
        code = str(code).zfill(6)
        items = [x for x in items if x.get("code") == code]
    items = sorted(items, key=lambda x: x.get("id", 0), reverse=True)[:limit]

    # 简单统计
    buy = [x for x in items if x.get("action") == "买入"]
    sell = [x for x in items if x.get("action") == "卖出"]
    with_reason = [x for x in items if x.get("reason")]
    return {
        "ok": True, "count": len(items),
        "items": items,
        "stats": {
            "buy": len(buy), "sell": len(sell),
            "with_reason": len(with_reason),
            "reason_rate": round(len(with_reason) / len(items) * 100, 0) if items else 0,
        },
        "note": "记的时候写清「为什么」，复盘才有用。只有操作没理由的日志等于没记",
    }


def journal_delete(entry_id: int) -> dict:
    d = _load_journal()
    before = len(d.get("entries", []))
    d["entries"] = [x for x in d.get("entries", []) if x.get("id") != entry_id]
    _save_journal(d)
    return {"ok": True, "removed": before - len(d["entries"])}


# ══════════════════════════════════════════════════════════════
#  ③ CSV 导入（券商 / 同花顺 / 东财 导出）
# ══════════════════════════════════════════════════════════════
# 常见列名映射（不同软件导出格式不一样）
COLMAP = {
    "code": ["证券代码", "股票代码", "代码", "证券代码(6位)", "code"],
    "name": ["证券名称", "股票名称", "名称", "name"],
    "shares": ["证券数量", "股票余额", "持股数量", "当前持仓", "数量", "shares"],
    "cost": ["成本价", "参考成本价", "摊薄成本价", "买入均价", "成本", "cost"],
    "price": ["当前价", "最新价", "现价", "市价", "price"],
}


def _guess_col(headers: list, key: str):
    for cand in COLMAP[key]:
        for h in headers:
            if cand in str(h):
                return h
    return None


def parse_positions_csv(text: str) -> dict:
    """解析持仓 CSV，返回可导入的记录"""
    text = text.strip()
    if not text:
        return {"ok": False, "error": "文件是空的"}

    # 尝试多种编码
    rows = None
    for enc in ("utf-8-sig", "gbk", "gb18030", "utf-8"):
        try:
            rd = csv.DictReader(io.StringIO(text))
            rows = list(rd)
            if rows:
                break
        except Exception:
            continue
    if not rows:
        return {"ok": False, "error": "解析不出表格内容，确认是 CSV 格式"}

    headers = list(rows[0].keys())
    col_code = _guess_col(headers, "code")
    col_shares = _guess_col(headers, "shares")
    col_cost = _guess_col(headers, "cost")

    if not col_code:
        return {"ok": False,
                "error": f"找不到「股票代码」列。实际列名：{headers[:8]}",
                "headers": headers}
    if not col_shares or not col_cost:
        return {"ok": False,
                "error": f"找不到「数量」或「成本价」列。实际列名：{headers[:8]}",
                "headers": headers}

    items, skipped = [], []
    for r in rows:
        raw = str(r.get(col_code) or "").strip().strip('"')
        # 交易所前缀 / 后缀
        for pre in ("SH", "SZ", "BJ", "sh", "sz", "bj"):
            if raw.startswith(pre):
                raw = raw[2:]
        for suf in (".SH", ".SZ", ".BJ", ".sh", ".sz", ".bj"):
            if raw.endswith(suf):
                raw = raw[:-3]
        code = "".join(ch for ch in raw if ch.isdigit())[:6]
        if len(code) != 6:
            skipped.append(str(r.get(col_code)))
            continue
        try:
            shares = float(str(r.get(col_shares) or "0").replace(",", ""))
            cost = float(str(r.get(col_cost) or "0").replace(",", ""))
        except Exception:
            skipped.append(code)
            continue
        if shares <= 0:
            continue
        items.append({
            "code": code,
            "name": str(r.get(_guess_col(headers, "name") or "") or "").strip(),
            "shares": int(shares),
            "cost": round(cost, 3),
        })

    return {
        "ok": True,
        "count": len(items),
        "items": items,
        "skipped": skipped[:10],
        "headers": headers,
        "note": f"识别 {len(items)} 条持仓；导入前请核对成本价和股数",
    }


# ══════════════════════════════════════════════════════════════
#  ④ Excel 导出
# ══════════════════════════════════════════════════════════════
def export_excel(report: dict, journal: dict = None) -> tuple:
    """导出持仓 + 交易日志到 Excel，返回 (bytes, filename)"""
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill, Alignment
        from openpyxl.utils import get_column_letter
    except ImportError:
        return None, "openpyxl 未安装（pip install openpyxl）"

    wb = Workbook()
    head_fill = PatternFill("solid", fgColor="1F3864")
    head_font = Font(color="FFFFFF", bold=True, size=11)

    def style_sheet(ws, headers):
        for i, h in enumerate(headers, 1):
            c = ws.cell(row=1, column=i, value=h)
            c.fill = head_fill
            c.font = head_font
            c.alignment = Alignment(horizontal="center")
            ws.column_dimensions[get_column_letter(i)].width = max(12, len(str(h)) * 2.2)
        ws.freeze_panes = "A2"

    # ── 持仓 ──
    ws = wb.active
    ws.title = "持仓"
    headers = ["代码", "名称", "股数", "成本价", "现价", "市值", "浮动盈亏", "盈亏%", "评级"]
    style_sheet(ws, headers)
    acc = report.get("account") or {}
    row = 2
    for x in (report.get("items") or []):
        vals = [x.get("code"), x.get("name"), x.get("shares"), x.get("cost"),
                x.get("price"), x.get("market_value"), x.get("pnl"),
                x.get("pnl_pct"), x.get("rating")]
        for i, v in enumerate(vals, 1):
            ws.cell(row=row, column=i, value=v)
        # 盈亏上色
        pnl = x.get("pnl")
        if isinstance(pnl, (int, float)):
            ws.cell(row=row, column=7).font = Font(color="C00000" if pnl < 0 else "00B050")
        row += 1

    # 汇总行
    row += 1
    for label, key in [("总资产", "total_assets"), ("总盈亏", "total_pnl"),
                       ("总盈亏%", "total_pnl_pct"), ("仓位%", "position_pct")]:
        ws.cell(row=row, column=1, value=label).font = Font(bold=True)
        ws.cell(row=row, column=2, value=acc.get(key))
        row += 1

    # ── 交易日志 ──
    if journal and journal.get("items"):
        ws2 = wb.create_sheet("交易日志")
        h2 = ["日期", "代码", "动作", "价格", "股数", "理由", "当时心态"]
        style_sheet(ws2, h2)
        for i, x in enumerate(journal["items"], 2):
            for j, k in enumerate(["date", "code", "action", "price", "shares", "reason", "mood"], 1):
                ws2.cell(row=i, column=j, value=x.get(k))
            ws2.column_dimensions["F"].width = 50
            ws2.column_dimensions["G"].width = 20

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)

    fname = f"持仓导出_{time.strftime('%Y%m%d_%H%M')}.xlsx"
    return buf.getvalue(), fname
