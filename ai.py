# -*- coding: utf-8 -*-
"""
ai.py —— 内嵌 AI 助手
================================================================
不是普通聊天机器人，是能操作这个工具的执行体：

    用户：「把宇晶股份加到自选，跌到 25 块提醒我」
    AI  ：调用 add_watch + set_alert 两个工具，然后回你一句「加好了」

支持 function calling 的模型：
    DeepSeek  deepseek-chat        https://api.deepseek.com/v1
    智谱      glm-4-flash          https://open.bigmodel.cn/api/paas/v4
    月之暗面  moonshot-v1-8k        https://api.moonshot.cn/v1
    OpenAI    gpt-4o-mini          https://api.openai.com/v1

配置存在 ai.json（已 gitignore）
"""

import json
import os
import time
import urllib.request
import urllib.error

CFG_PATH = "ai.json"
HIST_PATH = "ai_history.json"

# 每个服务商：默认模型 + 可选模型列表 + 价格说明 + 是否支持工具调用
# 注意：AI 助手依赖 function calling（工具调用），不支持这个能力的模型用不了
PRESETS = {
    "zhipu": {
        "base": "https://open.bigmodel.cn/api/paas/v4",
        "model": "glm-4.5-flash",
        "name": "智谱 GLM（有免费额度）",
        "models": [
            {"id": "glm-4.5-flash", "note": "最新，免费", "tool": True},
            {"id": "glm-4-flash", "note": "免费（上一代）", "tool": True},
            {"id": "glm-4.5-air", "note": "¥0.8/百万", "tool": True},
            {"id": "glm-4-air", "note": "¥0.5/百万", "tool": True},
            {"id": "glm-4-plus", "note": "¥5/百万", "tool": True},
            {"id": "glm-4.5", "note": "¥4/百万", "tool": True},
            {"id": "glm-4", "note": "¥100/百万", "tool": True},
        ],
        "key_url": "https://open.bigmodel.cn/usercenter/apikeys",
    },
    "deepseek": {
        "base": "https://api.deepseek.com/v1",
        "model": "deepseek-flash",
        "name": "DeepSeek（便宜好用）",
        "models": [
            {"id": "deepseek-flash", "note": "V4.1-Flash 的 API 名", "tool": True},
            {"id": "deepseek-v4-pro", "note": "V4 Pro（更强）", "tool": True},
            {"id": "deepseek-chat", "note": "旧名（V3 系列）", "tool": True},
            {"id": "deepseek-reasoner", "note": "R1 推理，不支持工具调用", "tool": False},
        ],
        "key_url": "https://platform.deepseek.com/api_keys",
    },
    "siliconflow": {
        "base": "https://api.siliconflow.cn/v1",
        "model": "Qwen/Qwen2.5-7B-Instruct",
        "name": "硅基流动（开源模型聚合，有免费）",
        "models": [
            {"id": "Qwen/Qwen2.5-7B-Instruct", "note": "免费", "tool": True},
            {"id": "Qwen/Qwen2.5-72B-Instruct", "note": "¥4.13/百万", "tool": True},
            {"id": "deepseek-ai/DeepSeek-V3", "note": "¥1/百万", "tool": True},
            {"id": "THUDM/glm-4-9b-chat", "note": "免费", "tool": True},
        ],
        "key_url": "https://cloud.siliconflow.cn/account/ak",
    },
    "dashscope": {
        "base": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "model": "qwen-plus",
        "name": "阿里通义千问",
        "models": [
            {"id": "qwen-turbo", "note": "¥0.3/百万", "tool": True},
            {"id": "qwen-plus", "note": "¥0.8/百万", "tool": True},
            {"id": "qwen-max", "note": "¥20/百万", "tool": True},
            {"id": "qwen-long", "note": "长文本", "tool": True},
        ],
        "key_url": "https://bailian.console.aliyun.com/?apiKey=1",
    },
    "ark": {
        "base": "https://ark.cn-beijing.volces.com/api/v3",
        "model": "doubao-pro-32k",
        "name": "字节豆包",
        "models": [
            {"id": "doubao-lite-32k", "note": "¥0.3/百万", "tool": True},
            {"id": "doubao-pro-32k", "note": "¥0.8/百万", "tool": True},
            {"id": "doubao-pro-128k", "note": "长文本", "tool": True},
        ],
        "key_url": "https://console.volcengine.com/ark",
    },
    "moonshot": {
        "base": "https://api.moonshot.cn/v1",
        "model": "moonshot-v1-8k",
        "name": "月之暗面 Kimi",
        "models": [
            {"id": "moonshot-v1-8k", "note": "¥12/百万", "tool": True},
            {"id": "moonshot-v1-32k", "note": "¥24/百万", "tool": True},
            {"id": "moonshot-v1-128k", "note": "¥60/百万", "tool": True},
        ],
        "key_url": "https://platform.moonshot.cn/console/api-keys",
    },
    "openai": {
        "base": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
        "name": "OpenAI（需要科学上网）",
        "models": [
            {"id": "gpt-4o-mini", "note": "$0.15/百万", "tool": True},
            {"id": "gpt-4o", "note": "$2.5/百万", "tool": True},
            {"id": "gpt-4-turbo", "note": "$10/百万", "tool": True},
        ],
        "key_url": "https://platform.openai.com/api-keys",
    },
    "custom": {
        "base": "",
        "model": "",
        "name": "自定义（OpenAI 兼容接口）",
        "models": [],
        "key_url": "",
    },
}


# ══════════════════════════════════════════════════════════════
#  配置
# ══════════════════════════════════════════════════════════════
def load_cfg() -> dict:
    if not os.path.exists(CFG_PATH):
        return {}
    try:
        return json.load(open(CFG_PATH, encoding="utf-8"))
    except Exception:
        return {}


def save_cfg(provider: str = None, api_key: str = None,
             model: str = None, base: str = None, **kw) -> dict:
    cfg = load_cfg()
    if provider:
        cfg["provider"] = provider
    if api_key is not None:
        cfg["api_key"] = api_key
    if model:
        cfg["model"] = model
    if base:
        cfg["base"] = base
    cfg.update(kw)
    cfg["saved_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    json.dump(cfg, open(CFG_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return {"ok": True, "configured": bool(cfg.get("api_key"))}


def status() -> dict:
    cfg = load_cfg()
    key = cfg.get("api_key") or ""
    return {
        "ok": True,
        "configured": bool(key),
        "provider": cfg.get("provider") or "deepseek",
        "model": cfg.get("model") or PRESETS.get(cfg.get("provider", "deepseek"), {}).get("model"),
        "key_preview": (key[:6] + "…" + key[-4:]) if len(key) > 12 else "",
        "presets": {k: v["name"] for k, v in PRESETS.items()},
        "models": PRESETS.get(cfg.get("provider") or "zhipu", {}).get("models", []),
        "key_url": PRESETS.get(cfg.get("provider") or "zhipu", {}).get("key_url", ""),
        "all_presets": {k: {"name": v["name"], "models": v["models"],
                            "key_url": v["key_url"], "base": v["base"]}
                        for k, v in PRESETS.items()},
        "history": len(_load_hist()),
    }


# ══════════════════════════════════════════════════════════════
#  对话历史（持久化，给 AI 当记忆）
# ══════════════════════════════════════════════════════════════
def _load_hist() -> list:
    if not os.path.exists(HIST_PATH):
        return []
    try:
        d = json.load(open(HIST_PATH, encoding="utf-8"))
        return d.get("messages", [])
    except Exception:
        return []


def _save_hist(msgs: list):
    # 只留最近 80 条，避免无限膨胀
    msgs = msgs[-80:]
    json.dump({"messages": msgs, "updated": time.strftime("%Y-%m-%d %H:%M:%S")},
              open(HIST_PATH, "w", encoding="utf-8"), ensure_ascii=False)


def clear_history() -> dict:
    _save_hist([])
    return {"ok": True, "note": "对话已清空"}


# ══════════════════════════════════════════════════════════════
#  工具：AI 能调用的能力
# ══════════════════════════════════════════════════════════════
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "analyze_stock",
            "description": "分析一只股票：技术面（评级/关键位/形态）、消息面、筹码面。返回综合结论。用户问「某只票怎么样」时调用。",
            "parameters": {
                "type": "object",
                "properties": {
                    "code": {"type": "string", "description": "6位股票代码，如 002943"}
                },
                "required": ["code"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_stock",
            "description": "按名称或拼音搜索股票代码。用户说「茅台」这种名称时，先搜出代码。",
            "parameters": {
                "type": "object",
                "properties": {"q": {"type": "string", "description": "股票名称或代码片段"}},
                "required": ["q"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_positions",
            "description": "查当前持仓：股票、成本、股数、盈亏、账户资金。用户问「我持仓怎么样」「赚了多少」时调用。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_watch",
            "description": "把股票加入自选股。",
            "parameters": {
                "type": "object",
                "properties": {"code": {"type": "string", "description": "6位代码"}},
                "required": ["code"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_alerts",
            "description": "查询到价提醒：哪些股票跌破止损、突破压力。用户问「有没有要处理的」时调用。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_financials",
            "description": "查某只股票的财务数据（EPS/营收/净利/同比/ROE）和财报披露时间。",
            "parameters": {
                "type": "object",
                "properties": {"code": {"type": "string", "description": "6位代码"}},
                "required": ["code"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_sector",
            "description": "查某只股票属于哪个板块，以及板块今天的涨跌和排名。",
            "parameters": {
                "type": "object",
                "properties": {"code": {"type": "string", "description": "6位代码"}},
                "required": ["code"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "switch_page",
            "description": "让界面跳到某个页面。用户说「打开K线图」「去持仓」「看学习」时调用。",
            "parameters": {
                "type": "object",
                "properties": {
                    "group": {"type": "string", "description": "组：positions/money/tech/news/chips/screen/summary/learn"},
                    "sub": {"type": "string", "description": "子页 id，如 single/kbstrat/health"},
                },
                "required": ["group"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_code",
            "description": "切换当前分析的股票（全局代码）。用户说「看看某某股」时配合 analyze_stock 用。",
            "parameters": {
                "type": "object",
                "properties": {"code": {"type": "string"}},
                "required": ["code"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_market",
            "description": "查大盘指数（上证/深成/创业板）当前点位和涨跌。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
]


def _exec_tool(name: str, args: dict) -> dict:
    """真正执行工具"""
    try:
        if name == "analyze_stock":
            import quant as Q
            code = args["code"]
            df = Q.ensure_columns(Q.load_data(code))
            df = Q.compute_indicators(df)
            score, rating, sigs = Q.gen_signal(df)
            lv = Q.key_levels(df)
            last = df.iloc[-1]
            prev = df.iloc[-2] if len(df) > 1 else last
            price = float(last["close"])
            chg = (price / float(prev["close"]) - 1) * 100 if float(prev["close"]) else 0
            return {"ok": True, "data": {
                "code": code,
                "name": Q.stock_name(code),
                "date": str(last.get("date"))[:10],
                "price": round(price, 3),
                "change_pct": round(chg, 2),
                "rating": rating,
                "score": score,
                "signals": sigs,
                "key_levels": {
                    "close": lv.get("close"),
                    "ma20": lv.get("ma20"),
                    "ma60": lv.get("ma60"),
                    "boll_up": lv.get("boll_up"),
                    "boll_low": lv.get("boll_low"),
                    "atr": lv.get("atr"),
                    "resistance": lv.get("resistance"),
                    "support": lv.get("support"),
                },
                "ma": {
                    "ma5": round(float(last["ma5"]), 2) if last.get("ma5") == last.get("ma5") else None,
                    "ma20": round(float(last["ma20"]), 2) if last.get("ma20") == last.get("ma20") else None,
                    "ma60": round(float(last["ma60"]), 2) if last.get("ma60") == last.get("ma60") else None,
                },
            }}

        if name == "search_stock":
            from webapp import stock_name  # 复用
            import market
            uni = market._universe()
            q = str(args["q"]).strip()
            hits = []
            try:
                for _, r in uni.iterrows():
                    nm = str(r.get("name") or "")
                    cd = str(r.get("code") or "")
                    if q in nm or q in cd:
                        hits.append({"code": cd, "name": nm, "price": r.get("price")})
                        if len(hits) >= 8:
                            break
            except Exception:
                pass
            return {"ok": True, "data": hits, "count": len(hits)}

        if name == "get_positions":
            import positions as P
            items = P.load_items()
            acc = P.get_account()
            rows = []
            for it in items:
                rows.append({
                    "code": it.get("code"), "name": it.get("name"),
                    "shares": it.get("shares"), "cost": it.get("cost"),
                })
            return {"ok": True, "data": {"items": rows, "account": acc}}

        if name == "add_watch":
            # 前端做（localStorage），这里只返回指令
            return {"ok": True, "action": "add_watch", "code": args["code"],
                    "note": "已通知前端加入自选"}

        if name == "get_alerts":
            import alerts
            import positions as P
            import quant as Q

            def prov(code):
                df = Q.compute_indicators(Q.ensure_columns(Q.load_data(code)))
                lv = Q.key_levels(df) or {}
                try:
                    plan = Q.trade_plan(df, 100000, 2.0) or {}
                except Exception:
                    plan = {}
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
                    _sc, rating, _sig = Q.gen_signal(df)
                except Exception:
                    pass
                return df, levels, rating

            items = P.load_items()
            if not items:
                return {"ok": True, "data": {"count": 0, "note": "没有持仓"}}
            r = alerts.check_all(prov)
            return {"ok": True, "data": {
                "count": r.get("count"),
                "counts": r.get("counts"),
                "summary": r.get("summary"),
                "urgent": [{
                    "code": x.get("code"), "name": x.get("name"),
                    "level": x.get("level"), "title": x.get("title"),
                    "text": x.get("text"), "action": x.get("action"),
                } for x in (r.get("urgent") or [])],
                "items": [{
                    "code": x.get("code"), "name": x.get("name"),
                    "price": x.get("price"), "cost": x.get("cost"),
                    "pnl": x.get("pnl"), "pnl_pct": x.get("pnl_pct"),
                    "stop": x.get("stop"), "level": x.get("level"),
                    "rating": x.get("rating"),
                } for x in (r.get("items") or [])],
            }}

        if name == "get_financials":
            import calendar_fin as CF
            r = CF.for_stocks([args["code"]])
            return {"ok": True, "data": r}

        if name == "get_sector":
            import sector
            r = sector.stock_sector(args["code"])
            return {"ok": True, "data": r}

        if name == "switch_page":
            return {"ok": True, "action": "switch_page",
                    "group": args.get("group"), "sub": args.get("sub"),
                    "note": "已通知前端跳转"}

        if name == "set_code":
            return {"ok": True, "action": "set_code", "code": args["code"],
                    "note": "已通知前端切换代码"}

        if name == "get_market":
            import market
            snap = market.market_snapshot()
            # 只回必要字段，避免 token 浪费
            if isinstance(snap, dict):
                keys = ["sh", "sz", "cyb", "indices", "up", "down", "date"]
                slim = {k: snap[k] for k in keys if k in snap}
                return {"ok": True, "data": slim or snap}
            return {"ok": True, "data": snap}

        return {"ok": False, "error": f"未知工具 {name}"}

    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:150]}"}


# ══════════════════════════════════════════════════════════════
#  上下文：让 AI 一开始就知道你的情况
# ══════════════════════════════════════════════════════════════
def build_context() -> str:
    """实时拉持仓/费率/关注股，拼成 AI 的背景知识"""
    parts = []

    # ── 持仓 ──
    try:
        import positions as P
        items = P.load_items()
        acc = P.get_account()
        if items:
            lines = []
            for it in items:
                lines.append(
                    f"{it.get('name') or ''} {it.get('code')} "
                    f"{it.get('shares')}股 成本{it.get('cost')}"
                )
            parts.append("当前持仓：" + "；".join(lines))
            cap = (acc or {}).get("capital")
            if cap:
                parts.append(f"账户本金：{cap:.0f} 元")
        else:
            parts.append("当前没有持仓（positions.json 是空的）")
    except Exception as e:
        parts.append(f"（持仓读取失败：{type(e).__name__}）")

    # ── 费率 ──
    try:
        import cost as C
        parts.append(
            f"交易费率：佣金万0.86（双边，最低5元）、印花税千1（卖出）、"
            f"过户费万0.1（双边）；买卖一次综合约 "
            f"{(C.FEE_RATE * 2 + C.STAMP_RATE + C.TRANSFER_RATE * 2) * 100:.3f}%"
        )
    except Exception:
        pass

    # ── 自选股 ──
    try:
        import json as _j
        # 自选在前端 localStorage，后端拿不到；提示 AI
        parts.append("（自选股存在浏览器本地，你看不到，需要时让用户说代码）")
    except Exception:
        pass

    # ── 长期记忆（用户手动加的）──
    mem = load_memory()
    if mem:
        parts.append("用户留下的长期记忆：")
        for m in mem[-15:]:
            parts.append(f"  · {m}")

    # ── 当前时间 ──
    parts.append(f"现在时间：{time.strftime('%Y-%m-%d %H:%M')}（周{'日一二三四五六'[int(time.strftime('%w'))]}）")

    return "\n".join(parts)


MEM_PATH = "ai_memory.json"


def load_memory() -> list:
    if not os.path.exists(MEM_PATH):
        return []
    try:
        d = json.load(open(MEM_PATH, encoding="utf-8"))
        return d.get("items", [])
    except Exception:
        return []


def add_memory(text: str) -> dict:
    items = load_memory()
    text = (text or "").strip()
    if not text:
        return {"ok": False, "error": "空记忆"}
    if text in items:
        return {"ok": True, "note": "已经有了", "count": len(items)}
    items.append(text)
    json.dump({"items": items, "updated": time.strftime("%Y-%m-%d %H:%M:%S")},
              open(MEM_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return {"ok": True, "count": len(items)}


def del_memory(idx: int) -> dict:
    items = load_memory()
    if 0 <= idx < len(items):
        items.pop(idx)
        json.dump({"items": items, "updated": time.strftime("%Y-%m-%d %H:%M:%S")},
                  open(MEM_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        return {"ok": True, "count": len(items)}
    return {"ok": False, "error": "索引越界"}


def memory_list() -> dict:
    items = load_memory()
    return {"ok": True, "items": items, "count": len(items)}


SYSTEM_PROMPT = """你是「量化工具」里内嵌的 AI 助手，直接帮用户操作这个 A 股量化分析工具。

当前工具能力（你可以调用）：
- analyze_stock(code)  分析个股技术面/关键位/评级
- search_stock(q)      按名称搜代码
- get_positions()      查持仓
- add_watch(code)      加自选
- get_alerts()         查到价提醒
- get_financials(code) 查财务和财报时间
- get_sector(code)     查板块归属和排名
- switch_page(group,sub) 让界面跳页
- set_code(code)       切换当前股票
- get_market()         查大盘

规则：
1. 用户问股票相关的事，先调工具拿真实数据，不要凭空编。
2. 用户说「打开XX」「去XX页」就直接 switch_page。
3. 用户说某只票名字（如「茅台」）先用 search_stock 找代码。
4. 回答简洁直接，中文。数据说话，不要空话套话。
5. 涉及买卖建议要客观：给依据和风险，不打包票。
6. 不知道就说不知道，不要编数字。"""


# ══════════════════════════════════════════════════════════════
#  主对话
# ══════════════════════════════════════════════════════════════
def _call_llm(messages: list, tools: list = None) -> dict:
    cfg = load_cfg()
    key = cfg.get("api_key")
    if not key:
        return {"ok": False, "error": "还没配 API Key，去「设置 → AI 助手」填一个"}

    provider = cfg.get("provider") or "deepseek"
    preset = PRESETS.get(provider, PRESETS["deepseek"])
    base = (cfg.get("base") or preset["base"]).rstrip("/")
    model = cfg.get("model") or preset["model"]

    body = {
        "model": model,
        "messages": messages,
        "temperature": 0.3,
        "max_tokens": 2000,
    }
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"

    req = urllib.request.Request(
        base + "/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + key,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return {"ok": True, "data": json.loads(r.read().decode("utf-8"))}
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "ignore")[:300]
        return {"ok": False, "error": f"HTTP {e.code}: {body}"}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}


def chat(user_msg: str, max_rounds: int = 4) -> dict:
    """一轮对话，支持多轮工具调用"""
    hist = _load_hist()
    # 每次对话都重新组装上下文（持仓/费率会变）
    ctx = build_context()
    sys_prompt = SYSTEM_PROMPT + "\n\n【用户当前情况】\n" + ctx
    msgs = [{"role": "system", "content": sys_prompt}]
    msgs += hist[-20:]   # 最近 10 轮
    msgs.append({"role": "user", "content": user_msg})

    actions = []   # 给前端的动作（跳页/加自选/切代码）
    rounds = 0

    while rounds < max_rounds:
        rounds += 1
        r = _call_llm(msgs, TOOLS)
        if not r.get("ok"):
            return {"ok": False, "error": r.get("error")}

        choice = r["data"]["choices"][0]
        msg = choice.get("message", {})
        tool_calls = msg.get("tool_calls") or []

        if not tool_calls:
            answer = msg.get("content") or ""
            # 存历史
            hist.append({"role": "user", "content": user_msg})
            hist.append({"role": "assistant", "content": answer})
            _save_hist(hist)
            return {"ok": True, "answer": answer, "actions": actions,
                    "rounds": rounds, "tools_used": [a.get("tool") for a in actions]}

        # 有工具调用
        msgs.append(msg)
        for tc in tool_calls:
            fn = tc["function"]["name"]
            try:
                args = json.loads(tc["function"]["arguments"] or "{}")
            except Exception:
                args = {}
            res = _exec_tool(fn, args)
            actions.append({"tool": fn, "args": args, "result": res})
            msgs.append({
                "role": "tool",
                "tool_call_id": tc.get("id"),
                "content": json.dumps(res, ensure_ascii=False)[:4000],
            })

    return {"ok": False, "error": "工具调用轮数超限（可能陷入循环）", "actions": actions}
