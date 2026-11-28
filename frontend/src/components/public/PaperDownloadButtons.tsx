"use client";

import { Download, FileCheck2, Loader2 } from "lucide-react";
import React, { useState } from "react";
import { apiFetch, getAuthSession } from "@/lib/auth-client";

type Part = "de" | "dap-an";

const LABEL: Record<Part, string> = { de: "Tải đề (PDF)", "dap-an": "Tải đáp án + lời giải" };

/** The two PDFs of a public paper (the paper; its key and worked solutions). A signed-in visitor downloads them;
 * anyone else is sent to sign in and comes back to this paper. */
export function PaperDownloadButtons({ slug, fetchFn }: { slug: string; fetchFn?: typeof fetch }) {
  const [busy, setBusy] = useState<Part | null>(null);
  const [error, setError] = useState<string | null>(null);

  const download = async (part: Part) => {
    setError(null);
    if (!getAuthSession()) {
      window.location.assign(`/dang-nhap?next=${encodeURIComponent(`/de-thi/${slug}`)}`);
      return;
    }
    setBusy(part);
    try {
      const res = await apiFetch(`/api/v1/assessments/published/${encodeURIComponent(slug)}/pdf?part=${part}`, {
        fetchFn,
        redirectOn401: true,
      });
      const blob = await res.blob();
      const header = res.headers.get("content-disposition") ?? "";
      const utf8 = /filename\*=UTF-8''([^;]+)/i.exec(header)?.[1];
      const name = utf8 ? decodeURIComponent(utf8) : `${slug}${part === "dap-an" ? "-dap-an" : ""}.pdf`;
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = name;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 10_000);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Chưa tải được file, thử lại sau.");
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap gap-2">
        {(["de", "dap-an"] as const).map((part) => {
          const Icon = part === "de" ? Download : FileCheck2;
          return (
            <button
              key={part}
              type="button"
              data-testid={`de-thi-pdf-${part}`}
              disabled={busy !== null}
              onClick={() => void download(part)}
              className="btn btn-ghost disabled:opacity-60"
            >
              {busy === part ? <Loader2 className="h-4 w-4 animate-spin" /> : <Icon className="h-4 w-4" />}
              {busy === part ? "Đang tạo file…" : LABEL[part]}
            </button>
          );
        })}
      </div>
      {error && (
        <p role="alert" className="text-xs font-semibold text-rose-600">
          {error}
        </p>
      )}
    </div>
  );
}
