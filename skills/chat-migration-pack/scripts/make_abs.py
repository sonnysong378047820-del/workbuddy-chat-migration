#!/usr/bin/env python3
"""把「对话全文.md」里的相对图片路径，一键替换成本机绝对路径。

为什么需要它：
    实测（2026-12-02）聊天流里只有**绝对路径**能让图片显示出来；
    相对路径只显示 alt 文字，file:// 会变字面文本。
    而迁移包内的 md 为了能整包搬移，存的是相对路径。
    所以在目标机上贴原文之前，先跑一次本脚本，生成一份"可贴版"。

用法：
    python make_abs.py 对话全文_2026-12-02_xxx.md
    # -> 同目录生成 对话全文_2026-12-02_xxx_绝对路径.md

    python make_abs.py <in.md> <out.md>     # 指定输出名

只改图片和附件链接的路径，**正文一个字不动**。
"""
import os
import re
import sys


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    src = os.path.abspath(sys.argv[1])
    if not os.path.isfile(src):
        raise SystemExit(f'找不到文件: {src}')
    base = os.path.dirname(src)
    out = (os.path.abspath(sys.argv[2]) if len(sys.argv) > 2
           else os.path.splitext(src)[0] + '_绝对路径.md')

    text = open(src, encoding='utf-8').read()
    n = {'img': 0, 'link': 0, 'miss': 0}

    def absify(src_path):
        if src_path.startswith(('http://', 'https://', 'data:', 'mailto:')):
            return None
        if re.match(r'^[A-Za-z]:[/\\]', src_path) or src_path.startswith('/'):
            return None  # 已经是绝对路径
        p = os.path.abspath(os.path.join(base, src_path.replace('/', os.sep)))
        if not os.path.isfile(p):
            n['miss'] += 1
        return p.replace('\\', '/')

    def rep_img(m):
        alt, src_path = m.group(1), m.group(2)
        p = absify(src_path)
        if p is None:
            return m.group(0)
        n['img'] += 1
        return f'![{alt}]({p})'

    def rep_link(m):
        label, src_path = m.group(1), m.group(2)
        p = absify(src_path)
        if p is None:
            return m.group(0)
        n['link'] += 1
        return f'[{label}]({p})'

    text = re.sub(r'!\[([^\]]*)\]\(([^)\s]+)\)', rep_img, text)
    text = re.sub(r'\[([^\]]+)\]\(([^)\s]+\.(?:png|jpg|jpeg|webp|gif|bmp|pdf|docx?|xlsx?|pptx?|mp4|rar|zip|7z))\)',
                  rep_link, text, flags=re.I)

    # 说明段必须跟着改，否则接手方会以为还是相对路径，白折腾一遍（2026-12-05 实测踩坑）
    text = text.replace(
        '图片为相对路径，适合整包搬移；若要贴进聊天流让图片直接显示，改用 `--abs` 重新生成。',
        '图片已是**本机绝对路径**，可直接贴进聊天流显示；整包搬到别的机器后需在该机重跑 `make_abs.py`。')
    text = re.sub(
        r'> ⚠️ \*\*给助手的指令（把本文贴进聊天窗口之前必读）\*\*.*?别用。\*\*正文一个字都不要改。\*\*',
        '> ✅ **给助手的指令**：本文图片已是**本机绝对路径**，整篇直接贴进聊天窗口就能显示。\n>\n'
        '> **正文一个字都不要改**。发言人标记：`👤 我` = 用户本人打的字，'
        '`🧑‍💻 子 Agent 回执` = 子 Agent 交回的调研报告（**不是用户**），'
        '`⚙️ 系统回执` = 框架自动通知，`🤖 WorkBuddy` = 主 Agent。',
        text, flags=re.S)

    with open(out, 'w', encoding='utf-8', newline='\r\n') as f:
        f.write(text)

    print(f'写出: {out}')
    print(f'图片路径改写 {n["img"]} 处｜附件链接 {n["link"]} 处｜'
          f'指向不存在的文件 {n["miss"]} 处')
    if n['miss']:
        print('⚠️ 有路径指向不存在的文件，先确认附件目录是否跟着 md 一起搬过来了')


if __name__ == '__main__':
    main()
