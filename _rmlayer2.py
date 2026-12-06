# -*- coding: utf-8 -*-
import re

P = "templates/index.html"
s = open(P, encoding="utf-8").read()

# 找到 ?layers= 那段并整段删除
i = s.find('// ?layers=boll,pattern,draw,cyq,levels')
if i < 0:
    i = s.find('const ly = qp.get("layers")')
    if i > 30:
        i -= 60   # 往前包含注释

if i > 0:
    # 从 i 开始，找到匹配的 }, 4000); 结束
    j = s.find("}, 4000);", i)
    if j > 0:
        j += len("}, 4000);")
        removed = s[i:j]
        s = s[:i] + "" + s[j:]
        print(f"✅ 删除了 {len(removed)} 字符的 ?layers= 代码块")
    else:
        print("❌ 找不到 }, 4000); 结尾")
else:
    print("❌ 找不到 ?layers= 起始")

# 顺带删掉 state.layers 初始化（没人用了）
s = s.replace("if (!state.layers) state.layers = { boll: false, pattern: false, draw: false, cyq: false, levels: false };\n",
              "")
s = s.replace("if (!state.layers) state.layers = { boll: false, pattern: false, draw: false, cyq: false, levels: false };",
              "")

# 修正注释
s = s.replace("// 图层占位：布林带（勾选后由 applyLayers 填 data，不新增 series 避免错位）",
              "// 图层占位：布林带（大图弹窗里用，这里留空占位保持 series 索引稳定）")

open(P, "w", encoding="utf-8").write(s)
print("写入完成")

# 验证
s2 = open(P, encoding="utf-8").read()
print("\n验证：")
print("  applyLayers 残留:", s2.count("applyLayers"))
print("  ?layers 残留:", s2.count('qp.get("layers")'))
print("  state.layers 残留:", s2.count("state.layers"))
