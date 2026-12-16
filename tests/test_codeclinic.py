"""本院医生的执业资格考试。全部及格，才敢开诊断书。"""

import ast
import tempfile
import textwrap
import unittest
from pathlib import Path

from codeclinic.metrics import (
    analyze,
    band,
    cyclomatic,
    level_of,
    nesting_depth,
    risky_calls,
)
from codeclinic.report import build_advice, disp_len, wrap_cjk


def parse(src: str) -> ast.AST:
    return ast.parse(textwrap.dedent(src))


def first_func(tree):
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return node
    raise AssertionError("源码里没有函数")


class TestCyclomatic(unittest.TestCase):
    def test_straight_line_is_one(self):
        f = first_func(parse("""
            def f(x):
                return x
        """))
        self.assertEqual(cyclomatic(f), 1)

    def test_each_branch_adds_one(self):
        f = first_func(parse("""
            def f(x):
                if x > 1:
                    return 1
                elif x < 0:
                    return 2
                return 3
        """))
        # 1 + if + elif（本身是嵌套的 If）
        self.assertEqual(cyclomatic(f), 3)

    def test_boolean_operator_counts_operands(self):
        f = first_func(parse("""
            def f(a, b, c):
                if a and b or c:
                    return 1
                return 0
        """))
        # 1 + if(1) + and(2-1) + or(2-1)
        self.assertEqual(cyclomatic(f), 4)

    def test_nested_function_is_not_polluted(self):
        f = first_func(parse("""
            def outer(x):
                def inner(y):
                    if y: return 1
                    if y > 2: return 2
                    return 0
                return inner(x)
        """))
        self.assertEqual(cyclomatic(f), 1)


class TestNesting(unittest.TestCase):
    def test_flat_function_has_no_depth(self):
        f = first_func(parse("""
            def f(x):
                return x + 1
        """))
        self.assertEqual(nesting_depth(f), 0)

    def test_three_levels(self):
        f = first_func(parse("""
            def f(x):
                if x:
                    for i in x:
                        while i:
                            i -= 1
        """))
        self.assertEqual(nesting_depth(f), 3)

    def test_does_not_cross_function_boundary(self):
        f = first_func(parse("""
            def outer(x):
                if x:
                    def inner(y):
                        if y:
                            if y > 1:
                                if y > 2:
                                    return 0
                    return inner(x)
        """))
        self.assertEqual(nesting_depth(f), 1)


class TestRiskyCalls(unittest.TestCase):
    def test_bare_calls_are_unprotected(self):
        f = first_func(parse("""
            def f(p):
                return open(p).read()
        """))
        total, guarded = risky_calls(f)
        self.assertEqual((total, guarded), (1, 0))

    def test_try_body_is_protected(self):
        f = first_func(parse("""
            def f(p):
                try:
                    return open(p).read()
                except OSError:
                    return ""
        """))
        total, guarded = risky_calls(f)
        self.assertEqual((total, guarded), (1, 1))

    def test_except_body_is_not_protected(self):
        f = first_func(parse("""
            def f(p):
                try:
                    pass
                except OSError:
                    return open(p)
        """))
        total, guarded = risky_calls(f)
        self.assertEqual((total, guarded), (1, 0))


class TestScoring(unittest.TestCase):
    def test_band_full_score_inside(self):
        self.assertEqual(band(5, 3, 10, 0, 40), 100.0)

    def test_band_hits_zero_at_hard_edge(self):
        self.assertEqual(band(40, 3, 10, 0, 40), 0.0)
        self.assertEqual(band(0, 3, 10, 0, 40), 0.0)

    def test_band_decays_outside(self):
        self.assertTrue(0 < band(20, 3, 10, 0, 40) < 100)

    def test_low_value_gives_negative_level(self):
        """回归测试：偏低曾经被画成向上的箭头，差点让病人以为自己很健康。"""
        self.assertEqual(level_of(20, 70, 100, 40, 15), -2)
        self.assertEqual(level_of(65, 70, 100, 40, 15), -1)

    def test_high_value_gives_positive_level(self):
        self.assertEqual(level_of(30, 3, 10, 14, 22), 2)
        self.assertEqual(level_of(12, 3, 10, 14, 22), 1)

    def test_normal_value_is_zero(self):
        self.assertEqual(level_of(5, 3, 10, 14, 22), 0)


class TestLayout(unittest.TestCase):
    def test_cjk_counts_double_width(self):
        self.assertEqual(disp_len("abc"), 3)
        self.assertEqual(disp_len("血压"), 4)

    def test_wrap_never_exceeds_width(self):
        text = "建议三个月后复诊。若出现改一行崩三处、上线即回滚，请立即挂急诊。"
        for line in wrap_cjk(text, 20):
            self.assertLessEqual(disp_len(line), 20)

    def test_wrap_keeps_all_characters(self):
        text = "肝是唯一没有痛觉的器官"
        joined = "".join(wrap_cjk(text, 6))
        self.assertEqual(joined, text)


class TestEndToEnd(unittest.TestCase):
    def test_evaluates_a_real_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "sick.py").write_text(textwrap.dedent("""
                TODO = 1

                def god(a):
                    # TODO 拆一下
                    if a:
                        for i in a:
                            if i:
                                while i:
                                    return open("x").read()

                def helper():
                    return 1
            """), encoding="utf-8")
            (root / "test_sick.py").write_text(textwrap.dedent("""
                def test_god():
                    assert god([1])
            """), encoding="utf-8")

            report = analyze(root)

        self.assertEqual(report.files, 2)
        self.assertGreater(report.lines, 0)
        keys = {m.key for m in report.metrics}
        self.assertEqual(len(keys), 9)

        bp = next(m for m in report.metrics if m.key == "bp")
        self.assertGreaterEqual(bp.value, 5)

        bone = next(m for m in report.metrics if m.key == "bone")
        self.assertGreater(bone.value, 0)

        for m in report.metrics:
            self.assertTrue(0 <= m.score <= 100)

        self.assertTrue(report.findings)
        self.assertTrue(0 <= report.score <= 100)
        self.assertTrue(build_advice(report))

    def test_empty_directory_reports_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = analyze(Path(tmp))
        self.assertEqual(report.files, 0)


if __name__ == "__main__":
    unittest.main()
