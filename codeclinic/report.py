"""体检报告的排版与输出。终端里印一份，也可以另存为 HTML。"""

from __future__ import annotations

import datetime as _dt
import html
import unicodedata
import zlib

from .metrics import Report

WIDTH = 64


# ---------------------------------------------------------------- 终端底色

class Palette:
    def __init__(self, enabled: bool):
        self.on = enabled

    def _c(self, code: str, s: str) -> str:
        return f"\033[{code}m{s}\033[0m" if self.on else s

    def red(self, s):     return self._c("31", s)
    def green(self, s):   return self._c("32", s)
    def yellow(self, s):  return self._c("33", s)
    def blue(self, s):    return self._c("34", s)
    def cyan(self, s):    return self._c("36", s)
    def bold(self, s):    return self._c("1", s)
    def dim(self, s):     return self._c("2", s)


# ---------------------------------------------------------------- 宽度计算

def disp_len(s: str) -> int:
    n = 0
    for ch in s:
        if unicodedata.combining(ch):
            continue
        n += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return n


def pad(s: str, width: int, align: str = "left") -> str:
    gap = max(0, width - disp_len(s))
    if align == "right":
        return " " * gap + s
    if align == "center":
        left = gap // 2
        return " " * left + s + " " * (gap - left)
    return s + " " * gap


def rule(ch: str = "─", width: int = WIDTH) -> str:
    return ch * width


# ---------------------------------------------------------------- 医嘱

GENERAL_ADVICE = [
    "忌熬夜：单文件超过 800 行者，请立即卧床，不要再看那个文件一眼。",
    "忌辛辣：少写 lambda 套 lambda，胃受不了，三个月后的你也受不了。",
    "宜清淡：函数控制在 30 行以内，一口一口吃，别把整头牛塞进一个函数。",
    "忌大补：不要在同一个 PR 里既重构又加功能，这是同时吃中药和西药。",
    "宜早睡：今天写得越急，明天读得越久，这是一个能量守恒定律。",
    "忌讳疾忌医：看到 TODO 不要绕过去，绕过去它会长成 FIXME。",
    "宜有氧：每写完一个函数，站起来走两步，顺便想一下它的名字起得对不对。",
    "忌久坐：分支嵌套超过三层的时候，请站起来，你会发现世界是平的。",
]

TARGETED = {
    "bp": "降压：把那个函数按「做一件事」切开，切不动就说明它做了三件事。",
    "glucose": "控糖：每引入一个依赖，先问一句「这三十行我自己写会死吗」。",
    "bone": "补钙：先给最容易出错的那个函数写一个测试，不用等覆盖率变好看。",
    "liver": "护肝：所有 I/O 与解析都包一层，异常不是敌人，未捕获的异常才是。",
    "temp": "退烧：TODO 要么今天做，要么今天删，写在代码里的待办会发霉。",
    "vision": "验光：把嵌套里的东西提前 return 出来，扁平化是最便宜的重构。",
    "pulse": "降心率：函数开头先把参数校验做完，正文就不会那么喘。",
    "weight": "减重：按职责拆文件，一个文件一件事，这是唯一的减肥方法。",
    "wbc": "升白：给不显然的地方写一行注释解释「为什么」，而不是「是什么」。",
}


def build_advice(report: Report, limit: int = 4) -> list[str]:
    bad = [m for m in report.metrics if m.level != 0]
    bad.sort(key=lambda m: m.score)
    out = [TARGETED[m.key] for m in bad if m.key in TARGETED]
    if len(out) < limit:
        pool = [a for a in GENERAL_ADVICE if a not in out]
        out.extend(pool[: limit - len(out)])
    return out[:limit]


# ---------------------------------------------------------------- 终端报告

def bp_grade(v: float) -> str:
    return ("三" if v >= 22 else "二" if v >= 14 else "一") + "级高血压"


# 偏高怎么说
ABOVE = {
    "bp": bp_grade,
    "glucose": lambda v: "高血糖",
    "bone": lambda v: "骨密度异常",
    "liver": lambda v: "肝功能亢进",
    "temp": lambda v: "持续低烧",
    "vision": lambda v: "轻度近视",
    "pulse": lambda v: "心动过速",
    "weight": lambda v: "重度肥胖" if v >= 1200 else "超重",
    "wbc": lambda v: "白细胞增多",
}

# 偏低怎么说
BELOW = {
    "bp": lambda v: "血压偏低",
    "glucose": lambda v: "低血糖",
    "bone": lambda v: "严重骨质疏松" if v < 30 else "骨量减少",
    "liver": lambda v: "肝功能衰竭" if v < 30 else "肝功能异常",
    "temp": lambda v: "体温偏低",
    "vision": lambda v: "远视",
    "pulse": lambda v: "心动过缓",
    "weight": lambda v: "体重不足",
    "wbc": lambda v: "免疫缺陷" if v < 5 else "免疫力偏低",
}


def _judge_text(m) -> tuple[str, str]:
    """返回 (箭头, 定性词)。表格和诊断用的是同一套说法，免得病人对不上号。"""
    if m.level == 0:
        return "—", "正常"
    table = ABOVE if m.level > 0 else BELOW
    fn = table.get(m.key)
    word = fn(m.value) if fn else ("偏高" if m.level > 0 else "偏低")
    if m.key == "vision" and m.level >= 2:
        word = "重度近视"
    return m.arrow, word


def _colorise(m, p: Palette, text: str) -> str:
    if m.level == 0:
        return p.dim(text)
    if m.level > 0:
        return p.red(text) if m.level == 2 else p.yellow(text)
    return p.blue(text) if m.level == 2 else p.cyan(text)


def _bar(score: float, p: Palette, cells: int = 20) -> str:
    filled = round(score / 100 * cells)
    body = "█" * filled + "░" * (cells - filled)
    if score >= 75:
        return p.green(body)
    if score >= 50:
        return p.yellow(body)
    return p.red(body)


def render_terminal(report: Report, color: bool = True) -> str:
    p = Palette(color)
    now = _dt.datetime.now()
    no = now.strftime("%Y%m%d") + f"-{zlib.crc32(report.name.encode()) % 1000:03d}"

    L = []
    add = L.append

    def blank():
        add("")

    # ── 抬头
    add("┌" + "─" * (WIDTH - 2) + "┐")
    for line, style in [
        ("职 业 病 防 治 院", p.bold),
        ("·  代  码  分  科  ·", lambda s: s),
        (f"CODE CLINIC   No.{no}", p.dim),
    ]:
        add("│" + pad(style(line), WIDTH - 2, "center") + "│")
    add("└" + "─" * (WIDTH - 2) + "┘")
    blank()

    # ── 建档信息
    age = f"{report.age_days} 天" if report.age_days is not None else "不详"
    rows = [
        ("姓　　名", report.name, "科　　室", "Python 内科"),
        ("年　　龄", age, "主　　诉", "改不动了"),
        ("建档文件", f"{report.files} 份", "累计行数", f"{report.lines} 行"),
    ]
    for a1, v1, a2, v2 in rows:
        add(f" {p.dim(a1)}  {pad(v1, 20)}  {p.dim(a2)}  {v2}")
    blank()

    # ── 指标表
    add(" " + p.dim(rule("─")))
    add(" " + p.bold(pad("项　目", 14) + pad("测　值", 14) +
                    pad("参考范围", 18) + "判　定"))
    add(" " + p.dim(rule("─")))
    for m in report.metrics:
        arrow, word = _judge_text(m)
        judge = _colorise(m, p, f"{arrow} {word}")
        add(" " + pad(p.bold(m.label), 14)
            + pad(m.display, 14)
            + p.dim(pad(m.ref, 18))
            + judge)
    add(" " + p.dim(rule("─")))
    blank()

    # ── 总评
    score = report.score
    add(" " + p.bold(pad("综合评分", 12))
        + p.bold(f"{score:5.1f}") + p.dim("/100  ")
        + _bar(score, p) + "  " + p.bold(report.verdict))
    blank()

    # ── 诊断
    add(" " + p.bold("【 诊 断 】"))
    for f in report.findings:
        mark = {3: p.red("●"), 2: p.yellow("●"), 1: p.cyan("●")}[f.severity]
        head = f" {mark} {p.bold(f.title)}"
        if f.where:
            head += "  " + p.dim(f.where)
        add(head)
        for line in wrap_cjk(f.detail, WIDTH - 6):
            add("     " + line)
    blank()

    # ── 医嘱
    add(" " + p.bold("【 医 嘱 】"))
    for a in build_advice(report):
        lines = wrap_cjk(a, WIDTH - 8)
        add(" " + p.dim("·") + " " + lines[0])
        for line in lines[1:]:
            add("   " + line)
    blank()

    # ── 复查
    add(" " + p.bold("【 复 查 】"))
    for line in wrap_cjk(
        "建议三个月后复诊。若出现以下任一症状，请立即挂急诊：改一行崩三处、"
        "上线即回滚、以及「我本地是好的」。", WIDTH - 4):
        add("   " + line)
    blank()
    add(" " + pad(p.dim("主治医师  Dr. AST"), WIDTH - 4, "right"))
    add(" " + pad(p.dim(now.strftime("%Y-%m-%d %H:%M")), WIDTH - 4, "right"))
    return "\n".join(L)


def wrap_cjk(text: str, width: int) -> list[str]:
    """按显示宽度折行，中文不破词。"""
    out, line, cur = [], "", 0
    for ch in text:
        w = 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
        if cur + w > width and line:
            out.append(line)
            line, cur = "", 0
            if ch == " ":
                continue
        line += ch
        cur += w
    if line:
        out.append(line)
    return out or [""]


# ---------------------------------------------------------------- HTML 报告

HTML_SHELL = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title>
<style>
  body{{margin:0;padding:32px 16px;background:#e9e6df;
       font-family:"Songti SC","Noto Serif CJK SC","SimSun",serif;color:#1c1a17}}
  .paper{{max-width:720px;margin:0 auto;background:#fffdf8;padding:44px 40px 132px;
         box-shadow:0 2px 24px rgba(0,0,0,.12);position:relative}}
  .paper::before{{content:"";position:absolute;inset:12px;border:1px solid #d8cfbc;pointer-events:none}}
  h1{{text-align:center;font-size:26px;letter-spacing:.5em;text-indent:.5em;margin:0 0 6px;font-weight:600}}
  .sub{{text-align:center;font-size:11px;letter-spacing:.35em;color:#8a8377;text-indent:.35em;margin-bottom:6px}}
  .no{{text-align:center;font-size:11px;color:#8a8377;margin-bottom:26px}}
  .meta{{display:grid;grid-template-columns:1fr 1fr;gap:6px 24px;font-size:13px;margin-bottom:22px}}
  .meta div{{border-bottom:1px dotted #d8cfbc;padding:3px 0}}
  .meta b{{font-weight:400;color:#8a8377;margin-right:10px}}
  table{{width:100%;border-collapse:collapse;font-size:13.5px}}
  th,td{{padding:7px 4px;border-bottom:1px solid #e6dfd0;text-align:left}}
  th{{font-weight:400;color:#8a8377;font-size:12px;letter-spacing:.1em;border-bottom:1px solid #c8bfa9}}
  td:nth-child(2),td:nth-child(3){{color:#4a453d}}
  .up{{color:#b03a2e;font-weight:600}}
  .down{{color:#2e6fa8;font-weight:600}}
  .ok{{color:#9a9384}}
  .score{{display:flex;align-items:center;gap:14px;margin:26px 0 6px;font-size:14px}}
  .score .num{{font-size:30px;font-weight:600;letter-spacing:-.02em}}
  .bar{{flex:1;height:9px;background:#e6dfd0;border-radius:5px;overflow:hidden}}
  .bar i{{display:block;height:100%}}
  .verdict{{margin:6px 0 26px;font-size:14px;color:#a8392c;letter-spacing:.1em}}
  h2{{font-size:14px;letter-spacing:.2em;margin:26px 0 12px;font-weight:600}}
  .item{{margin-bottom:14px;font-size:13.5px;line-height:1.9}}
  .item b{{font-weight:600}}
  .item .where{{color:#8a8377;font-size:12px;margin-left:8px;font-family:ui-monospace,monospace}}
  .adv{{font-size:13.5px;line-height:2;color:#2b2823}}
  .adv li{{margin-bottom:2px}}
  .sign{{margin-top:40px;text-align:right;font-size:13px;color:#4a453d;line-height:1.9;padding-right:132px}}
  .sign .doc{{font-size:15px;letter-spacing:.1em}}
  .seal{{position:absolute;right:54px;bottom:54px;width:78px;height:78px;border:2.5px solid #a8392c;
        color:#a8392c;display:flex;align-items:center;justify-content:center;font-size:15px;
        transform:rotate(-6deg);opacity:.85;border-radius:3px;line-height:1.5;text-align:center}}
</style></head><body><div class="paper">
<h1>职业病防治院</h1>
<div class="sub">代 码 分 科</div>
<div class="no">CODE CLINIC &nbsp;·&nbsp; No.{no}</div>
{body}
<div class="seal">{seal}</div>
</div></body></html>"""


def render_html(report: Report) -> str:
    now = _dt.datetime.now()
    no = now.strftime("%Y%m%d") + f"-{zlib.crc32(report.name.encode()) % 1000:03d}"
    age = f"{report.age_days} 天" if report.age_days is not None else "不详"

    rows = []
    for m in report.metrics:
        arrow, word = _judge_text(m)
        cls = "ok" if m.level == 0 else ("up" if m.level > 0 else "down")
        rows.append(
            f"<tr><td>{html.escape(m.label)}</td>"
            f"<td>{html.escape(m.display)}</td>"
            f"<td>{html.escape(m.ref)}</td>"
            f'<td class="{cls}">{arrow} {html.escape(word)}</td></tr>'
        )

    findings = []
    for f in report.findings:
        where = f'<span class="where">{html.escape(f.where)}</span>' if f.where else ""
        findings.append(
            f'<div class="item"><b>{html.escape(f.title)}</b>{where}<br>'
            f"{html.escape(f.detail)}</div>"
        )

    advice = "".join(f"<li>{html.escape(a)}</li>" for a in build_advice(report))
    score = report.score
    color = "#4c9a6a" if score >= 75 else ("#c9a227" if score >= 50 else "#b03a2e")

    body = f"""
<div class="meta">
  <div><b>姓　名</b>{html.escape(report.name)}</div>
  <div><b>科　室</b>Python 内科</div>
  <div><b>年　龄</b>{age}</div>
  <div><b>主　诉</b>改不动了</div>
  <div><b>建档文件</b>{report.files} 份</div>
  <div><b>累计行数</b>{report.lines} 行</div>
</div>

<table>
  <tr><th>项　目</th><th>测　值</th><th>参考范围</th><th>判　定</th></tr>
  {''.join(rows)}
</table>

<div class="score">
  <span>综合评分</span>
  <span class="num" style="color:{color}">{score:.1f}</span>
  <span style="color:#8a8377">/100</span>
  <span class="bar"><i style="width:{score:.0f}%;background:{color}"></i></span>
</div>
<div class="verdict">{html.escape(report.verdict)}</div>

<h2>诊　断</h2>
{''.join(findings)}

<h2>医　嘱</h2>
<ul class="adv">{advice}</ul>

<div class="sign">
  <div>建议三个月后复诊。若出现「改一行崩三处」「上线即回滚」等症状，请立即挂急诊。</div>
  <div class="doc">主治医师　Dr. AST</div>
  <div>{now.strftime('%Y-%m-%d %H:%M')}</div>
</div>
"""
    seal = "合<br>格" if score >= 75 else ("观<br>察" if score >= 50 else "重<br>症")
    return HTML_SHELL.format(title=f"体检报告 · {report.name}", body=body, no=no, seal=seal)
