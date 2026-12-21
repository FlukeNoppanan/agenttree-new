import { createContext, lazy, Suspense, useContext, useEffect, type ReactNode } from "react"
import { useLocation } from "react-router-dom"
import { useAuth } from "@/auth"

const LegacyLayout = lazy(() => import("@/components/app-layout").then(m => ({ default: m.AppLayout })))
export const loadChatFirstLayout = () => import("./layout").then(m => ({ default: m.ChatFirstLayout }))
const ChatFirstLayout = lazy(loadChatFirstLayout)
const Preview = createContext(false)

export function useChatFirst() {
  return useContext(Preview)
}

export function ProductExperience({ loading }: { loading: ReactNode }) {
  const { user } = useAuth()
  const { pathname, search } = useLocation()
  const requested = new URLSearchParams(search).get("layout")
  const preferenceKey = user ? `agenttree.experience.${user.id}` : undefined
  let stored: string | null = null
  try { if (preferenceKey) stored = localStorage.getItem(preferenceKey) } catch { /* Optional storage. */ }
  useEffect(() => {
    if (preferenceKey && (requested === "chat-first" || requested === "legacy")) {
      try { localStorage.setItem(preferenceKey, requested) } catch { /* The URL still selects the layout. */ }
    }
  }, [preferenceKey, requested])
  const legacyEntry = pathname === "/workspace"
  const preview = requested === "chat-first" || (requested !== "legacy" && stored !== "legacy" && !legacyEntry)
  useEffect(() => {
    const root = document.documentElement
    root.dataset.experience = preview ? "chat-first" : "legacy"
    return () => { delete root.dataset.experience }
  }, [preview])
  return <Preview.Provider value={preview}><Suspense fallback={loading}>
    {preview ? <ChatFirstLayout /> : <LegacyLayout />}
  </Suspense></Preview.Provider>
}
