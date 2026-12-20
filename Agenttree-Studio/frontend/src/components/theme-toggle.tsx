import { Moon, Palette, Snowflake, Sun } from "lucide-react"
import { useTranslation } from "react-i18next"
import { useId } from "react"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog"
import { isChristmas, isDark, qualityLevels, setAppearance, snowLevels, themes, useAppearance } from "@/components/christmas/appearance"

export { applyInitialTheme } from "@/components/christmas/appearance"

export function ThemeToggle() {
  const { t } = useTranslation()
  const theme = useAppearance("theme")
  const snow = useAppearance("snow")
  const quality = useAppearance("quality")
  const id = useId()
  const dark = isDark(theme)
  const direction = dark ? "light" : "dark"
  const className = "rounded-md border border-border/70 bg-card/45 text-muted-foreground"

  return (
    <div className="appearance-controls">
      {!isChristmas(theme) && <Button variant="ghost" size="icon" className={`${className} appearance-brightness`} onClick={() => setAppearance("theme", direction)}
        aria-label={t(`revision.theme.${direction}`)} title={t(`revision.theme.${direction}`)}>
        {dark ? <Sun key="dark" className="motion-theme-icon size-4" /> : <Moon key="light" className="motion-theme-icon size-4" />}
      </Button>}
      <Dialog>
        <DialogTrigger asChild>
          <Button variant="ghost" size="icon" className={className} aria-label={t("christmas.appearance")} title={t("christmas.appearance")}>
            {isChristmas(theme) ? <Snowflake className="size-4" aria-hidden="true" /> : <Palette className="size-4" aria-hidden="true" />}
          </Button>
        </DialogTrigger>
        <DialogContent className="appearance-dialog" aria-describedby={undefined}>
          <DialogHeader><DialogTitle>{t("christmas.appearance")}</DialogTitle></DialogHeader>
          <fieldset className="appearance-options">
            <legend>{t("christmas.theme")}</legend>
            {themes.map(choice => <label key={choice} className="appearance-choice" data-choice={choice}>
              <input type="radio" name={id} checked={theme === choice} onChange={() => setAppearance("theme", choice)} />
              <span aria-hidden="true" className="appearance-swatch"><i /><i /></span>
              <span>{t(`christmas.themes.${choice}`)}</span>
            </label>)}
          </fieldset>
          {isChristmas(theme) && <div className="appearance-selects">
            <label>{t("christmas.snow")}<select value={snow} onChange={event => {
              const value = snowLevels.find(option => option === event.target.value)
              if (value) setAppearance("snow", value)
            }}>{snowLevels.map(option => <option key={option} value={option}>{t(`christmas.levels.${option}`)}</option>)}</select></label>
            <label>{t("christmas.animations")}<select value={quality} onChange={event => {
              const value = qualityLevels.find(option => option === event.target.value)
              if (value) setAppearance("quality", value)
            }}>{qualityLevels.map(option => <option key={option} value={option}>{t(`christmas.levels.${option}`)}</option>)}</select></label>
          </div>}
        </DialogContent>
      </Dialog>
    </div>
  )
}
