import { createContext, useContext, type ReactNode } from "react"
import type { AssistantModels } from "@/lib/api"

export type SettingsTab =
  | "general"
  | "account"
  | "secrets"
  | "tools"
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

export type ChatFirstBridgeValue = {
  hasTopBarHost: boolean
  modelControl: TopBarModelControl | null
  setModelControl: (control: TopBarModelControl | null) => void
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
  historyVersion: 0,
  bumpHistory: noop,
  topBarAction: null,
  setTopBarAction: noop,
  openSettings: noop,
})

export function useChatFirstBridge() {
  return useContext(ChatFirstBridge)
}
