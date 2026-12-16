"""
把代码翻译成体检指标。

这里的每一个数字都是真算出来的，只是我们坚持用医学术语称呼它们：
权重最高的那个函数，我们管它叫血压。
"""

from __future__ import annotations

import ast
import io
import os
import re
import subprocess
import sys
import tokenize
from dataclasses import dataclass, field
from pathlib import Path

# ---------------------------------------------------------------- 基础类型


@dataclass
class Func:
    """一个函数，也是这份体检报告里的一条病历。"""

    name: str
    file: str
    line: int
    complexity: int
    length: int
    depth: int
    owner: str = ""

    @property
    def where(self) -> str:
        return f"{self.file}:{self.line}"

    @property
    def full_name(self) -> str:
        return f"{self.owner}.{self.name}" if self.owner else self.name


@dataclass
class Metric:
    key: str
    label: str          # 血压
    sub: str            # 圈复杂度
    value: float
    unit: str
    ref: str            # 参考范围，展示用
    score: float        # 0–100
    level: int          # -2 严重偏低 / -1 偏低 / 0 正常 / 1 偏高 / 2 严重偏高
    note: str = ""

    @property
    def arrow(self) -> str:
        return {-2: "↓↓", -1: "↓", 0: "—", 1: "↑", 2: "↑↑"}[self.level]

    @property
    def display(self) -> str:
        v = self.value
        if self.key in ("bone", "liver", "wbc"):
            return f"{v:.0f}{self.unit}"
        if v == int(v):
            return f"{int(v)}{self.unit}"
        return f"{v:.1f}{self.unit}"


@dataclass
class Findings:
    """一处具体的病灶。"""

    title: str
    detail: str
    severity: int          # 1 轻 / 2 中 / 3 重
    where: str = ""


@dataclass
class Report:
    name: str
    files: int
    lines: int
    funcs: list[Func]
    metrics: list[Metric] = field(default_factory=list)
    findings: list[Findings] = field(default_factory=list)
    age_days: int | None = None
    languages: dict[str, int] = field(default_factory=dict)

    @property
    def score(self) -> float:
        if not self.metrics:
            return 0.0
        return sum(m.score for m in self.metrics) / len(self.metrics)

    @property
    def verdict(self) -> str:
        s = self.score
        if s >= 90:
            return "体格健壮，可当大任"
        if s >= 75:
            return "基本健康，偶有微恙"
        if s >= 60:
            return "亚健康，宜早睡"
        if s >= 40:
            return "多处异常，建议住院观察"
        if s >= 20:
            return "病得不轻，做好交接"
        return "病危，请立即停止加班"


# ---------------------------------------------------------------- 度量工具

BRANCH_NODES = (
    ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler,
    ast.With, ast.AsyncWith, ast.Assert, ast.IfExp, ast.comprehension,
)
NEST_NODES = (
    ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Try,
)
SCOPE_NODES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)

RISKY_NAMES = {
    "open", "int", "float", "eval", "exec", "input", "next",
    "list", "dict", "getattr", "setattr", "__import__",
}
RISKY_ATTRS = {
    "loads", "load", "dumps", "dump", "connect", "execute", "commit",
    "remove", "rename", "mkdir", "makedirs", "read_text", "write_text",
    "decode", "encode", "request", "recv", "send",
}

TODO_RE = re.compile(r"\b(TODO|FIXME|HACK|XXX|WTF|BODGE|临时|待办)\b", re.I)

TEST_DIR_RE = re.compile(r"(^|[\\/])(tests?|spec|__tests__)([\\/]|$)")
TEST_FILE_RE = re.compile(r"(^test_.*\.py$|.*_test\.py$|^conftest\.py$)")

SKIP_DIRS = {
    ".git", ".hg", ".svn", "__pycache__", ".venv", "venv", "env", "node_modules",
    "build", "dist", ".tox", ".mypy_cache", ".pytest_cache", ".ruff_cache",
    ".idea", ".vscode", "site-packages", ".eggs",
}


def iter_source_files(root: Path):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
        for fn in filenames:
            p = Path(dirpath) / fn
            if p.suffix in (".py", ".pyi"):
                yield p


def is_test_file(path: Path) -> bool:
    return bool(TEST_DIR_RE.search(str(path)) or TEST_FILE_RE.match(path.name))


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return path.read_text(encoding="utf-8", errors="replace")


def cyclomatic(node: ast.AST) -> int:
    """圈复杂度：1 + 分支数。不进入嵌套函数作用域。"""
    score = 1
    stack = [node]
    while stack:
        cur = stack.pop()
        for child in ast.iter_child_nodes(cur):
            if isinstance(child, SCOPE_NODES) and child is not node:
                continue
            if isinstance(child, BRANCH_NODES):
                score += 1
            elif isinstance(child, ast.BoolOp):
                score += len(child.values) - 1
            stack.append(child)
    return score


def nesting_depth(node: ast.AST, depth: int = 0) -> int:
    """最大缩进层数，不跨函数、不跨类。"""
    best = depth
    for child in ast.iter_child_nodes(node):
        if isinstance(child, SCOPE_NODES):
            continue
        nd = depth + 1 if isinstance(child, NEST_NODES) else depth
        best = max(best, nesting_depth(child, nd))
    return best


def risky_calls(func: ast.AST):
    """收集函数体内的危险调用，并标记是否被 try 罩着。

    返回 (总数, 已防护数)。
    """
    stats = [0, 0]

    def visit(node: ast.AST, guarded: bool) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.Try):
                for stmt in child.body:
                    visit(stmt, True)
                for group in (child.handlers, child.orelse, child.finalbody):
                    for stmt in group:
                        visit(stmt, guarded)
                continue
            if isinstance(child, ast.Call):
                name = ""
                if isinstance(child.func, ast.Name):
                    name = child.func.id
                elif isinstance(child.func, ast.Attribute):
                    name = child.func.attr
                if name in RISKY_NAMES or name in RISKY_ATTRS:
                    stats[0] += 1
                    if guarded:
                        stats[1] += 1
            visit(child, guarded)

    visit(func, False)
    return stats[0], stats[1]


def collect_comments(text: str):
    """用 tokenize 精确取注释，返回 (注释行数, TODO 个数)。"""
    n_comment, n_todo = 0, 0
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type == tokenize.COMMENT:
                n_comment += 1
                if TODO_RE.search(tok.string):
                    n_todo += 1
    except (tokenize.TokenError, IndentationError, SyntaxError):
        for line in text.splitlines():
            s = line.strip()
            if s.startswith("#"):
                n_comment += 1
                if TODO_RE.search(s):
                    n_todo += 1
    return n_comment, n_todo


STDLIB_FALLBACK = {
    "abc", "argparse", "ast", "asyncio", "base64", "bisect", "builtins", "calendar",
    "cmath", "collections", "colorsys", "configparser", "contextlib", "copy", "csv",
    "ctypes", "datetime", "decimal", "difflib", "enum", "errno", "fnmatch", "fractions",
    "functools", "gc", "getpass", "glob", "gzip", "hashlib", "heapq", "hmac", "html",
    "http", "importlib", "inspect", "io", "itertools", "json", "logging", "math",
    "mimetypes", "multiprocessing", "os", "pathlib", "pickle", "platform", "pprint",
    "queue", "random", "re", "secrets", "select", "shlex", "shutil", "signal", "socket",
    "sqlite3", "ssl", "statistics", "string", "struct", "subprocess", "sys", "tempfile",
    "textwrap", "threading", "time", "tokenize", "traceback", "types", "typing",
    "unicodedata", "unittest", "urllib", "uuid", "warnings", "weakref", "xml",
    "zipfile", "zlib", "dataclasses", "__future__", "typing_extensions",
}


def stdlib_names() -> set[str]:
    names = getattr(sys, "stdlib_module_names", None)
    return set(names) if names else STDLIB_FALLBACK


def module_of(node: ast.AST) -> str | None:
    if isinstance(node, ast.Import):
        return node.names[0].name.split(".")[0] if node.names else None
    if isinstance(node, ast.ImportFrom):
        if node.level:            # 相对导入，算自家血脉
            return None
        return (node.module or "").split(".")[0] or None
    return None


# ---------------------------------------------------------------- 扫描


class Scan:
    """一次遍历收集到的全部原始素材。"""

    def __init__(self) -> None:
        self.funcs: list[Func] = []
        self.lines = 0
        self.file_lines: dict[str, int] = {}
        self.imports: set[str] = set()
        self.comments = 0
        self.todos = 0
        self.risky = 0
        self.guarded = 0
        self.broken: list[tuple[str, int, str]] = []


def rel(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def class_spans(tree: ast.AST) -> list[tuple[str, int, int]]:
    """每个类的行号区间，用来判断函数挂在哪个类下面。"""
    spans = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            spans.append((node.name, node.lineno, getattr(node, "end_lineno", node.lineno)))
    return spans


def owner_of(spans: list[tuple[str, int, int]], lineno: int) -> str:
    """取包住这一行的最内层类名。"""
    best, best_width = "", None
    for name, start, end in spans:
        if not (start <= lineno <= end):
            continue
        width = end - start
        if best_width is None or width < best_width:
            best, best_width = name, width
    return best


def scan_file(path: Path, root: Path, scan: Scan, stdlib: set[str]) -> None:
    try:
        text = read_text(path)
    except OSError:
        return

    where = rel(path, root)
    nlines = len(text.splitlines())
    scan.lines += nlines
    scan.file_lines[where] = nlines

    n_comment, n_todo = collect_comments(text)
    scan.comments += n_comment
    scan.todos += n_todo

    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        scan.broken.append((where, exc.lineno or 0, exc.msg))
        return

    for node in ast.walk(tree):
        mod = module_of(node)
        if mod and mod not in stdlib and mod != "codeclinic":
            scan.imports.add(mod)

    spans = class_spans(tree)
    is_test = is_test_file(path)
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        end = getattr(node, "end_lineno", node.lineno)
        scan.funcs.append(Func(
            name=node.name,
            file=where,
            line=node.lineno,
            complexity=cyclomatic(node),
            length=max(1, end - node.lineno + 1),
            depth=nesting_depth(node),
            owner=owner_of(spans, node.lineno),
        ))
        if not is_test:
            total, guarded = risky_calls(node)
            scan.risky += total
            scan.guarded += guarded


def scan_tree(root: Path) -> Scan:
    stdlib = stdlib_names()
    scan = Scan()
    for path in iter_source_files(root):
        scan_file(path, root, scan, stdlib)
    return scan


# ---------------------------------------------------------------- 主分析器


def analyze(root: Path) -> Report:
    root = root.resolve()
    scan = scan_tree(root)
    funcs = scan.funcs

    test_funcs = sum(1 for f in funcs if is_test_file(Path(f.file)))
    prod_funcs = len(funcs) - test_funcs

    report = Report(
        name=root.name,
        files=len(scan.file_lines),
        lines=scan.lines,
        funcs=funcs,
        age_days=repo_age_days(root),
    )

    worst_bp = max(funcs, key=lambda f: f.complexity, default=None)
    bp = worst_bp.complexity if worst_bp else 1
    bone = (test_funcs / prod_funcs * 100) if prod_funcs else 100.0
    liver = (scan.guarded / scan.risky * 100) if scan.risky else 100.0
    temp = scan.todos / (max(scan.lines, 1) / 1000)
    vision = max((f.depth for f in funcs), default=0)
    pulse = sum(f.length for f in funcs) / len(funcs) if funcs else 0
    weight = max(scan.file_lines.values(), default=0)
    fat_file = max(scan.file_lines, key=scan.file_lines.get, default="")
    wbc = scan.comments / max(scan.lines, 1) * 100
    deps = len(scan.imports)

    report.metrics = [
        Metric("bp", "血压", "圈复杂度", bp, "", "3 – 10",
               band(bp, 3, 10, 0, 40), level_of(bp, 3, 10, 14, 22),
               f"最高值见于 {worst_bp.where}" if worst_bp else ""),
        Metric("glucose", "血糖", "外部依赖", deps, " 个", "0 – 15",
               band(deps, 0, 15, 0, 50), level_of(deps, 0, 15, 22, 40)),
        Metric("bone", "骨密度", "测试密度", bone, "%", "60% – 100%",
               band(bone, 60, 100, 0, 100), level_of(bone, 60, 100, 30, 10)),
        Metric("liver", "肝功能", "异常防护", liver, "%", "70% – 100%",
               band(liver, 70, 100, 0, 100), level_of(liver, 70, 100, 40, 15)),
        Metric("temp", "体温", "TODO 密度", temp, "/KLOC", "0 – 1.0",
               band(temp, 0, 1.0, 0, 6), level_of(temp, 0, 1.0, 2.0, 4)),
        Metric("vision", "视力", "嵌套深度", vision, " 层", "1 – 3",
               band(vision, 1, 3, 0, 10), level_of(vision, 1, 3, 5, 8)),
        Metric("pulse", "心率", "平均函数长", pulse, " 行", "5 – 40",
               band(pulse, 5, 40, 0, 150), level_of(pulse, 5, 40, 55, 90)),
        Metric("weight", "体重", "最大文件行", weight, " 行", "< 500",
               band(weight, 0, 500, 0, 2500), level_of(weight, 0, 500, 1200, 2000)),
        Metric("wbc", "白细胞", "注释率", wbc, "%", "10% – 30%",
               band(wbc, 10, 30, 0, 60), level_of(wbc, 10, 30, 5, 2)),
    ]

    report.findings = diagnose(
        report, worst_bp, fat_file, weight, scan.broken, scan.imports,
        scan.risky, scan.guarded, vision, scan.file_lines,
    )
    return report


# ---------------------------------------------------------------- 判定辅助


def band(v: float, lo: float, hi: float, hard_lo: float, hard_hi: float) -> float:
    """区间内满分，越界线性衰减。"""
    if lo <= v <= hi:
        return 100.0
    if v < lo:
        if lo == hard_lo:
            return 0.0
        return max(0.0, 100.0 * (v - hard_lo) / (lo - hard_lo))
    if hi == hard_hi:
        return 0.0
    return max(0.0, 100.0 * (hard_hi - v) / (hard_hi - hi))


def level_of(v: float, lo: float, hi: float, mid: float, severe: float) -> int:
    """把数值翻译成体检单上的箭头。

    mid / severe 是偏高的两个刻度；偏低按比例对称，注意返回的是负数。
    """
    if lo <= v <= hi:
        return 0
    if v > hi:
        return 2 if v >= severe else 1
    span_lo = lo if lo > 0 else 1
    ratio = v / span_lo
    return -2 if ratio < 0.5 else -1


def repo_age_days(root: Path) -> int | None:
    try:
        out = subprocess.run(
            ["git", "log", "--reverse", "--format=%ct", "-n", "1"],
            cwd=root, capture_output=True, text=True, timeout=5,
        )
        if out.returncode != 0 or not out.stdout.strip():
            return None
        import time
        first = int(out.stdout.strip().splitlines()[0])
        return max(0, int((time.time() - first) // 86400))
    except Exception:
        return None


def diagnose(report, worst_bp, fat_file, weight, broken, imports, risky_total,
             risky_guarded, vision, per_file_lines) -> list[Findings]:
    out: list[Findings] = []

    if worst_bp and worst_bp.complexity > 10:
        grade = "三" if worst_bp.complexity >= 22 else "二" if worst_bp.complexity >= 14 else "一"
        out.append(Findings(
            "高血压",
            f"{worst_bp.full_name} 血压 {worst_bp.complexity}，属{grade}级高血压。"
            "分支太多，血流（控制流）走不动，随时可能脑出血（改出 bug）。",
            3 if worst_bp.complexity >= 22 else 2,
            worst_bp.where,
        ))

    if broken:
        out.append(Findings(
            "骨折",
            f"{len(broken)} 处语法错误，属于开放性骨折，先接骨再谈养生。"
            f"首处：{broken[0][0]}:{broken[0][1]} {broken[0][2]}",
            3, f"{broken[0][0]}:{broken[0][1]}",
        ))

    if weight > 500:
        out.append(Findings(
            "肥胖",
            f"已有 {weight} 行，体脂率严重超标。这类文件通常活不过三次需求变更。",
            3 if weight > 1500 else 2,
            fat_file,
        ))

    if risky_total and risky_guarded / risky_total < 0.5:
        out.append(Findings(
            "肝功能异常",
            f"{risky_total} 处外部调用，仅 {risky_guarded} 处设防。"
            "肝脏是唯一没有痛觉的器官，等它疼的时候，已经在线上报错了。",
            3 if risky_guarded == 0 else 2,
        ))

    if vision >= 5:
        out.append(Findings(
            "重度近视",
            f"最深嵌套 {vision} 层。读这段代码需要把脑袋侧过来，长期如此将导致颈椎病与离职。",
            2,
        ))

    if len(imports) > 25:
        top = "、".join(sorted(imports)[:6])
        out.append(Findings(
            "高血糖",
            f"外部依赖 {len(imports)} 个（{top}…）。糖分摄入过量，供应链一出事，全身器官跟着衰竭。",
            2,
        ))

    big = [f for f, n in per_file_lines.items() if n > 500]
    if big and not any("肥胖" == f.title for f in out):
        out.append(Findings("局部肥胖", f"{len(big)} 个文件超过 500 行。", 1))

    if not out:
        out.append(Findings(
            "未见明显异常",
            "各项指标均在参考范围内。建议继续保持，并警惕体检报告过于好看这件事本身。",
            1,
        ))

    out.sort(key=lambda f: -f.severity)
    return out
