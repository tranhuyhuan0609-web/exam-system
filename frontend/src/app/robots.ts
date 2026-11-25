import type { MetadataRoute } from "next";
import { sitemapShardIds } from "@/lib/sitemap-shards";
import { resolveSiteUrl } from "@/lib/public-seo";

export default async function robots(): Promise<MetadataRoute.Robots> {
  const siteUrl = resolveSiteUrl();
  // `generateSitemaps` produces /sitemap/<id>.xml shards and no index file: every shard is listed here
  const shards = await sitemapShardIds();

  return {
    rules: [
      {
        userAgent: "*",
        allow: ["/", "/hoc-lieu/", "/cau-hoi/", "/de-thi"],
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
          "/tim-kiem",
        ],
      },
    ],
    sitemap: shards.map((id) => `${siteUrl}/sitemap/${id}.xml`),
  };
}
