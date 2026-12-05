#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""修正已生成的「对话全文.md」里的发言人标记（老包补丁工具）。

背景：旧版 extract_session.py 把「子 Agent 回执」（teammate-message，系统以 user
通道注入）一律标成 `### 👤 我`，读的人会以为那是用户打的字。本脚本只改**标题行与
插入的提示行**，正文一个字不动；原文件先备份为 `.bak`。

用法：
    python relabel_speakers.py "对话全文_xxx.md" [更多.md ...]

改三件事：
  1. `### 👤 我（时间）` 且正文首个非空行是 <teammate-message> → 改成
     `### 🧑‍💻 子 Agent 回执 · <id>（时间）`（多条则 ×N 并列出 id）
    全是 teammate_id="system" → `### ⚙️ 系统回执（时间）`
  2. `### 🤖 助手` → `### 🤖 WorkBuddy（主 Agent）`
  3. 文件头「**说明**」之前插入发言人标记表（只插一次）
"""
import os
import re
import shutil
import sys

TEAMMATE_ID = re.compile(r'<teammate-message\b[^>]*?teammate_id="([^"]*)"')
HEAD_USER = re.compile(r'^###\s+(?:👤|🧑)\s*我（(.*?)）\s*$')
HEAD_ASSIST = re.compile(r'^###\s+🤖\s+助手\s*$')
BLOCK_START = re.compile(r'^#{2,3}\s')

LEGEND = """
**发言人标记（重要）**：

| 标记 | 含义 |
|---|---|
| 👤 我 | **你本人打的字**，只有这一类属于用户 |
| 🧑‍💻 子 Agent 回执 | WorkBuddy 派出去的子 Agent（teammate）交回的调研报告，被系统以 user 通道注入，**不是你说的** |
| ⚙️ 系统回执 | 框架自动通知（子 Agent 完成、被中断等），无正文 |
| 🤖 WorkBuddy | 主 Agent 的回复 |
"""


def block_ids(lines, i):
    """从标题行 i 之后，收集本段内所有 teammate_id（遇到下一级标题即停）。"""
    ids, j = [], i + 1
    while j < len(lines) and not BLOCK_START.match(lines[j]):
        ids += TEAMMATE_ID.findall(lines[j])
        j += 1
    out = []
    for x in ids:
        if x not in out:
            out.append(x)
    return out, j


def first_body_line(lines, i):
    j = i + 1
    while j < len(lines) and not lines[j].strip():
        j += 1
    if j < len(lines) and not BLOCK_START.match(lines[j]):
        return lines[j]
    return ''


def process(path):
    with open(path, encoding='utf-8') as f:
        text = f.read()
    lines = text.split('\n')
    changed = 0

    # 先处理发言人标题
    i = 0
    while i < len(lines):
        m = HEAD_USER.match(lines[i])
        if m:
            when = m.group(1)
            ids, _ = block_ids(lines, i)
            agents = [x for x in ids if x != 'system']
            if agents:
                if len(agents) == 1:
                    head = f'### 🧑‍💻 子 Agent 回执 · {agents[0]}（{when}）'
                    note = (f'> 这条**不是你说的**——是 WorkBuddy 派出去的子 Agent '
                            f'`{agents[0]}` 交回的调研报告，原文如下。')
                else:
                    head = f'### 🧑‍💻 子 Agent 回执 ×{len(agents)} · {("、".join(agents))}（{when}）'
                    note = (f'> 这 {len(agents)} 条**不是你说的**——是 WorkBuddy 派出去的子 Agent'
                            f'（`{"、".join(agents)}`）交回的调研报告，原文如下。')
                lines[i] = head
                lines.insert(i + 1, '')
                lines.insert(i + 2, note)
                changed += 1
                i += 3
                continue
            if ids:                                    # 只有 system
                lines[i] = f'### ⚙️ 系统回执（{when}）'
                lines.insert(i + 1, '')
                lines.insert(i + 2, '> 这是框架自动通知（子 Agent 完成/中断），不是你说的话。')
                changed += 1
                i += 3
                continue
        elif HEAD_ASSIST.match(lines[i]):
            lines[i] = '### 🤖 WorkBuddy（主 Agent）'
            changed += 1
        i += 1

    # 文件头插图例（只插一次）
    txt = '\n'.join(lines)
    if '发言人标记（重要）' not in txt:
        idx = txt.find('**说明**')
        if idx < 0:
            # 只在文件头前 40 行内找分隔线；找不到就放弃插图例。
            # （旧写法 txt.find('---', 200) 会命中正文表格的 |---|---|，
            #   把图例插进表格中间，2026-12-05 实测踩过。）
            head = '\n'.join(txt.split('\n')[:40])
            k = head.find('---', 200)
            idx = k if k > 0 else -1
        if idx > 0:
            txt = txt[:idx] + LEGEND.strip() + '\n\n' + txt[idx:]
    if '标题标记已按发言人规则修正' not in txt:
        txt = txt.replace('# 对话全文\n', '# 对话全文\n\n> 本文件标题标记已按发言人规则修正（正文未改动）。\n', 1)

    bak = path + '.bak'
    if not os.path.exists(bak):
        shutil.copy2(path, bak)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(txt)
    return changed


def main():
    files = [a for a in sys.argv[1:] if a]
    if not files:
        print('用法: python relabel_speakers.py "对话全文_xxx.md" [...]')
        sys.exit(2)
    for p in files:
        if not os.path.isfile(p):
            print(f'跳过（不存在）: {p}')
            continue
        n = process(p)
        print(f'改标题 {n} 处: {p}　（备份 {os.path.basename(p)}.bak）')


if __name__ == '__main__':
    main()
