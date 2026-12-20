export function loadChatDraft(key: string | undefined) {
  try { return key ? sessionStorage.getItem(key) ?? "" : "" } catch { return "" }
}

export function saveChatDraft(key: string | undefined, value: string) {
  if (!key) return
  try {
    if (value) sessionStorage.setItem(key, value)
    else sessionStorage.removeItem(key)
  } catch { /* Keep the editor usable when storage is unavailable. */ }
}

export type ChatSubmission = { id: string; text: string; mode: string; session: string; files: string; share: boolean }

export function loadChatSubmission(key: string | undefined): ChatSubmission | null {
  try { return JSON.parse(loadChatDraft(key) || "null") } catch { return null }
}
