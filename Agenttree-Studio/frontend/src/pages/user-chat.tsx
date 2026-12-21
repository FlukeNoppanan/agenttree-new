import { ChatTeamLifecycle, lifecycleBusy } from "@/components/chat-team-lifecycle"
import { ChatRequirements } from "@/components/chat-requirements"
import { PartialDeliveryNotice } from "@/components/live/partial-delivery-notice"
import { ChatTeamPicker } from "@/components/chat-team-picker"
import { ChatHistoryDialog, type HistoryAction } from "@/components/chat-history-dialog"
import { SantaHat, WinterStage } from "@/components/christmas/winter-art"
import { MotionLoading } from "@/components/motion/motion-feedback"
import { IntelligenceCore } from "@/components/intelligence-core"
import { ChatMarkdown } from "@/components/chat-markdown"
import { ChatProgressStatus, ChatRunActivity } from "@/components/chat-run-activity"
import { configurationIssue, ExecutionDiagnostic } from "@/components/live/execution-diagnostic"
import { describeChatActivity, isChatActivityEvent, mergeChatActivity } from "@/lib/chat-activity"
import { loadChatDraft, loadChatSubmission, saveChatDraft, type ChatSubmission } from "@/lib/chat-drafts"
import { useChatFirst } from "@/components/chat-first/experience"
import { useChatFirstBridge } from "@/components/chat-first/context"
import { AmbientDust } from "@/components/chat-first/ambient-dust"
import { TopBarModelSelector } from "@/components/chat-first/model-selector"
import { ProviderEmptyState } from "@/components/chat-first/provider-empty-state"
import { useCallback, useEffect, useEffectEvent, useMemo, useRef, useState } from "react"
import { Link, useLocation, useSearchParams } from "react-router-dom"
import { useTranslation } from "react-i18next"
import { Plus, Copy, ArrowUp, Square, PanelLeft, X, Paperclip, Search, Info, FileText, ListTree, Sparkles, ArrowUpRight, ArrowDown, Ellipsis, SlidersHorizontal, Bot, PanelRight, History, Users, Gauge, ShieldCheck, BookOpen } from "lucide-react"
import { api, ApiError, type ExecutionMode, type ChatSession, type ChatHistory, type ChatUpload, type LiveEvent, type AssistantModels, type ClarificationAnswer, type TeamLifecycle, type TeamLifecycleScope, type AssistantTurn, type ArchitectKnowledge } from "@/lib/api"
import { useWorkspaceCatalog } from "@/lib/workspace"
import { Select } from "@/components/ui/select"
import { ChatDictation } from "@/components/chat-dictation"
import { ChatUploads } from "@/components/chat-uploads"
import { ChatFiles } from "@/components/chat-files"
import { FloatingAssistants } from "@/components/floating-assistants"
import { Button } from "@/components/ui/button"
import { useAuth } from "@/auth"
import "./workspace-chat.css"
const suggestions = [{ key: "summarize", icon: FileText }, { key: "explain", icon: Sparkles }, { key: "plan", icon: ListTree }]

function historyGroup(value: string, today = new Date()) {
 const date = new Date(value)
 const previous = new Date(today); previous.setDate(previous.getDate() - 1)
 return date.toDateString() === today.toDateString() ? "today" : date.toDateString() === previous.toDateString() ? "yesterday" : "earlier"
}

const terminal = new Set(["completed", "failed", "cancelled"])
// getRandomValues also works on HTTP LAN origins; randomUUID requires a secure context.
function requestIdentity() {
 const bytes=crypto.getRandomValues(new Uint8Array(16));bytes[6]=(bytes[6]&15)|64;bytes[8]=(bytes[8]&63)|128
 const hex=Array.from(bytes,value=>value.toString(16).padStart(2,"0")).join("")
 return `${hex.slice(0,8)}-${hex.slice(8,12)}-${hex.slice(12,16)}-${hex.slice(16,20)}-${hex.slice(20)}`
}
export function UserChatPage() {
 const { user } = useAuth()
 const preview = useChatFirst()
 const { hasTopBarHost, setModelControl, setChatMenuControl, bumpHistory } = useChatFirstBridge()
 const location = useLocation()
 const {t, i18n}=useTranslation(); const [params,setParams]=useSearchParams(); const selected=params.get("session")
 const panel = params.get("panel")
 const requestedTree = params.get("tree") || ""
 const teamHistory = params.get("teamHistory") || undefined
 const draftKey = preview && user ? `agenttree.draft.${user.id}.${selected || "new"}` : undefined
 const {catalog,error:catalogError,reload}=useWorkspaceCatalog()
 const [treeChoice,setTree]=useState(() => params.get("tree") ?? ""); const [mode,setMode]=useState<ExecutionMode>("fast")
 const [session,setSession]=useState<ChatSession|null>(null); const [input,setInputState]=useState(() => loadChatDraft(draftKey)); const [error,setError]=useState("")
 const [uploadProgress, setUploadProgress] = useState<number>()
 const [pendingFiles, setPendingFiles] = useState<File[]>([])
 const [dragging, setDragging] = useState(false)
 const [composerFocused, setComposerFocused] = useState(false)
 const [inspector, setInspector] = useState(false)
 const [approvalPreference, setApprovalPreference] = useState<TeamLifecycleScope["mode"]>("manual")
 const [learningPreference, setLearningPreference] = useState<ArchitectKnowledge>("off")
 const [submissionIssue,setSubmissionIssue]=useState<string>()
 const [uploads,setUploads]=useState<ChatUpload[]>([]);const [uploading,setUploading]=useState(false);const picker=useRef<HTMLInputElement>(null)
 const [sending,setSending]=useState(false); const [restoring,setRestoring]=useState(false); const [cancelling,setCancelling]=useState(false)
 const [liveEvents,setLiveEvents]=useState<LiveEvent[]>([])
 const [activityRunId,setActivityRunId]=useState<string|null>(null)
 const [partial,setPartial]=useState(""); const [disconnected,setDisconnected]=useState(false)
 const [history,setHistory]=useState<ChatHistory>({items:[],next_offset:null}); const [historyOpen,setHistoryOpen]=useState(() => preview ? Boolean(panel) : window.matchMedia?.("(min-width: 1024px)").matches ?? false); const [historyBusy,setHistoryBusy]=useState(false); const [historyError,setHistoryError]=useState(false)
 const [historyQuery,setHistoryQuery]=useState("")
 const [archived,setArchived]=useState(false)
 const [archiving,setArchiving]=useState(false)
 const [managing,setManaging]=useState(false)
 const [pickedHistory,setPickedHistory]=useState<string[]>([])
 const [historyMenu,setHistoryMenu]=useState<string>()
 const [historyAction,setHistoryAction]=useState<HistoryAction>()
 const [historyFeedback,setHistoryFeedback]=useState("")
 const transcript=useRef<HTMLDivElement>(null); const pinned=useRef(true); const [showLatest,setShowLatest]=useState(false)
 const historyRequest=useRef(0); const epoch=useRef(0); const lock=useRef(false);
 const selectedAfterSend=useRef<string|null>(null)
 const retry=useRef<ChatSubmission|null>(null)
 const [preparedRetry,setPreparedRetry]=useState("")
 const [assistantModels,setAssistantModels]=useState<AssistantModels|null>(null)
 const modelsRequest=useRef(0)
 const [modelsError,setModelsError]=useState(false)
 const [modelChoice,setModelChoice]=useState<string|undefined>()
 const [modelBusy,setModelBusy]=useState(false)
 const [shareFiles,setShareFiles]=useState(false)
 const clarificationSubmission=useRef<{ key:string; id:string }|null>(null)
 const lifecycleSubmission=useRef<{ key:string; id:string }|null>(null)
 const lifecycleRetry=useRef<{ key:string; id:string }|null>(null)
 const composer=useRef<HTMLTextAreaElement>(null)
 const composerOptions=useRef<HTMLDetailsElement>(null)
 const searchInput=useRef<HTMLInputElement>(null)
 const runId=session?.active_run_id; const sessionId=session?.id
 const assistantState=session?.conversation
 const activeAssistant=assistantState?.active_turn
 const assistantTurnId=activeAssistant?.id
 const busy=sending||uploading||restoring||modelBusy||Boolean(runId||assistantTurnId)||lifecycleBusy(session?.lifecycle?.state)
 const ready=catalog?.trees.filter(item=>item.ready)||[]
 const tree=session ? session.tree_id ?? "" : treeChoice
 const needsAssistant=!tree||session?.lifecycle!==undefined&&session?.lifecycle!==null||session?.conversation?.bound_version_id!==undefined
  const preferredModel=session ? session.conversation?.model_id ?? "" : modelChoice ?? assistantModels?.default_model_id ?? ""
  const canConfigureProviders = Boolean(user?.is_admin || user?.permissions?.includes("manage_providers_models"))
  const noProvidersConnected = Boolean(preview && needsAssistant && assistantModels && assistantModels.models.length === 0)
  const reportChatError=useEffectEvent((key: string)=>setError(t(key)))
 function setInput(value: string) {
  setInputState(value)
  saveChatDraft(draftKey, value)
 }
 useEffect(() => { if (preview) setInputState(loadChatDraft(draftKey)) }, [preview, draftKey])
 useEffect(() => { if (preview && !selected) setTree(requestedTree) }, [preview, selected, requestedTree, location.key])
 useEffect(() => {
  if (preview && panel) {
   setHistoryOpen(true)
   if (panel === "search") requestAnimationFrame(() => searchInput.current?.focus())
  }
 }, [preview, panel, location.key])
 useEffect(() => {
  if (preview && location.state?.focusComposer && !selected) {
   setHistoryOpen(false)
   requestAnimationFrame(() => composer.current?.focus())
  }
 }, [preview, location.key, location.state, selected])
 function apply(saved:ChatSession){setSession(saved);setUploads(saved.pending_uploads||[]);const previous=[...saved.messages].reverse().find(message=>message.role==="user"&&message.mode);if(previous?.mode)setMode(previous.mode);setTree(saved.tree_id ?? "");lock.current=Boolean(saved.active_run_id||saved.conversation?.active_turn||lifecycleBusy(saved.lifecycle?.state))}
 async function loadAssistantModels() {
  const request = ++modelsRequest.current
  setModelsError(false)
  try {
   const models = await api.assistantModels()
   if (request === modelsRequest.current) setAssistantModels(models)
  } catch {
   if (request === modelsRequest.current) setModelsError(true)
  }
 }
 const refreshAssistantModels = useEffectEvent(() => { void loadAssistantModels() })
 useEffect(() => {
  if (!needsAssistant) return
  refreshAssistantModels()
  const onFocus = () => refreshAssistantModels()
  window.addEventListener("focus", onFocus)
  return () => {
   window.removeEventListener("focus", onFocus)
   modelsRequest.current++
  }
 }, [needsAssistant, selected])
 async function selectAssistantModel(value: string) {
  setError(""); setModelBusy(true)
  const current=epoch.current
  try {
   if (session) {
    const saved=await api.updateAssistantModel(session.id,value||null)
    if (current===epoch.current) apply(saved)
   } else setModelChoice(value)
  } catch { if (current===epoch.current) setError(t("assistantChat.modelError")) }
  finally { setModelBusy(false) }
 }
 async function saveAssistantDefault() {
  setError(""); setModelBusy(true)
  try {
   const saved=await api.saveAssistantPreference(preferredModel||null)
   setAssistantModels(current=>current ? {...current,...saved} : current)
  } catch { setError(t("assistantChat.modelError")) }
  finally { setModelBusy(false) }
 }
 function createRoom() {
  return api.createChatSession(tree||null, !tree&&modelChoice!==undefined ? modelChoice||null : undefined)
 }
 useEffect(()=>{
  const alreadyLoaded=selected && selectedAfterSend.current===selected && sessionId===selected
  selectedAfterSend.current=null
  if(alreadyLoaded)return
  const current=++epoch.current;pinned.current=true;setShowLatest(false);setError("");setPartial("");setCancelling(false);setSending(false);setDisconnected(false);setSession(null);setUploads([]);setShareFiles(false);lock.current=false
  if (preview) { setPendingFiles([]);setInspector(false);setActivityRunId(null);setLiveEvents([]) }
  if(!selected){setRestoring(false);return}
  setRestoring(true)
  void api.getChatSession(selected).then(saved=>{if(epoch.current===current)apply(saved)}).catch(()=>{if(epoch.current===current)reportChatError("chatUi.restoreError")}).finally(()=>{if(epoch.current===current)setRestoring(false)})
  return ()=>{epoch.current++}
 },[selected])
 function scrollToLatest() {
  const panel = transcript.current
  if (panel) panel.scrollTop = panel.scrollHeight
  pinned.current = true
  setShowLatest(false)
 }
 useEffect(()=>{ if (pinned.current) scrollToLatest() },[session?.messages,sending,partial])
 useEffect(()=>{
  if(!runId||!sessionId)return
  const currentRunId=runId
  const currentSessionId=sessionId
  setLiveEvents([]);setActivityRunId(runId);setPartial("")
  let alive=true;let timer:ReturnType<typeof setTimeout>|undefined;let stream:EventSource|undefined
  let operation: string | undefined
  let lastDelta = 0
  let preview = ""
  let incomplete = false
  if(typeof EventSource!=="undefined"){
   stream=new EventSource(`/api/workspace/studio/runs/${encodeURIComponent(runId)}/stream`)
   function readActivity(event: Event) {
    try {
     const item: LiveEvent = JSON.parse((event as MessageEvent).data)
     if (alive && isChatActivityEvent(item)) setLiveEvents(previous => mergeChatActivity(previous, [item]))
    } catch { /* Reconnection replays the execution journal. */ }
   }
   for (const name of ["execution.event", "run.status", "output.final.available", "output.partial.available", "run.completed", "run.failed", "run.cancelled"]) {
    stream.addEventListener(name, readActivity)
   }
   stream.addEventListener("agent.output.delta",event=>{
    try {
     const data=JSON.parse((event as MessageEvent).data)
     if(!alive || data.role!=="root" || typeof data.delta!=="string" ||
        !Number.isSafeInteger(data.sequence) || data.sequence<=lastDelta) return
     lastDelta=data.sequence
     const key=JSON.stringify([data.agent_id,data.operation_id,data.attempt])
     if(key!==operation){ operation=key;preview="";incomplete=false }
     incomplete ||= data.dropped_before > 0
     preview=incomplete ? "" : (preview+data.delta).slice(0,65536)
     setPartial(preview)
    } catch { /* The saved reply supplies the final text. */ }
   })
  }
  async function poll() {
   try {
    const state=await api.chatRun(currentRunId)
    if(!alive)return
    setDisconnected(false)
    if(terminal.has(state.status)){
     const saved=await api.getChatSession(currentSessionId)
     if(!alive)return
     apply(saved)
     setPartial("")
     setCancelling(false)
     stream?.close()
     return
    }
    if(state.status==="cancellation_requested")setCancelling(true)
   } catch(cause) {
    if(!alive)return
    if(cause instanceof ApiError && [401,403,404].includes(cause.status)){
     reportChatError("workspace.accessLost")
     stream?.close()
     return
    }
    setDisconnected(true)
   }
   if(alive)timer=setTimeout(()=>void poll(),1500)
  }
  void poll();return()=>{alive=false;if(timer)clearTimeout(timer);stream?.close()}
 },[runId,sessionId])
 useEffect(()=>{
  if(!assistantTurnId||!sessionId) return
  let alive=true
  let sequence=-1
  function accept(snapshot:AssistantTurn) {
   if(snapshot.id!==assistantTurnId||!Number.isSafeInteger(snapshot.sequence)||snapshot.sequence<=sequence) return
   sequence=snapshot.sequence
   setPartial(snapshot.preview)
  }
  let stream:EventSource|undefined
  let timer:ReturnType<typeof setTimeout>|undefined
  async function restore() {
   try {
    const saved=await api.getChatSession(sessionId!)
    if(!alive) return
    setDisconnected(false)
    const latest=saved.conversation?.active_turn
    if (latest?.id===assistantTurnId) {
     if(latest) accept(latest)
    } else {
     apply(saved);setPartial("");setCancelling(false);stream?.close()
     return
    }
   } catch(cause) {
    if(!alive) return
    if(cause instanceof ApiError && [401,403,404].includes(cause.status)){
     reportChatError("workspace.accessLost"); stream?.close(); return
    }
    setDisconnected(true)
   }
   if(alive) {
    if(timer) clearTimeout(timer)
    timer=setTimeout(()=>void restore(),1800)
   }
  }
  if(typeof EventSource!=="undefined"){
   stream=new EventSource(`/api/workspace/chats/${encodeURIComponent(sessionId)}/assistant-events?turn_id=${encodeURIComponent(assistantTurnId)}`)
   stream.addEventListener("assistant.snapshot",event=>{
    try { const state=JSON.parse(event.data); if(alive && typeof state.preview==="string"){accept(state);setDisconnected(false)} }
    catch { /* The durable snapshot restores the preview. */ }
   })
   stream.addEventListener("assistant.finished",()=>{stream?.close();if(timer)clearTimeout(timer);void restore()})
  }
  void restore()
  return ()=>{alive=false;stream?.close();if(timer)clearTimeout(timer)}
 },[assistantTurnId,sessionId])
 async function send(){
  if(lock.current||busy||!input.trim()||(!needsAssistant&&tree&&!ready.some(team => team.id === tree))||(selected&&!session))return
  if(composerOptions.current)composerOptions.current.open=false
  pinned.current=true
  const current=epoch.current;const text=input.trim();const ids=uploads.map(file=>file.id);const fileIdentity=ids.join(",");lock.current=true;setSending(true);setError("");setSubmissionIssue(undefined)
  try{
   const room=session||await createRoom();if(current!==epoch.current)return;setSession(room)
   const roomDraft = preview && user ? `agenttree.draft.${user.id}.${room.id}` : undefined
   const submissionKey = roomDraft ? `${roomDraft}.submission` : undefined
   if (preview && selected !== room.id) {
    saveChatDraft(roomDraft, input)
    saveChatDraft(draftKey, "")
    selectedAfterSend.current=room.id;setParams({session:room.id})
   }
   const direct = needsAssistant || !room.tree_id
   const assistantReply = room.messages.find(message => message.id === preparedRetry && !message.run_id)
   const original = room.messages.find(message => message.role === "user" &&
     (direct ? message.id === assistantReply?.in_reply_to : message.run_id === preparedRetry))
   const retryOf = original?.text === text && (direct || original.mode === mode) &&
     (original.uploads || []).map(file => file.id).join(",") === fileIdentity ? preparedRetry : undefined
   const share = direct && Boolean(retryOf ? original?.share : shareFiles)
   const previous=retry.current ?? loadChatSubmission(submissionKey)
   const request=previous?.text===text&&previous.mode===mode&&previous.session===room.id&&previous.files===fileIdentity&&previous.share===share
    ? previous : {id:requestIdentity(),text,mode,session:room.id,files:fileIdentity,share}
   retry.current=request
   saveChatDraft(submissionKey, JSON.stringify(request))
   const saved=!direct
    ? await (retryOf ? api.sendChatMessage(room.id,text,mode,request.id,ids,retryOf) : api.sendChatMessage(room.id,text,mode,request.id,ids))
    : await api.sendChatMessage(room.id,text,mode,request.id,ids,undefined,{retry_of_assistant_id:retryOf,share_attachments_with_cloud:share})
   if(current!==epoch.current)return
    saveChatDraft(submissionKey, "");saveChatDraft(roomDraft, "")
    apply(saved);setInput("");setUploads([]);setShareFiles(false);setPreparedRetry("");setSubmissionIssue(undefined);retry.current=null
    if (preview) bumpHistory()
    if(!preview && selected!==saved.id){selectedAfterSend.current=saved.id;setParams({session:saved.id})}
  }catch(cause){if(current===epoch.current){
   if (cause instanceof ApiError && configurationIssue(cause.code)) setSubmissionIssue(cause.code)
   else setError(cause instanceof ApiError && !tree ? cause.message : t(cause instanceof ApiError && [403,404,409].includes(cause.status) ? "workspace.treeUnavailable" : "workspace.submitFailed"))
   lock.current=false
  }}
  finally{if(current===epoch.current)setSending(false)}
 }
 function reset(nextTree="", keepInput=false){
  if(sending||uploading||restoring||modelBusy||(nextTree!==tree&&nextTree&&(runId||assistantTurnId||lock.current)))return
  setUploads([]);setPendingFiles([]);setShareFiles(false);setModelChoice(undefined);setPreparedRetry("");setSubmissionIssue(undefined);epoch.current++;setSession(null);if(!keepInput)setInput("");setError("");setPartial("");pinned.current=true;setShowLatest(false);setTree(nextTree);setRestoring(false);setSending(false);lock.current=false;retry.current=null;selectedAfterSend.current=null;setParams(preview && nextTree ? {tree:nextTree} : {})
 }
 function prepareRetry(failedRunId: string) {
  const original = session?.messages.find(message => message.role === "user" && message.run_id === failedRunId)
  if (!original?.mode || busy || input.trim() || uploads.length) return
  retry.current = null
  setError(""); setInput(original.text); setMode(original.mode); setUploads(original.uploads || []); setPreparedRetry(failedRunId)
  composer.current?.focus()
 }
 async function uploadFiles(files:FileList|File[]|null){
  if(!files?.length||busy||(selected&&!session))return
  const chosen=Array.from(files);if(picker.current)picker.current.value=""
  if(chosen.length+uploads.length>3||chosen.reduce((sum,file)=>sum+file.size,uploads.reduce((sum,file)=>sum+file.size_bytes,0))>50_000_000){setError(t("chatInput.limit"));return}
  if (preview) setPendingFiles(chosen)
  const current=epoch.current;setUploading(true);setError("")
  try{const room=session||await createRoom();if(current!==epoch.current)return;setSession(room)
   if(selected!==room.id){
    if (draftKey && user) { saveChatDraft(`agenttree.draft.${user.id}.${room.id}`, input); saveChatDraft(draftKey, "") }
    selectedAfterSend.current=room.id;setParams({session:room.id})
   }
   for(const file of chosen){
    setUploadProgress(undefined)
    const saved=await (preview ? api.uploadChatFileWithProgress(room.id,file,setUploadProgress) : api.uploadChatFile(room.id,file))
    if(current!==epoch.current)return
    if(preview) setPendingFiles(previous=>previous.filter(item=>item!==file))
    setUploads(previous=>[...previous,saved])
   }
  }catch(cause){if(current===epoch.current)setError(t(cause instanceof ApiError&&cause.status===413?"chatInput.limit":"chatInput.uploadError"))}
  finally{if(current===epoch.current){setUploading(false);setUploadProgress(undefined)}}
 }
 async function removeUpload(file:ChatUpload){if(!session||busy)return;setUploading(true);try{if (!session.messages.some(message=>message.uploads?.some(upload=>upload.id===file.id))) await api.removeChatUpload(session.id,file.id);setUploads(previous=>previous.filter(item=>item.id!==file.id));retry.current=null}catch{setError(t("chatInput.uploadError"))}finally{setUploading(false)}}
 async function cancel(){
  if((!runId&&!assistantTurnId)||cancelling) return
  setCancelling(true)
  try {
   if(runId) await api.cancelChat(runId)
   else if(sessionId&&assistantTurnId) {
    const current=epoch.current
    const saved=await api.cancelAssistant(sessionId,assistantTurnId)
    if(current===epoch.current){apply(saved);setPartial("");setCancelling(false)}
   }
  } catch { setError(t("workspace.cancelFailed"));setCancelling(false) }
 }
 async function submitClarifications(answers:ClarificationAnswer[]) {
  const version=session?.conversation?.requirements?.version
  if(!sessionId||!version||busy||lock.current) return
  const current=epoch.current
  const key=JSON.stringify([sessionId,version,answers])
  if(clarificationSubmission.current?.key!==key) clarificationSubmission.current={key,id:requestIdentity()}
  lock.current=true;setSending(true);setError("")
  try {
   const saved=await api.submitClarifications(sessionId,version,answers,clarificationSubmission.current.id,i18n.language)
   if(current===epoch.current){apply(saved);clarificationSubmission.current=null}
  } catch { if(current===epoch.current){setError(t("assistantChat.clarificationError"));lock.current=false} }
  finally { if(current===epoch.current)setSending(false) }
 }
 const lifecycleId=session?.lifecycle?.id
 const lifecycleState=session?.lifecycle?.state
 const awaitingCancellation=Boolean(session?.lifecycle?.cancel_requested&&lifecycleState==="TEAM_READY")
 function applyLifecycle(snapshot:TeamLifecycle) {
  setSession(current=>current&&current.id===sessionId?{...current,lifecycle:snapshot}:current)
  lock.current=lifecycleBusy(snapshot.state)||Boolean(runId||assistantTurnId)
 }
 const applyLifecycleEvent=useEffectEvent(applyLifecycle)
 const restoreLifecycle=useEffectEvent(async (id:string, current:number)=>{
  const saved=await api.getChatSession(id)
  if(current===epoch.current) apply(saved)
 })
 useEffect(()=>{
  if(!sessionId||!lifecycleId||(!lifecycleBusy(lifecycleState)&&!awaitingCancellation)) return
  const roomId=sessionId
  const identity=lifecycleId
  const current=epoch.current
  let stopped=false
  let timer:ReturnType<typeof setTimeout>|undefined
  let stream:EventSource|undefined
  async function updateSnapshot(snapshot:TeamLifecycle) {
   if(stopped||current!==epoch.current||snapshot.id!==identity) return
   if(snapshot.state!==lifecycleState||snapshot.run_id!==runId) {
    try { await restoreLifecycle(roomId,current) } catch { /* Retry from the durable resource. */ }
   } else applyLifecycleEvent(snapshot)
  }
  async function poll() {
   try { await updateSnapshot(await api.getTeamLifecycle(roomId,identity)) }
   catch { /* Another poll retries the durable resource. */ }
   if(!stopped) timer=setTimeout(()=>void poll(),1500)
  }
  if(typeof EventSource!=="undefined"){
   stream=new EventSource(`/api/workspace/chats/${encodeURIComponent(roomId)}/lifecycle/${encodeURIComponent(identity)}/events`)
   stream.addEventListener("lifecycle.snapshot",event=>{
    try { void updateSnapshot(JSON.parse(event.data)) } catch { /* The polling snapshot remains authoritative. */ }
   })
  }
  void poll()
  return ()=>{stopped=true;stream?.close();if(timer)clearTimeout(timer)}
 },[sessionId,lifecycleId,lifecycleState,runId,awaitingCancellation])

 async function authorizeTeam(scope:Omit<TeamLifecycleScope,"request_id"|"requirement_version">) {
  const version=session?.conversation?.requirements?.version
  if(!sessionId||!version) throw new Error("Requirement unavailable")
  const current=epoch.current
  const key=JSON.stringify([sessionId,version,scope])
  if(lifecycleSubmission.current?.key!==key) lifecycleSubmission.current={key,id:requestIdentity()}
  const snapshot=await api.authorizeTeamLifecycle(sessionId,{...scope,requirement_version:version,request_id:lifecycleSubmission.current.id})
  if(current===epoch.current) applyLifecycle(snapshot)
 }
 async function changeLifecycle(action:"approve"|"execute"|"cancel"|"retry", approval?:{proposal_id:string;execute:boolean}, research=false, disableKnowledge=false) {
  if(!sessionId||!lifecycleId) throw new Error("Lifecycle unavailable")
  const current=epoch.current
  const key=JSON.stringify([sessionId,lifecycleId,session?.lifecycle?.run_id,research,disableKnowledge])
  if(action==="retry"&&lifecycleRetry.current?.key!==key) lifecycleRetry.current={key,id:requestIdentity()}
  const snapshot=disableKnowledge
    ? await api.changeTeamLifecycle(sessionId,lifecycleId,action,approval,research,
        action==="retry"?lifecycleRetry.current?.id:undefined, true)
    : await api.changeTeamLifecycle(sessionId,lifecycleId,action,approval,research,
        action==="retry"?lifecycleRetry.current?.id:undefined)
  if(current===epoch.current) applyLifecycle(snapshot)
 }
 async function selectTeam(id:string) {
  if(!session||session.conversation_version===undefined||!needsAssistant) { reset(id,true);return }
  const current=epoch.current
  setModelBusy(true);setError("")
  try {
   const saved=await api.switchConversationTeam(session.id,id||null,session.conversation_version)
   if(current===epoch.current) apply(saved)
  } catch { if(current===epoch.current) setError(t("workspace.treeUnavailable")) }
  finally { if(current===epoch.current) setModelBusy(false) }
 }
 function prepareAssistantRetry(replyId: string) {
  const last=session?.messages.at(-1)
  if(last?.id!==replyId||busy||input.trim()||uploads.length) return
  const original=session?.messages.find(message=>message.id===last.in_reply_to)
  if(!original) return
  retry.current=null
  setError("");setInput(original.text);setUploads(original.uploads||[]);setShareFiles(Boolean(original.share));setPreparedRetry(replyId)
  composer.current?.focus()
 }
 async function loadHistory(append=false){
  const request=++historyRequest.current;setHistoryBusy(true);setHistoryError(false)
  try{const offset=append?history.next_offset||0:0;const term=historyQuery.trim();const result=await (archived || teamHistory ? api.chatHistory(offset,term,archived,teamHistory) : api.chatHistory(offset,term));if(request===historyRequest.current)setHistory(previous=>({...result,items:append?[...new Map([...previous.items,...result.items].map(item=>[item.id,item])).values()]:result.items}))}
  catch{if(request===historyRequest.current)setHistoryError(true)}finally{if(request===historyRequest.current)setHistoryBusy(false)}
 }
 const reloadHistory = useEffectEvent(() => { void loadHistory() })
 useEffect(()=>{
  if (!historyOpen) return
  const timer = setTimeout(reloadHistory, historyQuery.trim() ? 180 : 0)
  return () => { clearTimeout(timer); historyRequest.current++ }
 },[historyOpen,historyQuery,session?.updated_at,archived,teamHistory])
 async function toggleArchive(id: string) {
  setArchiving(true)
  try {
   await api.archiveChatSession(id, !archived)
   setHistoryFeedback(t(archived ? "chatFirst.restored" : "chatFirst.archived"))
   setHistoryMenu(undefined)
   setHistory(previous=>({...previous, items: previous.items.filter(item=>item.id!==id)}))
   void loadHistory()
  } catch { setHistoryFeedback(t("chatFirst.archiveError")) }
  finally { setArchiving(false) }
 }
 function closeHistory() {
  setHistoryOpen(false)
  if (preview && panel) {
   const next = new URLSearchParams(params)
   next.delete("panel")
   setParams(next, { replace: true })
  }
 }
 function openConversation(id: string) {
  if(id===selected)return
  setPendingFiles([])
  setParams({session:id});setInputState("");setPreparedRetry("");setSubmissionIssue(undefined);retry.current=null
  if(window.matchMedia?.("(max-width: 760px)").matches)setHistoryOpen(false)
 }
 function historyUpdated(action: HistoryAction, title?: string) {
  setHistoryAction(undefined)
  setHistoryMenu(undefined)
  const ids = new Set(action.items.map(item => item.id))
  if (action.kind === "rename" && title) {
   setSession(value => value && ids.has(value.id) ? {...value,title} : value)
   setHistory(previous => ({...previous,items:previous.items.map(item=>ids.has(item.id)?{...item,title}:item)}))
   setHistoryFeedback(t("conversation.renamed"))
  } else {
   if (ids.has(selected ?? sessionId ?? "")) reset()
   setPickedHistory(previous => previous.filter(id=>!ids.has(id)))
   setHistory(previous => ({...previous,items:previous.items.filter(item=>!ids.has(item.id))}))
   setHistoryFeedback(t("conversation.deleted"))
  }
  void loadHistory()
  if (preview) bumpHistory()
 }
 const selectModelCallback = useEffectEvent((value: string) => { void selectAssistantModel(value) })
 const saveDefaultCallback = useEffectEvent(() => { void saveAssistantDefault() })
 const retryModelsCallback = useEffectEvent(() => { void loadAssistantModels() })
 const handleSelectModel = useCallback((value: string) => { selectModelCallback(value) }, [])
 const handleSaveDefault = useCallback(() => { saveDefaultCallback() }, [])
 const handleRetryModels = useCallback(() => { retryModelsCallback() }, [])
 const modelControlValue = useMemo(() => ({
  models: assistantModels,
  value: preferredModel,
  busy,
  error: modelsError,
  localOnly: Boolean(assistantState?.local_only),
  canConfigureProviders,
  onSelect: handleSelectModel,
  onSaveDefault: handleSaveDefault,
  onRetry: handleRetryModels,
 }), [assistantModels, preferredModel, busy, modelsError, assistantState?.local_only, canConfigureProviders, handleSelectModel, handleSaveDefault, handleRetryModels])
 useEffect(() => {
  if (!preview || !hasTopBarHost) return
  if (needsAssistant) setModelControl(modelControlValue)
  else setModelControl(null)
  return () => setModelControl(null)
 }, [preview, hasTopBarHost, needsAssistant, modelControlValue, setModelControl])
 const newChatCallback = useEffectEvent(() => {
  reset()
  composer.current?.focus()
 })
 const archiveCurrentCallback = useEffectEvent(async (id: string) => {
  await toggleArchive(id)
  if (id === session?.id) reset()
  bumpHistory()
 })
 const handleNewChatFromMenu = useCallback(() => { newChatCallback() }, [])
 const handleArchiveFromMenu = useCallback((id: string) => { void archiveCurrentCallback(id) }, [])
 const handleToggleInspector = useCallback(() => { setInspector(value => !value) }, [])
 const currentSessionHistoryItem = useMemo(() => (
  session ? {
   id: session.id,
   tree_id: session.tree_id,
   title: session.title,
   updated_at: session.updated_at,
   available: true,
   has_active_run: Boolean(session.active_run_id),
  } : null
 ), [session])
 const chatMenuValue = useMemo(() => ({
  sessionItem: currentSessionHistoryItem,
  hasInspector: Boolean(activityRunId || session?.lifecycle),
  inspectorOpen: inspector,
  busy,
  onToggleInspector: handleToggleInspector,
  onNewChat: handleNewChatFromMenu,
  onArchive: handleArchiveFromMenu,
 }), [currentSessionHistoryItem, activityRunId, session?.lifecycle, inspector, busy, handleToggleInspector, handleNewChatFromMenu, handleArchiveFromMenu])
 useEffect(() => {
  if (!preview || !hasTopBarHost) return
  setChatMenuControl(chatMenuValue)
  return () => setChatMenuControl(null)
 }, [preview, hasTopBarHost, chatMenuValue, setChatMenuControl])
 const chosenHistory = history.items.filter(item => pickedHistory.includes(item.id))
 const groups = (["today", "yesterday", "earlier"] as const).map(group => [group,history.items.filter(item=>historyGroup(item.updated_at)===group)] as const).filter(([,items])=>items.length)
 const teamInfo = (catalog?.visible_teams ?? catalog?.trees ?? []).find(item=>item.id===tree)
 const hasCustomOptions = Boolean(tree || mode !== "fast" || (needsAssistant && (approvalPreference !== "manual" || learningPreference !== "off")))
 const canCompose = !busy && !noProvidersConnected && (needsAssistant || ready.some(item => item.id === tree)) && (!selected || Boolean(session))
 useEffect(() => {
  if (!preview) return
  const onPointerDown = (event: PointerEvent) => {
   const details = composerOptions.current
   if (!details?.open) return
   const target = event.target as HTMLElement | null
   if (!target) return
   if (details.contains(target) || target.closest("[role='dialog']")) return
   details.open = false
  }
  const onKeyDown = (event: KeyboardEvent) => {
   if (event.key === "Escape" && composerOptions.current?.open) {
    composerOptions.current.open = false
   }
  }
  document.addEventListener("pointerdown", onPointerDown)
  document.addEventListener("keydown", onKeyDown)
  return () => {
   document.removeEventListener("pointerdown", onPointerDown)
   document.removeEventListener("keydown", onKeyDown)
  }
 }, [preview])
 const [copied, setCopied] = useState("")
 async function copyReply(id: string, text: string) {
  try { await navigator.clipboard.writeText(text); setCopied(id) }
  catch { setError(t("phase42.copyError")) }
 }
 return <section className={`workspace-chat${preview ? " cf-chat" : ""}`} data-history={historyOpen} data-has-messages={Boolean(session?.messages.length || sending)} aria-label={t("nav.chat")}>
   {historyOpen && <section id="chat-history" className="chat-library" aria-label={t("chatUi.history")}>
     <div className="chat-library-head">
       <h2>{t(teamHistory ? "chatFirst.conversationLinks" : preview ? "chatFirst.conversations" : "chatUi.history")}</h2>
       <button className="chat-icon-action" type="button" aria-label={t("common.close")} onClick={closeHistory}><X size={17}/></button>
     </div>
     <label className="chat-library-search"><Search size={15} aria-hidden="true"/>
       <input ref={searchInput} type="search" aria-label={t("chat612.search")} aria-keyshortcuts={preview ? "Control+K Meta+K" : undefined} placeholder={t("chat612.search")} maxLength={120}
         value={historyQuery} onChange={event=>{setHistoryBusy(true);setHistory({items:[],next_offset:null});setPickedHistory([]);setHistoryMenu(undefined);setHistoryQuery(event.target.value)}}/>
       {preview && <kbd aria-hidden="true">Ctrl K</kbd>}
     </label>
     <div className="chat-history-tools">
       {preview && <Button size="sm" variant="ghost" aria-pressed={archived} disabled={archiving} onClick={()=>{
         setArchived(value=>!value);setHistory({items:[],next_offset:null});setHistoryMenu(undefined);setPickedHistory([])
       }}>{t("chatFirst.archivedChats")}</Button>}
       <Button size="sm" variant="ghost" aria-pressed={managing} onClick={()=>{setManaging(!managing);setPickedHistory([]);setHistoryMenu(undefined);if(!managing)void loadHistory()}}>
         {t(managing?"conversation.done":"conversation.manage")}
       </Button>
       {managing && <>
         <Button size="sm" variant="outline" disabled={historyBusy||!history.items.length} onClick={()=>setPickedHistory(history.items.map(item=>item.id))}>{t("conversation.selectAll")}</Button>
         <Button size="sm" variant="ghost" disabled={!chosenHistory.length} onClick={()=>setPickedHistory([])}>{t("conversation.clear")}</Button>
         <Button size="sm" variant="outline" disabled={!chosenHistory.length||historyBusy||sending||uploading||restoring} onClick={()=>setHistoryAction({kind:"delete",items:chosenHistory})}>{t("conversation.deleteSelected",{count:chosenHistory.length})}</Button>
       </>}
     </div>
     {historyFeedback && <p className="chat-history-feedback" role="status">{historyFeedback}</p>}
     <div className="chat-library-list" aria-busy={historyBusy}>
       {historyBusy && !history.items.length && <p role="status">{t("chatUi.historyLoading")}</p>}
       {historyError && <p role="alert">{t("chatUi.historyError")} <button onClick={()=>void loadHistory()}>{t("workspace.retry")}</button></p>}
       {!historyBusy && !history.items.length && !historyError && <p>{t(historyQuery.trim() ? "chat612.noMatches" : "chatUi.historyEmpty")}</p>}
       {[...groups].map(([group, items])=><section key={group}>
         <h3>{t(`chat612.${group}`)}</h3>
         {items.map(item=><div key={item.id} className="chat-history-row">
           {managing && <input type="checkbox" aria-label={t("conversation.select",{title:item.title})} checked={pickedHistory.includes(item.id)}
             onChange={event=>setPickedHistory(previous=>event.target.checked?[...previous,item.id]:previous.filter(id=>id!==item.id))} />}
           <button className="chat-library-item" aria-current={item.id===(selected||session?.id)?"true":undefined}
             disabled={!item.available||sending||uploading} title={item.title} onClick={()=>{setHistoryMenu(undefined);openConversation(item.id)}}>
             <span>{item.title}</span>{!item.available && <small>{t("workspace.treeUnavailable")}</small>}
           </button>
           {!managing && <div className="chat-history-action">
             <button type="button" className="chat-icon-action" aria-expanded={historyMenu===item.id} aria-label={t("conversation.actions",{title:item.title})}
               disabled={sending||uploading||restoring} onClick={()=>setHistoryMenu(value=>value===item.id?undefined:item.id)}
               onKeyDown={event=>{if(event.key==="Escape")setHistoryMenu(undefined)}}><Ellipsis size={17}/></button>
             {historyMenu===item.id && <div className="chat-history-menu" onKeyDown={event=>{if(event.key==="Escape"){event.currentTarget.parentElement?.querySelector("button")?.focus();setHistoryMenu(undefined)}}}>
               <Button size="sm" variant="ghost" onClick={()=>setHistoryAction({kind:"rename",items:[item]})}>{t("conversation.rename")}</Button>
               {preview && <Button size="sm" variant="ghost" disabled={archiving} onClick={()=>void toggleArchive(item.id)}>{t(archived?"chatFirst.restore":"chatFirst.archive")}</Button>}
               <Button size="sm" variant="ghost" onClick={()=>setHistoryAction({kind:"delete",items:[item]})}>{t("conversation.delete")}</Button>
             </div>}
           </div>}
         </div>)}
       </section>)}
       {!managing && history.next_offset!==null && <button className="chat-more-history" disabled={historyBusy} onClick={()=>void loadHistory(true)}>{t("chatUi.loadMore")}</button>}
     </div>
   </section>}
   {historyAction && <ChatHistoryDialog action={historyAction} updated={historyUpdated} openConversation={openConversation}
     close={()=>{setHistoryAction(undefined);setHistoryMenu(undefined)}} />}
   <div className="chat-thread">
     {(!preview || !hasTopBarHost || Boolean(teamInfo?.description) || historyOpen) && <header className="chat-thread-header">
       {(!preview || !hasTopBarHost || historyOpen) && <button className="chat-icon-action" aria-label={t("chatUi.history")} title={t("chatUi.history")} aria-expanded={historyOpen} aria-controls={historyOpen?"chat-history":undefined}
         onClick={()=>{if(historyOpen) closeHistory();else setHistoryOpen(true)}}>{preview ? <History size={18}/> : <PanelLeft size={18}/>}</button>}
       {preview ? (
         <>
           {!hasTopBarHost && needsAssistant ? <TopBarModelSelector control={modelControlValue} /> : <strong className="cf-thread-title">{session?.title || t("workspace.newChat")}</strong>}
         </>
       ) :
         <button className="chat-new-action" disabled={sending||uploading||restoring} aria-label={t("workspace.newChat")} title={t("workspace.newChat")}
           onClick={()=>{reset();composer.current?.focus()}}><Plus size={18}/><span>{t("workspace.newChat")}</span></button>}
       {preview && !hasTopBarHost && (activityRunId || session?.lifecycle) && <button className="chat-icon-action cf-inspector-toggle" type="button"
         aria-label={t("chatFirst.inspector")} aria-expanded={inspector} onClick={()=>setInspector(value=>!value)}><PanelRight size={18}/></button>}
       <div className="chat-team-control" hidden={preview}>
        {!preview && <>
         <ChatTeamPicker teams={catalog?.visible_teams ?? catalog?.trees ?? []} teamId={tree}
           busy={busy} hasConversation={Boolean(session?.messages.length || uploads.length)}
           recentIds={[...new Set(history.items.map(item => item.tree_id).filter((id): id is string => id !== null))]}
           onSelect={id => void selectTeam(id)} sameConversation={Boolean(session&&needsAssistant)} accessStatus={catalog?.access_status}
           retryCatalog={()=>void reload()} /></>}
       </div>
       {teamInfo?.description && <details className="chat-team-details" key={tree}>
         <summary className="chat-icon-action" aria-label={t("chat612.teamInfo")} title={t("chat612.teamInfo")}><Info size={17}/></summary>
         <div><strong>{teamInfo.name}</strong><p>{teamInfo.description}</p></div>
       </details>}
       {!preview && (tree||assistantState?.requirements?.status==="ready") && <div className="chat-mode-control">
         <Select className="chat-mode" aria-label={t("workspace.mode")} title={t(`workspace.${mode}`)} value={mode} disabled={busy} onChange={event=>setMode(event.target.value as ExecutionMode)}>
           <option value="fast">{t("phase61.mode.fast")}</option><option value="deep">{t("phase61.mode.deep")}</option>
         </Select>
       </div>}
     </header>}
     <div className="chat-transcript" ref={transcript} role="log" aria-label={t("workspace.conversation")} aria-live="polite" onScroll={event=>{
       const panel=event.currentTarget
       pinned.current=panel.scrollHeight-panel.clientHeight-panel.scrollTop<112
       setShowLatest(!pinned.current)
     }}>
       {restoring ? <MotionLoading scene="chat" label={t("chatUi.historyLoading")}/> : !session?.messages.length && !sending && (
         noProvidersConnected ? (
           <ProviderEmptyState canConfigure={canConfigureProviders} busy={modelBusy} onRetry={handleRetryModels} />
         ) : (
         <section className="chat-welcome">
           {preview ? <div className="cf-welcome-mark" aria-hidden="true"><Bot size={28}/></div> : <>
             <WinterStage scene="chat" />
             <div className="chat-intelligence" aria-hidden="true"><i/><i/><i/><IntelligenceCore variant="chat" size={88} active={false}/></div>
           </>}
           <h1>{t(preview && !tree ? "chatFirst.headline" : tree ? "phase42.chatHeadline" : "assistantChat.headline")}</h1>
           <p>{t(preview && !tree ? "chatFirst.intro" : tree ? "workspace.chatHint" : "assistantChat.welcome")}</p>
           <div className="chat-quick-prompts">{suggestions.map(({key,icon:Icon})=><button key={key} disabled={!canCompose} onClick={()=>{
             setInput(t(`workspace.prompt.${key}`));composer.current?.focus()
           }}><Icon size={17} aria-hidden="true"/><span>{t(`workspace.suggestion.${key}`)}</span><ArrowUpRight size={14} aria-hidden="true"/></button>)}</div>
         </section>
         )
       )}
       <div className="chat-message-column">
         {session?.messages.map(message => {
           const assistant = message.role === "assistant"
           const primary = assistant && !message.run_id
           const activePrimary = primary && message.id===assistantTurnId
           const active = Boolean(assistant && runId && message.run_id === runId) || activePrimary
           if (message.status === "running" && !active) return null
           const alerts = message.status === "failed" && !message.text
           const inRequirements = primary && ["CLARIFYING","TEAM_REQUIRED","REQUIREMENTS_READY"].includes(assistantState?.state || "") &&
             message.id===session.messages.at(-1)?.id
           if (inRequirements && !message.input_coverage?.some(file=>file.coverage!=="complete")) return null
           return <article key={message.id} className="chat-turn" data-role={message.role} data-turn-status={message.status}>
             <span className="sr-only">{t(assistant ? "workspace.assistant" : "workspace.you")}</span>
             {assistant && <div className="chat-response-signature" aria-hidden="true"><span className="chat-core-mark">{preview ? <Bot size={19}/> : <><IntelligenceCore variant="chat" size={26} active={false}/><SantaHat /></>}</span><span>{t("workspace.assistant")}</span></div>}
             {assistant && message.run_id && <ChatRunActivity runId={message.run_id} active={active}
               events={message.run_id===activityRunId?liveEvents:undefined} partial={active&&activityRunId===runId?partial:undefined}
               disconnected={active&&disconnected} stopping={active&&cancelling} failed={alerts}
               failureCode={message.failure_code} runLinks={Boolean(user?.is_admin||user?.permissions?.includes("view_executions"))}
               admin={user?.is_admin}/>}
             {activePrimary && <>{partial || activeAssistant?.preview ? <ChatMarkdown text={partial || activeAssistant?.preview || ""}/>
               : <ChatProgressStatus state="sending"/>}
               {disconnected && <p role="status">{t("assistantChat.reconnecting")}</p>}
             </>}
             {!active && <>
               {preview && assistant && message.run_id && <p className="cf-runtime" data-status={message.status}>{t("chatFirst.runtime")}
                 <span>{t(`chatFirst.run.${message.partial_delivery ? "partial" : message.status}`)}</span></p>}
               {message.partial_delivery && <PartialDeliveryNotice delivery={message.partial_delivery} />}
               {!inRequirements && (assistant && message.text ? <ChatMarkdown text={message.text}/> :
                 !alerts && (!primary || message.status==="cancelled") &&
                 <div className={assistant?"chat-turn-status":"chat-user-text"}>{message.text || t(message.status==="cancelled"?"workspace.cancelled":"workspace.noOutput")}</div>)}
               {alerts&&message.attachments?.some(file=>file.body_available)&&<p className="chat-turn-status">{t("chatInput.failedWithFiles")}</p>}
               {!assistant && <ChatUploads sessionId={session.id} files={message.uploads||[]}/>}
               {assistant && message.run_id && <ChatFiles runId={message.run_id} files={message.attachments||[]}/>}
               {primary && message.failure_code && <p role="alert" className="chat-turn-status">{t(`assistantChat.errors.${message.failure_code}`, { defaultValue:t("assistantChat.errors.ASSISTANT_PROVIDER_FAILED") })}</p>}
               {primary && message.input_coverage?.filter(file=>file.coverage!=="complete").map(file=><p key={file.id} className="chat-turn-status">
                 {t(`assistantChat.coverage.${file.coverage}`, {name:file.name,count:file.provided_characters})}
               </p>)}
               {primary && ["failed","cancelled"].includes(message.status) && session.messages.at(-1)?.id===message.id &&
                 <Button type="button" size="sm" variant="ghost" disabled={busy||Boolean(input.trim())||Boolean(uploads.length)}
                   onClick={()=>prepareAssistantRetry(message.id)}>{t("phase61.prepareRetry")}</Button>}
               {assistant && message.text && !inRequirements && <button className="chat-copy-action" type="button" onClick={()=>void copyReply(message.id,message.text)}>
                 <Copy size={15} aria-hidden="true"/>{t(copied===message.id?"phase42.copied":"phase42.copy")}</button>}
               {alerts&&message.run_id&&session.messages.some(item=>item.role==="user"&&item.run_id===message.run_id&&item.mode)&&
                 <Button type="button" size="sm" variant="ghost" disabled={busy||Boolean(input.trim())||Boolean(uploads.length)}
                   onClick={()=>prepareRetry(message.run_id!)}>{t("phase61.prepareRetry")}</Button>}
             </>}
           </article>
         })}
         {assistantState?.requirements && ["CLARIFYING","REQUIREMENTS_READY","TEAM_REQUIRED"].includes(assistantState.state) &&
           <ChatRequirements key={`${sessionId}:${assistantState.requirements.version}`} state={assistantState} busy={busy}
             submit={submitClarifications}/>}
         {session && needsAssistant && <ChatTeamLifecycle
           key={`lifecycle:${session.id}:${assistantState?.requirements?.version ?? 0}`}
           version={assistantState?.requirements?.version} boundTeam={Boolean(session.tree_id)} privateFiles={Boolean(assistantState?.local_only)}
           ready={Boolean(assistantState?.requirements?.status==="ready" && ["TEAM_REQUIRED","REQUIREMENTS_READY"].includes(assistantState.state))}
           mode={mode} busy={busy} lifecycle={session.lifecycle} authorize={authorizeTeam} update={changeLifecycle}
           preferences={preview ? {approval:approvalPreference,knowledge:learningPreference} : undefined}
           canCreate={Boolean(user?.is_admin || (user?.permissions?.includes("manage_trees_agents") && user?.permissions?.includes("manage_providers_models")))}/>}
         {sending&&!runId&&!assistantTurnId&&<ChatProgressStatus state="sending"/>}
       </div>
     </div>
     <footer className="chat-compose-dock" data-state={cancelling?"stopping":busy?"busy":input?"typing":"idle"}>
       {showLatest && <button type="button" className="chat-jump" aria-label={t("chat612.latest")} title={t("chat612.latest")} onClick={scrollToLatest}><ArrowDown size={16}/></button>}
       <ExecutionDiagnostic configurationCode={submissionIssue} admin={user?.is_admin}/>
       {preparedRetry&&input.trim()&&<p role="status" className="chat-compose-note">{t("phase61.retryPrepared")}</p>}
       {catalogError&&tree&&<p role="alert" className="chat-compose-note">{t("workspace.loadError")} <button onClick={()=>void reload()}>{t("workspace.retry")}</button></p>}
       {error&&<p role="alert" className="chat-compose-note">{error}</p>}
       {!preview && needsAssistant && <div className="chat-assistant-settings">
         <div className="chat-assistant-selection">
           <Select aria-label={t("assistantChat.model")} value={preferredModel} disabled={busy||!assistantModels} onChange={event=>void selectAssistantModel(event.target.value)}>
             <option value="">{t("assistantChat.auto")}</option>
             {preferredModel && !assistantModels?.models.some(model=>model.id===preferredModel) && <option value={preferredModel}>{t("assistantChat.unavailable")}</option>}
             {assistantModels?.models.map(model=><option disabled={Boolean(assistantState?.local_only&&!model.local)} key={model.id} value={model.id}>
               {model.label} · {t(model.local ? "assistantChat.local" : "assistantChat.external")}
             </option>)}
           </Select>
           <Button size="sm" variant="ghost" disabled={busy||!assistantModels||preferredModel===(assistantModels.default_model_id ?? "")}
             onClick={()=>void saveAssistantDefault()}>{t("assistantChat.useDefault")}</Button>
         </div>
         {modelsError && <p role="alert" className="chat-compose-note">{t("assistantChat.modelError")} <button onClick={()=>void loadAssistantModels()}>{t("workspace.retry")}</button></p>}
         {assistantModels?.models.length===0 && <p role="status" className="chat-compose-note">{t("assistantChat.errors.ASSISTANT_PROVIDER_REQUIRED")}
           {Boolean(user?.is_admin||user?.permissions?.includes("manage_providers_models")) && <> <Link to="/providers">{t("assistantChat.configure")}</Link></>}
           {" "}<button type="button" onClick={()=>void loadAssistantModels()}>{t("workspace.retry")}</button>
         </p>}
         {assistantState?.local_only && <p className="chat-compose-note">{t("assistantChat.localOnly")}</p>}
       </div>}
       <div className={`chat-composer-shell${preview ? " cf-composer-stage" : ""}`}>
       {preview && <AmbientDust energized={composerFocused || busy} />}
       <form className="chat-composer" data-dragging={dragging} onSubmit={event=>{event.preventDefault();void send()}}
         onFocus={() => setComposerFocused(true)}
         onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setComposerFocused(false) }}
         onDragOver={event=>{if(preview&&event.dataTransfer.types.includes("Files")){event.preventDefault();if(canCompose)setDragging(true)}}}
         onDragLeave={event=>{if(!event.currentTarget.contains(event.relatedTarget as Node|null))setDragging(false)}}
         onDrop={event=>{if(preview&&event.dataTransfer.types.includes("Files")){event.preventDefault();setDragging(false);void uploadFiles(event.dataTransfer.files)}}}>
         {uploads.length>0&&<ul className="chat-upload-selection">{uploads.map(file=><li key={file.id}><Paperclip size={15}/><span>{file.name}<small>
           {file.extraction_status === "ready" && file.excerpt_truncated && file.excerpt_characters != null ? t("chatInput.excerptScope", {count:file.excerpt_characters}) : t(file.extraction_status!=="ready"?"chatInput.unreadable":file.excerpt_truncated?"chatInput.truncated":"chatInput.readable")}
         </small></span><button type="button" disabled={busy} aria-label={t("chatInput.remove",{name:file.name})} onClick={()=>void removeUpload(file)}><X size={15}/></button></li>)}</ul>}
         {needsAssistant && uploads.length>0 && !assistantState?.local_only &&
           <label className="chat-attachment-consent"><input type="checkbox" checked={shareFiles} disabled={busy||Boolean(preparedRetry)}
             onChange={event=>setShareFiles(event.target.checked)}/>{t("assistantChat.shareAttachment")}</label>}
         {uploading&&<p role="status" className="chat-compose-note">{t(uploadProgress === 100 ? "chatFirst.processing" : "chatInput.uploading")}
           {preview && <progress max={100} value={uploadProgress} aria-label={t("chatInput.uploading")}/>}</p>}
         {preview && !uploading && pendingFiles.length > 0 && <div className="chat-compose-note" role="status">
           <span>{t("chatFirst.pendingFiles", {names:pendingFiles.map(file=>file.name).join(", ")})}</span>
           <Button type="button" size="sm" variant="ghost" disabled={busy} onClick={()=>void uploadFiles(pendingFiles)}>{t("workspace.retry")}</Button>
           <Button type="button" size="sm" variant="ghost" disabled={busy} onClick={()=>setPendingFiles([])}>{t("conversation.clear")}</Button>
         </div>}
         <textarea ref={composer} aria-label={t("workspace.message")} placeholder={t("workspace.placeholder")} value={input} maxLength={65536}
           disabled={!canCompose} rows={1} onChange={event=>setInput(event.target.value)} onKeyDown={event=>{
             if(event.key==="Enter"&&!event.shiftKey&&!event.nativeEvent.isComposing){event.preventDefault();void send()}
           }}/>
         <div className="chat-compose-bar">
           <input ref={picker} type="file" multiple hidden aria-label={t("chatInput.attach")} onChange={event=>void uploadFiles(event.target.files)}/>
           <button className="chat-icon-action" type="button" disabled={!canCompose} aria-label={t("chatInput.attach")} title={t("chatInput.hint")} onClick={()=>picker.current?.click()}><Paperclip size={18}/></button>
           <ChatDictation disabled={!canCompose} scope={selected||tree} onText={words=>setInput((input+(input?" ":"")+words).slice(0,65536))}/>
           {preview && <details ref={composerOptions} className="cf-composer-options">
             <summary
               className="chat-icon-action cf-options-trigger"
               data-customized={hasCustomOptions ? "true" : "false"}
               aria-label={t("chatFirst.options")}
               title={t("chatFirst.options")}
             >
               <SlidersHorizontal size={17} />
               {hasCustomOptions && <span className="cf-option-dot" aria-hidden="true" />}
             </summary>
             <div className="cf-option-menu">
               <div className="cf-option-head">
                 <div className="cf-option-head-title">
                   <SlidersHorizontal size={14} aria-hidden="true" />
                   <strong>{t("chatFirst.composerOptions.title")}</strong>
                 </div>
                 <button
                   type="button"
                   className="cf-option-close"
                   aria-label={t("common.close")}
                   onClick={() => { if (composerOptions.current) composerOptions.current.open = false }}
                 >
                   <X size={14} aria-hidden="true" />
                 </button>
               </div>

               <div className="cf-option-section">
                 <div className="cf-option-label-row">
                   <span className="cf-option-label"><Users size={13} aria-hidden="true" />{t("chatFirst.composerOptions.teamLabel")}</span>
                   <span className="cf-option-state-pill" data-active={Boolean(teamInfo) ? "true" : "false"}>
                     {teamInfo ? teamInfo.name : t("chatFirst.composerOptions.teamAuto")}
                   </span>
                 </div>
                 <ChatTeamPicker teams={catalog?.visible_teams ?? catalog?.trees ?? []} teamId={tree}
                   busy={busy} hasConversation={Boolean(session?.messages.length || uploads.length)} recentIds={[]}
                   onSelect={id=>void selectTeam(id)} sameConversation={Boolean(session&&needsAssistant)}
                   accessStatus={catalog?.access_status} retryCatalog={()=>void reload()} />
                 <p className="cf-option-help">{t("chatFirst.composerOptions.teamHelp")}</p>
               </div>

               <div className="cf-option-section">
                 <div className="cf-option-label-row">
                   <span className="cf-option-label"><Gauge size={13} aria-hidden="true" />{t("chatFirst.composerOptions.modeLabel")}</span>
                 </div>
                 <div className="cf-segmented" role="group" aria-label={t("workspace.mode")}>
                   <button type="button" disabled={busy} aria-pressed={mode === "fast"} onClick={() => setMode("fast")}>
                     {t("chatFirst.composerOptions.modeFast")}
                   </button>
                   <button type="button" disabled={busy} aria-pressed={mode === "deep"} onClick={() => setMode("deep")}>
                     {t("chatFirst.composerOptions.modeDeep")}
                   </button>
                 </div>
                 <p className="cf-option-help">
                   {t(mode === "deep" ? "chatFirst.composerOptions.modeDeepHelp" : "chatFirst.composerOptions.modeFastHelp")}
                 </p>
               </div>

               {needsAssistant && <>
                 <div className="cf-option-section">
                   <div className="cf-option-label-row">
                     <span className="cf-option-label"><ShieldCheck size={13} aria-hidden="true" />{t("chatFirst.composerOptions.approvalLabel")}</span>
                   </div>
                   <div className="cf-segmented" role="group" aria-label={t("teamLifecycle.approvalMode")}>
                     <button type="button" disabled={busy} aria-pressed={approvalPreference === "manual"} onClick={() => setApprovalPreference("manual")}>
                       {t("chatFirst.composerOptions.approvalManual")}
                     </button>
                     <button type="button" disabled={busy} aria-pressed={approvalPreference === "automatic"} onClick={() => setApprovalPreference("automatic")}>
                       {t("chatFirst.composerOptions.approvalAuto")}
                     </button>
                   </div>
                   <p className="cf-option-help">
                     {t(approvalPreference === "automatic" ? "chatFirst.composerOptions.approvalAutoHelp" : "chatFirst.composerOptions.approvalManualHelp")}
                   </p>
                 </div>

                 <div className="cf-option-section">
                   <div className="cf-option-label-row">
                     <span className="cf-option-label"><BookOpen size={13} aria-hidden="true" />{t("chatFirst.composerOptions.knowledgeLabel")}</span>
                   </div>
                   <div className="cf-segmented cf-segmented-3" role="group" aria-label={t("assistantChat.knowledge")}>
                     <button type="button" disabled={busy} aria-pressed={learningPreference === "off"} onClick={() => setLearningPreference("off")}>
                       {t("chatFirst.composerOptions.knowledgeOff")}
                     </button>
                     <button type="button" disabled={busy} aria-pressed={learningPreference === "reuse"} onClick={() => setLearningPreference("reuse")}>
                       {t("chatFirst.composerOptions.knowledgeReuse")}
                     </button>
                     <button type="button" disabled={busy} aria-pressed={learningPreference === "research"} onClick={() => setLearningPreference("research")}>
                       {t("chatFirst.composerOptions.knowledgeResearch")}
                     </button>
                   </div>
                   <p className="cf-option-help">
                     {t(
                       learningPreference === "research"
                         ? "chatFirst.composerOptions.knowledgeResearchHelp"
                         : learningPreference === "reuse"
                           ? "chatFirst.composerOptions.knowledgeReuseHelp"
                           : "chatFirst.composerOptions.knowledgeOffHelp",
                     )}
                   </p>
                 </div>
               </>}
             </div>
           </details>}
           {runId||assistantTurnId?<button type="button" className="chat-send" data-stop="true" aria-label={t("workspace.stop")} disabled={cancelling} onClick={()=>void cancel()}><Square size={15} fill="currentColor"/></button>
             :<button type="submit" className="chat-send" aria-label={t("workspace.send")} disabled={!canCompose||!input.trim()}><ArrowUp size={21}/></button>}
         </div>
       </form>
       {!preview && <FloatingAssistants inChat/>}
       </div>
       <p className="chat-compose-footnote">{t(preview ? "chatFirst.composerHint" : "chatInput.hint")}</p>
     </footer>
   </div>
   {preview && inspector && <aside className="cf-inspector" aria-label={t("chatFirst.inspector")}>
     <header><h2>{t("chatFirst.inspector")}</h2><button type="button" className="chat-icon-action" aria-label={t("common.close")} onClick={()=>setInspector(false)}><X size={17}/></button></header>
     {session?.lifecycle && <p>{t(`teamLifecycle.states.${session.lifecycle.state}`, { defaultValue: session.lifecycle.state })}</p>}
     {activityRunId && (user?.is_admin || user?.permissions?.includes("view_executions")) && <Link to={`/executions/${activityRunId}`}>{t("nav.runs")} <ArrowUpRight size={14}/></Link>}
     {liveEvents.length > 0 && <ol>{describeChatActivity(liveEvents).milestones.map(({event, step, sequence})=><li key={sequence}>{event.agent_name && <strong>{event.agent_name} · </strong>}{t(`chatProgress.milestone.${step}`)}</li>)}</ol>}
   </aside>}
 </section>
}
