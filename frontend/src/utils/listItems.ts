/**
 * Extract rows from any API list response.
 *
 * All list endpoints return the shared pagination envelope
 * `{ items, total, page, page_size, pages }`. Keeping the small array
 * fallback makes local mocks and older cached responses harmless.
 */
export function listItems<T = any>(data: any): T[] {
  if (Array.isArray(data)) return data as T[]
  if (data && Array.isArray(data.items)) return data.items as T[]
  return []
}
