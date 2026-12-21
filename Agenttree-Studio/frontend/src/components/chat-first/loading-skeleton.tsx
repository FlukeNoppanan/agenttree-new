import { useTranslation } from "react-i18next"

export function ChatFirstSkeleton({ compact = false }: { compact?: boolean }) {
  const { t } = useTranslation()
  return (
    <div className="cf-skeleton-panel" data-compact={compact} role="status" aria-live="polite">
      <span className="sr-only">{t("common.loading")}</span>
      <div className="cf-shimmer cf-skeleton-title" aria-hidden="true" />
      <div className="cf-shimmer cf-skeleton-sub" aria-hidden="true" />
      <div className="cf-skeleton-cards" aria-hidden="true">
        <div className="cf-shimmer cf-skeleton-card" />
        <div className="cf-shimmer cf-skeleton-card" />
        {!compact && <div className="cf-shimmer cf-skeleton-card" />}
      </div>
    </div>
  )
}
