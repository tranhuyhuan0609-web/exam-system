import type { MetadataRoute } from "next";
import { resolveSiteUrl } from "@/lib/public-seo";

export default function robots(): MetadataRoute.Robots {
  const siteUrl = resolveSiteUrl();

  return {
    rules: [
      {
        userAgent: "*",
        allow: ["/", "/hoc-lieu/", "/cau-hoi/"],
        disallow: [
          "/studio/",
          "/admin/",
          "/api/",
          // signed-in workspaces and per-learner pages: nothing to index, and no crawl budget to spend there
          "/phong-thi/",
          "/ket-qua/",
          "/luyen-de/",
          "/so-tay-cau-sai/",
          "/teacher/",
          "/dang-nhap",
          "/lop-hoc/",
        ],
      },
    ],
    sitemap: `${siteUrl}/sitemap.xml`,
  };
}
