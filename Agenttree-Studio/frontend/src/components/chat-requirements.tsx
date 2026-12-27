import { useState } from "react"
import { useTranslation } from "react-i18next"
import type { ClarificationAnswer, ConversationState } from "@/lib/api"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"

export function ChatRequirements({ state, busy, submit }: {
  state: ConversationState
  busy: boolean
  submit: (answers: ClarificationAnswer[]) => Promise<void>
}) {
  const { t } = useTranslation()
  const [responses, setResponses] = useState<Record<string, ClarificationAnswer>>({})
  const specification = state.requirements?.specification
  const ready = state.requirements?.status === "ready"
  const teamNeeded = state.state === "TEAM_REQUIRED"
  const questions = state.questions || []
  const answers = Object.values(responses).filter(answer => answer.delegate || answer.value?.trim() || answer.choices?.length)

  function setAnswer(answer: ClarificationAnswer) {
    setResponses(current => ({ ...current, [answer.field]: answer }))
  }

  if (!specification) return null
  return <section className="chat-requirement-card" aria-label={t("assistantChat.requirements")}>
    <h2>{t(teamNeeded ? "assistantChat.teamRequired" : ready ? "assistantChat.requirementsReady" : "assistantChat.needsInput")}</h2>
    {teamNeeded && <p>{t(`assistantChat.reasons.${state.requirements?.reason}`)}</p>}
    {specification.objective && <p>{specification.objective}</p>}
    {specification.deliverables.length > 0 && <ul>{specification.deliverables.map((item, index) => <li key={index}>{item}</li>)}</ul>}
    {specification.capabilities.length > 0 && (
      <div className="mt-2 flex flex-wrap items-center gap-1.5" aria-label={t("assistantChat.fields.capabilities")}>
        <span className="text-xs font-medium text-muted-foreground">{t("assistantChat.fields.capabilities")}:</span>
        {specification.capabilities.map((cap, index) => (
          <Badge key={`cap-${index}`} variant="secondary" className="text-[11px]">{cap}</Badge>
        ))}
      </div>
    )}
    {specification.tools.length > 0 && (
      <div className="mt-2 flex flex-wrap items-center gap-1.5" aria-label={t("assistantChat.fields.tools")}>
        <span className="text-xs font-medium text-muted-foreground">{t("assistantChat.fields.tools")}:</span>
        {specification.tools.map((tool, index) => (
          <Badge key={`tool-${index}`} variant="info" className="text-[11px]">{tool}</Badge>
        ))}
      </div>
    )}
    {specification.conflicts.map((conflict, index) => <p key={index}>{conflict}</p>)}
    {specification.unresolved_assumptions.length > 0 && <>
      <h3>{t("assistantChat.assumptions")}</h3>
      <ul>{specification.unresolved_assumptions.map((assumption, index) => <li key={index}>{assumption}</li>)}</ul>
    </>}
    {!ready && specification.missing_information.length > 0 && <p>{t("assistantChat.missing", {
      fields: specification.missing_information.map(field => t(`assistantChat.fields.${field}`)).join(", "),
    })}</p>}
    {!ready && questions.length === 0 && <p role="status">{t(state.rounds_remaining === 0 ? "assistantChat.roundLimit" : "assistantChat.addDetails")}</p>}
    {questions.length > 0 && <form onSubmit={event => { event.preventDefault(); void submit(answers) }}>
      {questions.map(question => {
        const response = responses[question.field]
        return <fieldset key={question.field} disabled={busy}>
          <legend>{question.prompt}</legend>
          {question.options.map(option => <label key={option}>
            <input type={question.kind === "single_choice" ? "radio" : "checkbox"} name={question.field}
              checked={response?.choices?.includes(option) ?? false}
              onChange={event => {
                const previous = response?.choices || []
                const choices = question.kind === "single_choice" ? [option] :
                  event.target.checked ? [...previous, option] : previous.filter(value => value !== option)
                setAnswer({ field: question.field, choices })
              }} />{option}
          </label>)}
          <input type="text" maxLength={500} className="chat-clarification-text"
            aria-label={t("assistantChat.answerTo", { question: question.prompt })}
            placeholder={t(question.kind === "free_text" ? "assistantChat.answer" : "assistantChat.customAnswer")}
            value={response?.value || ""} onChange={event => setAnswer({ field: question.field, value: event.target.value })} />
          {question.optional && <label><input type="checkbox" checked={response?.delegate ?? false}
            onChange={event => setAnswer({ field: question.field, delegate: event.target.checked })} />{t("assistantChat.delegate")}</label>}
        </fieldset>
      })}
      <Button size="sm" type="submit" disabled={busy || !answers.length}>{t("assistantChat.submitAnswers")}</Button>
    </form>}
  </section>
}
