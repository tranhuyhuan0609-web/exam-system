/**
 * Runtime mode guard for production builds.
 * When `NEXT_PUBLIC_ALLOW_DEMO_FALLBACK` is explicitly `"false"`, or when running in
 * `NODE_ENV === "production"` without `NEXT_PUBLIC_ALLOW_DEMO_FALLBACK === "true"`,
 * authenticated workspaces MUST NOT fall back to hardcoded `DEMO_*` payloads.
 */
export function isDemoFallbackAllowed(search?: string): boolean {
  if (process.env.NEXT_PUBLIC_ALLOW_DEMO_FALLBACK === "false") {
    return false;
  }
  if (process.env.NEXT_PUBLIC_ALLOW_DEMO_FALLBACK === "true") {
    return true;
  }
  if (process.env.NEXT_PUBLIC_ENABLE_DEMO_LOGIN === "1") {
    return true;
  }
  if (process.env.NODE_ENV === "production") {
    return false;
  }
  if (typeof search === "string" && search.includes("demo=0")) {
    return false;
  }
  return true;
}

