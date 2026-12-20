// Node with fetch. Pass the conversation ID and an optional saved cursor.
const [conversation, savedCursor = "0"] = process.argv.slice(2)
const token = process.env.AGENTTREE_API_KEY
const base = (process.env.AGENTTREE_URL ?? "http://localhost:5173").replace(/\/$/, "")
if (!conversation || !token || !/^\d+$/.test(savedCursor)) {
  throw new Error("Set AGENTTREE_API_KEY and pass the conversation ID and optional numeric cursor")
}

const response = await fetch(
  `${base}/api/public/v3/conversations/${encodeURIComponent(conversation)}/stream`,
  { headers: { Authorization: `Bearer ${token}`, "Last-Event-ID": savedCursor } },
)
if (!response.ok || !response.body) {
  const body = await response.json().catch(() => ({}))
  throw new Error(`HTTP ${response.status} ${body.error?.code ?? ""} ${body.error?.request_id ?? ""}`)
}

let buffer = ""
let cursor = BigInt(savedCursor)
const decoder = new TextDecoder()
for await (const chunk of response.body) {
  buffer += decoder.decode(chunk, { stream: true })
  let end
  while ((end = buffer.indexOf("\n\n")) >= 0) {
    const frame = buffer.slice(0, end)
    buffer = buffer.slice(end + 2)
    const rawId = frame.split("\n").find(line => line.startsWith("id: "))?.slice(4)
    const data = frame.split("\n").find(line => line.startsWith("data: "))?.slice(6)
    if (!rawId || !data || BigInt(rawId) <= cursor) continue
    console.log(data)
    cursor = BigInt(rawId)
  }
}
console.error(`Reconnect with cursor ${cursor}`)
