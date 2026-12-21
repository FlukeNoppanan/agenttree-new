import { TeamSavedNotice, type TeamSavedResult } from "@/components/tree/team-saved-notice"
import "./user-workspace.css"
import { Suspense, useRef, useState } from "react"
import { useTranslation } from "react-i18next"
import { useAuth } from "@/auth"
import { TechnologyArt, technologyForPath } from "@/components/technology/technology-art"
import { Link, Outlet, useLocation } from "react-router-dom"

import { WelcomeDialog } from "@/components/welcome-dialog"
import { Sidebar } from "@/components/sidebar"
import { FloatingAssistants } from "@/components/floating-assistants"
import { RouteLoading, RouteMotion } from "@/components/motion/route-motion"
import { WinterPageAccent, winterScene } from "@/components/christmas/winter-art"
import { WinterEnvironment } from "@/components/christmas/winter-environment"
import { AppTopbar } from "@/components/app-topbar"

export function AppLayout() {
  const { t } = useTranslation()
  const { user } = useAuth()
  const { pathname, state, key } = useLocation()
  const saved = (state as { teamSaved?: TeamSavedResult } | null)?.teamSaved
  const content = useRef<HTMLElement>(null)
  const [directoryOpen, setDirectoryOpen] = useState(false)
  const toggleDirectory = () => setDirectoryOpen(open => !open)
  const technology = technologyForPath(pathname)
  const scene = winterScene(pathname)
  const workspace = pathname === "/chat" ? "chat"
    : /\/(visual|build|playground)$/.test(pathname) || /^\/trees\/(?!new$)[^/]+$/.test(pathname) ? "canvas" : "standard"

  return <>
    <WinterEnvironment />
    <div className="studio-shell orbit-shell approved-shell min-h-screen" data-expanded={directoryOpen}>
      <a href="#studio-main" className="studio-skip">{t("phase4.skip")}</a>
      <Sidebar expanded={directoryOpen} onToggle={toggleDirectory} />
      <div className="approved-workspace">
        <AppTopbar menuOpen={directoryOpen} onMenu={toggleDirectory} />
      {user?.is_admin && <WelcomeDialog />}
      <main ref={content} id="studio-main" tabIndex={-1} data-workspace={workspace} data-winter-scene={scene} className="studio-main orbit-main mx-auto w-full min-w-0">
        <div className="tech-main-environment" data-tech-section={technology} aria-hidden="true">
          <TechnologyArt key={technology} kind={technology} location="workspace-environment" seed={pathname} ambient />
        </div>
        <WinterPageAccent scene={scene} />
        {saved && <TeamSavedNotice key={key} result={saved} />}
        {user?.is_primary_admin && user.username.toLowerCase() === "admin" && (
          <div role="status" className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-amber-500/40 bg-amber-500/10 px-4 py-3 text-xs text-amber-950 dark:text-amber-100">
            <div className="space-y-0.5">
              <p className="font-medium">{t("auth.defaultAdminWarningTh")}</p>
              <p className="opacity-90">{t("auth.defaultAdminWarningEn")}</p>
            </div>
            <Link to="/users" className="shrink-0 rounded-md border border-amber-500/50 bg-amber-500/20 px-3 py-1.5 font-medium hover:bg-amber-500/30">
              {t("auth.manageUsersCta")}
            </Link>
          </div>
        )}
        <Suspense fallback={<RouteLoading scene={scene} />}>
          <Outlet />
          <RouteMotion pathname={pathname} content={content} />
        </Suspense>
      </main>
      </div>
      {workspace !== "chat" && <FloatingAssistants />}
    </div>
  </>
}
