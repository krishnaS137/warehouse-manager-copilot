/**
 * Shared HTTP client for the Warehouse Manager Copilot FastAPI endpoints.
 * Safely parses JSON responses and surfaces structured backend error details.
 */
export async function api(path, opts = {}) {
  const { headers: customHeaders, ...rest } = opts;
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json", ...customHeaders },
    ...rest,
  });

  const rawText = await res.text();
  let data = null;
  if (rawText) {
    try {
      data = JSON.parse(rawText);
    } catch {
      data = null;
    }
  }

  if (!res.ok) {
    const detail = data?.detail;
    const msg =
      (typeof detail === "object" && detail?.reason) ||
      (typeof detail === "string" && detail) ||
      `Request failed (${res.status})`;
    throw new Error(msg);
  }

  return data ?? {};
}
