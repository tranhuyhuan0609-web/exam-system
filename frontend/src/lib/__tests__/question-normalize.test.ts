import { describe, expect, it } from "vitest";
import {
  normalizeQuestionOption,
  normalizeQuestionStem,
  normalizeQuestionText,
} from "../question-normalize";

describe("question-normalize", () => {
  it("converts literal \\n to real newlines without breaking LaTeX commands starting with \\n", () => {
    const raw =
      "Cho biểu thức với $x \\neq 1$, $\\nu > 0$, $\\nabla f = 0$, $a \\ne b$.\\nTính giá trị tại $n = 2$.\\n| x | 1 |";
    const result = normalizeQuestionStem(raw);

    expect(result).toContain("$x \\neq 1$");
    expect(result).toContain("$\\nu > 0$");
    expect(result).toContain("$\\nabla f = 0$");
    expect(result).toContain("$a \\ne b$");
    expect(result).toContain(".\nTính giá trị tại $n = 2$.\n| x | 1 |");
  });

  it("strips legacy [[FIG_P*_*]] markers without breaking surrounding spaces or lines", () => {
    expect(normalizeQuestionStem("Cho hàm số như hình vẽ [[FIG_P1_0]] bên dưới.")).toBe(
      "Cho hàm số như hình vẽ bên dưới.",
    );
    expect(normalizeQuestionStem("[[FIG_P1_0]]\\nCho bảng biến thiên.")).toBe(
      "Cho bảng biến thiên.",
    );
    expect(normalizeQuestionStem("Đồ thị hàm số [[FIG_P12_3]].")).toBe("Đồ thị hàm số.");
  });

  it("wraps raw LaTeX options lacking $ delimiters in $...$ and avoids double wrapping", () => {
    expect(normalizeQuestionOption("S = \\int_{0}^{2} 3^x \\mathrm{d}x")).toBe(
      "$S = \\int_{0}^{2} 3^x \\mathrm{d}x$",
    );
    expect(normalizeQuestionOption("\\frac{\\pi}{2} + \\sqrt{3} - \\infty")).toBe(
      "$\\frac{\\pi}{2} + \\sqrt{3} - \\infty$",
    );
    // Already delimited with $ or \(...\) -> keep unchanged
    expect(normalizeQuestionOption("$S = \\int_{0}^{2} 3^x \\mathrm{d}x$")).toBe(
      "$S = \\int_{0}^{2} 3^x \\mathrm{d}x$",
    );
    expect(normalizeQuestionOption("\\(\\frac{1}{2}\\)")).toBe("\\(\\frac{1}{2}\\)");
    // Plain text / numeric options -> unchanged
    expect(normalizeQuestionOption("8")).toBe("8");
    expect(normalizeQuestionOption("Hàm số đồng biến trên khoảng (0; 2)")).toBe(
      "Hàm số đồng biến trên khoảng (0; 2)",
    );
  });

  it("handles empty input, inline markdown headings, inline bullets, and combined legacy quirks cleanly", () => {
    expect(normalizeQuestionText("")).toBe("");
    expect(normalizeQuestionStem("Lặp lại phép cộng. ### Quy tắc nhân")).toBe(
      "Lặp lại phép cộng.\n\n### Quy tắc nhân",
    );
    expect(
      normalizeQuestionStem(
        "Chú ý: - Khi dùng quy tắc cộng, không trùng lặp. - Khi dùng quy tắc nhân, độc lập với $x - 1 = 0$.",
      ),
    ).toBe("Chú ý:\n- Khi dùng quy tắc cộng, không trùng lặp.\n- Khi dùng quy tắc nhân, độc lập với $x - 1 = 0$.");
    expect(normalizeQuestionStem("Số phần tử của tích Đ Cartesian $A \\times B$")).toBe(
      "Số phần tử của tích Đề-các (Cartesian) $A \\times B$",
    );
    expect(
      normalizeQuestionStem("Câu 1: [[FIG_P1_0]] Cho $x \\neq 0$.\\r\\nTìm $\\lim_{x \\to 0}$.[[FIG_P1_1]]"),
    ).toBe("Câu 1: Cho $x \\neq 0$.\nTìm $\\lim_{x \\to 0}$.");
  });
});
