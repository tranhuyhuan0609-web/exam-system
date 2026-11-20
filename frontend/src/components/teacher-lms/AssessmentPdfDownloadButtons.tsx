"use client";

import React, { useState } from "react";
import { getProblemReason } from "@/lib/auth-client";
import { isUuid, triggerBlobDownload, workspaceDownloadBlob } from "@/lib/workspace-api";

export interface AssessmentPdfDownloadButtonsProps {
  readonly assessmentId: string | null | undefined;
  readonly assessmentTitle?: string;
  readonly fetchFn?: typeof fetch;
  readonly apiBase?: string;
}

export function AssessmentPdfDownloadButtons({
  assessmentId,
  assessmentTitle,
  fetchFn,
  apiBase = "",
}: AssessmentPdfDownloadButtonsProps) {
  const [downloadingMode, setDownloadingMode] = useState<"clean" | "solutions" | null>(null);
  const [pdfError, setPdfError] = useState<string | null>(null);

  if (!assessmentId || !isUuid(assessmentId)) {
    return null;
  }

  const handleDownload = async (includeSolutions: boolean) => {
    const mode = includeSolutions ? "solutions" : "clean";
    setDownloadingMode(mode);
    setPdfError(null);

    const res = await workspaceDownloadBlob({
      url: `/api/v1/assessments/${encodeURIComponent(assessmentId)}/pdf?include_solutions=${
        includeSolutions ? "true" : "false"
      }`,
      fetchFn,
      apiBase,
      redirectOn401: false,
      timeoutMs: 60_000,
    });
    setDownloadingMode(null);

    if (!res.ok) {
      const reason = getProblemReason(res.problem);
      if (reason === "PDF_RENDERER_UNAVAILABLE" || res.status === 503) {
        setPdfError("Máy chủ hiện chưa bật trình xuất PDF (Chromium PDF_RENDERER_UNAVAILABLE).");
      } else if (res.status === 403) {
        setPdfError("Bạn không có quyền tải PDF của đề thi này (chỉ GV tạo/giao đề hoặc Admin).");
      } else {
        setPdfError(res.error);
      }
      return;
    }

    const baseSlug = (assessmentTitle || `de-thi-${assessmentId.slice(0, 8)}`)
      .toLowerCase()
      .replace(/[^a-z0-9-_]+/gi, "-")
      .replace(/^-|-$/g, "");
    const fallbackName = `${baseSlug || "de-thi"}${includeSolutions ? "-loi-giai" : ""}.pdf`;
    triggerBlobDownload(res.blob, res.filename || fallbackName);
  };

  return (
    <div className="space-y-1.5">
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          disabled={downloadingMode !== null}
          onClick={() => void handleDownload(false)}
          data-testid="download-clean-pdf-btn"
          className="rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-xs font-bold text-slate-800 shadow-2xs transition hover:bg-slate-50 disabled:opacity-50"
        >
          {downloadingMode === "clean" ? "Đang tạo PDF..." : "Tải đề PDF sạch (In lớp)"}
        </button>
        <button
          type="button"
          disabled={downloadingMode !== null}
          onClick={() => void handleDownload(true)}
          data-testid="download-solutions-pdf-btn"
          className="rounded-xl border border-indigo-300 bg-indigo-50 px-3.5 py-2 text-xs font-bold text-indigo-900 transition hover:bg-indigo-100 disabled:opacity-50"
        >
          {downloadingMode === "solutions" ? "Đang tạo PDF..." : "Tải PDF kèm Đáp án & Lời giải"}
        </button>
      </div>
      {pdfError && (
        <p role="alert" data-testid="assessment-pdf-error" className="text-[11px] font-semibold text-rose-700">
          {pdfError}
        </p>
      )}
    </div>
  );
}
