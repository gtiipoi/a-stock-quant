# -*- coding: utf-8 -*-
"""
errors.py —— 把技术异常翻译成人话
================================================================
问题：以前出错直接抛给用户
    TypeError: unsupported operand type(s) for /: 'NoneType' and 'float'
用户看不懂，也不知道该干嘛。

目标：抛给用户的是
    「这只票今天没有成交数据，可能停牌了」
技术细节留在 detail 字段里，出问题能追。

设计原则：
    ① error 字段给人看 —— 说清"发生了什么" + "该怎么办"
    ② detail 字段给排查用 —— 原始异常类型和消息
    ③ 按接口路径给针对性建议 —— 新闻接口限流和 K 线接口失败，办法不一样
"""

import json
import re

# ── 接口 → 失败时的建议 ──
PATH_HINTS = {
    "/api/analyze": "换个股票代码试试；如果都失败，可能是行情源临时挂了，等几分钟",
    "/api/news": "新闻接口限流很常见，等 1~2 分钟再点一次",
    "/api/notices": "公告接口按日期拉，可能当天没有数据，换个日期试试",
    "/api/fundflow": "资金流接口在东财，限流时会有几十秒不可用",
    "/api/sentiment/follow": "雪球关注榜要拉 5660 只，本来就慢（30 秒以上），超时正常",
    "/api/sentiment/comment": "千股千评要拉 5209 只，约 40 秒，超时正常",
    "/api/holders": "股东户数是季度数据，新上市股票可能还没有",
    "/api/holders/jgdy": "机构调研要逐日拉取，慢是正常的",
    "/api/screener": "全市场筛选要先拉 5000+ 只的数据，超时就缩小条件范围",
    "/api/formula/scan": "公式扫描要逐只拉 K 线，数量多时慢是正常的",
    "/api/cyq": "筹码分布需要至少 250 天的历史数据",
    "/api/grid": "网格回测需要至少 60 天的历史数据",
    "/api/debate": "辩论要跑六个维度，40 秒左右，超时正常",
}


def _path_hint(path: str) -> str:
    for k, v in PATH_HINTS.items():
        if path.startswith(k):
            return v
    return ""


def humanize(exc: Exception, path: str = "") -> dict:
    """把异常翻译成人话

    返回 {"error": 人话, "detail": 技术细节, "hint": 怎么办, "kind": 分类}
    """
    name = type(exc).__name__
    raw = str(exc)[:300]
    hint = _path_hint(path)

    # ── 网络类 ──
    if name in ("ConnectTimeout", "ReadTimeout", "Timeout", "TimeoutError"):
        return {
            "error": "数据源响应太慢，超时了",
            "detail": raw,
            "hint": hint or "等一会儿再试，或者换个股票",
            "kind": "timeout",
        }
    if name in ("ConnectionError", "NewConnectionError", "MaxRetryError",
                "ProxyError", "SSLError"):
        return {
            "error": "连不上数据源（网络问题或被墙）",
            "detail": raw,
            "hint": "检查代理设置；国内行情源不需要代理，如果开了代理反而连不上",
            "kind": "network",
        }
    if name in ("HTTPError", "RetryError"):
        code = ""
        m = re.search(r"(\d{3})", raw)
        if m:
            code = m.group(1)
        if code in ("403", "429"):
            return {
                "error": "被数据源限流了（不是你的问题，是对方防爬）",
                "detail": raw,
                "hint": hint or "等 1~2 分钟再试。东财限流尤其常见，工具会自动切到新浪",
                "kind": "ratelimit",
            }
        if code.startswith("5"):
            return {
                "error": f"数据源服务器出错（HTTP {code}）",
                "detail": raw,
                "hint": "这是对方的问题，过一会儿再试",
                "kind": "server",
            }
        return {
            "error": f"数据源返回异常（HTTP {code or '未知'}）",
            "detail": raw,
            "hint": hint or "稍后重试",
            "kind": "http",
        }

    # ── 数据类 ──
    if name == "JSONDecodeError" or "Expecting value" in raw:
        return {
            "error": "数据源返回的不是正常数据（通常是被限流了）",
            "detail": raw,
            "hint": hint or "等一分钟再试",
            "kind": "badjson",
        }
    if name == "KeyError":
        key = raw.strip("'\"")
        return {
            "error": f"数据里缺少「{key}」这个字段",
            "detail": raw,
            "hint": "可能是数据源接口改版了。可以告诉我，我来修",
            "kind": "schema",
        }
    if name == "IndexError":
        return {
            "error": "数据条数不够，算不出来",
            "detail": raw,
            "hint": "这只票可能刚上市、停牌太久，或者数据源只给了几天数据",
            "kind": "shortdata",
        }
    if name == "FileNotFoundError":
        m = re.search(r"No such file or directory: '([^']+)'", raw)
        f = m.group(1) if m else ""
        return {
            "error": f"找不到文件{f'：{f}' if f else ''}",
            "detail": raw,
            "hint": "如果是通达信数据，先确认装了通达信并在 config 里配了路径",
            "kind": "nofile",
        }
    if name == "PermissionError":
        return {
            "error": "文件被占用了，写不进去",
            "detail": raw,
            "hint": "可能工具正在被其他程序（或另一个实例）使用。关掉多余的窗口再试",
            "kind": "perm",
        }

    # ── 类型/数值类 ──
    if name == "TypeError":
        if "NoneType" in raw:
            return {
                "error": "有数据是空的，算不下去",
                "detail": raw,
                "hint": "这只票今天可能停牌、或者数据源少给了字段。换一只试试",
                "kind": "nonetype",
            }
        if "not JSON serializable" in raw:
            return {
                "error": "内部数据格式问题（有 NaN 或特殊类型没处理）",
                "detail": raw,
                "hint": "这是我的 bug，告诉我哪个功能触发的",
                "kind": "serialize",
            }
        return {
            "error": "数据类型对不上",
            "detail": raw,
            "hint": hint or "换个股票试试；一直这样就是我的 bug",
            "kind": "type",
        }
    if name in ("ValueError", "InvalidOperation"):
        return {
            "error": "数值解析失败（数据格式不对）",
            "detail": raw,
            "hint": hint or "这只票的数据可能有问题，换一只试试",
            "kind": "value",
        }
    if name in ("ZeroDivisionError", "FloatingPointError"):
        return {
            "error": "计算时除以了 0（某个值为空）",
            "detail": raw,
            "hint": "通常是数据缺失导致的，换一只票或刷新数据",
            "kind": "math",
        }

    # ── 兜底 ──
    return {
        "error": f"出错了：{name}",
        "detail": raw,
        "hint": hint or "把这个错误信息告诉我，我来定位",
        "kind": "unknown",
    }


def wrap_result(exc: Exception, path: str = "") -> dict:
    """生成可以直接 jsonify 的响应体（保持原有 ok/error 格式兼容）"""
    h = humanize(exc, path)
    return {
        "ok": False,
        "error": h["error"],
        "detail": h["detail"],
        "hint": h["hint"],
        "kind": h["kind"],
    }
