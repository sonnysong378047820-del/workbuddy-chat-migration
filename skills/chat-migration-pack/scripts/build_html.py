#!/usr/bin/env python3
"""把「对话全文.md」渲染成带左侧轮次目录的单文件 HTML（离线可读）。

用法：
    python build_html.py <对话全文.md>
    python build_html.py <对话全文.md> --out 对话全文.html
    python build_html.py <对话全文.md> --no-embed     # 不内嵌图片，用相对路径
    python build_html.py <对话全文.md> --title "对话全文 · 模型选型与API"

特性：
    · 左侧固定目录：轮号 + 时间 + 当轮提问摘要，点击平滑跳转
    · 滚动自动高亮当前轮（scrollspy），底部显示 N/总轮数
    · 目录搜索框，输入关键词过滤轮次
    · 图片默认 base64 内嵌 -> 单个 html 拷到任何机器都能看图
    · 图片点击放大（简易 lightbox），Esc 关闭
    · 表格可横向滚动，代码块可横向滚动
    · 纯标准库，无第三方依赖
"""
import os
import re
import sys
import html
import base64
import argparse

CSS = """
:root{
  --ink:#1f2328; --sub:#5b6673; --line:#e3e8ee; --bg:#ffffff;
  --side:#f7f8fa; --accent:#2f6fd0; --accent-weak:#e8f0fc;
  --quote:#f6f8fb; --code:#f4f6f8; --warn:#c2410c;
}
*{box-sizing:border-box}
html,body{margin:0;padding:0}
body{
  font-family:"Microsoft YaHei","PingFang SC","Hiragino Sans GB",system-ui,-apple-system,sans-serif;
  font-size:15px; line-height:1.75; color:var(--ink); background:var(--bg);
  -webkit-font-smoothing:antialiased;
}
.layout{display:flex; align-items:flex-start}
/* ---------- 侧栏 ---------- */
.side{
  position:sticky; top:0; height:100vh; width:300px; flex:0 0 300px;
  background:var(--side); border-right:1px solid var(--line);
  display:flex; flex-direction:column; overflow:hidden;
}
.side-head{padding:16px 16px 10px; border-bottom:1px solid var(--line)}
.side-title{font-size:15px; font-weight:700; letter-spacing:.2px}
.side-meta{font-size:12px; color:var(--sub); margin-top:4px}
.search{
  margin:10px 16px 8px; padding:7px 10px; width:calc(100% - 32px);
  border:1px solid var(--line); border-radius:7px; background:#fff;
  font-size:13px; color:var(--ink); outline:none; font-family:inherit;
}
.search:focus{border-color:var(--accent); box-shadow:0 0 0 3px var(--accent-weak)}
.toc{flex:1; overflow-y:auto; padding:10px 8px 24px}
.toc a{
  display:block; padding:7px 10px; margin:2px 0; border-radius:7px;
  text-decoration:none; color:var(--ink); font-size:13px; line-height:1.4;
  border-left:3px solid transparent;
}
.toc a:hover{background:#eef1f5}
.toc a.on{background:var(--accent-weak); border-left-color:var(--accent); color:#123a72}
.toc .no{font-variant-numeric:tabular-nums; font-weight:700; color:var(--accent); margin-right:6px}
.toc .tm{color:var(--sub); font-size:11.5px; margin-left:4px}
.toc .pv{display:block; width:100%; color:var(--sub); font-size:11.8px; line-height:1.35;
  margin-top:2px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap}
.toc-empty{padding:14px 10px; color:var(--sub); font-size:12.5px}
.side-foot{
  padding:9px 16px; border-top:1px solid var(--line); font-size:12px; color:var(--sub);
  display:flex; justify-content:space-between; align-items:center;
}
.bar{height:3px; background:var(--line); border-radius:2px; flex:1; margin-left:10px; overflow:hidden}
.bar i{display:block; height:100%; width:0; background:var(--accent); transition:width .2s}
/* ---------- 正文 ---------- */
.doc{flex:1; min-width:0; padding:34px 48px 120px; max-width:980px}
h1{font-size:26px; margin:0 0 18px; letter-spacing:.3px}
h2{
  font-size:20px; margin:46px 0 14px; padding-bottom:9px; border-bottom:2px solid var(--line);
  scroll-margin-top:18px;
}
h2 .badge{
  display:inline-block; font-size:12px; font-weight:600; color:#fff; background:var(--accent);
  padding:2px 9px; border-radius:20px; margin-right:9px; vertical-align:2px;
}
h3{font-size:16px; margin:22px 0 8px; color:#2c3a47}
h4{font-size:15px; margin:18px 0 6px; color:#3a4a58}
h5,h6{font-size:14px; margin:14px 0 6px; color:var(--sub)}
p{margin:9px 0}
a{color:var(--accent); text-decoration:none; border-bottom:1px solid #c6d9f5}
a:hover{border-bottom-color:var(--accent)}
strong{font-weight:700}
code{
  background:var(--code); padding:1.5px 5px; border-radius:4px;
  font-family:"Cascadia Mono",Consolas,"Courier New",monospace; font-size:13px;
  word-break:break-word;
}
pre{
  background:var(--code); border:1px solid var(--line); border-radius:9px;
  padding:13px 15px; overflow-x:auto; margin:12px 0;
}
pre code{background:none; padding:0; font-size:12.8px; line-height:1.6; white-space:pre}
blockquote{
  margin:12px 0; padding:10px 15px; background:var(--quote);
  border-left:3px solid #c9d6e6; border-radius:0 8px 8px 0; color:#3d4b59;
}
blockquote p{margin:5px 0}
blockquote img{
  max-width:100%; max-height:640px; width:auto; border-radius:8px;
  border:1px solid var(--line); margin:6px 0; display:block;
}
hr{border:0; border-top:1px dashed var(--line); margin:26px 0}
ul,ol{margin:9px 0; padding-left:24px}
li{margin:4px 0}
.tw{overflow-x:auto; margin:13px 0; border:1px solid var(--line); border-radius:9px}
table{border-collapse:collapse; width:100%; font-size:13.5px; background:#fff}
th,td{border-bottom:1px solid var(--line); padding:8px 12px; text-align:left; vertical-align:top}
th{background:#f3f6fa; font-weight:700; white-space:nowrap}
tr:last-child td{border-bottom:0}
tbody tr:hover{background:#fafbfd}
img.zoom{cursor:zoom-in; max-width:100%; border-radius:8px; border:1px solid var(--line); margin:8px 0; display:block}
.turn-open{border-top:2px solid var(--line); margin-top:34px}
h2#turn-1{border-top:0; margin-top:8px}
/* ---------- lightbox ---------- */
#lb{
  position:fixed; inset:0; background:rgba(20,26,34,.88); display:none;
  align-items:center; justify-content:center; z-index:999; padding:28px; cursor:zoom-out;
}
#lb img{max-width:96vw; max-height:92vh; border-radius:8px; box-shadow:0 18px 50px rgba(0,0,0,.45)}
#lb.on{display:flex}
/* ---------- 回到顶部 ---------- */
#top{
  position:fixed; right:26px; bottom:26px; width:40px; height:40px; border-radius:50%;
  background:#fff; border:1px solid var(--line); color:var(--sub); font-size:16px;
  display:none; align-items:center; justify-content:center; cursor:pointer;
  box-shadow:0 6px 18px rgba(20,30,50,.12); z-index:50;
}
#top.on{display:flex}
@media (max-width:900px){
  .layout{display:block}
  .side{position:static; width:auto; height:auto; flex:none; border-right:0; border-bottom:1px solid var(--line)}
  .toc{max-height:190px}
  .doc{padding:22px 18px 90px; max-width:none}
  h2{font-size:18px}
}
@media print{
  .side,#top{display:none}
  .doc{max-width:none; padding:0}
  a{border-bottom:0; color:inherit}
}
"""

JS = """
(function(){
  var links = Array.prototype.slice.call(document.querySelectorAll('.toc a'));
  var secs = links.map(function(a){ return document.getElementById(a.getAttribute('href').slice(1)); })
                  .filter(Boolean);
  var cur = -1, total = secs.length;
  var numEl = document.getElementById('pnum'), barEl = document.getElementById('pbar');
  var topBtn = document.getElementById('top');

  function setActive(i){
    if(i === cur) return;
    if(cur >= 0 && links[cur]) links[cur].classList.remove('on');
    cur = i;
    if(links[i]) links[i].classList.add('on');
    if(numEl) numEl.textContent = (i + 1) + ' / ' + total;
    if(barEl) barEl.style.width = ((i + 1) / total * 100) + '%';
    var a = links[i];
    if(a){
      var box = document.querySelector('.toc');
      var r = a.getBoundingClientRect(), br = box.getBoundingClientRect();
      if(r.top < br.top + 4) box.scrollTop -= (br.top + 4 - r.top);
      else if(r.bottom > br.bottom - 4) box.scrollTop += (r.bottom - br.bottom + 4);
    }
  }

  function onScroll(){
    var y = window.scrollY + 120, idx = 0;
    for(var i = 0; i < secs.length; i++){
      if(secs[i].offsetTop <= y) idx = i; else break;
    }
    setActive(idx);
    if(topBtn) topBtn.classList.toggle('on', window.scrollY > 600);
  }
  window.addEventListener('scroll', onScroll, {passive:true});
  window.addEventListener('resize', onScroll);
  onScroll();

  links.forEach(function(a, i){
    a.addEventListener('click', function(e){
      e.preventDefault();
      var s = document.getElementById(a.getAttribute('href').slice(1));
      if(!s) return;
      window.scrollTo({top: s.offsetTop - 12, behavior:'smooth'});
      setActive(i);
      history.replaceState(null, '', a.getAttribute('href'));
    });
  });

  var box = document.getElementById('q');
  if(box){
    box.addEventListener('input', function(){
      var q = box.value.trim().toLowerCase();
      var hit = 0;
      links.forEach(function(a){
        var ok = !q || a.textContent.toLowerCase().indexOf(q) >= 0;
        a.style.display = ok ? '' : 'none';
        if(ok) hit++;
      });
      var empty = document.getElementById('empty');
      if(empty) empty.style.display = hit ? 'none' : 'block';
    });
  }

  document.addEventListener('keydown', function(e){
    if(e.key === 'Escape'){ var l = document.getElementById('lb'); if(l) l.classList.remove('on'); }
    if(e.altKey && (e.key === 'ArrowDown' || e.key === 'ArrowUp')){
      e.preventDefault();
      var n = Math.max(0, Math.min(total - 1, cur + (e.key === 'ArrowDown' ? 1 : -1)));
      var s = secs[n];
      if(s) window.scrollTo({top: s.offsetTop - 12, behavior:'smooth'});
    }
  });

  var lb = document.getElementById('lb'), lbImg = lb ? lb.querySelector('img') : null;
  document.addEventListener('click', function(e){
    var t = e.target;
    if(t && t.tagName === 'IMG' && t.closest('.doc')){
      if(lbImg){ lbImg.src = t.src; lb.classList.add('on'); }
    } else if(t === lb || t === lbImg){
      lb.classList.remove('on');
    }
  });
  if(topBtn) topBtn.addEventListener('click', function(){ window.scrollTo({top:0, behavior:'smooth'}); });
})();
"""


# ------------------------------------------------------------------ 块解析
def split_blocks(lines):
    blocks, i, n = [], 0, len(lines)
    while i < n:
        s = lines[i].rstrip()
        st = s.strip()
        if not st:
            i += 1
            continue

        if st.startswith('```'):
            lang = st[3:].strip()
            buf, i = [], i + 1
            while i < n and not lines[i].strip().startswith('```'):
                buf.append(lines[i].rstrip())
                i += 1
            i += 1
            blocks.append(('code', (lang, '\n'.join(buf))))
            continue

        m = re.match(r'^(#{1,6})\s+(.*)$', st)
        if m:
            blocks.append(('h', (len(m.group(1)), m.group(2).strip())))
            i += 1
            continue

        if re.match(r'^(-{3,}|\*{3,}|_{3,})$', st):
            blocks.append(('hr', None))
            i += 1
            continue

        if st.startswith('|') and i + 1 < n and re.match(r'^\|[\s:\-|]+\|?$', lines[i + 1].strip()):
            head = st
            i += 1
            align = lines[i].strip()
            i += 1
            rows = []
            while i < n and lines[i].strip().startswith('|'):
                rows.append(lines[i].strip())
                i += 1
            blocks.append(('table', (head, align, rows)))
            continue

        if st.startswith('>'):
            buf = []
            while i < n and lines[i].strip().startswith('>'):
                buf.append(re.sub(r'^\s*>\s?', '', lines[i].rstrip()))
                i += 1
            blocks.append(('quote', buf))
            continue

        m = re.match(r'^(\s*)([-*+]|\d+[.)])\s+(.*)$', s)
        if m:
            items = []
            while i < n:
                mm = re.match(r'^(\s*)([-*+]|\d+[.)])\s+(.*)$', lines[i].rstrip())
                if not mm:
                    break
                items.append((len(mm.group(1)), mm.group(2), mm.group(3)))
                i += 1
            blocks.append(('list', items))
            continue

        buf = [st]
        i += 1
        while i < n:
            t = lines[i].strip()
            if not t:
                break
            if re.match(r'^(#{1,6}\s|>|\||```|(-{3,}|\*{3,}|_{3,})$)',
                        t) or re.match(r'^\s*([-*+]|\d+[.)])\s+', lines[i]):
                break
            buf.append(lines[i].rstrip())
            i += 1
        blocks.append(('p', buf))
    return blocks


# ------------------------------------------------------------------ 行内渲染
def esc(t):
    return html.escape(t, quote=True)


def inline(t):
    t = esc(t)
    t = re.sub(r'`([^`]+)`', r'<code>\1</code>', t)
    t = re.sub(r'!\[([^\]]*)\]\(([^)\s]+)\)', r'<img class="zoom" alt="\1" src="\2" loading="lazy">', t)
    t = re.sub(r'\[([^\]]+)\]\(([^)\s]+)\)', r'<a href="\2" target="_blank" rel="noopener">\1</a>', t)
    t = re.sub(r'\*\*([^*]+)\*\*', r'<strong>\1</strong>', t)
    t = re.sub(r'(?<!\*)\*([^*\n]+)\*(?!\*)', r'<em>\1</em>', t)
    t = re.sub(r'~~([^~]+)~~', r'<del>\1</del>', t)
    return t


def render_table(head, align, rows):
    def cells(line):
        line = line.strip()
        if line.startswith('|'):
            line = line[1:]
        if line.endswith('|'):
            line = line[:-1]
        return [c.strip() for c in line.split('|')]

    aligns = []
    for c in cells(align):
        c = c.strip()
        if c.startswith(':') and c.endswith(':'):
            aligns.append('center')
        elif c.endswith(':'):
            aligns.append('right')
        else:
            aligns.append('left')

    out = ['<div class="tw"><table><thead><tr>']
    for j, c in enumerate(cells(head)):
        al = aligns[j] if j < len(aligns) else 'left'
        out.append(f'<th style="text-align:{al}">{inline(c)}</th>')
    out.append('</tr></thead><tbody>')
    for r in rows:
        cs = cells(r)
        out.append('<tr>')
        for j, c in enumerate(cs):
            al = aligns[j] if j < len(aligns) else 'left'
            out.append(f'<td style="text-align:{al}">{inline(c)}</td>')
        out.append('</tr>')
    out.append('</tbody></table></div>')
    return ''.join(out)


def render_blocks(blocks):
    out = []
    for kind, payload in blocks:
        if kind == 'h':
            lv, txt = payload
            out.append(f'<h{lv}>{inline(txt)}</h{lv}>')
        elif kind == 'hr':
            out.append('<hr>')
        elif kind == 'code':
            lang, code = payload
            cls = f' class="lang-{esc(lang)}"' if lang else ''
            out.append(f'<pre><code{cls}>{esc(code)}</code></pre>')
        elif kind == 'table':
            out.append(render_table(*payload))
        elif kind == 'quote':
            inner = render_blocks(split_blocks(payload))
            out.append(f'<blockquote>{inner}</blockquote>')
        elif kind == 'list':
            items = payload
            has_ol = any(re.match(r'\d', mk) for _, mk, _ in items)
            tag = 'ol' if has_ol and all(re.match(r'\d', mk) for _, mk, _ in items) else 'ul'
            out.append(f'<{tag}>')
            for ind, mk, txt in items:
                pad = f' style="margin-left:{min(ind, 8) * 14}px"' if ind else ''
                out.append(f'<li{pad}>{inline(txt)}</li>')
            out.append(f'</{tag}>')
        else:  # p
            out.append('<p>' + '<br>'.join(inline(x) for x in payload) + '</p>')
    return '\n'.join(out)


# ------------------------------------------------------------------ 目录
TURN_RE = re.compile(r'^第\s*(\d+)\s*轮$')
# 除了「👤 我」，还要吃到子 Agent 回执 / 系统回执的标题，否则侧栏时间会被吞掉
WHO_RE = re.compile(r'^(?:👤|🧑|🧑‍💻|⚙️|⚙|📥)[^\n]*?（(.*?)）$')
AGENT_WHO = ('🧑‍💻', '📥', '子 Agent', '子Agent')


def build_toc(blocks):
    turns = []
    for kind, payload in blocks:
        if kind != 'h':
            continue
        lv, txt = payload
        m = TURN_RE.match(txt.strip())
        if lv == 2 and m:
            turns.append({'n': int(m.group(1)), 'time': '', 'preview': '', 'pending': True})
        elif lv == 3 and turns and turns[-1].get('pending'):
            wm = WHO_RE.match(txt.strip())
            if wm:
                turns[-1]['time'] = wm.group(1)
                turns[-1]['agent'] = any(k in txt for k in AGENT_WHO)
                turns[-1]['pending'] = False
        elif kind == 'p' and False:
            pass
    # 第二轮：补提问摘要（只取用户那一侧，进了「🤖 助手」就不再取值）
    idx = -1
    in_answer = False
    for kind, payload in blocks:
        if kind == 'h':
            lv, txt = payload
            if lv == 2 and TURN_RE.match(txt.strip()):
                idx += 1
                in_answer = False
            elif lv == 3 and txt.strip().startswith('🤖'):
                in_answer = True
            continue
        if kind == 'p' and 0 <= idx < len(turns) and not turns[idx]['preview'] and not in_answer:
            txt = ' '.join(payload)
            mt = re.search(r'<teammate-message[^>]*?summary="([^"]*)"', txt)
            if mt:                                            # 子 Agent 回执：摘要取 summary 属性，比标签头好读
                turns[idx]['preview'] = '〔子Agent〕' + mt.group(1)[:38]
                continue
            txt = re.sub(r'!\[[^\]]*\]\([^)]*\)', '', txt)
            txt = re.sub(r'@?"[A-Za-z]:[^"]*"', '', txt)      # @"E:\...\x.rar" 这类路径引用
            txt = re.sub(r'@image#\d+:[A-Za-z0-9_\-.()]+', '', txt)
            txt = re.sub(r'[@>*`#]', '', txt).strip()
            txt = re.sub(r'\s+', ' ', txt)
            if txt:
                turns[idx]['preview'] = txt[:46] + ('…' if len(txt) > 46 else '')
    return turns


# ------------------------------------------------------------------ 主流程
def embed_images(text, base_dir, limit_mb=8):
    """把 ![](相对路径) 换成 data URI，保证单文件可拷。"""
    def rep(m):
        alt, src = m.group(1), m.group(2)
        if src.startswith(('http://', 'https://', 'data:')):
            return m.group(0)
        p = os.path.normpath(os.path.join(base_dir, src.replace('/', os.sep)))
        if not os.path.isfile(p):
            return m.group(0)
        if os.path.getsize(p) > limit_mb * 1024 * 1024:
            return m.group(0)
        ext = os.path.splitext(p)[1].lower().lstrip('.')
        mime = {'jpg': 'jpeg', 'svg': 'svg+xml', 'jpeg': 'jpeg'}.get(ext, ext or 'png')
        try:
            b = base64.b64encode(open(p, 'rb').read()).decode('ascii')
        except Exception:
            return m.group(0)
        return f'![{alt}](data:image/{mime};base64,{b})'
    return re.sub(r'!\[([^\]]*)\]\(([^)]+)\)', rep, text)


def main():
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument('md')
    ap.add_argument('--out', default='')
    ap.add_argument('--title', default='')
    ap.add_argument('--no-embed', action='store_true')
    ap.add_argument('--limit-mb', type=float, default=8.0)
    a = ap.parse_args()

    md_path = os.path.abspath(a.md)
    if not os.path.isfile(md_path):
        raise SystemExit(f'找不到文件: {md_path}')
    base_dir = os.path.dirname(md_path)
    text = open(md_path, encoding='utf-8').read()
    if not a.no_embed:
        text = embed_images(text, base_dir, a.limit_mb)

    lines = text.splitlines()
    blocks = split_blocks(lines)

    # 文档大标题（一级标题）抽出来做页面标题，正文不再重复
    doc_title = a.title
    if not doc_title:
        for kind, payload in blocks:
            if kind == 'h' and payload[0] == 1:
                doc_title = payload[1]
                break
        doc_title = doc_title or '对话全文'

    body_blocks = []
    for kind, payload in blocks:
        if kind == 'h' and payload[0] == 1:
            continue
        body_blocks.append((kind, payload))

    turns = build_toc(body_blocks)
    n_img = text.count('data:image/')
    n_turn = len(turns)
    size_kb = len(text.encode('utf-8')) // 1024

    # 正文渲染时给每个「第 N 轮」标题加 id 与序号徽章（用 md 里的真实轮号，避免与目录错位）
    body = render_blocks(body_blocks)

    def tag_turn(m):
        n = m.group(1)
        return (f'<h2 id="turn-{n}" class="turn-open">'
                f'<span class="badge">{n}</span>第 {n} 轮</h2>')
    body = re.sub(r'<h2>第\s*(\d+)\s*轮</h2>', tag_turn, body)

    toc_html = []
    for t in turns:
        toc_html.append(
            f'<a href="#turn-{t["n"]}"><span class="no">{t["n"]:02d}</span>'
            f'<span class="tm">{esc(t["time"])}</span>'
            f'<span class="pv">{esc(t["preview"] or "（无文字，见附件）")}</span></a>')
    if not toc_html:
        toc_html.append('<div class="toc-empty">未识别到「## 第 N 轮」结构</div>')

    out_html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(doc_title)}</title>
<style>{CSS}</style>
</head>
<body>
<div class="layout">
  <aside class="side">
    <div class="side-head">
      <div class="side-title">{esc(doc_title)}</div>
      <div class="side-meta">{n_turn} 轮 · {size_kb:,} KB{(' · 内嵌图 ' + str(n_img) + ' 张') if n_img else ''}</div>
    </div>
    <input id="q" class="search" placeholder="搜索轮次 / 关键词…" autocomplete="off">
    <nav class="toc">{''.join(toc_html)}<div id="empty" class="toc-empty" style="display:none">没有匹配的轮次</div></nav>
    <div class="side-foot">
      <span id="pnum">1 / {n_turn}</span><span class="bar"><i id="pbar"></i></span>
    </div>
  </aside>
  <main class="doc">
{body}
  </main>
</div>
<div id="lb"><img alt="预览"></div>
<button id="top" title="回到顶部">↑</button>
<script>{JS}</script>
</body>
</html>
"""
    out = a.out or os.path.splitext(md_path)[0] + '.html'
    with open(out, 'w', encoding='utf-8') as f:
        f.write(out_html)
    print(f'写出: {out}')
    print(f'轮次: {n_turn}　内嵌图: {n_img}　体积: {os.path.getsize(out):,} 字节')


if __name__ == '__main__':
    main()
