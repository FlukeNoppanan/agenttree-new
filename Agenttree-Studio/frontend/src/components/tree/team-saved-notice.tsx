import { useState } from "react"
import { useTranslation } from "react-i18next"
import { MotionCheck } from "@/components/motion/motion-feedback"
import { TechnologyArt } from "@/components/technology/technology-art"
import { Button } from "@/components/ui/button"

export interface TeamSavedResult { id: string; name: string; status: "draft" | "ready" }

export function TeamSavedNotice({ result }: { result: TeamSavedResult }) {
  const { t } = useTranslation()
  const [visible, setVisible] = useState(true)
  if (!visible) return null
  return <div className="team-save-confirmed">
    <TechnologyArt kind={result.status === "ready" ? "neural" : "archive"} location="team-save-confirmed" />
    <p role="status"><MotionCheck />{t(result.status === "ready" ? "teamSave.readySuccess" : "teamSave.draftSuccess", { name: result.name })}</p>
    <Button type="button" size="sm" variant="ghost" onClick={() => setVisible(false)}>{t("common.close")}</Button>
  </div>
}
