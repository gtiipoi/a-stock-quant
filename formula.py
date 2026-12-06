# -*- coding: utf-8 -*-
"""
formula.py —— 类通达信公式解析器
================================================================
让你像在通达信里一样写条件，工具帮你算出哪些股票满足。

支持的变量：
    C / CLOSE    收盘价          O / OPEN     开盘价
    H / HIGH     最高价          L / LOW      最低价
    V / VOL      成交量（手）    AMOUNT       成交额
    PCT          当日涨跌幅(%)

支持的函数：
    MA(X,N)        N 日均值              EMA(X,N)      N 日指数均线
    REF(X,N)       N 日前的值            CROSS(A,B)    A 上穿 B（金叉）
    HHV(X,N)       N 日最高              LLV(X,N)      N 日最低
    SUM(X,N)       N 日求和              STD(X,N)      N 日标准差
    MAX(A,B)       较大值                MIN(A,B)      较小值
    ABS(X)         绝对值                IF(C,A,B)     条件选值
    COUNT(COND,N)  N 日内满足条件的次数    BARSLAST(COND) 距上次满足的天数

支持的运算：
    + - * /  >  <  >=  <=  ==  !=  AND  OR  NOT  ()

示例：
    MA(C,20) > MA(C,60)                             多头排列
    CROSS(MA(C,5), MA(C,20))                        5日线上穿20日线（金叉）
    V > MA(V,5) * 2 AND C > O                       放量上涨
    (C-LLV(L,20))/(HHV(H,20)-LLV(L,20)) < 0.2       处于 20 日低位
    COUNT(C > MA(C,20), 10) >= 8                    10 天里至少 8 天站上 20 日线

实现方式：用 Python ast 解析语法树，只放行白名单节点（Name/Num/BinOp/
Compare/BoolOp/Call/UnaryOp），求值对象是 pandas Series，所以天然支持向量化。
"""

import ast
import re

import numpy as np
import pandas as pd

# 变量别名 → 真实列名
VARS = {
    "C": "close", "CLOSE": "close",
    "O": "open", "OPEN": "open",
    "H": "high", "HIGH": "high",
    "L": "low", "LOW": "low",
    "V": "volume", "VOL": "volume",
    "AMOUNT": "amount",
    "PCT": "pct",
}

# 允许的 AST 节点（白名单，防止执行任意代码）
SAFE_NODES = (
    ast.Expression, ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare,
    ast.Call, ast.Name, ast.Constant, ast.Load,
    ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Mod, ast.Pow,
    ast.USub, ast.UAdd, ast.Not,
    ast.And, ast.Or,
    ast.Gt, ast.Lt, ast.GtE, ast.LtE, ast.Eq, ast.NotEq,
)

FORMULA_EXAMPLES = [
    {"name": "多头排列", "expr": "MA(C,5) > MA(C,10) AND MA(C,10) > MA(C,20) AND MA(C,20) > MA(C,60)"},
    {"name": "5日线上穿20日线", "expr": "CROSS(MA(C,5), MA(C,20))"},
    {"name": "放量上涨", "expr": "V > MA(V,5) * 2 AND C > O AND PCT > 2"},
    {"name": "20日低位", "expr": "(C - LLV(L,20)) / (HHV(H,20) - LLV(L,20)) < 0.2"},
    {"name": "20日高位", "expr": "(C - LLV(L,20)) / (HHV(H,20) - LLV(L,20)) > 0.8"},
    {"name": "站稳20日线", "expr": "COUNT(C > MA(C,20), 10) >= 8"},
    {"name": "缩量回调", "expr": "C < REF(C,1) AND V < MA(V,5) * 0.7"},
    {"name": "突破20日新高", "expr": "C >= HHV(H, 20)"},
    {"name": "单日暴涨", "expr": "PCT > 5"},
    {"name": "均线粘合", "expr": "ABS(MA(C,5) - MA(C,20)) / C < 0.02"},
]


class FormulaError(ValueError):
    pass


def _to_series(v, index):
    """把标量广播成 Series，方便统一运算"""
    if isinstance(v, pd.Series):
        return v
    return pd.Series(v, index=index, dtype="float64")


class Evaluator:
    def __init__(self, df: pd.DataFrame):
        self.df = df.reset_index(drop=True)
        self.index = self.df.index
        self.series_cache = {}

    def var(self, name: str) -> pd.Series:
        key = name.upper()
        if key not in VARS:
            raise FormulaError(f"未知变量 {name}（可用：{', '.join(sorted(VARS))}）")
        col = VARS[key]
        if col not in self.df.columns:
            raise FormulaError(f"数据缺少 {col} 列")
        if col not in self.series_cache:
            self.series_cache[col] = pd.to_numeric(self.df[col], errors="coerce")
        return self.series_cache[col]

    # ── 函数库 ──
    def call(self, fn: str, args: list):
        f = fn.upper()
        idx = self.index

        def S(x):
            return _to_series(x, idx)

        if f == "MA":
            x, n = S(args[0]), int(args[1])
            return x.rolling(max(1, n)).mean()
        if f == "EMA":
            x, n = S(args[0]), int(args[1])
            return x.ewm(span=max(1, n), adjust=False).mean()
        if f == "REF":
            x, n = S(args[0]), int(args[1])
            return x.shift(max(0, n))
        if f == "HHV":
            x, n = S(args[0]), int(args[1])
            return x.rolling(max(1, n)).max()
        if f == "LLV":
            x, n = S(args[0]), int(args[1])
            return x.rolling(max(1, n)).min()
        if f == "SUM":
            x, n = S(args[0]), int(args[1])
            return x.rolling(max(1, n)).sum()
        if f == "STD":
            x, n = S(args[0]), int(args[1])
            return x.rolling(max(1, n)).std()
        if f == "MAX":
            return np.maximum(S(args[0]), S(args[1]))
        if f == "MIN":
            return np.minimum(S(args[0]), S(args[1]))
        if f == "ABS":
            return S(args[0]).abs()
        if f == "IF":
            cond, a, b = S(args[0]), S(args[1]), S(args[2])
            return np.where(cond.fillna(False), a, b)
        if f == "CROSS":
            a, b = S(args[0]), S(args[1])
            return (a > b) & (a.shift(1) <= b.shift(1))
        if f == "COUNT":
            cond, n = S(args[0]).astype(bool), int(args[1])
            return cond.rolling(max(1, n)).sum()
        if f == "BARSLAST":
            cond = S(args[0]).astype(bool)
            out, cnt = [], 999
            for v in cond:
                cnt = 0 if v else cnt + 1
                out.append(min(cnt, 999))
            return pd.Series(out, index=idx)
        raise FormulaError(f"未知函数 {fn}")

    # ── AST 求值 ──
    def eval_node(self, node):
        if isinstance(node, ast.Expression):
            return self.eval_node(node.body)

        if isinstance(node, ast.Constant):
            return float(node.value)

        if isinstance(node, ast.Name):
            return self.var(node.id)

        if isinstance(node, ast.UnaryOp):
            v = self.eval_node(node.operand)
            if isinstance(node.op, ast.USub):
                return -v
            if isinstance(node.op, ast.UAdd):
                return v
            if isinstance(node.op, ast.Not):
                return ~_to_series(v, self.index).astype(bool)
            raise FormulaError("不支持的一元运算")

        if isinstance(node, ast.BinOp):
            a, b = self.eval_node(node.left), self.eval_node(node.right)
            op = node.op
            if isinstance(op, ast.Add):
                return a + b
            if isinstance(op, ast.Sub):
                return a - b
            if isinstance(op, ast.Mult):
                return a * b
            if isinstance(op, ast.Div):
                return a / b
            if isinstance(op, ast.Mod):
                return a % b
            if isinstance(op, ast.Pow):
                return a ** b
            raise FormulaError("不支持的二元运算")

        if isinstance(node, ast.BoolOp):
            vals = [self.eval_node(v) for v in node.values]
            out = _to_series(vals[0], self.index).astype(bool)
            for v in vals[1:]:
                if isinstance(node.op, ast.And):
                    out = out & _to_series(v, self.index).astype(bool)
                else:
                    out = out | _to_series(v, self.index).astype(bool)
            return out

        if isinstance(node, ast.Compare):
            left = self.eval_node(node.left)
            result = None
            for op, comp in zip(node.ops, node.comparators):
                right = self.eval_node(comp)
                if isinstance(op, ast.Gt):
                    r = left > right
                elif isinstance(op, ast.Lt):
                    r = left < right
                elif isinstance(op, ast.GtE):
                    r = left >= right
                elif isinstance(op, ast.LtE):
                    r = left <= right
                elif isinstance(op, ast.Eq):
                    r = left == right
                elif isinstance(op, ast.NotEq):
                    r = left != right
                else:
                    raise FormulaError("不支持的比较运算")
                result = r if result is None else (result & r)
                left = right
            return result

        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name):
                raise FormulaError("不支持的方法调用")
            fname = node.func.id
            args = [self.eval_node(a) for a in node.args]
            return self.call(fname, args)

        raise FormulaError(f"不支持的语法：{type(node).__name__}")

    def evaluate(self, expr: str) -> pd.Series:
        expr = (expr or "").strip()
        if not expr:
            raise FormulaError("公式为空")

        # 中文化：允许写中文逻辑词
        e = expr.replace("&&", " and ").replace("||", " or ")
        e = re.sub(r"\bAND\b", " and ", e, flags=re.I)
        e = re.sub(r"\bOR\b", " or ", e, flags=re.I)
        e = re.sub(r"\bNOT\b", " not ", e, flags=re.I)
        # 单等号当比较（通达信习惯）
        e = re.sub(r"(?<![<>=!])=(?!=)", "==", e)

        try:
            tree = ast.parse(e, mode="eval")
        except SyntaxError as err:
            raise FormulaError(f"语法错误：{err.msg}")

        for node in ast.walk(tree):
            if not isinstance(node, SAFE_NODES):
                raise FormulaError(f"不支持的语法节点：{type(node).__name__}")

        val = self.eval_node(tree)
        s = _to_series(val, self.index)
        return s


def evaluate(df: pd.DataFrame, expr: str) -> dict:
    """对单只股票求值，返回最近 N 天的命中情况"""
    try:
        ev = Evaluator(df)
        series = ev.evaluate(expr)
    except FormulaError as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:120]}"}

    s = pd.to_numeric(series, errors="coerce")
    bools = s.fillna(0).astype(bool)
    hits = int(bools.sum())
    recent = bools.tail(20).tolist()
    dates = df["date"].tail(20).tolist() if "date" in df.columns else []

    return {
        "ok": True,
        "expr": expr,
        "hits": hits,
        "total": len(s),
        "hit_rate": round(hits / len(s) * 100, 2) if len(s) else 0,
        "last": bool(bools.iloc[-1]) if len(bools) else None,
        "recent": [{"date": d, "hit": bool(b)} for d, b in zip(dates, recent)],
        "series_tail": [None if pd.isna(x) else round(float(x), 3) for x in s.tail(60)],
    }


def scan(code_df_provider, codes: list, expr: str, max_n: int = 60) -> dict:
    """批量扫描：对 codes 里每只票求值，返回命中的。

    code_df_provider(code) -> DataFrame  由调用方提供取数函数（便于缓存）
    """
    ev = None
    try:
        ev = Evaluator(pd.DataFrame({"close": [0], "open": [0], "high": [0],
                                     "low": [0], "volume": [0]}))
        ev.evaluate(expr)   # 先校验语法，避免每只票都报同一个错
    except Exception as e:
        return {"ok": False, "error": str(e), "hits": []}

    hits, errors = [], []
    for code in codes[:max_n]:
        try:
            df = code_df_provider(code)
            if df is None or len(df) < 30:
                continue
            series = Evaluator(df).evaluate(expr)
            s = pd.to_numeric(series, errors="coerce").fillna(0).astype(bool)
            if not len(s):
                continue
            if bool(s.iloc[-1]):
                hits.append({
                    "code": code,
                    "close": round(float(df["close"].iloc[-1]), 2),
                    "pct": round(float(df["pct"].iloc[-1]), 2) if "pct" in df.columns else None,
                    "hit_days": int(s.sum()),
                })
        except Exception as e:
            errors.append(f"{code}: {str(e)[:40]}")

    hits.sort(key=lambda x: -(x.get("pct") or 0))
    return {"ok": True, "expr": expr, "scanned": min(len(codes), max_n),
            "hits": hits, "errors": errors[:5]}
