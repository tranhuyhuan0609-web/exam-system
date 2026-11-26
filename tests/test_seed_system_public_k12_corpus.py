"""The SYS-K12 corpus: `scripts/seed_system_public_k12_corpus.py`.

Pure tests (no database): the corpus is deterministic, 304 questions, eight for each of the 38 chapters of the six
seeded books, every one valid for the C01 validator, with a key that an independent calculation (parsed back from
the stem) agrees with. Database tests: a dry run writes nothing; `--apply` goes through create -> review decision
(carrying the audit reason) -> publish, never a status UPDATE, and what it leaves is PUBLISHED, SYSTEM_PUBLIC,
OWNED, VERIFIED and FREE; a second run writes nothing; a visitor never gets an answer; the chapter lessons are
distinct per book.
"""

from __future__ import annotations

import asyncio
import json
import math
import re
import uuid
from collections import Counter
from fractions import Fraction

import pytest
from sqlalchemy import text

from app.modules.questions.internal.promotion import PUBLIC_ANSWER_KEYS
from app.platform.models import SYSTEM_PUBLIC_TENANT_ID
from app.platform.tenancy import tenant_transaction
from scripts import generate_k12_study_lessons as lessons
from scripts import seed_system_public_k12_corpus as corpus
from tests.test_content_db import world  # noqa: F401  (fixture)

REASON = "H2Edu's own SGK-aligned practice questions, written by the team and checked by calculation"
SYSTEM = SYSTEM_PUBLIC_TENANT_ID


def run(coro):
    return asyncio.run(coro)


_ALL: list[corpus.Spec] = []


def all_specs() -> list[corpus.Spec]:
    if not _ALL:
        _ALL.extend(corpus.generate_all())
    return _ALL


def spec(code: str) -> corpus.Spec:
    return next(s for s in all_specs() if s.code == code)


def key_of(s: corpus.Spec) -> str:
    b = s.built
    return dict(b.options)[b.answer["correct_option"]] if b.item_type == "SINGLE_CHOICE" else b.answer["value"]


def plain(latex: str) -> str:
    """`$\\frac{16}{13}$` -> `16/13`; enough to compare a key with a Fraction."""
    t = latex.strip("$").replace("\\frac{", "").replace("}{", "/").replace("}", "")
    return t.replace(",", ".")


def as_fraction(option: str) -> Fraction:
    return Fraction(plain(option))


# --- the corpus is what the brief says -------------------------------------------------------------------------------


def test_the_corpus_has_eight_questions_for_each_of_the_38_chapters():
    specs = all_specs()
    assert len(specs) == 304 and len({s.code for s in specs}) == 304
    per_chapter = Counter(s.chapter for s in specs)
    assert len(per_chapter) == 38 and set(per_chapter.values()) == {8}
    books = Counter(s.code.split("-")[2] for s in specs)
    assert books == {"T10": 64, "T11": 72, "T12": 48, "L10": 56, "L11": 32, "L12": 32}
    assert {s.chapter.split(".")[1] for s in specs} == {"math", "physics"}
    assert all(s.code.startswith("SYS-K12-") and len(s.code) <= 100 for s in specs)
    # THPT 2025 formats only, every format in every book
    kinds = Counter(s.built.item_type for s in specs)
    assert set(kinds) == {"SINGLE_CHOICE", "CLUSTER_TRUE_FALSE", "SHORT_NUMERIC"} and min(kinds.values()) >= 76


def test_the_corpus_is_deterministic():
    again = corpus.generate_all()
    assert [(s.code, s.built) for s in again] == [(s.code, s.built) for s in all_specs()]


def test_every_question_passes_the_validator_and_is_clean():
    for s in all_specs():
        corpus.validate_spec(s)  # the C01 validator: raises on a bad key, option labels, statements, numeric length
        b = s.built
        assert b.stem.strip() and len(b.solution) >= 20, s.code
        assert "@" not in b.stem + "".join(t for _, t in b.options), f"{s.code}: an unfilled placeholder"
        assert b.stem.count("$") % 2 == 0 and all(t.count("$") % 2 == 0 for _, t in b.options), (
            f"{s.code}: unbalanced $"
        )
        if b.item_type == "SINGLE_CHOICE":
            assert len({t for _, t in b.options}) == 4, f"{s.code}: repeated option"
        elif b.item_type == "CLUSTER_TRUE_FALSE":
            truths = set(b.answer["statements"].values())
            assert truths == {True, False}, f"{s.code}: four of one kind"
            assert [k for k, _ in b.options] == list("abcd")
        else:
            assert len(b.answer["value"]) <= 4, f"{s.code}: THPT answer box holds four characters"


def test_no_third_party_code_and_no_answer_in_the_stem():
    for s in all_specs():
        assert not s.code.upper().startswith(("CRW-", "PDF-", "LEG-", "SIM-")), s.code
        key = plain(key_of(s)) if s.built.item_type != "CLUSTER_TRUE_FALSE" else None
        if key and len(key) > 3:  # a short key such as 6 shows up in any stem by chance
            assert key not in s.built.stem.replace(",", "."), f"{s.code}: the stem gives the key away"


def test_a_statement_is_never_both_true_and_false():
    """A coin-flip statement shows the truth or a slip; a slip that equals the truth would be mislabelled."""
    import random

    with pytest.raises(corpus.Retry):
        corpus.flip(random.Random(1), "x=2", "x=2")


# --- independent calculation: the key is recomputed from the numbers in the stem -------------------------------------


def numbers(text_: str) -> list[int]:
    return [int(n) for n in re.findall(r"-?\d+", text_)]


def vectors(text_: str) -> list[tuple[int, ...]]:
    return [tuple(int(v) for v in m.split(";")) for m in re.findall(r"\((-?\d+(?:;-?\d+)+)\)", text_)]


def test_dataset_questions_agree_with_the_statistics_module():
    import statistics

    mean_q = spec("SYS-K12-T10-C5-01")
    data = numbers(mean_q.built.stem.split(":", 1)[1])
    assert as_fraction(key_of(mean_q)) == Fraction(statistics.mean(data)).limit_denominator(100)
    median_q = spec("SYS-K12-T10-C5-02")
    data = numbers(median_q.built.stem.split(":", 1)[1])
    assert as_fraction(key_of(median_q)) == Fraction(statistics.median(data)).limit_denominator(100)
    iqr_q = spec("SYS-K12-T10-C5-03")
    data = sorted(numbers(iqr_q.built.stem.split(":", 1)[1]))
    lower, upper = statistics.median(data[:4]), statistics.median(data[4:])
    assert as_fraction(key_of(iqr_q)) == Fraction(upper - lower).limit_denominator(100)


def test_vector_questions_agree_with_a_direct_calculation():
    dot2 = spec("SYS-K12-T10-C4-02")
    (a, b) = vectors(dot2.built.stem)
    assert int(key_of(dot2)) == a[0] * b[0] + a[1] * b[1]
    dot3 = spec("SYS-K12-T12-C2-02")
    (a, b) = vectors(dot3.built.stem)
    assert int(key_of(dot3)) == sum(x * y for x, y in zip(a, b, strict=True))
    length = spec("SYS-K12-T12-C2-03")
    (p, q) = vectors(length.built.stem)
    assert int(key_of(length)) == math.isqrt(sum((y - x) ** 2 for x, y in zip(p, q, strict=True)))
    norm = spec("SYS-K12-T10-C4-03")
    (a, b) = vectors(norm.built.stem)
    assert int(key_of(norm)) == math.hypot(a[0] + b[0], a[1] + b[1])
    mid = spec("SYS-K12-T12-C2-01")
    (p, q) = vectors(mid.built.stem)
    assert vectors(key_of(mid)) == [tuple((x + y) // 2 for x, y in zip(p, q, strict=True))]


def test_sequence_and_counting_questions_agree_with_a_direct_calculation():
    term = spec("SYS-K12-T11-C2-01")
    u1, d = (int(re.search(rf"{name}=(-?\d+)", term.built.stem).group(1)) for name in ("u_1", "d"))
    k = int(re.search(r"u_\{(\d+)\}", term.built.stem).group(1))
    assert int(key_of(term)) == u1 + (k - 1) * d
    total = spec("SYS-K12-T11-C2-03")
    u1, d = (int(re.search(rf"{name}=(-?\d+)", total.built.stem).group(1)) for name in ("u_1", "d"))
    n = int(re.search(r"S_\{(\d+)\}", total.built.stem).group(1))
    assert int(key_of(total)) == sum(u1 + i * d for i in range(n))
    perm = spec("SYS-K12-T10-C8-03")
    assert int(key_of(perm)) == math.factorial(numbers(perm.built.stem)[0])
    arrange = spec("SYS-K12-T10-C8-01")
    n, k = numbers(arrange.built.stem)[:2]
    assert int(key_of(arrange)) == math.perm(n, k)
    prism = spec("SYS-K12-T11-C4-01")
    assert int(key_of(prism)) == 3 * numbers(prism.built.stem)[0]
    box = spec("SYS-K12-T10-C8-02")
    red, blue = numbers(box.built.stem)[:2]
    same = Fraction(math.comb(red, 2) + math.comb(blue, 2), math.comb(red + blue, 2))
    assert as_fraction(key_of(box)) == same


def test_physics_questions_agree_with_a_direct_calculation():
    fall = spec("SYS-K12-L10-C2-03")
    h = numbers(fall.built.stem)[0]
    assert int(key_of(fall)) == math.isqrt(2 * h // 10)
    power = spec("SYS-K12-L10-C4-03")
    work, seconds = numbers(power.built.stem)[:2]
    assert int(key_of(power)) == work // seconds
    nuclide = spec("SYS-K12-L12-C4-03")
    a, z = numbers(nuclide.built.stem)[:2]
    assert int(key_of(nuclide)) == a - z
    current = spec("SYS-K12-L11-C4-03")
    e, r_in, r_out = numbers(current.built.stem)[:3]
    assert int(key_of(current)) == e // (r_in + r_out)
    ohm = spec("SYS-K12-L11-C4-01")
    r1, r2 = (int(v) for v in re.findall(r"R_\d=(\d+)", ohm.built.stem))
    assert as_fraction(key_of(ohm).split()[0]) == Fraction(r1 * r2, r1 + r2)
    boyle = spec("SYS-K12-L12-C2-01")
    p1, v1, v2 = numbers(boyle.built.stem)[:3]
    assert as_fraction(key_of(boyle).split()[0]) == Fraction(p1 * v1, v2)
    charles = spec("SYS-K12-L12-C2-03")
    t1, v1, t2 = numbers(charles.built.stem)[:3]
    assert as_fraction(key_of(charles)) == Fraction(v1 * t2, t1)


def terms(polynomial: str) -> list[tuple[int, int]]:
    """`3x^2+6x-1` -> [(3, 2), (6, 1), (-1, 0)]."""
    out = []
    for sign, coef, var, power in re.findall(r"([+-]?)(\d*)(x?)(?:\^(\d))?", polynomial):
        if not coef and not var:
            continue
        value = int(coef or "1") * (-1 if sign == "-" else 1)
        out.append((value, int(power or 1) if var else 0))
    return out


def test_calculus_questions_agree_with_sympy():
    import sympy as sp

    x = sp.symbols("x")
    limit = spec("SYS-K12-T11-C5-03")
    k = int(re.search(r"x\\to (\d+)", limit.built.stem).group(1))
    power = int(re.search(r"x\^(\d)", limit.built.stem).group(1))
    assert int(key_of(limit)) == sp.limit((x**power - k**power) / (x - k), x, k)
    integral = spec("SYS-K12-T12-C4-03")
    lo, hi = numbers(integral.built.stem)[:2]
    inner = re.search(r"\\left\((.*)\\right\)", integral.built.stem).group(1)
    expression = sum(c * x**p for c, p in terms(inner))
    assert int(key_of(integral)) == sp.integrate(expression, (x, lo, hi))
    log = spec("SYS-K12-T12-C4-02")
    lo, hi = numbers(log.built.stem)[:2]
    assert key_of(log).strip("$") == rf"\ln {hi // lo}"


# --- the writing -----------------------------------------------------------------------------------------------------

SUBSET_PREFIXES = ("SYS-K12-T10-C1-", "SYS-K12-L10-C1-")


def subset() -> list[corpus.Spec]:
    return [s for s in all_specs() if s.code.startswith(SUBSET_PREFIXES)]


async def _ensure_topics() -> None:
    async with tenant_transaction(SYSTEM) as session:
        for path in sorted({s.chapter for s in subset()}):
            await session.execute(
                text(
                    "INSERT INTO taxonomy_nodes (tenant_id, visibility_scope, node_type, code, code_path) "
                    "SELECT :t, 'SYSTEM_PUBLIC', 'TOPIC', :c, CAST(:p AS ltree) WHERE NOT EXISTS "
                    "(SELECT 1 FROM taxonomy_nodes WHERE tenant_id = :t AND code_path = CAST(:p AS ltree))"
                ),
                {"t": SYSTEM, "c": f"{path.split('.')[-2].replace('_', '-')}.{path.split('.')[-1]}", "p": path},
            )


async def _states() -> dict[str, tuple]:
    async with tenant_transaction(SYSTEM) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT stable_code, publication_status, visibility_scope, rights_status, verification_status, "
                    "access_tier FROM questions WHERE tenant_id = :t AND stable_code LIKE 'SYS-K12-%' "
                    "AND (stable_code LIKE 'SYS-K12-T10-C1-%' OR stable_code LIKE 'SYS-K12-L10-C1-%')"
                ),
                {"t": SYSTEM},
            )
        ).all()
    return {r[0]: tuple(r[1:]) for r in rows}


async def _reasons() -> list[str]:
    async with tenant_transaction(SYSTEM) as session:
        return list(
            (
                await session.execute(
                    text(
                        "SELECT d.reason FROM review_decisions d JOIN review_tasks t ON t.id = d.review_task_id "
                        "JOIN question_versions v ON v.id = t.entity_id JOIN questions q ON q.id = v.question_id "
                        "WHERE q.tenant_id = :t AND q.stable_code LIKE 'SYS-K12-T10-C1-%' AND d.decision = 'APPROVE'"
                    ),
                    {"t": SYSTEM},
                )
            ).scalars()
        )


async def _count() -> int:
    async with tenant_transaction(SYSTEM) as session:
        return int(await session.scalar(text("SELECT count(*) FROM questions WHERE tenant_id = :t"), {"t": SYSTEM}))


def _args(world_, *extra: str, apply: bool = False):
    argv = list(extra)
    if apply:
        argv += ["--apply", "--audit-reason", REASON, "--operator-user-id", str(world_["user_a"]), "--json-out", "x"]
    return corpus.build_parser().parse_args(argv)


def test_dry_run_writes_nothing_and_apply_goes_through_the_review_gate(world):  # noqa: F811
    run(_ensure_topics())
    todo_before = run(corpus.seed(_args(world), subset()))
    assert todo_before["generated"] == len(subset()) and "created" not in todo_before
    existing = len(run(_states()))
    assert todo_before["to_create"] == len(subset()) - existing
    count_before = run(_count())
    run(corpus.seed(_args(world), subset()))
    assert run(_count()) == count_before, "a dry run writes nothing"

    report = run(corpus.seed(_args(world, apply=True), subset()))
    assert (report["created"], report["failed"]) == (len(subset()) - existing, {}), report
    states = run(_states())
    assert sorted(states) == sorted(s.code for s in subset())
    assert set(states.values()) == {("PUBLISHED", "SYSTEM_PUBLIC", "OWNED", "VERIFIED", "FREE")}
    reasons = run(_reasons())
    assert reasons and set(reasons) == {REASON}, "the verification is a review decision carrying the audit reason"

    again = run(corpus.seed(_args(world, apply=True), subset()))  # idempotent: the codes are already there
    assert (again["to_create"], again["created"], again["skipped"]) == (0, 0, {"ALREADY_THERE": len(subset())}), again
    assert run(_states()) == states


def test_a_chapter_without_a_topic_node_is_skipped_and_reported(world):  # noqa: F811
    orphan = corpus.Spec("SYS-K12-T10-C1-91", "k12.math.no_such_book.c9", subset()[0].built)
    report = run(corpus.seed(_args(world), [orphan]))
    assert report["to_create"] == 0 and report["skipped"] == {"NO_TOPIC_NODE": 1}


def test_a_visitor_reads_the_questions_with_the_public_key_only_and_each_chapter_gets_its_own_lesson(client, world):  # noqa: F811
    run(_ensure_topics())
    run(corpus.seed(_args(world, apply=True), subset()))
    listed = {}
    cursor = None
    while True:
        page = client.get(
            "/api/v1/questions/published", params={"limit": 500, **({"cursor": cursor} if cursor else {})}
        )
        assert page.status_code == 200
        body = page.json()
        listed.update({i["stable_code"]: i["id"] for i in body["items"] if i["stable_code"].startswith("SYS-K12-")})
        cursor = body["next_cursor"]
        if not body["has_more"]:
            break
    for s in subset():
        assert s.code in listed, s.code
        detail = client.get(f"/api/v1/questions/published/{listed[s.code]}")
        assert detail.status_code == 200
        # SEO (959a0a8): a FREE system question shows its answer key and solution steps to a visitor while no school
        # has it in an open assignment; only the whitelisted key fields, never the stored schema or the rationale.
        body = detail.json()
        assert set(body["correct_answer"] or {}) <= set(PUBLIC_ANSWER_KEYS), (s.code, body["correct_answer"])
        assert body["correct_answer"] or body["solution_summary"], s.code
        for word in ('"answer_schema"', '"solution_steps"', '"rationale_json"', '"provenance"', '"votes"'):
            assert word not in detail.text, (s.code, word)
        assert body["shown_version"]["stem"]["text"] == s.built.stem

    operator = world["user_a"]
    argv = ["--offline", "--min-questions", "4", "--publish-owned", "--audit-reason", REASON]
    report = run(lessons.generate(lessons.build_parser().parse_args([*argv, "--publisher-user-id", str(operator)])))
    assert "error" not in report, report
    wanted = {"bai-hoc-toan-10-c1", "bai-hoc-vat-li-10-c1"}
    done = {p["slug"] for p in report["published"]} | set(report["already_there"])
    assert wanted <= done, (wanted, report["publish_blocked"], report["skipped"])
    for slug in wanted:
        read = client.get(f"/api/v1/content/by-slug/{slug}")
        assert read.status_code == 200, slug
        body = read.json()
        assert [b["block_type"] for b in body["version"]["blocks"]] == [
            "THEORY_SUMMARY", "FORMULA_BOX", "METHOD_STEPS", "WORKED_EXAMPLE", "TIP_WARNING",
        ]  # fmt: skip
        for word in ("correct_option", "answer_schema", "solution_steps", '"statements"'):
            assert word not in read.text, (slug, word)
        assert ("Toán 10" if "toan" in slug else "Vật lí 10") in body["version"]["title"]


# --- the lessons' slugs: the chapter code repeats in every book -------------------------------------------------


def test_chapter_lessons_are_named_after_their_book():
    assert lessons.slug_for("c1", "k12.math.toan_10.c1") == "bai-hoc-toan-10-c1"
    assert lessons.slug_for("c1", "k12.math.toan_11.c1") == "bai-hoc-toan-11-c1"
    assert lessons.slug_for("c3", "k12.physics.vat_li_12.c3") == "bai-hoc-vat-li-12-c3"
    assert lessons.slug_for("BAYES") == "bai-hoc-bayes" == lessons.slug_for("BAYES", "MATH.BAYES"), "others keep theirs"
    assert lessons.book_label("k12.physics.vat_li_11.c2") == "Vật lí 11"
    assert lessons.book_label("MATH.BAYES") is None


# --- the command line ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("argv", "problem"),
    [
        (["--apply"], "--audit-reason"),
        (["--apply", "--audit-reason", "short"], "--audit-reason"),
        (["--apply", "--audit-reason", REASON], "--operator-user-id"),
        (["--apply", "--audit-reason", REASON, "--operator-user-id", str(uuid.uuid4())], "--json-out"),
        (["--apply", "--dry-run"], "exclude each other"),
    ],
)
def test_apply_needs_who_why_and_a_report(argv, problem):
    assert problem in (corpus.check_args(corpus.build_parser().parse_args(argv)) or "")
    assert corpus.main(argv) == 2


def test_a_dry_run_needs_nothing_and_an_unknown_operator_is_refused(world, capsys):  # noqa: F811
    assert corpus.check_args(corpus.build_parser().parse_args([])) is None
    report = run(corpus.run(_args(world, "--operator-user-id", str(uuid.uuid4()))))
    assert "is not a user" in report["error"]
    json.dumps(report)
    capsys.readouterr()


# --- where each question sits in the book -----------------------------------------------------------------


def test_every_template_has_its_lesson_in_the_book():
    builders = {b.__name__ for builders in corpus.CHAPTERS.values() for b in builders}
    assert set(corpus.LESSON_OF) == builders, "a template without a lesson, or a lesson for no template"
    for s in all_specs():
        version, node = s.curriculum
        book = s.code.split("-")[2]
        chapter = int(s.code.split("-")[3][1:])
        assert version == f"kntt-{corpus.BOOKS[book].replace('_', '-')}", s.code
        assert re.fullmatch(rf"c{chapter}\.b\d{{1,2}}", node), (s.code, node)


async def _ensure_curriculum() -> dict[tuple[str, str], uuid.UUID]:
    wanted = {("kntt-toan-10", "c1.b2"): ("MATH", "GRADE_10"), ("kntt-vat-li-10", "c1.b2"): ("PHYSICS", "GRADE_10")}
    out = {}
    async with tenant_transaction(SYSTEM) as session:
        for (version, node), (subject, grade) in wanted.items():
            await session.execute(
                text(
                    "INSERT INTO curriculum_versions (tenant_id, code, name, subject_code, grade_band, version_label) "
                    "VALUES (:t, :c, :c, :s, :g, 'test') ON CONFLICT (tenant_id, code) DO NOTHING"
                ),
                {"t": SYSTEM, "c": version, "s": subject, "g": grade},
            )
            await session.execute(
                text(
                    "INSERT INTO curriculum_nodes (tenant_id, curriculum_version_id, node_level, code, title) "
                    "SELECT :t, v.id, 'LESSON', :n, :n FROM curriculum_versions v "
                    "WHERE v.tenant_id = :t AND v.code = :c "
                    "ON CONFLICT (curriculum_version_id, code) DO NOTHING"
                ),
                {"t": SYSTEM, "c": version, "n": node},
            )
            out[(version, node)] = await session.scalar(
                text(
                    "SELECT n.id FROM curriculum_nodes n JOIN curriculum_versions v ON v.id = n.curriculum_version_id "
                    "WHERE v.tenant_id = :t AND v.code = :c AND n.code = :n"
                ),
                {"t": SYSTEM, "c": version, "n": node},
            )
    return out


async def _curriculum_of_subset() -> dict[str, uuid.UUID | None]:
    async with tenant_transaction(SYSTEM) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT stable_code, curriculum_node_id FROM questions WHERE tenant_id = :t "
                    "AND (stable_code LIKE 'SYS-K12-T10-C1-%' OR stable_code LIKE 'SYS-K12-L10-C1-%')"
                ),
                {"t": SYSTEM},
            )
        ).all()
    return dict(rows)


def test_questions_are_linked_to_their_lesson_in_the_curriculum_without_touching_their_status(world):  # noqa: F811
    run(_ensure_topics())
    run(corpus.seed(_args(world, apply=True), subset()))  # created before or after the curriculum: either way
    states = run(_states())
    nodes = run(_ensure_curriculum())
    dry = run(corpus.seed(_args(world), subset()))
    assert dry["to_link_to_curriculum"] == sum(1 for v in run(_curriculum_of_subset()).values() if v is None)
    report = run(corpus.seed(_args(world, apply=True), subset()))
    assert report["failed"] == {} and report["created"] == 0
    linked = run(_curriculum_of_subset())
    for s in subset():
        assert linked[s.code] == nodes[s.curriculum], s.code
    assert run(_states()) == states, "linking is metadata: the status axes are as they were"
    again = run(corpus.seed(_args(world, apply=True), subset()))
    assert again["linked_to_curriculum"] == 0 and again["to_link_to_curriculum"] == 0, "idempotent"


# --- the chapter lessons: their formulas, and a new version when they change --------------------------------


def test_every_chapter_has_formulas_that_pass_the_block_validator():
    from scripts.k12_chapter_formulas import CHAPTER_FORMULAS

    assert set(CHAPTER_FORMULAS) == {s.chapter for s in all_specs()}, "38 chapters, each with its formulas"
    for path, formulas in CHAPTER_FORMULAS.items():
        assert 3 <= len(formulas) <= 5, path
        topic = lessons.Topic(uuid.uuid4(), path.split(".")[-1], path, "Chương", "Toán", 8)
        blocks = lessons.offline_lesson(topic, [])
        box = next(b for b in blocks if b["block_type"] == "FORMULA_BOX")
        assert all(f"$${f}$$" in box["payload_json"]["markdown"] for f in formulas), path
        assert lessons.validate("Bài học", SYSTEM, blocks) == [], path  # KaTeX accepts every one of them


def test_refresh_needs_publish_owned_and_a_publisher():
    parser = lessons.build_parser()
    assert "--publish-owned" in lessons.check_args(parser.parse_args(["--refresh-k12", "--offline"]))
    no_publisher = parser.parse_args(["--refresh-k12", "--offline", "--publish-owned", "--audit-reason", REASON])
    assert "publisher" in run(lessons.generate(no_publisher))["error"]


def test_a_changed_formula_box_is_published_as_a_new_version_and_an_unchanged_lesson_is_left(client, world):  # noqa: F811
    run(_ensure_topics())
    run(corpus.seed(_args(world, apply=True), subset()))
    operator = ["--publisher-user-id", str(world["user_a"])]
    base = ["--offline", "--min-questions", "4", "--publish-owned", "--audit-reason", REASON, *operator]
    parse = lessons.build_parser().parse_args
    run(lessons.generate(parse(base)))  # the lessons exist (built with the chapter's formulas)
    slug, path = "bai-hoc-toan-10-c1", "k12.math.toan_10.c1"

    same = run(lessons.generate(parse([*base, "--refresh-k12"])))
    assert slug in same["unchanged"] and slug not in [r["slug"] for r in same["refreshed"]], same

    from scripts.k12_chapter_formulas import CHAPTER_FORMULAS

    original = CHAPTER_FORMULAS[path]
    CHAPTER_FORMULAS[path] = (r"x^2+1=0\ \text{vô nghiệm}",)
    try:
        dry = run(lessons.generate(parse([*base, "--refresh-k12", "--dry-run"])))
        assert slug in [r["slug"] for r in dry["refreshed"]], "a dry run says what it would do"
        before = client.get(f"/api/v1/content/by-slug/{slug}").json()["version"]["version_no"]
        done = run(lessons.generate(parse([*base, "--refresh-k12"])))
        assert slug in [r["slug"] for r in done["refreshed"]], done
    finally:
        CHAPTER_FORMULAS[path] = original
    after = client.get(f"/api/v1/content/by-slug/{slug}").json()
    assert after["version"]["version_no"] > before and "vô nghiệm" in json.dumps(after, ensure_ascii=False)
    back = run(lessons.generate(parse([*base, "--refresh-k12"])))  # the real formulas again: one more version
    assert slug in [r["slug"] for r in back["refreshed"]], back
    final = client.get(f"/api/v1/content/by-slug/{slug}")
    assert "vô nghiệm" not in final.text and "setminus" in final.text
    for word in ("correct_option", "answer_schema", "solution_steps", '"statements"'):
        assert word not in final.text, word
