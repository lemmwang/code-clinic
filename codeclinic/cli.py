"""命令行入口。挂号、看诊、出报告。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .metrics import analyze
from .report import render_html, render_terminal


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="codeclinic",
        description="给代码做一次体检。每一项指标都是真算的，只是名字起得很像医院。",
        epilog="例：codeclinic . --html 体检报告.html",
    )
    ap.add_argument("path", nargs="?", default=".", help="要体检的目录（默认当前目录）")
    ap.add_argument("--html", metavar="FILE", help="另存一份 HTML 体检报告")
    ap.add_argument("--json", action="store_true", help="输出 JSON，方便接进 CI 或做二次加工")
    ap.add_argument("--no-color", action="store_true", help="关闭颜色（重定向到文件时自动关闭）")
    ap.add_argument("--badge", action="store_true",
                    help="输出一行 shields.io 徽章，可以贴进 README")
    ap.add_argument("--fail-under", type=float, metavar="SCORE",
                    help="健康分低于该值时以退出码 1 结束，可以挂在 CI 上当门禁")
    ap.add_argument("--version", action="version", version=f"codeclinic {__version__}")
    return ap


def as_dict(report) -> dict:
    return {
        "name": report.name,
        "files": report.files,
        "lines": report.lines,
        "score": round(report.score, 1),
        "verdict": report.verdict,
        "age_days": report.age_days,
        "metrics": [
            {
                "key": m.key,
                "label": m.label,
                "meaning": m.sub,
                "value": round(m.value, 2),
                "unit": m.unit,
                "reference": m.ref,
                "score": round(m.score, 1),
                "level": m.level,
                "abnormal": m.level != 0,
            }
            for m in report.metrics
        ],
        "findings": [
            {"title": f.title, "detail": f.detail, "severity": f.severity, "where": f.where}
            for f in report.findings
        ],
    }


def badge(report) -> str:
    """一行 Markdown 徽章。体检结果不该只留在终端里。"""
    from urllib.parse import quote

    s = report.score
    color = "brightgreen" if s >= 90 else "green" if s >= 75 else "yellow" if s >= 50 else "red"
    label = quote("代码体检")
    msg = quote(f"{s:.1f}/100", safe="")
    url = f"https://img.shields.io/badge/{label}-{msg}-{color}"
    return f"![代码体检]({url})"


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    root = Path(args.path).expanduser()

    if not root.exists():
        print(f"挂号失败：找不到 {root}", file=sys.stderr)
        return 2
    if not root.is_dir():
        root = root.parent

    report = analyze(root)

    if report.files == 0:
        print("查无此人。这个目录里一个 Python 文件都没有，去别处挂号吧。")
        return 0

    if args.json:
        print(json.dumps(as_dict(report), ensure_ascii=False, indent=2))
    else:
        color = (not args.no_color) and sys.stdout.isatty()
        print(render_terminal(report, color=color))

    if args.badge:
        print(badge(report))

    if args.html:
        out = Path(args.html).expanduser()
        out.write_text(render_html(report), encoding="utf-8")
        if not args.json:
            print(f"\n 报告已存至 {out}")

    if args.fail_under is not None and report.score < args.fail_under:
        if not args.json:
            print(f"\n 健康分 {report.score:.1f} 低于门槛 {args.fail_under}，本次体检不通过。")
        return 1
    return 0
