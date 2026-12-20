import { useEffect, useState } from "react"
import { useTranslation } from "react-i18next"
import { Label } from "@/components/ui/label"
import { Select } from "@/components/ui/select"
import { motionLevels, readMotionPreference, setMotionPreference, subscribeToMotion, type MotionLevel } from "./preferences"

export function MotionPreference() {
  const { t } = useTranslation()
  const [level, setLevel] = useState<MotionLevel>(() =>
    motionLevels.find(value => value === document.documentElement.dataset.motion) ?? readMotionPreference())
  useEffect(() => subscribeToMotion(() => {
    setLevel(motionLevels.find(value => value === document.documentElement.dataset.motion) ?? readMotionPreference())
  }), [])

  return <section className="flex flex-wrap items-center justify-between gap-3 border-t border-border py-4">
    <div><Label htmlFor="motion-level">{t("motion.preference")}</Label>
      <p id="motion-level-help" className="text-xs text-muted-foreground">{t("motion.preferenceHelp")}</p>
    </div>
    <Select id="motion-level" aria-describedby="motion-level-help" className="w-auto" value={level}
      onChange={event => setMotionPreference(event.target.value as MotionLevel)}>
      {motionLevels.map(value => <option key={value} value={value}>{t(`motion.${value}`)}</option>)}
    </Select>
  </section>
}
