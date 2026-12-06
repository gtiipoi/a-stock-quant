# -*- coding: utf-8 -*-
"""
雪球登录.py —— 打开一个浏览器，你手动登录一次，脚本自动保存 cookie
================================================================
为什么不能全自动：
    雪球登录接口有 JS 加密 + 滑块验证，纯 HTTP 请求会被风控挡住
    （返回 error_code 10020）。只能用真实浏览器。

流程：
    ① 脚本打开一个 Edge 窗口（独立配置，不影响你日常的浏览器）
    ② 你在里面登录雪球（账号密码 + 滑块）
    ③ 登录成功后脚本自动检测到，保存 cookie
    ④ 之后工具可以直接用这个 cookie（一般 1~2 个月有效）

用法：双击运行，按提示操作。
"""

import json
import os
import sys
import time
from pathlib import Path

BASE = Path(__file__).parent
OUT = BASE / "xueqiu_cookie.json"
PROFILE = BASE / "_selenium_profile"


def pause(msg="\n按回车退出..."):
    try:
        input(msg)
    except Exception:
        pass


def main():
    print("=" * 60)
    print("雪球登录 —— 手动登录一次，之后自动用 cookie")
    print("=" * 60)

    try:
        from selenium import webdriver
        from selenium.webdriver.edge.options import Options
        from selenium.webdriver.edge.service import Service
    except ImportError:
        print("❌ selenium 没装：pip install selenium")
        return pause()

    # 用独立配置目录（避免和你日常 Edge 冲突）
    opts = Options()
    opts.add_argument(f"--user-data-dir={PROFILE}")
    opts.add_argument("--no-first-run")
    opts.add_argument("--no-default-browser-check")
    opts.add_argument("--window-size=1200,900")
    # 反自动化检测
    opts.add_argument("--disable-blink-features=AutomationControlled")
    opts.add_experimental_option("excludeSwitches", ["enable-automation"])
    opts.add_experimental_option("useAutomationExtension", False)

    print("\n启动浏览器…")
    try:
        drv = webdriver.Edge(options=opts)
    except Exception as e:
        print(f"❌ 启动失败：{e}")
        print("   如果提示 driver 版本不匹配，先更新 Edge 到最新版")
        return pause()

    # 隐藏 webdriver 特征
    try:
        drv.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {
            "source": "Object.defineProperty(navigator,'webdriver',{get:()=>undefined})"
        })
    except Exception:
        pass

    print("打开雪球…")
    drv.get("https://xueqiu.com/")

    print("""
┌────────────────────────────────────────────────┐
│  请在弹出的浏览器里完成登录：                    │
│                                                 │
│  1. 点右上角「登录」                             │
│  2. 输入手机号 + 密码                            │
│  3. 如果出现滑块，拖一下                         │
│                                                 │
│  登录成功后会看到头像 / 消息图标                 │
│  脚本每 2 秒检测一次，检测到就自动保存 cookie    │
│                                                 │
│  最多等 5 分钟，超时自行关闭窗口                 │
└────────────────────────────────────────────────┘
""")

    ok = False
    for i in range(150):   # 5 分钟
        try:
            # 检测登录状态：雪球登录后会出现 .nav__user 或头像
            js = """
            (function(){
              var t = document.cookie.indexOf('xq_a_token=') >= 0;
              var el = document.querySelector('.nav__user, .user-avatar, [class*=avatar]');
              var hasLogin = !!el;
              return JSON.stringify({token: t, ui: hasLogin});
            })()
            """
            raw = drv.execute_script(js)
            st = json.loads(raw)

            if st.get("ui"):
                # 再验一次接口
                api = """
                (function(){
                  var x = new XMLHttpRequest();
                  x.open('GET','https://stock.xueqiu.com/v5/stock/quote.json?symbol=SZ002943',false);
                  x.send();
                  return x.status + '|' + x.responseText.slice(0,120);
                })()
                """
                res = drv.execute_script(api)
                code = str(res).split("|")[0]
                if code == "200" and "error_code" not in str(res):
                    print(f"\n✅ 检测到登录成功！（第 {i*2} 秒）")
                    ok = True
                    break
        except Exception:
            pass

        if i % 15 == 0 and i > 0:
            print(f"  等待中…（{i*2} 秒）")
        time.sleep(2)

    if not ok:
        print("\n⚠ 5 分钟内没检测到登录。")
        print("   如果确实登录了，可能是检测规则没对上，可以直接把 cookie 复制给我")
        try:
            drv.quit()
        except Exception:
            pass
        return pause()

    # 保存 cookie
    try:
        ck_list = drv.get_cookies()
        ck = {c["name"]: c["value"] for c in ck_list if "xueqiu" in (c.get("domain") or "")}
        print(f"  拿到 {len(ck)} 个雪球 cookie")
        if "xq_a_token" not in ck:
            print("❌ 没有 xq_a_token")
            drv.quit()
            return pause()

        OUT.write_text(json.dumps(
            {"cookie": ck, "saved_at": time.strftime("%Y-%m-%d %H:%M:%S")},
            ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"  ✅ 已保存到 {OUT.name}")

        # 在浏览器里再验一次
        print("\n浏览器里验证行情接口：")
        print("  " + str(drv.execute_script(
            "var x=new XMLHttpRequest();"
            "x.open('GET','https://stock.xueqiu.com/v5/stock/quote.json?symbol=SZ002943',false);"
            "x.send();return x.responseText.slice(0,200);")))

        # 用 Python 再验一次（确认 cookie 拿到本地也能用）
        print("\nPython 里验证：")
        try:
            import requests
            s = requests.Session()
            s.headers.update({
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                              "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36",
                "Referer": "https://xueqiu.com/",
            })
            for k, v in ck.items():
                s.cookies.set(k, v, domain=".xueqiu.com")
            r = s.get("https://stock.xueqiu.com/v5/stock/quote.json",
                      params={"symbol": "SZ002943"}, timeout=15)
            j = r.json()
            if "error_code" not in j:
                q = j.get("data", {}).get("quote", {})
                print(f"  ✅ 可用！002943 现价 {q.get('current')} 涨跌 {q.get('percent')}%")
            else:
                print(f"  ❌ 被拒：{j.get('error_description')}")
        except Exception as e:
            print(f"  ⚠ {e}")
    except Exception as e:
        print(f"❌ 保存失败：{e}")
    finally:
        print("\n关闭浏览器…")
        try:
            drv.quit()
        except Exception:
            pass

    print("\n完成。工具现在可以调雪球接口了。")
    pause()


if __name__ == "__main__":
    main()
