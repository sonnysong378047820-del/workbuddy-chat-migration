#!/usr/bin/env python3
"""从 WorkBuddy 本机原始会话库提取对话全文（字节级保真）+ 还原图片与文件附件。

用法：
    python extract_session.py                              # 自动定位当前工作区最新会话
    python extract_session.py <session.jsonl>              # 输出到 cwd
    python extract_session.py <session.jsonl> <out.md>     # 指定输出
    python extract_session.py <session.jsonl> <out.md> --pkg-root <包目录>
    python extract_session.py ... --max-file-mb 60         # 超过此体积的附件只记原路径
    python extract_session.py ... --abs                    # 图片写本机绝对路径（贴聊天流能显示）
    python extract_session.py ... --no-assets              # 只出文字，不拷附件

图片路径模式（2026-12-02 实测）：
    rel（默认）  相对路径，适合整包搬移；贴进聊天流只会显示 alt 文字
    abs          本机绝对路径，贴进聊天流图片直接渲染出来
                 （实测：相对路径和 file:// 都不行，只有绝对路径能显示）

会话库位置：
    ~/.workbuddy/projects/<工作区路径转义>/*.jsonl
    转义规则：C:\\Users\\User\\WorkBuddy\\2026-09-29-13-18-03
           -> c-Users-User-WorkBuddy-2026-09-29-13-18-03
           （盘符小写，反斜杠与冒号换成连字符）

附件还原（v2，2026-12-02 新增）：
    1. message.content 里的 image_blob_ref / input_image（内嵌 image_blob_ref）
       -> 拷 blob_path 到 <pkg-root>/附件/截图/，命名 r<轮号>-<序号>_<原名>
       -> 正文原样保留用户看到的 @image#N:原名 占位符，紧跟其后插入 markdown 图片
    2. 系统注入块 <user_references> / <attached_files> 里的绝对路径
       -> 拷到 <pkg-root>/附件/文件/，正文该轮插入链接
    3. blob 已不存在时回退到 <image_local_path>（clipboard-images 副本）
    4. 都找不到 -> 正文标注「原件缺失（会话库未保留）」，不静默丢弃

事件类型（每行一个 JSON）：
    message | function_call | function_call_result | reasoning
    | file-history-snapshot | session-meta | ai-title
"""
import json
import os
import re
import sys
import glob
import time
import shutil
import datetime

# 扩展名分流：这些进「截图」，其余进「文件」
IMG_EXT = {'.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp', '.svg', '.avif', '.heic'}
BAD_CHARS = re.compile(r'[\\/:*?"<>|\r\n\t]')


def slugify(workspace: str) -> str:
    """工作区绝对路径 -> projects 目录名。"""
    p = os.path.abspath(workspace)
    p = p.replace(':', '')
    if p:
        p = p[0].lower() + p[1:]
    p = p.replace('\\', '-').replace('/', '-')
    return p.strip('-')


def find_session(workspace=None):
    """定位工作区下最新的 .jsonl 会话文件。"""
    workspace = workspace or os.getcwd()
    root = os.path.join(os.path.expanduser('~'), '.workbuddy', 'projects')
    cand = os.path.join(root, slugify(workspace))
    if not os.path.isdir(cand):
        avail = sorted(os.path.basename(d) for d in glob.glob(os.path.join(root, '*'))
                       if os.path.isdir(d))
        near = [a for a in avail if a.startswith(slugify(workspace)[:24])]
        hint = ('\n相近目录: ' + ', '.join(near)) if near else ''
        raise SystemExit(f'找不到会话目录: {cand}{hint}')
    files = [f for f in glob.glob(os.path.join(cand, '*.jsonl'))]
    if not files:
        raise SystemExit(f'会话目录里没有 .jsonl: {cand}')
    return max(files, key=os.path.getmtime)


def txt_of(content):
    """取文本部分（兼容 str / list）。"""
    if isinstance(content, str):
        return content
    out = []
    for c in content or []:
        if isinstance(c, dict) and c.get('type') in ('input_text', 'output_text', 'text'):
            out.append(c.get('text', ''))
    return '\n'.join(out)


def raw_text_of(content):
    """取原始全文本（含系统注入块），用于捞 <user_references> 等。"""
    return txt_of(content)


TEAMMATE_RE = re.compile(r'<teammate-message\b([^>]*)>(.*?)</teammate-message>', re.S)


def parse_speakers(body):
    """判断这条 user 通道消息到底是谁说的。

    WorkBuddy 派子 Agent 调研时，teammate 交回的报告是以 user 角色注入会话库的——
    如果一律标成「我」，读的人会以为那是用户打的字。返回值：
      ('user', [])          真·用户原话
      ('agent', [ids...])   纯子 Agent 回执（id 为 teammate_id，system 已剔除）
      ('system', [])        纯框架自动通知
      ('mixed', [ids...])   子 Agent 回执里还夹着用户自己的话
    """
    blocks = TEAMMATE_RE.findall(body or '')
    if not blocks:
        return 'user', []
    ids = []
    for attrs, _ in blocks:
        m = re.search(r'teammate_id="([^"]*)"', attrs)
        ids.append(m.group(1) if m else 'unknown')
    agents = [i for i in ids if i != 'system']
    residue = TEAMMATE_RE.sub('', body or '')
    residue = re.sub(r'<system-reminder.*?</system-reminder>', '', residue, flags=re.S)
    residue = re.sub(r'\[Framework Auto-Notification\].*', '', residue, flags=re.S).strip()
    if agents:
        return ('mixed' if len(residue) > 20 else 'agent'), agents
    return 'system', []


def clean_user(t):
    """剥离系统注入块，只留用户原话。"""
    m = re.search(r'<user_query>(.*?)</user_query>', t, re.S)
    if m:
        return m.group(1).strip()
    t = re.sub(r'<system-reminder.*?</system-reminder>', '', t, flags=re.S)
    t = re.sub(r'<(?:user_info|identity_context|product_identity|memory|current_time)'
               r'.*?</(?:user_info|identity_context|product_identity|memory|current_time)>',
               '', t, flags=re.S)
    return t.strip()


def pick_blob(part):
    """从 content part 里取 blob 信息；不是图片返回 None。"""
    if not isinstance(part, dict):
        return None
    t = part.get('type')
    if t == 'image_blob_ref':
        return part
    if t == 'input_image':
        inner = part.get('image')
        if isinstance(inner, dict) and inner.get('type') == 'image_blob_ref':
            d = dict(inner)
            d.setdefault('original_filename', part.get('original_filename'))
            return d
    return None


def norm_path(p):
    """规范化从注入块里捞到的路径：去引号、折叠 JSON 双重转义的反斜杠。"""
    p = (p or '').strip().strip('"').strip()
    q = p
    while '\\\\' in q:
        q = q.replace('\\\\', '\\')
    if os.path.isfile(q):
        return q
    if os.path.isfile(p):
        return p
    return q


def sniff_paths(long_text):
    """从系统注入块里捞用户引用的文件绝对路径（user_references / attached_files）。"""
    paths = []
    for tag in ('user_references', 'attached_files'):
        for m in re.finditer(rf'<{tag}>(.*?)</{tag}>', long_text or '', re.S):
            block = m.group(1)
            # <file path="..."/> 形式
            for fm in re.finditer(r'path="([^"]+)"', block):
                paths.append(fm.group(1))
            # 裸引号路径 "C:\..."
            for qm in re.finditer(r'"([A-Za-z]:\\[^"]+)"', block):
                paths.append(qm.group(1))
    # 规范化 + 去重保序
    seen, out = set(), []
    for p in paths:
        np = norm_path(p)
        k = os.path.normcase(np)
        if k not in seen:
            seen.add(k)
            out.append(np)
    return out


def sniff_local_images(long_text):
    """捞 <image_local_path>...</image_local_path>（clipboard-images 副本，作 fallback）。"""
    return re.findall(r'<image_local_path>(.*?)</image_local_path>', long_text or '')


def safe_name(name, fallback='file'):
    name = (name or fallback).strip() or fallback
    name = BAD_CHARS.sub('_', os.path.basename(name))
    stem, ext = os.path.splitext(name)
    if len(stem) > 70:
        stem = stem[:70]
    return (stem or fallback) + ext


def human(n):
    for u in ('B', 'KB', 'MB', 'GB'):
        if n < 1024 or u == 'GB':
            return f'{n:.0f}{u}' if u == 'B' else f'{n:.1f}{u}'
        n /= 1024.0


def hhmmss(ms):
    try:
        return datetime.datetime.fromtimestamp(ms / 1000).strftime('%H:%M:%S')
    except Exception:
        return '--:--:--'


# ---------------------------------------------------------------- 收集
def demote_nested(t):
    """助手回复里若整段引用了另一份「对话全文」，其 ## 第 N 轮 / ### 👤 会与本文结构撞车，
    降一级即可，不影响阅读。"""
    t = re.sub(r'(?m)^## (第 \d+ 轮)', r'### \1', t)
    t = re.sub(r'(?m)^### (👤|🤖|🧑‍💻|⚙️)', r'#### \1', t)
    return t


def collect(src):
    turns = []
    cur = None
    n_user_msgs = 0
    prev_role = None

    with open(src, encoding='utf-8', errors='replace') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            if d.get('type') != 'message' or d.get('role') not in ('user', 'assistant'):
                continue

            content = d.get('content')
            role = d['role']
            when = hhmmss(d.get('timestamp', 0))
            full = raw_text_of(content)

            if role == 'user':
                n_user_msgs += 1
                has_query = '<user_query>' in full
                body = clean_user(full)
                blobs, locals_ = [], []
                if isinstance(content, list):
                    for part in content:
                        b = pick_blob(part)
                        if b:
                            blobs.append(b)
                locals_ = sniff_local_images(full)

                substantial = bool(body.strip()) or bool(blobs) or bool(locals_)
                kind, speakers = ('user', []) if has_query else parse_speakers(body)
                merge = (prev_role == 'user' and not has_query and cur is not None)
                if merge:
                    if body.strip():
                        cur['u'] = (cur['u'] + '\n\n' + body).strip()
                    cur['files'] += sniff_paths(full)
                    for sp in speakers:          # 同一轮里多个 teammate 回执 → 合并发言人
                        if sp not in cur['speakers']:
                            cur['speakers'].append(sp)
                else:
                    cur = {'n': len(turns) + 1, 'ut': when, 'u': body, 'kind': kind,
                           'speakers': list(speakers),
                           'imgs': [], 'files': sniff_paths(full), 'a': [], 'ai_imgs': []}
                    turns.append(cur)

                # 图片序号：同一条消息内从 1 开始
                base = len(cur['imgs'])
                for i, b in enumerate(blobs, 1):
                    cur['imgs'].append({
                        'idx': base + i,
                        'name': b.get('original_filename') or f'image{base + i}',
                        'blob_path': b.get('blob_path'),
                        'mime': b.get('mime') or '',
                        'size': b.get('size') or 0,
                        'fallback': locals_[i - 1] if i - 1 < len(locals_) else None,
                        'resolved': None,
                    })
                if not blobs:  # 只有 <image_local_path> 没有 blob 记录
                    for i, lp in enumerate(locals_, 1):
                        cur['imgs'].append({
                            'idx': base + i,
                            'name': safe_name(os.path.basename(lp)),
                            'blob_path': None, 'mime': '', 'size': 0,
                            'fallback': lp, 'resolved': None,
                        })
                prev_role = 'user'

            else:  # assistant
                if cur is None:
                    continue
                atext = full.strip()
                if atext:
                    cur['a'].append(demote_nested(atext))
                if isinstance(content, list):
                    for part in content:
                        b = pick_blob(part)
                        if b:
                            cur['ai_imgs'].append(b)
                prev_role = 'assistant'
    return turns, n_user_msgs


# ---------------------------------------------------------------- 资产落地
def materialize(turns, pkg_root, max_mb, enabled=True):
    """复制图片/文件到包内，回填 resolved 路径。返回统计。"""
    stat = {'img_ok': 0, 'img_missing': 0, 'file_ok': 0, 'file_skip': 0,
            'bytes': 0, 'missing': []}
    if not enabled:
        return stat

    img_dir = os.path.join(pkg_root, '附件', '截图')
    file_dir = os.path.join(pkg_root, '附件', '文件')
    os.makedirs(img_dir, exist_ok=True)
    os.makedirs(file_dir, exist_ok=True)
    used = set()

    def target(dirpath, n, i, name):
        nm = safe_name(name)
        stem, ext = os.path.splitext(nm)
        cand = f'r{n:02d}-{i}_{stem}{ext}'
        k = 2
        while cand in used:
            cand = f'r{n:02d}-{i}_{stem}_{k}{ext}'
            k += 1
        used.add(cand)
        return os.path.join(dirpath, cand)

    for t in turns:
        for im in t['imgs']:
            srcp = im.get('blob_path')
            if not (srcp and os.path.isfile(srcp)):
                srcp = im.get('fallback')
            if not (srcp and os.path.isfile(srcp)):
                im['resolved'] = None
                stat['img_missing'] += 1
                stat['missing'].append(f"r{t['n']}-{im['idx']} {im['name']}")
                continue
            dst = target(img_dir, t['n'], im['idx'], im['name'])
            try:
                shutil.copy2(srcp, dst)
                im['resolved'] = dst
                im['bytes'] = os.path.getsize(dst)
                stat['img_ok'] += 1
                stat['bytes'] += im['bytes']
            except Exception as e:
                im['resolved'] = None
                stat['img_missing'] += 1
                stat['missing'].append(f"r{t['n']}-{im['idx']} {im['name']} ({e})")

        seen = set()
        uniq = []
        for p in t['files']:
            k = os.path.normcase(p)
            if k in seen:
                continue
            seen.add(k)
            uniq.append(p)
        t['files'] = uniq

        for p in t['files']:
            rec = {'src': p, 'resolved': None, 'bytes': 0, 'note': ''}
            if not os.path.isfile(p):
                rec['note'] = '原路径已不存在'
                stat['file_skip'] += 1
                t.setdefault('file_recs', []).append(rec)
                continue
            size = os.path.getsize(p)
            if size > max_mb * 1024 * 1024:
                rec['note'] = f'体积 {human(size)}，超过 {max_mb}MB 未随包'
                stat['file_skip'] += 1
                t.setdefault('file_recs', []).append(rec)
                continue
            dst = target(file_dir, t['n'], len(t.get('file_recs', [])) + 1, os.path.basename(p))
            try:
                shutil.copy2(p, dst)
                rec['resolved'] = dst
                rec['bytes'] = size
                stat['file_ok'] += 1
                stat['bytes'] += size
            except Exception as e:
                rec['note'] = f'复制失败：{e}'
                stat['file_skip'] += 1
            t.setdefault('file_recs', []).append(rec)
    return stat


# ---------------------------------------------------------------- 渲染
def rel(p, out_dir):
    """绝对路径 -> 相对 md 所在目录的 posix 路径。"""
    try:
        r = os.path.relpath(p, out_dir)
    except Exception:
        r = p
    return r.replace('\\', '/')


def render(turns, src, out, out_dir, img_mode='rel'):
    L = ['# 对话全文', '',
         f'> **来源**：本机原始会话记录 `{src}`',
         '> **提取方式**：直接解析系统 JSONL 会话库，**文本字节级保真**（emoji / markdown / 链接原样保留）。',
         f'> **会话 ID**：{os.path.basename(src).replace(".jsonl", "")}',
         '',
         '**发言人标记（重要）**：',
         '',
         '| 标记 | 含义 |',
         '|---|---|',
         '| 👤 我 | **你本人打的字**，只有这一类属于用户 |',
         '| 🧑‍💻 子 Agent 回执 | WorkBuddy 派出去的子 Agent（teammate）交回的调研报告，被系统以 user 通道注入，**不是你说的** |',
         '| ⚙️ 系统回执 | 框架自动通知（子 Agent 完成、被中断等），无正文 |',
         '| 🤖 WorkBuddy | 主 Agent 的回复 |',
         '',
         '**说明**：用户消息中的系统注入块已剥离，只保留用户实际说过的话；'
         '附图与随包文件已拷入 `附件/`，正文保留原始 `@image#N:文件名` 占位符并紧随其后插入预览。'
         + ('　⚠️ 本文件图片为**本机绝对路径**，可直接粘进聊天流显示；整包搬到别的机器后需重新生成。'
            if img_mode == 'abs' else
            '　图片为相对路径，适合整包搬移；若要贴进聊天流让图片直接显示，改用 `--abs` 重新生成。'),
         '']
    if img_mode != 'abs':
        L += ['> ⚠️ **给助手的指令（把本文贴进聊天窗口之前必读）**',
              '>',
              '> 本文图片是**相对路径**（`附件/截图/xxx.png`）。直接贴出来，聊天窗口里'
              '**只会显示 alt 文字，看不到图**——这是实测结论。',
              '>',
              '> 贴之前二选一：① 跑 `skills/chat-migration-pack/scripts/make_abs.py 本文件`，'
              '生成 `_绝对路径.md` 贴那一份；② 把 `附件/截图/xxx.png` 逐条换成本机解压目录的绝对路径。',
              '>',
              '> 另外：`file:///` 写法会变成字面文本，别用。**正文一个字都不要改。**',
              '']
    L += ['---', '']

    for t in turns:
        kind = t.get('kind', 'user')
        spk = [s for s in t.get('speakers', []) if s]
        note = ''
        if kind == 'agent' and spk:
            head = (f'### 🧑‍💻 子 Agent 回执 · {spk[0]}（{t["ut"]}）' if len(spk) == 1
                    else f'### 🧑‍💻 子 Agent 回执 ×{len(spk)} · {"、".join(spk)}（{t["ut"]}）')
            note = ('> 这条**不是你说的**——是 WorkBuddy 派出去的子 Agent `%s` 交回的调研报告，原文如下。' % spk[0]
                    if len(spk) == 1 else
                    '> 这 %d 条**不是你说的**——是 WorkBuddy 派出去的子 Agent（`%s`）交回的调研报告，原文如下。'
                    % (len(spk), '、'.join(spk)))
        elif kind in ('agent', 'system'):
            head = f'### ⚙️ 系统回执（{t["ut"]}）'
            note = '> 这是框架自动通知（子 Agent 完成/中断），不是你说的话。'
        else:
            head = f'### 👤 我（{t["ut"]}）'
            if spk:
                note = '> ⚠️ 本轮除你的话之外，还夹带了子 Agent（`%s`）的回执，已附在后文，注意区分。' % '、'.join(spk)
        L += [f'## 第 {t["n"]} 轮', '', head, '']
        if note:
            L += [note, '']
        u = t['u']
        if not u.strip() and t['imgs']:
            u = '（无文字，见图片）'
        L += [u or '（无文字，见附件）', '']

        if t['imgs']:
            L += ['> 📎 **本轮附图**', '>']
            for im in t['imgs']:
                tag = f'图{im["idx"]}'
                if im['resolved']:
                    if img_mode == 'abs':
                        p = os.path.abspath(im['resolved']).replace('\\', '/')
                    else:
                        p = rel(im['resolved'], out_dir)
                    L.append(f'> **{tag}** · `{im["name"]}` · {human(im.get("bytes") or im.get("size") or 0)}')
                    L.append(f'>')
                    L.append(f'> ![{tag} {im["name"]}]({p})')
                else:
                    L.append(f'> **{tag}** · `{im["name"]}` · ⚠️ 原件缺失（会话库未保留）')
                L.append('>')
            if L[-1] == '>':
                L.pop()
            L.append('')

        if t.get('file_recs'):
            L += ['> 📁 **本轮随包文件**', '>']
            for f in t['file_recs']:
                nm = os.path.basename(f['src'])
                if f['resolved']:
                    fp = (os.path.abspath(f['resolved']).replace('\\', '/')
                          if img_mode == 'abs' else rel(f['resolved'], out_dir))
                    L.append(f'> [`{nm}`]({fp}) · {human(f["bytes"])}')
                else:
                    L.append(f'> `{nm}` · {f["note"]} · 原路径 `{f["src"]}`')
            L.append('')

        L += ['### 🤖 WorkBuddy（主 Agent）', '']
        L += [x for a in t['a'] for x in (a, '')] or ['（本轮无文字回复）', '']
        L += ['---', '']

    text = '\n'.join(L)
    with open(out, 'w', encoding='utf-8') as f:
        f.write(text)
    return len(text)


def main():
    argv = sys.argv[1:]
    pkg_root = None
    max_mb = 60
    assets = True
    img_mode = 'rel'
    pos = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == '--pkg-root':
            pkg_root = argv[i + 1]; i += 2; continue
        if a == '--max-file-mb':
            max_mb = float(argv[i + 1]); i += 2; continue
        if a == '--abs':
            img_mode = 'abs'; i += 1; continue
        if a == '--no-assets':
            assets = False; i += 1; continue
        pos.append(a); i += 1

    src = pos[0] if pos and pos[0] not in ('', '-') else find_session()
    out = pos[1] if len(pos) > 1 and pos[1] else os.path.join(
        os.getcwd(), f'对话全文_{time.strftime("%Y-%m-%d")}.md')
    out = os.path.abspath(out)
    out_dir = os.path.dirname(out)
    pkg_root = os.path.abspath(pkg_root or out_dir)

    turns, n_user = collect(src)
    st = materialize(turns, pkg_root, max_mb, assets)
    nbytes = render(turns, src, out, out_dir, img_mode)

    n_img = sum(len(t['imgs']) for t in turns)
    n_file = sum(len(t.get('file_recs', [])) for t in turns)
    print(f'写出: {out}')
    print(f'轮次: {len(turns)}　字节: {nbytes:,}　user消息: {n_user}')
    print(f'图片: {n_img} 处（还原 {st["img_ok"]}，缺失 {st["img_missing"]}）'
          f'　文件: {n_file} 个（随包 {st["file_ok"]}，跳过 {st["file_skip"]}）'
          f'　附件合计 {human(st["bytes"])}')
    if st['missing']:
        print('未还原清单: ' + '; '.join(st['missing'][:8]) +
              (' …' if len(st['missing']) > 8 else ''))
    if assets:
        print(f'附件目录: {os.path.join(pkg_root, "附件")}')


if __name__ == '__main__':
    main()
