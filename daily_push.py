# -*- coding: utf-8 -*-
"""
daily_push.py —— 每日自动推送（给 Windows 任务计划调用）
================================================================
独立脚本，不依赖 Flask 启动页面的顺序：先检查本地服务在不在，
在就拉数据生成日报，不在就先启动服务（只起后端，不开浏览器）。

用法：
    手动跑：  python daily_push.py
    定时跑：  由 schtasks 注册（见 /api/notify/schedule 接口）

日志写到 daily_push.log，出问题可以查。
"""

import sys
import time
import json
from pathlib import Path

BASE = Path(__file__).parent
sys.path.insert(0, str(BASE))

LOG = BASE / "daily_push.log"
API = "http://127.0.0.1:5000"


def log(msg):
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    print(line)
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def wait_service(timeout=40) -> bool:
    """等服务起来"""
    import requests
    for _ in range(timeout):
        try:
            r = requests.get(f"{API}/api/status", timeout=3)
            if r.status_code == 200:
                return True
        except Exception:
            pass
        time.sleep(1)
    return False


def ensure_service() -> bool:
    """服务没起就试着拉起bat"""
    import requests
    try:
        requests.get(f"{API}/api/status", timeout=3)
        return True
    except Exception:
        pass

    bat = BASE / "启动量化工具.bat"
    if not bat.exists():
        log("没找到启动脚本，且服务未运行")
        return False

    log("服务未运行，尝试启动…")
    try:
        import subprocess
        subprocess.Popen(["cmd", "/c", str(bat)], cwd=str(BASE),
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as e:
        log(f"启动失败：{e}")
        return False
    return wait_service()


def main() -> int:
    import requests
    import notify as NT

    cfg = NT.load_cfg()
    if not cfg.get("webhook"):
        log("没有配置推送 webhook，退出")
        return 1

    if not ensure_service():
        log("服务不可用，放弃本次推送")
        return 1

    try:
        r = requests.get(f"{API}/api/positions/report", timeout=300).json()
    except Exception as e:
        log(f"拉持仓报告失败：{e}")
        return 1
    if not r.get("ok"):
        log(f"持仓报告返回失败：{r.get('error')}")
        return 1
    if not r.get("count"):
        log("没有持仓记录，跳过推送")
        return 0

    try:
        chk = requests.get(f"{API}/api/positions/monitor", timeout=300).json()
    except Exception:
        chk = None

    # 关键位提醒（止损/减仓/突破压力）
    alerts = None
    try:
        alerts = requests.get(f"{API}/api/alerts", timeout=300).json()
    except Exception as e:
        log(f"关键位检查失败（不影响推送）：{e}")

    text = NT.build_daily_report(r, chk, alerts)
    res = NT.send(f"持仓日报 {time.strftime('%m-%d')}", text)
    if res.get("ok"):
        log(f"推送成功（{res.get('channel')}），持仓 {r.get('count')} 只")
        return 0
    log(f"推送失败：{res.get('error')}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
