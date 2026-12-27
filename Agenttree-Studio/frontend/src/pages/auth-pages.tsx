import { useState, type FormEvent } from "react"
import { useTranslation } from "react-i18next"
import { Navigate, useLocation, useNavigate } from "react-router-dom"
import { useAuth } from "@/auth"
import { IntelligenceCore } from "@/components/intelligence-core"
import { LanguageSelect } from "@/components/language-select"
import { SantaHat, WinterLights, WinterStage } from "@/components/christmas/winter-art"
import { ThemeToggle } from "@/components/theme-toggle"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { api, ApiError } from "@/lib/api"

function returnPath(state: { from?: unknown } | null) {
  const from = state?.from
  if (typeof from !== "string" || !from.startsWith("/")) return "/"
  const origin = window.location.origin
  try {
    const url = new URL(from, origin)
    if (url.origin === origin && !url.pathname.startsWith("//") && !["/login", "/change-password"].includes(url.pathname)) {
      return `${url.pathname}${url.search}${url.hash}`
    }
  } catch { /* Use the default entry for invalid return paths. */ }
  return "/"
}

export function LoginPage() {
  const { t } = useTranslation()
  const { user, setUser } = useAuth()
  const navigate = useNavigate()
  const destination = returnPath(useLocation().state)
  const [username, setUsername] = useState("")
  const [password, setPassword] = useState("")
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)
  if (user) return <Navigate to={user.must_change_password ? "/change-password" : destination} state={{ from: destination }} replace />
  async function submit(event: FormEvent) {
    event.preventDefault()
    const trimmedUser = username.trim()
    const trimmedPass = password.trim()
    if (!trimmedUser && !trimmedPass) { setError(t("auth.usernamePasswordRequired")); return }
    if (!trimmedUser) { setError(t("auth.usernameRequired")); return }
    if (!trimmedPass) { setError(t("auth.passwordRequired")); return }
    setBusy(true); setError("")
    try { const account = await api.login(username, password); setUser(account); navigate(account.must_change_password ? "/change-password" : destination, { replace: true, state: { from: destination } }) }
    catch (caught) { setError(caught instanceof ApiError && caught.status === 429 ? t("authUx.tooManyAttempts") : t("auth.invalidLogin")) }
    finally { setBusy(false) }
  }
  return <main className="orbit-auth approved-auth"><div className="orbit-auth-utilities"><div className="w-32"><LanguageSelect /></div><ThemeToggle /></div><div className="orbit-auth-workspace">
    <div className="orbit-auth-illustration"><WinterStage scene="login" /><WinterLights /><div className="orbit-auth-brand">AgentTree Studio<SantaHat /></div><IntelligenceCore variant="login" size={290} /><p>{t("phase42.loginHeadline")}</p></div>
    <div className="orbit-auth-form"><h1 className="text-3xl font-semibold tracking-tight">{t("auth.signIn")}</h1><p className="mt-2 text-sm text-muted-foreground">{t("auth.signInHelp")}</p><form onSubmit={submit} noValidate className="mt-8 space-y-5"><label className="block space-y-2 text-sm font-medium">{t("auth.username")}<Input autoComplete="username" required value={username} onChange={event => setUsername(event.target.value)} /></label><label className="block space-y-2 text-sm font-medium">{t("auth.password")}<Input type="password" autoComplete="current-password" required value={password} onChange={event => setPassword(event.target.value)} /></label>{error && <p role="alert" className="text-sm text-destructive">{error}</p>}<Button type="submit" className="mt-2 w-full" disabled={busy}>{t("auth.signIn")}</Button></form></div>
  </div></main>
}

export function ChangePasswordPage() {
  const { t } = useTranslation()
  const { user, setUser } = useAuth()
  const navigate = useNavigate()
  const destination = returnPath(useLocation().state)
  const [current, setCurrent] = useState("")
  const [next, setNext] = useState("")
  const [confirm, setConfirm] = useState("")
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)
  if (!user) return <Navigate to="/login" replace />
  async function submit(event: FormEvent) {
    event.preventDefault(); setError("")
    if (!current.trim() || !next.trim() || !confirm.trim()) { setError(t("auth.allPasswordFieldsRequired")); return }
    if (next.length < 12) { setError(t("auth.passwordTooShort")); return }
    if (next !== confirm) { setError(t("auth.passwordMismatch")); return }
    setBusy(true)
    try { const account = await api.changePassword(current, next); setUser(account); navigate(user?.must_change_password ? destination : "/account", { replace: true }) }
    catch { setError(t("auth.passwordChangeFailed")) }
    finally { setBusy(false) }
  }
  const isBootstrapAdmin = user.is_primary_admin && user.username.toLowerCase() === "admin"
  return <div className="orbit-auth grid min-h-screen place-items-center px-4"><Card className="w-full max-w-md"><CardHeader><CardTitle>{t("auth.changePassword")}</CardTitle>{user.must_change_password && <p className="text-sm text-muted-foreground">{t("auth.mustChange")}</p>}{isBootstrapAdmin && <div role="status" className="mt-2 space-y-1 rounded-md border border-amber-500/40 bg-amber-500/10 p-3 text-xs text-amber-950 dark:text-amber-100"><p className="font-medium">{t("auth.defaultAdminWarningTh")}</p><p className="opacity-90">{t("auth.defaultAdminWarningEn")}</p></div>}</CardHeader><CardContent><form onSubmit={submit} noValidate className="space-y-4"><label className="block text-sm">{t("auth.currentPassword")}<Input type="password" autoComplete="current-password" required value={current} onChange={e => setCurrent(e.target.value)} /></label><label className="block text-sm">{t("auth.newPassword")}<Input type="password" autoComplete="new-password" minLength={12} required value={next} onChange={e => setNext(e.target.value)} /></label><label className="block text-sm">{t("auth.confirmPassword")}<Input type="password" autoComplete="new-password" required value={confirm} onChange={e => setConfirm(e.target.value)} /></label>{error && <p role="alert" className="text-sm text-destructive">{error}</p>}<Button type="submit" disabled={busy}>{t("auth.changePassword")}</Button></form></CardContent></Card></div>
}
