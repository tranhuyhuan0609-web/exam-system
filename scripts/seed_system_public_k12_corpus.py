# ruff: noqa: E501  (the templates are Vietnamese sentences and LaTeX: one statement per line reads better than wrapped text)
"""H2Edu's own K12 question corpus for the public SEO pages: ``python scripts/seed_system_public_k12_corpus.py``.

It writes questions of H2Edu's own (``SYS-K12-<book>-C<chapter>-<n>``) into the system tenant for the 38 chapters of the six
seeded SGK "Kết nối tri thức" frameworks (Toán 10-12, Vật lí 10-12): SYSTEM_PUBLIC, FREE, ``rights_status = OWNED``, four per
chapter (SINGLE_CHOICE, CLUSTER_TRUE_FALSE, SHORT_NUMERIC), 152 in all. No third-party question (``CRW-``, ``PDF-``, ``LEG-``)
is ever read: every stem, key and distractor comes from a template of this file, computed from its parameters.

How the answers are trusted (nothing here is typed in by hand):
  * each template computes the key from its parameters and asserts a second, independent route where there is one
    (brute force over the finite set, SymPy objects built programmatically with `diff` / `integrate` / `limit` / `solveset`,
    never `sympify` of a string; `Fraction` arithmetic for the rest);
  * the draft goes through the C01 validator (`validate_question_draft`) before it is written;
  * a template that cannot give four distinct options for a draw is retried with the next seed (`Retry`).
The run is deterministic: the same code always yields the same corpus (`random.Random("<chapter>:<n>:<attempt>")`), so a
second run finds every code already there and writes nothing.

Writing goes the official way, never an UPDATE of a status: `create_question` -> `create_review_task` +
`decide_review_task(APPROVE)` carrying ``--audit-reason`` (this is what makes the version VERIFIED) ->
`publish_question_version`, which checks the A09 gate again. A question that fails stays out; the others go on.

It DRY-RUNS unless ``--apply`` (which needs ``--operator-user-id``, ``--audit-reason`` and ``--json-out``). With
``--with-lessons`` (apply only) it then builds and publishes the five-block lessons of the chapters
(`generate_k12_study_lessons --offline --publish-owned`).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import random
import re
import sys
import uuid
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction as F
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import sympy as sp  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.modules.questions.public import OptionInput, create_question  # noqa: E402
from app.platform.models import SYSTEM_PUBLIC_TENANT_ID  # noqa: E402
from app.platform.tenancy import DbRole, tenant_transaction  # noqa: E402

CORRELATION = "seed-system-public-k12-corpus"
CODE_PREFIX = "SYS-K12-"
MIN_AUDIT_REASON, MAX_AUDIT_REASON = 10, 500
QUESTIONS_PER_CHAPTER = 8
ATTEMPTS = 40


class Retry(Exception):
    """This draw cannot give a clean question (duplicate options, a number that does not fit): draw again."""


# --- the shape of a generated question ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Built:
    item_type: str
    level: str
    stem: str
    options: tuple[tuple[str, str], ...]
    answer: dict[str, Any]
    solution: str


@dataclass(frozen=True)
class Spec:
    code: str
    chapter: str  # the taxonomy code_path, k12.math.toan_10.c1
    built: Built
    curriculum: tuple[str, str] | None = None  # (curriculum version code, node code): (kntt-toan-10, c1.b2)


def fill(template: str, **kw: Any) -> str:
    """`@name@` placeholders: LaTeX is full of braces, so `str.format` would be a minefield."""
    for key, value in kw.items():
        template = template.replace(f"@{key}@", str(value))
    return template


_BRACED = r"\{(?:[^{}]|\{[^{}]*\})*\}"  # a brace group with one level of nesting
_LATEX_PIECE = re.compile(
    rf"-?\d*\\frac{_BRACED}{_BRACED}|-?\d*\\sqrt{_BRACED}|-?\d*\\pi\b|\d+\\cdot ?10\^\{{-?\d+\}}|10\^\{{-?\d+\}}"
)


def wrap_latex(text: str) -> str:
    r"""Math the templates left outside `$...$` (a fraction in a sentence, a bare `\sqrt{3}` option) is wrapped."""
    parts = text.split("$")
    for i in range(0, len(parts), 2):  # the even parts are outside any math
        parts[i] = _LATEX_PIECE.sub(lambda m: "$" + m.group(0) + "$", parts[i])
    return "$".join(parts)


def single(stem: str, correct: str, wrong: Sequence[str], rng: random.Random, level: str, solution: str) -> Built:
    correct, wrong = wrap_latex(correct), [wrap_latex(w) for w in wrong]
    pool: list[str] = []
    for w in wrong:
        if w != correct and w not in pool:
            pool.append(w)
    if len(pool) < 3:
        raise Retry
    options = [correct, *pool[:3]]
    rng.shuffle(options)
    keys = "ABCD"
    return Built(
        "SINGLE_CHOICE", level, stem, tuple(zip(keys, options, strict=True)),
        {"correct_option": keys[options.index(correct)]}, solution,
    )  # fmt: skip


def cluster(stem: str, statements: Sequence[tuple[str, bool]], level: str, solution: str) -> Built:
    if not all(isinstance(s, str) and isinstance(t, bool) for s, t in statements):
        raise TypeError("a statement is (text, truth)")
    statements = [(wrap_latex(s), t) for s, t in statements]
    if len(statements) != 4 or len({s for s, _ in statements}) != 4:
        raise Retry
    if len({t for _, t in statements}) < 2:  # four of one kind is a giveaway
        raise Retry
    keys = "abcd"
    return Built(
        "CLUSTER_TRUE_FALSE", level, stem, tuple((k, s) for k, (s, _) in zip(keys, statements, strict=True)),
        {"statements": {k: t for k, (_, t) in zip(keys, statements, strict=True)}}, solution,
    )  # fmt: skip


def numeric(stem: str, value: str, level: str, solution: str) -> Built:
    if len(value) > 4:  # THPT: the answer box holds four characters
        raise Retry
    return Built("SHORT_NUMERIC", level, stem, (), {"value": value}, solution)


# --- number formatting -------------------------------------------------------------------------------------------------


def dec(x: F | int, places: int | None = None) -> str:
    """The exact decimal of a fraction, with the Vietnamese comma; ValueError when it does not terminate."""
    x = F(x)
    d = x.denominator
    for p in (2, 5):
        while d % p == 0:
            d //= p
    if d != 1:
        raise Retry
    n, k = abs(x.numerator), 0
    den = x.denominator
    while den != 10**k and (10**k) % den:
        k += 1
    scaled = n * (10**k // den)
    s = str(scaled).rjust(k + 1, "0")
    out = s[:-k] + "," + s[-k:] if k else s
    return ("-" if x < 0 else "") + out


def round_dec(x: F, places: int) -> str:
    q = Decimal(x.numerator) / Decimal(x.denominator)
    r = q.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    return str(r).replace(".", ",")


def tex(x: F | int) -> str:
    x = F(x)
    if x.denominator == 1:
        return str(x.numerator)
    return ("-" if x < 0 else "") + r"\frac{" + str(abs(x.numerator)) + "}{" + str(x.denominator) + "}"


def surd(n: int) -> str:
    """sqrt(n) simplified, as LaTeX."""
    k, m = 1, n
    for f in range(int(math.isqrt(n)), 1, -1):
        if n % (f * f) == 0:
            k, m = f, n // (f * f)
            break
    if m == 1:
        return str(k)
    return (str(k) if k > 1 else "") + r"\sqrt{" + str(m) + "}"


def with_root(coef: F, root: int) -> str:
    """coef * sqrt(root) as LaTeX."""
    coef = F(coef)
    sign = "-" if coef < 0 else ""
    p, q = abs(coef.numerator), coef.denominator
    head = ("" if p == 1 else str(p)) + r"\sqrt{" + str(root) + "}"
    return sign + (head if q == 1 else r"\frac{" + head + "}{" + str(q) + "}")


def pi_tex(c: F) -> str:
    c = F(c)
    if c == 0:
        return "0"
    sign = "-" if c < 0 else ""
    p, q = abs(c.numerator), c.denominator
    head = ("" if p == 1 else str(p)) + r"\pi"
    return sign + (head if q == 1 else r"\frac{" + head + "}{" + str(q) + "}")


def sci(x: F) -> str:
    """m * 10^e (1 <= m < 10) as LaTeX; the mantissa is exact."""
    x = F(x)
    e = 0
    while abs(x) >= 10:
        x /= 10
        e += 1
    while abs(x) < 1:
        x *= 10
        e -= 1
    m = dec(x)
    return (r"10^{" if m == "1" else m + r"\cdot 10^{") + str(e) + "}"


def lin(pairs: Sequence[tuple[int, str]]) -> str:
    """`[(2, 'x'), (-3, 'y'), (5, '')]` -> `2x-3y+5` (the empty symbol is the constant)."""
    out = ""
    for c, sym in pairs:
        if c == 0:
            continue
        body = str(abs(c)) if (sym == "" or abs(c) != 1) else ""
        body += sym
        out += ("-" if c < 0 else ("+" if out else "")) + body
    return out or "0"


def poly(coeffs: Sequence[int], var: str = "x") -> str:
    """Highest power first: `[1, -3, 0, 2]` -> `x^3-3x+2`."""
    n = len(coeffs) - 1
    pairs = []
    for i, c in enumerate(coeffs):
        p = n - i
        pairs.append((c, "" if p == 0 else var if p == 1 else f"{var}^{p}"))
    return lin(pairs)


def pt(*v: Any) -> str:
    return "(" + ";".join(str(x) for x in v) + ")"


def M(s: str) -> str:
    return f"${s}$"


def nums(x: F, fmt: Callable[[F], str], extras: Sequence[F] = ()) -> list[str]:
    """Plausible wrong values: the usual slips first, then neighbours; formatted, unique, never the key."""
    cands = [F(e) for e in extras] + [x + 1, x - 1, x * 2, -x, x + 2, x - 2, x / 2 if x else F(3), x + 3, x * 3]
    seen, out = {fmt(x)}, []
    for c in cands:
        try:
            t = fmt(c)
        except Retry:
            continue
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


def flip(rng: random.Random, true_text: str, false_text: str) -> tuple[str, bool]:
    """A statement that is true or false by a coin, the false one being a plausible slip."""
    if true_text == false_text:
        raise Retry  # the "slip" is the truth: the statement would be mislabelled
    return (true_text, True) if rng.random() < 0.5 else (false_text, False)


def mixed(rng: random.Random, pairs: Sequence[tuple[str, str]]) -> list[tuple[str, bool]]:
    """Each (true, false) pair shown as one of them; at least one of each kind is guaranteed by `cluster` (else Retry)."""
    return [flip(rng, t, f) for t, f in pairs]


Builder = Callable[[random.Random], Built]
x_, y_ = sp.symbols("x y")


# =====================================================================================================================
# TOÁN 10
# =====================================================================================================================


def t10c1_intersection(rng: random.Random) -> Built:
    a, b = rng.sample([2, 3, 4, 5, 6, 7, 8, 9], 2)
    n = rng.choice([30, 40, 50, 60, 100])
    A = {k for k in range(1, n + 1) if k % a == 0}
    B = {k for k in range(1, n + 1) if k % b == 0}
    ans = len(A & B)
    assert ans == n // math.lcm(a, b)
    stem = fill(
        r"Cho hai tập hợp $A=\{x\in\mathbb{N}^*\mid x\le @n@,\ x \text{ chia hết cho } @a@\}$ và "
        r"$B=\{x\in\mathbb{N}^*\mid x\le @n@,\ x \text{ chia hết cho } @b@\}$. Số phần tử của tập hợp $A\cap B$ là",
        n=n, a=a, b=b,
    )  # fmt: skip
    sol = f"A∩B gồm các số nhỏ hơn hoặc bằng {n} chia hết cho BCNN({a}, {b}) = {math.lcm(a, b)}, nên có {n}//{math.lcm(a, b)} = {ans} phần tử."
    return single(
        stem, str(ans), [str(len(A)), str(len(B)), str(len(A | B)), str(ans + 1), str(ans + 2)], rng, "TH", sol
    )


def t10c1_subsets(rng: random.Random) -> Built:
    n = rng.randint(5, 9)
    k = rng.randint(2, 3)
    ans = math.comb(n, k)
    assert ans == len(list(__import__("itertools").combinations(range(n), k)))
    stem = f"Cho tập hợp $A$ có {n} phần tử. Số tập con của $A$ có đúng {k} phần tử là"
    sol = f"Số tập con có {k} phần tử của tập {n} phần tử là tổ hợp chập {k} của {n}: C({n},{k}) = {ans}."
    wrong = [str(2**n), str(math.perm(n, k)), str(n * k), str(math.comb(n, k - 1)), str(ans + n)]
    return single(stem, str(ans), wrong, rng, "TH", sol)


def _ivl(s: Any) -> str:
    lo, hi = ("[" if not s.left_open else "("), ("]" if not s.right_open else ")")
    return f"{lo}{s.start};{s.end}{hi}"


def t10c1_intervals(rng: random.Random) -> Built:
    a = rng.randint(-4, 0)
    c = a + rng.randint(1, 3)
    b = c + rng.randint(1, 3)
    d = b + rng.randint(1, 3)
    A, B = sp.Interval(a, b), sp.Interval.open(c, d)
    inter, union, diff, rdiff = A.intersect(B), A.union(B), A - B, B - A
    assert inter == sp.Interval.Lopen(c, b) and union == sp.Interval.Ropen(a, d)
    assert diff == sp.Interval(a, c) and rdiff == sp.Interval.open(b, d)
    wrong = [
        _ivl(sp.Interval(c, b)), _ivl(sp.Interval.open(a, d)), _ivl(sp.Interval.open(a, c)), _ivl(sp.Interval(b, d)),
    ]  # fmt: skip
    pairs = [(_ivl(inter), wrong[0]), (_ivl(union), wrong[1]), (_ivl(diff), wrong[2]), (_ivl(rdiff), wrong[3])]
    labels = [r"A\cap B", r"A\cup B", r"A\setminus B", r"B\setminus A"]
    items = []
    for (true_text, false_text), label in zip(pairs, labels, strict=True):
        shown, truth = flip(rng, true_text, false_text)
        items.append((M(label + "=" + shown), truth))
    stem = f"Cho hai tập hợp $A={_ivl(A)}$ và $B={_ivl(B)}$. Xét tính đúng sai của các khẳng định sau:"
    return cluster(
        stem,
        items,
        "TH",
        "Dùng trục số: " + "; ".join(f"{lab}={t}" for lab, (t, _) in zip(labels, pairs, strict=True)) + ".",
    )


def t10c1_venn(rng: random.Random) -> Built:
    r = rng.randint(3, 9)
    p = r + rng.randint(5, 14)
    q = r + rng.randint(4, 12)
    total = p + q - r + rng.randint(2, 9)
    stem = (
        f"Một lớp có {total} học sinh, trong đó {p} học sinh thích môn Toán, {q} học sinh thích môn Vật lí và {r} học sinh "
        "thích cả hai môn. Số học sinh không thích môn nào trong hai môn đó là"
    )
    ans = total - (p + q - r)
    return numeric(
        stem,
        str(ans),
        "VD",
        f"Số học sinh thích ít nhất một môn là {p}+{q}-{r} = {p + q - r}; còn lại {total}-{p + q - r} = {ans} học sinh.",
    )


def t10c2_point_in_half_plane(rng: random.Random) -> Built:
    a, b = rng.choice([1, 2, 3]), rng.choice([1, 2, 3, -1, -2])
    c = rng.randint(-2, 6)
    pts = {(rng.randint(-3, 4), rng.randint(-3, 4)) for _ in range(40)}
    inside = [p for p in pts if a * p[0] + b * p[1] <= c]
    outside = [p for p in pts if a * p[0] + b * p[1] > c]
    if len(inside) < 1 or len(outside) < 3:
        raise Retry
    inside_pick = rng.choice(sorted(inside))
    wrong = sorted(outside)[:3]
    stem = f"Cặp số nào sau đây là một nghiệm của bất phương trình ${lin([(a, 'x'), (b, 'y')])}\\le {c}$?"
    sol = (
        "Thay tọa độ vào vế trái: chỉ cặp "
        + pt(*inside_pick)
        + f" cho {a * inside_pick[0] + b * inside_pick[1]} ≤ {c}."
    )
    return single(stem, M(pt(*inside_pick)), [M(pt(*w)) for w in wrong], rng, "NB", sol)


def t10c2_system_points(rng: random.Random) -> Built:
    a, b = rng.choice([1, 2]), rng.choice([1, 2, 3])
    c = rng.randint(6, 12)
    items: list[tuple[str, bool]] = []
    pool = [(x, y) for x in range(-1, 7) for y in range(-1, 7)]
    rng.shuffle(pool)
    ok = lambda p: p[0] >= 0 and p[1] >= 0 and a * p[0] + b * p[1] <= c  # noqa: E731
    good = [p for p in pool if ok(p)][:2]
    bad = [p for p in pool if not ok(p)][:2]
    for p in [*good, *bad]:
        items.append((M(pt(*p)) + " là một nghiệm của hệ.", ok(p)))
    rng.shuffle(items)
    stem = f"Cho hệ bất phương trình $\\begin{{cases}} x\\ge 0 \\\\ y\\ge 0 \\\\ {lin([(a, 'x'), (b, 'y')])}\\le {c} \\end{{cases}}$. Xét tính đúng sai của các khẳng định:"
    return cluster(
        stem, items, "TH", "Thay từng cặp số vào ba bất phương trình của hệ; cặp nào thỏa mãn cả ba là nghiệm."
    )


def t10c2_max_on_polygon(rng: random.Random) -> Built:
    p, s = rng.randint(2, 5), 0
    s = p + rng.randint(2, 5)
    a, b = rng.randint(1, 5), rng.randint(1, 5)
    verts = [(0, 0), (p, 0), (p, s - p), (0, s)]
    vals = [a * x + b * y for x, y in verts]
    grid = [a * x + b * y for x in range(0, p + 1) for y in range(0, s + 1) if x + y <= s]
    assert max(vals) == max(grid)
    stem = (
        f"Trong miền nghiệm của hệ $\\begin{{cases}} x\\ge 0,\\ y\\ge 0 \\\\ x\\le {p} \\\\ x+y\\le {s} \\end{{cases}}$, "
        f"giá trị lớn nhất của biểu thức $F={lin([(a, 'x'), (b, 'y')])}$ là"
    )
    return numeric(
        stem,
        str(max(vals)),
        "VD",
        "Miền nghiệm là tứ giác có các đỉnh "
        + ", ".join(pt(*v) for v in verts)
        + "; so sánh F tại các đỉnh: "
        + ", ".join(map(str, vals))
        + ".",
    )


def t10c2_min_on_region(rng: random.Random) -> Built:
    s = rng.randint(4, 12)
    a, b = rng.sample([1, 2, 3, 4, 5], 2)
    ans = s * min(a, b)
    stem = (
        f"Giá trị nhỏ nhất của biểu thức $F={lin([(a, 'x'), (b, 'y')])}$ trên miền nghiệm của hệ "
        f"$\\begin{{cases}} x\\ge 0,\\ y\\ge 0 \\\\ x+y\\ge {s} \\end{{cases}}$ là"
    )
    sol = f"Giá trị nhỏ nhất đạt tại một trong hai đỉnh ({s};0), (0;{s}): F = {a * s} hoặc {b * s}; nhỏ nhất là {ans}."
    return single(
        stem,
        str(ans),
        [str(a * s), str(b * s) if b * s != ans else str(a * b), str(a * s + b * s), str(s), str(ans + s)],
        rng,
        "VD",
        sol,
    )


def t10c3_cosine_rule(rng: random.Random) -> Built:
    angle = rng.choice([60, 120])
    sign = -1 if angle == 60 else 1
    cands = [
        (b, c)
        for b in range(2, 13)
        for c in range(2, 13)
        if math.isqrt(b * b + c * c + sign * b * c) ** 2 == b * b + c * c + sign * b * c and b != c
    ]
    b, c = rng.choice(cands)
    a2 = b * b + c * c + sign * b * c
    a = math.isqrt(a2)
    stem = f"Cho tam giác $ABC$ có $AB={b}$, $AC={c}$ và $\\widehat{{BAC}}={angle}^\\circ$. Độ dài cạnh $BC$ bằng"
    sol = f"Định lí côsin: BC² = {b}²+{c}²-2·{b}·{c}·cos{angle}° = {a2}, nên BC = {a}."
    return single(stem, str(a), [str(b + c), str(abs(b - c)), surd(b * b + c * c), str(a + 1)], rng, "TH", sol)


def t10c3_area_sine(rng: random.Random) -> Built:
    b, c = rng.randint(3, 12), rng.randint(3, 12)
    angle = rng.choice([30, 150, 60, 120])
    half = angle in (30, 150)
    coef = F(b * c, 4)
    ans = tex(coef) if half else with_root(coef, 3)
    wrong = [
        tex(F(b * c, 2)) if half else with_root(F(b * c, 2), 3),
        with_root(coef, 3) if half else tex(coef),
        tex(F(b * c, 4) * 2) if half else with_root(F(b * c, 8), 3),
        tex(b * c),
    ]
    stem = f"Tam giác $ABC$ có $AB={b}$, $AC={c}$, $\\widehat{{BAC}}={angle}^\\circ$. Diện tích tam giác $ABC$ bằng"
    sol = f"S = ½·AB·AC·sin A = ½·{b}·{c}·sin {angle}° = {ans.replace(chr(92), '')}."
    return single(stem, M(ans), [M(w) for w in wrong], rng, "TH", sol)


HERON = [(3, 4, 5), (5, 12, 13), (13, 14, 15), (9, 10, 17), (7, 15, 20), (6, 25, 29), (8, 15, 17)]


def _heron(a: int, b: int, c: int) -> F:
    p2 = a + b + c
    s2 = p2 * (p2 - 2 * a) * (p2 - 2 * b) * (p2 - 2 * c)  # (16 S^2)
    root = math.isqrt(s2)
    assert root * root == s2
    return F(root, 4)


def t10c3_heron_area(rng: random.Random) -> Built:
    a, b, c = rng.choice(HERON)
    s = _heron(a, b, c)
    p = F(a + b + c, 2)
    assert s == F(
        sp.sqrt(
            sp.Rational(a + b + c, 2)
            * (sp.Rational(a + b + c, 2) - a)
            * (sp.Rational(a + b + c, 2) - b)
            * (sp.Rational(a + b + c, 2) - c)
        )
    )
    stem = f"Tam giác $ABC$ có ba cạnh $BC={a}$, $CA={b}$, $AB={c}$. Diện tích của tam giác bằng bao nhiêu?"
    return numeric(
        stem,
        tex(s) if s.denominator == 1 else dec(s),
        "TH",
        f"Công thức Heron với p = {tex(p)}: S = √(p(p-a)(p-b)(p-c)) = {tex(s)}.",
    )


def t10c3_heron_statements(rng: random.Random) -> Built:
    a, b, c = rng.choice(HERON)
    s = _heron(a, b, c)
    p = F(a + b + c, 2)
    r = s / p
    big = R = F(a * b * c) / (4 * s)
    right = sorted((a, b, c))[0] ** 2 + sorted((a, b, c))[1] ** 2 == sorted((a, b, c))[2] ** 2
    items = [
        (M(f"S={tex(s)}"), True) if rng.random() < 0.5 else (M(f"S={tex(s + 1)}"), False),
        (M(f"r={tex(r)}"), True) if rng.random() < 0.5 else (M(f"r={tex(r * 2)}"), False),
        (M(f"R={tex(big)}"), True) if rng.random() < 0.5 else (M(f"R={tex(big + 1)}"), False),
        ("Tam giác " + ("là" if rng.random() < 0.5 else "không là") + " tam giác vuông.", None),  # type: ignore[list-item]
    ]
    claim_right = items[3][0].startswith("Tam giác là")
    items[3] = (items[3][0], claim_right == right)
    stem = f"Tam giác $ABC$ có ba cạnh $a={a}$, $b={b}$, $c={c}$; gọi $r$, $R$ lần lượt là bán kính đường tròn nội tiếp, ngoại tiếp. Xét tính đúng sai:"
    return cluster(stem, items, "VD", f"p={tex(p)}, S={tex(s)} (Heron), r=S/p={tex(r)}, R=abc/(4S)={tex(R)}.")


def t10c4_parallelogram(rng: random.Random) -> Built:
    A = (rng.randint(-3, 3), rng.randint(-3, 3))
    B = (A[0] + rng.randint(2, 5), A[1] + rng.randint(-2, 2))
    C = (B[0] + rng.randint(-2, 2), B[1] + rng.randint(2, 5))
    D = (A[0] + C[0] - B[0], A[1] + C[1] - B[1])
    assert (B[0] - A[0], B[1] - A[1]) == (C[0] - D[0], C[1] - D[1])
    stem = f"Trong mặt phẳng $Oxy$ cho $A{pt(*A)}$, $B{pt(*B)}$, $C{pt(*C)}$. Tọa độ điểm $D$ để $ABCD$ là hình bình hành là"
    wrong = [
        pt(A[0] + B[0] - C[0], A[1] + B[1] - C[1]),
        pt(B[0] + C[0] - A[0], B[1] + C[1] - A[1]),
        pt(D[0] + 1, D[1]),
        pt(-D[0], -D[1]),
    ]
    return single(
        stem,
        M(pt(*D)),
        [M(w) for w in wrong],
        rng,
        "TH",
        "ABCD là hình bình hành khi vectơ AB = vectơ DC, suy ra D = A + C - B = " + pt(*D) + ".",
    )


def t10c4_dot(rng: random.Random) -> Built:
    a = (rng.randint(-4, 5), rng.randint(-4, 5))
    b = (rng.randint(-4, 5), rng.randint(-4, 5))
    ans = a[0] * b[0] + a[1] * b[1]
    stem = (
        f"Cho hai vectơ $\\vec{{a}}={pt(*a)}$ và $\\vec{{b}}={pt(*b)}$. Tích vô hướng $\\vec{{a}}\\cdot\\vec{{b}}$ bằng"
    )
    wrong = [
        str(a[0] * b[1] + a[1] * b[0]),
        str(a[0] + b[0] + a[1] + b[1]),
        str(a[0] * b[0] - a[1] * b[1]),
        str(-ans),
        str(ans + 1),
    ]
    return single(stem, str(ans), wrong, rng, "NB", f"a·b = {a[0]}·{b[0]} + {a[1]}·{b[1]} = {ans}.")


def t10c4_sum_norm(rng: random.Random) -> Built:
    k = rng.randint(1, 4)
    s = (3 * k, 4 * k) if rng.random() < 0.5 else (4 * k, 3 * k)
    a = (rng.randint(-5, 5), rng.randint(-5, 5))
    b = (s[0] - a[0], s[1] - a[1])
    assert math.hypot(a[0] + b[0], a[1] + b[1]) == 5 * k
    stem = f"Cho $\\vec{{a}}={pt(*a)}$ và $\\vec{{b}}={pt(*b)}$. Độ dài của vectơ $\\vec{{a}}+\\vec{{b}}$ bằng"
    return numeric(stem, str(5 * k), "TH", f"a+b = {pt(*s)}, nên |a+b| = √({s[0]}²+{s[1]}²) = {5 * k}.")


def t10c4_vectors_statements(rng: random.Random) -> Built:
    a = (rng.randint(-4, 4), rng.randint(1, 4))
    b = (rng.randint(-4, 4), rng.randint(-4, 4))
    ssum = (a[0] + b[0], a[1] + b[1])
    dot = a[0] * b[0] + a[1] * b[1]
    items = mixed(rng, [
        (M(f"\\vec{{a}}+\\vec{{b}}={pt(*ssum)}"), M(f"\\vec{{a}}+\\vec{{b}}={pt(ssum[0] + 1, ssum[1])}")),
        (M(f"\\vec{{a}}-\\vec{{b}}={pt(a[0] - b[0], a[1] - b[1])}"), M(f"\\vec{{a}}-\\vec{{b}}={pt(b[0] - a[0], b[1] - a[1])}")),
        (M(f"\\vec{{a}}\\cdot\\vec{{b}}={dot}"), M(f"\\vec{{a}}\\cdot\\vec{{b}}={dot + 2}")),
        (M(f"|\\vec{{a}}|={surd(a[0] ** 2 + a[1] ** 2)}"), M(f"|\\vec{{a}}|={surd(a[0] ** 2 + a[1] ** 2 + 1)}")),
    ])  # fmt: skip
    if len({t for _, t in items}) < 2:
        raise Retry
    stem = f"Cho $\\vec{{a}}={pt(*a)}$ và $\\vec{{b}}={pt(*b)}$. Xét tính đúng sai của các khẳng định:"
    return cluster(
        stem, items, "TH", "Tính theo tọa độ: tổng, hiệu, tích vô hướng a·b = x₁x₂ + y₁y₂ và |a| = √(x²+y²)."
    )


def _dataset(rng: random.Random, n: int = 8) -> list[int]:
    for _ in range(200):
        data = [rng.randint(2, 14) for _ in range(n)]
        if sum(data) % n == 0 and len(set(data)) > 4:
            return data
    raise Retry


def _median(v: Sequence[int | F]) -> F:
    s = sorted(v)
    m = len(s)
    return F(s[m // 2]) if m % 2 else F(s[m // 2 - 1] + s[m // 2], 2)


def t10c5_mean(rng: random.Random) -> Built:
    data = _dataset(rng)
    mean = F(sum(data), len(data))
    stem = f"Số liệu về số bài tập làm được của {len(data)} học sinh: {', '.join(map(str, data))}. Số trung bình của mẫu số liệu là"
    return single(
        stem,
        tex(mean),
        nums(mean, tex, [F(sum(data), len(data) + 1), F(max(data) + min(data), 2)]),
        rng,
        "NB",
        f"x̄ = ({' + '.join(map(str, data))})/{len(data)} = {tex(mean)}.",
    )


def t10c5_median(rng: random.Random) -> Built:
    n = rng.choice([7, 8, 9, 10])
    data = [rng.randint(1, 20) for _ in range(n)]
    med = _median(data)
    stem = f"Cho mẫu số liệu: {', '.join(map(str, data))}. Số trung vị của mẫu số liệu này là"
    fm = lambda v: dec(v) if F(v).denominator != 1 else str(F(v).numerator)  # noqa: E731
    wrong = [
        fm(F(sum(data), n)) if F(sum(data), n).denominator in (1, 2, 5, 10) else fm(med + 1),
        fm(sorted(data)[n // 2] + 1),
        fm(F(max(data) - min(data))),
        fm(med + 2),
    ]
    return single(
        stem,
        fm(med),
        wrong,
        rng,
        "NB",
        f"Sắp xếp tăng dần: {', '.join(map(str, sorted(data)))}; trung vị là {fm(med)}.",
    )


def t10c5_iqr(rng: random.Random) -> Built:
    data = [rng.randint(1, 30) for _ in range(8)]
    s = sorted(data)
    q1, q3 = _median(s[:4]), _median(s[4:])
    stem = f"Cho mẫu số liệu: {', '.join(map(str, data))}. Khoảng tứ phân vị của mẫu số liệu là"
    return numeric(
        stem,
        dec(q3 - q1),
        "TH",
        f"Sắp xếp: {', '.join(map(str, s))}; Q₁ = {dec(q1)}, Q₃ = {dec(q3)}; ΔQ = Q₃ - Q₁ = {dec(q3 - q1)}.",
    )


def t10c5_statements(rng: random.Random) -> Built:
    data = _dataset(rng)
    mean, med, rng_ = F(sum(data), len(data)), _median(data), max(data) - min(data)
    mode = max(set(data), key=lambda v: (data.count(v), -v))
    items = mixed(rng, [
        (f"Số trung bình bằng {tex(mean)}.", f"Số trung bình bằng {tex(mean + 1)}."),
        (f"Số trung vị bằng {dec(med)}.", f"Số trung vị bằng {dec(med + F(1, 2))}."),
        (f"Khoảng biến thiên bằng {rng_}.", f"Khoảng biến thiên bằng {rng_ + 1}."),
        (f"Giá trị lớn nhất là {max(data)}.", f"Giá trị lớn nhất là {max(data) - 1}."),
    ])  # fmt: skip
    del mode
    stem = f"Cho mẫu số liệu: {', '.join(map(str, data))}. Xét tính đúng sai của các khẳng định:"
    return cluster(stem, items, "TH", f"x̄={tex(mean)}, trung vị={dec(med)}, khoảng biến thiên={rng_}, max={max(data)}.")


def t10c6_vertex(rng: random.Random) -> Built:
    a = rng.choice([1, 2, -1, -2])
    h, k = rng.randint(-3, 4), rng.randint(-5, 5)
    b, c = -2 * a * h, a * h * h + k
    assert F(-b, 2 * a) == h and a * h * h + b * h + c == k
    stem = f"Đỉnh của parabol $y={poly([a, b, c])}$ có tọa độ là"
    wrong = [pt(-h, k), pt(h, -k), pt(k, h), pt(h, c)]
    return single(
        stem, M(pt(h, k)), [M(w) for w in wrong], rng, "TH", f"Hoành độ đỉnh x = -b/(2a) = {h}; tung độ y({h}) = {k}."
    )


def t10c6_extreme_value(rng: random.Random) -> Built:
    a = rng.choice([1, 2, 3, -1, -2])
    h, k = rng.randint(-3, 4), rng.randint(-6, 6)
    b, c = -2 * a * h, a * h * h + k
    word = "nhỏ nhất" if a > 0 else "lớn nhất"
    stem = f"Giá trị {word} của hàm số $y={poly([a, b, c])}$ trên $\\mathbb{{R}}$ là"
    return numeric(
        stem,
        str(k),
        "TH",
        f"Hệ số a = {a} {'>' if a > 0 else '<'} 0 nên hàm số đạt {word} tại đỉnh x = {h}, giá trị {k}.",
    )


def t10c6_domain(rng: random.Random) -> Built:
    k = rng.randint(-4, 5)
    m = rng.randint(1, 3)
    stem = f"Tập xác định của hàm số $y=\\sqrt{{{lin([(m, 'x'), (-m * k, '')])}}}$ là"
    ans = f"[{k};+\\infty)"
    wrong = [f"({k};+\\infty)", f"(-\\infty;{k}]", f"\\mathbb{{R}}\\setminus\\{{{k}\\}}", f"[{-k};+\\infty)"]
    return single(
        stem, M(ans), [M(w) for w in wrong], rng, "NB", f"Điều kiện {lin([(m, 'x'), (-m * k, '')])} ≥ 0 ⇔ x ≥ {k}."
    )


def t10c6_parabola_statements(rng: random.Random) -> Built:
    a = rng.choice([1, 2, -1, -2, 3])
    h, k = rng.randint(-3, 3), rng.randint(-4, 4)
    b, c = -2 * a * h, a * h * h + k
    inc = f"đồng biến trên $({h};+\\infty)$" if a > 0 else f"nghịch biến trên $({h};+\\infty)$"
    dec_ = f"nghịch biến trên $({h};+\\infty)$" if a > 0 else f"đồng biến trên $({h};+\\infty)$"
    items = mixed(rng, [
        (M(f"x={h}") + " là trục đối xứng của parabol.", M(f"x={-h if h else 1}") + " là trục đối xứng của parabol."),
        ("Parabol cắt trục tung tại điểm " + M(pt(0, c)) + ".", "Parabol cắt trục tung tại điểm " + M(pt(0, c + 1)) + "."),
        ("Hàm số " + inc + ".", "Hàm số " + dec_ + "."),
        ("Đỉnh của parabol là " + M(pt(h, k)) + ".", "Đỉnh của parabol là " + M(pt(h, k + 1)) + "."),
    ])  # fmt: skip
    stem = f"Cho hàm số $y={poly([a, b, c])}$ có đồ thị là parabol $(P)$. Xét tính đúng sai của các khẳng định:"
    return cluster(stem, items, "TH", f"Đỉnh {pt(h, k)}, trục đối xứng x = {h}, a = {a}, giao Oy tại {pt(0, c)}.")


def t10c7_distance(rng: random.Random) -> Built:
    a, b, den = rng.choice([(3, 4, 5), (4, 3, 5), (5, 12, 13), (12, 5, 13), (8, 15, 17)])
    a, b = a * rng.choice([1, -1]), b * rng.choice([1, -1])
    c = rng.randint(-6, 6)
    x0, y0 = rng.randint(-4, 5), rng.randint(-4, 5)
    num = abs(a * x0 + b * y0 + c)
    d = F(num, den)
    assert math.isclose(float(d), abs(a * x0 + b * y0 + c) / math.hypot(a, b))
    stem = f"Khoảng cách từ điểm $M{pt(x0, y0)}$ đến đường thẳng $\\Delta: {lin([(a, 'x'), (b, 'y'), (c, '')])}=0$ bằng"
    return single(
        stem,
        M(tex(d)),
        [
            M(tex(F(num, 1) if num else F(1))),
            M(tex(F(num, den * den))) if num else M("2"),
            M(tex(F(num + 1, den))),
            M(tex(F(num, den) * 2 + 1)),
        ],
        rng,
        "TH",
        f"d = |{a}·{x0}+{b}·{y0}+{c}|/√({a}²+{b}²) = {num}/{den}.",
    )


def t10c7_circle_radius(rng: random.Random) -> Built:
    a, b = rng.randint(-4, 5), rng.randint(-4, 5)
    r = rng.randint(2, 7)
    c = a * a + b * b - r * r
    stem = (
        f"Đường tròn $(C): {lin([(1, 'x^2'), (1, 'y^2'), (-2 * a, 'x'), (-2 * b, 'y'), (c, '')])}=0$ có bán kính bằng"
    )
    return numeric(stem, str(r), "TH", f"Tâm I({a};{b}); R = √(a²+b²-c) = √({a * a}+{b * b}-({c})) = {r}.")


def t10c7_circle_equation(rng: random.Random) -> Built:
    a, b = rng.randint(-4, 5), rng.randint(-4, 5)
    r = rng.randint(2, 6)
    stem = f"Phương trình đường tròn có tâm $I{pt(a, b)}$ và bán kính $R={r}$ là"
    sq = lambda t, v: f"(x{'+' if t < 0 else '-'}{abs(t)})^2" if t else "x^2"  # noqa: E731
    sy = lambda t: f"(y{'+' if t < 0 else '-'}{abs(t)})^2" if t else "y^2"  # noqa: E731
    ans = f"{sq(a, 0)}+{sy(b)}={r * r}"
    wrong = [
        f"{sq(-a, 0)}+{sy(-b)}={r * r}" if (a or b) else f"{sq(a, 0)}+{sy(b)}={r}",
        f"{sq(a, 0)}+{sy(b)}={r}",
        f"{sq(a, 0)}+{sy(-b)}={r * r}" if b else f"{sq(-a, 0)}+{sy(b)}={r * r}",
        f"{sq(a, 0)}-{sy(b)}={r * r}",
    ]
    return single(
        stem,
        M(ans),
        [M(w) for w in wrong],
        rng,
        "NB",
        "Phương trình đường tròn tâm I(a;b), bán kính R: (x-a)²+(y-b)² = R².",
    )


def t10c7_line_statements(rng: random.Random) -> Built:
    a, b = rng.choice([(1, 2), (2, 1), (3, -1), (1, -2), (2, 3)])
    x0, y0 = rng.randint(-3, 4), rng.randint(-3, 4)
    c = -(a * x0 + b * y0)
    on = (x0 + b, y0 - a)  # direction vector (b,-a): stays on the line
    off = (x0 + a, y0 + b)
    items = [
        (M(f"A{pt(x0, y0)}") + " thuộc đường thẳng " + M("d") + ".", a * x0 + b * y0 + c == 0),
        (M(f"B{pt(*on)}") + " thuộc đường thẳng " + M("d") + ".", a * on[0] + b * on[1] + c == 0),
        (M(f"C{pt(*off)}") + " thuộc đường thẳng " + M("d") + ".", a * off[0] + b * off[1] + c == 0),
        (f"Vectơ {M(f'\\vec{{n}}={pt(a, b)}')} là một vectơ pháp tuyến của " + M("d") + ".", True),
    ]
    stem = f"Cho đường thẳng $d: {lin([(a, 'x'), (b, 'y'), (c, '')])}=0$. Xét tính đúng sai của các khẳng định:"
    return cluster(stem, items, "TH", "Thay tọa độ điểm vào phương trình d; vectơ pháp tuyến là hệ số của x và y.")


def t10c8_arrangement(rng: random.Random) -> Built:
    n, k = rng.randint(6, 10), rng.randint(2, 3)
    ans = math.perm(n, k)
    stem = (
        f"Từ {n} học sinh, có bao nhiêu cách chọn và xếp {k} học sinh vào {k} vị trí khác nhau (có phân biệt thứ tự)?"
    )
    return single(
        stem,
        str(ans),
        [str(math.comb(n, k)), str(n**k), str(n * k), str(ans + n)],
        rng,
        "TH",
        f"Số chỉnh hợp chập {k} của {n}: A({n},{k}) = {ans}.",
    )


def t10c8_permutation(rng: random.Random) -> Built:
    n = rng.choice([5, 6])
    stem = f"Có bao nhiêu cách xếp {n} bạn học sinh thành một hàng dọc?"
    return numeric(stem, str(math.factorial(n)), "NB", f"Số hoán vị của {n} phần tử là {n}! = {math.factorial(n)}.")


def t10c8_probability(rng: random.Random) -> Built:
    r, g = rng.randint(3, 6), rng.randint(3, 6)
    total = r + g
    fav = math.comb(r, 2) + math.comb(g, 2)
    p = F(fav, math.comb(total, 2))
    stem = f"Một hộp chứa {r} viên bi đỏ và {g} viên bi xanh có cùng kích thước. Lấy ngẫu nhiên đồng thời 2 viên bi. Xác suất để hai viên bi cùng màu là"
    wrong = [
        tex(F(r * g, math.comb(total, 2))),
        tex(F(math.comb(r, 2), math.comb(total, 2))),
        tex(F(fav, total * total)),
        tex(1 - p + F(1, 10)),
    ]
    return single(
        stem,
        M(tex(p)),
        [M(w) for w in wrong],
        rng,
        "VD",
        f"Số cách lấy 2 viên bất kì C({total},2) = {math.comb(total, 2)}; cùng màu: C({r},2)+C({g},2) = {fav}. P = {tex(p)}.",
    )


def t10c8_comb_statements(rng: random.Random) -> Built:
    n = rng.randint(6, 9)
    k = rng.randint(2, 3)
    items = mixed(rng, [
        (M(f"C_{{{n}}}^{{{k}}}={math.comb(n, k)}"), M(f"C_{{{n}}}^{{{k}}}={math.perm(n, k)}")),
        (M(f"A_{{{n}}}^{{{k}}}={math.perm(n, k)}"), M(f"A_{{{n}}}^{{{k}}}={math.comb(n, k)}")),
        (M(f"C_{{{n}}}^{{{k}}}=C_{{{n}}}^{{{n - k}}}"), M(f"C_{{{n}}}^{{{k}}}=C_{{{n}}}^{{{k + 1}}}")),
        (M(f"{n}!={math.factorial(n)}"), M(f"{n}!={math.factorial(n) - 1}")),
    ])  # fmt: skip
    stem = "Xét tính đúng sai của các khẳng định sau:"
    return cluster(
        stem,
        items,
        "TH",
        f"C({n},{k}) = {math.comb(n, k)}, A({n},{k}) = {math.perm(n, k)}, C(n,k) = C(n,n-k), {n}! = {math.factorial(n)}.",
    )


# =====================================================================================================================
# TOÁN 11
# =====================================================================================================================


def t11c1_solution_count(rng: random.Random) -> Built:
    fn = rng.choice([("sin", sp.sin), ("cos", sp.cos)])
    value = rng.choice(
        [
            sp.Integer(0),
            sp.Rational(1, 2),
            -sp.Rational(1, 2),
            sp.Integer(1),
            -sp.Integer(1),
            sp.sqrt(2) / 2,
            -sp.sqrt(2) / 2,
            sp.sqrt(3) / 2,
        ]
    )
    sols = sp.solveset(fn[1](x_) - value, x_, sp.Interval(0, 2 * sp.pi))
    n = len(sols)
    stem = f"Số nghiệm của phương trình $\\{fn[0]}\\,x={sp.latex(value)}$ trên đoạn $[0;2\\pi]$ là"
    return single(
        stem,
        str(n),
        [str(v) for v in (0, 1, 2, 3, 4) if v != n],
        rng,
        "TH",
        f"Dựa vào đường tròn lượng giác, phương trình có {n} nghiệm trên [0; 2π].",
    )


def t11c1_period(rng: random.Random) -> Built:
    name = rng.choice(["sin", "cos", "tan", "cot"])
    k = rng.choice([2, 3, 4, 5])
    t = F(2, k) if name in ("sin", "cos") else F(1, k)
    stem = f"Chu kì tuần hoàn của hàm số $y=\\{name}\\,{k}x$ là"
    wrong = [
        pi_tex(F(2) if name in ("tan", "cot") else F(1)),
        pi_tex(t * k),
        pi_tex(F(2, 1) * k),
        pi_tex(t * 2 if name in ("tan", "cot") else t / 2),
    ]
    return single(
        stem,
        M(pi_tex(t)),
        [M(w) for w in wrong],
        rng,
        "TH",
        f"Hàm {name}(ax) tuần hoàn với chu kì {'2π' if name in ('sin', 'cos') else 'π'}/{k}.",
    )


def t11c1_max(rng: random.Random) -> Built:
    a = rng.choice([1, 2, 3, 4, -2, -3])
    b = rng.randint(-4, 5)
    fn = rng.choice(["sin", "cos"])
    stem = f"Giá trị lớn nhất của hàm số $y={lin([(a, '\\' + fn + chr(32) + 'x'), (b, '')])}$ là"
    return numeric(
        stem, str(abs(a) + b), "TH", f"Vì -1 ≤ {fn} x ≤ 1 nên giá trị lớn nhất là |{a}| + {b} = {abs(a) + b}."
    )


def t11c1_identities(rng: random.Random) -> Built:
    p, q, h = rng.choice([(3, 4, 5), (5, 12, 13), (8, 15, 17), (7, 24, 25)])
    s, c = F(p, h), F(q, h)
    assert s * s + c * c == 1
    items = mixed(rng, [
        (M(f"\\cos\\alpha={tex(c)}"), M(f"\\cos\\alpha={tex(s)}")),
        (M(f"\\sin 2\\alpha={tex(2 * s * c)}"), M(f"\\sin 2\\alpha={tex(2 * s)}")),
        (M(f"\\cos 2\\alpha={tex(c * c - s * s)}"), M(f"\\cos 2\\alpha={tex(s * s - c * c)}")),
        (M(f"\\tan\\alpha={tex(s / c)}"), M(f"\\tan\\alpha={tex(c / s)}")),
    ])  # fmt: skip
    stem = f"Cho góc $\\alpha$ với $0<\\alpha<\\dfrac{{\\pi}}{{2}}$ và $\\sin\\alpha={tex(s)}$. Xét tính đúng sai của các khẳng định:"
    return cluster(
        stem,
        items,
        "TH",
        f"cos α = √(1-sin²α) = {tex(c)}; sin 2α = 2 sin α cos α; cos 2α = cos²α - sin²α; tan α = sin α / cos α.",
    )


def t11c2_arith_term(rng: random.Random) -> Built:
    u1, d, k = rng.randint(-5, 9), rng.choice([2, 3, 4, -2, -3, 5]), rng.randint(8, 25)
    ans = u1 + (k - 1) * d
    stem = f"Cho cấp số cộng $(u_n)$ có $u_1={u1}$ và công sai $d={d}$. Số hạng $u_{{{k}}}$ bằng"
    return single(
        stem,
        str(ans),
        [str(u1 + k * d), str(u1 + (k - 2) * d), str(u1 * d + k), str(ans + d)],
        rng,
        "NB",
        f"u_n = u₁ + (n-1)d nên u_{k} = {u1} + {k - 1}·({d}) = {ans}.",
    )


def t11c2_arith_sum(rng: random.Random) -> Built:
    u1, d, n = rng.randint(1, 9), rng.randint(1, 5), rng.randint(6, 15)
    s = sum(u1 + i * d for i in range(n))
    assert s == n * (2 * u1 + (n - 1) * d) // 2
    stem = f"Cho cấp số cộng $(u_n)$ có $u_1={u1}$ và công sai $d={d}$. Tổng $S_{{{n}}}$ của {n} số hạng đầu tiên bằng"
    return numeric(stem, str(s), "TH", f"S_n = n(2u₁ + (n-1)d)/2 = {n}·({2 * u1} + {(n - 1) * d})/2 = {s}.")


def t11c2_geo_sum(rng: random.Random) -> Built:
    u1, q, n = rng.choice([1, 2, 3, 5]), rng.choice([2, 3, -2]), rng.randint(4, 6)
    s = u1 * (q**n - 1) // (q - 1)
    assert s == sum(u1 * q**i for i in range(n))
    stem = f"Cho cấp số nhân $(u_n)$ có $u_1={u1}$ và công bội $q={q}$. Tổng của {n} số hạng đầu tiên bằng"
    return single(
        stem,
        str(s),
        [str(u1 * q**n), str(u1 * (q**n + 1) // (q + 1)), str(s + u1), str(u1 * q ** (n - 1))],
        rng,
        "TH",
        f"S_n = u₁(qⁿ - 1)/(q - 1) = {u1}·({q}^{n} - 1)/({q} - 1) = {s}.",
    )


def t11c2_sequence_statements(rng: random.Random) -> Built:
    p, r, k = rng.choice([2, 3, 4, -2, -3, 5]), rng.randint(-4, 6), rng.randint(5, 12)
    uk = p * k + r
    sk = sum(p * i + r for i in range(1, k + 1))
    inc = p > 0
    items = mixed(rng, [
        ("Dãy số " + M("(u_n)") + f" là cấp số cộng với công sai {M(f'd={p}')}.", "Dãy số " + M("(u_n)") + f" là cấp số cộng với công sai {M(f'd={p + 1}')}."),
        (M(f"u_{{{k}}}={uk}"), M(f"u_{{{k}}}={uk + p}")),
        (M(f"S_{{{k}}}={sk}"), M(f"S_{{{k}}}={sk + k}")),
        ("Dãy số " + ("tăng." if inc else "giảm."), "Dãy số " + ("giảm." if inc else "tăng.")),
    ])  # fmt: skip
    stem = f"Cho dãy số $(u_n)$ với $u_n={lin([(p, 'n'), (r, '')])}$. Xét tính đúng sai của các khẳng định:"
    return cluster(stem, items, "TH", f"u_(n+1) - u_n = {p} không đổi; u_{k} = {uk}; S_{k} = {sk}.")


def _grouped(rng: random.Random) -> tuple[list[tuple[int, int]], list[int]]:
    w = rng.choice([10, 20])
    lo0 = rng.choice([0, 10, 20]) if w == 10 else rng.choice([0, 20, 40])
    k = rng.choice([4, 5])
    classes = [(lo0 + i * w, lo0 + (i + 1) * w) for i in range(k)]
    for _ in range(300):
        freqs = [rng.randint(2, 12) for _ in range(k)]
        if sum(freqs) in (20, 25, 40, 50):
            return classes, freqs
    raise Retry


def _gtext(classes: Sequence[tuple[int, int]], freqs: Sequence[int]) -> str:
    cl = ", ".join(f"$[{lo};{hi})$" for lo, hi in classes)
    return f"các nhóm {cl} có tần số lần lượt là {', '.join(map(str, freqs))}"


def t11c3_grouped_mean(rng: random.Random) -> Built:
    classes, freqs = _grouped(rng)
    n = sum(freqs)
    mids = [F(lo + hi, 2) for lo, hi in classes]
    mean = sum(f * m for f, m in zip(freqs, mids, strict=True)) / n
    stem = f"Thời gian tập thể dục (phút) của một nhóm học sinh được ghi lại: {_gtext(classes, freqs)}. Số trung bình của mẫu số liệu ghép nhóm là"
    lows = sum(f * lo for f, (lo, _) in zip(freqs, classes, strict=True)) / n
    ups = sum(f * hi for f, (_, hi) in zip(freqs, classes, strict=True)) / n
    return single(
        stem,
        dec(mean),
        [dec(lows), dec(ups), dec(sum(mids) / len(mids)), dec(mean + 1)],
        rng,
        "TH",
        f"Dùng giá trị đại diện của mỗi nhóm: x̄ = Σ fᵢmᵢ / n = {dec(mean)}.",
    )


def t11c3_grouped_median(rng: random.Random) -> Built:
    classes, freqs = _grouped(rng)
    n = sum(freqs)
    cum, c = [], 0
    for f in freqs:
        c += f
        cum.append(c)
    m = next(i for i, cu in enumerate(cum) if cu >= F(n, 2))
    before = cum[m - 1] if m else 0
    w = classes[m][1] - classes[m][0]
    med = classes[m][0] + (F(n, 2) - before) / freqs[m] * w
    stem = f"Thời gian chạy (giây) của một nhóm học sinh: {_gtext(classes, freqs)}. Trung vị của mẫu số liệu ghép nhóm (làm tròn đến hàng phần mười) là"
    wrong = [
        round_dec(F(classes[m][0]), 1),
        round_dec(F(classes[m][0] + classes[m][1], 2), 1),
        round_dec(med + 1, 1),
        round_dec(classes[m][0] + F(n, 2) / freqs[m] * w, 1),
    ]
    return single(
        stem,
        round_dec(med, 1),
        wrong,
        rng,
        "VD",
        f"n = {n}; nhóm chứa trung vị là [{classes[m][0]};{classes[m][1]}); Me = u + (n/2 - C)/f · w = {round_dec(med, 1)}.",
    )


def t11c3_cumulative(rng: random.Random) -> Built:
    classes, freqs = _grouped(rng)
    j = rng.randint(1, len(classes) - 1)
    ans = sum(freqs[:j])
    stem = f"Quãng đường đi học (km) của một nhóm học sinh: {_gtext(classes, freqs)}. Có bao nhiêu học sinh đi học với quãng đường dưới {classes[j - 1][1]} km?"
    return numeric(
        stem,
        str(ans),
        "NB",
        f"Cộng các tần số của các nhóm đứng trước mốc {classes[j - 1][1]}: {' + '.join(map(str, freqs[:j]))} = {ans}.",
    )


def t11c3_grouped_statements(rng: random.Random) -> Built:
    classes, freqs = _grouped(rng)
    n = sum(freqs)
    mids = [F(lo + hi, 2) for lo, hi in classes]
    mean = sum(f * m for f, m in zip(freqs, mids, strict=True)) / n
    j = rng.randrange(len(classes))
    modal = max(range(len(freqs)), key=lambda i: (freqs[i], -i))
    items = mixed(rng, [
        (f"Cỡ mẫu bằng {n}.", f"Cỡ mẫu bằng {n + 1}."),
        (f"Giá trị đại diện của nhóm {M(f'[{classes[j][0]};{classes[j][1]})')} là {dec(mids[j])}.", f"Giá trị đại diện của nhóm {M(f'[{classes[j][0]};{classes[j][1]})')} là {dec(mids[j] + 1)}."),
        (f"Nhóm có tần số lớn nhất là {M(f'[{classes[modal][0]};{classes[modal][1]})')}.", f"Nhóm có tần số lớn nhất là {M(f'[{classes[(modal + 1) % len(classes)][0]};{classes[(modal + 1) % len(classes)][1]})')}."),
        (f"Số trung bình của mẫu số liệu là {dec(mean)}.", f"Số trung bình của mẫu số liệu là {dec(mean + 2)}."),
    ])  # fmt: skip
    if len({freqs.count(f) for f in [freqs[modal]]} - {1}):
        raise Retry  # two groups share the largest frequency: "the" group is ambiguous
    stem = f"Cho mẫu số liệu ghép nhóm: {_gtext(classes, freqs)}. Xét tính đúng sai của các khẳng định:"
    return cluster(stem, items, "TH", f"n = {n}; giá trị đại diện = trung điểm nhóm; x̄ = {dec(mean)}.")


def t11c4_prism_edges(rng: random.Random) -> Built:
    n = rng.randint(4, 9)
    stem = f"Hình lăng trụ có đáy là đa giác {n} cạnh có tất cả bao nhiêu cạnh?"
    return single(
        stem,
        str(3 * n),
        [str(2 * n), str(n + 2), str(3 * n - 1), str(4 * n)],
        rng,
        "NB",
        f"Lăng trụ n-giác có 3n cạnh: 3·{n} = {3 * n}.",
    )


def t11c4_euler(rng: random.Random) -> Built:
    f = rng.randint(5, 9)
    v = rng.randint(7, 14)
    e = v + f - 2
    if 2 * e < 3 * v or 2 * e < 3 * f or e > 3 * v - 6 or e > 3 * f - 6:
        raise Retry  # no convex polyhedron has these numbers (every vertex and face has at least three edges)
    stem = f"Một hình đa diện lồi có {v} đỉnh và {f} mặt. Số cạnh của hình đa diện đó là"
    return single(
        stem,
        str(e),
        [str(v + f), str(v + f - 1), str(v * f // 2), str(e + 1)],
        rng,
        "TH",
        f"Hệ thức Euler: Đ - C + M = 2 nên C = {v} + {f} - 2 = {e}.",
    )


def t11c4_midpoints(rng: random.Random) -> Built:
    ac, bd = rng.randint(3, 12), rng.randint(3, 12)
    stem = f"Cho tứ diện $ABCD$ có $AC={ac}$, $BD={bd}$. Gọi $M, N, P, Q$ lần lượt là trung điểm của $AB, BC, CD, DA$. Chu vi của tứ giác $MNPQ$ bằng"
    return numeric(
        stem, str(ac + bd), "VD", f"MN = PQ = AC/2 và NP = QM = BD/2 (đường trung bình); chu vi = AC + BD = {ac + bd}."
    )


def t11c4_prism_statements(rng: random.Random) -> Built:
    n = rng.randint(4, 8)
    items = mixed(rng, [
        (f"Hình lăng trụ có đáy là đa giác {n} cạnh có {2 * n} đỉnh.", f"Hình lăng trụ có đáy là đa giác {n} cạnh có {2 * n + 1} đỉnh."),
        (f"Hình lăng trụ đó có {3 * n} cạnh.", f"Hình lăng trụ đó có {3 * n + 1} cạnh."),
        (f"Hình lăng trụ đó có {n + 2} mặt.", f"Hình lăng trụ đó có {n + 1} mặt."),
        (f"Hình chóp có đáy là đa giác {n} cạnh có {n + 1} đỉnh.", f"Hình chóp có đáy là đa giác {n} cạnh có {n} đỉnh."),
    ])  # fmt: skip
    stem = "Xét tính đúng sai của các khẳng định sau:"
    return cluster(
        stem,
        items,
        "TH",
        f"Lăng trụ n-giác: 2n đỉnh, 3n cạnh, n+2 mặt; chóp n-giác: n+1 đỉnh, 2n cạnh, n+1 mặt (n = {n}).",
    )


def t11c5_sequence_limit(rng: random.Random) -> Built:
    a, b, c, d, e, f = (
        rng.randint(1, 5),
        rng.randint(-4, 5),
        rng.randint(-4, 5),
        rng.randint(1, 5),
        rng.randint(-4, 5),
        rng.randint(-4, 5),
    )
    n = sp.symbols("n", positive=True)
    ans = sp.limit((a * n**2 + b * n + c) / (d * n**2 + e * n + f), n, sp.oo)
    assert ans == sp.Rational(a, d)
    stem = f"Giá trị của $\\lim\\dfrac{{{poly([a, b, c], 'n')}}}{{{poly([d, e, f], 'n')}}}$ bằng"
    r = F(a, d)
    return single(
        stem,
        M(tex(r)),
        [M(tex(F(b, e if e else 1))), M(tex(F(d, a))), M("0"), M("+\\infty")],
        rng,
        "TH",
        "Chia cả tử và mẫu cho n²: giới hạn bằng tỉ số hai hệ số cao nhất.",
    )


def t11c5_factor_limit(rng: random.Random) -> Built:
    k = rng.randint(1, 4)
    pw = rng.choice([2, 3])
    expr = (x_**pw - k**pw) / (x_ - k)
    ans = sp.limit(expr, x_, k)
    assert ans == pw * k ** (pw - 1)
    stem = f"Giá trị của $\\lim_{{x\\to {k}}}\\dfrac{{x^{pw}-{k**pw}}}{{x-{k}}}$ bằng"
    return numeric(
        stem,
        str(ans),
        "TH",
        f"Phân tích tử thành nhân tử rồi rút gọn (x - {k}); hoặc đạo hàm của x^{pw} tại {k}: {ans}.",
    )


def t11c5_infinity_limit(rng: random.Random) -> Built:
    p = rng.choice([2, 4, 6, 8, -2, -4])
    ans = sp.limit(sp.sqrt(x_**2 + p * x_) - x_, x_, sp.oo)
    assert ans == sp.Rational(p, 2)
    stem = f"Giá trị của $\\lim_{{x\\to+\\infty}}\\left(\\sqrt{{x^2{'+' if p > 0 else ''}{p}x}}-x\\right)$ bằng"
    r = F(p, 2)
    return single(
        stem,
        M(tex(r)),
        [M(tex(F(p))), M("0"), M("+\\infty"), M(tex(-r))],
        rng,
        "VD",
        "Nhân và chia với biểu thức liên hợp: giới hạn bằng p/2.",
    )


def t11c5_continuity(rng: random.Random) -> Built:
    k = rng.randint(1, 4)
    m = 2 * k if rng.random() < 0.5 else rng.choice([v for v in range(-3, 9) if v != 2 * k])
    x = x_
    lim = sp.limit((x**2 - k * k) / (x - k), x, k)
    assert lim == 2 * k
    stem = f"Cho hàm số $f(x)=\\begin{{cases}}\\dfrac{{x^2-{k * k}}}{{x-{k}}} & x\\ne {k}\\\\ {m} & x={k}\\end{{cases}}$. Xét tính đúng sai của các khẳng định:"
    items = mixed(rng, [
        (M(f"\\lim_{{x\\to {k}}}f(x)={2 * k}"), M(f"\\lim_{{x\\to {k}}}f(x)={k * k}")),
        (M(f"f({k})={m}"), M(f"f({k})={m + 1}")),
        (M("\\lim_{x\\to+\\infty}\\dfrac{f(x)}{x}=1"), M("\\lim_{x\\to+\\infty}\\dfrac{f(x)}{x}=2")),
    ])  # fmt: skip
    claim = rng.random() < 0.5
    items.append((f"Hàm số {'liên tục' if claim else 'không liên tục'} tại {M(f'x={k}')}.", claim == (m == 2 * k)))
    return cluster(
        stem,
        items,
        "VD",
        f"Với x ≠ {k}, f(x) = x + {k}; giới hạn tại {k} là {2 * k}, f({k}) = {m}; liên tục khi hai giá trị bằng nhau.",
    )


def t11c6_log_value(rng: random.Random) -> Built:
    a = rng.choice([2, 3, 5])
    p, q = rng.randint(2, 5), rng.randint(2, 5)
    ans = p + q
    stem = f"Giá trị của biểu thức $\\log_{{{a}}}{a**p}+\\log_{{{a}}}{a**q}$ bằng"
    assert sp.log(a**p, a) + sp.log(a**q, a) == ans
    return single(
        stem,
        str(ans),
        [str(p * q), str(a**ans), str(abs(p - q)), str(ans + 1)],
        rng,
        "NB",
        f"log_{a} {a**p} = {p} và log_{a} {a**q} = {q}; tổng bằng {ans}.",
    )


def t11c6_equation(rng: random.Random) -> Built:
    if rng.random() < 0.5:
        a, p, q = rng.choice([2, 3, 5]), rng.randint(1, 4), rng.randint(5, 9)
        stem = f"Nghiệm của phương trình ${a}^{{x+{p}}}={a**q}$ là"
        return numeric(stem, str(q - p), "TH", f"{a}^(x+{p}) = {a}^{q} nên x + {p} = {q}, x = {q - p}.")
    a, p, q = rng.choice([2, 3]), rng.randint(1, 6), rng.randint(2, 3)
    ans = a**q - p
    stem = f"Nghiệm của phương trình $\\log_{{{a}}}(x+{p})={q}$ là"
    return numeric(stem, str(ans), "TH", f"x + {p} = {a}^{q} = {a**q} (điều kiện x + {p} > 0), x = {ans}.")


def t11c6_inequality(rng: random.Random) -> Built:
    base = rng.choice([F(2), F(3), F(1, 2), F(1, 3)])
    k = rng.randint(-2, 4)
    ge = rng.random() < 0.5
    bt = tex(base)
    lhs = f"{bt}^x" if base.denominator == 1 else f"\\left({bt}\\right)^x"
    rhs = f"{tex(base**k)}"
    up = base > 1
    stem = f"Tập nghiệm của bất phương trình ${lhs}{'\\ge' if ge else '\\le'}{rhs}$ là"
    right_direction = (up and ge) or (not up and not ge)  # x >= k when increasing and ">=" , or decreasing and "<="
    ans = f"[{k};+\\infty)" if right_direction else f"(-\\infty;{k}]"
    other = f"(-\\infty;{k}]" if right_direction else f"[{k};+\\infty)"
    return single(
        stem,
        M(ans),
        [M(other), M(f"({k};+\\infty)"), M(f"(-\\infty;{k})"), M(f"[{-k};+\\infty)")],
        rng,
        "TH",
        f"Cơ số {bt} {'>' if up else '<'} 1 nên hàm mũ {'đồng biến' if up else 'nghịch biến'}; ta so sánh số mũ.",
    )


def t11c6_exp_statements(rng: random.Random) -> Built:
    base = rng.choice([F(2), F(3), F(1, 2), F(2, 3)])
    k = rng.randint(2, 4)
    bt = tex(base)
    val = base**k
    up = base > 1
    items = mixed(rng, [
        ("Hàm số " + ("đồng biến" if up else "nghịch biến") + " trên " + M("\\mathbb{R}") + ".", "Hàm số " + ("nghịch biến" if up else "đồng biến") + " trên " + M("\\mathbb{R}") + "."),
        ("Đồ thị hàm số đi qua điểm " + M("(0;1)") + ".", "Đồ thị hàm số đi qua điểm " + M("(1;0)") + "."),
        (M(f"y({k})={tex(val)}"), M(f"y({k})={tex(val * base)}")),
        ("Đồ thị có tiệm cận ngang là đường thẳng " + M("y=0") + ".", "Đồ thị có tiệm cận đứng là đường thẳng " + M("x=0") + "."),
    ])  # fmt: skip
    lhs = f"{bt}^x" if base.denominator == 1 else f"\\left({bt}\\right)^x"
    stem = f"Cho hàm số $y={lhs}$. Xét tính đúng sai của các khẳng định:"
    return cluster(stem, items, "TH", f"Cơ số {bt}; y(0) = 1; y({k}) = {tex(val)}; trục hoành là tiệm cận ngang.")


def _cubic(rng: random.Random, lo: int = -3, hi: int = 4) -> tuple[list[int], int, int]:
    r1 = rng.randint(lo, hi - 1)
    r2 = rng.randint(r1 + 1, min(hi, r1 + 4))
    return [2, -3 * (r1 + r2), 6 * r1 * r2], r1, r2


def t11c7_derivative_value(rng: random.Random) -> Built:
    c3, c2, c1, c0 = rng.randint(1, 3), rng.randint(-4, 4), rng.randint(-5, 5), rng.randint(-5, 5)
    x0 = rng.randint(-2, 3)
    f = c3 * x_**3 + c2 * x_**2 + c1 * x_ + c0
    ans = int(sp.diff(f, x_).subs(x_, x0))
    assert ans == 3 * c3 * x0**2 + 2 * c2 * x0 + c1
    stem = f"Cho hàm số $f(x)={poly([c3, c2, c1, c0])}$. Giá trị của $f'({x0})$ bằng"
    return single(
        stem,
        str(ans),
        [str(int(f.subs(x_, x0))), str(ans + c1), str(3 * c3 * x0**2 + c2 * x0 + c1), str(ans + 2)],
        rng,
        "TH",
        f"f'(x) = {poly([3 * c3, 2 * c2, c1])}; f'({x0}) = {ans}.",
    )


def t11c7_quotient(rng: random.Random) -> Built:
    a, b, c, d = rng.randint(1, 4), rng.randint(-4, 4), rng.randint(1, 3), rng.randint(1, 5)
    if a * d - b * c == 0:
        raise Retry
    x0 = rng.randint(0, 3)
    f = (a * x_ + b) / (c * x_ + d)
    ans = F(int(a * d - b * c), int((c * x0 + d) ** 2))
    got = sp.diff(f, x_).subs(x_, x0)
    assert sp.Rational(ans.numerator, ans.denominator) == got
    stem = f"Cho hàm số $y=\\dfrac{{{lin([(a, 'x'), (b, '')])}}}{{{lin([(c, 'x'), (d, '')])}}}$. Giá trị của $y'({x0})$ bằng"
    return single(
        stem,
        M(tex(ans)),
        [
            M(tex(-ans)),
            M(tex(F(a * d + b * c, (c * x0 + d) ** 2))),
            M(tex(F(a * d - b * c, c * x0 + d))),
            M(tex(F(a, c))),
        ],
        rng,
        "TH",
        f"y' = (ad - bc)/(cx + d)² = {a * d - b * c}/({c}x+{d})²; tại x = {x0}: {tex(ans)}.",
    )


def t11c7_slope(rng: random.Random) -> Built:
    b, c = rng.randint(-3, 3), rng.randint(-4, 4)
    x0 = rng.randint(-2, 3)
    f = x_**3 + b * x_**2 + c * x_
    ans = int(sp.diff(f, x_).subs(x_, x0))
    stem = f"Hệ số góc của tiếp tuyến với đồ thị hàm số $y={poly([1, b, c, 0])}$ tại điểm có hoành độ $x_0={x0}$ bằng"
    return numeric(stem, str(ans), "TH", f"Hệ số góc là y'({x0}); y' = {poly([3, 2 * b, c])}, nên bằng {ans}.")


def t11c7_derivative_statements(rng: random.Random) -> Built:
    c3, c2, c1, c0 = rng.choice([1, 2]), rng.randint(-3, 3), rng.randint(-4, 4), rng.randint(-3, 3)
    x0 = rng.randint(-1, 2)
    f = c3 * x_**3 + c2 * x_**2 + c1 * x_ + c0
    d1, d2 = sp.diff(f, x_), sp.diff(f, x_, 2)
    slope, y0 = int(d1.subs(x_, x0)), int(f.subs(x_, x0))
    items = mixed(rng, [
        (M(f"f'(x)={poly([3 * c3, 2 * c2, c1])}"), M(f"f'(x)={poly([3 * c3, c2, c1])}")),
        (M(f"f'({x0})={slope}"), M(f"f'({x0})={slope + 1}")),
        (M(f"f''({x0})={int(d2.subs(x_, x0))}"), M(f"f''({x0})={int(d2.subs(x_, x0)) + 2}")),
        ("Tiếp tuyến tại điểm có hoành độ " + M(f"x_0={x0}") + " có phương trình " + M(f"y={poly([slope, y0 - slope * x0])}") + ".", "Tiếp tuyến tại điểm có hoành độ " + M(f"x_0={x0}") + " có phương trình " + M(f"y={poly([slope, y0 - slope * x0 + 1])}") + "."),
    ])  # fmt: skip
    stem = f"Cho hàm số $f(x)={poly([c3, c2, c1, c0])}$. Xét tính đúng sai của các khẳng định:"
    return cluster(
        stem,
        items,
        "VD",
        f"f' = {poly([3 * c3, 2 * c2, c1])}, f'' = {poly([6 * c3, 2 * c2])}; tiếp tuyến y = f'(x₀)(x - x₀) + f(x₀).",
    )


def t11c8_cube_diagonal(rng: random.Random) -> Built:
    a = rng.randint(2, 9)
    stem = f"Cho hình lập phương $ABCD.A'B'C'D'$ có cạnh bằng ${a}$. Độ dài đường chéo $AC'$ bằng"
    ans = f"{a}\\sqrt{{3}}"
    return single(
        stem,
        M(ans),
        [M(f"{a}\\sqrt{{2}}"), M(str(3 * a)), M(str(2 * a)), M(f"{a}\\sqrt{{6}}")],
        rng,
        "TH",
        f"AC'² = AB² + AD² + AA'² = 3·{a}², nên AC' = {ans}.",
    )


SC_TRIPLES = [
    (a, h, math.isqrt(h * h + 2 * a * a))
    for a in range(1, 11)
    for h in range(1, 21)
    if math.isqrt(h * h + 2 * a * a) ** 2 == h * h + 2 * a * a
]


def t11c8_pyramid_edge(rng: random.Random) -> Built:
    a, h, sc = rng.choice(SC_TRIPLES)
    stem = f"Cho hình chóp $S.ABCD$ có đáy $ABCD$ là hình vuông cạnh ${a}$, $SA\\perp(ABCD)$ và $SA={h}$. Độ dài cạnh $SC$ bằng"
    return numeric(
        stem, str(sc), "TH", f"AC = {a}√2 nên SC² = SA² + AC² = {h * h} + {2 * a * a} = {sc * sc}, SC = {sc}."
    )


def t11c8_pyramid_volume(rng: random.Random) -> Built:
    a, h = rng.randint(2, 6), rng.randint(2, 9)
    v = F(a * a * h, 3)
    stem = f"Cho hình chóp $S.ABCD$ có đáy $ABCD$ là hình vuông cạnh ${a}$, $SA\\perp(ABCD)$ và $SA={h}$. Thể tích khối chóp $S.ABCD$ bằng"
    return single(
        stem,
        M(tex(v)),
        [M(str(a * a * h)), M(tex(F(a * h, 3))), M(tex(F(a * h * h, 3))), M(tex(F(a * a * h, 2)))],
        rng,
        "TH",
        f"V = (1/3)·S_đáy·SA = (1/3)·{a * a}·{h} = {tex(v)}.",
    )


def t11c8_pyramid_statements(rng: random.Random) -> Built:
    a, h, sc = rng.choice(SC_TRIPLES)
    tan_txt = with_root(F(h, 2 * a), 2)
    items = mixed(rng, [
        ("Đường thẳng " + M("BC") + " vuông góc với mặt phẳng " + M("(SAB)") + ".", "Đường thẳng " + M("BC") + " vuông góc với mặt phẳng " + M("(SAD)") + "."),
        (M(f"SC={sc}"), M(f"SC={sc + 1}")),
        (M(f"V_{{S.ABCD}}={tex(F(a * a * h, 3))}"), M(f"V_{{S.ABCD}}={tex(F(a * a * h, 1))}")),
        ("Tang của góc giữa " + M("SC") + " và " + M("(ABCD)") + " bằng " + M(tan_txt) + ".", "Tang của góc giữa " + M("SC") + " và " + M("(ABCD)") + " bằng " + M(with_root(F(a, 2 * h), 2)) + "."),
    ])  # fmt: skip
    stem = f"Cho hình chóp $S.ABCD$ có đáy $ABCD$ là hình vuông cạnh ${a}$, $SA\\perp(ABCD)$ và $SA={h}$. Xét tính đúng sai của các khẳng định:"
    if F(h, 2 * a) == F(a, 2 * h):
        raise Retry
    return cluster(
        stem,
        items,
        "VD",
        f"BC ⊥ AB và BC ⊥ SA nên BC ⊥ (SAB); SC = {sc}; V = {tex(F(a * a * h, 3))}; tan(SC,(ABCD)) = SA/AC = {h}/({a}√2).",
    )


def t11c9_union(rng: random.Random) -> Built:
    r = F(rng.randint(1, 3), 10)
    p, q = r + F(rng.randint(1, 4), 10), r + F(rng.randint(1, 4), 10)
    ans = p + q - r
    if ans >= 1:
        raise Retry
    stem = f"Cho hai biến cố $A$, $B$ với $P(A)={dec(p)}$, $P(B)={dec(q)}$ và $P(AB)={dec(r)}$. Xác suất $P(A\\cup B)$ bằng"
    return single(
        stem,
        dec(ans),
        [
            dec(p + q),
            dec(p * q) if (p * q).denominator in (1, 2, 4, 5, 10, 20, 25, 50, 100) else dec(p + q - 2 * r),
            dec(p + q + r) if p + q + r < 2 else dec(p),
            dec(ans + F(1, 10)),
        ],
        rng,
        "TH",
        f"P(A∪B) = P(A) + P(B) - P(AB) = {dec(p)} + {dec(q)} - {dec(r)} = {dec(ans)}.",
    )


def t11c9_independent_product(rng: random.Random) -> Built:
    p, q = F(rng.randint(2, 8), 10), F(rng.randint(2, 8), 10)
    ans = p * q
    stem = f"Hai biến cố $A$ và $B$ độc lập, $P(A)={dec(p)}$ và $P(B)={dec(q)}$. Xác suất $P(AB)$ bằng"
    return numeric(stem, dec(ans), "TH", f"Hai biến cố độc lập nên P(AB) = P(A)·P(B) = {dec(p)}·{dec(q)} = {dec(ans)}.")


def t11c9_union_independent(rng: random.Random) -> Built:
    p, q = F(rng.randint(2, 8), 10), F(rng.randint(2, 8), 10)
    ans = p + q - p * q
    stem = f"Hai xạ thủ bắn độc lập vào một mục tiêu; xác suất trúng của họ lần lượt là ${dec(p)}$ và ${dec(q)}$. Xác suất để có ít nhất một người bắn trúng là"
    return single(
        stem,
        dec(ans),
        [dec(p + q if p + q < 1 else p * q), dec(p * q), dec(1 - p * q if p * q != ans else p), dec(ans - F(1, 100))],
        rng,
        "VD",
        f"P = 1 - (1-{dec(p)})(1-{dec(q)}) = {dec(ans)}.",
    )


def t11c9_statements(rng: random.Random) -> Built:
    p, q = F(rng.randint(3, 7), 10), F(rng.randint(3, 7), 10)
    r = p * q if rng.random() < 0.5 else F(rng.randint(1, 2), 10)
    union = p + q - r
    indep = r == p * q
    items = mixed(rng, [
        (M(f"P(A\\cup B)={dec(union)}"), M(f"P(A\\cup B)={dec(p + q)}")),
        (M(f"P(\\overline{{A}})={dec(1 - p)}"), M(f"P(\\overline{{A}})={dec(p)}")),
        (M(f"P(A\\overline{{B}})={dec(p - r)}"), M(f"P(A\\overline{{B}})={dec(p - r + F(1, 10))}")),
    ])  # fmt: skip
    claim = rng.random() < 0.5
    items.append(
        ("Hai biến cố " + M("A") + ", " + M("B") + (" độc lập." if claim else " không độc lập."), claim == indep)
    )
    stem = f"Cho hai biến cố $A$, $B$ với $P(A)={dec(p)}$, $P(B)={dec(q)}$ và $P(AB)={dec(r)}$. Xét tính đúng sai của các khẳng định:"
    return cluster(
        stem,
        items,
        "TH",
        f"P(A∪B) = {dec(union)}; P(Ā) = {dec(1 - p)}; P(AB̄) = P(A) - P(AB) = {dec(p - r)}; độc lập khi P(AB) = P(A)P(B) = {dec(p * q)}.",
    )


# =====================================================================================================================
# TOÁN 12
# =====================================================================================================================


def _cubic_poly(c: list[int], d: int) -> Any:
    return c[0] * x_**3 + c[1] * x_**2 + c[2] * x_ + d


def t12c1_monotone(rng: random.Random) -> Built:
    c, r1, r2 = _cubic(rng)
    d = rng.randint(-4, 4)
    f = _cubic_poly(c, d)
    dec_set = sp.solve_univariate_inequality(sp.diff(f, x_) < 0, x_, relational=False)
    assert dec_set == sp.Interval.open(r1, r2)
    stem = f"Hàm số $y={poly([*c, d])}$ nghịch biến trên khoảng nào sau đây?"
    wrong = [f"(-\\infty;{r1})", f"({r2};+\\infty)", f"({-r2};{-r1})", f"({r1 - 1};{r2 + 1})"]
    if r1 == -r2:
        wrong[2] = f"({r1};{r2 + 1})"
    return single(
        stem,
        M(f"({r1};{r2})"),
        [M(w) for w in wrong],
        rng,
        "TH",
        f"y' = {poly([6, -6 * (r1 + r2), 6 * r1 * r2])} = 6(x-{r1})(x-{r2}) < 0 ⇔ {r1} < x < {r2}.",
    )


def t12c1_extremum(rng: random.Random) -> Built:
    for _ in range(40):
        c, r1, r2 = _cubic(rng)
        d = rng.randint(-5, 5)
        f = _cubic_poly(c, d)
        mn = int(f.subs(x_, r2))
        if len(str(mn)) <= 4:
            break
    else:
        raise Retry
    mx = int(f.subs(x_, r1))
    assert mx > mn
    stem = f"Giá trị cực tiểu của hàm số $y={poly([*c, d])}$ bằng"
    return numeric(
        stem,
        str(mn),
        "TH",
        f"y' = 0 ⇔ x = {r1} hoặc x = {r2}; hệ số của x³ dương nên cực tiểu tại x = {r2}: y({r2}) = {mn}.",
    )


def t12c1_asymptote(rng: random.Random) -> Built:
    a, b, c, d = rng.randint(1, 5), rng.randint(-4, 4), rng.randint(1, 4), rng.randint(-5, 5)
    if a * d - b * c == 0 or d == 0:
        raise Retry
    stem = f"Đường tiệm cận ngang của đồ thị hàm số $y=\\dfrac{{{lin([(a, 'x'), (b, '')])}}}{{{lin([(c, 'x'), (d, '')])}}}$ là đường thẳng"
    ans = f"y={tex(F(a, c))}"
    wrong = [f"x={tex(F(-d, c))}", f"y={tex(F(-a, c))}", f"y={tex(F(c, a))}", f"x={tex(F(d, c))}"]
    return single(stem, M(ans), [M(w) for w in wrong], rng, "NB", f"lim_(x→±∞) y = a/c = {tex(F(a, c))}.")


def t12c1_cubic_statements(rng: random.Random) -> Built:
    c, r1, r2 = _cubic(rng)
    d = rng.randint(-3, 3)
    f = _cubic_poly(c, d)
    items = mixed(rng, [
        (M(f"y'={poly([6, -6 * (r1 + r2), 6 * r1 * r2])}"), M(f"y'={poly([6, -3 * (r1 + r2), 6 * r1 * r2])}")),
        (M(f"x={r1}") + " là điểm cực đại của hàm số.", M(f"x={r1}") + " là điểm cực tiểu của hàm số."),
        ("Giá trị cực đại của hàm số bằng " + M(str(int(f.subs(x_, r1)))) + ".", "Giá trị cực đại của hàm số bằng " + M(str(int(f.subs(x_, r1)) + 1)) + "."),
        ("Hàm số đồng biến trên " + M(f"({r2};+\\infty)") + ".", "Hàm số nghịch biến trên " + M(f"({r2};+\\infty)") + "."),
    ])  # fmt: skip
    stem = f"Cho hàm số $y={poly([*c, d])}$. Xét tính đúng sai của các khẳng định:"
    return cluster(
        stem,
        items,
        "VD",
        f"y' = 6(x-{r1})(x-{r2}); x = {r1} là cực đại, x = {r2} là cực tiểu; y({r1}) = {int(f.subs(x_, r1))}.",
    )


def t12c2_midpoint(rng: random.Random) -> Built:
    A = tuple(rng.randint(-5, 5) for _ in range(3))
    B = tuple(a + 2 * rng.randint(-3, 3) for a in A)
    mid = tuple((a + b) // 2 for a, b in zip(A, B, strict=True))
    stem = f"Trong không gian $Oxyz$ cho $A{pt(*A)}$ và $B{pt(*B)}$. Tọa độ trung điểm $I$ của đoạn thẳng $AB$ là"
    wrong = [
        pt(*(b - a for a, b in zip(A, B, strict=True))),
        pt(*(a + b for a, b in zip(A, B, strict=True))),
        pt(*(m + 1 for m in mid)),
        pt(*(-m for m in mid)),
    ]
    return single(
        stem,
        M(pt(*mid)),
        [M(w) for w in wrong],
        rng,
        "NB",
        "Tọa độ trung điểm bằng nửa tổng các tọa độ tương ứng: " + pt(*mid) + ".",
    )


def t12c2_length(rng: random.Random) -> Built:
    base = rng.choice([(1, 2, 2), (2, 3, 6), (4, 4, 7), (2, 6, 9)])
    length = math.isqrt(sum(v * v for v in base))
    perm = list(base)
    rng.shuffle(perm)
    d = tuple(v * rng.choice([1, -1]) for v in perm)
    A = tuple(rng.randint(-4, 4) for _ in range(3))
    B = tuple(a + v for a, v in zip(A, d, strict=True))
    stem = f"Trong không gian $Oxyz$ cho $A{pt(*A)}$ và $B{pt(*B)}$. Độ dài đoạn thẳng $AB$ bằng"
    return numeric(stem, str(length), "NB", f"AB = √({d[0]}²+{d[1]}²+{d[2]}²) = √{length * length} = {length}.")


def t12c2_dot(rng: random.Random) -> Built:
    a = tuple(rng.randint(-4, 5) for _ in range(3))
    b = tuple(rng.randint(-4, 5) for _ in range(3))
    ans = sum(x * y for x, y in zip(a, b, strict=True))
    stem = f"Trong không gian $Oxyz$ cho $\\vec{{a}}={pt(*a)}$ và $\\vec{{b}}={pt(*b)}$. Tích vô hướng $\\vec{{a}}\\cdot\\vec{{b}}$ bằng"
    wrong = [
        str(ans + 1),
        str(-ans),
        str(sum(x + y for x, y in zip(a, b, strict=True))),
        str(a[0] * b[0] + a[1] * b[1]),
    ]
    return single(stem, str(ans), wrong, rng, "NB", f"a·b = {a[0]}·{b[0]} + {a[1]}·{b[1]} + {a[2]}·{b[2]} = {ans}.")


def t12c2_statements(rng: random.Random) -> Built:
    A = tuple(rng.randint(-3, 4) for _ in range(3))
    B = tuple(rng.randint(-3, 4) for _ in range(3))
    if A == B:
        raise Retry
    ab = tuple(y - x for x, y in zip(A, B, strict=True))
    n2 = sum(v * v for v in ab)
    mid = tuple(F(x + y, 2) for x, y in zip(A, B, strict=True))
    fm = lambda v: dec(v) if F(v).denominator != 1 else str(F(v).numerator)  # noqa: E731
    items = mixed(rng, [
        (M(f"\\overrightarrow{{AB}}={pt(*ab)}"), M(f"\\overrightarrow{{AB}}={pt(*(-v for v in ab))}")),
        ("Trung điểm của " + M("AB") + " là " + M(pt(*(fm(m) for m in mid))) + ".", "Trung điểm của " + M("AB") + " là " + M(pt(*(fm(m + 1) for m in mid))) + "."),
        (M(f"AB={surd(n2)}"), M(f"AB={surd(n2 + 1)}")),
        (M(f"\\overrightarrow{{AB}}\\cdot\\overrightarrow{{OA}}={sum(p * q for p, q in zip(ab, A, strict=True))}"), M(f"\\overrightarrow{{AB}}\\cdot\\overrightarrow{{OA}}={sum(p * q for p, q in zip(ab, A, strict=True)) + 1}")),
    ])  # fmt: skip
    stem = f"Trong không gian $Oxyz$ cho $A{pt(*A)}$ và $B{pt(*B)}$. Xét tính đúng sai của các khẳng định:"
    return cluster(stem, items, "TH", f"AB = B - A = {pt(*ab)}; |AB| = √{n2}; trung điểm là nửa tổng tọa độ.")


def _moments(classes: Sequence[tuple[int, int]], freqs: Sequence[int]) -> tuple[F, F]:
    n = sum(freqs)
    mids = [F(lo + hi, 2) for lo, hi in classes]
    mean = sum(f * m for f, m in zip(freqs, mids, strict=True)) / n
    var = sum(f * (m - mean) ** 2 for f, m in zip(freqs, mids, strict=True)) / n
    return mean, var


def _grouped_int_mid(rng: random.Random) -> tuple[list[tuple[int, int]], list[int]]:
    w = 10
    k = rng.choice([4, 5])
    lo0 = rng.choice([0, 10, 20])
    classes = [(lo0 + i * w, lo0 + (i + 1) * w) for i in range(k)]
    for _ in range(300):
        freqs = [rng.randint(2, 12) for _ in range(k)]
        if sum(freqs) in (20, 25, 40, 50):
            return classes, freqs
    raise Retry


def t12c3_variance(rng: random.Random) -> Built:
    classes, freqs = _grouped_int_mid(rng)
    mean, var = _moments(classes, freqs)
    stem = f"Thống kê điểm của một nhóm thí sinh: {_gtext(classes, freqs)}. Phương sai của mẫu số liệu ghép nhóm là"
    n = sum(freqs)
    mids = [F(lo + hi, 2) for lo, hi in classes]
    wrong = [dec(var + 1), dec(sum(f * m * m for f, m in zip(freqs, mids, strict=True)) / n), dec(mean), dec(var * 2)]
    return single(
        stem, dec(var), wrong, rng, "VD", f"Số trung bình x̄ = {dec(mean)}; s² = Σ fᵢ(mᵢ - x̄)²/n = {dec(var)}."
    )


def t12c3_iqr(rng: random.Random) -> Built:
    classes, freqs = _grouped_int_mid(rng)
    n = sum(freqs)
    cum, c = [], 0
    for f in freqs:
        c += f
        cum.append(c)

    def quart(k: int) -> F:
        target = F(n * k, 4)
        m = next(i for i, cu in enumerate(cum) if cu >= target)
        before = cum[m - 1] if m else 0
        return classes[m][0] + (target - before) / freqs[m] * (classes[m][1] - classes[m][0])

    q1, q3 = quart(1), quart(3)
    stem = f"Doanh thu (triệu đồng) của một số cửa hàng: {_gtext(classes, freqs)}. Khoảng tứ phân vị của mẫu số liệu ghép nhóm là"
    return numeric(stem, dec(q3 - q1), "VD", f"n = {n}; Q₁ = {dec(q1)}, Q₃ = {dec(q3)}; ΔQ = Q₃ - Q₁ = {dec(q3 - q1)}.")


def t12c3_stdev(rng: random.Random) -> Built:
    classes, freqs = _grouped_int_mid(rng)
    _, var = _moments(classes, freqs)
    s = Decimal(var.numerator) / Decimal(var.denominator)
    sd = s.sqrt()
    ans = str(sd.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)).replace(".", ",")
    stem = f"Cân nặng (kg) của một nhóm học sinh: {_gtext(classes, freqs)}. Độ lệch chuẩn của mẫu số liệu ghép nhóm (làm tròn đến hàng phần mười) là"
    wrong = [
        round_dec(var, 1),
        str((sd + 1).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)).replace(".", ","),
        str((sd / 2).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)).replace(".", ","),
        str((sd * 2).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)).replace(".", ","),
    ]
    return single(stem, ans, wrong, rng, "VD", f"Phương sai s² = {dec(var)}; độ lệch chuẩn s = √s² ≈ {ans}.")


def t12c3_statements(rng: random.Random) -> Built:
    classes, freqs = _grouped_int_mid(rng)
    n = sum(freqs)
    mean, var = _moments(classes, freqs)
    r = classes[-1][1] - classes[0][0]
    items = mixed(rng, [
        (f"Cỡ mẫu bằng {n}.", f"Cỡ mẫu bằng {n - 1}."),
        (f"Số trung bình bằng {dec(mean)}.", f"Số trung bình bằng {dec(mean + 1)}."),
        (f"Phương sai bằng {dec(var)}.", f"Phương sai bằng {dec(var + F(1, 2))}."),
        (f"Khoảng biến thiên bằng {r}.", f"Khoảng biến thiên bằng {r - 10}."),
    ])  # fmt: skip
    stem = f"Cho mẫu số liệu ghép nhóm: {_gtext(classes, freqs)}. Xét tính đúng sai của các khẳng định:"
    return cluster(stem, items, "VD", f"n = {n}, x̄ = {dec(mean)}, s² = {dec(var)}, khoảng biến thiên = {r}.")


def t12c4_antiderivative(rng: random.Random) -> Built:
    a, b, c = rng.choice([3, 6, 9]), rng.choice([2, 4, -2, -4, 6]), rng.randint(-5, 5)
    f = a * x_**2 + b * x_ + c
    F_ = sp.integrate(f, x_)
    ans = f"{poly([a // 3, b // 2, c, 0])}+C"
    assert sp.expand(F_ - (sp.Integer(a // 3) * x_**3 + sp.Integer(b // 2) * x_**2 + c * x_)) == 0
    stem = f"Họ nguyên hàm của hàm số $f(x)={poly([a, b, c])}$ là"
    wrong = [
        f"{poly([a, b, c, 0])}+C",
        f"{poly([a // 3, b // 2, c, 0])}",
        f"{poly([a, b // 2, c, 0])}+C",
        f"{poly([2 * a, b, 0])}+C",
    ]
    return single(
        stem, M(ans), [M(w) for w in wrong], rng, "NB", f"∫ x^n dx = x^(n+1)/(n+1) + C, nên nguyên hàm là {ans}."
    )


def t12c4_definite(rng: random.Random) -> Built:
    a, b, c = rng.choice([0, 3, 6]), rng.choice([2, 4, -2, 6]), rng.randint(-3, 4)
    lo, hi = rng.randint(0, 2), rng.randint(3, 4)
    f = a * x_**2 + b * x_ + c
    val = sp.integrate(f, (x_, lo, hi))
    if val.q != 1:
        raise Retry
    stem = f"Giá trị của tích phân $\\int_{{{lo}}}^{{{hi}}}\\left({poly([a, b, c])}\\right)dx$ bằng"
    return numeric(
        stem,
        str(int(val)),
        "TH",
        f"Nguyên hàm {poly([a // 3, b // 2, c, 0])}; thay cận {hi} và {lo}, hiệu bằng {int(val)}.",
    )


def t12c4_log(rng: random.Random) -> Built:
    lo = rng.randint(1, 3)
    k = rng.randint(2, 5)
    hi = lo * k
    val = sp.integrate(1 / x_, (x_, lo, hi))
    assert sp.simplify(val - sp.log(k)) == 0
    stem = f"Giá trị của tích phân $\\int_{{{lo}}}^{{{hi}}}\\dfrac{{1}}{{x}}\\,dx$ bằng"
    return single(
        stem,
        M(f"\\ln {k}"),
        [
            M(f"\\ln {hi - lo}" if hi - lo != k else f"\\ln {k + 1}"),
            M(str(k)),
            M(f"\\ln {hi}" if hi != k else f"\\ln {k + 2}"),
            M(f"\\dfrac{{1}}{{{k}}}"),
        ],
        rng,
        "TH",
        f"∫ dx/x = ln|x|; ln {hi} - ln {lo} = ln {k}.",
    )


def t12c4_statements(rng: random.Random) -> Built:
    p, q = rng.choice([1, 2, 3]), rng.randint(0, 3)
    f = p * x_**2 + q
    F1 = sp.Rational(p, 3) * x_**3 + q * x_
    assert sp.diff(F1, x_) == f
    k = rng.randint(2, 4)
    area = sp.integrate(k * x_ - x_**2, (x_, 0, k))
    val = sp.integrate(f, (x_, 0, k))
    fr = lambda v: tex(F(int(sp.Rational(v).p), int(sp.Rational(v).q)))  # noqa: E731
    items = mixed(rng, [
        (M(f"F(x)={fr(sp.Rational(p, 3))}x^3+{q}x") if False else M(f"F(x)=\\dfrac{{{p}}}{{3}}x^3+{lin([(q, 'x')])}") + " là một nguyên hàm của " + M(f"f(x)={poly([p, 0, q])}") + ".", M(f"F(x)={poly([p, 0, q, 0])}") + " là một nguyên hàm của " + M(f"f(x)={poly([p, 0, q])}") + "."),
        (M(f"\\int_0^{k}f(x)dx={fr(val)}"), M(f"\\int_0^{k}f(x)dx={fr(val + 1)}")),
        ("Diện tích hình phẳng giới hạn bởi " + M("y=x^2") + " và " + M(f"y={k}x") + " bằng " + M(fr(area)) + ".", "Diện tích hình phẳng giới hạn bởi " + M("y=x^2") + " và " + M(f"y={k}x") + " bằng " + M(fr(area * 2)) + "."),
        (M(f"\\int_0^{k} 2x\\,dx={k * k}"), M(f"\\int_0^{k} 2x\\,dx={2 * k * k}")),
    ])  # fmt: skip
    stem = f"Cho hàm số $f(x)={poly([p, 0, q])}$. Xét tính đúng sai của các khẳng định:"
    return cluster(
        stem,
        items,
        "VD",
        f"F' = f nên F = {p}/3·x³ + {q}x; ∫₀^{k} f = {fr(val)}; diện tích = ∫₀^{k}({k}x - x²)dx = {fr(area)}.",
    )


NORMALS = [(1, 2, 2, 3), (2, 1, 2, 3), (2, 3, 6, 7), (3, 2, 6, 7), (2, 2, 1, 3), (4, 4, 7, 9)]


def t12c5_plane_distance(rng: random.Random) -> Built:
    a, b, c, den = rng.choice(NORMALS)
    a, b, c = a * rng.choice([1, -1]), b * rng.choice([1, -1]), c * rng.choice([1, -1])
    d = rng.randint(-6, 6)
    M0 = tuple(rng.randint(-3, 4) for _ in range(3))
    num = abs(a * M0[0] + b * M0[1] + c * M0[2] + d)
    dist = F(num, den)
    stem = f"Trong không gian $Oxyz$, khoảng cách từ điểm $M{pt(*M0)}$ đến mặt phẳng $(P): {lin([(a, 'x'), (b, 'y'), (c, 'z'), (d, '')])}=0$ bằng"
    wrong = [tex(F(num)), tex(F(num, den * den)), tex(F(num + 1, den)), tex(dist * 2 + 1)]
    return single(
        stem,
        M(tex(dist)),
        [M(w) for w in wrong],
        rng,
        "TH",
        f"d = |{a}·{M0[0]}+{b}·{M0[1]}+{c}·{M0[2]}+{d}|/√({a}²+{b}²+{c}²) = {num}/{den}.",
    )


def t12c5_sphere_radius(rng: random.Random) -> Built:
    a, b, c = (rng.randint(-3, 4) for _ in range(3))
    r = rng.randint(2, 7)
    d = a * a + b * b + c * c - r * r
    stem = f"Mặt cầu $(S): {lin([(1, 'x^2'), (1, 'y^2'), (1, 'z^2'), (-2 * a, 'x'), (-2 * b, 'y'), (-2 * c, 'z'), (d, '')])}=0$ có bán kính bằng"
    return numeric(
        stem, str(r), "TH", f"Tâm I({a};{b};{c}); R = √(a²+b²+c²-d) = √({a * a + b * b + c * c}-({d})) = {r}."
    )


def t12c5_plane_equation(rng: random.Random) -> Built:
    n = tuple(rng.choice([1, 2, 3, -1, -2]) for _ in range(3))
    M0 = tuple(rng.randint(-3, 4) for _ in range(3))
    d = -sum(p * q for p, q in zip(n, M0, strict=True))
    stem = f"Trong không gian $Oxyz$, mặt phẳng đi qua $M{pt(*M0)}$ và nhận $\\vec{{n}}={pt(*n)}$ làm vectơ pháp tuyến có phương trình là"
    ans = lin([(n[0], "x"), (n[1], "y"), (n[2], "z"), (d, "")]) + "=0"
    wrong = [
        lin([(n[0], "x"), (n[1], "y"), (n[2], "z"), (-d, "")]) + "=0",
        lin([(M0[0], "x"), (M0[1], "y"), (M0[2], "z"), (d, "")]) + "=0",
        lin([(n[0], "x"), (n[1], "y"), (n[2], "z")]) + "=0",
        lin([(n[0], "x"), (n[1], "y"), (n[2], "z"), (d + 1, "")]) + "=0",
    ]
    return single(stem, M(ans), [M(w) for w in wrong], rng, "TH", f"n·(X - M) = 0 ⇔ {ans}.")


def t12c5_sphere_statements(rng: random.Random) -> Built:
    a, b, c = (rng.randint(-3, 4) for _ in range(3))
    r = rng.randint(2, 6)
    on = None
    for dx, dy, dz in [(r, 0, 0), (0, r, 0), (0, 0, r), (0, 0, -r)]:
        on = (a + dx, b + dy, c + dz)
        break
    off = (a + r, b + 1, c)
    pick = rng.choice([on, off])
    inside_sphere = (pick[0] - a) ** 2 + (pick[1] - b) ** 2 + (pick[2] - c) ** 2 == r * r
    items = [
        (("Tâm của " + M("(S)") + " là " + M(pt(a, b, c)) + "."), True)
        if rng.random() < 0.5
        else (("Tâm của " + M("(S)") + " là " + M(pt(-a, -b, -c)) + "."), (a, b, c) == (-a, -b, -c)),
        (("Bán kính của " + M("(S)") + f" bằng {r}."), True)
        if rng.random() < 0.5
        else (("Bán kính của " + M("(S)") + f" bằng {r * r}."), False),
        ("Điểm " + M(f"P{pt(*pick)}") + " thuộc mặt cầu " + M("(S)") + ".", inside_sphere),
        (
            "Mặt cầu "
            + M("(S)")
            + " "
            + ("tiếp xúc" if abs(c) == r else "không tiếp xúc")
            + " với mặt phẳng "
            + M("(Oxy)")
            + ".",
            True,
        ),
    ]
    tangent = abs(c) == r
    items[3] = (items[3][0], ("không" not in items[3][0]) == tangent)
    stem = f"Trong không gian $Oxyz$ cho mặt cầu $(S): (x{'+' if a < 0 else '-'}{abs(a)})^2+(y{'+' if b < 0 else '-'}{abs(b)})^2+(z{'+' if c < 0 else '-'}{abs(c)})^2={r * r}$. Xét tính đúng sai của các khẳng định:".replace(
        "-0)", ")"
    ).replace("+0)", ")")
    return cluster(stem, items, "VD", f"Tâm {pt(a, b, c)}, R = {r}; (S) tiếp xúc (Oxy) khi |z_I| = R.")


def t12c6_conditional(rng: random.Random) -> Built:
    pb = F(rng.randint(3, 8), 10)
    pab = F(rng.randint(1, int(pb * 10) - 1), 10)
    ans = pab / pb
    stem = (
        f"Cho hai biến cố $A$, $B$ với $P(B)={dec(pb)}$ và $P(AB)={dec(pab)}$. Xác suất có điều kiện $P(A\\mid B)$ bằng"
    )
    return single(
        stem,
        M(tex(ans)),
        [M(tex(pb / pab)), M(tex(pab * pb)), M(tex(pb - pab)), M(tex(ans + F(1, 10)))],
        rng,
        "TH",
        f"P(A|B) = P(AB)/P(B) = {dec(pab)}/{dec(pb)} = {tex(ans)}.",
    )


def t12c6_conditional_numeric(rng: random.Random) -> Built:
    pb = rng.choice([F(4, 10), F(5, 10), F(8, 10)])
    pab = rng.choice([F(1, 10), F(2, 10), F(3, 10), F(4, 10)])
    if pab >= pb:
        raise Retry
    ans = pab / pb
    stem = f"Một nhóm học sinh có $P(B)={dec(pb)}$ là xác suất chọn được một em thích bóng đá và $P(AB)={dec(pab)}$ là xác suất em đó thích cả bóng đá và cầu lông. Xác suất em đó thích cầu lông, biết em đó thích bóng đá, bằng (viết dưới dạng số thập phân)"
    return numeric(stem, dec(ans), "TH", f"P(A|B) = P(AB)/P(B) = {dec(pab)}/{dec(pb)} = {dec(ans)}.")


def t12c6_bayes(rng: random.Random) -> Built:
    pa = rng.choice([F(2, 10), F(3, 10), F(4, 10)])
    pba, pbn = rng.choice([F(6, 10), F(7, 10), F(8, 10)]), rng.choice([F(1, 10), F(2, 10), F(3, 10)])
    total = pa * pba + (1 - pa) * pbn
    post = pa * pba / total
    stem = f"Một cuộc kiểm tra có $P(A)={dec(pa)}$, $P(B\\mid A)={dec(pba)}$, $P(B\\mid\\overline{{A}})={dec(pbn)}$. Theo công thức Bayes, $P(A\\mid B)$ bằng (làm tròn 3 chữ số thập phân)"
    wrong = [round_dec(pba, 3), round_dec(total, 3), round_dec(pa, 3), round_dec(1 - post, 3), round_dec(pa * pba, 3)]
    return single(
        stem,
        round_dec(post, 3),
        wrong,
        rng,
        "VD",
        f"P(B) = {dec(pa)}·{dec(pba)} + {dec(1 - pa)}·{dec(pbn)} = {dec(total)}; P(A|B) = {dec(pa * pba)}/{dec(total)} ≈ {round_dec(post, 3)}.",
    )


def t12c6_statements(rng: random.Random) -> Built:
    p, q = F(rng.randint(3, 7), 10), F(rng.randint(3, 7), 10)
    r = p * q if rng.random() < 0.4 else F(rng.randint(1, 3), 10)
    if r >= min(p, q):
        raise Retry
    indep = r == p * q
    items = mixed(rng, [
        (M(f"P(A\\mid B)={tex(r / q)}"), M(f"P(A\\mid B)={tex(r / p)}")),
        (M(f"P(B\\mid A)={tex(r / p)}"), M(f"P(B\\mid A)={tex(r / q)}")),
        (M(f"P(\\overline{{A}}\\mid B)={tex(1 - r / q)}"), M(f"P(\\overline{{A}}\\mid B)={tex(r / q)}")),
    ])  # fmt: skip
    items.append(("Hai biến cố " + M("A") + ", " + M("B") + " độc lập.", indep))
    stem = f"Cho hai biến cố $A$, $B$ với $P(A)={dec(p)}$, $P(B)={dec(q)}$ và $P(AB)={dec(r)}$. Xét tính đúng sai của các khẳng định:"
    return cluster(
        stem, items, "VD", f"P(A|B) = {tex(r / q)}, P(B|A) = {tex(r / p)}; độc lập khi P(AB) = P(A)P(B) = {dec(p * q)}."
    )


# =====================================================================================================================
# VẬT LÍ 10
# =====================================================================================================================


def l10c1_relative_error(rng: random.Random) -> Built:
    a = rng.choice([40, 50, 80, 100, 125, 200])
    da = rng.randint(1, 4)
    ans = F(100 * da, a)
    stem = f"Dùng thước đo chiều dài một vật được kết quả $\\ell={a}\\pm {da}$ (mm). Sai số tương đối của phép đo là"
    wrong = [dec(F(da, a)) + " %", dec(F(100 * a, da)) + " %", dec(F(100 * da, a) * 2) + " %", f"{da} %"]
    return single(stem, dec(ans) + " %", wrong, rng, "TH", f"δ = Δℓ/ℓ·100% = {da}/{a}·100% = {dec(ans)} %.")


def _measures(rng: random.Random) -> tuple[list[F], F, F]:
    for _ in range(200):
        base = rng.randint(180, 220)
        vals = [F(base + rng.randint(-4, 4), 100) for _ in range(4)]
        mean = sum(vals) / 4
        dev = sum(abs(v - mean) for v in vals) / 4
        try:
            dec(mean)
            dec(dev)
        except Retry:
            continue
        if dev > 0 and (mean * 1000).denominator == 1 and (dev * 1000).denominator == 1:
            return vals, mean, dev
    raise Retry


def l10c1_mean_error(rng: random.Random) -> Built:
    vals, mean, dev = _measures(rng)
    stem = f"Đo chu kì của một con lắc bốn lần được: {'; '.join(dec(v) for v in vals)} (giây). Sai số tuyệt đối trung bình của phép đo là (đơn vị giây)"
    return numeric(
        stem,
        dec(dev),
        "TH",
        f"Giá trị trung bình {dec(mean)}; |ΔAᵢ| lần lượt {', '.join(dec(abs(v - mean)) for v in vals)}; sai số trung bình = {dec(dev)}.",
    )


def l10c1_result(rng: random.Random) -> Built:
    vals, mean, dev = _measures(rng)
    stem = f"Đo chu kì của một con lắc bốn lần được: {'; '.join(dec(v) for v in vals)} (giây). Viết kết quả đo chu kì (bỏ qua sai số dụng cụ) là"
    ans = f"T={dec(mean)}\\pm {dec(dev)}"
    wrong = [
        f"T={dec(vals[0])}\\pm {dec(dev)}",
        f"T={dec(mean)}\\pm {dec(mean)}",
        f"T={dec(dev)}\\pm {dec(mean)}",
        f"T={dec(mean)}\\pm {dec(dev * 2)}",
    ]
    return single(
        stem,
        M(ans) + " (s)",
        [M(w) + " (s)" for w in wrong],
        rng,
        "TH",
        f"T̄ = {dec(mean)} s; ΔT̄ = {dec(dev)} s; T = T̄ ± ΔT̄.",
    )


def l10c1_statements(rng: random.Random) -> Built:
    vals, mean, dev = _measures(rng)
    delta = dev / mean * 100
    items = mixed(rng, [
        (f"Giá trị trung bình của chu kì là {dec(mean)} s.", f"Giá trị trung bình của chu kì là {dec(mean + F(1, 100))} s."),
        (f"Sai số tuyệt đối trung bình là {dec(dev)} s.", f"Sai số tuyệt đối trung bình là {dec(dev * 2)} s."),
        (f"Sai số tương đối khoảng {round_dec(delta, 1)} %.", f"Sai số tương đối khoảng {round_dec(delta * 10, 1)} %."),
        ("Sai số tuyệt đối của mỗi lần đo là hiệu giữa giá trị trung bình và giá trị lần đo đó (lấy giá trị tuyệt đối).", "Sai số tuyệt đối của mỗi lần đo bằng chính giá trị lần đo đó."),
    ])  # fmt: skip
    stem = f"Đo chu kì của một con lắc bốn lần được: {'; '.join(dec(v) for v in vals)} (giây). Xét tính đúng sai của các khẳng định:"
    return cluster(stem, items, "VD", f"T̄ = {dec(mean)}; ΔT̄ = {dec(dev)}; δ = ΔT̄/T̄·100% ≈ {round_dec(delta, 1)} %.")


def l10c2_distance(rng: random.Random) -> Built:
    v0, a, t = rng.randint(1, 8), rng.choice([2, 4, 1, 3]), rng.randint(2, 8)
    s = F(2 * v0 * t + a * t * t, 2)
    stem = f"Một vật chuyển động thẳng nhanh dần đều với vận tốc đầu {v0} m/s và gia tốc {a} m/s². Quãng đường vật đi được trong {t} s đầu là"
    fm = lambda v: dec(v) if F(v).denominator != 1 else str(F(v).numerator)  # noqa: E731
    wrong = [fm(v0 * t + a * t * t), fm(F(v0 * t) + a * t), fm(s + t), fm(F(a * t * t, 2))]
    return single(
        stem,
        fm(s) + " m",
        [w + " m" for w in wrong],
        rng,
        "TH",
        f"s = v₀t + at²/2 = {v0}·{t} + {a}·{t}²/2 = {fm(s)} m.",
    )


def l10c2_free_fall(rng: random.Random) -> Built:
    t = rng.randint(2, 6)
    h = 5 * t * t
    stem = f"Thả rơi tự do một vật từ độ cao {h} m so với mặt đất, lấy $g=10$ m/s². Thời gian vật rơi tới mặt đất là (đơn vị giây)"
    return numeric(stem, str(t), "TH", f"h = gt²/2 nên t = √(2h/g) = √(2·{h}/10) = {t} s.")


def l10c2_average_speed(rng: random.Random) -> Built:
    pairs = [
        (v1, v2, F(2 * v1 * v2, v1 + v2))
        for v1 in range(10, 100, 10)
        for v2 in range(10, 100, 10)
        if v1 != v2 and (2 * v1 * v2) % (v1 + v2) == 0
    ]
    v1, v2, vtb = rng.choice(pairs)
    stem = f"Một xe đi nửa quãng đường đầu với tốc độ {v1} km/h và nửa quãng đường còn lại với tốc độ {v2} km/h. Tốc độ trung bình của xe trên cả quãng đường là"
    wrong = [F(v1 + v2, 2), F(v1 * v2, v1 + v2), vtb + 5, vtb - 5]
    return single(
        stem,
        f"{vtb} km/h",
        [f"{w} km/h" if F(w).denominator == 1 else f"{dec(w)} km/h" for w in wrong],
        rng,
        "VD",
        f"v_tb = 2v₁v₂/(v₁+v₂) = 2·{v1}·{v2}/({v1}+{v2}) = {vtb} km/h.",
    )


def l10c2_statements(rng: random.Random) -> Built:
    v0, a, t = rng.randint(2, 8), rng.choice([2, 4]), rng.randint(2, 6)
    v = v0 + a * t
    s = F(2 * v0 * t + a * t * t, 2)
    items = mixed(rng, [
        (f"Vận tốc của vật sau {t} s là {v} m/s.", f"Vận tốc của vật sau {t} s là {v + a} m/s."),
        (f"Quãng đường vật đi được sau {t} s là {s} m.", f"Quãng đường vật đi được sau {t} s là {s + t} m."),
        (f"Hệ thức độc lập thời gian là {M('v^2-v_0^2=2as')}.", f"Hệ thức độc lập thời gian là {M('v-v_0=2as')}."),
        (f"Vận tốc trung bình trong {t} s đầu là {F(v0 + v, 2)} m/s.", f"Vận tốc trung bình trong {t} s đầu là {v} m/s."),
    ])  # fmt: skip
    stem = f"Một vật chuyển động thẳng nhanh dần đều, vận tốc đầu {v0} m/s, gia tốc {a} m/s². Xét tính đúng sai của các khẳng định:"
    return cluster(stem, items, "TH", f"v = v₀ + at = {v}; s = v₀t + at²/2 = {s}; v_tb = (v₀+v)/2 = {F(v0 + v, 2)}.")


def l10c3_acceleration(rng: random.Random) -> Built:
    m, a = rng.randint(2, 8), rng.randint(2, 6)
    f = m * a
    stem = f"Một vật khối lượng {m} kg chịu tác dụng của lực không đổi {f} N (bỏ qua ma sát). Gia tốc của vật là"
    return single(
        stem,
        f"{a} m/s²",
        [f"{f} m/s²", f"{a + m} m/s²", f"{a + 1} m/s²", f"{a * m + 1} m/s²"],
        rng,
        "NB",
        f"Định luật II Newton: a = F/m = {f}/{m} = {a} m/s².",
    )


def l10c3_friction(rng: random.Random) -> Built:
    mu, m = rng.choice([(F(1, 10), 10), (F(2, 10), 5), (F(1, 4), 8), (F(1, 2), 6), (F(3, 10), 10), (F(2, 10), 10)])
    ans = mu * m * 10
    stem = f"Một vật khối lượng {m} kg trượt trên mặt phẳng ngang có hệ số ma sát trượt $\\mu={dec(mu)}$, lấy $g=10$ m/s². Độ lớn lực ma sát trượt là (đơn vị N)"
    return numeric(stem, dec(ans), "TH", f"N = mg = {m * 10} N; F_ms = μN = {dec(mu)}·{m * 10} = {dec(ans)} N.")


def l10c3_with_friction(rng: random.Random) -> Built:
    m = rng.randint(2, 6)
    mu = rng.choice([F(1, 10), F(2, 10), F(1, 2)])
    a = rng.randint(1, 4)
    f = m * a + mu * m * 10
    if f.denominator != 1:
        raise Retry
    stem = f"Kéo vật khối lượng {m} kg trên mặt phẳng ngang bằng lực kéo nằm ngang {f} N; hệ số ma sát trượt {dec(mu)}, $g=10$ m/s². Gia tốc của vật là"
    wrong = [F(f, m), F(f, m) + F(mu * 10), a + 2, a - 1 if a > 1 else a + 3]
    return single(
        stem,
        f"{a} m/s²",
        [f"{dec(w)} m/s²" for w in wrong],
        rng,
        "VD",
        f"F - F_ms = ma ⇒ a = ({f} - {dec(mu * m * 10)})/{m} = {a} m/s².",
    )


def l10c3_statements(rng: random.Random) -> Built:
    m, mu, f = rng.randint(2, 5), rng.choice([F(1, 10), F(2, 10)]), rng.randint(10, 20)
    fms = mu * m * 10
    a = (f - fms) / m
    items = mixed(rng, [
        (f"Trọng lực tác dụng lên vật có độ lớn {m * 10} N.", f"Trọng lực tác dụng lên vật có độ lớn {m} N."),
        (f"Phản lực pháp tuyến có độ lớn {m * 10} N.", f"Phản lực pháp tuyến có độ lớn {f} N."),
        (f"Lực ma sát trượt có độ lớn {dec(fms)} N.", f"Lực ma sát trượt có độ lớn {dec(fms * 2)} N."),
        (f"Gia tốc của vật là {dec(a)} m/s².", f"Gia tốc của vật là {dec(F(f, m))} m/s²."),
    ])  # fmt: skip
    stem = f"Vật khối lượng {m} kg trên mặt phẳng ngang, hệ số ma sát trượt {dec(mu)}, chịu lực kéo ngang {f} N; lấy $g=10$ m/s². Xét tính đúng sai của các khẳng định:"
    return cluster(
        stem, items, "VD", f"P = N = mg = {m * 10} N; F_ms = μN = {dec(fms)} N; a = (F - F_ms)/m = {dec(a)} m/s²."
    )


def l10c4_work(rng: random.Random) -> Built:
    f, s = rng.randint(10, 60), rng.randint(2, 10)
    f -= f % 2
    s -= s % 2 if s > 2 else 0
    ang = rng.choice([0, 60, 90])
    cosv = {0: F(1), 60: F(1, 2), 90: F(0)}[ang]
    w = f * s * cosv
    stem = f"Một lực {f} N kéo vật dịch chuyển {s} m, lực hợp với phương dịch chuyển một góc ${ang}^\\circ$. Công của lực là"
    fm = lambda v: dec(v) if F(v).denominator != 1 else str(F(v).numerator)  # noqa: E731
    wrong = [f * s, F(f * s, 2), f + s, w + 10]
    return single(
        stem, fm(w) + " J", [fm(v) + " J" for v in wrong], rng, "TH", f"A = F·s·cosα = {f}·{s}·cos{ang}° = {fm(w)} J."
    )


def l10c4_power(rng: random.Random) -> Built:
    p, t = rng.randint(5, 40), rng.randint(2, 12)
    a = p * t
    stem = f"Một động cơ thực hiện công {a} J trong {t} s. Công suất của động cơ là (đơn vị W)"
    return numeric(stem, str(p), "NB", f"P = A/t = {a}/{t} = {p} W.")


def l10c4_fall_speed(rng: random.Random) -> Built:
    v = rng.choice([10, 20, 30])
    h = v * v // 20
    stem = (
        f"Thả vật từ độ cao {h} m so với mặt đất, bỏ qua sức cản không khí, $g=10$ m/s². Tốc độ của vật khi chạm đất là"
    )
    return single(
        stem,
        f"{v} m/s",
        [f"{v * 2} m/s", f"{v // 2} m/s", f"{h} m/s", f"{v + 10} m/s"],
        rng,
        "TH",
        f"Bảo toàn cơ năng: mgh = mv²/2 ⇒ v = √(2gh) = √(2·10·{h}) = {v} m/s.",
    )


def l10c4_energy_statements(rng: random.Random) -> Built:
    m, v, h = rng.randint(1, 4), rng.choice([2, 4, 6]), rng.randint(2, 6)
    wd, wt = F(m * v * v, 2), m * 10 * h
    items = mixed(rng, [
        (f"Động năng của vật là {wd} J.", f"Động năng của vật là {m * v * v * 2} J."),
        (f"Thế năng của vật so với mặt đất là {wt} J.", f"Thế năng của vật so với mặt đất là {wt * 2} J."),
        (f"Cơ năng của vật là {wd + wt} J.", f"Cơ năng của vật là {wd} J."),
        ("Khi chỉ có trọng lực sinh công, cơ năng của vật được bảo toàn.", "Khi chỉ có trọng lực sinh công, cơ năng của vật luôn tăng."),
    ])  # fmt: skip
    stem = f"Một vật khối lượng {m} kg ở độ cao {h} m, đang chuyển động với tốc độ {v} m/s; lấy $g=10$ m/s², gốc thế năng ở mặt đất. Xét tính đúng sai của các khẳng định:"
    return cluster(stem, items, "TH", f"Wđ = mv²/2 = {wd} J; Wt = mgh = {wt} J; W = {wd + wt} J.")


def l10c5_momentum(rng: random.Random) -> Built:
    m, v = rng.randint(2, 10), rng.randint(3, 20)
    stem = f"Một vật khối lượng {m} kg chuyển động với vận tốc {v} m/s. Độ lớn động lượng của vật là"
    return single(
        stem,
        f"{m * v} kg·m/s",
        [
            f"{m * v * v // 2 if (m * v * v) % 2 == 0 else m * v + 1} kg·m/s",
            f"{m + v} kg·m/s",
            f"{v - m + 1 if v - m + 1 != m * v else 7} kg·m/s",
            f"{2 * m * v} kg·m/s",
        ],
        rng,
        "NB",
        f"p = mv = {m}·{v} = {m * v} kg·m/s.",
    )


def l10c5_inelastic(rng: random.Random) -> Built:
    options = [
        (m1, v1, m2, v2)
        for m1 in (1, 2, 3, 4)
        for m2 in (1, 2, 3, 4)
        for v1 in range(2, 9)
        for v2 in range(0, 4)
        if (m1 * v1 + m2 * v2) % (m1 + m2) == 0 and v1 > v2
    ]
    m1, v1, m2, v2 = rng.choice(options)
    v = (m1 * v1 + m2 * v2) // (m1 + m2)
    stem = f"Vật $m_1={m1}$ kg chuyển động với vận tốc {v1} m/s đến va chạm mềm vào vật $m_2={m2}$ kg đang chuyển động cùng chiều với vận tốc {v2} m/s. Vận tốc của hai vật ngay sau va chạm là (đơn vị m/s)"
    return numeric(stem, str(v), "VD", f"Bảo toàn động lượng: ({m1}+{m2})v = {m1}·{v1} + {m2}·{v2} ⇒ v = {v} m/s.")


def l10c5_impulse(rng: random.Random) -> Built:
    m, v1, v2, dt = rng.randint(1, 4), rng.randint(0, 3), rng.randint(6, 12), rng.choice([1, 2, 4])
    f = F(m * (v2 - v1), dt)
    stem = f"Một vật khối lượng {m} kg đang có vận tốc {v1} m/s, chịu tác dụng của lực không đổi cùng hướng chuyển động trong {dt} s thì vận tốc tăng đến {v2} m/s. Độ lớn lực tác dụng là"
    fm = lambda v: dec(v) if F(v).denominator != 1 else str(F(v).numerator)  # noqa: E731
    wrong = [m * (v2 - v1), F(m * (v2 + v1), dt), f + 1, f * 2]
    return single(
        stem,
        fm(f) + " N",
        [fm(w) + " N" for w in wrong],
        rng,
        "TH",
        f"FΔt = mΔv ⇒ F = {m}·({v2}-{v1})/{dt} = {fm(f)} N.",
    )


def l10c5_collision_statements(rng: random.Random) -> Built:
    m1, v1, m2 = rng.choice([(2, 6, 1), (3, 4, 1), (1, 6, 2), (2, 3, 4)])
    v = F(m1 * v1, m1 + m2)
    loss = F(1, 2) * m1 * v1 * v1 - F(1, 2) * (m1 + m2) * v * v
    fm = lambda x: dec(x) if F(x).denominator != 1 else str(F(x).numerator)  # noqa: E731
    items = mixed(rng, [
        ("Động lượng của hệ được bảo toàn.", "Động lượng của hệ không được bảo toàn."),
        (f"Vận tốc của hệ sau va chạm là {fm(v)} m/s.", f"Vận tốc của hệ sau va chạm là {fm(v + 1)} m/s."),
        (f"Động năng của hệ giảm {fm(loss)} J.", f"Động năng của hệ giảm {fm(loss + 2)} J."),
        ("Va chạm mềm có động năng của hệ giảm.", "Va chạm mềm có động năng của hệ được bảo toàn."),
    ])  # fmt: skip
    stem = f"Vật $m_1={m1}$ kg có vận tốc {v1} m/s va chạm mềm vào vật $m_2={m2}$ kg đang đứng yên. Xét tính đúng sai của các khẳng định:"
    return cluster(stem, items, "VD", f"m₁v₁ = (m₁+m₂)v ⇒ v = {fm(v)}; ΔW = {fm(loss)} J.")


def l10c6_omega(rng: random.Random) -> Built:
    t = rng.choice([F(1, 2), F(1, 4), F(2), F(1)])
    w = F(2) / t
    stem = f"Một chất điểm chuyển động tròn đều với chu kì ${dec(t)}$ s. Tốc độ góc của chất điểm là"
    wrong = [pi_tex(1 / t), pi_tex(w * 2), pi_tex(w / 2), pi_tex(t)]
    return single(
        stem,
        M(pi_tex(w) + "\\text{ rad/s}"),
        [M(x + "\\text{ rad/s}") for x in wrong],
        rng,
        "NB",
        f"ω = 2π/T = 2π/{dec(t)} = {pi_tex(w)} rad/s.",
    )


def l10c6_centripetal(rng: random.Random) -> Built:
    r = rng.choice([2, 4, 5, 10])
    v = rng.randint(2, 10)
    if (v * v) % r:
        raise Retry
    a = v * v // r
    stem = f"Một chất điểm chuyển động tròn đều trên đường tròn bán kính {r} m với tốc độ {v} m/s. Gia tốc hướng tâm của chất điểm là (đơn vị m/s²)"
    return numeric(stem, str(a), "TH", f"a_ht = v²/r = {v}²/{r} = {a} m/s².")


def l10c6_rpm(rng: random.Random) -> Built:
    n = rng.choice([60, 120, 180, 240, 300])
    f = F(n, 60)
    stem = f"Một bánh xe quay đều {n} vòng mỗi phút. Tần số quay của bánh xe là"
    return single(
        stem,
        f"{f} Hz",
        [f"{n} Hz", f"{F(1, f)} Hz" if f != 1 else "2 Hz", f"{f * 2} Hz", f"{f + 1} Hz"],
        rng,
        "NB",
        f"f = n/60 = {n}/60 = {f} Hz.",
    )


def l10c6_statements(rng: random.Random) -> Built:
    t, r = rng.choice([F(1, 2), F(1), F(2)]), rng.choice([F(1, 2), F(1), F(2)])
    w = F(2) / t
    v = w * r
    items = mixed(rng, [
        (f"Tần số quay là {tex(1 / t)} Hz.", f"Tần số quay là {tex(t)} Hz." if t != 1 else "Tần số quay là 2 Hz."),
        (M(f"\\omega={pi_tex(w)}") + " rad/s.", M(f"\\omega={pi_tex(w * 2)}") + " rad/s."),
        (M(f"v={pi_tex(v)}") + " m/s.", M(f"v={pi_tex(v / 2)}") + " m/s."),
        ("Gia tốc hướng tâm luôn hướng vào tâm quỹ đạo.", "Gia tốc hướng tâm luôn hướng theo phương tiếp tuyến."),
    ])  # fmt: skip
    stem = f"Chất điểm chuyển động tròn đều với chu kì {dec(t)} s trên quỹ đạo bán kính {dec(r)} m. Xét tính đúng sai của các khẳng định:"
    return cluster(stem, items, "TH", f"f = 1/T; ω = 2π/T = {pi_tex(w)}; v = ωr = {pi_tex(v)}; a_ht hướng vào tâm.")


def l10c7_hydrostatic(rng: random.Random) -> Built:
    rho, h = rng.choice([1000, 800, 1200]), rng.choice([2, 3, 5, 10])
    p = rho * 10 * h
    stem = f"Một điểm ở độ sâu {h} m trong chất lỏng có khối lượng riêng {rho} kg/m³ (bỏ qua áp suất khí quyển, $g=10$ m/s²). Áp suất do chất lỏng gây ra tại điểm đó là"
    return single(
        stem,
        f"{p} Pa",
        [f"{rho * h} Pa", f"{p * 10} Pa", f"{p // 2} Pa", f"{rho + 10 * h} Pa"],
        rng,
        "TH",
        f"p = ρgh = {rho}·10·{h} = {p} Pa.",
    )


def l10c7_spring(rng: random.Random) -> Built:
    k, dl = rng.choice([(100, F(5, 100)), (200, F(2, 100)), (50, F(10, 100)), (400, F(1, 100))])
    f = k * dl
    stem = f"Một lò xo có độ cứng {k} N/m bị nén một đoạn {dec(dl)} m. Độ lớn lực đàn hồi của lò xo là (đơn vị N)"
    return numeric(
        stem, dec(f) if f.denominator != 1 else str(int(f)), "TH", f"F = k|Δl| = {k}·{dec(dl)} = {dec(f)} N."
    )


def l10c7_pressure(rng: random.Random) -> Built:
    f, s = rng.choice([(600, F(2, 100)), (300, F(1, 100)), (800, F(4, 100)), (120, F(2, 100))])
    p = f / s
    stem = f"Một lực ép vuông góc {f} N tác dụng lên diện tích {dec(s)} m². Áp suất do lực này gây ra là"
    return single(
        stem,
        f"{int(p)} Pa",
        [f"{int(f * s)} Pa", f"{int(p * 10)} Pa", f"{int(p) // 2} Pa", f"{f + int(s * 100)} Pa"],
        rng,
        "TH",
        f"p = F/S = {f}/{dec(s)} = {int(p)} Pa.",
    )


def l10c7_statements(rng: random.Random) -> Built:
    rho, v = rng.choice([1000, 800]), rng.choice([F(1, 1000), F(2, 1000), F(5, 1000)])
    fa = rho * 10 * v
    items = mixed(rng, [
        (f"Lực đẩy Archimedes tác dụng lên vật chìm hoàn toàn là {dec(fa)} N.", f"Lực đẩy Archimedes tác dụng lên vật chìm hoàn toàn là {dec(fa * 10)} N."),
        ("Vật có khối lượng riêng lớn hơn chất lỏng thì chìm.", "Vật có khối lượng riêng lớn hơn chất lỏng thì nổi."),
        ("Áp suất chất lỏng tăng theo độ sâu.", "Áp suất chất lỏng không phụ thuộc độ sâu."),
        (f"Thể tích phần chìm là {dec(v * 1000)} lít.", f"Thể tích phần chìm là {dec(v * 100)} lít."),
    ])  # fmt: skip
    stem = f"Một vật chìm hoàn toàn trong chất lỏng khối lượng riêng {rho} kg/m³, thể tích vật {dec(v)} m³; lấy $g=10$ m/s². Xét tính đúng sai của các khẳng định:"
    return cluster(stem, items, "TH", f"F_A = ρgV = {rho}·10·{dec(v)} = {dec(fa)} N; 1 m³ = 1000 lít.")


# =====================================================================================================================
# VẬT LÍ 11
# =====================================================================================================================


def l11c1_period(rng: random.Random) -> Built:
    s = rng.choice([5, 10])
    m = rng.choice([1, 2, 4])
    k = m * s * s
    t = F(2, s)
    stem = f"Con lắc lò xo có vật nặng khối lượng {m} kg và lò xo độ cứng {k} N/m. Chu kì dao động của con lắc là"
    wrong = [pi_tex(F(2) * s), pi_tex(t * 2), pi_tex(F(1, s)), pi_tex(F(2, 1) * 1)]
    return single(
        stem,
        M(pi_tex(t) + "\\text{ s}"),
        [M(w + "\\text{ s}") for w in wrong],
        rng,
        "TH",
        f"T = 2π√(m/k) = 2π√({m}/{k}) = {pi_tex(t)} s.",
    )


def l11c1_max(rng: random.Random) -> Built:
    a, w = rng.randint(2, 10), rng.randint(2, 10)
    if rng.random() < 0.5:
        ans, name, unit, formula = a * w, "tốc độ cực đại", "cm/s", f"v_max = ωA = {w}·{a}"
    else:
        ans, name, unit, formula = a * w * w, "độ lớn gia tốc cực đại", "cm/s²", f"a_max = ω²A = {w}²·{a}"
    stem = f"Một vật dao động điều hòa theo phương trình $x={a}\\cos({w}t)$ (cm; t tính bằng giây). {name.capitalize()} của vật là (đơn vị {unit})"
    return numeric(stem, str(ans), "TH", f"{formula} = {ans} {unit}.")


def l11c1_initial_position(rng: random.Random) -> Built:
    a = rng.choice([4, 6, 8, 10])
    phi, cosv, ptex = rng.choice(
        [
            ("", F(1), "0"),
            ("\\dfrac{\\pi}{3}", F(1, 2), "π/3"),
            ("\\dfrac{\\pi}{2}", F(0), "π/2"),
            ("\\dfrac{2\\pi}{3}", F(-1, 2), "2π/3"),
            ("\\pi", F(-1), "π"),
        ]
    )
    x0 = a * cosv
    stem = f"Một vật dao động điều hòa có phương trình $x={a}\\cos\\left(2\\pi t{'+' + phi if phi else ''}\\right)$ (cm). Li độ của vật tại thời điểm $t=0$ là"
    fm = lambda v: str(int(v)) if F(v).denominator == 1 else dec(v)  # noqa: E731
    wrong = [a, -x0 if x0 else a // 2, a * (1 - cosv) if cosv != 1 else 0, x0 + 1]
    return single(
        stem, fm(x0) + " cm", [fm(w) + " cm" for w in wrong], rng, "TH", f"x(0) = {a}cos({ptex}) = {fm(x0)} cm."
    )


def l11c1_statements(rng: random.Random) -> Built:
    a, k = rng.randint(3, 8), rng.choice([2, 4])
    items = mixed(rng, [
        (f"Biên độ dao động là {a} cm.", f"Biên độ dao động là {2 * a} cm."),
        (f"Chu kì dao động là {tex(F(2, k))} s.", f"Chu kì dao động là {tex(F(k, 2))} s."),
        (f"Tần số dao động là {tex(F(k, 2))} Hz.", f"Tần số dao động là {tex(F(2, k))} Hz."),
        (f"Tốc độ cực đại của vật là {M(pi_tex(F(k * a)))} cm/s.", f"Tốc độ cực đại của vật là {M(pi_tex(F(a)))} cm/s."),
    ])  # fmt: skip
    stem = f"Một vật dao động điều hòa theo phương trình $x={a}\\cos({k}\\pi t+\\frac{{\\pi}}{{3}})$ (cm; t tính bằng giây). Xét tính đúng sai của các khẳng định:"
    return cluster(
        stem,
        items,
        "TH",
        f"A = {a} cm; ω = {k}π rad/s nên T = 2π/ω = {tex(F(2, k))} s, f = {tex(F(k, 2))} Hz, v_max = ωA = {pi_tex(F(k * a))} cm/s.",
    )


def l11c2_wavelength(rng: random.Random) -> Built:
    f, lam = rng.choice([10, 20, 40, 50]), rng.choice([F(1, 2), F(1, 4), F(1), F(2)])
    v = f * lam
    stem = f"Một sóng cơ lan truyền với tốc độ {int(v) if v.denominator == 1 else dec(v)} m/s, tần số {f} Hz. Bước sóng của sóng là"
    fm = lambda x: dec(x) if F(x).denominator != 1 else str(F(x).numerator)  # noqa: E731
    wrong = [lam * 2, lam / 2 if lam != F(1, 4) else F(1, 8), v * f, lam + 1]
    return single(
        stem, fm(lam) + " m", [fm(w) + " m" for w in wrong], rng, "NB", f"λ = v/f = {fm(v)}/{f} = {fm(lam)} m."
    )


def l11c2_speed(rng: random.Random) -> Built:
    lam, f = rng.choice([F(1, 2), F(1, 4), F(1), F(2), F(3, 2)]), rng.choice([10, 20, 40])
    v = lam * f
    stem = f"Một sóng cơ có bước sóng {dec(lam)} m và tần số {f} Hz. Tốc độ truyền sóng là (đơn vị m/s)"
    return numeric(
        stem,
        dec(v) if v.denominator != 1 else str(int(v)),
        "NB",
        f"v = λf = {dec(lam)}·{f} = {dec(v) if v.denominator != 1 else int(v)} m/s.",
    )


def l11c2_em_wave(rng: random.Random) -> Built:
    lam = rng.choice([1, 3, 30, 300])
    f = F(3 * 10**8, lam)
    stem = f"Một sóng điện từ trong chân không có bước sóng {lam} m (tốc độ ánh sáng $c=3\\cdot10^8$ m/s). Tần số của sóng là"
    wrong = [f * 10, f / 10, F(lam * 3 * 10**8), f * 3]
    return single(
        stem,
        M(sci(f) + "\\text{ Hz}"),
        [M(sci(w) + "\\text{ Hz}") for w in wrong],
        rng,
        "TH",
        f"f = c/λ = 3·10⁸/{lam} = {sci(f).replace(chr(92), '')} Hz.",
    )


def l11c2_phase_statements(rng: random.Random) -> Built:
    v, f = rng.choice([(2, 4), (4, 8), (6, 12)])
    lam = F(v, f)
    k = rng.choice([1, 2, 3, 4])
    d = lam * k / 4
    dphi = 2 * d / lam
    items = mixed(rng, [
        (f"Bước sóng là {dec(lam)} m.", f"Bước sóng là {dec(lam * 2)} m."),
        (f"Chu kì sóng là {tex(F(1, f))} s.", f"Chu kì sóng là {tex(F(f))} s."),
        (f"Hai điểm trên phương truyền cách nhau {dec(d)} m dao động lệch pha {M(pi_tex(dphi))}.", f"Hai điểm trên phương truyền cách nhau {dec(d)} m dao động lệch pha {M(pi_tex(dphi * 2))}."),
        ("Hai điểm cách nhau một bước sóng dao động cùng pha.", "Hai điểm cách nhau một bước sóng dao động ngược pha."),
    ])  # fmt: skip
    stem = f"Một sóng cơ có tốc độ truyền {v} m/s và tần số {f} Hz. Xét tính đúng sai của các khẳng định:"
    return cluster(
        stem, items, "VD", f"λ = v/f = {dec(lam)} m; T = 1/f; Δφ = 2πd/λ = {pi_tex(dphi)}; cách nhau λ thì cùng pha."
    )


def l11c3_coulomb(rng: random.Random) -> Built:
    q1, q2, r = rng.choice([(1, 1, F(1, 10)), (2, 3, F(3, 10)), (2, 2, F(2, 10)), (4, 1, F(2, 10)), (3, 3, F(3, 10))])
    f = F(9, 1000) * q1 * q2 / (r * r)
    stem = f"Hai điện tích điểm $q_1={q1}\\ \\mu C$ và $q_2={q2}\\ \\mu C$ đặt trong chân không cách nhau {dec(r)} m. Lực tương tác giữa chúng có độ lớn là (lấy $k=9\\cdot10^9$ N·m²/C²)"
    wrong = [f * 10, f / 10, f * 2, F(9, 1000) * q1 * q2 / r]
    return single(
        stem,
        dec(f) + " N",
        [dec(w) + " N" for w in wrong],
        rng,
        "TH",
        f"F = k|q₁q₂|/r² = 9·10⁹·{q1}·10⁻⁶·{q2}·10⁻⁶/{dec(r)}² = {dec(f)} N.",
    )


def l11c3_field(rng: random.Random) -> Built:
    q, r = rng.choice([(4, F(2, 10)), (1, F(1, 10)), (2, F(1, 10)), (4, F(3, 10)), (1, F(3, 10))])
    e = 9 * q / (r * r)
    if e.denominator != 1 or e > 9999:
        raise Retry
    stem = f"Một điện tích điểm $q={q}\\ nC$ đặt trong chân không. Cường độ điện trường tại điểm cách điện tích {dec(r)} m có độ lớn là (đơn vị V/m, lấy $k=9\\cdot10^9$ N·m²/C²)"
    return numeric(stem, str(int(e)), "TH", f"E = k|q|/r² = 9·10⁹·{q}·10⁻⁹/{dec(r)}² = {int(e)} V/m.")


def l11c3_voltage(rng: random.Random) -> Built:
    e, d = rng.choice([100, 200, 500, 1000]), rng.choice([F(1, 100), F(2, 100), F(5, 100), F(10, 100)])
    u = e * d
    stem = (
        f"Điện trường đều có cường độ {e} V/m. Hiệu điện thế giữa hai điểm cách nhau {dec(d)} m dọc theo đường sức là"
    )
    fm = lambda v: dec(v) if F(v).denominator != 1 else str(F(v).numerator)  # noqa: E731
    return single(
        stem,
        fm(u) + " V",
        [fm(e * d * 10) + " V", fm(e / d) + " V", fm(u / 2) + " V", fm(e + d) + " V"],
        rng,
        "TH",
        f"U = Ed = {e}·{dec(d)} = {fm(u)} V.",
    )


def l11c3_statements(rng: random.Random) -> Built:
    q, e, d = rng.choice([(2, 100, F(1, 10)), (4, 200, F(1, 10)), (2, 500, F(2, 10))])
    f = F(q, 10**6) * e
    work = f * d
    items = mixed(rng, [
        ("Lực điện tác dụng lên điện tích có độ lớn " + M(sci(f)) + " N.", "Lực điện tác dụng lên điện tích có độ lớn " + M(sci(f * 10)) + " N."),
        ("Công của lực điện khi điện tích dịch chuyển " + dec(d) + " m dọc theo đường sức là " + M(sci(work)) + " J.", "Công của lực điện khi điện tích dịch chuyển " + dec(d) + " m dọc theo đường sức là " + M(sci(work * 10)) + " J."),
        ("Điện tích dương chịu lực điện cùng hướng với vectơ cường độ điện trường.", "Điện tích dương chịu lực điện ngược hướng với vectơ cường độ điện trường."),
        ("Khi khoảng cách đến điện tích điểm tăng gấp đôi, cường độ điện trường giảm 4 lần.", "Khi khoảng cách đến điện tích điểm tăng gấp đôi, cường độ điện trường giảm 2 lần."),
    ])  # fmt: skip
    stem = f"Điện tích $q={q}\\ \\mu C$ đặt trong điện trường đều có cường độ {e} V/m. Xét tính đúng sai của các khẳng định:"
    return cluster(stem, items, "TH", f"F = qE = {sci(f)} N; A = Fd = {sci(work)} J; E ~ 1/r².")


def l11c4_parallel(rng: random.Random) -> Built:
    pairs = [(a, b) for a in (3, 4, 6, 12, 20, 30) for b in (6, 12, 20, 30, 60) if a != b and (a * b) % (a + b) == 0]
    r1, r2 = rng.choice(pairs)
    rt = F(r1 * r2, r1 + r2)
    stem = f"Hai điện trở $R_1={r1}\\ \\Omega$ và $R_2={r2}\\ \\Omega$ mắc song song. Điện trở tương đương của đoạn mạch là"
    return single(
        stem,
        f"{rt} Ω",
        [f"{r1 + r2} Ω", f"{F(r1 + r2, 2)} Ω", f"{rt + 1} Ω", f"{abs(r1 - r2)} Ω"],
        rng,
        "NB",
        f"1/R = 1/{r1} + 1/{r2} ⇒ R = {r1}·{r2}/({r1}+{r2}) = {rt} Ω.",
    )


def l11c4_current(rng: random.Random) -> Built:
    r, i, rin = rng.randint(2, 10), rng.randint(1, 4), rng.choice([1, 2])
    e = i * (r + rin)
    stem = f"Nguồn điện có suất điện động {e} V, điện trở trong {rin} Ω nối với điện trở ngoài {r} Ω. Cường độ dòng điện trong mạch là (đơn vị A)"
    return numeric(stem, str(i), "TH", f"I = ξ/(R + r) = {e}/({r}+{rin}) = {i} A.")


def l11c4_power(rng: random.Random) -> Built:
    i, r = rng.randint(2, 5), rng.randint(2, 10)
    p = i * i * r
    stem = f"Dòng điện {i} A chạy qua điện trở {r} Ω. Công suất tỏa nhiệt trên điện trở là"
    return single(
        stem,
        f"{p} W",
        [f"{i * r} W", f"{i * r * 2} W", f"{p * 2} W", f"{i + r} W"],
        rng,
        "TH",
        f"P = I²R = {i}²·{r} = {p} W.",
    )


def l11c4_series_statements(rng: random.Random) -> Built:
    r1, r2, rin, i = rng.randint(2, 6), rng.randint(2, 6), rng.choice([1, 2]), rng.randint(1, 3)
    e = i * (r1 + r2 + rin)
    items = mixed(rng, [
        (f"Điện trở tương đương mạch ngoài là {r1 + r2} Ω.", f"Điện trở tương đương mạch ngoài là {F(r1 * r2, r1 + r2)} Ω."),
        (f"Cường độ dòng điện trong mạch là {i} A.", f"Cường độ dòng điện trong mạch là {i + 1} A."),
        (f"Hiệu điện thế giữa hai đầu {M('R_1')} là {i * r1} V.", f"Hiệu điện thế giữa hai đầu {M('R_1')} là {e} V."),
        (f"Công suất tỏa nhiệt trên {M('R_2')} là {i * i * r2} W.", f"Công suất tỏa nhiệt trên {M('R_2')} là {i * r2} W."),
    ])  # fmt: skip
    stem = f"Nguồn điện suất điện động {e} V, điện trở trong {rin} Ω mắc nối tiếp với $R_1={r1}\\ \\Omega$ và $R_2={r2}\\ \\Omega$. Xét tính đúng sai của các khẳng định:"
    if F(r1 * r2, r1 + r2) == r1 + r2:
        raise Retry
    return cluster(
        stem,
        items,
        "VD",
        f"R_N = R₁ + R₂ = {r1 + r2} Ω; I = ξ/(R_N + r) = {i} A; U₁ = IR₁ = {i * r1} V; P₂ = I²R₂ = {i * i * r2} W.",
    )


# =====================================================================================================================
# VẬT LÍ 12
# =====================================================================================================================


def l12c1_heat(rng: random.Random) -> Built:
    m, dt = rng.choice([(1, 10), (2, 25), (5, 10), (2, 50), (0, 0)][:4])
    q = F(42, 10) * m * dt  # kJ
    stem = f"Cần cung cấp một nhiệt lượng bao nhiêu để đun {m} kg nước tăng thêm {dt} °C? Biết nhiệt dung riêng của nước là 4200 J/(kg·K)."
    fm = lambda v: dec(v) if F(v).denominator != 1 else str(F(v).numerator)  # noqa: E731
    return single(
        stem,
        fm(q) + " kJ",
        [
            fm(q * 10) + " kJ",
            fm(q / 10 if q / 10 != q else q + 1) + " kJ",
            fm(F(42, 10) * (m + dt)) + " kJ",
            fm(q * 2) + " kJ",
        ],
        rng,
        "TH",
        f"Q = mcΔt = {m}·4200·{dt} = {fm(q * 1000)} J = {fm(q)} kJ.",
    )


def l12c1_melting(rng: random.Random) -> Built:
    m = rng.choice([F(1, 2), F(1), F(2)])
    q = F(334) * m
    stem = f"Nhiệt lượng cần cung cấp để làm nóng chảy hoàn toàn {dec(m)} kg nước đá ở 0 °C là bao nhiêu kJ? Biết nhiệt nóng chảy riêng của nước đá là $3{{,}}34\\cdot10^5$ J/kg."
    return numeric(
        stem,
        dec(q) if q.denominator != 1 else str(int(q)),
        "TH",
        f"Q = λm = 3,34·10⁵·{dec(m)} = {dec(q) if q.denominator != 1 else int(q)}·10³ J.",
    )


def l12c1_equilibrium(rng: random.Random) -> Built:
    options = [
        (m1, t1, m2, t2)
        for m1 in (1, 2, 3)
        for m2 in (1, 2, 3)
        for t1 in (60, 70, 80, 90)
        for t2 in (10, 20, 30)
        if (m1 * t1 + m2 * t2) % (m1 + m2) == 0 and m1 != m2
    ]
    m1, t1, m2, t2 = rng.choice(options)
    t = (m1 * t1 + m2 * t2) // (m1 + m2)
    stem = f"Trộn {m1} kg nước ở {t1} °C với {m2} kg nước ở {t2} °C (bỏ qua mất mát nhiệt). Nhiệt độ cân bằng của hỗn hợp là"
    return single(
        stem,
        f"{t} °C",
        [f"{(t1 + t2) // 2} °C", f"{t + 5} °C", f"{t - 5} °C", f"{t1 - t2} °C"],
        rng,
        "VD",
        f"m₁c(t₁ - t) = m₂c(t - t₂) ⇒ t = ({m1}·{t1} + {m2}·{t2})/({m1}+{m2}) = {t} °C.",
    )


def l12c1_statements(rng: random.Random) -> Built:
    tc = rng.choice([27, 37, 47, 100])
    m = rng.choice([F(1, 10), F(1, 5)])
    q = 2300 * m
    items = mixed(rng, [
        (f"{tc} °C ứng với {tc + 273} K.", f"{tc} °C ứng với {tc - 273} K."),
        (f"Nhiệt lượng để hóa hơi hoàn toàn {dec(m)} kg nước ở 100 °C là {dec(q)} kJ (nhiệt hóa hơi riêng {M('2{,}3\\cdot10^6')} J/kg).", f"Nhiệt lượng để hóa hơi hoàn toàn {dec(m)} kg nước ở 100 °C là {dec(q * 10)} kJ (nhiệt hóa hơi riêng {M('2{,}3\\cdot10^6')} J/kg)."),
        ("Nhiệt độ của vật càng cao thì động năng trung bình của các phân tử cấu tạo nên vật càng lớn.", "Nhiệt độ của vật càng cao thì động năng trung bình của các phân tử cấu tạo nên vật càng nhỏ."),
        ("Trong quá trình nóng chảy, nhiệt độ của chất rắn kết tinh không đổi.", "Trong quá trình nóng chảy, nhiệt độ của chất rắn kết tinh luôn tăng."),
    ])  # fmt: skip
    stem = "Xét tính đúng sai của các khẳng định sau:"
    return cluster(
        stem,
        items,
        "TH",
        f"T(K) = t(°C) + 273; Q = Lm = 2,3·10⁶·{dec(m)} J = {dec(q)} kJ; chất rắn kết tinh nóng chảy ở nhiệt độ không đổi.",
    )


def l12c2_boyle(rng: random.Random) -> Built:
    p1, v1, v2 = rng.choice([(1, 6, 2), (2, 9, 3), (3, 8, 4), (2, 10, 4), (4, 6, 3)])
    p2 = F(p1 * v1, v2)
    stem = f"Một lượng khí lí tưởng ở nhiệt độ không đổi có áp suất {p1} atm khi thể tích {v1} lít. Khi thể tích giảm còn {v2} lít thì áp suất của khí là"
    fm = lambda v: dec(v) if F(v).denominator != 1 else str(F(v).numerator)  # noqa: E731
    return single(
        stem,
        fm(p2) + " atm",
        [
            fm(F(p1 * v2, v1)) + " atm" if F(p1 * v2, v1).denominator in (1, 2, 4, 5, 10, 20) else fm(p2 + 1) + " atm",
            fm(p2 + 1) + " atm",
            fm(p1 + v1 - v2) + " atm",
            fm(p2 * 2) + " atm",
        ],
        rng,
        "TH",
        f"Định luật Boyle: p₁V₁ = p₂V₂ ⇒ p₂ = {p1}·{v1}/{v2} = {fm(p2)} atm.",
    )


def l12c2_charles(rng: random.Random) -> Built:
    t1, t2, v1 = rng.choice([(300, 400, 6), (300, 450, 4), (250, 500, 5), (200, 300, 8)])
    v2 = F(v1 * t2, t1)
    stem = f"Một lượng khí lí tưởng biến đổi đẳng áp: ở 27 °C... xem như nhiệt độ tuyệt đối {t1} K có thể tích {v1} lít; khi nhiệt độ tuyệt đối tăng đến {t2} K thì thể tích là (đơn vị lít)"
    stem = f"Một lượng khí lí tưởng biến đổi đẳng áp: ở nhiệt độ tuyệt đối {t1} K có thể tích {v1} lít; khi nhiệt độ tuyệt đối tăng đến {t2} K thì thể tích là (đơn vị lít)"
    return numeric(
        stem,
        dec(v2) if v2.denominator != 1 else str(int(v2)),
        "TH",
        f"Định luật Charles: V₁/T₁ = V₂/T₂ ⇒ V₂ = {v1}·{t2}/{t1} = {dec(v2) if v2.denominator != 1 else int(v2)} lít.",
    )


def l12c2_combined(rng: random.Random) -> Built:
    options = [
        (p1, v1, t1, v2, t2)
        for p1 in (1, 2)
        for v1 in (6, 12)
        for t1 in (300, 600)
        for v2 in (3, 4, 6)
        for t2 in (300, 450, 600, 900)
        if (p1 * v1 * t2) % (v2 * t1) == 0 and (v1, t1) != (v2, t2)
    ]
    p1, v1, t1, v2, t2 = rng.choice(options)
    p2 = F(p1 * v1 * t2, v2 * t1)
    stem = f"Một lượng khí lí tưởng có $p_1={p1}$ atm, $V_1={v1}$ lít, $T_1={t1}$ K. Khi $V_2={v2}$ lít và $T_2={t2}$ K thì áp suất $p_2$ bằng"
    wrong = [F(p1 * v1 * t1, v2 * t2), p2 + 1, p2 * 2, F(p1 * v2 * t2, v1 * t1)]
    fm = lambda v: dec(v) if F(v).denominator != 1 else str(F(v).numerator)  # noqa: E731
    return single(
        stem,
        fm(p2) + " atm",
        [fm(w) + " atm" for w in wrong],
        rng,
        "VD",
        f"p₁V₁/T₁ = p₂V₂/T₂ ⇒ p₂ = {p1}·{v1}·{t2}/({v2}·{t1}) = {fm(p2)} atm.",
    )


def l12c2_statements(rng: random.Random) -> Built:
    items = mixed(rng, [
        ("Trong quá trình đẳng nhiệt của một lượng khí xác định, nếu thể tích tăng gấp đôi thì áp suất giảm một nửa.", "Trong quá trình đẳng nhiệt của một lượng khí xác định, nếu thể tích tăng gấp đôi thì áp suất tăng gấp đôi."),
        ("Trong quá trình đẳng tích, áp suất tỉ lệ thuận với nhiệt độ tuyệt đối.", "Trong quá trình đẳng tích, áp suất tỉ lệ thuận với nhiệt độ Celsius."),
        ("Trong quá trình đẳng áp, thể tích tỉ lệ thuận với nhiệt độ tuyệt đối.", "Trong quá trình đẳng áp, thể tích tỉ lệ nghịch với nhiệt độ tuyệt đối."),
        ("Phương trình trạng thái của khí lí tưởng: " + M("\\dfrac{pV}{T}=\\text{hằng số}") + ".", "Phương trình trạng thái của khí lí tưởng: " + M("pVT=\\text{hằng số}") + "."),
    ])  # fmt: skip
    stem = "Xét tính đúng sai của các khẳng định sau về khí lí tưởng:"
    return cluster(
        stem,
        items,
        "TH",
        "Đẳng nhiệt: pV = const; đẳng tích: p/T = const; đẳng áp: V/T = const; pV/T = const (T là nhiệt độ tuyệt đối).",
    )


def l12c3_force(rng: random.Random) -> Built:
    b, i, length, ang = rng.choice(
        [(F(1, 5), 5, F(1, 2), 30), (F(1, 2), 4, F(1, 2), 30), (F(1, 10), 10, 1, 30), (F(3, 10), 10, F(1, 5), 90)]
    )
    s = F(1, 2) if ang == 30 else F(1)
    f = b * i * length * s
    stem = f"Đoạn dây dẫn thẳng dài {dec(F(length))} m mang dòng điện {i} A đặt trong từ trường đều có cảm ứng từ {dec(b)} T, dây hợp với đường sức từ góc ${ang}^\\circ$. Độ lớn lực từ tác dụng lên đoạn dây là"
    fm = lambda v: dec(v) if F(v).denominator != 1 else str(F(v).numerator)  # noqa: E731
    wrong = [b * i * length, f * 2, f + F(1, 10), b * i * length * (1 - s) if s != 1 else b * i * length * F(1, 2)]
    return single(
        stem,
        fm(f) + " N",
        [fm(w) + " N" for w in wrong],
        rng,
        "TH",
        f"F = BIl sinα = {dec(b)}·{i}·{dec(F(length))}·sin{ang}° = {fm(f)} N.",
    )


def l12c3_numeric(rng: random.Random) -> Built:
    b, i, length = rng.choice(
        [(F(2, 10), 5, F(1, 2)), (F(1, 10), 10, F(1, 2)), (F(5, 10), 4, F(1, 2)), (F(1, 5), 10, F(1, 2))]
    )
    f = b * i * length
    stem = f"Đoạn dây dẫn thẳng dài {dec(length)} m mang dòng điện {i} A đặt vuông góc với các đường sức từ của từ trường đều có cảm ứng từ {dec(b)} T. Lực từ tác dụng lên đoạn dây có độ lớn là (đơn vị N)"
    return numeric(
        stem, dec(f) if f.denominator != 1 else str(int(f)), "TH", f"F = BIl = {dec(b)}·{i}·{dec(length)} = {dec(f)} N."
    )


def l12c3_straight_wire(rng: random.Random) -> Built:
    i, r = rng.choice([(10, F(1, 10)), (5, F(1, 10)), (20, F(2, 10)), (10, F(2, 10))])
    b = F(2, 10**7) * i / r
    stem = f"Dòng điện {i} A chạy trong dây dẫn thẳng dài vô hạn đặt trong chân không. Cảm ứng từ tại điểm cách dây {dec(r)} m là (lấy $B=2\\cdot10^{{-7}}\\dfrac{{I}}{{r}}$)"
    wrong = [b * 10, b / 10, b * 2, F(2, 10**7) * i * r]
    return single(
        stem,
        M(sci(b) + "\\text{ T}"),
        [M(sci(w) + "\\text{ T}") for w in wrong],
        rng,
        "TH",
        f"B = 2·10⁻⁷·I/r = 2·10⁻⁷·{i}/{dec(r)} = {sci(b).replace(chr(92), '')} T.",
    )


def l12c3_flux_statements(rng: random.Random) -> Built:
    b, s, dt = rng.choice(
        [(F(1, 2), F(2, 100), F(1, 10)), (F(1, 5), F(5, 100), F(1, 10)), (F(1, 2), F(4, 100), F(2, 10))]
    )
    phi = b * s
    e = phi / dt
    items = mixed(rng, [
        (f"Từ thông qua khung khi các đường sức vuông góc mặt phẳng khung là {M(sci(phi))} Wb.", f"Từ thông qua khung khi các đường sức vuông góc mặt phẳng khung là {M(sci(phi * 10))} Wb."),
        (f"Khi cảm ứng từ giảm đều về 0 trong {dec(dt)} s, độ lớn suất điện động cảm ứng là {dec(e)} V.", f"Khi cảm ứng từ giảm đều về 0 trong {dec(dt)} s, độ lớn suất điện động cảm ứng là {dec(e * 10)} V."),
        ("Khi mặt phẳng khung song song với các đường sức từ thì từ thông qua khung bằng 0.", "Khi mặt phẳng khung song song với các đường sức từ thì từ thông qua khung có giá trị lớn nhất."),
        ("Suất điện động cảm ứng trong mạch kín tỉ lệ với tốc độ biến thiên từ thông qua mạch.", "Suất điện động cảm ứng trong mạch kín không phụ thuộc tốc độ biến thiên từ thông."),
    ])  # fmt: skip
    stem = f"Một khung dây phẳng diện tích {dec(s)} m² đặt trong từ trường đều có cảm ứng từ {dec(b)} T. Xét tính đúng sai của các khẳng định:"
    return cluster(
        stem,
        items,
        "VD",
        f"Φ = BS = {dec(b)}·{dec(s)} = {dec(phi)} Wb; e = |ΔΦ|/Δt = {dec(phi)}/{dec(dt)} = {dec(e)} V.",
    )


NUCLIDES = [
    (235, 92, "U"),
    (14, 6, "C"),
    (238, 92, "U"),
    (226, 88, "Ra"),
    (60, 27, "Co"),
    (131, 53, "I"),
    (40, 19, "K"),
    (23, 11, "Na"),
    (56, 26, "Fe"),
]


def l12c4_neutrons(rng: random.Random) -> Built:
    a, z, name = rng.choice(NUCLIDES)
    n = a - z
    stem = f"Hạt nhân ${{}}^{{{a}}}_{{{z}}}\\text{{{name}}}$ có số nơtron là"
    return single(stem, str(n), [str(z), str(a), str(a + z), str(n + 1)], rng, "NB", f"N = A - Z = {a} - {z} = {n}.")


def l12c4_neutrons_numeric(rng: random.Random) -> Built:
    a, z, name = rng.choice(NUCLIDES)
    stem = f"Hạt nhân ${{}}^{{{a}}}_{{{z}}}\\text{{{name}}}$ có bao nhiêu nơtron?"
    return numeric(stem, str(a - z), "NB", f"Số nơtron N = A - Z = {a} - {z} = {a - z}.")


def l12c4_half_life(rng: random.Random) -> Built:
    k = rng.randint(2, 5)
    t = rng.choice([2, 3, 5, 8])
    n0 = rng.choice([64, 80, 160, 320])
    n0 = n0 if n0 % 2**k == 0 else 2**k * 5
    n = n0 // 2**k
    stem = f"Một chất phóng xạ có chu kì bán rã {t} ngày. Ban đầu có {n0} g chất này; sau {k * t} ngày khối lượng chất phóng xạ còn lại là"
    return single(
        stem,
        f"{n} g",
        [f"{n0 - n} g", f"{n0 // 2} g", f"{n0 // 2 ** (k - 1)} g" if k > 1 else f"{n + 1} g", f"{n0 // k} g"],
        rng,
        "TH",
        f"m = m₀/2^(t/T) = {n0}/2^{k} = {n} g.",
    )


def l12c4_statements(rng: random.Random) -> Built:
    a, z, name = rng.choice(NUCLIDES)
    k = rng.randint(2, 4)
    dm = rng.choice([F(2, 100), F(3, 100), F(5, 100)])
    e = dm * F(9315, 10)
    items = mixed(rng, [
        (f"Hạt nhân có {z} proton.", f"Hạt nhân có {a - z} proton."),
        (f"Hạt nhân có {a - z} nơtron.", f"Hạt nhân có {a} nơtron."),
        (f"Sau {k} chu kì bán rã, tỉ lệ số hạt nhân còn lại so với ban đầu là {M(f'\\dfrac{{1}}{{{2 ** k}}}')}.", f"Sau {k} chu kì bán rã, tỉ lệ số hạt nhân còn lại so với ban đầu là {M(f'\\dfrac{{1}}{{{2 * k}}}')}."),
        (f"Độ hụt khối {dec(dm)} u tương ứng năng lượng liên kết khoảng {round_dec(e, 1)} MeV.", f"Độ hụt khối {dec(dm)} u tương ứng năng lượng liên kết khoảng {round_dec(e * 10, 1)} MeV."),
    ])  # fmt: skip
    stem = f"Xét hạt nhân ${{}}^{{{a}}}_{{{z}}}\\text{{{name}}}$ (lấy $1\\,u=931{{,}}5\\ MeV/c^2$). Xét tính đúng sai của các khẳng định:"
    return cluster(
        stem,
        items,
        "TH",
        f"Z = {z} proton; N = A - Z = {a - z}; N/N₀ = 1/2^k; W = Δm·931,5 MeV = {round_dec(e, 1)} MeV.",
    )


# =====================================================================================================================
# the registry
# =====================================================================================================================

BOOKS = {
    "T10": "toan_10",
    "T11": "toan_11",
    "T12": "toan_12",
    "L10": "vat_li_10",
    "L11": "vat_li_11",
    "L12": "vat_li_12",
}
SUBJECT_OF = {"toan": "math", "vat": "physics"}

CHAPTERS: dict[tuple[str, int], tuple[Builder, ...]] = {
    ("T10", 1): (t10c1_intersection, t10c1_subsets, t10c1_intervals, t10c1_venn),
    ("T10", 2): (t10c2_point_in_half_plane, t10c2_system_points, t10c2_max_on_polygon, t10c2_min_on_region),
    ("T10", 3): (t10c3_cosine_rule, t10c3_area_sine, t10c3_heron_area, t10c3_heron_statements),
    ("T10", 4): (t10c4_parallelogram, t10c4_dot, t10c4_sum_norm, t10c4_vectors_statements),
    ("T10", 5): (t10c5_mean, t10c5_median, t10c5_iqr, t10c5_statements),
    ("T10", 6): (t10c6_vertex, t10c6_domain, t10c6_extreme_value, t10c6_parabola_statements),
    ("T10", 7): (t10c7_distance, t10c7_circle_equation, t10c7_circle_radius, t10c7_line_statements),
    ("T10", 8): (t10c8_arrangement, t10c8_probability, t10c8_permutation, t10c8_comb_statements),
    ("T11", 1): (t11c1_solution_count, t11c1_period, t11c1_max, t11c1_identities),
    ("T11", 2): (t11c2_arith_term, t11c2_geo_sum, t11c2_arith_sum, t11c2_sequence_statements),
    ("T11", 3): (t11c3_grouped_mean, t11c3_grouped_median, t11c3_cumulative, t11c3_grouped_statements),
    ("T11", 4): (t11c4_prism_edges, t11c4_euler, t11c4_midpoints, t11c4_prism_statements),
    ("T11", 5): (t11c5_sequence_limit, t11c5_infinity_limit, t11c5_factor_limit, t11c5_continuity),
    ("T11", 6): (t11c6_log_value, t11c6_inequality, t11c6_equation, t11c6_exp_statements),
    ("T11", 7): (t11c7_derivative_value, t11c7_quotient, t11c7_slope, t11c7_derivative_statements),
    ("T11", 8): (t11c8_cube_diagonal, t11c8_pyramid_volume, t11c8_pyramid_edge, t11c8_pyramid_statements),
    ("T11", 9): (t11c9_union, t11c9_union_independent, t11c9_independent_product, t11c9_statements),
    ("T12", 1): (t12c1_monotone, t12c1_asymptote, t12c1_extremum, t12c1_cubic_statements),
    ("T12", 2): (t12c2_midpoint, t12c2_dot, t12c2_length, t12c2_statements),
    ("T12", 3): (t12c3_variance, t12c3_stdev, t12c3_iqr, t12c3_statements),
    ("T12", 4): (t12c4_antiderivative, t12c4_log, t12c4_definite, t12c4_statements),
    ("T12", 5): (t12c5_plane_distance, t12c5_plane_equation, t12c5_sphere_radius, t12c5_sphere_statements),
    ("T12", 6): (t12c6_conditional, t12c6_bayes, t12c6_conditional_numeric, t12c6_statements),
    ("L10", 1): (l10c1_relative_error, l10c1_result, l10c1_mean_error, l10c1_statements),
    ("L10", 2): (l10c2_distance, l10c2_average_speed, l10c2_free_fall, l10c2_statements),
    ("L10", 3): (l10c3_acceleration, l10c3_with_friction, l10c3_friction, l10c3_statements),
    ("L10", 4): (l10c4_work, l10c4_fall_speed, l10c4_power, l10c4_energy_statements),
    ("L10", 5): (l10c5_momentum, l10c5_impulse, l10c5_inelastic, l10c5_collision_statements),
    ("L10", 6): (l10c6_omega, l10c6_rpm, l10c6_centripetal, l10c6_statements),
    ("L10", 7): (l10c7_hydrostatic, l10c7_pressure, l10c7_spring, l10c7_statements),
    ("L11", 1): (l11c1_period, l11c1_initial_position, l11c1_max, l11c1_statements),
    ("L11", 2): (l11c2_wavelength, l11c2_em_wave, l11c2_speed, l11c2_phase_statements),
    ("L11", 3): (l11c3_coulomb, l11c3_voltage, l11c3_field, l11c3_statements),
    ("L11", 4): (l11c4_parallel, l11c4_power, l11c4_current, l11c4_series_statements),
    ("L12", 1): (l12c1_heat, l12c1_equilibrium, l12c1_melting, l12c1_statements),
    ("L12", 2): (l12c2_boyle, l12c2_combined, l12c2_charles, l12c2_statements),
    ("L12", 3): (l12c3_force, l12c3_straight_wire, l12c3_numeric, l12c3_flux_statements),
    ("L12", 4): (l12c4_neutrons, l12c4_half_life, l12c4_neutrons_numeric, l12c4_statements),
}


# The SGK "Kết nối tri thức" lesson (bài) each template practises, by builder name; the chapter is the registry key.
LESSON_OF: dict[str, str] = {
    # Toán 10
    "t10c1_intersection": "b2", "t10c1_subsets": "b2", "t10c1_intervals": "b2", "t10c1_venn": "b2",
    "t10c2_point_in_half_plane": "b3", "t10c2_system_points": "b4", "t10c2_max_on_polygon": "b4",
    "t10c2_min_on_region": "b4",
    "t10c3_cosine_rule": "b6", "t10c3_area_sine": "b7", "t10c3_heron_area": "b7", "t10c3_heron_statements": "b7",
    "t10c4_parallelogram": "b9", "t10c4_dot": "b11", "t10c4_sum_norm": "b9", "t10c4_vectors_statements": "b11",
    "t10c5_mean": "b12", "t10c5_median": "b12", "t10c5_iqr": "b13", "t10c5_statements": "b12",
    "t10c6_vertex": "b15", "t10c6_domain": "b14", "t10c6_extreme_value": "b15", "t10c6_parabola_statements": "b15",
    "t10c7_distance": "b19", "t10c7_circle_equation": "b20", "t10c7_circle_radius": "b20",
    "t10c7_line_statements": "b18",
    "t10c8_arrangement": "b23", "t10c8_probability": "b25", "t10c8_permutation": "b23", "t10c8_comb_statements": "b23",
    # Toán 11
    "t11c1_solution_count": "b4", "t11c1_period": "b3", "t11c1_max": "b3", "t11c1_identities": "b2",
    "t11c2_arith_term": "b6", "t11c2_geo_sum": "b7", "t11c2_arith_sum": "b6", "t11c2_sequence_statements": "b6",
    "t11c3_grouped_mean": "b9", "t11c3_grouped_median": "b9", "t11c3_cumulative": "b8",
    "t11c3_grouped_statements": "b9",
    "t11c4_prism_edges": "b10", "t11c4_euler": "b10", "t11c4_midpoints": "b11", "t11c4_prism_statements": "b10",
    "t11c5_sequence_limit": "b14", "t11c5_infinity_limit": "b15", "t11c5_factor_limit": "b15", "t11c5_continuity": "b16",
    "t11c6_log_value": "b18", "t11c6_inequality": "b20", "t11c6_equation": "b20", "t11c6_exp_statements": "b19",
    "t11c7_derivative_value": "b22", "t11c7_quotient": "b22", "t11c7_slope": "b21", "t11c7_derivative_statements": "b21",
    "t11c8_cube_diagonal": "b25", "t11c8_pyramid_volume": "b28", "t11c8_pyramid_edge": "b25",
    "t11c8_pyramid_statements": "b25",
    "t11c9_union": "b30", "t11c9_union_independent": "b30", "t11c9_independent_product": "b29", "t11c9_statements": "b30",
    # Toán 12
    "t12c1_monotone": "b1", "t12c1_asymptote": "b4", "t12c1_extremum": "b2", "t12c1_cubic_statements": "b2",
    "t12c2_midpoint": "b7", "t12c2_dot": "b8", "t12c2_length": "b8", "t12c2_statements": "b8",
    "t12c3_variance": "b10", "t12c3_stdev": "b10", "t12c3_iqr": "b9", "t12c3_statements": "b10",
    "t12c4_antiderivative": "b11", "t12c4_log": "b12", "t12c4_definite": "b12", "t12c4_statements": "b13",
    "t12c5_plane_distance": "b14", "t12c5_plane_equation": "b14", "t12c5_sphere_radius": "b16",
    "t12c5_sphere_statements": "b16",
    "t12c6_conditional": "b17", "t12c6_bayes": "b18", "t12c6_conditional_numeric": "b17", "t12c6_statements": "b17",
    # Vật lí 10
    "l10c1_relative_error": "b2", "l10c1_result": "b2", "l10c1_mean_error": "b2", "l10c1_statements": "b2",
    "l10c2_distance": "b4", "l10c2_average_speed": "b3", "l10c2_free_fall": "b5", "l10c2_statements": "b4",
    "l10c3_acceleration": "b8", "l10c3_with_friction": "b9", "l10c3_friction": "b9", "l10c3_statements": "b9",
    "l10c4_work": "b10", "l10c4_fall_speed": "b12", "l10c4_power": "b10", "l10c4_energy_statements": "b11",
    "l10c5_momentum": "b13", "l10c5_impulse": "b13", "l10c5_inelastic": "b14", "l10c5_collision_statements": "b14",
    "l10c6_omega": "b15", "l10c6_rpm": "b15", "l10c6_centripetal": "b16", "l10c6_statements": "b15",
    "l10c7_hydrostatic": "b18", "l10c7_pressure": "b18", "l10c7_spring": "b17", "l10c7_statements": "b18",
    # Vật lí 11
    "l11c1_period": "b2", "l11c1_initial_position": "b2", "l11c1_max": "b3", "l11c1_statements": "b2",
    "l11c2_wavelength": "b6", "l11c2_em_wave": "b7", "l11c2_speed": "b6", "l11c2_phase_statements": "b6",
    "l11c3_coulomb": "b10", "l11c3_voltage": "b12", "l11c3_field": "b11", "l11c3_statements": "b11",
    "l11c4_parallel": "b15", "l11c4_power": "b16", "l11c4_current": "b16", "l11c4_series_statements": "b15",
    # Vật lí 12
    "l12c1_heat": "b4", "l12c1_equilibrium": "b4", "l12c1_melting": "b4", "l12c1_statements": "b3",
    "l12c2_boyle": "b6", "l12c2_combined": "b6", "l12c2_charles": "b6", "l12c2_statements": "b6",
    "l12c3_force": "b9", "l12c3_straight_wire": "b8", "l12c3_numeric": "b9", "l12c3_flux_statements": "b10",
    "l12c4_neutrons": "b12", "l12c4_half_life": "b13", "l12c4_neutrons_numeric": "b12", "l12c4_statements": "b12",
}  # fmt: skip


def curriculum_of(book: str, n: int, builder: Builder) -> tuple[str, str]:
    """(curriculum version code, node code) of the SGK lesson a template practises."""
    return f"kntt-{BOOKS[book].replace('_', '-')}", f"c{n}.{LESSON_OF[builder.__name__]}"


def chapter_path(book: str, n: int) -> str:
    folder = BOOKS[book]
    subject = "math" if folder.startswith("toan") else "physics"
    return f"k12.{subject}.{folder}.c{n}"


def code_of(book: str, n: int, i: int) -> str:
    return f"{CODE_PREFIX}{book}-C{n}-{i:02d}"


def build_one(book: str, n: int, i: int, builder: Builder) -> Built:
    """One question; a draw that cannot give a clean one is retried with the next seed (still deterministic)."""
    for attempt in range(ATTEMPTS):
        rng = random.Random(f"{book}:{n}:{i}:{attempt}")
        try:
            return builder(rng)
        except Retry:
            continue
    raise RuntimeError(f"{builder.__name__} produced no clean question in {ATTEMPTS} draws")


def generate_all() -> list[Spec]:
    """Every question of the corpus, deterministically; the stems are unique in the whole corpus."""
    specs: list[Spec] = []
    seen: set[str] = set()
    for (book, n), builders in CHAPTERS.items():
        for i in range(1, QUESTIONS_PER_CHAPTER + 1):
            builder = builders[(i - 1) % len(builders)]  # 05-08: the same four templates, another draw
            for variant in range(ATTEMPTS):
                built = build_one(book, n, i + 100 * variant, builder)
                key = built.stem + "|" + "|".join(t for _, t in built.options)
                if key not in seen:
                    seen.add(key)
                    break
            else:
                if i <= len(builders):
                    raise RuntimeError(f"{builder.__name__}: every draw repeats an earlier question")
                continue  # a template with too few parameter sets for a second distinct question
            specs.append(Spec(code_of(book, n, i), chapter_path(book, n), built, curriculum_of(book, n, builder)))
    return specs


def validate_spec(spec: Spec) -> None:
    """The C01 validator on the draft (raises `QuestionAuthoringError`), the same one `create_question` runs."""
    from app.modules.questions.internal.authoring import (
        DifficultyLevel,
        QuestionDraft,
        QuestionItemType,
        QuestionOptionDraft,
        validate_question_draft,
    )

    b = spec.built
    validate_question_draft(
        QuestionDraft(
            item_type=QuestionItemType(b.item_type), difficulty_level=DifficultyLevel(b.level), stem_text=b.stem,
            options=tuple(QuestionOptionDraft(label=k, content_text=t) for k, t in b.options), answer_schema=b.answer,
        )
    )  # fmt: skip


# --- writing -------------------------------------------------------------------------------------------------------


def _why(exc: Exception) -> str:
    code = getattr(exc, "code", None) or (",".join(getattr(exc, "codes", ()) or ()) or None)
    return f"{type(exc).__name__}{f':{code}' if code else ''} {str(exc)[:160]}".strip()


async def snapshot() -> dict[str, int]:
    async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID) as session:
        scalar = lambda sql: session.scalar(text(sql), {"t": SYSTEM_PUBLIC_TENANT_ID})  # noqa: E731
        return {
            "system_public_questions_published_free": int(
                await scalar(
                    "SELECT count(*) FROM questions WHERE tenant_id = :t AND visibility_scope = 'SYSTEM_PUBLIC' "
                    "AND publication_status = 'PUBLISHED' AND access_tier = 'FREE'"
                )
            ),
            "system_public_lessons_published_free": int(
                await scalar(
                    "SELECT count(*) FROM content_items WHERE tenant_id = :t AND visibility_scope = 'SYSTEM_PUBLIC' "
                    "AND publication_status = 'PUBLISHED' AND content_type = 'LESSON' AND access_tier = 'FREE'"
                )
            ),
        }


async def seed(args: argparse.Namespace, specs: Sequence[Spec]) -> dict[str, Any]:
    async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID) as session:
        have = set(
            (
                await session.execute(
                    text("SELECT stable_code FROM questions WHERE tenant_id = :t"), {"t": SYSTEM_PUBLIC_TENANT_ID}
                )
            ).scalars()
        )
        nodes = {
            p: i
            for i, p in (
                await session.execute(
                    text("SELECT id, code_path::text FROM taxonomy_nodes WHERE tenant_id = :t AND is_active"),
                    {"t": SYSTEM_PUBLIC_TENANT_ID},
                )
            ).all()
        }
        curriculum = {
            (v, c): i
            for i, v, c in (
                await session.execute(
                    text(
                        "SELECT n.id, v.code, n.code FROM curriculum_nodes n JOIN curriculum_versions v "
                        "ON v.id = n.curriculum_version_id WHERE n.tenant_id = :t AND v.status = 'PUBLISHED'"
                    ),
                    {"t": SYSTEM_PUBLIC_TENANT_ID},
                )
            ).all()
        }
        unlinked = set(
            (
                await session.execute(
                    text(
                        "SELECT stable_code FROM questions WHERE tenant_id = :t AND curriculum_node_id IS NULL "
                        "AND stable_code LIKE 'SYS-K12-%'"
                    ),
                    {"t": SYSTEM_PUBLIC_TENANT_ID},
                )
            ).scalars()
        )
    to_link = [s for s in specs if s.code in unlinked and s.curriculum in curriculum]
    todo, skipped = [], Counter()
    for spec in specs:
        if spec.code in have:
            skipped["ALREADY_THERE"] += 1
        elif spec.chapter not in nodes:
            skipped["NO_TOPIC_NODE"] += 1
        else:
            todo.append(spec)
    report: dict[str, Any] = {
        "generated": len(specs), "to_create": len(todo), "to_link_to_curriculum": len(to_link),
        "no_curriculum_node": sum(1 for s in specs if s.curriculum not in curriculum), "skipped": dict(skipped),
        "per_book": dict(Counter(s.code.split("-")[2] for s in todo)),
        "per_type": dict(Counter(s.built.item_type for s in todo)),
    }  # fmt: skip
    if not args.apply:
        return report
    from scripts.promote_public_seo_and_pilot import approve_and_publish

    created: list[dict[str, str]] = []
    failed: Counter[str] = Counter()
    for start in range(0, len(todo), 40):  # a transaction per 40 questions
        async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as session:
            for spec in todo[start : start + 40]:
                b = spec.built
                try:
                    async with session.begin_nested():
                        question, version = await create_question(
                            session, tenant_id=SYSTEM_PUBLIC_TENANT_ID, created_by=args.operator_user_id,
                            stable_code=spec.code, item_type=b.item_type, stem_text=b.stem, answer_schema=b.answer,
                            options=tuple(OptionInput(key=k, text=t) for k, t in b.options), difficulty_level=b.level,
                            rationale={"solution_steps": b.solution}, primary_taxonomy_node_id=nodes[spec.chapter],
                            curriculum_node_id=curriculum.get(spec.curriculum),
                            exam_framework_tags=("SGK_KNTT",), visibility_scope="SYSTEM_PUBLIC", access_tier="FREE",
                            rights_status="OWNED",
                        )  # fmt: skip
                        await approve_and_publish(
                            session, tenant=SYSTEM_PUBLIC_TENANT_ID, version_id=version.id,
                            operator=args.operator_user_id, audit_reason=args.audit_reason, queue="system-public-k12",
                        )  # fmt: skip
                    created.append({"stable_code": spec.code, "question_id": str(question.id)})
                except Exception as exc:  # noqa: BLE001 - one bad draw never stops the others
                    failed[_why(exc)] += 1
    linked = 0
    if to_link:  # metadata only (where the question sits in the book); the status axes are not touched
        async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as session:
            for spec in to_link:
                done = await session.execute(
                    text(
                        "UPDATE questions SET curriculum_node_id = :n WHERE tenant_id = :t AND stable_code = :c "
                        "AND curriculum_node_id IS NULL"
                    ),
                    {"n": curriculum[spec.curriculum], "t": SYSTEM_PUBLIC_TENANT_ID, "c": spec.code},
                )
                linked += done.rowcount
    report.update(created=len(created), linked_to_curriculum=linked, failed=dict(failed.most_common()),
                  created_questions=created)  # fmt: skip
    return report


def check_args(args: argparse.Namespace) -> str | None:
    if args.apply and args.dry_run:
        return "--apply and --dry-run exclude each other (a dry run is what happens without --apply)"
    if not args.apply:
        return None
    reason = (args.audit_reason or "").strip()
    if not MIN_AUDIT_REASON <= len(reason) <= MAX_AUDIT_REASON:
        return f"--apply needs --audit-reason ({MIN_AUDIT_REASON}-{MAX_AUDIT_REASON} characters): who decided, and why"
    if args.operator_user_id is None:
        return "--apply needs --operator-user-id: the existing user who signs the reviews and the publications"
    if not args.json_out:
        return "--apply needs --json-out: the report lists every question that was created"
    return None


async def run(args: argparse.Namespace) -> dict[str, Any]:
    report: dict[str, Any] = {
        "mode": "APPLY" if args.apply else "DRY RUN",
        "started_at": datetime.now(UTC).isoformat(),
        "audit_reason": (args.audit_reason or "").strip() or None,
    }
    if problem := check_args(args):
        report["error"] = problem
        return report
    specs = generate_all()
    for spec in specs:
        validate_spec(spec)
    if args.operator_user_id is not None:
        async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID) as session:
            if await session.scalar(text("SELECT 1 FROM users WHERE id = :u"), {"u": args.operator_user_id}) is None:
                report["error"] = f"--operator-user-id {args.operator_user_id} is not a user"
                return report
    report["before"] = await snapshot()
    report["questions"] = await seed(args, specs)
    if args.with_lessons:
        from scripts import generate_k12_study_lessons as lessons

        argv = ["--offline", "--min-questions", str(args.min_topic_questions)]
        argv += (
            ["--publish-owned", "--audit-reason", args.audit_reason, "--publisher-user-id", str(args.operator_user_id)]
            if args.apply
            else ["--dry-run"]
        )
        report["lessons"] = await lessons.generate(lessons.build_parser().parse_args(argv))
    if args.apply:
        report["after"] = await snapshot()
    report["finished_at"] = datetime.now(UTC).isoformat()
    return json.loads(json.dumps(report, default=str, ensure_ascii=False))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="H2Edu's own K12 corpus (SYS-K12-*) for SYSTEM_PUBLIC; dry run unless --apply."
    )
    p.add_argument(
        "--apply", action="store_true", help="write for real (needs --audit-reason, --operator-user-id, --json-out)"
    )
    p.add_argument("--dry-run", action="store_true", help="the default; generate, validate and count, write nothing")
    p.add_argument("--audit-reason", help="who decided and why: recorded on every review decision")
    p.add_argument("--operator-user-id", type=uuid.UUID, help="the existing user who signs reviews and publications")
    p.add_argument("--json-out", help="write the report here (required with --apply)")
    p.add_argument(
        "--with-lessons", action="store_true", help="then build (and, with --apply, publish) the chapters' lessons"
    )
    p.add_argument(
        "--min-topic-questions", type=int, default=3, help="--with-lessons: published questions a topic needs"
    )
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if problem := check_args(args):
        print(problem, file=sys.stderr)
        return 2
    report = asyncio.run(run(args))
    payload = json.dumps(report, indent=2, ensure_ascii=False)
    if args.json_out:
        Path(args.json_out).write_text(payload, encoding="utf-8")
    printable = dict(report)
    if isinstance(printable.get("questions"), dict):
        printable["questions"] = {k: v for k, v in printable["questions"].items() if k != "created_questions"}
    print(json.dumps(printable, indent=2, ensure_ascii=False))
    return 1 if "error" in report else 0


if __name__ == "__main__":
    raise SystemExit(main())
