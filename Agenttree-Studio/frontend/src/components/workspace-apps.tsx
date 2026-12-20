import { TechnologyArt } from "@/components/technology/technology-art"
import { MessageCircle, Terminal, FlaskConical, ArrowUpRight, Download, Grid3X3 } from "lucide-react"
import { Link } from "react-router-dom"
import { useTranslation } from "react-i18next"
import { Dialog, DialogContent, DialogTitle, DialogDescription } from "@/components/ui/dialog"
import { useState } from "react"
export function WorkspaceApps({download}: {download?: string | null}) {
 const {t} = useTranslation()
 return <div className="user-app-grid">
  <article className="user-app-card tech-section tech-interactive"><TechnologyArt kind="circuit" location="apps-cli" className="tech-corner" /><span className="user-app-icon cli"><Terminal /></span><span className="user-app-state">{t("workspace.pythonApp")}</span><h3>AgentTree CLI</h3><p>{t("workspace.cliDescription")}</p>{download ? <a className="user-app-action" href={download}>{t("workspace.download")}<Download className="size-4" /></a> : <Link className="user-app-action" to="/apps">{t("workspace.viewApps")}<ArrowUpRight className="size-4" /></Link>}</article>
  <article className="user-app-card tech-section tech-interactive"><TechnologyArt kind="layers" location="apps-case-studies" className="tech-corner" /><span className="user-app-icon cases"><FlaskConical /></span><span className="user-app-state">{t("workspace.comingSoon")}</span><h3>Case Study Apps</h3><p>{t("workspace.caseDescription")}</p><span className="user-app-pending">{t("workspace.preparing")}</span></article>
 </div>
}
export function AppLauncher() {
 const [open,setOpen] = useState(false); const {t} = useTranslation()
 return <><button type="button" className="grid size-9 place-items-center rounded-lg hover:bg-accent" aria-label={t("workspace.launcher")} onClick={() => setOpen(true)}><Grid3X3 className="size-5" /></button><Dialog open={open} onOpenChange={setOpen}><DialogContent className="max-w-lg"><DialogTitle>{t("workspace.appsTitle")}</DialogTitle><DialogDescription>{t("workspace.appsSubtitle")}</DialogDescription><div className="user-launcher" onClick={event => { if ((event.target as HTMLElement).closest("a")) setOpen(false) }}><Link to="/workspace"><Grid3X3 />Workspace</Link><Link to="/apps"><Terminal />AgentTree CLI</Link><Link to="/apps"><FlaskConical />Case Study Apps</Link></div></DialogContent></Dialog></>
}
