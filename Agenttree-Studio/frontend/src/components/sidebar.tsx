import { SantaHat } from "@/components/christmas/winter-art"
import { TechnologyArt } from "@/components/technology/technology-art"
import {
  Boxes,
  MessageCircle,
  Grid3X3,
  BrainCircuit,
  Menu,
  X,
  Gauge,
  KeyRound,
  LayoutTemplate,
  Network,
  PlaySquare,
  ScrollText,
  Settings,
  Sparkles,
  Wrench,
  Users,
  type LucideIcon,
} from "lucide-react"
import { useRef } from "react"
import { Link, NavLink, useLocation } from "react-router-dom"
import { useTranslation } from "react-i18next"

import { IntelligenceCore } from "@/components/intelligence-core"
import { cn } from "@/lib/utils"
import { useAuth } from "@/auth"
import type { Permission } from "@/lib/api"

interface NavItem {
  label: string
  href: string
  icon: LucideIcon
  permission?: Permission
  admin?: boolean
  badge?: string
}

interface NavGroup {
  label?: string
  items: NavItem[]
}

const navigation: NavGroup[] = [
  {
    label: "nav.workspace",
    items: [
      { label: "nav.dashboard", href: "/", icon: Grid3X3 },
      { label: "nav.chat", href: "/chat", icon: MessageCircle },
      { label: "refinement.teamLibrary", href: "/trees", icon: Network, permission: "manage_trees_agents" },
      { label: "nav.runs", href: "/executions", icon: PlaySquare, permission: "view_executions" },
      { label: "nav.apps", href: "/apps", icon: Boxes },
      { label: "nav.templates", href: "/templates", icon: LayoutTemplate, permission: "manage_trees_agents" },
      { label: "nav.learning", href: "/learning", icon: BrainCircuit, permission: "manage_trees_agents" },
    ],
  },
  {
    label: "nav.resources",
    items: [
      { label: "nav.tools", href: "/tools", icon: Wrench, permission: "manage_tools_mcp" },
      { label: "nav.secrets", href: "/secrets", icon: KeyRound, permission: "manage_secrets" },
    ],
  },
  {
    label: "refinement.infrastructure",
    items: [
      { label: "nav.providers", href: "/providers", icon: Sparkles, permission: "manage_providers_models" },
      { label: "nav.systemHealth", href: "/system-health", icon: Gauge, admin: true },
    ],
  },
  {
    label: "nav.administration",
    items: [
      { label: "nav.settings", href: "/settings", icon: Settings, admin: true },
      { label: "auth.users", href: "/users", icon: Users, admin: true },
      { label: "audit.title", href: "/security-events", icon: ScrollText, admin: true },
    ],
  },
]

function Logo({ subtitle }: { subtitle?: string }) {
  return (
    <div className="studio-logo">
      <div className="studio-logo-icon"><SantaHat />
        <IntelligenceCore variant="chat" size={28} active={false} />
      </div>
      <span className="studio-nav-text"><strong>AgentTree</strong><small>{subtitle ?? "Studio"}</small></span>
    </div>
  )
}

function NavigationLink({ item }: { item: NavItem }) {
  const { t } = useTranslation()
  const { pathname } = useLocation()
  const homeActive = item.href === "/" && ["/", "/dashboard", "/workspace"].includes(pathname)
  const Icon = item.icon
  return (
    <NavLink
      to={item.href}
      end={item.href === "/"}
      aria-current={homeActive ? "page" : undefined}
      aria-label={item.badge ? `${t(item.label)} · ${t(item.badge)}` : t(item.label)}
      className={({ isActive }) =>
        cn(
          "studio-nav-link orbit-nav-link",
          (isActive || homeActive)
            ? "studio-nav-active"
            : "",
        )
      }
    >
      <Icon aria-hidden="true" className="size-4 shrink-0" />
      <span className="studio-nav-text">{t(item.label)}</span>
      {item.badge ? <span className="studio-nav-note">{t(item.badge)}</span> : null}
    </NavLink>
  )
}

export function Sidebar({ expanded = false, onToggle }: { expanded?: boolean; onToggle?: () => void }) {
  const { t } = useTranslation()
  const { user, can } = useAuth()
  const switcher = useRef<HTMLButtonElement>(null)
  const visible = navigation
    .map(group => ({ ...group, items: group.items.filter(item => (!item.admin || user?.is_admin) && (!item.permission || can(item.permission))) }))
    .filter(group => group.items.length)
  const Trigger = expanded ? X : Menu
  const toggleLabel = t(expanded ? "refinement.collapseNavigation" : "refinement.expandNavigation")

  return (
    <nav aria-label={t("integrationPolish.navigation")} id="studio-navigation" className="approved-rail" data-expanded={expanded}
      onKeyDown={event => { if (expanded && event.key === "Escape") { onToggle?.(); switcher.current?.focus() } }}>
      <Link to="/" className="approved-brand orbit-brand" aria-label="AgentTree Studio"><Logo subtitle={t("app.tagline")} /><TechnologyArt kind="neural" location="sidebar-brand" className="tech-brand-field" ambient /></Link>
      <div className="approved-rail-links" id="studio-rail-links">
        {visible.map((group,index) => (
          <div className="approved-rail-group" key={group.label ?? index}>
            {group.label && <p>{t(group.label)}</p>}
            <div>{group.items.map(item => <NavigationLink key={item.href} item={item} />)}</div>
          </div>
        ))}
      </div>
      <TechnologyArt kind="circuit" location="sidebar-footer" className="tech-rail-mark" ambient />
      <button className="orbit-directory-button approved-rail-toggle" ref={switcher} type="button" aria-expanded={expanded}
        aria-label={toggleLabel} title={toggleLabel} aria-controls="studio-rail-links" onClick={onToggle}>
        <Trigger aria-hidden="true" className="size-4" /><span>{toggleLabel}</span>
      </button>
    </nav>
  )
}
