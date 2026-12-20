import i18n from "i18next"
import { initReactI18next } from "react-i18next"

export const LANGUAGE_STORAGE_KEY = "agenttree-studio-language"
let saved: string | null = null
try { saved = window.localStorage.getItem(LANGUAGE_STORAGE_KEY) } catch { /* Fall back to English. */ }
const initialLanguage = saved === "th" || saved === "en" ? saved : "en"

const dictionaries = {
  en: () => import("@/locales/en/translation.json"),
  th: () => import("@/locales/th/translation.json"),
}

export const translationsReady = i18n.use({
  type: "backend",
  read(language: "en" | "th", _namespace: string, done: (error: Error | null, data: object | false) => void) {
    const dictionary = dictionaries[language]
    if (!dictionary) { done(null, false); return }
    void dictionary().then(module => done(null, module.default), error => done(error, false))
  },
}).use(initReactI18next).init({
  lng: initialLanguage,
  supportedLngs: ["en", "th"],
  load: "languageOnly",
  fallbackLng: "en",
  interpolation: { escapeValue: false },
})

i18n.on("languageChanged", (language) => {
  const normalized = language.startsWith("th") ? "th" : "en"
  try { window.localStorage.setItem(LANGUAGE_STORAGE_KEY, normalized) } catch { /* Live switching still works. */ }
  document.documentElement.lang = normalized
})
document.documentElement.lang = initialLanguage

export default i18n
