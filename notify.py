# -*- coding: utf-8 -*-
"""
notify.py —— 推送（把每日盯盘清单发到你手机上）
================================================================
解决的问题：现在要看结果得自己开浏览器。早上通勤时想知道「我持仓的票今天要注意什么」，
                打开电脑才行 —— 这不合理。

支持三个渠道（都是 webhook，不用装 SDK、不用申请企业应用）：
    钉钉群机器人    https://oapi.dingtalk.com/robot/send?access_token=xxx
    企业微信群机器人 https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=xxx
    飞书群机器人    https://open.feishu.cn/open-apis/bot/v2/hook/xxx

配置写进 notify.json（本机文件）：
    {
      "channel": "dingtalk",          # dingtalk / wecom / feishu
      "webhook": "https://...",
      "secret": "SEC开头的那串",       # 钉钉加签用，企微/飞书留空
      "enabled": true
    }
"""

import base64
import hashlib
import hmac
import json
import time
from pathlib import Path
from urllib.parse import quote_plus

import requests

CFG_FILE = Path(__file__).parent / "notify.json"


def load_cfg() -> dict:
    if not CFG_FILE.exists():
        return {}
    try:
        return json.loads(CFG_FILE.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}


def save_cfg(channel: str, webhook: str, secret: str = "") -> dict:
    webhook = (webhook or "").strip()
    if not webhook.startswith("http"):
        return {"ok": False, "error": "webhook 必须是完整 URL"}
    cfg = {"channel": channel, "webhook": webhook, "secret": (secret or "").strip(),
           "enabled": True, "saved_at": time.strftime("%Y-%m-%d %H:%M:%S")}
    try:
        CFG_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        return {"ok": True, "channel": channel}
    except Exception as e:
        return {"ok": False, "error": str(e)[:100]}


def status() -> dict:
    cfg = load_cfg()
    if not cfg.get("webhook"):
        return {"ok": True, "configured": False,
                "note": "还没配置推送 —— 在下方填 webhook 就能每天早上收到盯盘清单"}
    wh = cfg["webhook"]
    return {"ok": True, "configured": True, "channel": cfg.get("channel"),
            "webhook_hint": wh[:38] + "..." if len(wh) > 38 else wh,
            "saved_at": cfg.get("saved_at")}


# ══════════════════════════════════════════════════════════════
#  发送
# ══════════════════════════════════════════════════════════════
def _dingtalk_sign(secret: str) -> tuple:
    ts = str(round(time.time() * 1000))
    string_to_sign = f"{ts}\n{secret}"
    h = hmac.new(secret.encode(), string_to_sign.encode(), digestmod=hashlib.sha256).digest()
    return ts, quote_plus(base64.b64encode(h))


def send(title: str, text: str, cfg: dict = None) -> dict:
    """发送一条消息（text 支持 markdown）"""
    cfg = cfg or load_cfg()
    if not cfg.get("webhook"):
        return {"ok": False, "error": "没有配置 webhook"}

    channel = cfg.get("channel") or "dingtalk"
    url = cfg["webhook"]

    try:
        if channel == "dingtalk":
            if cfg.get("secret"):
                ts, sign = _dingtalk_sign(cfg["secret"])
                url = f"{url}&timestamp={ts}&sign={sign}"
            payload = {"msgtype": "markdown", "markdown": {"title": title, "text": text}}
        elif channel == "wecom":
            payload = {"msgtype": "markdown", "markdown": {"content": text}}
        elif channel == "feishu":
            payload = {"msg_type": "text", "content": {"text": f"{title}\n\n{text}"}}
        else:
            return {"ok": False, "error": f"不支持的渠道：{channel}"}

        r = requests.post(url, json=payload, timeout=15,
                          headers={"User-Agent": "Mozilla/5.0"})
        j = {}
        try:
            j = r.json()
        except Exception:
            pass
        errcode = j.get("errcode", j.get("StatusCode", j.get("code", 0)))
        if r.status_code == 200 and errcode in (0, None):
            return {"ok": True, "channel": channel, "resp": str(j)[:120]}
        return {"ok": False, "error": f"HTTP {r.status_code}：{str(j)[:140]}"}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:120]}"}


def test() -> dict:
    return send("测试推送", "如果你看到这条消息，说明推送配置成功。\n\n来自 A股量化工具")


# ══════════════════════════════════════════════════════════════
#  生成日报文本
# ══════════════════════════════════════════════════════════════
def build_daily_report(report: dict, check: dict = None, alerts: dict = None) -> str:
    """把持仓 report + 盯盘 check 拼成一条 markdown 消息"""
    L = []
    acc = report.get("account") or {}
    L.append(f"## 持仓日报 {time.strftime('%m-%d')}")
    L.append("")
    L.append(f"**总资产** {acc.get('total_assets', 0):,.0f}　"
             f"**总盈亏** {acc.get('total_pnl', 0):+,.0f}（{acc.get('total_pnl_pct', 0):+.2f}%）")
    L.append(f"仓位 {acc.get('position_pct', 0)}%　"
             f"浮动 {acc.get('float_pnl', 0):+,.0f}　"
             f"已实现 {acc.get('realized_pnl', 0):+,.0f}")
    L.append("")

    if check and check.get("total"):
        L.append(f"### {check.get('summary', '')}")
        L.append("")
        for k, icon in (("critical", "🔴"), ("warning", "🟡"), ("info", "🔵")):
            for a in (check.get(k) or [])[:6]:
                L.append(f"{icon} **{a.get('name')}** {a.get('text')}")
                if a.get("action"):
                    L.append(f"　　→ {a.get('action')}")
        L.append("")

    # 关键位提醒放最前面（比什么都重要）
    if alerts and alerts.get("ok") and alerts.get("urgent"):
        L.append("### ⚠ 关键位提醒")
        L.append("")
        for a in alerts["urgent"]:
            L.append(f"{a['icon']} **{a.get('name','')}** {a['code']}　{a['title']}")
            L.append(f"　　{a['text']}")
            if a.get("action"):
                L.append(f"　　→ {a['action']}")
        L.append("")

    items = report.get("items") or []
    if items:
        L.append("### 持仓明细")
        L.append("")
        for x in items:
            L.append(f"**{x.get('name')}** {x.get('code')}　"
                     f"{x.get('price')}（{(x.get('pct') or 0):+.2f}%）")
            L.append(f"　成本 {x.get('cost')}　浮亏 {x.get('pnl'):+,.0f}（{x.get('pnl_pct'):+.2f}%）　"
                     f"评级 {x.get('rating', '--')}")
            if x.get("stop") is not None:
                L.append(f"　止损 {x.get('stop')}（距 {x.get('stop_distance_pct')}%）")
            L.append("")

    L.append("---")
    L.append("*数据来自本地量化工具，仅供研究参考*")
    return "\n".join(L)
