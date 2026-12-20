import { useTranslation } from "react-i18next"
import type { PartialDelivery } from "@/lib/api"

export function PartialDeliveryNotice({ delivery }: { delivery?: PartialDelivery | null }) {
  const { t } = useTranslation()
  return <aside className="my-3 rounded-md border border-warning/35 p-3 text-sm" role="status">
    <p className="font-semibold">{t("runtimeDelivery.partial")}</p>
    <p>{t("runtimeDelivery.incomplete")}</p>
    {delivery?.limitations && <p className="mt-1 whitespace-pre-wrap break-words">{delivery.limitations}</p>}
  </aside>
}
