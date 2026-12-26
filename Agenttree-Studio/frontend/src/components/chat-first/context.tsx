import { createContext, useContext, type ReactNode } from "react"
import type { AssistantModels, ChatHistoryItem } from "@/lib/api"

export type SettingsTab =
  | "general"
  | "account"
  | "secrets"
  | "tools"
  | "templates"
  | "learning"
  | "runtime"
  | "users"
  | "systemHealth"
  | "securityEvents"

export type TopBarModelControl = {
  models: AssistantModels | null
  value: string
  busy: boolean
  error: boolean
  localOnly: boolean
  canConfigureProviders: boolean
  onSelect: (modelId: string) => void
  onSaveDefault: () => void
  onRetry: () => void
}

export type ChatMenuControl = {
  sessionItem: ChatHistoryItem | null
  hasInspector: boolean
  inspectorOpen: boolean
  busy: boolean
  onToggleInspector: () => void
  onNewChat: () => void
  onArchive: (sessionId: string) => void
}

export type ChatFirstBridgeValue = {
  hasTopBarHost: boolean
  modelControl: TopBarModelControl | null
  setModelControl: (control: TopBarModelControl | null) => void
  chatMenuControl: ChatMenuControl | null
  setChatMenuControl: (control: ChatMenuControl | null) => void
  historyVersion: number
  bumpHistory: () => void
  topBarAction: ReactNode | null
  setTopBarAction: (action: ReactNode | null) => void
  openSettings: (tab?: SettingsTab) => void
}

const noop = () => {}

export const ChatFirstBridge = createContext<ChatFirstBridgeValue>({
  hasTopBarHost: false,
  modelControl: null,
  setModelControl: noop,
  chatMenuControl: null,
  setChatMenuControl: noop,
  historyVersion: 0,
  bumpHistory: noop,
  topBarAction: null,
  setTopBarAction: noop,
  openSettings: noop,
})

export function useChatFirstBridge() {
  return useContext(ChatFirstBridge)
}
