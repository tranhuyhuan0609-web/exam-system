"""Flow 3 pure rules: SHORT_NUMERIC <-> ESSAY classification, ALSO_ESSAY, and the 12 zero-defect rules."""

from __future__ import annotations

import uuid
from dataclasses import replace

from app.modules.questions.internal.gate_rules import (
    ALSO_ESSAY,
    QUARANTINE,
    AssetProbe,
    GateSnapshot,
    check_zero_defect,
    classify_short_answer,
    fingerprint_of_json,
)

TENANT, QUESTION, VERSION, SKILL_NODE = (uuid.uuid4() for _ in range(4))
ABCD = tuple({"key": k, "text": f"Phương án {k}"} for k in "ABCD")
TAGS = ("SGK_KNTT",)


def snap(**over) -> GateSnapshot:
    base = GateSnapshot(
        tenant_id=TENANT,
        question_id=QUESTION,
        version_id=VERSION,
        stable_code="Q-1",
        item_type="SINGLE_CHOICE",
        exam_framework_tags=TAGS,
        taxonomy_node_id=SKILL_NODE,
        taxonomy_node_type="SKILL",
        stem_json={"text": "Giá trị nào sau đây đúng?"},
        options_json=ABCD,
        option_row_keys=("A", "B", "C", "D"),
        answer_schema={"correct_option": "B"},
        rationale={},
    )
    return replace(base, **over)


def codes(s: GateSnapshot, **kw) -> set[str]:
    return {v.code for v in check_zero_defect(s, **kw)}


def short(value: str, stem: str = "Cho x = 2. Tính giá trị biểu thức.", tags=TAGS, item_type="SHORT_NUMERIC"):
    return classify_short_answer(
        item_type=item_type, stem_text=stem, answer_schema={"value": value}, rationale={}, tags=tags
    )


# --- classification -------------------------------------------------------------------------------


def test_short_number_stays_short_and_a_computation_also_goes_to_essay():
    result = short("12")
    assert result.item_type == "SHORT_NUMERIC" and result.answer_schema == {"value": "12"}
    assert result.tags == ("SGK_KNTT", "ALSO_ESSAY")


def test_counting_true_statements_is_not_also_essay():
    stem = "Cho các phát biểu: a) x > 0. b) y < 1. c) z = 2. d) t = 3. Có bao nhiêu phát biểu đúng?"
    result = short("2", stem)
    assert result.item_type == "SHORT_NUMERIC" and result.tags == ("SGK_KNTT",)


def test_comma_decimal_is_normalised_and_five_characters_become_essay():
    assert short("2,5").answer_schema == {"value": "2.5"}
    long = short("-19.6")
    assert long.item_type == "ESSAY" and long.tags == ("SGK_KNTT",)
    assert long.answer_schema["max_points"] == 0.25 and "-19.6" in long.answer_schema["rubric"]


def test_long_decimal_needs_a_rounding_rule():
    assert short("0.333").item_type == "ESSAY"
    assert short("0.33", "Làm tròn kết quả đến hàng phần trăm.").item_type == "SHORT_NUMERIC"
    assert short("1.234", "Làm tròn đến hàng phần nghìn. Tính x.").item_type == "ESSAY"  # 5 characters


def test_fraction_is_essay_and_essay_drops_also_essay():
    assert short("1/3").item_type == "ESSAY"
    again = short("-19.6", tags=("SGK_KNTT", "ALSO_ESSAY"), item_type="ESSAY")
    assert "ALSO_ESSAY" not in again.tags


def test_drag_drop_and_other_types_are_not_touched():
    drag = classify_short_answer(
        item_type="ESSAY", stem_text="x", answer_schema={"value": "5"}, rationale={}, tags=("SGK_KNTT", "DRAG_DROP")
    )
    assert not drag.changed
    choice = classify_short_answer(
        item_type="SINGLE_CHOICE", stem_text="x", answer_schema={"correct_option": "A"}, rationale={}, tags=TAGS
    )
    assert not choice.changed


# --- the 12 rules ---------------------------------------------------------------------------------


def test_a_clean_single_choice_passes():
    assert codes(snap()) == set()


def test_rule_1_and_2_taxonomy_and_tag():
    assert "TAXONOMY_NOT_SKILL" in codes(snap(taxonomy_node_type="TOPIC"))
    assert "TAXONOMY_NOT_SKILL" in codes(snap(taxonomy_node_id=None, taxonomy_node_type=None))
    assert "SGK_TAG_MISSING" in codes(snap(exam_framework_tags=("DRAG_DROP",)))


def test_rule_3_single_choice():
    assert "CHOICE_OPTIONS_NOT_ABCD" in codes(snap(options_json=ABCD[:3]))
    assert "CHOICE_OPTIONS_NOT_ABCD" in codes(snap(option_row_keys=("A", "B", "C")))
    prefixed = ({"key": "A", "text": "A. 5"}, *ABCD[1:])
    assert "OPTION_HAS_LETTER_PREFIX" in codes(snap(options_json=prefixed))
    placeholder = ({"key": "A", "text": "Xem hình minh họa"}, *ABCD[1:])
    assert "OPTION_IS_FIGURE_PLACEHOLDER" in codes(snap(options_json=placeholder))
    assert "NO_UNIQUE_CORRECT_OPTION" in codes(snap(answer_schema={"correct_option": "E"}))


def test_rule_4_cluster_true_false():
    options = tuple({"key": k, "text": f"Ý {k}"} for k in "abcd")
    ok = snap(
        item_type="CLUSTER_TRUE_FALSE",
        options_json=options,
        option_row_keys=tuple("abcd"),
        answer_schema={"statements": dict.fromkeys("abcd", True)},
    )
    assert codes(ok) == set()
    assert "CLUSTER_ANSWER_SCHEMA_INVALID" in codes(replace(ok, answer_schema={"statements": {"a": True}}))
    assert "CLUSTER_ANSWER_SCHEMA_INVALID" in codes(
        replace(ok, answer_schema={"statements": dict.fromkeys("abcd", "yes")})
    )
    assert "CLUSTER_STATEMENTS_NOT_ABCD" in codes(replace(ok, option_row_keys=("a", "b")))


def test_rule_5_short_numeric():
    ok = snap(item_type="SHORT_NUMERIC", options_json=(), option_row_keys=(), answer_schema={"value": "12.5"})
    assert codes(ok) == set()
    assert "SHORT_VALUE_INVALID" in codes(replace(ok, answer_schema={"value": "-19.6"}))
    assert "SHORT_VALUE_INVALID" in codes(replace(ok, answer_schema={"value": "1/3"}))
    assert "SHORT_HAS_OPTIONS" in codes(replace(ok, options_json=ABCD))


def test_rule_6_essay():
    ok = snap(item_type="ESSAY", options_json=(), option_row_keys=(), answer_schema={"rubric": "Đủ ý", "max_points": 1})
    assert codes(ok) == set()
    assert "ESSAY_RUBRIC_EMPTY" in codes(replace(ok, answer_schema={"rubric": " ", "max_points": 1}))
    placeholder = replace(ok, answer_schema={"rubric": "Không đủ thông tin", "max_points": 1})
    assert "ESSAY_RUBRIC_PLACEHOLDER" in codes(placeholder)
    assert "ESSAY_TAGGED_ALSO_ESSAY" in codes(replace(ok, exam_framework_tags=("SGK_KNTT", "ALSO_ESSAY")))


def drag(dd=None, **over):
    base_dd = {
        "kind": "FILL_BLANK",
        "bank": ["một", "hai", "ba"],
        "slots": [
            {"key": "s1", "prompt": "Số {{blank}} là nhỏ nhất"},
            {"key": "s2", "prompt": "Số {{blank}} lớn nhất"},
        ],
    }
    base = snap(
        item_type="ESSAY",
        options_json=(),
        option_row_keys=(),
        exam_framework_tags=("SGK_KNTT", "DRAG_DROP"),
        stem_json={"text": "Kéo thả", "drag_drop": {**base_dd, **(dd or {})}},
        answer_schema={"rubric": "Đúng cả hai ô", "max_points": 1, "drag_drop_answers": {"s1": "một", "s2": "ba"}},
    )
    return replace(base, **over)


def with_answers(s: GateSnapshot, answers: dict[str, str]) -> GateSnapshot:
    return replace(s, answer_schema={**s.answer_schema, "drag_drop_answers": answers})


def test_rule_7_drag_drop():
    assert codes(drag()) == set()
    assert "DRAG_DROP_ANSWERS_LEAK" in codes(drag(dd={"answers": {"s1": "một"}}))
    leaky_text = replace(drag(), stem_json={**drag().stem_json, "text": "Điền {{blank}}"})
    assert "DRAG_DROP_BLANK_IN_TEXT" in codes(leaky_text)
    assert "DRAG_DROP_BANK_TOO_SMALL" in codes(drag(dd={"bank": ["một", "ba"]}))
    two = [{"key": "s1", "prompt": "{{blank}} và {{blank}}"}, {"key": "s2", "prompt": "Số {{blank}}"}]
    assert "DRAG_DROP_SLOT_BLANK_COUNT" in codes(drag(dd={"slots": two}))
    none = [{"key": "s1", "prompt": "Không có ô"}, {"key": "s2", "prompt": "Số {{blank}}"}]
    assert "DRAG_DROP_SLOT_BLANK_COUNT" in codes(drag(dd={"slots": none}))
    assert "DRAG_DROP_ANSWER_NOT_IN_BANK" in codes(with_answers(drag(), {"s1": "bốn", "s2": "ba"}))
    assert "DRAG_DROP_BANK_SHORT_OF_CHIPS" in codes(with_answers(drag(), {"s1": "một", "s2": "một"}))
    assert "DRAG_DROP_ANSWERS_MISSING" in codes(replace(drag(), answer_schema={"rubric": "x", "max_points": 1}))
    assert "DRAG_DROP_NOT_ESSAY" in codes(replace(drag(), item_type="SHORT_NUMERIC"))
    assert "DRAG_DROP_TAG_MISSING" in codes(replace(drag(), exam_framework_tags=("SGK_KNTT",)))


def test_matching_does_not_need_blanks_or_three_chips():
    dd = {
        "kind": "MATCHING",
        "bank": ["x", "y"],
        "slots": [{"key": "s1", "prompt": "Một"}, {"key": "s2", "prompt": "Hai"}],
    }
    assert codes(with_answers(drag(dd=dd), {"s1": "x", "s2": "y"})) == set()


def test_rule_8_and_9_leaks_and_broken_escapes():
    for marker in ("Trả lời:", "Hướng dẫn giải", "[IMG#1]", "(Ảnh bảng 2)"):
        assert "SOLUTION_LEAK" in codes(snap(stem_json={"text": f"Câu hỏi {marker}"}))
    for broken in ("a\x0cb", "\t" + "ext{m}", "$\na$.", "\\log_1(x)", "Chọn công thức\n1 1 1 1"):
        assert "BROKEN_ESCAPE" in codes(snap(stem_json={"text": broken})), repr(broken)
    assert "BROKEN_ESCAPE" in codes(snap(options_json=({"key": "A", "text": "\x0c"}, *ABCD[1:])))
    assert "BROKEN_ESCAPE" in codes(snap(options_json=({"key": "A", "text": "S = bcsinA."}, *ABCD[1:])))
    assert "BROKEN_ESCAPE" in codes(snap(options_json=({"key": "D", "text": "S = bcsinB. 2 2 2 2"}, *ABCD[:3])))


def test_rule_10_pure_drawing_is_quarantined_but_a_mixed_task_is_not():
    result = check_zero_defect(snap(stem_json={"text": "Vẽ đồ thị hàm số y = x^2."}))
    assert [(v.code, v.disposition) for v in result if v.rule == 10] == [("DRAWING_TASK", QUARANTINE)]
    mixed = snap(stem_json={"text": "Vẽ đồ thị hàm số y = x^2. Tính diện tích hình phẳng."})
    assert "DRAWING_TASK" not in codes(mixed)
    assert "DRAWING_TASK" in codes(snap(stem_json={"text": "Vẽ bảng biến thiên của hàm số."}))


def media_snapshot(ids, kind=None):
    media = [{"type": "image", "asset_id": str(i), **({"kind": kind} if kind else {})} for i in ids]
    return snap(stem_json={"text": "Hình bên", "media": media}, asset_ids=frozenset(ids))


def test_rule_11_media():
    a = uuid.uuid4()
    good = {a: AssetProbe(200, 100)}
    assert codes(media_snapshot([a]), asset_probes=good) == set()
    assert "MEDIA_IMAGE_UNUSABLE" in codes(media_snapshot([a]), asset_probes={a: AssetProbe(9, 100)})
    assert "MEDIA_IMAGE_UNUSABLE" in codes(media_snapshot([a]), asset_probes={a: None})
    assert "MEDIA_NOT_A_FIGURE" in codes(media_snapshot([a], "EQUATION_ONLY"), asset_probes=good)
    assert "MEDIA_NOT_A_FIGURE" in codes(media_snapshot([a], "TEXT_DUPLICATE"), asset_probes=good)
    out_of_sync = replace(media_snapshot([a]), asset_ids=frozenset())
    assert "MEDIA_ASSETS_OUT_OF_SYNC" in codes(out_of_sync, asset_probes=good)
    extra_row = replace(media_snapshot([a]), asset_ids=frozenset({a, uuid.uuid4()}))
    assert "MEDIA_ASSETS_OUT_OF_SYNC" in codes(extra_row, asset_probes=good)


def test_rule_12_duplicate_fingerprint_is_quarantined():
    s = snap()
    seen = frozenset({fingerprint_of_json(s.stem_json, s.options_json)})
    result = check_zero_defect(s, published_fingerprints=seen)
    assert [(v.code, v.disposition) for v in result] == [("DUPLICATE_OF_PUBLISHED", QUARANTINE)]
    spaced = replace(s, stem_json={"text": "  GIÁ TRỊ nào  sau đây đúng? "})  # same after normalisation
    assert "DUPLICATE_OF_PUBLISHED" in codes(spaced, published_fingerprints=seen)
    assert codes(replace(s, stem_json={"text": "Khác hẳn"}), published_fingerprints=seen) == set()


def test_unsupported_item_types_are_never_published_automatically():
    assert "ITEM_TYPE_NOT_AUTO_PUBLISHABLE" in codes(snap(item_type="MULTIPLE_SELECT"))
    assert "ITEM_TYPE_NOT_AUTO_PUBLISHABLE" in codes(snap(item_type="GROUP_STEM"))


def test_rule_11_rejects_spurious_multi_figures_on_text_only_stems():
    a, b = uuid.uuid4(), uuid.uuid4()
    probes = {a: AssetProbe(200, 150), b: AssetProbe(220, 160)}
    media = [{"type": "image", "asset_id": str(a)}, {"type": "image", "asset_id": str(b)}]
    text_only = snap(
        stem_json={"text": "Trường hợp làm biến đổi nội năng không do thực hiện công là?", "media": media},
        asset_ids=frozenset({a, b}),
    )
    assert "MEDIA_SPURIOUS_MULTI_FIGURE" in codes(text_only, asset_probes=probes)
    with_cue = snap(
        stem_json={"text": "Quan sát hình bên dưới và tìm khoảng đồng biến.", "media": media},
        asset_ids=frozenset({a, b}),
    )
    assert "MEDIA_SPURIOUS_MULTI_FIGURE" not in codes(with_cue, asset_probes=probes)
    single_fig = snap(
        stem_json={"text": "Thanh BC nhẹ gắn vào tường.", "media": media[:1]},
        asset_ids=frozenset({a}),
    )
    assert "MEDIA_SPURIOUS_MULTI_FIGURE" not in codes(single_fig, asset_probes={a: AssetProbe(200, 150)})


def test_rule_9_and_1_reject_external_urls_missing_formulas_incomplete_tables_and_topic_mismatch():
    imgur_snap = snap(stem_json={"text": "Đồ thị như hình:\n![fig](https://i.imgur.com/3Q5zW5p.png)"})
    assert "EXTERNAL_URL_IN_TEXT" in codes(imgur_snap)

    blank_gap = snap(stem_json={"text": "Khai triển . Các mệnh đề sau đúng hay sai?"})
    assert "MISSING_FORMULA_HOLE" in codes(blank_gap)
    blank_gap2 = snap(
        item_type="CLUSTER_TRUE_FALSE",
        options_json=tuple(
            {"key": k, "text": txt}
            for k, txt in zip(
                "abcd",
                [
                    "Hệ số của là .",
                    "Chọn giáo viên nữ có cách.",
                    "Giá trị là $5$.",
                    "Đúng.",
                ],
                strict=True,
            )
        ),
        option_row_keys=("a", "b", "c", "d"),
        answer_schema={"statements": {"a": True, "b": False, "c": True, "d": False}},
    )
    assert "MISSING_FORMULA_HOLE" in codes(blank_gap2)

    table_only = snap(
        stem_json={
            "text": (
                "Sải cánh (cm) của 90 con chim Sẻ được ghi lại trong bảng dưới đây:\n"
                "| Sải cánh | 18 | 19 |\n|---|---|\n| Số lượng | 6 | 11 |"
            )
        }
    )
    assert "STEM_INCOMPLETE_NO_PROMPT" in codes(table_only)
    table_with_ask = snap(
        stem_json={
            "text": "Cho bảng sau. Tính số trung bình của mẫu số liệu:\n| x | 18 | 19 |\n|---|---|---|\n| f | 6 | 11 |"
        }
    )
    assert "STEM_INCOMPLETE_NO_PROMPT" not in codes(table_with_ask)

    wrong_topic = snap(
        taxonomy_code_path="k12.math.toan_10.c6.b14.d1",
        stem_json={"text": "Tìm khoảng biến thiên của mẫu số liệu thống kê sau: 1; 2; 5; 9."},
    )
    assert "TOPIC_TEXT_MISMATCH" in codes(wrong_topic)
    right_topic = snap(
        taxonomy_code_path="k12.math.toan_10.c5.b13.d1",
        stem_json={"text": "Tìm khoảng biến thiên của mẫu số liệu thống kê sau: 1; 2; 5; 9."},
    )
    assert "TOPIC_TEXT_MISMATCH" not in codes(right_topic)


def test_rule_6_and_9_block_leaked_tf_essays_prefixes_broken_tables_and_unformatted_polys():
    leaked_tf = snap(
        item_type="ESSAY",
        options_json=(),
        option_row_keys=(),
        stem_json={"text": "Cho mẫu số liệu:\na) Mệnh đề 1\nb) Mệnh đề 2\nc) Mệnh đề 3\nd) Mệnh đề 4"},
        answer_schema={"rubric": "a) Sai\nb) Đúng\nc) Sai\nd) Đúng", "max_points": 1.0},
    )
    assert "ESSAY_LEAKED_TRUE_FALSE" in codes(leaked_tf)

    placeholder_essay = snap(
        item_type="ESSAY",
        options_json=(),
        option_row_keys=(),
        answer_schema={"rubric": "Không thể giải do văn bản đề bài bị thiếu dữ kiện quan trọng.", "max_points": 1.0},
    )
    assert "ESSAY_RUBRIC_PLACEHOLDER" in codes(placeholder_essay)

    prefixed = snap(stem_json={"text": "Câu 25 (101-2023) Trong không gian Oxyz, mặt phẳng (Oxz) có phương trình là"})
    assert "STEM_HAS_QUESTION_PREFIX" in codes(prefixed)

    mangled_table = snap(stem_json={"text": "| A | B |\n:---; :---:|\n| 1 | 2 |"})
    assert "BROKEN_MARKDOWN_TABLE" in codes(mangled_table)

    bare_poly = snap(
        options_json=(
            {"key": "A", "text": "y = x3 −3x+1."},
            {"key": "B", "text": "y = x3 −3x−1."},
            {"key": "C", "text": "y = −x3 −3x−1."},
            {"key": "D", "text": "y = −x3 +3x+1."},
        ),
    )
    assert "UNFORMATTED_POLYNOMIAL" in codes(bare_poly)


def test_rule_1_6_8_9_11_block_cid_merged_questions_empty_subitems_and_physics12_mismatch():
    cid_snap = snap(stem_json={"text": "Mọ(cid:11)(cid:4)t vật có trục quay cố định."})
    assert "BROKEN_ESCAPE" in codes(cid_snap)

    merged = snap(
        stem_json={"text": "Trong không gian khẳng định nào sai?\n| Câu 5. Mệnh đề nào đúng? | |\n| --- | --- |"}
    )
    assert "MERGED_ADJACENT_QUESTION" in codes(merged)

    empty_sub = snap(
        item_type="ESSAY",
        options_json=(),
        option_row_keys=(),
        stem_json={"text": "Tìm tập giá trị của hàm số sau:\n\na) ;"},
        answer_schema={"rubric": "Không thể xác định vì thiếu hình ảnh.", "max_points": 0.5},
    )
    assert {"MISSING_FORMULA_HOLE", "ESSAY_RUBRIC_PLACEHOLDER"} <= codes(empty_sub)

    mcq_rubric = snap(
        item_type="ESSAY",
        options_json=(),
        option_row_keys=(),
        answer_schema={
            "rubric": "Tìm E:\nA. 1730V/m B. 1520V/m\nC. 1341V/m D. 1124V/m",
            "max_points": 0.5,
        },
    )
    assert "ESSAY_RUBRIC_IS_ANOTHER_MCQ" in codes(mcq_rubric)

    a, b = uuid.uuid4(), uuid.uuid4()
    missing_fig = snap(
        stem_json={
            "text": "Dụng cụ đo gồm:\nHình 1. Pin Hình 2. Máy phát Hình 4. Dây dẫn",
            "media": [{"type": "image", "asset_id": str(a)}, {"type": "image", "asset_id": str(b)}],
        },
        options_json=tuple(
            {"key": k, "text": f"Hình {i}."}
            for k, i in zip("ABCD", ["1,2,3", "2,3,4", "1,3,4", "1,2,4"], strict=True)
        ),
        asset_ids=frozenset({a, b}),
    )
    assert "MISSING_REFERENCED_FIGURES" in codes(
        missing_fig, asset_probes={a: AssetProbe(100, 100), b: AssetProbe(100, 100)}
    )

    p12_wrong = snap(
        taxonomy_code_path="k12.physics.vat_li_12.c4.b13.d2",
        stem_json={"text": "Quy ước dấu nào phù hợp với định luật I của Nhiệt động lực học?"},
    )
    assert "TOPIC_TEXT_MISMATCH" in codes(p12_wrong)

    cls = classify_short_answer(
        item_type="SHORT_NUMERIC",
        stem_text="200g đồng truyền 760J tăng từ 20C lên 60C. Tìm nhiệt dung riêng của đồng.",
        answer_schema={"value": "95"},
        rationale={},
        tags=("SGK_KNTT",),
    )
    assert cls.item_type == "SHORT_NUMERIC" and ALSO_ESSAY in cls.tags

    assert "BROKEN_ESCAPE" in codes(
        snap(
            options_json=tuple(
                {"key": k, "text": f"$0,{i} \\mum$."} for k, i in zip("ABCD", [5, 6, 7, 8], strict=True)
            )
        )
    )
    assert {"STEM_INCOMPLETE_NO_PROMPT", "ESSAY_RUBRIC_PLACEHOLDER"} <= codes(
        snap(
            item_type="ESSAY",
            options_json=(),
            option_row_keys=(),
            stem_json={"text": "Cho đồ thị biểu diễn vận tốc của hai chất điểm như hình vẽ sau."},
            answer_schema={"rubric": "Sai", "max_points": 0.5},
        )
    )
    multi_part = classify_short_answer(
        item_type="ESSAY",
        stem_text="a) Tính vận tốc ban đầu.\nb) Tính gia tốc.",
        answer_schema={"value": "5", "rubric": "5"},
        rationale={},
        tags=("SGK_KNTT",),
    )
    assert multi_part.item_type == "ESSAY" and ALSO_ESSAY not in multi_part.tags


def test_essay_gdpt2018_promotion_to_short_numeric_plus_also_essay():
    # Single-part integer in -999..9999 & real <= 4 chars (incl. 0, negatives, 9999, 12.5, -0.2, 1/2) -> promote
    for stem, rub, exp in [
        ("Biết diện tích hình thang cong bằng 6. Tìm a?", "a = 2", "2"),
        ("Tính cường độ dòng điện trong mạch.", "0,2 A", "0.2"),
        ("Tính giá trị nhỏ nhất của hàm số.", "0", "0"),
        ("Tính giá trị nhỏ nhất của hàm số.", "-5", "-5"),
        ("Tính giá trị biểu thức.", "-999", "-999"),
        ("Tính tổng số cách chọn.", "9999", "9999"),
        ("Tính vận tốc v.", "12,5", "12.5"),
        ("Tính vận tốc v.", "-0,2", "-0.2"),
        ("Tính vận tốc gần đúng.", r"$v_2 \approx 7{,}91\text{ m/s}$", "7.91"),
        ("Tính vận tốc của xe.", r"Vận tốc của xe sau khi hòn đá rơi vào cát là $v = 7{,}8\text{ m/s}$.", "7.8"),
        (
            "Tìm gia tốc tức thời.",
            r"Gia tốc tức thời của vật tại thời điểm $t = 5$ giây là $-79\text{ cm/s}^2$.",
            "-79",
        ),
        ("Tìm số điểm cực trị của hàm số.", "5 điểm cực trị", "5"),
        ("Xác định góc nhỏ nhất alpha (độ).", r"$\alpha_{\min} = 45^\circ$", "45"),
        ("Tính nghiệm phương trình.", r"\frac{1}{2}", "0.5"),
    ]:
        ok = classify_short_answer(
            item_type="ESSAY",
            stem_text=stem,
            answer_schema={"rubric": rub, "max_points": 0.5},
            rationale={},
            tags=("SGK_KNTT",),
        )
        assert ok.item_type == "SHORT_NUMERIC" and ok.answer_schema == {"value": exp}
        assert ALSO_ESSAY in ok.tags

    # Exclusions: out of 4-box range (> 4 chars: -1000, 10000, -12.5, 0.125), non-numeric proof, multi-part
    for stem, rub in [
        ("Tính tổng số cách chọn.", "10000"),
        ("Tính giá trị biểu thức.", "-1000"),
        ("Tính vận tốc v.", "-12,5"),
        ("Tính giá trị gần đúng.", "0,125"),
        ("Chứng minh biểu thức bằng 2.", "2"),
        ("a) Tính v1.\nb) Tính v2.", "2"),
    ]:
        kept = classify_short_answer(
            item_type="ESSAY",
            stem_text=stem,
            answer_schema={"rubric": rub, "max_points": 0.5},
            rationale={},
            tags=("SGK_KNTT",),
        )
        assert kept.item_type == "ESSAY" and ALSO_ESSAY not in kept.tags

    # Counting propositions without "đúng/sai" keyword stays SHORT_NUMERIC (not downgraded to ESSAY)
    prop_count = classify_short_answer(
        item_type="SHORT_NUMERIC",
        stem_text=(
            "Cho các phát biểu sau:\na) 17 là số nguyên tố.\nb) Học vui quá!\n"
            "Hỏi có bao nhiêu phát biểu là một mệnh đề?"
        ),
        answer_schema={"value": "1"},
        rationale={},
        tags=("SGK_KNTT",),
    )
    assert prop_count.item_type == "SHORT_NUMERIC" and ALSO_ESSAY not in prop_count.tags

    # Computation phrasing with "tối đa bao nhiêu" keeps ALSO_ESSAY
    comp_keep = classify_short_answer(
        item_type="SHORT_NUMERIC",
        stem_text="Bạn Lan có thể mua được tối đa bao nhiêu quyển tập?",
        answer_schema={"value": "11"},
        rationale={},
        tags=("SGK_KNTT", "ALSO_ESSAY"),
    )
    assert comp_keep.item_type == "SHORT_NUMERIC" and ALSO_ESSAY in comp_keep.tags

    # Greek-symbol equations with units (`$\Delta U = 750\text{ kJ}$`) promote to SHORT_NUMERIC + ALSO_ESSAY
    delta_u = classify_short_answer(
        item_type="ESSAY",
        stem_text="Độ tăng nội năng của lượng khí là bao nhiêu kJ?",
        answer_schema={"rubric": r"$\Delta U = 750\text{ kJ}$", "max_points": 0.25},
        rationale={},
        tags=("SGK_KNTT",),
    )
    assert delta_u.item_type == "SHORT_NUMERIC" and delta_u.answer_schema == {"value": "750"}
    assert ALSO_ESSAY in delta_u.tags


def test_essay_rejects_bare_mcq_letter_rubric() -> None:
    s = snap(
        item_type="ESSAY",
        options_json=(),
        option_row_keys=(),
        answer_schema={"rubric": "Chọn D", "max_points": 0.25},
    )
    assert "ESSAY_MCQ_LETTER_RUBRIC" in codes(s)

    s_missing_fig = snap(
        stem_json={"text": "Nhiệt kế ở hình bên đang chỉ bao nhiêu K?", "media": []},
    )
    assert "MISSING_REQUIRED_FIGURE" in codes(s_missing_fig)

    s_projection_ok = snap(
        stem_json={
            "text": "Dđđh có thể được coi như hình chiếu của một chuyển động tròn đều xuống một trục.",
            "media": [],
        },
    )
    assert "MISSING_REQUIRED_FIGURE" not in codes(s_projection_ok)

    s_proc_essay = snap(
        item_type="ESSAY",
        options_json=(),
        option_row_keys=(),
        stem_json={"text": "Các bước dùng nhiệt kế:\na) Vẩy nhẹ.\nb) Lau sạch."},
        answer_schema={"rubric": "Các bước đúng trong quy trình là: b, a.", "max_points": 0.25},
    )
    assert "ESSAY_LEAKED_TRUE_FALSE" not in codes(s_proc_essay)

    chem_g = classify_short_answer(
        item_type="ESSAY",
        stem_text="1 mol khí Helium thì có khối lượng là bao nhiêu gam?",
        answer_schema={"rubric": "4 gam", "max_points": 0.25},
        rationale={},
        tags=("SGK_KNTT",),
    )
    assert chem_g.item_type == "SHORT_NUMERIC" and chem_g.answer_schema == {"value": "4"}
    assert ALSO_ESSAY in chem_g.tags

    chem_mol = classify_short_answer(
        item_type="ESSAY",
        stem_text="8 g khí Oxygen là khối lượng của bao nhiêu mol khí này?",
        answer_schema={"rubric": "0,25", "max_points": 0.25},
        rationale={},
        tags=("SGK_KNTT",),
    )
    assert chem_mol.item_type == "SHORT_NUMERIC" and chem_mol.answer_schema == {"value": "0.25"}
    assert ALSO_ESSAY in chem_mol.tags

    stats_median = classify_short_answer(
        item_type="ESSAY",
        stem_text="Chỉ số IQ: 60 72 63 83 68 90 74 86 74 80 82. Tìm số trung vị của mẫu số liệu vừa cho",
        answer_schema={"rubric": "Số trung vị của mẫu số liệu là $74$", "max_points": 0.4},
        rationale={},
        tags=("SGK_KNTT",),
    )
    assert stats_median.item_type == "SHORT_NUMERIC" and stats_median.answer_schema == {"value": "74"}
    assert ALSO_ESSAY in stats_median.tags

    tf_essay_sub = snap(
        item_type="CLUSTER_TRUE_FALSE",
        options_json=tuple({"key": k, "text": f"Sub {k}"} for k in "abcd"),
        option_row_keys=("a", "b", "c", "d"),
        stem_json={"text": "Cho khối tứ diện đều $ABCD$ cạnh $a$. Tính:"},
        answer_schema={"statements": {"a": True, "b": True, "c": True, "d": True}},
    )
    assert "CLUSTER_IS_ESSAY_SUBPARTS" in codes(tf_essay_sub)

    for stem_s, rub_s, exp in (
        ("Hãy tìm khoảng biến thiên của mẫu số liệu ghép nhóm trên.", "25 (cm)", "25"),
        ("Tính góc phẳng nhị diện [S, BC, A].", r"$60^{\circ}$", "60"),
        ("Tính chu kì $T$ của con lắc này.", "2,8 giây", "2.8"),
        ("Tính đạo hàm $g'(2)$.", "$g'(2) = 2$", "2"),
        ("Xác suất để bóng đèn được chọn có màu đỏ, biết rằng bóng đèn đó tốt là?", "$0{,}4$", "0.4"),
        ("Tạo góc bao nhiêu độ (làm tròn đến hàng đơn vị)?", "48°", "48"),
    ):
        promoted = classify_short_answer(
            item_type="ESSAY",
            stem_text=stem_s,
            answer_schema={"rubric": rub_s, "max_points": 0.25},
            rationale={},
            tags=("SGK_KNTT",),
        )
        assert promoted.item_type == "SHORT_NUMERIC" and promoted.answer_schema == {"value": exp}, (stem_s, rub_s)
        assert ALSO_ESSAY in promoted.tags


def test_physics_flattened_notation_and_incomplete_stems_are_blocked() -> None:
    # Un-stripped textbook prefix
    assert "STEM_HAS_QUESTION_PREFIX" in codes(snap(stem_json={"text": "(SBT- KNTT) Chọn câu đúng."}))
    # Mid-sentence dropped OLE formula ("được xác định bằng Nếu ...") & dropped variable (", là một điểm ...")
    q28 = snap(
        item_type="SHORT_NUMERIC",
        options_json=(),
        option_row_keys=(),
        stem_json={"text": "Thả rơi tự do thì thời gian chạm đất được xác định bằng Nếu lấy $g = 9{,}8$ thì?"},
        answer_schema={"value": "19.6"},
    )
    assert "MISSING_FORMULA_HOLE" in codes(q28)
    q5_hole = snap(
        item_type="ESSAY",
        options_json=(),
        option_row_keys=(),
        stem_json={"text": "Cho tứ diện $ABCD$. Gọi $G$ là trọng tâm của tứ diện, là một điểm trong không gian."},
        answer_schema={"rubric": "Đúng", "max_points": 0.25},
    )
    assert "MISSING_FORMULA_HOLE" in codes(q5_hole)
    # Incomplete ESSAY proof stub ending on colon
    q6_stub = snap(
        item_type="ESSAY",
        options_json=(),
        option_row_keys=(),
        stem_json={"text": "Cho hình hộp, chứng minh:"},
        answer_schema={"rubric": "Đúng", "max_points": 0.25},
    )
    assert "STEM_INCOMPLETE_NO_PROMPT" in codes(q6_stub)
    # Flattened Physics scientific notation & compound SI units
    for bad in (
        "Mật độ electron là 8,50×1028 m-3.",
        "Điện tích là 1,60×10-19 C.",
        "Khối lượng riêng 9,00×103 kg/m3 và NA = 6,02×1023 mol-1.",
        "Có 7,5×1018 electron và gia tốc 9,8 m/s2.",
    ):
        assert "FLATTENED_SCIENTIFIC_NOTATION" in codes(snap(stem_json={"text": bad})), bad
    # Properly LaTeX-formatted Physics text passes cleanly
    clean = snap(
        stem_json={
            "text": (
                r"Mật độ electron là $8{,}50\times 10^{28}\text{ m}^{-3}$, "
                r"điện tích $1{,}60\times 10^{-19}$ C, $9{,}00\times 10^{3}\text{ kg/m}^{3}$, "
                r"$6{,}02\times 10^{23}\text{ mol}^{-1}$, gia tốc $9{,}8\text{ m/s}^{2}$. Chọn câu đúng?"
            )
        }
    )
    assert "FLATTENED_SCIENTIFIC_NOTATION" not in codes(clean)
    # Stray `\$` before LaTeX commands, `$$...$` mismatched blocks, empty \vec{}, and unbalanced `$` trigger Rule 9
    bad_opt_a = {"key": "A", "text": r"$$\frac{a_1}{a_2} = \frac{b_1}{b_2} \$\neq $\frac{c_1}{c_2}$$"}
    assert "MALFORMED_LATEX_DELIMITERS" in codes(snap(options_json=(bad_opt_a, *ABCD[1:])))
    assert "MALFORMED_LATEX_DELIMITERS" in codes(
        snap(stem_json={"text": r"với $$a_2$ . $b_2$ . $c_2 \$\neq 0. Hai đường thẳng d_1$ và $d_2$ trùng nhau khi$"})
    )
    assert "MALFORMED_LATEX_DELIMITERS" in codes(snap(stem_json={"text": r"Vectơ $\vec{}$ cùng hướng?"}))
    # Ellipsis / placeholder-only option (e.g. `C. $\dots$`) must block publish via MISSING_FORMULA_HOLE
    hole_opt = {"key": "C", "text": r"$\dots$"}
    assert "MISSING_FORMULA_HOLE" in codes(snap(options_json=(*ABCD[:2], hole_opt, ABCD[3])))
    # Flattened sci notation or units even inside `$...$` trigger FLATTENED_SCIENTIFIC_NOTATION
    assert "FLATTENED_SCIENTIFIC_NOTATION" in codes(snap(stem_json={"text": r"Điện tích $q = 1{,}6 \cdot 10-19$ C."}))
    assert "FLATTENED_SCIENTIFIC_NOTATION" in codes(snap(stem_json={"text": r"Gia tốc $g = 9{,}8 m/s2$."}))


def test_ocr_debris_placeholder_options_and_unreadable_rubric_are_blocked() -> None:
    # Literal OCR escaped newline debris (\nin, \ntrang, ...) & mangled Vietnamese OCR words
    ocr_bad = snap(
        item_type="ESSAY",
        options_json=(),
        option_row_keys=(),
        stem_json={"text": r"Tim {2q}*2 biét rele $= 0,1,2,...\nin 2 4$ suy ra $7a\ntrang 37$"},
        answer_schema={"rubric": "Đáp số chi tiết.", "max_points": 0.25},
    )
    assert "BROKEN_ESCAPE" in codes(ocr_bad)
    # Valid LaTeX `\not`, `\neq`, `\notin`, `\nabla` must NOT trigger BROKEN_ESCAPE
    valid_n = snap(stem_json={"text": r"Cho $x \notin \mathbb{Q}$, $x \neq 0$, $\vec{F} = -\nabla U$. Chọn câu đúng?"})
    assert "BROKEN_ESCAPE" not in codes(valid_n)

    # Ellipsis placeholder in stem (`f(x) = ...`), empty subparts (`Tính: a) ;b)`), and placeholder/bare A..D options
    assert "MISSING_FORMULA_HOLE" in codes(
        snap(stem_json={"text": r"Với giá trị nào của $k$ thì hàm số $f(x)=\dots$ có giá trị lớn nhất bằng $M$?"})
    )
    assert "MISSING_FORMULA_HOLE" in codes(
        snap(
            item_type="ESSAY",
            options_json=(),
            option_row_keys=(),
            stem_json={"text": "Tính: a) ;b)"},
            answer_schema={"rubric": "Đáp số đúng.", "max_points": 0.25},
        )
    )
    assert "MISSING_FORMULA_HOLE" in codes(
        snap(
            stem_json={"text": "Hàm số đạt giá trị lớn nhất là"},
            options_json=tuple({"key": k, "text": f"${k}$"} for k in "ABCD"),
        )
    )
    assert "MISSING_FORMULA_HOLE" in codes(
        snap(
            stem_json={"text": "Hàm số đạt giá trị lớn nhất là"},
            options_json=tuple({"key": k, "text": rf"${k}\;\dots$"} for k in "ABCD"),
        )
    )
    # Bare A..D options WITH an attached figure (diagram/BBT image) are allowed
    fig_id = uuid.uuid4()
    assert "MISSING_FORMULA_HOLE" not in codes(
        snap(
            stem_json={
                "text": "Bảng biến thiên của hàm số $y = -x^2 + 2x - 1$ là:",
                "media": [{"asset_id": str(fig_id)}],
            },
            options_json=tuple({"key": k, "text": k} for k in "ABCD"),
            asset_ids=frozenset({fig_id}),
        ),
        asset_probes={fig_id: AssetProbe(200, 150)},
    )
    # Rubric admitting unreadable question must block publish
    bad_rub = snap(
        item_type="ESSAY",
        options_json=(),
        option_row_keys=(),
        stem_json={"text": "Tính giá trị biểu thức $A$."},
        answer_schema={"rubric": "Không đủ dữ liệu (câu hỏi không hiển thị) để chấm.", "max_points": 0.25},
    )
    assert "ESSAY_RUBRIC_PLACEHOLDER" in codes(bad_rub)
    bad_extract_rub = snap(
        item_type="ESSAY",
        options_json=(),
        option_row_keys=(),
        stem_json={"text": "Tính đạo hàm của hàm số $y = x^2 e^{-2x}$."},
        answer_schema={"rubric": "Không thể trích xuất đề bài và hình vẽ vì không có dữ liệu ảnh.", "max_points": 0.25},
    )
    assert "ESSAY_RUBRIC_PLACEHOLDER" in codes(bad_extract_rub)

    # Valid Hooke's law physics rubric containing "không áp dụng được" must NOT false-positive
    hooke_ok = snap(
        item_type="ESSAY",
        options_json=(),
        option_row_keys=(),
        stem_json={
            "text": "Áp dụng định luật Hooke khi vật $2{,}1\\text{ N}$ như hình.",
            "media": [{"asset_id": str(fig_id)}],
        },
        asset_ids=frozenset({fig_id}),
        answer_schema={
            "rubric": "Lò xo đã vượt quá giới hạn đàn hồi nên không áp dụng được định luật Hooke.",
            "max_points": 0.25,
        },
    )
    assert "ESSAY_RUBRIC_PLACEHOLDER" not in codes(hooke_ok, asset_probes={fig_id: AssetProbe(200, 150)})

    # Hình A..D / Đồ thị A..D options without attached image must block publish; with image is allowed
    assert "MISSING_REQUIRED_FIGURE" in codes(
        snap(
            stem_json={"text": "Hình nào sau đây là đồ thị hàm số $y = |\\sin x|$?"},
            options_json=tuple({"key": k, "text": f"Hình {k}"} for k in "ABCD"),
        )
    )
    assert "MISSING_REQUIRED_FIGURE" not in codes(
        snap(
            stem_json={
                "text": "Hình nào sau đây là đồ thị hàm số $y = |\\sin x|$?",
                "media": [{"asset_id": str(fig_id)}],
            },
            options_json=tuple({"key": k, "text": f"Hình {k}"} for k in "ABCD"),
            asset_ids=frozenset({fig_id}),
        ),
        asset_probes={fig_id: AssetProbe(200, 150)},
    )

    # CLUSTER_TRUE_FALSE with inline essay subparts `a) ...` and no T/F cue must be blocked
    essay_cluster = snap(
        item_type="CLUSTER_TRUE_FALSE",
        stem_json={
            "text": (
                "Cho $\\tan \\alpha - \\cot \\alpha = 3$. Tính giá trị các biểu thức sau:\n\n"
                "a) $A = \\tan^2 \\alpha + \\cot^2 \\alpha$"
            )
        },
        options_json=tuple(
            {"key": k, "text": txt}
            for k, txt in zip("abcd", ["6 giờ", "10 giờ", "12 giờ", "8 giờ"], strict=True)
        ),
        option_row_keys=("a", "b", "c", "d"),
        answer_schema={"statements": [{"key": k, "is_true": True} for k in "abcd"]},
    )
    assert "CLUSTER_IS_ESSAY_SUBPARTS" in codes(essay_cluster)

    # Valid LaTeX exponents ($2^{2x}$) and existential quantifier ($\exists$) must NOT trigger BROKEN_ESCAPE
    assert "BROKEN_ESCAPE" not in codes(
        snap(stem_json={"text": "Giải phương trình $2^{2x} = 16$ với $\\exists x \\in \\mathbb{R}$."})
    )
    assert "BROKEN_ESCAPE" in codes(snap(stem_json={"text": "Tìm {2q}*2 biết r = 0."}))

    # Sketch/circuit drawing tasks are caught as DRAWING_TASK
    assert "DRAWING_TASK" in codes(
        snap(
            item_type="ESSAY",
            options_json=(),
            option_row_keys=(),
            stem_json={"text": "Vẽ phác đường đặc trưng I-U của vật dẫn."},
        )
    )
    assert "DRAWING_TASK" in codes(
        snap(
            item_type="ESSAY",
            options_json=(),
            option_row_keys=(),
            stem_json={"text": "Tìm hiểu và vẽ sơ đồ mạch điện trong đèn pin."},
        )
    )





