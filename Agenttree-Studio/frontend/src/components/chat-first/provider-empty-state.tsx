import { ArrowUpRight, PlugZap, RefreshCw } from "lucide-react"
import { Link } from "react-router-dom"
import { useTranslation } from "react-i18next"
import { Button } from "@/components/ui/button"

export function ProviderEmptyState({
  canConfigure,
  busy = false,
  onRetry,
}: {
  canConfigure: boolean
  busy?: boolean
  onRetry: () => void
}) {
  const { t } = useTranslation()

  return (
    <section className="cf-provider-empty" aria-label={t("chatFirst.emptyProviderTitle")}>
      <div className="cf-provider-empty-card">
        <div className="cf-provider-empty-icon" aria-hidden="true">
          <PlugZap size={24} />
        </div>
        <h1>{t("chatFirst.emptyProviderTitle")}</h1>
        <p>{t("chatFirst.emptyProviderBody")}</p>
        <div className="cf-provider-empty-actions">
          {canConfigure ? (
            <Link to="/providers" className="cf-provider-empty-cta">
              {t("chatFirst.connectProviderCta")}
              <ArrowUpRight size={15} aria-hidden="true" />
            </Link>
          ) : (
            <p className="cf-provider-empty-note">{t("chatFirst.emptyProviderAdminHint")}</p>
          )}
          <Button type="button" variant="outline" size="sm" disabled={busy} onClick={onRetry}>
            <RefreshCw size={14} aria-hidden="true" />
            {t("chatFirst.checkAgain")}
          </Button>
        </div>
      </div>
    </section>
  )
}
