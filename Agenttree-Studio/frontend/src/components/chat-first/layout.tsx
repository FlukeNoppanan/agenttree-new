import {
  Activity,
  Archive,
  Bot,
  Ellipsis,
  MoreHorizontal,
  Network,
  PanelLeft,
  PanelRight,
  Pencil,
  Plus,
  Search,
  Settings,
  Trash2,
  UserRound,
  X,
} from "lucide-react"
import { Suspense, useCallback, useEffect, useMemo, useRef, useState, type CSSProperties, type KeyboardEvent as ReactKeyboardEvent, type MouseEvent as ReactMouseEvent, type ReactNode } from "react"
import { Link, NavLink, Outlet, useLocation, useNavigate } from "react-router-dom"
import { useTranslation } from "react-i18next"
import { useAuth } from "@/auth"
import { ChatHistoryDialog, type HistoryAction } from "@/components/chat-history-dialog"
import { Button } from "@/components/ui/button"
import { api, type ChatHistory } from "@/lib/api"
import { ChatFirstBridge, type ChatMenuControl, type SettingsTab, type TopBarModelControl } from "./context"
import { ChatFirstSkeleton } from "./loading-skeleton"
import { TopBarModelSelector } from "./model-selector"
import { SettingsHubDialog } from "./settings-hub-dialog"
import {
  SIDEBAR_DEFAULT_WIDTH,
  SIDEBAR_MIN_WIDTH,
  clampSidebarWidth,
  effectiveSidebarMax,
  readStoredSidebarWidth,
  snapSidebarWidth,
  stepSidebarSnap,
  writeStoredSidebarWidth,
} from "./sidebar-resize"
import "./tokens.css"

function formatShortChatTime(value: string, locale: string) {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ""
  const today = new Date()
  if (date.toDateString() === today.toDateString()) {
    return new Intl.DateTimeFormat(locale, { hour: "2-digit", minute: "2-digit" }).format(date)
  }
  return new Intl.DateTimeFormat(locale, { month: "short", day: "numeric" }).format(date)
}

function historyGroup(value: string, today = new Date()) {
  const date = new Date(value)
  const previous = new Date(today)
  previous.setDate(previous.getDate() - 1)
  return date.toDateString() === today.toDateString()
    ? "today"
    : date.toDateString() === previous.toDateString()
      ? "yesterday"
      : "earlier"
}

export function ChatFirstLayout() {
  const { t, i18n } = useTranslation()
  const { user, can } = useAuth()
  const location = useLocation()
  const navigate = useNavigate()
  const [compact, setCompact] = useState(false)
  const [viewportWidth, setViewportWidth] = useState<number>(() => (typeof window !== "undefined" ? window.innerWidth : 1440))
  const [sidebarWidth, setSidebarWidth] = useState<number>(() =>
    readStoredSidebarWidth(typeof window !== "undefined" ? window.innerWidth : undefined),
  )
  const [resizing, setResizing] = useState(false)
  const sidebarWidthRef = useRef(sidebarWidth)
  sidebarWidthRef.current = sidebarWidth
  const dragCleanupRef = useRef<(() => void) | null>(null)
  const maxSidebarWidth = effectiveSidebarMax(viewportWidth)

  const commitSidebarWidth = useCallback((nextWidth: number) => {
    const clamped = clampSidebarWidth(nextWidth, typeof window !== "undefined" ? window.innerWidth : undefined)
    sidebarWidthRef.current = clamped
    setSidebarWidth(clamped)
    writeStoredSidebarWidth(clamped, typeof window !== "undefined" ? window.innerWidth : undefined)
  }, [])

  const resetSidebarWidth = useCallback(() => {
    commitSidebarWidth(SIDEBAR_DEFAULT_WIDTH)
  }, [commitSidebarWidth])

  const startSidebarResize = useCallback((event: ReactMouseEvent<HTMLDivElement>) => {
    if (event.button !== 0 || compact) return
    event.preventDefault()
    dragCleanupRef.current?.()
    const startX = event.clientX
    const startWidth = sidebarWidthRef.current
    const prevUserSelect = document.body.style.userSelect
    const prevCursor = document.body.style.cursor
    document.body.style.userSelect = "none"
    document.body.style.cursor = "col-resize"
    setResizing(true)

    const onMove = (moveEvent: MouseEvent) => {
      const next = clampSidebarWidth(startWidth + (moveEvent.clientX - startX), window.innerWidth)
      sidebarWidthRef.current = next
      setSidebarWidth(next)
    }

    const cleanup = () => {
      window.removeEventListener("mousemove", onMove)
      window.removeEventListener("mouseup", onUp)
      document.body.style.userSelect = prevUserSelect
      document.body.style.cursor = prevCursor
      dragCleanupRef.current = null
      setResizing(false)
    }

    const onUp = () => {
      cleanup()
      const snapped = snapSidebarWidth(sidebarWidthRef.current, window.innerWidth)
      sidebarWidthRef.current = snapped
      setSidebarWidth(snapped)
      writeStoredSidebarWidth(snapped, window.innerWidth)
    }

    dragCleanupRef.current = cleanup
    window.addEventListener("mousemove", onMove)
    window.addEventListener("mouseup", onUp)
  }, [compact])

  const handleSidebarKeyDown = useCallback((event: ReactKeyboardEvent<HTMLDivElement>) => {
    const vw = typeof window !== "undefined" ? window.innerWidth : undefined
    if (event.key === "ArrowLeft") {
      event.preventDefault()
      commitSidebarWidth(stepSidebarSnap(sidebarWidthRef.current, -1, vw))
    } else if (event.key === "ArrowRight") {
      event.preventDefault()
      commitSidebarWidth(stepSidebarSnap(sidebarWidthRef.current, 1, vw))
    } else if (event.key === "Home") {
      event.preventDefault()
      commitSidebarWidth(SIDEBAR_MIN_WIDTH)
    } else if (event.key === "End") {
      event.preventDefault()
      commitSidebarWidth(effectiveSidebarMax(vw))
    } else if (event.key === "Enter" || event.key === " ") {
      event.preventDefault()
      resetSidebarWidth()
    }
  }, [commitSidebarWidth, resetSidebarWidth])

  useEffect(() => {
    const onResize = () => {
      const vw = window.innerWidth
      setViewportWidth(vw)
      setSidebarWidth(current => {
        const clamped = clampSidebarWidth(current, vw)
        sidebarWidthRef.current = clamped
        return clamped
      })
    }
    window.addEventListener("resize", onResize)
    return () => {
      window.removeEventListener("resize", onResize)
      dragCleanupRef.current?.()
    }
  }, [])
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [settingsTab, setSettingsTab] = useState<SettingsTab>("general")
  const [chatMenuOpen, setChatMenuOpen] = useState(false)
  const [modelControl, setModelControl] = useState<TopBarModelControl | null>(null)
  const [chatMenuControl, setChatMenuControl] = useState<ChatMenuControl | null>(null)
  const [topBarAction, setTopBarAction] = useState<ReactNode | null>(null)
  const [historyVersion, setHistoryVersion] = useState(0)
  const [history, setHistory] = useState<ChatHistory>({ items: [], next_offset: null })
  const [historyQuery, setHistoryQuery] = useState("")
  const [historyBusy, setHistoryBusy] = useState(false)
  const [historyError, setHistoryError] = useState(false)
  const [historyMenu, setHistoryMenu] = useState<string>()
  const [historyAction, setHistoryAction] = useState<HistoryAction>()

  const drawer = useRef<HTMLDialogElement>(null)
  const shell = useRef<HTMLDivElement>(null)
  const navigationToggle = useRef<HTMLButtonElement>(null)
  const searchInput = useRef<HTMLInputElement>(null)
  const chatMenuWrap = useRef<HTMLDivElement>(null)
  const historyRequest = useRef(0)
  const nextOffsetRef = useRef<number | null>(null)

  const chat = location.pathname === "/chat" || location.pathname === "/"
  const chatParams = new URLSearchParams(location.search)
  const activeSession = chat ? chatParams.get("session") : null
  const displayName = user?.display_name || user?.username || t("chatFirst.account")

  const bumpHistory = useCallback(() => {
    setHistoryVersion(value => value + 1)
  }, [])

  const loadSidebarHistory = useCallback(async (append = false, term = "") => {
    const offset = append ? nextOffsetRef.current : 0
    if (append && offset === null) return
    const request = ++historyRequest.current
    setHistoryBusy(true)
    setHistoryError(false)
    try {
      const result = await api.chatHistory(offset ?? 0, term.trim())
      if (request !== historyRequest.current || !result || !Array.isArray(result.items)) return
      nextOffsetRef.current = result.next_offset
      setHistory(previous => ({
        ...result,
        items: append
          ? [...new Map([...previous.items, ...result.items].map(item => [item.id, item])).values()]
          : [...new Map(result.items.map(item => [item.id, item])).values()],
      }))
    } catch {
      if (request === historyRequest.current) setHistoryError(true)
    } finally {
      if (request === historyRequest.current) setHistoryBusy(false)
    }
  }, [])

  useEffect(() => {
    nextOffsetRef.current = null
    const timer = setTimeout(() => {
      void loadSidebarHistory(false, historyQuery)
    }, historyQuery.trim() ? 180 : 0)
    return () => {
      clearTimeout(timer)
      historyRequest.current++
    }
  }, [historyQuery, historyVersion, activeSession, loadSidebarHistory])

  useEffect(() => {
    function shortcut(event: KeyboardEvent) {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault()
        if (window.matchMedia("(max-width: 800px)").matches) {
          if (!drawer.current?.open) drawer.current?.showModal()
        } else {
          setCompact(false)
        }
        requestAnimationFrame(() => searchInput.current?.focus())
      }
    }
    window.addEventListener("keydown", shortcut)
    return () => window.removeEventListener("keydown", shortcut)
  }, [])

  useEffect(() => {
    if (!chatMenuOpen) return
    function onPointerDown(event: PointerEvent) {
      if (!chatMenuWrap.current?.contains(event.target as Node)) setChatMenuOpen(false)
    }
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") setChatMenuOpen(false)
    }
    document.addEventListener("pointerdown", onPointerDown)
    document.addEventListener("keydown", onKeyDown)
    return () => {
      document.removeEventListener("pointerdown", onPointerDown)
      document.removeEventListener("keydown", onKeyDown)
    }
  }, [chatMenuOpen])

  useEffect(() => {
    if (drawer.current?.open) drawer.current.close()
    setHistoryMenu(undefined)
    setChatMenuOpen(false)
  }, [location.key])

  useEffect(() => {
    const viewport = window.visualViewport
    if (!viewport) return
    function sync() {
      if (!viewport || !shell.current) return
      if (viewport.scale < 1.01 && viewport.height < window.innerHeight - 40) {
        shell.current.style.setProperty("--cf-visible-height", `${viewport.height}px`)
      } else {
        shell.current.style.removeProperty("--cf-visible-height")
      }
    }
    viewport.addEventListener("resize", sync)
    sync()
    return () => viewport.removeEventListener("resize", sync)
  }, [])

  const openConversation = useCallback((id: string) => {
    setHistoryMenu(undefined)
    navigate(`/chat?session=${encodeURIComponent(id)}`)
    if (drawer.current?.open) drawer.current.close()
  }, [navigate])

  const onHistoryUpdated = useCallback((action: HistoryAction, title?: string) => {
    setHistoryAction(undefined)
    setHistoryMenu(undefined)
    const ids = new Set(action.items.map(item => item.id))
    if (action.kind === "rename" && title) {
      setHistory(previous => ({
        ...previous,
        items: previous.items.map(item => (ids.has(item.id) ? { ...item, title } : item)),
      }))
    } else {
      setHistory(previous => ({
        ...previous,
        items: previous.items.filter(item => !ids.has(item.id)),
      }))
      if (activeSession && ids.has(activeSession)) {
        navigate("/chat", { replace: true, state: { focusComposer: true } })
      }
    }
    bumpHistory()
  }, [activeSession, navigate, bumpHistory])

  const groupedHistory = useMemo(
    () =>
      (["today", "yesterday", "earlier"] as const)
        .map(group => [group, history.items.filter(item => historyGroup(item.updated_at) === group)] as const)
        .filter(([, items]) => items.length > 0),
    [history.items],
  )

  const openSettings = useCallback((tab: SettingsTab = "general") => {
    if (drawer.current?.open) drawer.current.close()
    setSettingsTab(tab)
    setSettingsOpen(true)
  }, [])

  const bridgeValue = useMemo(
    () => ({
      hasTopBarHost: true,
      modelControl,
      setModelControl,
      chatMenuControl,
      setChatMenuControl,
      historyVersion,
      bumpHistory,
      topBarAction,
      setTopBarAction,
      openSettings,
    }),
    [modelControl, chatMenuControl, historyVersion, bumpHistory, topBarAction, openSettings],
  )

  const showProviders = can("manage_providers_models")

  function renderSidebarContent(isDrawer: boolean) {
    return (
      <>
        <Link className="cf-new" to="/chat" state={{ focusComposer: true }}>
          <Plus size={16} aria-hidden="true" />
          <span>{t("workspace.newChat")}</span>
        </Link>

        <div className="cf-history-section" aria-label={t("chatUi.history")}>
          <div className="cf-history-head">
            <Link className="cf-history-title" to="/chat?panel=history">
              {t("chatFirst.conversations")}
            </Link>
          </div>
          <label className="cf-history-search">
            <Search size={14} aria-hidden="true" />
            <input
              ref={isDrawer ? undefined : searchInput}
              type="search"
              aria-label={t("chat612.search")}
              placeholder={t("chat612.search")}
              maxLength={120}
              value={historyQuery}
              onChange={event => setHistoryQuery(event.target.value)}
            />
          </label>

          <div className="cf-history-list" aria-busy={historyBusy}>
            {historyBusy && !history.items.length && (
              <p className="cf-history-state" role="status">{t("chatUi.historyLoading")}</p>
            )}
            {historyError && !history.items.length && (
              <p className="cf-history-state">
                <span>{t("chatUi.historyError")}</span>{" "}
                <button type="button" className="cf-history-retry" onClick={() => void loadSidebarHistory(false, historyQuery)}>
                  {t("workspace.retry")}
                </button>
              </p>
            )}
            {!historyBusy && !historyError && !history.items.length && (
              <p className="cf-history-state">
                {t(historyQuery.trim() ? "chat612.noMatches" : "chatUi.historyEmpty")}
              </p>
            )}

            {groupedHistory.map(([group, items]) => (
              <section key={group} className="cf-history-group">
                <h3>{t(`chat612.${group}`)}</h3>
                <ul>
                  {items.map(item => {
                    const isCurrent = item.id === activeSession
                    const menuOpen = historyMenu === item.id
                    return (
                      <li key={item.id} className="cf-history-row" data-current={isCurrent}>
                        <button
                          type="button"
                          className="cf-history-item"
                          aria-current={isCurrent ? "page" : undefined}
                          data-unavailable={!item.available ? "true" : undefined}
                          title={!item.available ? `${item.title} (${t("workspace.readOnlyBadge")})` : item.title}
                          onClick={() => openConversation(item.id)}
                        >
                          <span className="cf-history-item-title">{item.title}</span>
                          <small aria-hidden="true" className="cf-history-item-date">
                            {!item.available ? `${t("workspace.readOnlyBadge")} · ` : ""}
                            {formatShortChatTime(item.updated_at, i18n.language)}
                          </small>
                        </button>
                        <div className="cf-history-menu-wrap">
                          <button
                            type="button"
                            className="cf-history-more"
                            aria-label={t("conversation.actions", { title: item.title })}
                            aria-expanded={menuOpen}
                            onClick={() => setHistoryMenu(value => (value === item.id ? undefined : item.id))}
                            onKeyDown={event => {
                              if (event.key === "Escape") setHistoryMenu(undefined)
                            }}
                          >
                            <Ellipsis size={15} aria-hidden="true" />
                          </button>
                          {menuOpen && (
                            <div
                              className="cf-history-popover"
                              onKeyDown={event => {
                                if (event.key === "Escape") setHistoryMenu(undefined)
                              }}
                            >
                              <Button
                                size="sm"
                                variant="ghost"
                                onClick={() => {
                                  setHistoryMenu(undefined)
                                  setHistoryAction({ kind: "rename", items: [item] })
                                }}
                              >
                                {t("conversation.rename")}
                              </Button>
                              <Button
                                size="sm"
                                variant="ghost"
                                onClick={() => {
                                  setHistoryMenu(undefined)
                                  setHistoryAction({ kind: "delete", items: [item] })
                                }}
                              >
                                {t("conversation.delete")}
                              </Button>
                            </div>
                          )}
                        </div>
                      </li>
                    )
                  })}
                </ul>
              </section>
            ))}

            {history.next_offset !== null && (
              <button
                type="button"
                className="cf-history-load-more"
                disabled={historyBusy}
                onClick={() => void loadSidebarHistory(true, historyQuery)}
              >
                {t("chatUi.loadMore")}
              </button>
            )}
          </div>
        </div>

        <div className="cf-nav-footer">
          <div className="cf-nav-rule" />
          {can("manage_trees_agents") && (
            <NavLink className="cf-nav-item" to="/trees">
              <Bot size={16} aria-hidden="true" />
              <span>{t("chatFirst.multiAgentTeams")}</span>
            </NavLink>
          )}
          {can("view_executions") && (
            <NavLink className="cf-nav-item" to="/executions">
              <Activity size={16} aria-hidden="true" />
              <span>{t("nav.runs")}</span>
            </NavLink>
          )}
          {showProviders && (
            <NavLink className="cf-nav-item" to="/providers">
              <Network size={16} aria-hidden="true" />
              <span>{t("nav.providers")}</span>
            </NavLink>
          )}
          <div className="cf-rail-footer-bar">
            <button
              type="button"
              className="cf-profile-btn"
              aria-label={t("chatFirst.account")}
              title={displayName}
              aria-haspopup="dialog"
              aria-expanded={settingsOpen && settingsTab === "account"}
              onClick={() => openSettings("account")}
            >
              <span className="cf-profile-avatar" aria-hidden="true">
                <UserRound size={15} />
              </span>
              <span className="cf-profile-name">{displayName}</span>
            </button>
            <button
              type="button"
              className="cf-gear-btn"
              aria-label={t("nav.settings")}
              title={t("nav.settings")}
              aria-haspopup="dialog"
              aria-expanded={settingsOpen && settingsTab === "general"}
              onClick={() => openSettings("general")}
            >
              <Settings size={17} aria-hidden="true" />
            </button>
          </div>
        </div>
      </>
    )
  }

  return (
    <ChatFirstBridge.Provider value={bridgeValue}>
      <div
        ref={shell}
        className="cf-shell"
        data-compact={compact}
        data-chat={chat}
        data-resizing={resizing ? "true" : "false"}
        style={{ "--cf-sidebar-width": `${sidebarWidth}px` } as CSSProperties}
      >
        <a className="studio-skip" href="#studio-main">{t("phase4.skip")}</a>
        <aside className="cf-rail" aria-label={t("chatFirst.navigation")}>
          <Link to="/" className="cf-identity">
            <span aria-hidden="true" className="cf-brand"><Bot size={17} /></span>
            <span>AgentTree</span>
          </Link>
          <nav>{renderSidebarContent(false)}</nav>
          {!compact && (
            <div
              role="separator"
              tabIndex={0}
              aria-orientation="vertical"
              aria-label={t("chatFirst.resizeSidebar")}
              aria-valuemin={SIDEBAR_MIN_WIDTH}
              aria-valuemax={maxSidebarWidth}
              aria-valuenow={sidebarWidth}
              title={t("chatFirst.resizeSidebarHint")}
              className="cf-rail-resizer"
              data-resizing={resizing ? "true" : "false"}
              onMouseDown={startSidebarResize}
              onDoubleClick={resetSidebarWidth}
              onKeyDown={handleSidebarKeyDown}
            />
          )}
        </aside>

        <div className="cf-workspace">
          <header className="cf-bar">
            <button
              ref={navigationToggle}
              type="button"
              aria-label={t("chatFirst.navigation")}
              aria-controls="cf-drawer"
              aria-expanded={!compact}
              className="cf-icon"
              onClick={() => {
                if (window.matchMedia("(max-width: 800px)").matches) drawer.current?.showModal()
                else setCompact(value => !value)
              }}
            >
              <PanelLeft size={18} />
            </button>

            {chat && modelControl ? (
              <TopBarModelSelector control={modelControl} />
            ) : (
              <span className="cf-bar-title">{chat ? t("nav.chat") : "AgentTree"}</span>
            )}

            <div className="cf-bar-end">
              {compact && (
                <>
                  <button
                    type="button"
                    className="cf-icon"
                    aria-label={t("chatFirst.account")}
                    title={displayName}
                    aria-haspopup="dialog"
                    onClick={() => openSettings("account")}
                  >
                    <UserRound size={17} aria-hidden="true" />
                  </button>
                  <button
                    type="button"
                    className="cf-icon"
                    aria-label={t("nav.settings")}
                    title={t("nav.settings")}
                    aria-haspopup="dialog"
                    onClick={() => openSettings("general")}
                  >
                    <Settings size={17} aria-hidden="true" />
                  </button>
                </>
              )}

              {chat && (
                <div ref={chatMenuWrap} className="cf-chat-menu-wrap">
                  <button
                    type="button"
                    className="cf-icon"
                    aria-label={t("chatFirst.chatMenu")}
                    title={t("chatFirst.chatMenu")}
                    aria-haspopup="menu"
                    aria-expanded={chatMenuOpen}
                    onClick={() => setChatMenuOpen(open => !open)}
                  >
                    <MoreHorizontal size={18} aria-hidden="true" />
                  </button>
                  {chatMenuOpen && (
                    <div className="cf-chat-menu" role="menu" aria-label={t("chatFirst.chatMenu")}>
                      <button
                        type="button"
                        role="menuitem"
                        className="cf-chat-menu-item"
                        disabled={Boolean(chatMenuControl?.busy)}
                        onClick={() => {
                          setChatMenuOpen(false)
                          if (chatMenuControl) chatMenuControl.onNewChat()
                          else navigate("/chat", { state: { focusComposer: true } })
                        }}
                      >
                        <Plus size={15} aria-hidden="true" />
                        <span>{t("workspace.newChat")}</span>
                      </button>

                      {chatMenuControl?.hasInspector && (
                        <button
                          type="button"
                          role="menuitem"
                          className="cf-chat-menu-item"
                          onClick={() => {
                            setChatMenuOpen(false)
                            chatMenuControl.onToggleInspector()
                          }}
                        >
                          <PanelRight size={15} aria-hidden="true" />
                          <span>{t("chatFirst.inspector")}</span>
                        </button>
                      )}

                      {chatMenuControl?.sessionItem && (
                        <>
                          <div className="cf-chat-menu-sep" />
                          <button
                            type="button"
                            role="menuitem"
                            className="cf-chat-menu-item"
                            disabled={chatMenuControl.busy}
                            onClick={() => {
                              setChatMenuOpen(false)
                              setHistoryAction({ kind: "rename", items: [chatMenuControl.sessionItem!] })
                            }}
                          >
                            <Pencil size={15} aria-hidden="true" />
                            <span>{t("conversation.rename")}</span>
                          </button>
                          <button
                            type="button"
                            role="menuitem"
                            className="cf-chat-menu-item"
                            disabled={chatMenuControl.busy}
                            onClick={() => {
                              setChatMenuOpen(false)
                              chatMenuControl.onArchive(chatMenuControl.sessionItem!.id)
                            }}
                          >
                            <Archive size={15} aria-hidden="true" />
                            <span>{t("chatFirst.archive")}</span>
                          </button>
                          <button
                            type="button"
                            role="menuitem"
                            className="cf-chat-menu-item cf-chat-menu-danger"
                            disabled={chatMenuControl.busy}
                            onClick={() => {
                              setChatMenuOpen(false)
                              setHistoryAction({ kind: "delete", items: [chatMenuControl.sessionItem!] })
                            }}
                          >
                            <Trash2 size={15} aria-hidden="true" />
                            <span>{t("conversation.delete")}</span>
                          </button>
                        </>
                      )}
                    </div>
                  )}
                </div>
              )}
            </div>
          </header>

          <main id="studio-main" className="cf-main" tabIndex={-1}>
            <Suspense fallback={<ChatFirstSkeleton />}>
              <Outlet />
            </Suspense>
          </main>
        </div>

        <dialog
          id="cf-drawer"
          ref={drawer}
          className="cf-drawer"
          aria-label={t("chatFirst.navigation")}
          onClose={() => navigationToggle.current?.focus()}
          onKeyDown={event => {
            if (event.key === "Escape") {
              event.preventDefault()
              drawer.current?.close()
            }
          }}
        >
          <div className="cf-drawer-head">
            <span className="cf-identity">AgentTree</span>
            <button type="button" className="cf-icon" aria-label={t("common.close")} onClick={() => drawer.current?.close()}>
              <X size={20} />
            </button>
          </div>
          <nav>{renderSidebarContent(true)}</nav>
        </dialog>

        <SettingsHubDialog
          open={settingsOpen}
          tab={settingsTab}
          onTabChange={setSettingsTab}
          onOpenChange={setSettingsOpen}
        />

        {historyAction && (
          <ChatHistoryDialog
            action={historyAction}
            updated={onHistoryUpdated}
            openConversation={openConversation}
            close={() => setHistoryAction(undefined)}
          />
        )}
      </div>
    </ChatFirstBridge.Provider>
  )
}
