import { ArrowUpRight } from "lucide-react"
import { useRef, useState } from "react"
import { Link } from "react-router-dom"
import { useTranslation } from "react-i18next"
import { api, ApiError, type ArchitectCatalog, type ArchitectKnowledge, type ExecutionMode, type TeamLifecycle, type TeamLifecycleScope } from "@/lib/api"
import { summarizeFiveStepProgress } from "@/lib/chat-activity"
import { FiveStepProgressList } from "@/components/chat-run-activity"
import { Button } from "@/components/ui/button"
import { Select } from "@/components/ui/select"
import { useChatFirstBridge } from "@/components/chat-first/context"
import { useChatFirst } from "@/components/chat-first/experience"

export function lifecycleBusy(state?: string) {
  return Boolean(state && ["QUEUED","DESIGNING","SAVING","VALIDATING","BINDING","STARTING","EXECUTING","AWAITING_APPROVAL"].includes(state))
}

type Scope = Omit<TeamLifecycleScope, "request_id"|"requirement_version">

export function ChatTeamLifecycle({ version, canCreate, boundTeam, privateFiles, ready, mode, busy, lifecycle, authorize, update, preferences }: {
  version: number | undefined
  canCreate: boolean
  boundTeam: boolean
  privateFiles: boolean
  ready: boolean
  mode: ExecutionMode
  busy: boolean
  lifecycle: TeamLifecycle | null | undefined
  preferences?: { approval: Scope["mode"]; knowledge: ArchitectKnowledge }
  authorize: (scope: Scope) => Promise<void>
  update: (action: "approve"|"execute"|"retry"|"cancel", approval?:{proposal_id:string;execute:boolean}, research?:boolean, disableKnowledge?:boolean) => Promise<void>
}) {
  const { t } = useTranslation()
  const preview = useChatFirst()
  const { openSettings, hasTopBarHost } = useChatFirstBridge()
  const useSettingsModal = preview || hasTopBarHost
  const [action, setAction] = useState<Scope["action"]>()
  const [approvalMode, setApprovalMode] = useState<Scope["mode"]>("manual")
  const [catalog, setCatalog] = useState<ArchitectCatalog>()
  const [model, setModel] = useState("")
  const [knowledge, setKnowledge] = useState<ArchitectKnowledge>("off")
  const [retain, setRetain] = useState(false)
  const [execute, setExecute] = useState(true)
  const [allowModels, setAllowModels] = useState(false)
  const [allowFiles, setAllowFiles] = useState(false)
  const [tools, setTools] = useState<string[]>([])
  const [pending, setPending] = useState(false)
  const operation = useRef(false)
  const [error, setError] = useState("")
  const [errorCode, setErrorCode] = useState<string | undefined>()
  const eligible = catalog?.models.filter(item=>item.architect_eligible) || []
  const existing = lifecycle?.requirement_version === version ? lifecycle : undefined

  async function work(fn:()=>Promise<void>) {
    if (operation.current) return
    operation.current=true;setPending(true);setError("");setErrorCode(undefined)
    try { await fn() }
    catch (err) {
      if (err instanceof ApiError) { setError(err.message); setErrorCode(err.code) }
      else { setError(t("teamLifecycle.actionError")); setErrorCode(undefined) }
    }
    finally { operation.current=false;setPending(false) }
  }

  const isKnowledgeDeadlock = Boolean(
    (lifecycle?.state === "BLOCKED" && lifecycle.error_code === "LIFECYCLE_KNOWLEDGE_GATE")
    || errorCode === "LIFECYCLE_RESEARCH_PERMISSION"
    || errorCode === "LIFECYCLE_LEARNING_DISABLED"
  )
  const isBillingLimit = Boolean(
    errorCode === "LIFECYCLE_BILLING_LIMIT" || lifecycle?.error_code === "LIFECYCLE_BILLING_LIMIT"
  )

  function start(next:Scope["action"]) {
    setAction(next)
    if (next === "create_team" && preferences) {
      setApprovalMode(preferences.approval)
      setKnowledge(preferences.knowledge)
    }
    if (next === "create_team") void work(async()=>{
      const result = await api.architectCatalog()
      setCatalog(result)
      const choices = result.models.filter(item=>item.architect_eligible)
      if (choices.length===1) setModel(choices[0].id)
    })
  }

  const authorization = ready && !existing && !privateFiles && (canCreate||boundTeam)
  const lifecycleProgress = lifecycle && preview
    ? summarizeFiveStepProgress([], {
        active: lifecycleBusy(lifecycle.state),
        failed: lifecycle.state === "FAILED" || lifecycle.state === "BLOCKED",
        cancelled: lifecycle.state === "CANCELLED",
        lifecycleState: lifecycle.state,
      })
    : null
  if (!lifecycle && !authorization && !(ready&&privateFiles)) return null
  return <section className={`chat-requirement-card${preview ? " cf-lifecycle-card" : ""}`} aria-label={t("teamLifecycle.title")}>
    {lifecycle && <>
      <div className={preview ? "cf-progress-head" : undefined}>
        <h2>{t(`teamLifecycle.states.${lifecycle.phase}`,{defaultValue:lifecycle.phase})}</h2>
        {preview && lifecycleProgress && (
          <div className="cf-progress-head-end">
            <span className="cf-progress-counter">{lifecycleProgress.completedCount}/5</span>
            {lifecycle.run_id && (
              <Link className="cf-progress-run-link" to={`/executions/${encodeURIComponent(lifecycle.run_id)}?trace=1`}>
                {t("chatFirst.viewRunDetails")} <ArrowUpRight size={13} aria-hidden="true" />
              </Link>
            )}
          </div>
        )}
      </div>
      {preview && lifecycleProgress && <FiveStepProgressList steps={lifecycleProgress.steps} />}
      {lifecycle.cancel_requested && (lifecycleBusy(lifecycle.state)||lifecycle.state==="TEAM_READY") && <p role="status">{t("teamLifecycle.stopping")}</p>}
      {lifecycle.error_code && <p role="alert">{t(`teamLifecycle.errors.${lifecycle.error_code}`,{defaultValue:lifecycle.error_code})}</p>}
      {lifecycle.knowledge_status && <p>{t(`teamLifecycle.knowledgeStates.${lifecycle.knowledge_status}`,{defaultValue:lifecycle.knowledge_status})}</p>}
      {preview && lifecycle.team_version_number != null && <p>{t("chatFirst.teamVersion",{version:lifecycle.team_version_number})}
        {lifecycle.preview?.agents.length ? ` · ${t("chatFirst.agents", {count:lifecycle.preview.agents.length})}` : ""}</p>}
      {preview && lifecycle.team_validated && <p>{t("chatFirst.teamValidated")}</p>}
      {preview && lifecycle.objective && <p>{lifecycle.objective}</p>}
      {lifecycle.preview?.agents.length ? <details open={lifecycle.state==="AWAITING_APPROVAL"}>
        <summary>{lifecycle.preview.name || t("teamLifecycle.preview")}</summary>
        <ul>{lifecycle.preview.agents.map((agent,index)=><li key={index}>{agent.name} · {preview ? t(`architect.roles.${agent.role}`) : agent.role}{agent.model? ` · ${agent.model}`:""}</li>)}</ul>
      </details> : null}
      {lifecycle.state==="BLOCKED" && lifecycle.gate_reason && <p>{lifecycle.gate_reason}</p>}
      {!!lifecycle.missing_requirements?.length && <details open={lifecycle.state==="BLOCKED"}>
        <summary>{t("teamLifecycle.knowledgeGaps")}</summary>
        <ul>{lifecycle.missing_requirements.map((item, i)=><li key={i}>{item.title||item.label||item.requirement||item.summary||item.id}</li>)}</ul>
      </details>}
      {lifecycle.details?.issues?.length ? <p>{lifecycle.details.issues.join(", ")}</p> : null}
      {lifecycle.team_version_id && lifecycle.team_id && <Link to={`/trees/${encodeURIComponent(lifecycle.team_id)}`}>{t("teamLifecycle.teamDetails")}</Link>}
      <div className="chat-assistant-selection">
        {lifecycle.state==="AWAITING_APPROVAL" && lifecycle.preview?.id && <>
          <Button size="sm" disabled={pending||lifecycle.cancel_requested} onClick={()=>void work(()=>update("approve",{proposal_id:lifecycle.preview!.id!,execute:false}))}>{t("teamLifecycle.approve")}</Button>
          <Button size="sm" disabled={pending||lifecycle.cancel_requested} onClick={()=>void work(()=>update("approve",{proposal_id:lifecycle.preview!.id!,execute:true}))}>{t("teamLifecycle.approveRun")}</Button>
        </>}
        {lifecycle.state==="TEAM_READY" && existing && <Button size="sm" disabled={pending||busy||lifecycle.cancel_requested} onClick={()=>void work(()=>update("execute"))}>{t("teamLifecycle.execute")}</Button>}
        {lifecycle.can_retry && <Button size="sm" variant="outline" disabled={pending||busy}
          onClick={()=>void work(()=>update("retry",undefined,lifecycle.can_continue_research))}>
          {t(lifecycle.can_continue_research?"teamLifecycle.continueResearch":"workspace.retry")}</Button>}
        {lifecycle.state==="BLOCKED" && lifecycle.error_code==="LIFECYCLE_KNOWLEDGE_GATE" && (
          <>
            <Button size="sm" variant="default" disabled={pending||busy}
              onClick={()=>void work(()=>update("retry",undefined,false,true))}>
              {t("teamLifecycle.proceedWithoutKnowledge")}
            </Button>
            {useSettingsModal ? (
              <Button type="button" size="sm" variant="outline" onClick={()=>openSettings("learning")}>
                {t("teamLifecycle.openLearningSettings")}
              </Button>
            ) : (
              <Button asChild size="sm" variant="outline">
                <Link to="/settings?tab=learning">{t("teamLifecycle.openLearningSettings")}</Link>
              </Button>
            )}
          </>
        )}
        {(lifecycleBusy(lifecycle.state)||lifecycle.state==="TEAM_READY") && <Button size="sm" variant="ghost"
          disabled={pending||lifecycle.cancel_requested} onClick={()=>void work(()=>update("cancel"))}>{t("common.cancel")}</Button>}
      </div>
    </>}
    {ready && privateFiles && <p>{t("assistantChat.privateHandoff")}</p>}
    {authorization && <div className="chat-assistant-selection">
      {canCreate && <Button variant="outline" size="sm" disabled={busy||pending} onClick={()=>start("create_team")}>{t("teamLifecycle.create")}</Button>}
      {boundTeam && <Button variant="outline" size="sm" disabled={busy||pending} onClick={()=>start("use_bound_team")}>{t("teamLifecycle.reuse")}</Button>}
    </div>}
    {authorization && action && <form onSubmit={event=>{
      event.preventDefault()
      if (action==="create_team"&&!model) return
      void work(()=>authorize({action,mode:action==="use_bound_team"?"automatic":approvalMode,execute,
        architect_model_id:action==="create_team"?model:null,knowledge:action==="create_team"?knowledge:"off",
        retain_knowledge:action==="create_team"&&knowledge!=="off"&&retain, allow_external_models:allowModels,
        allow_external_files:allowModels&&allowFiles, execution_mode:mode, approved_tool_ids:tools}))
    }}>
      {action==="create_team" && <>
        <div className="chat-assistant-selection">
          <Select aria-label={t("assistantChat.architectModel")} value={model} onChange={event=>setModel(event.target.value)}>
            <option value="">{t("assistantChat.architectModel")}</option>
            {eligible.map(item=><option value={item.id} key={item.id}>{item.label}</option>)}
          </Select>
          <Select aria-label={t("teamLifecycle.approvalMode")} value={approvalMode} onChange={event=>setApprovalMode(event.target.value as Scope["mode"])}>
            <option value="manual">{t("teamLifecycle.manual")}</option>
            <option value="automatic">{t("teamLifecycle.automatic")}</option>
          </Select>
          <Select aria-label={t("assistantChat.knowledge")} value={knowledge} onChange={event=>setKnowledge(event.target.value as ArchitectKnowledge)}>
            <option value="off">{t("assistantChat.knowledgeOff")}</option>
            <option value="reuse">{t("assistantChat.knowledgeReuse")}</option>
            <option value="research">{t("assistantChat.knowledgeResearch")}</option>
          </Select>
        </div>
        {catalog && eligible.length===0 && <p>{t("assistantChat.noArchitect")}</p>}
        {knowledge!=="off" && <label><input type="checkbox" checked={retain} onChange={event=>setRetain(event.target.checked)}/>{t("teamLifecycle.retain")}</label>}
      </>}
      {(approvalMode==="automatic"||action==="use_bound_team") && <label><input type="checkbox" checked={execute} onChange={event=>setExecute(event.target.checked)}/>{t("teamLifecycle.startImmediately")}</label>}
      <label><input type="checkbox" checked={allowModels} onChange={event=>setAllowModels(event.target.checked)}/>{t("teamLifecycle.externalModels")}</label>
      {allowModels && <label><input type="checkbox" checked={allowFiles} onChange={event=>setAllowFiles(event.target.checked)}/>{t("teamLifecycle.externalFiles")}</label>}
      {!!catalog?.tools.some(tool=>tool.type==="http_api") && <details><summary>{t("teamLifecycle.toolScope")}</summary>
        {catalog.tools.filter(tool=>tool.type==="http_api").map(tool=><label key={tool.id}>
          <input type="checkbox" checked={tools.includes(tool.id)} disabled={!tools.includes(tool.id)&&tools.length>=8}
            onChange={event=>setTools(previous=>event.target.checked?[...previous,tool.id]:previous.filter(id=>id!==tool.id))}/>{tool.name}</label>)}
      </details>}
      <p className="chat-compose-note">{t("teamLifecycle.budget")}</p>
      <Button type="submit" size="sm" disabled={pending||busy||(action==="create_team"&&!model)}>{t("teamLifecycle.authorize")}</Button>
    </form>}
    {error && <div role="alert" className="space-y-2">
      <p>{error}</p>
      <div className="chat-assistant-selection">
        {isBillingLimit && (useSettingsModal ? (
          <Button type="button" size="sm" variant="outline" onClick={()=>openSettings("runtime")}>
            {t("teamLifecycle.configureProviderQuota")}
          </Button>
        ) : (
          <Button asChild size="sm" variant="outline">
            <Link to="/settings?tab=runtime">{t("teamLifecycle.configureProviderQuota")}</Link>
          </Button>
        ))}
        {isKnowledgeDeadlock && !lifecycle && action === "create_team" && model && (
          <Button type="button" size="sm" variant="default" disabled={pending||busy} onClick={()=>{
            setKnowledge("off")
            setRetain(false)
            void work(()=>authorize({
              action: "create_team", mode: approvalMode, execute, architect_model_id: model,
              knowledge: "off", retain_knowledge: false, allow_external_models: allowModels,
              allow_external_files: allowModels && allowFiles, execution_mode: mode, approved_tool_ids: tools,
            }))
          }}>
            {t("teamLifecycle.proceedWithoutKnowledge")}
          </Button>
        )}
        {isKnowledgeDeadlock && !lifecycle && (useSettingsModal ? (
          <Button type="button" size="sm" variant="outline" onClick={()=>openSettings("learning")}>
            {t("teamLifecycle.openLearningSettings")}
          </Button>
        ) : (
          <Button asChild size="sm" variant="outline">
            <Link to="/settings?tab=learning">{t("teamLifecycle.openLearningSettings")}</Link>
          </Button>
        ))}
      </div>
    </div>}
    {!error && isBillingLimit && (
      <div className="chat-assistant-selection">
        {useSettingsModal ? (
          <Button type="button" size="sm" variant="outline" onClick={()=>openSettings("runtime")}>
            {t("teamLifecycle.configureProviderQuota")}
          </Button>
        ) : (
          <Button asChild size="sm" variant="outline">
            <Link to="/settings?tab=runtime">{t("teamLifecycle.configureProviderQuota")}</Link>
          </Button>
        )}
      </div>
    )}
  </section>
}
