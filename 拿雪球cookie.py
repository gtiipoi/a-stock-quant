# -*- coding: utf-8 -*-
"""
拿雪球cookie.py —— 一键从已登录的 Edge 拿雪球 cookie
================================================================
原理：Edge 的 cookie 文件被独占锁，普通方式读不了。
      但 Edge 支持「远程调试端口」——开启后可以通过 CDP 协议
      直接读出所有 cookie，不需要读文件。

代价：会**关闭并重启 Edge 一次**（你的标签页会恢复，Edge 有会话恢复）。

用法：双击本脚本
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

BASE = Path(__file__).parent
OUT = BASE / "xueqiu_cookie.json"
PORT = 9222
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
EDGE_DATA = os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Edge\User Data")


def pause(msg="\n按回车退出..."):
    try:
        input(msg)
    except Exception:
        pass


def close_edge():
    print("  关闭 Edge…")
    try:
        subprocess.run(["taskkill", "/IM", "msedge.exe", "/F"],
                       capture_output=True, timeout=20)
    except Exception as e:
        print(f"    关闭失败：{e}")
    time.sleep(3)


def open_edge_with_debug(url="https://xueqiu.com"):
    print("  启动 Edge（带调试端口）…")
    args = [
        EDGE,
        f"--remote-debugging-port={PORT}",
        f"--user-data-dir={EDGE_DATA}",
        "--profile-directory=Default",
        "--no-first-run",
        "--no-default-browser-check",
        url,
    ]
    subprocess.Popen(args, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    # 等调试端口起来
    import requests
    for i in range(30):
        try:
            r = requests.get(f"http://127.0.0.1:{PORT}/json/version", timeout=2)
            if r.status_code == 200:
                print(f"    ✓ 调试端口就绪（{i}s）")
                return True
        except Exception:
            pass
        time.sleep(1)
    return False


def get_cookies_via_cdp():
    """通过 CDP 拿所有 cookie"""
    import requests

    # 找一个雪球页面
    try:
        tabs = requests.get(f"http://127.0.0.1:{PORT}/json", timeout=5).json()
    except Exception as e:
        return None, f"拿不到页面列表：{e}"

    ws_url = None
    for t in tabs:
        if "xueqiu" in (t.get("url") or ""):
            ws_url = t.get("webSocketDebuggerUrl")
            break
    if not ws_url and tabs:
        ws_url = tabs[0].get("webSocketDebuggerUrl")

    if not ws_url:
        return None, "没有可用的页面"

    try:
        from websocket import create_connection
    except ImportError:
        return None, "缺 websocket-client（pip install websocket-client）"

    try:
        ws = create_connection(ws_url, timeout=15)
        ws.send(json.dumps({"id": 1, "method": "Network.getAllCookies"}))
        # 可能先收到事件，循环直到拿到 id=1 的响应
        for _ in range(30):
            msg = json.loads(ws.recv())
            if msg.get("id") == 1:
                ws.close()
                cookies = msg.get("result", {}).get("cookies", [])
                xq = {c["name"]: c["value"] for c in cookies
                      if "xueqiu" in (c.get("domain") or "")}
                return xq, None
        ws.close()
        return None, "CDP 没返回结果"
    except Exception as e:
        return None, f"CDP 调用失败：{str(e)[:80]}"


def main():
    print("=" * 58)
    print("拿雪球 cookie（会重启 Edge 一次）")
    print("=" * 58)

    if not Path(EDGE).exists():
        print("❌ 找不到 Edge")
        return pause()

    # 先看端口是不是已经开着
    import requests
    already = False
    try:
        requests.get(f"http://127.0.0.1:{PORT}/json/version", timeout=2)
        already = True
        print("  调试端口已经开着，直接用")
    except Exception:
        pass

    if not already:
        close_edge()
        if not open_edge_with_debug():
            print("❌ Edge 调试端口起不来")
            return pause()

    print("  读取 cookie…")
    ck, err = get_cookies_via_cdp()
    if err:
        print(f"❌ {err}")
        return pause()

    print(f"  雪球 cookie: {len(ck or {})} 个")
    if not ck or "xq_a_token" not in ck:
        print("❌ 没拿到 xq_a_token —— 可能没登录，或登录已过期")
        print("   浏览器里确认一下 xueqiu.com 是不是登录状态")
        return pause()

    print(f"  xq_a_token = {ck['xq_a_token'][:20]}...（{len(ck['xq_a_token'])} 字符）")

    OUT.write_text(json.dumps(
        {"cookie": ck, "saved_at": time.strftime("%Y-%m-%d %H:%M:%S")},
        ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"  ✅ 已保存到 {OUT.name}")

    # 验证
    s = requests.Session()
    s.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36",
        "Referer": "https://xueqiu.com/",
    })
    for k, v in ck.items():
        s.cookies.set(k, v, domain=".xueqiu.com")

    print("\n验证接口：")
    try:
        r = s.get("https://stock.xueqiu.com/v5/stock/quote.json",
                  params={"symbol": "SZ002943"}, timeout=15)
        j = r.json()
        if r.status_code == 200 and "error_code" not in j:
            q = j.get("data", {}).get("quote", {})
            print(f"  ✅ 行情可用：002943 现价 {q.get('current')} 涨跌 {q.get('percent')}%")
        else:
            print(f"  ❌ 被拒绝：{j.get('error_description', r.status_code)}")
    except Exception as e:
        print(f"  ⚠ 验证失败：{e}")

    print("\n完成。以后工具可以直接调雪球接口了。")
    pause()


if __name__ == "__main__":
    main()
