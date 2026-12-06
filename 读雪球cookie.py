# -*- coding: utf-8 -*-
"""
读雪球cookie.py —— 关掉 Edge 后双击运行
================================================================
Edge 用独占锁打开 cookie 库，浏览器开着时任何程序都读不了。
所以：完全退出 Edge → 双击本脚本 → 自动读出雪球 cookie 并验证。

读到的 cookie 存到 xueqiu_cookie.json，之后工具可以复用（一般 1~2 个月有效）。
"""
import base64
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

BASE = Path(__file__).parent


def pause(msg="\n按回车退出..."):
    try:
        input(msg)
    except Exception:
        pass


def main():
    print("=" * 60)
    print("读雪球 cookie")
    print("=" * 60)

    edge_dir = Path(os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Edge\User Data"))
    if not edge_dir.exists():
        print("❌ 找不到 Edge 数据目录")
        return pause()

    # 找所有 profile 的 cookie 库
    libs = []
    for prof in edge_dir.iterdir():
        if not prof.is_dir():
            continue
        for sub in ("Network/Cookies", "Cookies"):
            p = prof / sub
            if p.exists():
                libs.append((prof.name, p))

    print(f"找到 {len(libs)} 个 cookie 库，逐个尝试…\n")

    ok = False
    for prof_name, path in libs:
        try:
            tmp = Path(tempfile.gettempdir()) / f"_xq_{prof_name}.db"
            shutil.copy2(path, tmp)
        except Exception as e:
            print(f"  ✗ {prof_name}: 文件被占用（{type(e).__name__}）")
            print(f"    → Edge 还开着。请完全退出 Edge（托盘图标右键退出）后重跑")
            continue

        try:
            conn = sqlite3.connect(str(tmp))
            rows = conn.execute(
                "SELECT name, encrypted_value FROM cookies WHERE host_key LIKE '%xueqiu%'"
            ).fetchall()
            print(f"  {prof_name}: 雪球 cookie {len(rows)} 个")

            if not rows:
                conn.close()
                tmp.unlink(missing_ok=True)
                continue

            # 解密
            import win32crypt
            from Crypto.Cipher import AES
            state = json.loads((edge_dir / "Local State").read_text(encoding="utf-8"))
            enc_key = base64.b64decode(state["os_crypt"]["encrypted_key"])[5:]
            key = win32crypt.CryptUnprotectData(enc_key, None, None, None, 0)[1]

            got = {}
            for name, ev in rows:
                if not ev:
                    continue
                try:
                    if ev[:3] in (b"v10", b"v11"):
                        iv, payload = ev[3:15], ev[15:]
                        ci = AES.new(key, AES.MODE_GCM, iv)
                        val = ci.decrypt(payload)[:-16].decode("utf-8", "ignore")
                    else:
                        val = win32crypt.CryptUnprotectData(ev, None, None, None, 0)[1].decode("utf-8", "ignore")
                    if val:
                        got[name] = val
                except Exception:
                    pass

            conn.close()
            tmp.unlink(missing_ok=True)

            print(f"  解密出 {len(got)} 个: {sorted(got.keys())[:10]}")

            if "xq_a_token" not in got:
                print("  ⚠ 没有 xq_a_token —— 可能没登录，或者登录已过期")
                continue

            # 保存
            out = BASE / "xueqiu_cookie.json"
            out.write_text(json.dumps(
                {"cookie": got, "saved_at": __import__("time").strftime("%Y-%m-%d %H:%M:%S")},
                ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"\n  ✅ 已保存到 {out}")
            print(f"     xq_a_token = {got['xq_a_token'][:16]}...（{len(got['xq_a_token'])} 字符）")

            # 验证
            import requests
            s = requests.Session()
            s.headers.update({
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                              "(KHTML, like Gecko) Chrome/120.0 Safari/537.36",
                "Referer": "https://xueqiu.com/",
            })
            for k, v in got.items():
                s.cookies.set(k, v, domain=".xueqiu.com")
            try:
                r = s.get("https://stock.xueqiu.com/v5/stock/quote.json",
                          params={"symbol": "SZ002943"}, timeout=15)
                j = r.json()
                if r.status_code == 200 and "error_code" not in j:
                    q = j.get("data", {}).get("quote", {})
                    print(f"  ✅ 验证通过！002943 现价 {q.get('current')}")
                    ok = True
                else:
                    print(f"  ⚠ 接口拒绝: {j.get('error_description', r.status_code)}")
            except Exception as e:
                print(f"  ⚠ 验证请求失败: {e}")

            if ok:
                break
        except Exception as e:
            print(f"  ✗ {prof_name}: {type(e).__name__}: {str(e)[:80]}")

    print()
    if ok:
        print("完成。cookie 已可用于雪球行情/组合接口。")
    else:
        print("没读到可用的 cookie。")
        print("手动方式：浏览器 F12 → Application → Cookies → xueqiu.com")
        print("          复制 xq_a_token 的值，粘成 xq_a_token=xxxxx")
    pause()


if __name__ == "__main__":
    main()
