import type { MetadataRoute } from "next";
import { sitemapShard, sitemapShardIds } from "@/lib/sitemap-shards";

/** Sitemap shards (/sitemap/<id>.xml, at most 5 000 URLs each): see `@/lib/sitemap-shards`. */
export async function generateSitemaps(): Promise<{ id: number }[]> {
  return (await sitemapShardIds()).map((id) => ({ id }));
}

export default async function sitemap({ id }: { id: number }): Promise<MetadataRoute.Sitemap> {
  return sitemapShard(Number(id));
}
