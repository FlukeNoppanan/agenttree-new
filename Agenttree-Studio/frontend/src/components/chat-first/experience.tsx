import { lazy, Suspense, useEffect, type ReactNode } from "react"

export const loadChatFirstLayout = () => import("./layout").then(m => ({ default: m.ChatFirstLayout }))
const ChatFirstLayout = lazy(loadChatFirstLayout)

export function useChatFirst() {
  return true
}

export function ProductExperience({ loading }: { loading: ReactNode }) {
  useEffect(() => {
    const root = document.documentElement
    root.dataset.experience = "chat-first"
  }, [])

  return <Suspense fallback={loading}>
    <ChatFirstLayout />
  </Suspense>
}
