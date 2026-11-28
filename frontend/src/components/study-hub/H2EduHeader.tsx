"use client";

import React, { useEffect, useState } from "react";
import { SiteHeader, type SiteSection } from "@/components/site/SiteHeader";
import type { UserTier } from "@/lib/ui-state-machine";
import { isDemoFallbackAllowed } from "@/lib/runtime-mode";

export interface H2EduHeaderProps {
  activeRoute?:
    | "hoc-lieu"
    | "lo-trinh"
    | "luyen-de"
    | "so-tay-cau-sai"
    | "tong-quan"
    | "flashcards"
    | "ngoai-ngu"
    | "dgnl"
    | "dai-hoc"
    | "goi-dich-vu"
    | "thong-bao"
    | "bao-mat"
    | null;
  userTier: UserTier;
  onTierChange?: (tier: UserTier) => void;
  showTierSwitcher?: boolean;
}

/** Which site menu a workspace page belongs to. */
const SECTION_OF: Record<NonNullable<H2EduHeaderProps["activeRoute"]>, SiteSection> = {
  "hoc-lieu": "hoc-lieu",
  "lo-trinh": "tong-quan",
  "luyen-de": "de-thi",
  "so-tay-cau-sai": "tong-quan",
  "tong-quan": "tong-quan",
  flashcards: "ngoai-ngu",
  "ngoai-ngu": "ngoai-ngu",
  dgnl: "dai-hoc",
  "dai-hoc": "dai-hoc",
  "goi-dich-vu": null,
  "thong-bao": null,
  "bao-mat": null,
};

/**
 * The workspace pages' header: the same site header as every other page (one look across the site), plus, in
 * dev/demo builds only, a strip to preview the page as a FREE or PRO learner. A real learner's tier comes from
 * their account; production never shows the switch.
 */
export function H2EduHeader({ activeRoute, userTier, onTierChange, showTierSwitcher = true }: H2EduHeaderProps) {
  const [devPreview, setDevPreview] = useState(false);
  useEffect(() => setDevPreview(isDemoFallbackAllowed(typeof window !== "undefined" ? window.location.search : "")), []);

  return (
    // `contents`: the wrapper adds no box, so the site header stays sticky against the page
    <div data-testid="h2edu-study-header" className="contents">
      <SiteHeader active={activeRoute ? SECTION_OF[activeRoute] : null} />
      {devPreview && showTierSwitcher && onTierChange && (
        <div className="border-b border-dashed border-amber-300 bg-amber-50 dark:border-amber-400/30 dark:bg-amber-400/5">
          <div className="container-x flex items-center justify-between gap-3 py-1.5 text-xs">
            <span className="font-semibold text-amber-900 dark:text-amber-200">
              Chế độ thử (chỉ bản dev): đang xem như gói <b data-testid="h2edu-tier-badge">{userTier}</b>
            </span>
            <button
              type="button"
              data-testid="toggle-tier-btn"
              onClick={() => onTierChange(userTier === "FREE" ? "STUDENT_PRO" : "FREE")}
              className="btn btn-amber btn-sm"
            >
              {userTier === "FREE" ? "Thử góc nhìn PRO" : "Về góc nhìn FREE"}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
