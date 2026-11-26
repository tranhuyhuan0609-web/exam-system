"""GĐ 2A: three FREE public vocabulary decks of the system tenant (EN_THPT, IELTS_ACADEMIC, TOEIC_LR), to try the
vocabulary flow end to end without signing in.

The words are common English vocabulary (Tiếng Anh 10 topics; sublist 1 of the Academic Word List, a public research
list; everyday office and trade words); the meanings, IPA and example sentences are written for H2Edu, not copied
from a textbook. Idempotent: a deck that already exists (same title, system tenant) is left as it is.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.flashcards.internal.models import Flashcard, FlashcardDeck
from app.modules.flashcards.internal.vocabulary import CardInput, clean_card
from app.platform.models import SYSTEM_PUBLIC_TENANT_ID

# headword, part of speech, CEFR, IPA, meaning, example, translation
Word = tuple[str, str, str, str, str, str, str]

ENGLISH_10_WORDS: tuple[Word, ...] = (
    ("household", "noun", "B1", "/ˈhaʊshəʊld/", "hộ gia đình", "Every household in the village has a small garden.",
     "Mỗi hộ gia đình trong làng đều có một mảnh vườn nhỏ."),
    ("chore", "noun", "B1", "/tʃɔː(r)/", "việc vặt trong nhà", "Washing the dishes is my least favourite chore.",
     "Rửa bát là việc nhà tôi ít thích nhất."),
    ("breadwinner", "noun", "B2", "/ˈbredwɪnə(r)/", "người trụ cột kiếm tiền", "Both of my parents are breadwinners.",
     "Cả bố và mẹ tôi đều là trụ cột kinh tế."),
    ("homemaker", "noun", "B1", "/ˈhəʊmmeɪkə(r)/", "người nội trợ", "She was a homemaker before she started her shop.",
     "Bà ấy là người nội trợ trước khi mở cửa hàng."),
    ("responsibility", "noun", "B1", "/rɪˌspɒnsəˈbɪləti/", "trách nhiệm", "Cooking is my responsibility.",
     "Nấu ăn là trách nhiệm của tôi."),
    ("grateful", "adjective", "B1", "/ˈɡreɪtfl/", "biết ơn", "I am grateful to my grandmother for her advice.",
     "Tôi biết ơn bà vì những lời khuyên của bà."),
    ("strengthen", "verb", "B2", "/ˈstreŋθn/", "củng cố, làm vững mạnh", "Sharing meals strengthens family bonds.",
     "Ăn cơm cùng nhau làm gắn kết tình cảm gia đình."),
    ("environment", "noun", "A2", "/ɪnˈvaɪrənmənt/", "môi trường", "We must protect the environment.",
     "Chúng ta phải bảo vệ môi trường."),
    ("pollution", "noun", "B1", "/pəˈluːʃn/", "sự ô nhiễm", "Air pollution is a serious problem in big cities.",
     "Ô nhiễm không khí là vấn đề nghiêm trọng ở các thành phố lớn."),
    ("recycle", "verb", "A2", "/ˌriːˈsaɪkl/", "tái chế", "Our class recycles paper and plastic bottles.",
     "Lớp chúng tôi tái chế giấy và chai nhựa."),
    ("renewable", "adjective", "B2", "/rɪˈnjuːəbl/", "có thể tái tạo", "Solar power is a renewable source of energy.",
     "Năng lượng mặt trời là nguồn năng lượng tái tạo."),
    ("volunteer", "verb", "B1", "/ˌvɒlənˈtɪə(r)/", "tình nguyện", "We volunteer at the local library every Sunday.",
     "Chúng tôi làm tình nguyện ở thư viện địa phương mỗi Chủ nhật."),
)  # fmt: skip

IELTS_AWL_WORDS: tuple[Word, ...] = (
    ("analyse", "verb", "B2", "/ˈænəlaɪz/", "phân tích", "The report analyses changes in population since 1990.",
     "Báo cáo phân tích những thay đổi về dân số từ năm 1990."),
    ("approach", "noun", "B2", "/əˈprəʊtʃ/", "cách tiếp cận", "A new approach to teaching reading was introduced.",
     "Một cách tiếp cận mới trong dạy đọc đã được áp dụng."),
    ("assess", "verb", "B2", "/əˈses/", "đánh giá", "It is difficult to assess the impact of the policy.",
     "Khó đánh giá tác động của chính sách này."),
    ("benefit", "noun", "B1", "/ˈbenɪfɪt/", "lợi ích", "One benefit of public transport is lower emissions.",
     "Một lợi ích của giao thông công cộng là giảm khí thải."),
    ("concept", "noun", "B2", "/ˈkɒnsept/", "khái niệm", "The concept of a four-day week is gaining support.",
     "Khái niệm tuần làm việc bốn ngày đang được ủng hộ."),
    ("consist", "verb", "B2", "/kənˈsɪst/", "bao gồm (+ of)", "The test consists of four parts.",
     "Bài thi gồm bốn phần."),
    ("data", "noun", "B1", "/ˈdeɪtə/", "dữ liệu", "The data show a steady rise in sales.",
     "Dữ liệu cho thấy doanh số tăng đều."),
    ("establish", "verb", "B2", "/ɪˈstæblɪʃ/", "thành lập; xác lập", "The university was established in 1906.",
     "Trường đại học được thành lập năm 1906."),
    ("evidence", "noun", "B2", "/ˈevɪdəns/", "bằng chứng", "There is little evidence that the diet works.",
     "Có rất ít bằng chứng cho thấy chế độ ăn đó hiệu quả."),
    ("factor", "noun", "B2", "/ˈfæktə(r)/", "yếu tố", "Cost is the main factor in choosing a course.",
     "Chi phí là yếu tố chính khi chọn khóa học."),
    ("significant", "adjective", "B2", "/sɪɡˈnɪfɪkənt/", "đáng kể", "There was a significant fall in unemployment.",
     "Tỷ lệ thất nghiệp đã giảm đáng kể."),
    ("vary", "verb", "B2", "/ˈveəri/", "thay đổi, khác nhau", "Prices vary from one region to another.",
     "Giá cả khác nhau giữa các vùng."),
)  # fmt: skip

TOEIC_BUSINESS_WORDS: tuple[Word, ...] = (
    ("invoice", "noun", "B1", "/ˈɪnvɔɪs/", "hóa đơn", "Please send the invoice to the accounts department.",
     "Vui lòng gửi hóa đơn cho phòng kế toán."),
    ("deadline", "noun", "B1", "/ˈdedlaɪn/", "hạn chót", "The deadline for the report is Friday at noon.",
     "Hạn nộp báo cáo là trưa thứ Sáu."),
    ("schedule", "verb", "B1", "/ˈʃedjuːl/", "lên lịch", "The meeting has been scheduled for 10 a.m.",
     "Cuộc họp đã được lên lịch lúc 10 giờ sáng."),
    ("applicant", "noun", "B2", "/ˈæplɪkənt/", "người nộp đơn, ứng viên", "Each applicant must submit two references.",
     "Mỗi ứng viên phải nộp hai thư giới thiệu."),
    ("reimburse", "verb", "C1", "/ˌriːɪmˈbɜːs/", "hoàn trả (chi phí)",
     "The company will reimburse your travel expenses.",
     "Công ty sẽ hoàn trả chi phí đi lại cho bạn."),
    ("shipment", "noun", "B2", "/ˈʃɪpmənt/", "lô hàng; việc vận chuyển", "The shipment arrived two days late.",
     "Lô hàng đến muộn hai ngày."),
    ("inventory", "noun", "B2", "/ˈɪnvəntri/", "hàng tồn kho", "We check the inventory at the end of every month.",
     "Chúng tôi kiểm kê hàng tồn kho vào cuối mỗi tháng."),
    ("warranty", "noun", "B2", "/ˈwɒrənti/", "giấy bảo hành", "The printer comes with a one-year warranty.",
     "Máy in được bảo hành một năm."),
    ("postpone", "verb", "B2", "/pəˈspəʊn/", "hoãn lại", "The launch was postponed until next quarter.",
     "Buổi ra mắt bị hoãn đến quý sau."),
    ("refund", "noun", "B1", "/ˈriːfʌnd/", "tiền hoàn lại", "Customers can ask for a full refund within 30 days.",
     "Khách hàng có thể yêu cầu hoàn tiền toàn bộ trong vòng 30 ngày."),
    ("itinerary", "noun", "B2", "/aɪˈtɪnərəri/", "lịch trình chuyến đi", "Your itinerary includes a stop in Singapore.",
     "Lịch trình của bạn có một điểm dừng ở Singapore."),
    ("headquarters", "noun", "B1", "/ˌhedˈkwɔːtəz/", "trụ sở chính", "The firm's headquarters are in Ho Chi Minh City.",
     "Trụ sở chính của công ty đặt tại Thành phố Hồ Chí Minh."),
)  # fmt: skip


@dataclass(frozen=True)
class SeedDeck:
    title: str
    description: str
    pack_code: str
    words: tuple[Word, ...]


PUBLIC_VOCAB_DECKS: tuple[SeedDeck, ...] = (
    SeedDeck(
        "Từ vựng Tiếng Anh 10: Gia đình & Môi trường",
        "12 từ thông dụng chủ đề gia đình và môi trường cho học sinh lớp 10, có phiên âm, nghĩa và câu ví dụ.",
        "EN_THPT",
        ENGLISH_10_WORDS,
    ),
    SeedDeck(
        "IELTS Foundation: Academic Word List (sublist 1)",
        "12 từ học thuật hay gặp trong IELTS Reading và Writing Task 1, có ví dụ theo văn phong học thuật.",
        "IELTS_ACADEMIC",
        IELTS_AWL_WORDS,
    ),
    SeedDeck(
        "TOEIC Core: Từ vựng công sở & thương mại",
        "12 từ hay gặp trong TOEIC Listening & Reading (email, hóa đơn, lịch họp, vận chuyển), có phiên âm và ví dụ.",
        "TOEIC_LR",
        TOEIC_BUSINESS_WORDS,
    ),
)


def card_of(word: Word) -> CardInput:
    headword, pos, cefr, ipa, meaning, example, translation = word
    return CardInput(
        front_md=f"**{headword}** ({pos}) {ipa}",
        back_md=f"{meaning}\n\n_{example}_\n\n{translation}",
        headword=headword,
        part_of_speech=pos,
        cefr_level=cefr,
        lexical={"phonetic_ipa": ipa, "meaning_vi": meaning, "example_sentence": example,
                 "example_translation": translation},
    )  # fmt: skip


async def seed_public_vocab_decks(session: AsyncSession) -> dict[str, int]:
    """Run in the system tenant's transaction. {deck title: cards created} (0 for a deck that already existed)."""
    created: dict[str, int] = {}
    for seed in PUBLIC_VOCAB_DECKS:
        exists = await session.scalar(
            select(FlashcardDeck.id).where(
                FlashcardDeck.tenant_id == SYSTEM_PUBLIC_TENANT_ID,
                FlashcardDeck.visibility_scope == "SYSTEM_PUBLIC",
                FlashcardDeck.title == seed.title,
            )
        )
        if exists is not None:
            created[seed.title] = 0
            continue
        deck = FlashcardDeck(
            tenant_id=SYSTEM_PUBLIC_TENANT_ID, membership_id=None, title=seed.title, description=seed.description,
            visibility_scope="SYSTEM_PUBLIC", access_tier="FREE", pack_code=seed.pack_code,
        )  # fmt: skip
        session.add(deck)
        await session.flush()
        for word in seed.words:
            session.add(Flashcard(tenant_id=SYSTEM_PUBLIC_TENANT_ID, deck_id=deck.id, **clean_card(card_of(word))))
        await session.flush()
        created[seed.title] = len(seed.words)
    return created
