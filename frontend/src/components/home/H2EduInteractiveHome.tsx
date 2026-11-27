"use client";

import {
  Atom,
  Award,
  BookOpen,
  Bot,
  Calculator,
  CheckCircle2,
  Clock,
  Compass,
  FileText,
  Flame,
  FlaskConical,
  Globe2,
  GraduationCap,
  Headphones,
  Languages,
  Layers,
  Leaf,
  MapPin,
  PenTool,
  RotateCw,
  Search,
  Sparkles,
  Trophy,
  Users,
  Volume2,
} from "lucide-react";
import Link from "next/link";
import React, { useState } from "react";

type LangCode = "EN" | "ZH" | "JA" | "KO";

interface LanguagePreset {
  readonly code: LangCode;
  readonly name: string;
  readonly badge: string;
  readonly speechLang: string;
  readonly word: string;
  readonly ipa: string;
  readonly pos: string;
  readonly meaning: string;
  readonly example: string;
  readonly exampleVi: string;
  readonly trackTitle: string;
  readonly trackDesc: string;
}

const LANGUAGES: readonly LanguagePreset[] = [
  {
    code: "EN",
    name: "Tiếng Anh",
    badge: "IELTS · TOEIC · THPT",
    speechLang: "en-US",
    word: "Resilience",
    ipa: "/rɪˈzɪl.i.əns/",
    pos: "noun (C1)",
    meaning: "Sự kiên cường, khả năng phục hồi nhanh trước thử thách",
    example: "Consistent daily practice builds academic resilience.",
    exampleVi: "Luyện tập đều đặn mỗi ngày giúp rèn sự bền bỉ trong học tập.",
    trackTitle: "Lộ trình IELTS 7.0+ & TOEIC 800+",
    trackDesc: "4 kỹ năng Nghe–Nói–Đọc–Viết chấm AI Writing Rubric & từ vựng FSRS v5.",
  },
  {
    code: "ZH",
    name: "Tiếng Trung",
    badge: "HSK 1 – HSK 6",
    speechLang: "zh-CN",
    word: "坚持 (Jiānchí)",
    ipa: "jiān chí",
    pos: "động từ (HSK 4)",
    meaning: "Kiên trì, bền bỉ theo đuổi mục tiêu đến cùng",
    example: "只要坚持学习，就一定会成功。",
    exampleVi: "Chỉ cần kiên trì học tập thì nhất định sẽ thành công.",
    trackTitle: "Chinh phục HSK 4–6 & Giao tiếp Thương mại",
    trackDesc: "Luyện viết nét chữ Hán, phân biệt thanh điệu & bộ từ vựng theo chủ đề HSK mới.",
  },
  {
    code: "JA",
    name: "Tiếng Nhật",
    badge: "JLPT N5 – N2",
    speechLang: "ja-JP",
    word: "努力 (Doryoku)",
    ipa: "どりょく",
    pos: "danh từ (N4)",
    meaning: "Nỗ lực, cố gắng hết mình",
    example: "毎日の小さな努力が大きな結果につながる。",
    exampleVi: "Nỗ lực nhỏ mỗi ngày sẽ dẫn tới kết quả lớn.",
    trackTitle: "Lộ trình JLPT N5–N2 & Kaiwa thực chiến",
    trackDesc: "Kanji thông minh theo bộ thủ, ngữ pháp trực quan & luyện nghe đề JLPT thật.",
  },
  {
    code: "KO",
    name: "Tiếng Hàn",
    badge: "TOPIK I & II",
    speechLang: "ko-KR",
    word: "도전 (Dojeon)",
    ipa: "[to̞dʑʌ̹n]",
    pos: "danh từ (TOPIK 3)",
    meaning: "Thử thách, sự dấn thân chinh phục mục tiêu mới",
    example: "새로운 목표에 도전하는 것은 즐겁다.",
    exampleVi: "Chinh phục những mục tiêu mới thật sự thú vị.",
    trackTitle: "Lộ trình TOPIK II Cấp 4–6",
    trackDesc: "Từ vựng theo chủ đề văn phòng & học thuật Hàn Quốc kèm mẫu câu giao tiếp chuẩn.",
  },
];

interface SubjectCard {
  readonly name: string;
  readonly slugHint: string;
  readonly tag: string;
  readonly icon: React.ComponentType<{ className?: string }>;
  readonly accent: string;
}

function subjectsForGrade(grade: number): readonly SubjectCard[] {
  const common: SubjectCard[] = [
    {
      name: `Toán lớp ${grade}`,
      slugHint: `toan-${grade}`,
      tag: grade >= 10 ? "KNTT · CTST · Cánh Diều" : "Giải SGK & Bài tập",
      icon: Calculator,
      accent: "bg-blue-50 text-blue-600 dark:bg-blue-950/60 dark:text-blue-400",
    },
    {
      name: `Ngữ văn lớp ${grade}`,
      slugHint: `ngu-van-${grade}`,
      tag: "Soạn văn & Văn mẫu hay",
      icon: PenTool,
      accent: "bg-rose-50 text-rose-600 dark:bg-rose-950/50 dark:text-rose-400",
    },
    {
      name: `Tiếng Anh lớp ${grade}`,
      slugHint: `tieng-anh-${grade}`,
      tag: "Từ vựng FSRS + Nghe nói",
      icon: Globe2,
      accent: "bg-emerald-50 text-emerald-600 dark:bg-emerald-950/50 dark:text-emerald-400",
    },
  ];
  if (grade >= 10) {
    common.push(
      {
        name: `Vật lí lớp ${grade}`,
        slugHint: `vat-li-${grade}`,
        tag: "Chuyên đề & Thí nghiệm",
        icon: Atom,
        accent: "bg-indigo-50 text-indigo-600 dark:bg-indigo-950/50 dark:text-indigo-400",
      },
      {
        name: `Hóa học lớp ${grade}`,
        slugHint: `hoa-hoc-${grade}`,
        tag: "Phương trình & Chuỗi phản ứng",
        icon: FlaskConical,
        accent: "bg-amber-50 text-amber-600 dark:bg-amber-950/50 dark:text-amber-400",
      },
      {
        name: `Sinh học lớp ${grade}`,
        slugHint: `sinh-hoc-${grade}`,
        tag: "Di truyền & Sinh thái học",
        icon: Leaf,
        accent: "bg-teal-50 text-teal-600 dark:bg-teal-950/50 dark:text-teal-400",
      },
      {
        name: `Lịch sử & Địa lí ${grade}`,
        slugHint: `lich-su-${grade}`,
        tag: "Tư liệu & Atlat chuẩn",
        icon: MapPin,
        accent: "bg-orange-50 text-orange-600 dark:bg-orange-950/50 dark:text-orange-400",
      },
      {
        name: `Ngân hàng Câu hỏi lớp ${grade}`,
        slugHint: "cau-hoi",
        tag: "Trắc nghiệm + Đúng/Sai 2025",
        icon: Layers,
        accent: "bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-200",
      },
    );
  } else if (grade >= 6) {
    common.push(
      {
        name: `Khoa học tự nhiên ${grade}`,
        slugHint: `khtn-${grade}`,
        tag: "Lý · Hóa · Sinh tích hợp",
        icon: FlaskConical,
        accent: "bg-indigo-50 text-indigo-600 dark:bg-indigo-950/50 dark:text-indigo-400",
      },
      {
        name: `Lịch sử & Địa lí ${grade}`,
        slugHint: `lich-su-${grade}`,
        tag: "Lược đồ & Sơ đồ tư duy",
        icon: MapPin,
        accent: "bg-amber-50 text-amber-600 dark:bg-amber-950/50 dark:text-amber-400",
      },
      {
        name: `Tin học lớp ${grade}`,
        slugHint: `tin-hoc-${grade}`,
        tag: "Thuật toán & Lập trình khối",
        icon: Compass,
        accent: "bg-teal-50 text-teal-600 dark:bg-teal-950/50 dark:text-teal-400",
      },
    );
  } else {
    common.push({
      name: `Tự nhiên & Xã hội ${grade}`,
      slugHint: `tu-nhien-${grade}`,
      tag: "Trực quan sinh động",
      icon: Leaf,
      accent: "bg-amber-50 text-amber-600 dark:bg-amber-950/50 dark:text-amber-400",
    });
  }
  return common;
}

const FEATURED_EXAMS = [
  {
    category: "THPT Quốc gia 2025+",
    title: "Đề Thi Thử Toán 12 — Chuẩn Ma Trận 3 Phần Bộ GD&ĐT",
    difficulty: "Vận dụng · 3 Phần",
    diffBadge: "bg-blue-50 text-blue-700 dark:bg-blue-950/60 dark:text-blue-300",
    duration: "90 phút",
    attempts: "14.280 lượt thi",
    href: "/de-thi",
  },
  {
    category: "Chứng chỉ Quốc tế",
    title: "IELTS Mock Test Academic — Reading & Listening Full Pack",
    difficulty: "Band 6.5 – 8.0",
    diffBadge: "bg-emerald-50 text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-300",
    duration: "100 phút",
    attempts: "8.940 lượt thi",
    href: "/ngoai-ngu",
  },
  {
    category: "Đánh giá Năng lực",
    title: "Đề Chuẩn ĐGNL ĐHQGHN (HSA) & ĐHQG-HCM (V-ACT)",
    difficulty: "Tổng hợp · 150 câu",
    diffBadge: "bg-amber-50 text-amber-800 dark:bg-amber-950/60 dark:text-amber-300",
    duration: "195 phút",
    attempts: "6.410 lượt thi",
    href: "/dgnl",
  },
  {
    category: "Kiểm tra Học kỳ",
    title: "Tổng hợp Đề Giữa kỳ & Cuối kỳ 3 Bộ sách (KNTT · CTST · CD)",
    difficulty: "Cơ bản – Nâng cao",
    diffBadge: "bg-indigo-50 text-indigo-700 dark:bg-indigo-950/60 dark:text-indigo-300",
    duration: "45 phút",
    attempts: "21.550 lượt thi",
    href: "/cau-hoi",
  },
] as const;

const LEADERBOARD = [
  { rank: 1, name: "Nguyễn Minh Khôi (12A1)", streak: "42 ngày", xp: "12.480 XP", track: "Toán + IELTS 7.5" },
  { rank: 2, name: "Trần Thảo Vy (ĐH Bách Khoa)", streak: "35 ngày", xp: "10.920 XP", track: "Giải tích + TOEIC" },
  { rank: 3, name: "Lê Hoàng Phúc (11CT)", streak: "29 ngày", xp: "9.640 XP", track: "Vật lí + HSK 4" },
] as const;

const TRENDING_TAGS = [
  { label: "#Giải_SGK_Mới", href: "/hoc-lieu" },
  { label: "#IELTS_7.0", href: "/ngoai-ngu" },
  { label: "#HSK_4", href: "/flashcards" },
  { label: "#Đề_thi_THPT_2026", href: "/de-thi" },
  { label: "#ĐGNL_HSA", href: "/dgnl" },
] as const;

export function H2EduInteractiveHome() {
  const [activeLang, setActiveLang] = useState<LangCode>("EN");
  const [cardFlipped, setCardFlipped] = useState(false);
  const [activeGrade, setActiveGrade] = useState<number>(12);

  const lang = LANGUAGES.find((l) => l.code === activeLang) ?? LANGUAGES[0]!;
  const gradeSubjects = subjectsForGrade(activeGrade);

  const speakWord = (text: string, locale: string) => {
    if (typeof window === "undefined" || !("speechSynthesis" in window)) return;
    window.speechSynthesis.cancel();
    const utter = new SpeechSynthesisUtterance(text);
    utter.lang = locale;
    utter.rate = 0.9;
    window.speechSynthesis.speak(utter);
  };

  return (
    <div className="space-y-8">
      {/* HERO SECTION */}
      <section className="bento-card relative overflow-hidden rounded-3xl p-6 sm:p-10">
        <div className="pointer-events-none absolute -right-24 -top-24 h-72 w-72 rounded-full bg-blue-100/70 blur-3xl dark:bg-blue-900/30" />
        <div className="pointer-events-none absolute -bottom-24 left-1/3 h-64 w-64 rounded-full bg-emerald-100/60 blur-3xl dark:bg-emerald-900/25" />

        <div className="relative mx-auto max-w-4xl text-center">
          <div className="inline-flex flex-wrap items-center justify-center gap-2 rounded-full border border-blue-200/80 bg-blue-50/90 px-3.5 py-1 text-xs font-bold text-blue-700 dark:border-blue-800 dark:bg-blue-950/60 dark:text-blue-300">
            <Sparkles className="h-3.5 w-3.5 text-amber-500" />
            <span>H2Edu • Siêu nền tảng Học tập Phổ thông 1–12 &amp; Ngoại ngữ AI</span>
          </div>

          <h1 className="mt-4 text-3xl font-extrabold tracking-tight text-slate-900 sm:text-5xl sm:leading-[1.15] dark:text-white">
            Học sâu hiểu bản chất.{" "}
            <span className="bg-gradient-to-r from-blue-600 to-emerald-500 bg-clip-text text-transparent">
              Bứt phá mọi kỳ thi.
            </span>
          </h1>

          <p className="mx-auto mt-3.5 max-w-2xl text-sm leading-relaxed text-slate-600 sm:text-base dark:text-slate-300">
            Tra cứu lời giải SGK chuẩn 3 bộ sách, luyện ngân hàng câu hỏi KaTeX sắc nét, phòng thi THPT/ĐGNL chống mất bài và học Ngoại ngữ tương tác với FSRS v5 — hoàn toàn sạch sẽ, không quảng cáo rối mắt.
          </p>

          {/* Hero Large Search Bar */}
          <form
            action="/tim-kiem"
            method="get"
            role="search"
            className="mx-auto mt-6 flex max-w-2xl flex-col gap-2.5 rounded-2xl border border-slate-200 bg-white p-2 shadow-md sm:flex-row sm:items-center dark:border-slate-700 dark:bg-slate-800"
          >
            <div className="relative flex flex-1 items-center">
              <Search className="pointer-events-none absolute left-3.5 h-5 w-5 text-slate-400" />
              <label htmlFor="hero-universal-search" className="sr-only">
                Tìm bài giải SGK, từ vựng hoặc đề thi
              </label>
              <input
                id="hero-universal-search"
                type="search"
                name="q"
                maxLength={200}
                placeholder="Tìm bài giải SGK, công thức Toán, từ vựng IELTS / HSK hoặc đề thi..."
                className="w-full bg-transparent py-2.5 pl-11 pr-3 text-sm text-slate-900 outline-none placeholder:text-slate-400 dark:text-white"
              />
            </div>
            <button
              type="submit"
              className="inline-flex shrink-0 items-center justify-center gap-2 rounded-xl bg-blue-600 px-5 py-2.5 text-sm font-bold text-white shadow-xs transition hover:bg-blue-700"
            >
              <Search className="h-4 w-4" />
              <span>Tìm kiếm ngay</span>
            </button>
          </form>

          {/* Trending Hashtags */}
          <div className="mt-4 flex flex-wrap items-center justify-center gap-2 text-xs">
            <span className="font-semibold text-slate-500 dark:text-slate-400">Xu hướng:</span>
            {TRENDING_TAGS.map((tag) => (
              <Link
                key={tag.label}
                href={tag.href}
                className="rounded-full border border-slate-200 bg-slate-50 px-3 py-1 font-bold text-slate-700 transition hover:border-blue-300 hover:bg-blue-50 hover:text-blue-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:border-blue-500"
              >
                {tag.label}
              </Link>
            ))}
          </div>

          {/* Primary CTAs */}
          <div className="mt-6 flex flex-wrap items-center justify-center gap-3">
            <Link
              href="/hoc-lieu"
              className="inline-flex items-center gap-2 rounded-xl bg-blue-600 px-4 py-2.5 text-sm font-bold text-white shadow-xs transition hover:bg-blue-700"
            >
              <BookOpen className="h-4 w-4" />
              <span>Kho học liệu miễn phí</span>
            </Link>
            <Link
              href="/cau-hoi"
              className="inline-flex items-center gap-2 rounded-xl border border-indigo-200 bg-indigo-50 px-4 py-2.5 text-sm font-bold text-indigo-800 transition hover:bg-indigo-100 dark:border-indigo-800 dark:bg-indigo-950/60 dark:text-indigo-200"
            >
              <Layers className="h-4 w-4" />
              <span>Ngân hàng câu hỏi</span>
            </Link>
            <Link
              href="/ngoai-ngu"
              className="inline-flex items-center gap-2 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-sm font-bold text-emerald-800 transition hover:bg-emerald-100 dark:border-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200"
            >
              <Languages className="h-4 w-4" />
              <span>Học Ngoại ngữ AI</span>
            </Link>
            <Link
              href="/phong-thi/demo-attempt?demo=1"
              className="inline-flex items-center gap-2 rounded-xl border border-slate-300 bg-white px-4 py-2.5 text-sm font-bold text-slate-800 transition hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100 dark:hover:bg-slate-700"
            >
              <Clock className="h-4 w-4 text-amber-500" />
              <span>Thi thử phòng thi</span>
            </Link>
          </div>
        </div>
      </section>

      {/* LANGUAGE HUB — EMERALD #10B981 */}
      <section aria-label="Khu vực Học Ngoại Ngữ Tương Tác" className="bento-card rounded-3xl p-6 sm:p-8">
        <div className="flex flex-col justify-between gap-4 md:flex-row md:items-center">
          <div>
            <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-50 px-3 py-1 text-xs font-extrabold text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-300">
              <Globe2 className="h-3.5 w-3.5" />
              <span>Language Hub · Học Ngoại Ngữ Tương Tác</span>
            </span>
            <h2 className="mt-2 text-xl font-extrabold text-slate-900 sm:text-2xl dark:text-white">
              4 Ngôn ngữ Trọng điểm · Từ vựng FSRS v5 &amp; Luyện Nghe–Nói AI
            </h2>
          </div>

          {/* 4 Language Tabs */}
          <div className="flex flex-wrap gap-2" role="tablist" aria-label="Chọn ngôn ngữ học">
            {LANGUAGES.map((item) => {
              const selected = item.code === activeLang;
              return (
                <button
                  key={item.code}
                  type="button"
                  role="tab"
                  aria-selected={selected}
                  data-testid={`home-lang-tab-${item.code}`}
                  onClick={() => {
                    setActiveLang(item.code);
                    setCardFlipped(false);
                  }}
                  className={`rounded-xl px-3.5 py-2 text-xs font-bold transition ${
                    selected
                      ? "bg-emerald-600 text-white shadow-xs"
                      : "border border-slate-200 bg-slate-50 text-slate-700 hover:border-emerald-300 hover:bg-emerald-50/60 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
                  }`}
                >
                  {item.name}
                </button>
              );
            })}
          </div>
        </div>

        <div className="mt-6 grid gap-5 lg:grid-cols-12">
          {/* Quick Tool Cards (7 cols) */}
          <div className="grid gap-4 sm:grid-cols-2 lg:col-span-7">
            <Link
              href="/flashcards"
              className="group rounded-2xl border border-slate-200 bg-slate-50/70 p-4 transition hover:border-emerald-400 hover:bg-white hover:shadow-sm dark:border-slate-700 dark:bg-slate-800/70 dark:hover:bg-slate-800"
            >
              <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-emerald-100 text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300">
                <Layers className="h-5 w-5" />
              </div>
              <h3 className="mt-3 text-sm font-extrabold text-slate-900 group-hover:text-emerald-600 dark:text-white">
                Flashcard Từ vựng FSRS v5
              </h3>
              <p className="mt-1 text-xs leading-relaxed text-slate-600 dark:text-slate-300">
                Ghi nhớ sâu gấp 3 lần bằng thuật toán lặp lại ngắt quãng với 3 bộ thẻ THPT, IELTS &amp; TOEIC.
              </p>
            </Link>

            <Link
              href="/ngoai-ngu"
              className="group rounded-2xl border border-slate-200 bg-slate-50/70 p-4 transition hover:border-emerald-400 hover:bg-white hover:shadow-sm dark:border-slate-700 dark:bg-slate-800/70 dark:hover:bg-slate-800"
            >
              <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-blue-100 text-blue-700 dark:bg-blue-950 dark:text-blue-300">
                <Headphones className="h-5 w-5" />
              </div>
              <h3 className="mt-3 text-sm font-extrabold text-slate-900 group-hover:text-blue-600 dark:text-white">
                Luyện Nghe &amp; Phát âm AI
              </h3>
              <p className="mt-1 text-xs leading-relaxed text-slate-600 dark:text-slate-300">
                Luyện Audio hội thoại MP3, chuẩn hóa phát âm IPA và chấm điểm bài viết Writing theo Rubric.
              </p>
            </Link>

            <Link
              href="/ngoai-ngu"
              className="group rounded-2xl border border-emerald-200 bg-emerald-50/50 p-4 transition hover:border-emerald-400 hover:bg-emerald-50 sm:col-span-2 dark:border-emerald-800/70 dark:bg-emerald-950/30"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="rounded-full bg-emerald-600 px-2.5 py-0.5 text-[11px] font-bold text-white">
                  {lang.badge}
                </span>
                <span className="text-xs font-bold text-emerald-700 dark:text-emerald-300">Khám phá lộ trình →</span>
              </div>
              <h3 className="mt-2.5 text-sm font-extrabold text-slate-900 dark:text-white">{lang.trackTitle}</h3>
              <p className="mt-1 text-xs text-slate-600 dark:text-slate-300">{lang.trackDesc}</p>
            </Link>
          </div>

          {/* Interactive Word of the Day + 3D Flip Flashcard Widget (5 cols) */}
          <div className="flex flex-col justify-between rounded-2xl border border-emerald-200 bg-gradient-to-br from-emerald-50/80 to-white p-5 lg:col-span-5 dark:border-emerald-800/70 dark:from-emerald-950/40 dark:to-slate-900">
            <div>
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 text-xs font-extrabold uppercase tracking-wider text-emerald-700 dark:text-emerald-300">
                  <Sparkles className="h-3.5 w-3.5 text-amber-500" />
                  <span>Từ vựng mỗi ngày • {lang.name}</span>
                </span>
                <button
                  type="button"
                  onClick={() => speakWord(lang.word.replace(/\s*\(.*?\)/g, ""), lang.speechLang)}
                  className="inline-flex items-center gap-1 rounded-lg border border-emerald-300 bg-white px-2.5 py-1 text-xs font-bold text-emerald-800 transition hover:bg-emerald-50 dark:border-emerald-700 dark:bg-slate-800 dark:text-emerald-200"
                >
                  <Volume2 className="h-3.5 w-3.5" />
                  <span>Nghe mẫu</span>
                </button>
              </div>

              {/* 3D Interactive Flashcard */}
              <div className="perspective-1000 mt-4">
                <button
                  type="button"
                  data-testid="home-wotd-flip-card"
                  onClick={() => setCardFlipped((v) => !v)}
                  className={`preserve-3d relative min-h-[168px] w-full cursor-pointer text-left transition-transform duration-500 ${
                    cardFlipped ? "rotate-y-180" : ""
                  }`}
                >
                  {/* Front */}
                  <div className="backface-hidden absolute inset-0 flex flex-col justify-between rounded-2xl border border-emerald-200 bg-white p-5 shadow-xs dark:border-slate-700 dark:bg-slate-800">
                    <div>
                      <span className="rounded-full bg-emerald-50 px-2.5 py-0.5 text-[11px] font-bold text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300">
                        {lang.pos}
                      </span>
                      <div className="mt-2.5 text-2xl font-extrabold text-slate-900 dark:text-white">{lang.word}</div>
                      <div className="mt-0.5 font-mono text-xs text-slate-500 dark:text-slate-400">{lang.ipa}</div>
                    </div>
                    <div className="flex items-center gap-1.5 text-xs font-bold text-emerald-700 dark:text-emerald-300">
                      <RotateCw className="h-3.5 w-3.5" />
                      <span>Bấm vào thẻ để lật xem nghĩa &amp; ví dụ</span>
                    </div>
                  </div>

                  {/* Back */}
                  <div className="backface-hidden rotate-y-180 absolute inset-0 flex flex-col justify-between rounded-2xl border border-blue-200 bg-blue-50/90 p-5 shadow-xs dark:border-blue-800 dark:bg-slate-800">
                    <div>
                      <div className="text-xs font-extrabold uppercase tracking-wider text-blue-700 dark:text-blue-300">
                        Nghĩa tiếng Việt
                      </div>
                      <div className="mt-1 text-sm font-bold text-slate-900 dark:text-white">{lang.meaning}</div>
                      <p className="mt-2 text-xs italic text-slate-700 dark:text-slate-300">“{lang.example}”</p>
                      <p className="mt-0.5 text-[11px] text-slate-500 dark:text-slate-400">{lang.exampleVi}</p>
                    </div>
                    <div className="text-[11px] font-bold text-blue-700 dark:text-blue-300">Bấm lại để quay mặt trước</div>
                  </div>
                </button>
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* K12 GRADE 1–12 SELECTOR */}
      <section aria-label="Chương trình Phổ thông Lớp 1 - Lớp 12" className="bento-card rounded-3xl p-6 sm:p-8">
        <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-end">
          <div>
            <span className="inline-flex items-center gap-1.5 rounded-full bg-blue-50 px-3 py-1 text-xs font-extrabold text-blue-700 dark:bg-blue-950/60 dark:text-blue-300">
              <GraduationCap className="h-3.5 w-3.5" />
              <span>Chương trình Phổ thông 1–12 • 3 Bộ sách Mới</span>
            </span>
            <h2 className="mt-2 text-xl font-extrabold text-slate-900 sm:text-2xl dark:text-white">
              Chọn nhanh Khối lớp &amp; Môn học
            </h2>
          </div>
          <Link href="/hoc-lieu" className="text-xs font-bold text-blue-600 hover:underline dark:text-blue-400">
            Mở toàn bộ Kho Học liệu SGK →
          </Link>
        </div>

        {/* Grade 1..12 Tabs */}
        <div
          className="mt-5 flex flex-wrap gap-1.5 rounded-2xl border border-slate-200 bg-slate-50 p-1.5 dark:border-slate-700 dark:bg-slate-800/80"
          role="tablist"
          aria-label="Chọn khối lớp từ 1 đến 12"
        >
          {Array.from({ length: 12 }, (_, idx) => 12 - idx).map((grade) => {
            const active = grade === activeGrade;
            return (
              <button
                key={grade}
                type="button"
                role="tab"
                aria-selected={active}
                data-testid={`home-grade-tab-${grade}`}
                onClick={() => setActiveGrade(grade)}
                className={`rounded-xl px-3 py-1.5 text-xs font-bold transition ${
                  active
                    ? "bg-blue-600 text-white shadow-xs"
                    : "text-slate-600 hover:bg-white hover:text-slate-900 dark:text-slate-300 dark:hover:bg-slate-700 dark:hover:text-white"
                }`}
              >
                Lớp {grade}
              </button>
            );
          })}
        </div>

        {/* Subject Vector Cards */}
        <div className="mt-5 grid gap-3.5 sm:grid-cols-2 lg:grid-cols-4">
          {gradeSubjects.map((subj) => {
            const Icon = subj.icon;
            const href = subj.slugHint === "cau-hoi" ? "/cau-hoi" : `/tim-kiem?q=${encodeURIComponent(subj.name)}`;
            return (
              <Link
                key={subj.name}
                href={href}
                className="group flex items-start gap-3 rounded-2xl border border-slate-200 bg-white p-4 transition hover:border-blue-400 hover:shadow-sm dark:border-slate-700 dark:bg-slate-800/80 dark:hover:border-blue-500"
              >
                <div className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-xl ${subj.accent}`}>
                  <Icon className="h-5 w-5" />
                </div>
                <div className="min-w-0">
                  <div className="text-sm font-extrabold text-slate-900 group-hover:text-blue-600 dark:text-white">
                    {subj.name}
                  </div>
                  <div className="mt-0.5 text-[11px] font-medium text-slate-500 dark:text-slate-400">{subj.tag}</div>
                </div>
              </Link>
            );
          })}
        </div>
      </section>

      {/* EXAM & MOCK TEST ARENA */}
      <section aria-label="Phòng Luyện Thi và Đề Kiểm Tra" className="bento-card rounded-3xl p-6 sm:p-8">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <span className="inline-flex items-center gap-1.5 rounded-full bg-indigo-50 px-3 py-1 text-xs font-extrabold text-indigo-700 dark:bg-indigo-950/60 dark:text-indigo-300">
              <FileText className="h-3.5 w-3.5" />
              <span>Phòng Luyện Thi &amp; Đề Kiểm Tra Chuẩn Hóa</span>
            </span>
            <h2 className="mt-2 text-xl font-extrabold text-slate-900 sm:text-2xl dark:text-white">
              Đề Thi Thử Phổ thông · ĐGNL · IELTS &amp; TOEIC
            </h2>
          </div>
          <Link href="/de-thi" className="text-xs font-bold text-blue-600 hover:underline dark:text-blue-400">
            Xem thư viện đề thi thật →
          </Link>
        </div>

        <div className="mt-5 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {FEATURED_EXAMS.map((exam) => (
            <Link
              key={exam.title}
              href={exam.href}
              className="group flex flex-col justify-between rounded-2xl border border-slate-200 bg-slate-50/60 p-4 transition hover:border-blue-400 hover:bg-white hover:shadow-sm dark:border-slate-700 dark:bg-slate-800/70 dark:hover:bg-slate-800"
            >
              <div>
                <div className="flex flex-wrap items-center justify-between gap-1.5 text-[11px] font-bold">
                  <span className="text-slate-500 dark:text-slate-400">{exam.category}</span>
                  <span className={`rounded-full px-2 py-0.5 ${exam.diffBadge}`}>{exam.difficulty}</span>
                </div>
                <h3 className="mt-2.5 text-sm font-extrabold leading-snug text-slate-900 group-hover:text-blue-600 dark:text-white">
                  {exam.title}
                </h3>
              </div>
              <div className="mt-4 flex items-center justify-between border-t border-slate-200/70 pt-3 text-[11px] font-semibold text-slate-500 dark:border-slate-700 dark:text-slate-400">
                <span className="inline-flex items-center gap-1">
                  <Clock className="h-3.5 w-3.5 text-blue-600" />
                  {exam.duration}
                </span>
                <span className="inline-flex items-center gap-1">
                  <Users className="h-3.5 w-3.5 text-emerald-600" />
                  {exam.attempts}
                </span>
              </div>
            </Link>
          ))}
        </div>
      </section>

      {/* TECH HIGHLIGHTS: AI TUTOR + GAMIFICATION STREAK (#F59E0B) */}
      <section aria-label="Công nghệ AI và Gamification" className="grid gap-5 lg:grid-cols-12">
        <div className="bento-card flex flex-col justify-between rounded-3xl p-6 sm:p-7 lg:col-span-6">
          <div>
            <span className="inline-flex items-center gap-1.5 rounded-full bg-blue-50 px-3 py-1 text-xs font-extrabold text-blue-700 dark:bg-blue-950/60 dark:text-blue-300">
              <Bot className="h-3.5 w-3.5" />
              <span>Trợ lý AI H2Edu 24/7</span>
            </span>
            <h2 className="mt-3 text-xl font-extrabold text-slate-900 dark:text-white">
              Chấm chữa IELTS Writing &amp; Giải bài tập từng bước Socratic
            </h2>
            <p className="mt-2 text-xs leading-relaxed text-slate-600 dark:text-slate-300">
              AI đối chiếu nguồn học liệu đã kiểm chứng và kiểm tra đáp số qua SymPy, tự động khóa hoàn toàn trong giờ làm bài thi thật để giữ trọn vẹn công bằng học thuật.
            </p>
            <ul className="mt-4 space-y-2 text-xs font-medium text-slate-700 dark:text-slate-200">
              <li className="flex items-center gap-2">
                <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-500" />
                <span>Chấm 4 tiêu chí Writing (Task Response, Coherence, Lexical, Grammar)</span>
              </li>
              <li className="flex items-center gap-2">
                <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-500" />
                <span>Gợi ý hướng tư duy từng bước thay vì chỉ chép đáp án thụ động</span>
              </li>
            </ul>
          </div>
          <div className="mt-5 flex flex-wrap gap-2.5">
            <Link
              href="/tong-quan"
              className="rounded-xl bg-blue-600 px-4 py-2 text-xs font-bold text-white transition hover:bg-blue-700"
            >
              Mở Bảng điều khiển Học tập
            </Link>
            <Link
              href="/lo-trinh"
              className="rounded-xl border border-slate-300 bg-white px-4 py-2 text-xs font-bold text-slate-800 transition hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
            >
              Xem Bản đồ Cây Kỹ năng DAG
            </Link>
          </div>
        </div>

        <div className="bento-card rounded-3xl p-6 sm:p-7 lg:col-span-6">
          <div className="flex items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1.5 rounded-full bg-amber-50 px-3 py-1 text-xs font-extrabold text-amber-700 dark:bg-amber-950/60 dark:text-amber-300">
              <Flame className="h-3.5 w-3.5 text-amber-500" />
              <span>Bảng Xếp hạng &amp; Chuỗi Streak Bền bỉ</span>
            </span>
            <Link href="/flashcards" className="text-xs font-bold text-amber-600 hover:underline dark:text-amber-400">
              Tích điểm ngay →
            </Link>
          </div>

          <div className="mt-4 space-y-2.5">
            {LEADERBOARD.map((row) => (
              <div
                key={row.rank}
                className="flex items-center justify-between gap-3 rounded-2xl border border-slate-200/90 bg-slate-50/70 px-4 py-3 dark:border-slate-700 dark:bg-slate-800/70"
              >
                <div className="flex items-center gap-3">
                  <span
                    className={`inline-flex h-8 w-8 items-center justify-center rounded-xl text-xs font-extrabold ${
                      row.rank === 1
                        ? "bg-amber-100 text-amber-800 ring-1 ring-amber-300"
                        : "bg-white text-slate-700 ring-1 ring-slate-200 dark:bg-slate-700 dark:text-slate-200"
                    }`}
                  >
                    {row.rank === 1 ? <Trophy className="h-4 w-4 text-amber-600" /> : `#${row.rank}`}
                  </span>
                  <div>
                    <div className="text-xs font-extrabold text-slate-900 dark:text-white">{row.name}</div>
                    <div className="text-[11px] text-slate-500 dark:text-slate-400">{row.track}</div>
                  </div>
                </div>
                <div className="text-right">
                  <div className="inline-flex items-center gap-1 text-xs font-extrabold text-amber-600 dark:text-amber-400">
                    <Flame className="h-3.5 w-3.5" />
                    {row.streak}
                  </div>
                  <div className="text-[11px] font-bold text-slate-600 tabular-nums dark:text-slate-300">{row.xp}</div>
                </div>
              </div>
            ))}
          </div>
        </div>
      </section>
    </div>
  );
}
