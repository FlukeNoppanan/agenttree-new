import { AlertTriangle, ArrowLeft, RotateCcw } from "lucide-react"
import { useTranslation } from "react-i18next"
import { Link } from "react-router-dom"

import { IntelligenceCore } from "@/components/intelligence-core"
import { Button } from "@/components/ui/button"

export function RouteError({ onRetry = () => window.location.reload() }: { onRetry?: () => void }) {
  const { t } = useTranslation()
  return <main className="orbit-error-shell grid min-h-screen place-items-center px-4 py-12">
    <div className="orbit-error-panel w-full max-w-3xl">
      <div className="orbit-error-art"><IntelligenceCore variant="completion" size={160} active={false} /></div><div className="orbit-error-copy">
      <span className="flex items-center gap-2 text-destructive"><AlertTriangle className="size-5" aria-hidden="true" />AgentTree Studio</span>
      <h1 className="mt-5 text-3xl font-semibold tracking-tight">{t("errorBoundary.title")}</h1>
      <p className="mt-2 text-muted-foreground">{t("errorBoundary.description")}</p>
      <div className="mt-7 flex flex-wrap gap-3"><Button onClick={onRetry}><RotateCcw className="size-4" />{t("errorBoundary.tryAgain")}</Button><Button variant="outline" asChild><Link to="/"><ArrowLeft className="size-4" />{t("errorBoundary.dashboard")}</Link></Button></div>
    </div></div>
  </main>
}
