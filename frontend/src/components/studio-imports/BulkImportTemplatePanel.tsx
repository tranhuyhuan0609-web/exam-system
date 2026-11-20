"use client";

import Link from "next/link";
import React, { useEffect, useMemo, useState } from "react";
import { getProblemReason, hasAuthToken } from "@/lib/auth-client";
import { triggerBlobDownload, workspaceCall, workspaceDownloadBlob } from "@/lib/workspace-api";

export interface BulkImportOptionItem {
  readonly key: string;
  readonly text: string;
}

export interface BulkImportPreviewQuestionItem {
  readonly index: number;
  readonly label: string;
  readonly item_type: string;
  readonly stem_text: string;
  readonly options: readonly BulkImportOptionItem[];
  readonly answer_schema: Record<string, unknown> | null;
  readonly difficulty_level: string;
  readonly explanation: string | null;
  readonly content_hash?: string;
  readonly errors: readonly string[];
  readonly warnings: readonly string[];
  readonly duplicate_question_id: string | null;
  readonly duplicate_of_index: number | null;
  readonly importable: boolean;
}

export interface BulkImportPreviewResponsePayload {
  readonly filename: string;
  readonly total_count: number;
  readonly importable_count: number;
  readonly error_count: number;
  readonly duplicate_count: number;
  readonly questions: readonly BulkImportPreviewQuestionItem[];
}

export interface BulkImportConfirmResponsePayload {
  readonly created_count: number;
  readonly duplicate_count: number;
  readonly rejected_count: number;
  readonly question_ids: readonly string[];
  readonly duplicate_question_ids: readonly string[];
  readonly rejected: ReadonlyArray<{ readonly label: string; readonly reason: string }>;
  readonly review_task_ids: readonly string[];
}

interface EditableRow extends BulkImportPreviewQuestionItem {
  readonly selected: boolean;
}

export interface BulkImportTemplatePanelProps {
  readonly fetchFn?: typeof fetch;
  readonly apiBase?: string;
}

const MAX_IMPORT_BYTES = 5 * 1024 * 1024;

export function BulkImportTemplatePanel({ fetchFn, apiBase = "" }: BulkImportTemplatePanelProps) {
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [defaultDifficulty, setDefaultDifficulty] = useState<"NB" | "TH" | "VD" | "VDC">("TH");
  const [downloadingTpl, setDownloadingTpl] = useState<string | null>(null);

  const [previewing, setPreviewing] = useState(false);
  const [previewSummary, setPreviewSummary] = useState<{
    filename: string;
    totalCount: number;
    importableCount: number;
    errorCount: number;
    duplicateCount: number;
  } | null>(null);
  const [rows, setRows] = useState<EditableRow[]>([]);

  const [rightsStatus, setRightsStatus] = useState<"PENDING_REVIEW" | "OWNED" | "LICENSED" | "ALLOWED_DERIVATIVE">(
    "OWNED",
  );
  const [taxonomyNodes, setTaxonomyNodes] = useState<readonly { id: string; name: string; code_path?: string }[]>([]);
  const [taxonomyNodeId, setTaxonomyNodeId] = useState<string>("");
  const [frameworkTagsRaw, setFrameworkTagsRaw] = useState("SGK_KNTT");
  const [submitForReview, setSubmitForReview] = useState(false);

  const [confirming, setConfirming] = useState(false);
  const [confirmResult, setConfirmResult] = useState<BulkImportConfirmResponsePayload | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!hasAuthToken() && !fetchFn) return;
    let active = true;
    void workspaceCall<{ items?: readonly { id: string; name: string; code_path?: string }[] }>({
      url: "/api/v1/taxonomy/nodes?limit=50",
      method: "GET",
      fetchFn,
      apiBase,
      redirectOn401: false,
    }).then((res) => {
      if (!active || !res.ok || !Array.isArray(res.data?.items)) return;
      setTaxonomyNodes(res.data.items);
    });
    return () => {
      active = false;
    };
  }, [apiBase, fetchFn]);

  const selectedImportableRows = useMemo(
    () => rows.filter((r) => r.selected && r.errors.length === 0 && !r.duplicate_question_id),
    [rows],
  );

  const handleDownloadTemplate = async (kind: "xlsx" | "docx" | "txt") => {
    setErrorMsg(null);
    setDownloadingTpl(kind);
    const res = await workspaceDownloadBlob({
      url: `/api/v1/questions/bulk-import/template.${kind}`,
      fetchFn,
      apiBase,
      redirectOn401: false,
    });
    setDownloadingTpl(null);
    if (!res.ok) {
      setErrorMsg(res.error);
      return;
    }
    triggerBlobDownload(res.blob, res.filename || `h2edu-question-import-template.${kind}`);
  };

  const handlePreview = async (event: React.FormEvent) => {
    event.preventDefault();
    setErrorMsg(null);
    setConfirmResult(null);

    if (!selectedFile) {
      setErrorMsg("Vui lòng chọn file .xlsx, .docx hoặc .txt trước khi kiểm tra.");
      return;
    }
    const lower = selectedFile.name.toLowerCase();
    if (!lower.endsWith(".xlsx") && !lower.endsWith(".docx") && !lower.endsWith(".txt")) {
      setErrorMsg("Chỉ hỗ trợ file mẫu định dạng .xlsx, .docx hoặc .txt.");
      return;
    }
    if (selectedFile.size > MAX_IMPORT_BYTES) {
      setErrorMsg("File vượt quá giới hạn 5 MB cho phép.");
      return;
    }

    const formData = new FormData();
    formData.append("file", selectedFile);
    formData.append("default_difficulty", defaultDifficulty);

    setPreviewing(true);
    const res = await workspaceCall<BulkImportPreviewResponsePayload>({
      url: "/api/v1/questions/bulk-import/preview",
      method: "POST",
      formData,
      fetchFn,
      apiBase,
      redirectOn401: false,
    });
    setPreviewing(false);

    if (!res.ok) {
      const reason = getProblemReason(res.problem);
      if (reason === "INVALID_IMPORT_FILE") {
        setErrorMsg(`File mẫu không hợp lệ (${res.problem.detail ?? "kiểm tra cấu trúc Câu 1: hoặc cột Excel"}).`);
      } else {
        setErrorMsg(res.error);
      }
      return;
    }

    if (res.data) {
      setPreviewSummary({
        filename: res.data.filename,
        totalCount: res.data.total_count,
        importableCount: res.data.importable_count,
        errorCount: res.data.error_count,
        duplicateCount: res.data.duplicate_count,
      });
      setRows(
        res.data.questions.map((q) => ({
          ...q,
          selected: Boolean(q.importable),
        })),
      );
    }
  };

  const handleConfirmImport = async () => {
    if (selectedImportableRows.length === 0) {
      setErrorMsg("Không có câu hợp lệ nào được chọn để nạp vào ngân hàng.");
      return;
    }
    setErrorMsg(null);
    setConfirming(true);

    const tags = frameworkTagsRaw
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);

    const res = await workspaceCall<BulkImportConfirmResponsePayload>({
      url: "/api/v1/questions/bulk-import/confirm",
      method: "POST",
      json: {
        questions: selectedImportableRows.map((row) => ({
          label: row.label,
          item_type: row.item_type,
          stem_text: row.stem_text,
          options: row.options,
          answer_schema: row.answer_schema,
          difficulty_level: row.difficulty_level,
          explanation: row.explanation,
        })),
        rights_status: rightsStatus,
        taxonomy_node_id: taxonomyNodeId || null,
        exam_framework_tags: tags,
        submit_for_review: submitForReview,
      },
      fetchFn,
      apiBase,
      redirectOn401: false,
    });
    setConfirming(false);

    if (!res.ok) {
      if (res.status === 403) {
        setErrorMsg("Chỉ Biên tập viên (CONTENT_AUTHOR) hoặc Admin mới được nạp câu hỏi vào Ngân hàng.");
      } else {
        setErrorMsg(res.error);
      }
      return;
    }

    if (res.data) {
      setConfirmResult(res.data);
    }
  };

  return (
    <section
      data-testid="bulk-import-template-panel"
      className="space-y-5 rounded-2xl border border-slate-200 bg-white p-5 shadow-xs"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <span className="text-[11px] font-bold uppercase tracking-wider text-emerald-700">
            V1 Port · Nạp nhanh Ngân hàng câu hỏi C01 (không tốn lượt AI)
          </span>
          <h2 className="mt-1 text-lg font-extrabold text-slate-900">
            Import hàng loạt từ File mẫu Excel (`.xlsx`), Word (`.docx`) hoặc Text (`.txt`)
          </h2>
          <p className="mt-0.5 text-xs text-slate-600">
            Tải file mẫu chuẩn, điền câu hỏi và kiểm tra trùng SHA-256 trước khi ghi vào Ngân hàng Câu hỏi.
          </p>
        </div>

        <div className="flex flex-wrap gap-2">
          {(["xlsx", "docx", "txt"] as const).map((kind) => (
            <button
              key={kind}
              type="button"
              disabled={downloadingTpl !== null}
              onClick={() => void handleDownloadTemplate(kind)}
              data-testid={`download-bulk-template-${kind}`}
              className="rounded-xl border border-slate-300 bg-slate-50 px-3 py-1.5 text-xs font-bold text-slate-800 hover:bg-slate-100 disabled:opacity-50"
            >
              {downloadingTpl === kind ? "Đang tải..." : `Tải mẫu .${kind}`}
            </button>
          ))}
        </div>
      </div>

      {errorMsg && (
        <div
          role="alert"
          data-testid="bulk-import-error"
          className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs font-semibold text-rose-900"
        >
          {errorMsg}
        </div>
      )}

      <form onSubmit={(e) => void handlePreview(e)} className="grid grid-cols-1 gap-3 rounded-xl border border-slate-200 bg-slate-50 p-4 md:grid-cols-4">
        <label className="block text-xs font-bold text-slate-700 md:col-span-2">
          Chọn file câu hỏi (.xlsx, .docx, .txt · ≤ 5 MB)
          <input
            type="file"
            accept=".xlsx,.docx,.txt,text/plain,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            data-testid="bulk-import-file-input"
            onChange={(e) => {
              setSelectedFile(e.target.files?.[0] ?? null);
              setErrorMsg(null);
            }}
            className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs file:mr-2.5 file:rounded-md file:border-0 file:bg-emerald-700 file:px-2.5 file:py-1 file:text-xs file:font-bold file:text-white"
          />
        </label>
        <label className="block text-xs font-bold text-slate-700">
          Độ khó mặc định
          <select
            value={defaultDifficulty}
            onChange={(e) => setDefaultDifficulty(e.target.value as "NB" | "TH" | "VD" | "VDC")}
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-xs font-semibold"
          >
            <option value="NB">Nhận biết (NB)</option>
            <option value="TH">Thông hiểu (TH)</option>
            <option value="VD">Vận dụng (VD)</option>
            <option value="VDC">Vận dụng cao (VDC)</option>
          </select>
        </label>
        <div className="flex items-end">
          <button
            type="submit"
            disabled={previewing}
            data-testid="bulk-import-preview-btn"
            className="w-full rounded-xl bg-emerald-700 px-4 py-2 text-xs font-extrabold text-white hover:bg-emerald-800 disabled:opacity-50"
          >
            {previewing ? "Đang kiểm tra file..." : "Kiểm tra & Xem trước"}
          </button>
        </div>
      </form>

      {previewSummary && (
        <div className="space-y-4">
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs">
              <div className="text-slate-500">Tổng dòng đọc được</div>
              <div className="mt-1 text-lg font-extrabold text-slate-900">{previewSummary.totalCount}</div>
            </div>
            <div className="rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-xs">
              <div className="text-emerald-800">Hợp lệ có thể nạp</div>
              <div className="mt-1 text-lg font-extrabold text-emerald-900">{previewSummary.importableCount}</div>
            </div>
            <div className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs">
              <div className="text-amber-800">Trùng lặp (SHA-256)</div>
              <div className="mt-1 text-lg font-extrabold text-amber-900">{previewSummary.duplicateCount}</div>
            </div>
            <div className="rounded-xl border border-rose-200 bg-rose-50 p-3 text-xs">
              <div className="text-rose-800">Lỗi định dạng</div>
              <div className="mt-1 text-lg font-extrabold text-rose-900">{previewSummary.errorCount}</div>
            </div>
          </div>

          <div className="space-y-2.5">
            {rows.map((row, idx) => {
              const hasErrors = row.errors.length > 0;
              const isDup = Boolean(row.duplicate_question_id) || row.duplicate_of_index !== null;
              return (
                <div
                  key={`${row.index}-${row.label}`}
                  data-testid={`bulk-preview-row-${row.index}`}
                  className={`rounded-xl border p-3 text-xs ${
                    hasErrors
                      ? "border-rose-300 bg-rose-50/40"
                      : isDup
                        ? "border-amber-300 bg-amber-50/40"
                        : "border-slate-200 bg-white"
                  }`}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <input
                        type="checkbox"
                        disabled={hasErrors || Boolean(row.duplicate_question_id)}
                        checked={row.selected}
                        onChange={(e) =>
                          setRows((prev) =>
                            prev.map((item, i) => (i === idx ? { ...item, selected: e.target.checked } : item)),
                          )
                        }
                      />
                      <span className="font-extrabold text-slate-900">{row.label}</span>
                      <span className="rounded bg-slate-100 px-2 py-0.5 text-[11px] font-semibold text-slate-700">
                        {row.item_type} · {row.difficulty_level}
                      </span>
                    </div>
                    {hasErrors ? (
                      <span className="rounded-full bg-rose-100 px-2 py-0.5 text-[11px] font-bold text-rose-900">
                        Lỗi: {row.errors.join("; ")}
                      </span>
                    ) : isDup ? (
                      <span className="rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-bold text-amber-900">
                        Trùng với câu có sẵn
                      </span>
                    ) : (
                      <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-[11px] font-bold text-emerald-900">
                        Sẵn sàng nạp
                      </span>
                    )}
                  </div>

                  <textarea
                    rows={2}
                    disabled={hasErrors}
                    value={row.stem_text}
                    onChange={(e) =>
                      setRows((prev) =>
                        prev.map((item, i) => (i === idx ? { ...item, stem_text: e.target.value } : item)),
                      )
                    }
                    className="mt-2 w-full rounded-lg border border-slate-300 bg-white p-2 text-xs text-slate-900 disabled:bg-slate-100"
                  />

                  {row.warnings.length > 0 && (
                    <p className="mt-1 text-[11px] font-semibold text-amber-800">
                      Lưu ý: {row.warnings.join(" · ")}
                    </p>
                  )}
                </div>
              );
            })}
          </div>

          <div className="grid grid-cols-1 gap-3 rounded-xl border border-emerald-200 bg-emerald-50/40 p-4 text-xs md:grid-cols-4">
            <label className="block font-bold text-slate-800">
              Trạng thái bản quyền
              <select
                value={rightsStatus}
                onChange={(e) =>
                  setRightsStatus(
                    e.target.value as "PENDING_REVIEW" | "OWNED" | "LICENSED" | "ALLOWED_DERIVATIVE",
                  )
                }
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2"
              >
                <option value="OWNED">OWNED (Tự biên soạn)</option>
                <option value="LICENSED">LICENSED (Có bản quyền)</option>
                <option value="ALLOWED_DERIVATIVE">ALLOWED_DERIVATIVE</option>
                <option value="PENDING_REVIEW">PENDING_REVIEW</option>
              </select>
            </label>

            <label className="block font-bold text-slate-800">
              Chuyên đề (Taxonomy)
              <select
                value={taxonomyNodeId}
                onChange={(e) => setTaxonomyNodeId(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2"
              >
                <option value="">-- Không gán sẵn --</option>
                {taxonomyNodes.map((n) => (
                  <option key={n.id} value={n.id}>
                    {n.name}
                  </option>
                ))}
              </select>
            </label>

            <label className="block font-bold text-slate-800">
              Tag khung đề &amp; Duyệt
              <input
                type="text"
                value={frameworkTagsRaw}
                onChange={(e) => setFrameworkTagsRaw(e.target.value)}
                placeholder="SGK_KNTT"
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5"
              />
              <span className="mt-1.5 flex items-center gap-1.5 font-semibold text-slate-700">
                <input
                  type="checkbox"
                  checked={submitForReview}
                  onChange={(e) => setSubmitForReview(e.target.checked)}
                />
                Đẩy vào hàng đợi duyệt A09
              </span>
            </label>

            <div className="flex items-end">
              <button
                type="button"
                disabled={confirming || selectedImportableRows.length === 0}
                onClick={() => void handleConfirmImport()}
                data-testid="bulk-import-confirm-btn"
                className="w-full rounded-xl bg-emerald-700 px-4 py-2.5 text-xs font-extrabold text-white hover:bg-emerald-800 disabled:cursor-not-allowed disabled:bg-slate-300 disabled:text-slate-600"
              >
                {confirming ? "Đang nạp vào C01..." : `Xác nhận nạp ${selectedImportableRows.length} câu`}
              </button>
            </div>
          </div>
        </div>
      )}

      {confirmResult && (
        <div
          data-testid="bulk-import-confirm-result"
          className="rounded-xl border border-emerald-300 bg-emerald-50 p-4 text-xs text-emerald-950"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <strong>Hoàn tất Import:</strong> Đã tạo <strong>{confirmResult.created_count}</strong> câu · Trùng:{" "}
              <strong>{confirmResult.duplicate_count}</strong> · Từ chối:{" "}
              <strong>{confirmResult.rejected_count}</strong>
            </div>
            <Link
              href="/studio/questions"
              className="rounded-lg bg-emerald-700 px-3 py-1.5 font-bold text-white hover:bg-emerald-800"
            >
              Xem trong Ngân hàng câu hỏi →
            </Link>
          </div>
          {confirmResult.rejected.length > 0 && (
            <ul className="mt-2 list-disc pl-5 text-rose-800">
              {confirmResult.rejected.map((r) => (
                <li key={r.label}>
                  {r.label}: {r.reason}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  );
}
