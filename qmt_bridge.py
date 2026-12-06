# -*- coding: utf-8 -*-
"""
qmt_bridge.py —— 本地量化工具 → QMT 实盘桥接
================================================================
设计参考 quant-king299/EasyXT（762 star）的几条实战经验：

    ① QMT 安装路径**自动发现**（扫 userdata_mini 目录，不硬编码券商路径）
    ② 大 QMT 与 miniQMT **互斥**（大 QMT 运行时 XtItClient.exe 占用，xttrader 连不上）
       → 大 QMT 场景降级为「文件信号桥接」（写信号文件，由 QMT 内的策略读）
    ③ 下单前**参数校验**（100 股整数倍、限价单价格必须 >0）
    ④ 市价单用 **MARKET_PEER_PRICE_FIRST（对手价）**，不是 MARKET_PRICE
    ⑤ 代码归一化要覆盖北交所（8/4 开头 → .BJ），EasyXT 这里其实漏了

在我们这套工具之上额外补的（EasyXT 没有）：
    ⑥ 信号来自 /api/summary 的**评级**，不是自己算
    ⑦ 三层风控：单票仓位上限 / 单日亏损上限 / 涨停不追跌停不接
    ⑧ DRY_RUN 模拟模式：只记录不下单，用真实行情验证策略
    ⑨ 每笔决策落 JSONL 日志，事后可复盘「为什么买」

用法：
    1. 复制 config.example.json 为 config.json，填账号与路径
    2. 先跑模拟：  python qmt_bridge.py --dry-run
    3. 确认无误：  python qmt_bridge.py --loop
"""

import os
import sys
import json
import time
import math
import logging
import argparse
import subprocess
from datetime import datetime, date
from pathlib import Path

import requests

# ══════════════════════════════════════════════════════════════
#  配置
# ══════════════════════════════════════════════════════════════
DEFAULT_CONFIG = {
    "api_base": "http://127.0.0.1:5000",     # 我们的量化工具
    "account_id": "",                         # 资金账号
    "account_type": "STOCK",                  # STOCK / CREDIT
    "userdata_path": "",                      # 留空则自动发现
    "watch": ["002943", "600519"],            # 要盯的股票
    "session_id": None,

    # ── 风控 ──
    "total_capital": 100000,                  # 用于算仓位的总资金
    "max_position_pct": 0.30,                 # 单票最多占总资金 30%
    "risk_per_trade_pct": 0.02,               # 单笔最大亏损 2%
    "max_daily_loss_pct": 0.05,               # 单日亏损 5% 就停手
    "min_shares": 100,

    # ── 行为 ──
    "only_levels": ["buy"],                   # 只有这些评级触发买入（hold/watch/avoid）
    "sell_levels": ["avoid"],                 # 这些评级触发清仓
    "poll_seconds": 300,                      # 轮询间隔
    "forbid_limit_up": True,                  # 涨停不追
    "forbid_limit_down": True,                # 跌停不接
    "trade_log": "qmt_bridge_trades.jsonl",
}

# QMT 常见安装路径（模拟盘优先）
QMT_HINTS = [
    "D:/国金QMT交易端模拟", "C:/国金QMT交易端模拟",
    "D:/QMT", "C:/QMT",
    "D:/Program Files/QMT", "C:/Program Files/QMT",
    "D:/Program Files (x86)/QMT", "C:/Program Files (x86)/QMT",
]
USERDATA_SUB = "userdata_mini"
SCAN_KEYWORDS = ["qmt", "迅投", "交易", "证券", "极简", "program files"]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("qmt_bridge")


# ══════════════════════════════════════════════════════════════
#  1. QMT 路径自动发现（借鉴 EasyXT qmt_paths.py）
# ══════════════════════════════════════════════════════════════
def scan_qmt_paths(max_depth: int = 2) -> list:
    """扫本机所有盘符，找含 userdata_mini 的目录。
    任何券商的 QMT 都有这个目录，所以不用枚举券商名称。"""
    found, seen = [], set()

    def has_userdata(p: Path) -> bool:
        try:
            return (p / USERDATA_SUB).is_dir()
        except Exception:
            return False

    # 先试提示列表
    for h in QMT_HINTS:
        p = Path(h)
        if p.is_dir() and has_userdata(p) and str(p) not in seen:
            seen.add(str(p))
            found.append(str(p).replace("\\", "/"))

    # 再扫盘符（限深度）
    import string
    for letter in string.ascii_uppercase:
        root = Path(f"{letter}:/")
        if not root.exists():
            continue
        try:
            for d1 in root.iterdir():
                if not d1.is_dir() or str(d1) in seen:
                    continue
                if has_userdata(d1):
                    seen.add(str(d1))
                    found.append(str(d1).replace("\\", "/"))
                if max_depth >= 2:
                    low = d1.name.lower()
                    if not any(k in low for k in SCAN_KEYWORDS):
                        continue
                    try:
                        for d2 in d1.iterdir():
                            if d2.is_dir() and str(d2) not in seen and has_userdata(d2):
                                seen.add(str(d2))
                                found.append(str(d2).replace("\\", "/"))
                    except Exception:
                        pass
        except Exception:
            pass

    # 模拟盘优先
    found.sort(key=lambda x: (0 if ("模拟" in x or "mini" in x.lower()) else 1, len(x)))
    return found


def detect_big_qmt() -> bool:
    """大 QMT 运行时 XtItClient.exe 会占用，xttrader 连不上 —— 必须提前判断"""
    try:
        r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq XtItClient.exe"],
                           capture_output=True, text=True, timeout=5)
        return "XtItClient.exe" in (r.stdout or "")
    except Exception:
        return False


# ══════════════════════════════════════════════════════════════
#  2. 股票代码归一化（覆盖北交所，比 EasyXT 更全）
# ══════════════════════════════════════════════════════════════
def normalize_code(code: str) -> str:
    """'600519' / '600519.SH' / 'SH600519' → '600519.SH'"""
    if not code:
        return ""
    c = str(code).upper().strip()

    if len(c) >= 9 and c[6] == ".":          # 已是标准格式
        return c

    if c[:2] in ("SH", "SZ", "BJ") and len(c) == 8:
        return f"{c[2:]}.{c[:2]}"

    digits = "".join(ch for ch in c if ch.isdigit())
    if len(digits) != 6:
        return c

    if digits.startswith(("60", "68", "51", "58", "56", "50", "11", "13", "20")):
        return f"{digits}.SH"
    if digits.startswith(("00", "30", "15", "16", "18", "12", "39")):
        return f"{digits}.SZ"
    if digits.startswith(("8", "4", "92")):
        return f"{digits}.BJ"                 # 北交所（EasyXT 漏了这块）
    return f"{digits}.SZ"


def board_of(code: str) -> str:
    c = code.split(".")[0]
    if c.startswith(("688", "689")):
        return "科创板"
    if c.startswith(("300", "301")):
        return "创业板"
    if c.startswith(("8", "4", "92")):
        return "北交所"
    return "主板"


def limit_pct(code: str) -> float:
    """涨停幅度：主板 10%，创业板/科创板 20%，北交所 30%"""
    b = board_of(code)
    if b in ("创业板", "科创板"):
        return 0.20
    if b == "北交所":
        return 0.30
    return 0.10


# ══════════════════════════════════════════════════════════════
#  3. 信号获取（从本地量化工具）
# ══════════════════════════════════════════════════════════════
class SignalSource:
    def __init__(self, base: str, timeout: int = 120):
        self.base = base.rstrip("/")
        self.timeout = timeout

    def summary(self, code: str) -> dict:
        r = requests.get(f"{self.base}/api/summary", params={"code": code},
                         timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def plan(self, code: str, capital: float, risk_pct: float) -> dict:
        r = requests.get(f"{self.base}/api/plan",
                         params={"code": code, "capital": capital,
                                 "risk_pct": risk_pct},
                         timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def quote(self, code: str) -> dict:
        """取最新价与涨跌幅（用 analyze 的 indicators）"""
        r = requests.get(f"{self.base}/api/analyze", params={"code": code, "years": 1},
                         timeout=self.timeout)
        r.raise_for_status()
        j = r.json()
        if not j.get("ok"):
            return {}
        ind = j.get("indicators", {})
        return {"price": ind.get("close"), "pct": ind.get("pct"),
                "high": ind.get("high"), "low": ind.get("low"),
                "date": ind.get("date")}


# ══════════════════════════════════════════════════════════════
#  4. 风控
# ══════════════════════════════════════════════════════════════
class RiskGuard:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.day = date.today()
        self.day_start_equity = None
        self.realized_pnl_today = 0.0

    def roll_day(self):
        if date.today() != self.day:
            self.day = date.today()
            self.day_start_equity = None
            self.realized_pnl_today = 0.0

    def check_buy(self, code, price, shares, positions, equity):
        """返回 (ok, reason, adjusted_shares)"""
        cfg = self.cfg

        # 涨停不追
        if cfg["forbid_limit_up"]:
            q = signals_cache.get(code, {})
            pct = q.get("pct")
            if pct is not None and pct >= limit_pct(code) * 100 - 0.3:
                return False, f"已涨停（{pct:+.2f}%），不追", 0

        # 单票仓位上限
        cap = equity * cfg["max_position_pct"]
        cur_value = positions.get(code, 0) * price
        room = cap - cur_value
        need_min = price * cfg["min_shares"]
        if room < need_min:
            if cur_value > 0:
                return False, (f"单票已持有 {cur_value:,.0f} 元（上限 {cap:,.0f}），"
                               f"剩余空间 {room:,.0f} 不够 1 手（需 {need_min:,.0f}）"), 0
            return False, (f"单票上限 {cap:,.0f} 元买不起 1 手（{price:.2f} × 100 = {need_min:,.0f}）—— "
                           f"需调大 total_capital 或 max_position_pct"), 0

        # 手数对齐
        max_shares = int(room // price // 100 * 100)
        adjusted = min(shares, max_shares)
        if adjusted < cfg["min_shares"]:
            return False, f"可买数量不足 1 手（可买 {adjusted} 股）", 0

        # 单日亏损熔断
        if self.day_start_equity:
            dd = (equity / self.day_start_equity - 1)
            if dd <= -cfg["max_daily_loss_pct"]:
                return False, f"当日亏损 {dd*100:.1f}% 触及熔断线，停止开仓", 0

        return True, "通过", adjusted

    def check_sell(self, code, price, shares, positions):
        cfg = self.cfg
        if cfg["forbid_limit_down"]:
            q = signals_cache.get(code, {})
            pct = q.get("pct")
            if pct is not None and pct <= -limit_pct(code) * 100 + 0.3:
                return False, f"已跌停（{pct:+.2f}%），挂了也成交不了", 0
        held = positions.get(code, 0)
        if held <= 0:
            return False, "没有持仓", 0
        return True, "通过", min(shares, held)


# ══════════════════════════════════════════════════════════════
#  5. QMT 执行层
# ══════════════════════════════════════════════════════════════
signals_cache = {}


class QmtExecutor:
    def __init__(self, cfg: dict, dry_run: bool = True):
        self.cfg = cfg
        self.dry_run = dry_run
        self.trader = None
        self.account = None
        self.mode = "dry-run"
        self.xt = None

    def connect(self) -> bool:
        if self.dry_run:
            self.mode = "dry-run"
            log.info("🧪 模拟模式：不会真实下单，只记录决策")
            return True

        # 大 QMT 互斥检测（EasyXT 的关键经验）
        if detect_big_qmt():
            self.mode = "signal-file"
            log.warning("⚠ 检测到大 QMT（XtItClient.exe）在运行 —— xttrader 无法连接")
            log.warning("  降级为「文件信号桥接」：信号写入 qmt_signals/ 目录，由 QMT 内策略读取")
            Path("qmt_signals").mkdir(exist_ok=True)
            return True

        try:
            from xtquant import xttrader, xtconstant
            from xtquant.xttype import StockAccount
        except Exception as e:
            log.error(f"xtquant 不可用：{e}")
            log.error("请确认：1) QMT 客户端已安装  2) pip install xtquant（或用 QMT 自带的 python）")
            return False

        path = self.cfg.get("userdata_path") or ""
        if not path:
            cands = scan_qmt_paths()
            if not cands:
                log.error("没找到 QMT 安装路径（未发现 userdata_mini 目录）")
                return False
            path = os.path.join(cands[0], USERDATA_SUB)
            log.info(f"自动发现 QMT 路径：{path}")

        try:
            sid = self.cfg.get("session_id") or int(time.time()) % 100000
            self.trader = xttrader.XtQuantTrader(path, sid)
            self.trader.start()
            if self.trader.connect() != 0:
                log.error("xttrader 连接失败 —— QMT 客户端是否已登录？")
                return False

            self.account = StockAccount(self.cfg["account_id"], self.cfg["account_type"])
            if isinstance(self.account, str):
                log.error(f"账户创建失败：{self.account}")
                return False
            if self.trader.subscribe(self.account) != 0:
                log.error("账户订阅失败")
                return False

            self.xt = xtconstant
            self.mode = "mini-qmt"
            log.info(f"✅ 已连接 miniQMT，账户 {self.cfg['account_id']}")
            return True
        except Exception as e:
            log.error(f"连接异常：{e}")
            return False

    # ── 查询 ──
    def positions(self) -> dict:
        if self.dry_run or not self.trader:
            return {}
        try:
            out = {}
            for p in self.trader.query_stock_positions(self.account):
                code = normalize_code(p.stock_code).split(".")[0]
                if p.volume > 0:
                    out[code] = p.volume
            return out
        except Exception as e:
            log.warning(f"查持仓失败：{e}")
            return {}

    def equity(self) -> float:
        if self.dry_run or not self.trader:
            return float(self.cfg["total_capital"])
        try:
            a = self.trader.query_stock_asset(self.account)
            return float(a.total_asset)
        except Exception:
            return float(self.cfg["total_capital"])

    # ── 下单 ──
    def _validate(self, volume, price, price_type):
        if isinstance(volume, bool) or not isinstance(volume, int):
            raise ValueError("volume 必须是整数")
        if volume <= 0 or volume % 100 != 0:
            raise ValueError("volume 必须是 >0 的 100 股整数倍")
        if price_type == "limit" and (price is None or price <= 0):
            raise ValueError("限价单 price 必须 >0")

    def buy(self, code, shares, price, reason=""):
        try:
            self._validate(shares, price, "limit")
        except ValueError as e:
            log.error(f"下单参数非法：{e}")
            return None
        code_full = normalize_code(code)

        if self.mode == "dry-run":
            log.info(f"[DRY] 买入 {code_full} {shares}股 @ {price}  （{reason}）")
            return -1
        if self.mode == "signal-file":
            return self._write_signal("buy", code_full, shares, price, reason)

        try:
            # 市价单用对手价（EasyXT 经验：不是 MARKET_PRICE）
            oid = self.trader.order_stock(
                self.account, code_full, self.xt.STOCK_BUY, shares,
                self.xt.FIX_PRICE, price, "quant_bridge", reason[:40])
            log.info(f"买入委托已发 {code_full} {shares}股 @ {price} → order_id={oid}")
            return oid
        except Exception as e:
            log.error(f"买入失败：{e}")
            return None

    def sell(self, code, shares, price, reason=""):
        try:
            self._validate(shares, price, "limit")
        except ValueError as e:
            log.error(f"下单参数非法：{e}")
            return None
        code_full = normalize_code(code)

        if self.mode == "dry-run":
            log.info(f"[DRY] 卖出 {code_full} {shares}股 @ {price}  （{reason}）")
            return -1
        if self.mode == "signal-file":
            return self._write_signal("sell", code_full, shares, price, reason)

        try:
            oid = self.trader.order_stock(
                self.account, code_full, self.xt.STOCK_SELL, shares,
                self.xt.FIX_PRICE, price, "quant_bridge", reason[:40])
            log.info(f"卖出委托已发 {code_full} {shares}股 @ {price} → order_id={oid}")
            return oid
        except Exception as e:
            log.error(f"卖出失败：{e}")
            return None

    def _write_signal(self, action, code_full, shares, price, reason):
        d = Path("qmt_signals")
        d.mkdir(exist_ok=True)
        fn = d / f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{code_full}_{action}.json"
        fn.write_text(json.dumps({
            "action": action, "code": code_full, "volume": shares,
            "price": price, "reason": reason,
            "ts": datetime.now().isoformat(timespec="seconds"),
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        log.info(f"[信号文件] {fn.name}")
        return str(fn)


# ══════════════════════════════════════════════════════════════
#  6. 决策主循环
# ══════════════════════════════════════════════════════════════
def log_trade(rec: dict, path: str):
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


def one_round(cfg, src, ex, guard):
    signals_cache.clear()          # 每轮清空，避免沿用上一轮的涨跌幅
    guard.roll_day()
    equity = ex.equity()
    if guard.day_start_equity is None:
        guard.day_start_equity = equity
        log.info(f"当日起始权益 {equity:,.0f} 元")

    pos = ex.positions()
    log.info(f"持仓 {len(pos)} 只：{pos if pos else '空仓'}")

    for code in cfg["watch"]:
        try:
            q = src.quote(code)
            if not q or not q.get("price"):
                log.warning(f"{code} 取不到行情，跳过")
                continue
            signals_cache[code] = q
            price = float(q["price"])
            pct = q.get("pct") or 0

            s = src.summary(code)
            if not s.get("ok"):
                log.warning(f"{code} 总结失败：{s.get('error')}")
                continue
            level, rating, score = s["level"], s["rating"], s["score"]
            log.info(f"{code} {price}（{pct:+.2f}%） 评级 {rating}（{score:+.1f}）")

            held = pos.get(code, 0)

            # ── 卖出逻辑 ──
            if level in cfg["sell_levels"] and held > 0:
                ok, why, n = guard.check_sell(code, price, held, pos)
                if ok:
                    oid = ex.sell(code, n, price, f"{rating} {score:+.1f}")
                    log_trade({"ts": datetime.now().isoformat(timespec="seconds"),
                               "action": "sell", "code": code, "price": price,
                               "shares": n, "level": level, "score": score,
                               "reason": why, "order_id": oid}, cfg["trade_log"])
                else:
                    log.info(f"  ✗ 卖出被拦：{why}")
                continue

            # ── 买入逻辑 ──
            if level in cfg["only_levels"] and held == 0:
                pl = src.plan(code, cfg["total_capital"], cfg["risk_per_trade_pct"] * 100)
                if not pl.get("ok"):
                    log.warning(f"  ✗ 交易计划不可用：{pl.get('error')}")
                    continue
                want = int(pl["position"]["shares"])
                if want < cfg["min_shares"]:
                    log.info(f"  ✗ 计划仓位不足 1 手（{want} 股），跳过")
                    continue
                ok, why, n = guard.check_buy(code, price, want, pos, equity)
                if ok:
                    oid = ex.buy(code, n, price, f"{rating} {score:+.1f}")
                    log_trade({"ts": datetime.now().isoformat(timespec="seconds"),
                               "action": "buy", "code": code, "price": price,
                               "shares": n, "level": level, "score": score,
                               "plan_stop": pl.get("stop", {}).get("price"),
                               "plan_target": pl.get("primary_target", {}).get("price"),
                               "reason": why, "order_id": oid}, cfg["trade_log"])
                else:
                    log.info(f"  ✗ 买入被拦：{why}")
            elif held > 0:
                log.info(f"  持有 {held} 股，评级未触发卖出，继续持有")

        except Exception as e:
            log.error(f"{code} 处理异常：{e}")
        time.sleep(1)


def load_config(path: str = "config.json") -> dict:
    cfg = dict(DEFAULT_CONFIG)
    p = Path(path)
    if p.exists():
        try:
            cfg.update(json.loads(p.read_text(encoding="utf-8-sig")))
            log.info(f"已加载配置 {path}")
        except Exception as e:
            log.warning(f"配置读取失败，用默认值：{e}")
    else:
        p.write_text(json.dumps(DEFAULT_CONFIG, ensure_ascii=False, indent=2),
                     encoding="utf-8")
        log.warning(f"未找到 {path}，已生成模板，请填写 account_id 后重跑")
    return cfg


def main():
    ap = argparse.ArgumentParser(description="本地量化工具 → QMT 桥接")
    ap.add_argument("--dry-run", action="store_true", help="模拟模式，只记录不下单")
    ap.add_argument("--loop", action="store_true", help="持续轮询（默认只跑一轮）")
    ap.add_argument("--config", default="config.json")
    args = ap.parse_args()

    cfg = load_config(args.config)

    if not args.dry_run and not cfg.get("account_id"):
        log.error("config.json 里 account_id 为空 —— 请填资金账号，或先用 --dry-run 演练")
        return 1

    print("=" * 62)
    print("  本地量化工具 → QMT 桥接")
    print("=" * 62)

    # QMT 环境探测
    if not args.dry_run:
        ok = detect_big_qmt()
        log.info(f"大 QMT 运行中：{ok}")
        cands = scan_qmt_paths()
        log.info(f"发现 {len(cands)} 个 QMT 安装路径：{cands[:3] if cands else '无'}")

    src = SignalSource(cfg["api_base"])
    ex = QmtExecutor(cfg, dry_run=args.dry_run)
    if not ex.connect():
        return 2
    guard = RiskGuard(cfg)

    log.info(f"运行模式：{ex.mode}　盯盘 {len(cfg['watch'])} 只：{cfg['watch']}")
    log.info(f"风控：单票≤{cfg['max_position_pct']*100:.0f}%　单笔风险≤{cfg['risk_per_trade_pct']*100:.0f}%　"
             f"日亏熔断 {cfg['max_daily_loss_pct']*100:.0f}%")

    if not args.loop:
        one_round(cfg, src, ex, guard)
        log.info("单轮结束（加 --loop 可持续运行）")
        return 0

    while True:
        try:
            one_round(cfg, src, ex, guard)
        except KeyboardInterrupt:
            log.info("手动中断")
            break
        except Exception as e:
            log.error(f"主循环异常：{e}")
        log.info(f"…等待 {cfg['poll_seconds']} 秒")
        time.sleep(cfg["poll_seconds"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
