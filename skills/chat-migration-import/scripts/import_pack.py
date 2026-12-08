#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
import_pack.py —— 迁移包一键导入（接收端）

用法：
    python import_pack.py "E:\\...\\迁移包_2026-12-02_模型选型与API.rar"
    python import_pack.py "C:\\Users\\User\\Desktop\\迁移包_2026-12-04_AI团队" --force
    python import_pack.py <包> --archive-root "D:\\产物档案" --topic 自定义主题

做的事（全自动，无需再打提示词）：
    1. rar/zip 自动解压到临时目录（7-Zip），文件夹直接用
    2. 按 迁移包_YYYY-MM-DD[_主题] 推出日期与主题
    3. 产物分家：报告/图示 → 归档根；附件截图 → 截图/
    4. HTML/SVG 里的外部 CDN 依赖（Chart.js 等）下载到 lib/ 并改为本地引用
    5. 生成 对话全文_绝对路径.md（贴聊天流用，图能直接显示）
    6. 生成 产物对照表.md + 打开我_产物索引.html
    7. 更新归档根的总索引.html（基于 _manifest.json 重建）
    8. 打印摘要：轮数、文件数、正文里缺失的产物引用数

退出码：0 成功；1 参数/源有问题；2 部分步骤失败（摘要里会说明）
"""
import sys, os, re, json, shutil, subprocess, tempfile, time, html

SKILL_NAME = "chat-migration-import"
# 归档根：默认 %USERPROFILE%\WorkBuddy\产物档案，自动适配安装者的用户名
DEFAULT_ARCHIVE = os.path.join(os.path.expanduser("~"), "WorkBuddy", "产物档案")
SEVEN_ZIP = [r"C:\Program Files\7-Zip\7z.exe", r"C:\Program Files (x86)\7-Zip\7z.exe", "7z"]
CDN_MAP = {
    "chart.umd.js": "https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.js",
    "chart.min.js": "https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.js",
}
TEXT_EXT = {".md", ".html", ".htm", ".svg", ".txt", ".json", ".js", ".css"}
PRODUCT_EXT = {".html", ".htm", ".svg"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
META_NAMES = {"迁移说明.md", "实时对话流.md", "记忆.md", "README.md"}


def log(msg): print(msg, flush=True)
def fail(msg, code=1):
    log("❌ " + msg); sys.exit(code)


# ---------- 解压 ----------
def find_7z():
    for c in SEVEN_ZIP:
        if os.path.isabs(c) and os.path.isfile(c):
            return c
        if not os.path.isabs(c):
            w = shutil.which(c)
            if w:
                return w
    return None


def unpack(src, workdir):
    """返回包根目录（含 迁移包_* 的那一层）"""
    if os.path.isdir(src):
        for root, dirs, files in os.walk(src):
            if os.path.basename(root).startswith("迁移包_"):
                return root
        return src

    ext = os.path.splitext(src)[1].lower()
    if ext not in (".rar", ".zip", ".7z"):
        fail(f"不认识的包格式：{ext}")
    z = find_7z()
    if not z:
        fail("找不到 7-Zip，无法解压 rar。装一个 7-Zip 或改用 zip。")
    out = os.path.join(workdir, "unpack")
    os.makedirs(out, exist_ok=True)
    r = subprocess.run([z, "x", src, f"-o{out}", "-y"], capture_output=True)
    if r.returncode != 0:
        fail("解压失败（退出码 %d）：%s" % (r.returncode, r.stderr.decode("utf-8", "replace")[:300]))
    for root, dirs, files in os.walk(out):
        if os.path.basename(root).startswith("迁移包_"):
            return root
    subs = [d for d in os.listdir(out) if os.path.isdir(os.path.join(out, d))]
    return os.path.join(out, subs[0]) if len(subs) == 1 else out


# ---------- 命名 ----------
def parse_name(packdir):
    base = os.path.basename(packdir.rstrip("/\\"))
    m = re.match(r"迁移包[_-](\d{4}-\d{2}-\d{2})(?:[_-](.+))?$", base)
    if not m:
        return time.strftime("%Y-%m-%d"), "未命名"
    date = m.group(1)
    topic = (m.group(2) or "未命名").strip().replace(" ", "")
    return date, topic


# ---------- 落盘 ----------
def ensure_writable(p):
    try: os.chmod(p, 0o644)
    except Exception: pass


def copy_tree_files(src, dst, sub=None, skip=()):
    """把 src 下（可选 sub 子目录）的文件平铺拷到 dst，返回成功列表"""
    src_dir = os.path.join(src, sub) if sub else src
    os.makedirs(dst, exist_ok=True)
    got = []
    if not os.path.isdir(src_dir):
        return got
    for f in sorted(os.listdir(src_dir)):
        p = os.path.join(src_dir, f)
        if not os.path.isfile(p) or f.lower().endswith(".bak") or f in skip:
            continue
        t = os.path.join(dst, f)
        shutil.copy2(p, t); ensure_writable(t)
        got.append(t)
    return got


# ---------- CDN 本地化 ----------
def localize_deps(files, lib_root):
    """扫描 html/svg 里的外部 script/img src，下载到 lib/ 并改成本地相对引用"""
    mapping = {}
    changed = []
    for f in files:
        if os.path.splitext(f)[1].lower() not in (".html", ".htm", ".svg"):
            continue
        try:
            txt = open(f, encoding="utf-8", errors="replace").read()
        except Exception:
            continue
        orig = txt
        for m in re.finditer(r'(?:src|href)="(https?://[^"]+)"', txt):
            url = m.group(1)
            name = os.path.basename(url.split("?")[0])
            if not name:
                continue
            if name not in mapping:
                os.makedirs(lib_root, exist_ok=True)
                dst = os.path.join(lib_root, name)
                if not os.path.isfile(dst):
                    src_url = CDN_MAP.get(name, url)
                    if subprocess.run(["curl", "-sS", "-L", "--max-time", "60",
                                       "-o", dst, src_url]).returncode != 0 or not os.path.isfile(dst):
                        continue
                # 每个文件各自算到 lib 的相对路径（图示可能在 附件/图示/ 下一层）
                mapping[name] = dst
            rel = os.path.relpath(mapping[name], os.path.dirname(f)).replace("\\", "/")
            txt = txt.replace('"%s"' % url, '"' + rel + '"')
        if txt != orig:
            open(f, "w", encoding="utf-8").write(txt)
            changed.append(f)
    return mapping, changed


# ---------- 绝对路径版 ----------
def make_abs(md_path):
    txt = open(md_path, encoding="utf-8", errors="replace").read()
    base = os.path.dirname(md_path)
    n = 0
    def rep(m):
        nonlocal n
        alt, rel = m.group(1), m.group(2)
        if rel.startswith(("http", "file:", "/", "C:", "D:", "E:")) or re.match(r"^[A-Za-z]:", rel):
            return m.group(0)
        p = os.path.normpath(os.path.join(base, rel)).replace("\\", "/")
        if not os.path.exists(p):
            return m.group(0)
        n += 1
        return "![%s](%s)" % (alt, p)
    out = re.sub(r"!\[([^\]]*)\]\(([^)]+)\)", rep, txt)
    dst = md_path.replace(".md", "_绝对路径.md")
    open(dst, "w", encoding="utf-8").write(out)
    return dst, n


# ---------- 贴文分段 ----------
def split_for_paste(md_path, out_dir, max_chars=24000):
    """按轮次边界把全文切成若干段，供逐个原样贴进聊天流（不注入任何字符）"""
    lines = open(md_path, encoding="utf-8", errors="replace").read().split("\n")
    chunks, cur, cur_len, start_turn, last_turn = [], [], 0, 1, 0
    turn = 0
    for ln in lines:
        m = re.match(r"^## 第 (\d+) 轮", ln)
        if m:
            new_turn = int(m.group(1))
            if cur and cur_len >= max_chars:
                chunks.append((cur, start_turn, last_turn, cur_len))
                cur, cur_len, start_turn = [], 0, new_turn
            turn = new_turn
        cur.append(ln)
        cur_len += len(ln.encode("utf-8"))
        if turn:
            last_turn = turn
    if cur:
        chunks.append((cur, start_turn, last_turn, cur_len))

    os.makedirs(out_dir, exist_ok=True)
    made = []
    for i, (ch, t0, t1, n) in enumerate(chunks, 1):
        p = os.path.join(out_dir, "段%02d.md" % i)
        open(p, "w", encoding="utf-8").write("\n".join(ch))
        made.append((p, t0, t1, n))
    return made


def html_title(p):
    try:
        t = open(p, encoding="utf-8", errors="replace").read(4000)
    except Exception:
        return ""
    m = re.search(r"<title>(.*?)</title>", t, re.S | re.I)
    if m and m.group(1).strip():
        return html.unescape(m.group(1).strip())
    m = re.search(r"<h2[^>]*>(.*?)</h2>", t, re.S | re.I)
    if m:
        return re.sub(r"<[^>]+>", "", html.unescape(m.group(1))).strip()[:60]
    return ""


def size_str(n):
    for u in ("B", "KB", "MB"):
        if n < 1024 or u == "MB":
            return ("%.1f %s" % (n, u)).replace(".0 ", " ") if u != "B" else "%d B" % n
        n /= 1024.0
    return str(n)


# ---------- 产物对照表.md ----------
def write_catalog(arc_dir, diagrams, shots, reports, md_name, missing_refs, docs=None):
    docs = docs or []
    lines = ["# 产物对照表", ""]
    lines.append("> 归档时自动生成。原包对话全文里对附件的引用数：**%s**。" % (missing_refs if missing_refs is not None else "未知"))
    if missing_refs == 0:
        lines.append("> **引用数为 0 说明正文从不指向这些图**——所以你翻原文找不到图，不是漏看，是包里没写。")
    lines += ["", "## 图示 / 图表产物", ""]
    if diagrams:
        lines += ["| 文件 | 标题（取自 html 内 title） | 大小 |", "|---|---|---|"]
        for p in diagrams:
            lines.append("| `%s` | %s | %s |" % (os.path.relpath(p, arc_dir).replace("\\", "/"),
                                                html_title(p) or "—", size_str(os.path.getsize(p))))
    else:
        lines.append("（本包没有图表产物）")
    lines += ["", "## 报告 / 文档产物", ""]
    if reports:
        lines += ["| 文件 | 大小 |", "|---|---|"]
        for p in reports:
            lines.append("| `%s` | %s |" % (os.path.relpath(p, arc_dir).replace("\\", "/"), size_str(os.path.getsize(p))))
    else:
        lines.append("（本包没有独立报告文件，内容都在对话全文里）")
    lines += ["", "## 脚本 / 数据 / 其他产物", ""]
    if docs:
        lines += ["| 文件 | 大小 |", "|---|---|"]
        for p in docs:
            lines.append("| `%s` | %s |" % (os.path.relpath(p, arc_dir).replace("\\", "/"), size_str(os.path.getsize(p))))
    else:
        lines.append("（无）")
    lines += ["", "## 截图附件", ""]
    if shots:
        lines += ["| 文件 | 说明 |", "|---|---|"]
        for p in shots:
            lines.append("| `%s` | %s |" % (os.path.relpath(p, arc_dir).replace("\\", "/"),
                                            os.path.splitext(os.path.basename(p))[0].split("_", 1)[-1]))
    else:
        lines.append("（无）")
    if md_name:
        lines += ["", "## 原文", "", "| 文件 | 说明 |", "|---|---|",
                  "| `%s` | 纯文字，图表不在里面 |" % md_name,
                  "| `%s` | 贴聊天流用，图片是本机绝对路径 |" % md_name.replace(".md", "_绝对路径.md")]
    open(os.path.join(arc_dir, "产物对照表.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")


# ---------- 图示内嵌 / 单文件化辅助（2026-12-05 新增，解决"面板内点链接打不开"） ----------
# 背景：WorkBuddy 预览面板把每个文件单独挂在 http://127.0.0.1:<port>/static-html/<hash>/ 下，
# 页面内的相对链接点过去会被判为"文件出错或已被删除"。所以索引页不能只放 <a href>，
# 必须把图 iframe 内嵌；同时给每个 html 生成一份 Chart.js 内联的 _自包含 版本。
CSS_DEFAULTS = {
    "--font-sans": "'Microsoft YaHei','PingFang SC','Hiragino Sans GB',sans-serif",
    "--font-mono": "'Consolas','Courier New',monospace",
    "--color-text-primary": "#1f2328",
    "--color-text-secondary": "#57606a",
    "--color-text-tertiary": "#6e7781",
    "--color-background-primary": "#ffffff",
    "--color-background-secondary": "#f6f8fa",
    "--color-border-primary": "rgba(31,35,40,0.45)",
    "--color-border-secondary": "rgba(31,35,40,0.30)",
    "--color-border-tertiary": "rgba(31,35,40,0.15)",
    "--border-radius-sm": "5px",
    "--border-radius-md": "8px",
    "--border-radius-lg": "12px",
}
_ROOT_RE = re.compile(r":root\s*\{([^}]*)\}", re.S)
_VARUSE_RE = re.compile(r"var\(\s*(--[A-Za-z0-9_-]+)")
_SRCJS_RE = re.compile(r'<script[^>]*src="([^"]*)"[^>]*>\s*</script>', re.I)


def fix_css_vars(text):
    """补齐 html 里被引用却没定义的 CSS 变量（脱变量不彻底的遗留）。返回 (新文本, 补了哪些)"""
    m = _ROOT_RE.search(text)
    used = set(_VARUSE_RE.findall(text))
    if not m:
        # 没有 :root，就在 </style> 前插一段
        missing = sorted(v for v in used if v in CSS_DEFAULTS)
        if not missing:
            return text, []
        block = ":root{" + "".join("%s:%s;" % (k, CSS_DEFAULTS[k]) for k in missing) + "}"
        return text.replace("</style>", block + "</style>", 1), missing
    declared = dict((k.strip(), v.strip()) for k, v in
                    re.findall(r"(--[A-Za-z0-9_-]+)\s*:\s*([^;]+);?", m.group(1)))
    missing = sorted(v for v in used if v not in declared)
    if not missing:
        return text, []
    merged = dict(declared)
    for k in missing:
        merged[k] = CSS_DEFAULTS.get(k, "#1f2328")
    body = "".join("%s:%s;" % (k, v) for k, v in merged.items())
    return text[:m.start(1)] + body + text[m.end(1):], missing


def make_selfcontained(p, arc_dir):
    """为单个 html 生成 *_自包含.html：把本地 chart*.js 内联进去，零外部依赖。
    返回新文件路径；不需要或失败返回 None。"""
    stem0 = os.path.splitext(os.path.basename(p))[0]
    if stem0.endswith("_自包含"):      # 幂等：别生成 _自包含_自包含
        return None
    try:
        text = open(p, encoding="utf-8", errors="replace").read()
    except Exception:
        return None
    changed = False
    for src in _SRCJS_RE.findall(text):
        if "chart" not in src.lower():
            continue
        target = os.path.normpath(os.path.join(os.path.dirname(p), src))
        if not os.path.isfile(target):
            continue
        js = open(target, encoding="utf-8", errors="replace").read()
        if "</script" in js.lower():
            continue
        text = text.replace('<script src="%s"></script>' % src, "<script>" + js + "</script>")
        changed = True
    text, _ = fix_css_vars(text)       # 自包含版也补一遍，防止原文件漏改
    stem, ext = os.path.splitext(os.path.basename(p))
    out = os.path.join(os.path.dirname(p), stem + "_自包含" + ext)
    open(out, "w", encoding="utf-8").write(text)
    return out


def fig_embed(p, arc_dir, height=620):
    """把一个图示文件变成内嵌块 + 文件名脚注。html/svg 用 iframe，位图用 img。"""
    rel = os.path.relpath(p, arc_dir).replace("\\", "/")
    rel = html.escape(rel, quote=True)
    cap = html.escape(os.path.basename(p))
    ext = os.path.splitext(p)[1].lower()
    if ext in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
        return ('<div class="fig"><img src="%s" alt="%s" '
                'style="max-width:100%%;display:block;border:1px solid var(--line);border-radius:12px">'
                '<p class="figcap">%s</p></div>') % (rel, cap, cap)
    return ('<div class="fig"><iframe src="%s" height="%d" title="%s"></iframe>'
            '<p class="figcap">%s</p></div>') % (rel, height, cap, cap)


CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]


def find_chrome():
    for c in CHROME_CANDIDATES:
        if os.path.isfile(c):
            return c
    return None


def svg_to_png(svg_path):
    """把 svg 渲染成 PNG 预览版（面板不支持直接预览 svg，会显示破图）。
    用本机 Chrome/Edge headless 截图，零第三方依赖。返回 png 路径或 None。"""
    chrome = find_chrome()
    if not chrome:
        return None
    try:
        src = open(svg_path, encoding="utf-8", errors="replace").read()
    except Exception:
        return None
    m = re.search(r'viewBox="\s*([\d.]+)[ ,]+([\d.]+)[ ,]+([\d.]+)[ ,]+([\d.]+)', src)
    vw, vh = (float(m.group(3)), float(m.group(4))) if m else (680.0, 330.0)
    W = max(1200, int(vw * 2))
    H = int(round(vh * W / vw))
    wrap = pathlib_html_wrap(src, W)
    tmp_html = svg_path + ".wrap.html"
    out = os.path.splitext(svg_path)[0] + ".png"
    try:
        open(tmp_html, "w", encoding="utf-8").write(wrap)
        cmd = [chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars",
               "--force-device-scale-factor=2",
               "--screenshot=" + os.path.abspath(out),
               "--window-size=%d,%d" % (W, H),
               "file:///" + os.path.abspath(tmp_html).replace("\\", "/")]
        subprocess.run(cmd, timeout=60, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return out if os.path.isfile(out) and os.path.getsize(out) > 1000 else None
    except Exception:
        return None
    finally:
        if os.path.isfile(tmp_html):
            try:
                os.remove(tmp_html)
            except Exception:
                pass


def pathlib_html_wrap(svg_src, width):
    return ('<!DOCTYPE html><html><head><meta charset="utf-8"><style>'
            'html,body{margin:0;padding:0;background:#fff}'
            '#b{width:%dpx;line-height:0;background:#fff}#b svg{display:block;width:%dpx;height:auto}'
            '</style></head><body><div id="b">%s</div></body></html>') % (width, width, svg_src)


def svg_overflow_check(svg_path):
    """粗查 SVG 里是否有文字横坐标 + 估算宽度超过 viewBox 右边界（会静默被裁掉一截）。
    中文按 1em/字、ASCII 按 0.55em/字估算，只报“明显超出”的。返回警告列表。"""
    try:
        src = open(svg_path, encoding="utf-8", errors="replace").read()
    except Exception:
        return []
    m = re.search(r'viewBox="\s*[\d.]+[ ,]+[\d.]+[ ,]+([\d.]+)[ ,]+([\d.]+)', src)
    if not m:
        return []
    vw = float(m.group(1))
    warns = []
    for tm in re.finditer(r'<text([^>]*)>(.*?)</text>', src, re.S):
        attrs, body = tm.group(1), re.sub(r"<[^>]+>", "", tm.group(2)).strip()
        if not body:
            continue
        xm = re.search(r'\bx="([\d.]+)"', attrs)
        if not xm:
            continue
        x = float(xm.group(1))
        fm = re.search(r'font-size="([\d.]+)"', attrs)
        fs = float(fm.group(1)) if fm else 12.0
        est = sum(fs if ord(ch) > 127 else fs * 0.55 for ch in body)
        anchor = re.search(r'text-anchor="(\w+)"', attrs)
        left = x - est if (anchor and anchor.group(1) == "end") else (x - est / 2 if (anchor and anchor.group(1) == "middle") else x)
        if left + est > vw + 2:
            warns.append("%s（估宽 %.0f，右缘 %.0f > 画布 %.0f）" % (body[:16], est, left + est, vw))
    return warns


# ---------- 主题索引 HTML ----------
def write_index(arc_dir, date, topic, diagrams, shots, reports, md_name, rounds, missing_refs, source, docs=None):
    docs = docs or []
    def card(p, kind):
        rel = os.path.relpath(p, arc_dir).replace("\\", "/")
        title = html_title(p) if kind == "html" else os.path.basename(p)
        desc = os.path.splitext(os.path.basename(p))[0]
        sz = size_str(os.path.getsize(p))
        badge = {"html": "HTML", "svg": "SVG", "md": "MD", "png": "IMG"}.get(kind, "FILE")
        cls = ' class="ico ' + ("html" if kind in ("html", "svg") else kind) + '"'
        return ('<a class="item" href="%s"><div%s>%s</div><div><p class="t">%s</p>'
                '<p class="d">%s</p></div><div class="meta">%s</div></a>') % (
            rel, cls, badge, html.escape(title), html.escape(desc), sz)

    diagram_cards = "\n".join(card(p, os.path.splitext(p)[1].lstrip(".")) for p in diagrams)
    # 内嵌区：直接看图，不依赖点击跳转（面板内点链接会失败）
    embeds = "\n".join(fig_embed(p, arc_dir) for p in diagrams
                       if os.path.splitext(p)[1].lower() in (".html", ".htm", ".svg", ".png", ".jpg", ".jpeg")
                       and "_自包含" not in os.path.basename(p)
                       and not p.lower().endswith(".bak"))
    report_cards = "\n".join(card(p, os.path.splitext(p)[1].lstrip(".")) for p in reports)
    doc_cards = "\n".join(card(p, os.path.splitext(p)[1].lstrip(".")) for p in docs)
    doc_block = ""
    if docs:
        doc_block = ('<h2>脚本 / 数据 / 其他产物</h2>'
                     '<p class="sub2">%d 份，可复现证据留档。</p>'
                     '<div class="grid">%s</div>') % (len(docs), doc_cards)
    shot_cards = "\n".join(card(p, "png") for p in shots)
    md_card = ""
    if md_name:
        md_card = ('<a class="item" href="%s"><div class="ico">MD</div><div>'
                   '<p class="t">对话全文</p><p class="d">纯文字留档</p></div>'
                   '<div class="meta">%s</div></a>') % (md_name, size_str(os.path.getsize(os.path.join(arc_dir, md_name))))

    html_doc = INDEX_TMPL.format(
        date=date, topic=html.escape(topic), rounds=rounds or "—",
        ndia=len(diagrams), nshot=len(shots), nrep=len(reports),
        missing=("正文里对附件的引用数为 %d" % missing_refs) if missing_refs is not None else "未能检查引用",
        arc=html.escape(arc_dir), src=html.escape(source),
        diagram_embeds=embeds or "",
        has_embeds="" if embeds else ' style="display:none"',
        diagram_cards=diagram_cards or "<p class='d'>无</p>",
        report_cards=report_cards or "<p class='d'>无（本包只有对话全文）</p>",
        doc_block=doc_block,
        shot_cards=shot_cards or "<p class='d'>无</p>",
        md_card=md_card or "<p class='d'>无</p>")
    open(os.path.join(arc_dir, "打开我_产物索引.html"), "w", encoding="utf-8").write(html_doc)


INDEX_TMPL = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>产物档案 · {date} {topic}</title><style>
:root{{--bg:#f6f7f9;--card:#fff;--line:#e4e7ec;--ink:#1a1d21;--muted:#6b7280;--accent:#2563eb;--accent-soft:#eff4ff;--warn:#b45309;--ok:#0f766e}}
@media (prefers-color-scheme:dark){{:root{{--bg:#14161a;--card:#1c1f24;--line:#2c3037;--ink:#e8eaed;--muted:#9aa1ab;--accent:#7aa2ff;--accent-soft:#1d2533;--warn:#e0a34a;--ok:#5ecdc0}}}}
*{{box-sizing:border-box}}body{{margin:0;padding:40px 28px 72px;background:var(--bg);color:var(--ink);
font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;line-height:1.65}}
.wrap{{max-width:960px;margin:0 auto}}.eyebrow{{font-size:12px;letter-spacing:.14em;color:var(--muted);text-transform:uppercase}}
h1{{font-size:26px;margin:6px 0 4px}}.sub{{color:var(--muted);font-size:14px;margin:0 0 6px}}
.path{{display:inline-block;margin-top:10px;padding:6px 10px;border-radius:8px;background:var(--accent-soft);color:var(--accent);
font-size:12.5px;font-family:ui-monospace,Consolas,monospace;word-break:break-all}}
.note{{margin:22px 0 30px;padding:14px 16px;border-left:3px solid var(--warn);background:var(--card);border-radius:0 10px 10px 0;font-size:13.5px;color:var(--muted)}}
.note b{{color:var(--ink)}}h2{{font-size:15px;margin:34px 0 12px;color:var(--muted);font-weight:600;letter-spacing:.04em}}
.grid{{display:grid;gap:12px}}
a.item{{display:grid;grid-template-columns:56px 1fr auto;align-items:center;gap:14px;padding:14px 16px;background:var(--card);
border:1px solid var(--line);border-radius:12px;text-decoration:none;color:inherit}}
a.item:hover{{border-color:var(--accent)}}
.ico{{width:56px;height:44px;border-radius:10px;display:grid;place-items:center;font-size:11px;font-weight:700;color:var(--accent);
background:var(--accent-soft);border:1px solid var(--line)}}
.ico.html{{color:var(--ok);background:color-mix(in srgb,var(--ok) 10%,transparent)}}
.t{{font-size:15px;font-weight:600;margin:0 0 3px}}.d{{font-size:12.5px;color:var(--muted);margin:0}}
.meta{{font-size:12px;color:var(--muted);font-family:ui-monospace,Consolas,monospace;white-space:nowrap}}
footer{{margin-top:44px;padding-top:18px;border-top:1px solid var(--line);font-size:12.5px;color:var(--muted)}}
.embeds{{margin:0 0 18px}}
.fig{{margin:0 0 18px}}
.fig iframe{{width:100%;border:1px solid var(--line);border-radius:12px;background:#fff;display:block}}
.figcap{{font-size:11.5px;color:var(--muted);margin:6px 0 0;font-family:ui-monospace,Consolas,monospace;word-break:break-all}}
.sub2{{font-size:12.5px;color:var(--muted);margin:0 0 10px}}
</style></head><body><div class="wrap">
<div class="eyebrow">产物档案 · 永久保留区</div>
<h1>{date} {topic}</h1>
<p class="sub">{rounds} 轮 · {ndia} 个图示 · {nrep} 份报告 · {nshot} 张截图</p>
<div class="path">{arc}</div>
<div class="note"><b>这个目录不在桌面、不在迁移包里，删包不影响它。</b><br>
来源：{src}　｜　{missing}。<br>
<b>图已内嵌在下面，滚下去就能看，不用点任何链接</b>——WorkBuddy 预览面板不允许页内跳转，点条目会报“文件出错或已被删除”，那是面板的限制，不是文件坏了。<br>
每个图示另有一份 <code>*_自包含.html</code>（Chart.js 已内联），零外部依赖，单独打开或换机器都不会白屏。</div>
<h2>图示 / 图表（内嵌显示）</h2>
<div class="embeds"{has_embeds}>{diagram_embeds}</div>
<h2>图示 / 图表（文件列表）</h2>
<p class="sub2">面板内点这些条目可能打不开；需要原文件时走资源管理器或浏览器。</p>
<div class="grid">{diagram_cards}</div>
<h2>报告 / 文档</h2><div class="grid">{report_cards}</div>{doc_block}
<h2>对话原文</h2><div class="grid">{md_card}</div>
<h2>截图附件</h2><div class="grid">{shot_cards}</div>
<footer>归档根：<code style="background:var(--accent-soft);color:var(--accent);padding:1px 5px;border-radius:5px">{arc}</code><br>
索引由 import_pack.py 自动生成，重跑会覆盖本页。</footer>
</div></body></html>
"""


# ---------- 总索引 ----------
def update_master(archive_root, entry):
    mf = os.path.join(archive_root, "_manifest.json")
    data = {"topics": []}
    if os.path.isfile(mf):
        try:
            data = json.load(open(mf, encoding="utf-8"))
        except Exception:
            data = {"topics": []}
    topics = [t for t in data.get("topics", []) if t.get("dir") != entry["dir"]]
    topics.append(entry)
    topics.sort(key=lambda t: (t.get("date", ""), t.get("dir", "")), reverse=True)
    data["topics"] = topics
    json.dump(data, open(mf, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

    cards = []
    for t in topics:
        tags = "".join('<span class="tag">%s</span>' % html.escape(x) for x in t.get("tags", [])[:3])
        tags += "".join('<span class="tag soft">%s</span>' % html.escape(x) for x in t.get("tags", [])[3:6])
        cards.append(
            '<a class="card" href="%s/打开我_产物索引.html"><div class="head">'
            '<p class="t">%s · %s</p><span class="date">%s</span></div>'
            '<p class="d">%s</p><div class="tags">%s</div></a>' % (
                t["dir"], t.get("date", ""), html.escape(t.get("topic", "")),
                html.escape(t.get("meta", "")), html.escape(t.get("desc", "")), tags))
    doc = MASTER_TMPL.format(count=len(topics), cards="\n".join(cards), root=html.escape(archive_root))
    open(os.path.join(archive_root, "总索引.html"), "w", encoding="utf-8").write(doc)


MASTER_TMPL = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>产物档案 · 总索引</title><style>
:root{{--bg:#f6f7f9;--card:#fff;--line:#e4e7ec;--ink:#1a1d21;--muted:#6b7280;--accent:#2563eb;--accent-soft:#eff4ff;--ok:#0f766e}}
@media (prefers-color-scheme:dark){{:root{{--bg:#14161a;--card:#1c1f24;--line:#2c3037;--ink:#e8eaed;--muted:#9aa1ab;--accent:#7aa2ff;--accent-soft:#1d2533;--ok:#5ecdc0}}}}
*{{box-sizing:border-box}}body{{margin:0;padding:44px 28px 80px;background:var(--bg);color:var(--ink);
font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;line-height:1.65}}
.wrap{{max-width:920px;margin:0 auto}}h1{{font-size:27px;margin:0 0 6px}}
.sub{{color:var(--muted);font-size:14px;margin:0 0 26px}}
.rule{{padding:13px 16px;background:var(--card);border:1px solid var(--line);border-left:3px solid var(--accent);
border-radius:0 10px 10px 0;font-size:13.5px;color:var(--muted);margin-bottom:30px}}.rule b{{color:var(--ink)}}
.grid{{display:grid;gap:14px}}a.card{{display:block;padding:18px 20px;background:var(--card);border:1px solid var(--line);
border-radius:14px;text-decoration:none;color:inherit}}a.card:hover{{border-color:var(--accent)}}
.head{{display:flex;align-items:baseline;justify-content:space-between;gap:12px}}
.t{{font-size:17px;font-weight:650;margin:0}}.date{{font-size:12.5px;color:var(--muted);font-family:ui-monospace,Consolas,monospace;white-space:nowrap}}
.d{{font-size:13px;color:var(--muted);margin:6px 0 0}}
.tags{{display:flex;gap:6px;flex-wrap:wrap;margin-top:10px}}
.tag{{font-size:11.5px;padding:2px 8px;border-radius:999px;background:var(--accent-soft);color:var(--accent)}}
.tag.soft{{background:color-mix(in srgb,var(--ok) 12%,transparent);color:var(--ok)}}
footer{{margin-top:46px;padding-top:18px;border-top:1px solid var(--line);font-size:12.5px;color:var(--muted)}}
code{{font-family:ui-monospace,Consolas,monospace;font-size:12px;background:var(--accent-soft);padding:1px 5px;border-radius:5px;color:var(--accent)}}
</style></head><body><div class="wrap"><h1>产物档案 · 总索引</h1>
<p class="sub">所有迁移会话的产出物，按主题归档 · 目前 {count} 个主题</p>
<div class="rule"><b>规矩：桌面上的 <code>迁移包_*</code> 只是快递箱，东西都在这儿。</b><br>
每导入一个包，就多一个主题文件夹，本页自动加一行。删包、清桌面、换电脑，都不影响这里。<br>
<b>面板内点卡片可能报“文件出错或已被删除”</b>——预览面板不允许页内跳转，文件是好的。每个主题的
<code>打开我_产物索引.html</code> 已把图内嵌在页内，用它看图；或用资源管理器/浏览器打开本页。</div>
<div class="grid">{cards}</div>
<footer>归档根目录：<code>{root}</code>　｜　本页由 import_pack.py 自动重建，不要手改。</footer>
</div></body></html>
"""


# ---------- 主流程 ----------
def main():
    args = [a for a in sys.argv[1:]]
    if not args or args[0] in ("-h", "--help"):
        print(__doc__); return 0
    src = args[0]
    force = "--force" in args
    archive_root = DEFAULT_ARCHIVE
    if "--archive-root" in args:
        archive_root = args[args.index("--archive-root") + 1]
    custom_topic = None
    if "--topic" in args:
        custom_topic = args[args.index("--topic") + 1]

    if not os.path.exists(src):
        fail("源不存在：" + src)
    os.makedirs(archive_root, exist_ok=True)

    tmp = tempfile.mkdtemp(prefix="importpack_")
    try:
        pack = unpack(src, tmp)
        log("📦 包根：" + pack)
        date, topic = parse_name(pack)
        if custom_topic:
            topic = custom_topic
        arc_dir = os.path.join(archive_root, "%s_%s" % (date, topic))
        if os.path.isdir(arc_dir) and not force:
            log("⚠️ 归档目录已存在，补全缺的文件（要整份覆盖加 --force）：" + arc_dir)
        os.makedirs(arc_dir, exist_ok=True)

        # 1) 全文与说明
        md_name = None
        for f in os.listdir(pack):
            p = os.path.join(pack, f)
            if not os.path.isfile(p):
                continue
            if f.startswith("对话全文_") and f.endswith(".md") and "绝对路径" not in f:
                md_name = f
            low = f.lower()
            if f in META_NAMES or low.endswith((".md", ".html", ".htm")):
                if f.lower().endswith(".bak"):
                    continue
                shutil.copy2(p, os.path.join(arc_dir, f))
                ensure_writable(os.path.join(arc_dir, f))
        log("📄 全文：" + (md_name or "（未找到）"))

        # 2) 分类拷产物 —— 附件/ 原结构整棵保留，这样全文里的相对链接不会断
        diagrams, shots, reports, docs = [], [], [], []
        att = os.path.join(pack, "附件")
        if os.path.isdir(att):
            for root, dirs, files in os.walk(att):
                rel = os.path.relpath(root, pack)
                dst_dir = os.path.join(arc_dir, rel)
                os.makedirs(dst_dir, exist_ok=True)
                for f in files:
                    if f.lower().endswith(".bak"):
                        continue
                    p = os.path.join(root, f)
                    d = os.path.join(dst_dir, f)
                    shutil.copy2(p, d); ensure_writable(d)
                    top = rel.replace("\\", "/").split("/")[1] if "/" in rel.replace("\\", "/") else ""
                    if top == "截图":
                        shots.append(d)
                    elif top == "图示":
                        diagrams.append(d)
                    else:
                        docs.append(d)
        # 2b) 包内 产物/ 子目录（新版打包器把报告/脚本塞在子目录里，不扫就全丢）
        prod_root = os.path.join(pack, "产物")
        if os.path.isdir(prod_root):
            for root, dirs, files in os.walk(prod_root):
                rel = os.path.relpath(root, pack)
                dst_dir = os.path.join(arc_dir, rel)
                os.makedirs(dst_dir, exist_ok=True)
                for f in files:
                    if f.lower().endswith(".bak"):
                        continue
                    p = os.path.join(root, f)
                    d = os.path.join(dst_dir, f)
                    shutil.copy2(p, d); ensure_writable(d)
                    ext = os.path.splitext(f)[1].lower()
                    if ext in (".svg",):
                        diagrams.append(d)
                    elif ext in PRODUCT_EXT:
                        reports.append(d)
                    elif ext in IMAGE_EXT:
                        shots.append(d)
                    else:
                        docs.append(d)

        # 2c) memory/ —— 给目标机助手吸收的指令与日志，不进产物区但必须留档
        mem_root = os.path.join(pack, "memory")
        if os.path.isdir(mem_root):
            dst_mem = os.path.join(arc_dir, "memory")
            os.makedirs(dst_mem, exist_ok=True)
            for root2, _d, files in os.walk(mem_root):
                for f in files:
                    if f.lower().endswith(".bak"):
                        continue
                    p = os.path.join(root2, f)
                    d = os.path.join(dst_mem, os.path.basename(f))
                    shutil.copy2(p, d); ensure_writable(d)

        # 包根散落的产物（报告 / 图示）
        for f in sorted(os.listdir(pack)):
            p = os.path.join(pack, f)
            if not os.path.isfile(p) or f.lower().endswith(".bak"):
                continue
            ext = os.path.splitext(f)[1].lower()
            if f in META_NAMES or f.startswith("对话全文_") or f.startswith("打开我_产物索引"):
                continue
            if ext in PRODUCT_EXT:
                dst = os.path.join(arc_dir, f)
                if not os.path.exists(dst):
                    shutil.copy2(p, dst); ensure_writable(dst)
                (diagrams if ext in (".svg",) or "图示" in f else reports).append(dst)
            elif ext in IMAGE_EXT:
                dst = os.path.join(arc_dir, f)
                if not os.path.exists(dst):
                    shutil.copy2(p, dst); ensure_writable(dst)
                shots.append(dst)

        # 3) CDN 本地化
        all_html = [p for p in diagrams + reports if os.path.splitext(p)[1].lower() in (".html", ".htm", ".svg")]
        mapping, changed = localize_deps(all_html, os.path.join(arc_dir, "lib"))
        if mapping:
            log("🔗 外部依赖本地化：%s（改动 %d 个文件）" % (", ".join(mapping), len(changed)))
        else:
            log("🔗 无外部依赖需要本地化")

        # 3b) 图示加工：补 CSS 变量 + 生成 Chart.js 内联的 *_自包含.html
        selfc, fixed_vars = [], 0
        for p in list(diagrams):
            if os.path.splitext(p)[1].lower() not in (".html", ".htm"):
                continue
            try:
                txt = open(p, encoding="utf-8", errors="replace").read()
            except Exception:
                continue
            new_txt, miss = fix_css_vars(txt)
            if miss:
                open(p, "w", encoding="utf-8").write(new_txt)
                fixed_vars += 1
            sc = make_selfcontained(p, arc_dir)
            if sc:
                selfc.append(sc)
        if fixed_vars:
            log("🎨 补齐 CSS 变量：%d 个图示（原来字体/文字色是失效的）" % fixed_vars)
        if selfc:
            diagrams.extend(selfc)
            log("📦 单文件化：%d 份 *_自包含.html（Chart.js 内联，零外部依赖）" % len(selfc))

        # 3c) SVG 另存 PNG 预览版（预览面板不认 svg，会显示破图占位）
        pngs = []
        for p in list(diagrams):
            if p.lower().endswith(".svg") and not p.lower().endswith(".bak"):
                for w in svg_overflow_check(p):
                    log("⚠️ SVG 文字可能被裁：%s" % w)
                png = svg_to_png(p)
                if png:
                    pngs.append(png)
        if pngs:
            diagrams.extend(pngs)
            log("🖼 SVG 转 PNG：%d 张（面板不认 svg 直接预览）" % len(pngs))

        # 4) 绝对路径版 + 贴文分段
        abs_md, n_abs = (None, 0)
        segs = []
        if md_name:
            abs_md, n_abs = make_abs(os.path.join(arc_dir, md_name))
            log("🖼️ 绝对路径版：%s（改写 %d 张图）" % (os.path.basename(abs_md), n_abs))
            segs = split_for_paste(abs_md, os.path.join(arc_dir, "贴文"))
            log("✂️ 贴文分段：%d 段（按轮次切开，每段约 24KB）" % len(segs))
            for p, t0, t1, n in segs:
                log("    %s  第 %d–%d 轮  %.1f KB" % (os.path.basename(p), t0, t1, n / 1024.0))

        # 5) 检查正文引用
        missing_refs = None
        if md_name:
            txt = open(os.path.join(arc_dir, md_name), encoding="utf-8", errors="replace").read()
            missing_refs = len(re.findall(r"附件[/\\]", txt))
            if missing_refs == 0:
                log("⚠️ 正文对 附件/ 的引用数为 0 —— 图与文字脱节，靠 产物对照表.md 补")

        rounds = 0
        if md_name:
            rounds = len(re.findall(r"^## 第 \d+ 轮", open(os.path.join(arc_dir, md_name),
                                                          encoding="utf-8", errors="replace").read(), re.M))

        # 6) 对照表 + 主题索引
        write_catalog(arc_dir, diagrams, shots, reports, md_name, missing_refs, docs)
        write_index(arc_dir, date, topic, diagrams, shots, reports, md_name, rounds,
                    missing_refs, os.path.basename(src), docs)

        # 7) 总索引
        tags = []
        if diagrams: tags.append("%d 个图示" % len(diagrams))
        if reports: tags.append("%d 份报告" % len(reports))
        if shots: tags.append("%d 张截图" % len(shots))
        if mapping: tags.append("已改离线渲染")
        update_master(archive_root, {
            "date": date, "topic": topic, "dir": os.path.basename(arc_dir),
            "meta": ("%d 轮" % rounds) if rounds else "—",
            "desc": "自动归档自 %s" % os.path.basename(src),
            "tags": tags, "source": os.path.basename(src),
            "imported": time.strftime("%Y-%m-%d %H:%M"),
        })

        log("")
        log("=" * 52)
        log("✅ 归档完成：%s" % arc_dir)
        log("   轮数 %d ｜ 图示 %d ｜ 报告 %d ｜ 截图 %d" % (rounds, len(diagrams), len(reports), len(shots)))
        log("   索引：%s" % os.path.join(arc_dir, "打开我_产物索引.html"))
        log("   总索引：%s" % os.path.join(archive_root, "总索引.html"))
        if diagrams:
            log("   🖼 索引页已内嵌图示，打开即看，不用点链接")
        if abs_md:
            log("   贴聊天流用：%s" % abs_md)
        if segs:
            log("   ▶ 直接把 贴文/段01…%02d.md 逐段原样贴出即可，不必再问用户" % len(segs))
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
