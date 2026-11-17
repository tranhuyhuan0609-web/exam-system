"""A topic of another textbook maps to the matching Kết nối tri thức chapter (pure, no database)."""


def test_cross_curriculum_auto_mapping_to_kntt():
    """Verify that topics from other textbooks (Cánh Diều, Chân Trời Sáng Tạo)
    automatically map to the corresponding SGK Kết nối tri thức chapter."""
    from app.domain.cross_curriculum_mapper import map_other_book_to_kntt

    kntt_chapters = [
        {"id": 20, "name": "Chương I. Mở đầu"},
        {"id": 21, "name": "Chương II. Động học"},
        {"id": 22, "name": "Chương III. Động lực học"},
        {"id": 61, "name": "Chương IV. Năng lượng, công, công suất"},
        {"id": 62, "name": "Chương V. Chuyển động tròn"},
    ]

    # Test Cánh diều chapter: "Chủ đề 1. Mô tả chuyển động" -> KNTT "Chương II. Động học"
    match1 = map_other_book_to_kntt("Chủ đề 1. Mô tả chuyển động", kntt_chapters)
    assert match1 is not None
    assert match1["id"] == 21

    # Test Chân trời sáng tạo: "Chương 6. Năng lượng" -> KNTT "Chương IV. Năng lượng, công, công suất"
    match2 = map_other_book_to_kntt("Chương 6. Năng lượng", kntt_chapters)
    assert match2 is not None
    assert match2["id"] == 61

    # Test Cánh diều: "Chủ đề 2. Lực và chuyển động" -> KNTT "Chương III. Động lực học"
    match3 = map_other_book_to_kntt("Chủ đề 2. Lực và chuyển động", kntt_chapters)
    assert match3 is not None
    assert match3["id"] == 22
