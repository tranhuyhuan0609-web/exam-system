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

const SEARCH_SCOPES = [
  { key: "all", label: "Tất cả" },
  { key: "sgk", label: "Lời giải SGK" },
  { key: "vocab", label: "Từ vựng" },
  { key: "exam", label: "Đề thi" },
] as const;

/** What H2Edu actually offers (no made-up traffic numbers on a real product page). */
const HERO_FACTS = [
  { value: "GDPT 2018", label: "chuẩn chương trình mới" },
  { value: "3 bộ sách", label: "KNTT · CTST · Cánh Diều" },
  { value: "4 ngoại ngữ", label: "Anh · Trung · Nhật · Hàn" },
  { value: "Đề 2025+", label: "3 phần theo cấu trúc Bộ" },
] as const;

const WEEK = ["T2", "T3", "T4", "T5", "T6", "T7", "CN"] as const;

function SectionHead({
  eyebrow,
  title,
  href,
  linkLabel,
  icon: Icon,
  tone = "text-blue-600 dark:text-blue-400",
}: {
  eyebrow: string;
  title: string;
  href?: string;
  linkLabel?: string;
  icon: React.ComponentType<{ className?: string }>;
  tone?: string;
}) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-3">
      <div>
        <p className={`flex items-center gap-1.5 text-xs font-extrabold uppercase tracking-[0.14em] ${tone}`}>
          <Icon className="h-3.5 w-3.5" />
          {eyebrow}
        </p>
        <h2 className="mt-2 text-2xl font-extrabold tracking-tight sm:text-3xl">{title}</h2>
      </div>
      {href && (
        <Link href={href} className="text-sm font-bold text-blue-600 hover:underline dark:text-blue-400">
          {linkLabel} →
        </Link>
      )}
    </div>
  );
}

export function H2EduInteractiveHome() {
  const [activeLang, setActiveLang] = useState<LangCode>("EN");
  const [cardFlipped, setCardFlipped] = useState(false);
  const [activeGrade, setActiveGrade] = useState<number>(12);
  const [scope, setScope] = useState<string>("all");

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
    <div>
      {/* HERO */}
      <section className="hero-bg relative overflow-hidden border-b border-slate-200/70 dark:border-slate-800">
        <div className="grid-dots pointer-events-none absolute inset-0 opacity-60" aria-hidden="true" />
        <div className="container-x relative grid items-center gap-12 py-14 lg:grid-cols-2 lg:py-20">
          <div>
            <Link
              href="/de-thi"
              className="inline-flex items-center gap-2 rounded-full border border-blue-200 bg-white/80 px-1.5 py-1 pr-3 text-xs font-bold text-blue-700 shadow-sm transition hover:border-blue-300 dark:border-blue-500/30 dark:bg-slate-900/80 dark:text-blue-300"
            >
              <span className="rounded-full bg-blue-600 px-2 py-0.5 text-[10px] font-extrabold uppercase text-white">Mới</span>
              Đề thi thử TN THPT cấu trúc mới đã cập nhật →
            </Link>
            <h1 className="mt-5 text-4xl font-extrabold leading-[1.1] tracking-tight sm:text-5xl xl:text-[3.4rem]">
              Học thông minh hơn,
              <br />
              <span className="text-gradient">từ SGK lớp 1 đến IELTS 8.0</span>
            </h1>
            <p className="muted mt-5 max-w-xl text-lg leading-relaxed">
              Tra lời giải SGK cả 3 bộ sách, luyện đề THPT &amp; ĐGNL, học từ vựng – nghe – nói 4 ngoại ngữ. Một giao diện
              gọn gàng, <b className="text-slate-900 dark:text-white">không quảng cáo</b>.
            </p>

            <form
              action="/tim-kiem"
              method="get"
              role="search"
              className="mt-7 rounded-3xl border border-slate-200 bg-white p-2 shadow-xl shadow-blue-600/5 dark:border-slate-700 dark:bg-slate-900 dark:shadow-black/30"
            >
              <div className="no-scrollbar flex gap-1 overflow-x-auto px-1 pb-2 pt-1">
                {SEARCH_SCOPES.map((s) => (
                  <button
                    key={s.key}
                    type="button"
                    aria-pressed={scope === s.key}
                    onClick={() => setScope(s.key)}
                    className={`pill border-transparent py-1 ${scope === s.key ? "" : "bg-transparent dark:bg-transparent"}`}
                  >
                    {s.label}
                  </button>
                ))}
              </div>
              {scope !== "all" && <input type="hidden" name="scope" value={scope} />}
              <div className="flex items-center gap-2">
                <div className="relative flex-1">
                  <Search className="pointer-events-none absolute left-4 top-1/2 h-5 w-5 -translate-y-1/2 text-slate-400" />
                  <label htmlFor="hero-universal-search" className="sr-only">
                    Tìm bài giải SGK, từ vựng hoặc đề thi
                  </label>
                  <input
                    id="hero-universal-search"
                    type="search"
                    name="q"
                    maxLength={200}
                    placeholder="VD: giải bài 1.1 toán 12, sustainable, đề thi thử THPT..."
                    className="w-full rounded-2xl bg-transparent py-3.5 pl-12 pr-3 text-[15px] outline-none placeholder:text-slate-400"
                  />
                </div>
                <button type="submit" className="btn btn-primary btn-lg rounded-2xl">
                  <Search className="h-4 w-4 sm:hidden" />
                  <span className="hidden sm:inline">Tìm kiếm</span>
                </button>
              </div>
            </form>

            <div className="mt-4 flex flex-wrap items-center gap-2 text-xs">
              <span className="muted font-bold">Xu hướng:</span>
              {TRENDING_TAGS.map((tag) => (
                <Link key={tag.label} href={tag.href} className="pill py-1">
                  {tag.label}
                </Link>
              ))}
            </div>

            <dl className="mt-9 grid grid-cols-2 gap-x-6 gap-y-4 xl:grid-cols-4">
              {HERO_FACTS.map((f) => (
                <div key={f.value}>
                  <dt className="whitespace-nowrap text-xl font-extrabold tracking-tight">{f.value}</dt>
                  <dd className="muted mt-0.5 text-xs font-semibold">{f.label}</dd>
                </div>
              ))}
            </dl>
          </div>

          {/* hero visual: an example of what learning here looks like */}
          <div className="relative mx-auto w-full max-w-md lg:mr-0" aria-hidden="true">
            <div className="absolute -right-6 -top-6 h-40 w-40 rounded-full bg-emerald-400/20 blur-3xl" />
            <div className="absolute -bottom-8 -left-8 h-40 w-40 rounded-full bg-blue-500/20 blur-3xl" />
            <div className="card relative p-5 shadow-xl shadow-blue-600/5">
              <div className="flex items-center justify-between gap-3">
                <div className="flex items-center gap-3">
                  <span className="flex h-11 w-11 items-center justify-center rounded-2xl bg-amber-100 text-amber-600 dark:bg-amber-400/15 dark:text-amber-300">
                    <Flame className="h-6 w-6" />
                  </span>
                  <div>
                    <p className="muted text-xs font-bold">Chuỗi ngày học</p>
                    <p className="text-lg font-extrabold">12 ngày liên tiếp</p>
                  </div>
                </div>
                <span className="chip bg-amber-100 text-amber-700 dark:bg-amber-400/15 dark:text-amber-300">+20 XP</span>
              </div>
              <div className="mt-4 grid grid-cols-7 gap-1.5">
                {WEEK.map((d, i) => (
                  <div key={d} className="text-center">
                    <div
                      className={`mx-auto flex h-8 w-8 items-center justify-center rounded-full ${
                        i < 5
                          ? "bg-amber-400 text-white shadow-sm shadow-amber-500/30"
                          : "border-2 border-dashed border-slate-200 dark:border-slate-700"
                      }`}
                    >
                      {i < 5 && <CheckCircle2 className="h-4 w-4" />}
                    </div>
                    <p className="muted mt-1 text-[10px] font-bold">{d}</p>
                  </div>
                ))}
              </div>
              <div className="mt-4">
                <div className="mb-1.5 flex justify-between text-xs font-bold">
                  <span>Mục tiêu hôm nay</span>
                  <span className="text-blue-600 dark:text-blue-400">35/50 XP</span>
                </div>
                <div className="h-2 overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
                  <div className="h-full w-[70%] rounded-full bg-gradient-to-r from-blue-600 to-emerald-500" />
                </div>
              </div>
            </div>
            <div className="card relative ml-6 mt-4 p-5 shadow-xl shadow-blue-600/5 sm:ml-14">
              <div className="flex flex-wrap items-center gap-2">
                <span className="chip bg-blue-50 text-blue-700 dark:bg-blue-500/10 dark:text-blue-300">Toán 12</span>
                <span className="chip bg-emerald-50 text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-300">Nhận biết</span>
                <span className="ml-auto inline-flex items-center gap-1 text-xs font-bold text-emerald-600 dark:text-emerald-400">
                  <CheckCircle2 className="h-4 w-4" />
                  Chính xác!
                </span>
              </div>
              <p className="mt-3 text-sm font-semibold leading-relaxed">
                Cho hàm số y = x³ − 3x + 2. Hàm số đạt cực đại tại điểm nào?
              </p>
              <div className="mt-3 grid grid-cols-2 gap-2 text-sm">
                {["x = −1", "x = 1", "x = 0", "x = 2"].map((o, k) => (
                  <div
                    key={o}
                    className={`flex items-center gap-2 rounded-lg border px-3 py-2 ${
                      k === 0 ? "border-emerald-500 bg-emerald-50 dark:bg-emerald-500/10" : "border-slate-200 dark:border-slate-700"
                    }`}
                  >
                    <b className="text-xs">{"ABCD"[k]}.</b>
                    {o}
                  </div>
                ))}
              </div>
            </div>
            <div className="absolute -bottom-5 left-0 hidden items-center gap-2 rounded-2xl border border-emerald-200 bg-white px-3 py-2 text-xs font-bold shadow-lg sm:flex dark:border-emerald-500/30 dark:bg-slate-900">
              <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-emerald-500 text-white">
                <Languages className="h-4 w-4" />
              </span>
              sustainable · <span className="text-emerald-600 dark:text-emerald-400">bền vững</span>
            </div>
          </div>
        </div>
      </section>

      {/* K12 GRADE 1–12 */}
      <section aria-label="Chương trình Phổ thông Lớp 1 - Lớp 12" className="container-x mt-16">
        <SectionHead
          eyebrow="Phổ thông lớp 1–12"
          title="Chọn khối lớp, vào thẳng môn học"
          href="/hoc-lieu"
          linkLabel="Toàn bộ kho học liệu"
          icon={GraduationCap}
        />
        <div className="mt-6 flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
          <div className="tabbar no-scrollbar" role="tablist" aria-label="Chọn khối lớp từ 1 đến 12">
            {Array.from({ length: 12 }, (_, idx) => idx + 1).map((grade) => (
              <button
                key={grade}
                type="button"
                role="tab"
                aria-selected={grade === activeGrade}
                data-testid={`home-grade-tab-${grade}`}
                onClick={() => setActiveGrade(grade)}
                className="tab px-3"
              >
                Lớp {grade}
              </button>
            ))}
          </div>
          <p className="muted flex items-center gap-2 text-sm font-semibold">
            <span className="chip bg-blue-50 text-blue-700 dark:bg-blue-500/10 dark:text-blue-300">
              {activeGrade <= 5 ? "Tiểu học" : activeGrade <= 9 ? "THCS" : "THPT"}
            </span>
            GDPT 2018 · 3 bộ sách
          </p>
        </div>
        <div className="anim-fade mt-6 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4">
          {gradeSubjects.map((subj) => {
            const Icon = subj.icon;
            const href = subj.slugHint === "cau-hoi" ? "/cau-hoi" : `/tim-kiem?q=${encodeURIComponent(subj.name)}`;
            return (
              <Link key={subj.name} href={href} className="card card-hover group flex items-start gap-3 p-4">
                <span className={`flex h-11 w-11 shrink-0 items-center justify-center rounded-xl ${subj.accent}`}>
                  <Icon className="h-5 w-5" />
                </span>
                <span className="min-w-0">
                  <span className="block text-sm font-extrabold group-hover:text-blue-600 dark:group-hover:text-blue-400">
                    {subj.name}
                  </span>
                  <span className="muted mt-0.5 block text-xs">{subj.tag}</span>
                </span>
              </Link>
            );
          })}
        </div>
      </section>

      {/* LANGUAGE HUB */}
      <section aria-label="Khu vực Học Ngoại Ngữ Tương Tác" className="container-x mt-16">
        <SectionHead
          eyebrow="Ngoại ngữ & chứng chỉ"
          title="Từ vựng FSRS, nghe – nói cùng AI"
          href="/ngoai-ngu"
          linkLabel="Lộ trình ngoại ngữ"
          icon={Globe2}
          tone="text-emerald-600 dark:text-emerald-400"
        />
        <div className="tabbar no-scrollbar mt-6" role="tablist" aria-label="Chọn ngôn ngữ học">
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
                className="tab"
              >
                <span
                  className={`flex h-6 w-6 items-center justify-center rounded-md text-[11px] font-extrabold ${
                    selected ? "bg-emerald-600 text-white" : "bg-slate-200 text-slate-600 dark:bg-slate-700 dark:text-slate-300"
                  }`}
                >
                  {item.code}
                </span>
                {item.name}
              </button>
            );
          })}
        </div>

        <div className="mt-6 grid gap-5 lg:grid-cols-12">
          <div className="space-y-3 lg:col-span-4">
            <Link href="/flashcards" className="card card-hover group flex gap-4 p-4">
              <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-emerald-50 text-emerald-600 dark:bg-emerald-500/10 dark:text-emerald-300">
                <Layers className="h-5 w-5" />
              </span>
              <span>
                <span className="block text-sm font-extrabold">Flashcard theo chủ đề</span>
                <span className="muted mt-0.5 block text-xs leading-relaxed">
                  Lặp lại ngắt quãng FSRS v5, bộ thẻ THPT · IELTS · TOEIC
                </span>
              </span>
            </Link>
            <Link href="/ngoai-ngu" className="card card-hover group flex gap-4 p-4">
              <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-blue-50 text-blue-600 dark:bg-blue-500/10 dark:text-blue-300">
                <Headphones className="h-5 w-5" />
              </span>
              <span>
                <span className="block text-sm font-extrabold">Luyện nghe &amp; phát âm AI</span>
                <span className="muted mt-0.5 block text-xs leading-relaxed">
                  Shadowing theo câu mẫu, chấm Writing theo rubric
                </span>
              </span>
            </Link>
            <Link href="/ngoai-ngu" className="card card-hover group flex gap-4 p-4">
              <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-amber-50 text-amber-600 dark:bg-amber-400/10 dark:text-amber-300">
                <Award className="h-5 w-5" />
              </span>
              <span>
                <span className="block text-sm font-extrabold">{lang.trackTitle}</span>
                <span className="muted mt-0.5 block text-xs leading-relaxed">{lang.trackDesc}</span>
                <span className="mt-2 inline-block rounded-md bg-amber-50 px-1.5 py-0.5 text-[10px] font-bold text-amber-700 dark:bg-amber-400/10 dark:text-amber-300">
                  {lang.badge}
                </span>
              </span>
            </Link>
          </div>

          <div className="lg:col-span-5">
            <div className="perspective-1000">
              <button
                type="button"
                data-testid="home-wotd-flip-card"
                onClick={() => setCardFlipped((v) => !v)}
                aria-label={`Thẻ ${lang.word} – nhấn để lật`}
                className={`preserve-3d relative h-[17rem] w-full cursor-pointer text-left transition-transform duration-500 ${
                  cardFlipped ? "rotate-y-180" : ""
                }`}
              >
                <div className="backface-hidden absolute inset-0 flex flex-col items-center justify-center rounded-3xl border border-slate-200 bg-gradient-to-br from-white to-slate-50 p-6 text-center shadow-lg dark:border-slate-700 dark:from-slate-900 dark:to-slate-950">
                  <span className="chip absolute left-4 top-4 bg-emerald-50 text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-300">
                    {lang.pos}
                  </span>
                  <p className="text-4xl font-extrabold tracking-tight sm:text-5xl">{lang.word}</p>
                  <p className="mt-2 font-mono text-sm text-slate-500 dark:text-slate-400">{lang.ipa}</p>
                  <p className="muted absolute bottom-4 flex items-center gap-1.5 text-xs font-semibold">
                    <RotateCw className="h-3.5 w-3.5" />
                    Chạm để lật xem nghĩa &amp; ví dụ
                  </p>
                </div>
                <div className="backface-hidden rotate-y-180 absolute inset-0 flex flex-col justify-center rounded-3xl bg-gradient-to-br from-emerald-500 to-teal-600 p-6 text-white shadow-lg dark:from-emerald-600 dark:to-teal-800">
                  <p className="text-xs font-bold uppercase tracking-widest text-emerald-100">Nghĩa tiếng Việt</p>
                  <p className="mt-1 text-2xl font-extrabold">{lang.meaning}</p>
                  <div className="mt-4 rounded-2xl bg-white/15 p-3.5 text-sm backdrop-blur">
                    <p className="font-semibold">“{lang.example}”</p>
                    <p className="mt-1 text-emerald-50/90">{lang.exampleVi}</p>
                  </div>
                </div>
              </button>
            </div>
          </div>

          <aside className="lg:col-span-3">
            <div className="relative h-full overflow-hidden rounded-3xl bg-gradient-to-br from-emerald-500 via-emerald-600 to-teal-700 p-5 text-white shadow-lg shadow-emerald-600/20">
              <div className="absolute -right-10 -top-10 h-32 w-32 rounded-full bg-white/10" />
              <p className="flex items-center gap-1.5 text-[11px] font-extrabold uppercase tracking-widest text-emerald-100">
                <Sparkles className="h-3.5 w-3.5" />
                Câu mẫu mỗi ngày · {lang.name}
              </p>
              <p className="mt-4 text-lg font-extrabold leading-snug">“{lang.example}”</p>
              <p className="mt-2 text-sm text-emerald-50/90">{lang.exampleVi}</p>
              <button
                type="button"
                onClick={() => speakWord(lang.example, lang.speechLang)}
                className="btn btn-sm mt-4 bg-white text-emerald-700 hover:bg-emerald-50"
              >
                <Volume2 className="h-3.5 w-3.5" />
                Nghe câu mẫu
              </button>
            </div>
          </aside>
        </div>
      </section>

      {/* EXAMS */}
      <section aria-label="Phòng Luyện Thi và Đề Kiểm Tra" className="container-x mt-16">
        <SectionHead
          eyebrow="Phòng luyện thi"
          title="Đề thi thử THPT · ĐGNL · IELTS · TOEIC"
          href="/de-thi"
          linkLabel="Thư viện đề thi"
          icon={FileText}
          tone="text-indigo-600 dark:text-indigo-400"
        />
        <div className="mt-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {FEATURED_EXAMS.map((exam) => (
            <Link key={exam.title} href={exam.href} className="card card-hover group flex flex-col justify-between p-5">
              <div>
                <div className="flex flex-wrap items-center justify-between gap-1.5 text-[11px] font-bold">
                  <span className="muted">{exam.category}</span>
                  <span className={`rounded-full px-2 py-0.5 ${exam.diffBadge}`}>{exam.difficulty}</span>
                </div>
                <h3 className="mt-3 text-sm font-extrabold leading-snug group-hover:text-blue-600 dark:group-hover:text-blue-400">
                  {exam.title}
                </h3>
              </div>
              <div className="muted mt-5 flex items-center justify-between border-t border-slate-100 pt-3 text-xs font-semibold dark:border-slate-800">
                <span className="inline-flex items-center gap-1">
                  <Clock className="h-3.5 w-3.5 text-blue-600" />
                  {exam.duration}
                </span>
                <span className="inline-flex items-center gap-1 font-bold text-blue-600 dark:text-blue-400">
                  Vào thi <BookOpen className="h-3.5 w-3.5" />
                </span>
              </div>
            </Link>
          ))}
        </div>
      </section>

      {/* AI + LEADERBOARD */}
      <section aria-label="Công nghệ AI và Gamification" className="container-x mt-16 grid gap-5 lg:grid-cols-12">
        <div className="card flex flex-col justify-between p-6 sm:p-7 lg:col-span-7">
          <div>
            <p className="eyebrow flex items-center gap-1.5">
              <Bot className="h-3.5 w-3.5" />
              Trợ lý AI 24/7
            </p>
            <h2 className="mt-2 text-2xl font-extrabold tracking-tight">Giải bài từng bước, chấm chữa Writing</h2>
            <p className="muted mt-2 text-sm leading-relaxed">
              AI đối chiếu học liệu đã kiểm chứng, kiểm tra đáp số bằng SymPy và tự khóa trong giờ thi thật để giữ công bằng.
            </p>
            <ul className="mt-4 space-y-2 text-sm font-medium">
              <li className="flex items-center gap-2">
                <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-500" />
                Gợi ý hướng tư duy từng bước thay vì chép đáp án
              </li>
              <li className="flex items-center gap-2">
                <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-500" />
                Chấm Writing theo 4 tiêu chí IELTS
              </li>
            </ul>
          </div>
          <div className="mt-5 flex flex-wrap gap-2.5">
            <Link href="/tong-quan" className="btn btn-primary">
              Mở bảng điều khiển học tập
            </Link>
            <Link href="/lo-trinh" className="btn btn-ghost">
              Xem bản đồ kỹ năng
            </Link>
          </div>
        </div>

        <div className="card p-6 sm:p-7 lg:col-span-5">
          <div className="flex items-center justify-between gap-2">
            <p className="flex items-center gap-1.5 text-xs font-extrabold uppercase tracking-[0.14em] text-amber-600 dark:text-amber-400">
              <Trophy className="h-3.5 w-3.5" />
              Xếp hạng tuần
            </p>
            <Link href="/flashcards" className="text-xs font-bold text-amber-600 hover:underline dark:text-amber-400">
              Tích điểm ngay →
            </Link>
          </div>
          <div className="mt-4 space-y-2.5">
            {LEADERBOARD.map((row) => (
              <div
                key={row.rank}
                className="flex items-center justify-between gap-3 rounded-2xl border border-slate-100 bg-slate-50/70 px-4 py-3 dark:border-slate-800 dark:bg-slate-800/50"
              >
                <div className="flex items-center gap-3">
                  <span
                    className={`inline-flex h-8 w-8 items-center justify-center rounded-xl text-xs font-extrabold ${
                      row.rank === 1
                        ? "bg-amber-100 text-amber-700 ring-1 ring-amber-300 dark:bg-amber-400/15 dark:text-amber-300"
                        : "bg-white text-slate-700 ring-1 ring-slate-200 dark:bg-slate-800 dark:text-slate-200 dark:ring-slate-700"
                    }`}
                  >
                    {row.rank === 1 ? <Trophy className="h-4 w-4" /> : `#${row.rank}`}
                  </span>
                  <div>
                    <div className="text-xs font-extrabold">{row.name}</div>
                    <div className="muted text-[11px]">{row.track}</div>
                  </div>
                </div>
                <div className="text-right">
                  <div className="inline-flex items-center gap-1 text-xs font-extrabold text-amber-600 dark:text-amber-400">
                    <Flame className="h-3.5 w-3.5" />
                    {row.streak}
                  </div>
                  <div className="muted text-[11px] font-bold tabular-nums">{row.xp}</div>
                </div>
              </div>
            ))}
          </div>
        </div>
      </section>
    </div>
  );
}
