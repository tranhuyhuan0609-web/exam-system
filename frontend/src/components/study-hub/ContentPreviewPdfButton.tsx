"use client";

import React, { useEffect, useState } from "react";
import { isUuid, triggerBlobDownload, workspaceDownloadBlob } from "@/lib/workspace-api";

export interface ContentPreviewPdfButtonProps {
  readonly contentItemId: string | null | undefined;
  readonly documentTitle?: string;
  readonly fetchFn?: typeof fetch;
  readonly apiBase?: string;
}

export function ContentPreviewPdfButton({
  contentItemId,
  documentTitle,
  fetchFn,
  apiBase = "",
}: ContentPreviewPdfButtonProps) {
  const [loading, setLoading] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [previewState, setPreviewState] = useState<{
    objectUrl: string;
    blob: Blob;
    filename: string;
    totalPages: string | null;
    accessTier: string | null;
  } | null>(null);

  useEffect(() => {
    return () => {
      if (previewState?.objectUrl && typeof URL.revokeObjectURL === "function") {
        URL.revokeObjectURL(previewState.objectUrl);
      }
    };
  }, [previewState]);

  if (!contentItemId || !isUuid(contentItemId)) {
    return null;
  }

  const handleOpenPreview = async () => {
    setLoading(true);
    setErrorMsg(null);
    const res = await workspaceDownloadBlob({
      url: `/api/v1/content/${encodeURIComponent(contentItemId)}/preview.pdf`,
      fetchFn,
      apiBase,
      redirectOn401: false,
      timeoutMs: 60_000,
    });
    setLoading(false);

    if (!res.ok) {
      setErrorMsg(
        res.status === 404
          ? "Học liệu này chưa có bản PDF đính kèm hoặc chưa được xuất bản."
          : res.error,
      );
      return;
    }

    const objectUrl =
      typeof URL.createObjectURL === "function" ? URL.createObjectURL(res.blob) : "about:blank";
    setPreviewState({
      objectUrl,
      blob: res.blob,
      filename: res.filename || `xem-thu-2-trang-${contentItemId.slice(0, 8)}.pdf`,
      totalPages: res.headers?.get?.("x-total-pages") ?? null,
      accessTier: res.headers?.get?.("x-access-tier") ?? null,
    });
  };

  return (
    <div className="space-y-2">
      <button
        type="button"
        disabled={loading}
        onClick={() => void handleOpenPreview()}
        data-testid="open-content-preview-pdf-btn"
        className="inline-flex items-center gap-1.5 rounded-xl border border-blue-300 bg-blue-50 px-3 py-1.5 text-xs font-bold text-blue-900 transition hover:bg-blue-100 disabled:opacity-50"
      >
        {loading ? "Đang cắt 2 trang xem thử..." : "Xem thử 2 trang (PDF)"}
      </button>

      {errorMsg && (
        <p role="alert" data-testid="content-preview-pdf-error" className="text-xs font-semibold text-rose-700">
          {errorMsg}
        </p>
      )}

      {previewState && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Xem thử tài liệu PDF 2 trang đầu"
          data-testid="content-preview-pdf-modal"
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 p-4"
        >
          <div className="flex max-h-[90vh] w-full max-w-4xl flex-col overflow-hidden rounded-2xl bg-white shadow-xl">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-4 py-3">
              <div>
                <h3 className="text-sm font-extrabold text-slate-900">
                  Bản xem thử 2 trang · {documentTitle || previewState.filename}
                </h3>
                <p className="text-[11px] text-slate-500">
                  {previewState.totalPages ? `Tổng số trang gốc: ${previewState.totalPages}` : "Tối đa 2 trang đầu"}
                  {previewState.accessTier ? ` · Gói: ${previewState.accessTier}` : ""}
                </p>
              </div>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => triggerBlobDownload(previewState.blob, previewState.filename)}
                  className="rounded-lg bg-blue-700 px-3 py-1.5 text-xs font-bold text-white hover:bg-blue-800"
                >
                  Tải 2 trang PDF
                </button>
                <button
                  type="button"
                  data-testid="close-content-preview-pdf-btn"
                  onClick={() => setPreviewState(null)}
                  className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-bold text-slate-700 hover:bg-slate-50"
                >
                  Đóng
                </button>
              </div>
            </div>
            <iframe
              title="Bản xem thử PDF 2 trang"
              src={previewState.objectUrl}
              className="h-[72vh] w-full border-0 bg-slate-100"
            />
          </div>
        </div>
      )}
    </div>
  );
}
