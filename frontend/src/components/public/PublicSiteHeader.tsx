import React from "react";
import { SiteHeader, type SiteSection } from "@/components/site/SiteHeader";

export interface PublicSiteHeaderProps {
  /** The section the page belongs to (highlighted in the navigation). */
  active?: SiteSection;
  /** The query to show in the search box (the search page passes its own). */
  query?: string;
}

/** The header of the public pages: now the H2Edu design's `SiteHeader` (kept under this name for the pages that
 * import it). */
export function PublicSiteHeader({ active = null, query = "" }: PublicSiteHeaderProps) {
  return <SiteHeader active={active} query={query} />;
}
