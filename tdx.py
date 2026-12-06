# -*- coding: utf-8 -*-
"""
tdx.py —— 通达信本地数据源
================================================================
读通达信安装目录下的 .day 文件，完全离线、不受任何接口限流影响。

文件格式（每 32 字节一条记录）：
    偏移 0  日期     uint32   YYYYMMDD
    偏移 4  开盘价   uint32   单位 0.01 元
    偏移 8  最高价   uint32
    偏移 12 最低价   uint32
    偏移 16 收盘价   uint32
    偏移 20 成交额   float32  元
    偏移 24 成交量   uint32   股
    偏移 28 保留

路径：{TDX_HOME}/vipdoc/{sh|sz|bj}/lday/{sh600519|sz000001|bj830799}.day

⚠️ .day 是**不复权**数据。除权除息日会有价格跳空，
   所以它只作为"没网/限流时的兜底"，界面上要标注清楚。
"""

import struct
from pathlib import Path
from datetime import datetime

import numpy as np
import pandas as pd

RECORD_SIZE = 32

# 常见通达信安装目录（只扫这些关键词下的目录，避免全盘遍历）
TDX_HINTS = [
    "C:/new_tdx", "D:/new_tdx", "C:/zd_zsone", "D:/zd_zsone",
    "C:/通达信", "D:/通达信", "C:/TdxW", "D:/TdxW",
    "C:/Program Files/new_tdx", "D:/Program Files/new_tdx",
]
SCAN_KEYWORDS = ["tdx", "通达信", "zd_zsone", "tdxw", "vipdoc"]


def find_tdx_homes() -> list:
    """扫描本机，返回含 vipdoc 目录的通达信安装路径（vipdoc 是识别特征）"""
    found, seen = [], set()

    def has_vipdoc(p: Path) -> bool:
        try:
            return (p / "vipdoc").is_dir()
        except Exception:
            return False

    for h in TDX_HINTS:
        p = Path(h)
        if p.is_dir() and has_vipdoc(p) and str(p) not in seen:
            seen.add(str(p))
            found.append(str(p).replace("\\", "/"))

    if found:
        return found

    import string
    for letter in string.ascii_uppercase:
        root = Path(f"{letter}:/")
        if not root.exists():
            continue
        try:
            for d1 in root.iterdir():
                if not d1.is_dir() or str(d1) in seen:
                    continue
                if has_vipdoc(d1):
                    seen.add(str(d1))
                    found.append(str(d1).replace("\\", "/"))
                    continue
                low = d1.name.lower()
                if not any(k in low for k in SCAN_KEYWORDS):
                    continue
                try:
                    for d2 in d1.iterdir():
                        if d2.is_dir() and str(d2) not in seen and has_vipdoc(d2):
                            seen.add(str(d2))
                            found.append(str(d2).replace("\\", "/"))
                except Exception:
                    pass
        except Exception:
            pass
    return found


def market_of(code: str) -> str:
    c = str(code).split(".")[0]
    if c.startswith(("60", "68", "51", "58", "50", "11", "13", "20", "9")):
        return "sh"
    if c.startswith(("8", "4", "92")):
        return "bj"
    return "sz"


def find_day_file(code: str) -> str | None:
    """按代码找 .day 文件绝对路径"""
    c = str(code).split(".")[0].zfill(6)
    mk = market_of(c)
    fname = f"{mk}{c}.day"
    for home in find_tdx_homes():
        p = Path(home) / "vipdoc" / mk / "lday" / fname
        if p.exists():
            return str(p)
    return None


def read_day_file(path: str) -> pd.DataFrame:
    """解析 .day 文件 → DataFrame(date/open/high/low/close/volume/amount)"""
    p = Path(path)
    n = p.stat().st_size // RECORD_SIZE
    if n <= 0:
        raise RuntimeError(f"{p.name} 是空文件")

    with open(p, "rb") as f:
        raw = f.read(n * RECORD_SIZE)

    rows = []
    for i in range(n):
        off = i * RECORD_SIZE
        date_i, o, h, l, c, amount, vol, _ = struct.unpack(
            "<IIIIIfII", raw[off:off + RECORD_SIZE])
        if date_i < 19900101 or date_i > 20991231:
            continue
        rows.append((date_i, o / 100.0, h / 100.0, l / 100.0, c / 100.0,
                     float(amount), int(vol)))

    if not rows:
        raise RuntimeError(f"{p.name} 解析后没有有效记录")

    df = pd.DataFrame(rows, columns=["date_i", "open", "high", "low", "close",
                                     "amount", "volume"])
    df["date"] = pd.to_datetime(df["date_i"].astype(str), format="%Y%m%d", errors="coerce")
    df = df.dropna(subset=["date"]).sort_values("date").reset_index(drop=True)
    df["date"] = df["date"].dt.strftime("%Y-%m-%d")
    df = df.drop(columns=["date_i"])

    # 通达信 volume 单位是"股"，我们统一用"手"会更贴近 akshare 口径
    df["volume"] = df["volume"] / 100.0
    df["turnover"] = np.nan
    return df


def load_tdx(code: str) -> pd.DataFrame:
    """加载一只票的通达信日线（不复权）"""
    f = find_day_file(code)
    if not f:
        raise FileNotFoundError("没有找到通达信 .day 文件（本机可能没装通达信）")
    df = read_day_file(f)
    df.attrs["source"] = "tdx_local"
    df.attrs["adjust"] = "none"
    df.attrs["file"] = f
    return df


def status() -> dict:
    """给界面用：通达信是否可用、装在哪、有多少只票的数据"""
    homes = find_tdx_homes()
    info = {"available": bool(homes), "homes": homes, "markets": {}}
    for home in homes[:1]:
        for mk in ("sh", "sz", "bj"):
            d = Path(home) / "vipdoc" / mk / "lday"
            if d.is_dir():
                try:
                    info["markets"][mk] = len(list(d.glob("*.day")))
                except Exception:
                    info["markets"][mk] = 0
    return info
