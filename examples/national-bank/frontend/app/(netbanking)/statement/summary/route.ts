import type { Statement } from "@/lib/types"
import { read, VnbError } from "@/lib/vnb"

// Same filters as the statement page and the CSV download; anything else is ignored.
const FIELDS = ["account_id", "from_date", "to_date", "last_n", "direction", "query", "min_amount", "max_amount"] as const
const DATE = /^\d{4}-\d{2}-\d{2}$/
const ACCOUNT = /^(SB|CA)-\d{1,3}$/
const INTEGER = /^\d{1,9}$/

/**
 * Count and totals of the statement lines for these filters (no lines). SHOW_STATEMENT returns it to the
 * assistant, so it can give the headline number of what it just opened.
 */
export async function GET(request: Request) {
  const params = new URL(request.url).searchParams
  const query: Record<string, string> = { limit: "200" }
  for (const key of FIELDS) {
    const value = params.get(key)?.trim()
    if (!value) continue
    const ok =
      key === "account_id" ? ACCOUNT.test(value.toUpperCase())
      : key === "from_date" || key === "to_date" ? DATE.test(value)
      : key === "last_n" || key === "min_amount" || key === "max_amount" ? INTEGER.test(value)
      : key === "direction" ? value === "debit" || value === "credit"
      : value.length <= 60 // query: words in the narration
    if (!ok) return Response.json({ error: `invalid ${key}` }, { status: 400 })
    query[key] = key === "account_id" ? value.toUpperCase() : value
  }
  try {
    const s = await read<Statement>("get_account_statement", query)
    return Response.json({ from_date: s.from_date, to_date: s.to_date, count: s.count, total_debits: s.total_debits, total_credits: s.total_credits })
  } catch (e) {
    const status = e instanceof VnbError ? e.status : 500
    return Response.json({ error: e instanceof Error ? e.message : "statement unavailable" }, { status })
  }
}
