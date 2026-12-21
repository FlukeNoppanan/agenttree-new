import {act,fireEvent,render,screen,waitFor,within} from "@testing-library/react"
import {MemoryRouter, Route, Routes} from "react-router-dom"
import {afterEach,beforeEach,expect,it,vi} from "vitest"
import i18n from "@/i18n"
import {api, type LiveEvent} from "@/lib/api"
import {WorkspacePage,AppsPage} from "./workspace"
import {UserChatPage} from "./user-chat"
import {AppLauncher} from "@/components/workspace-apps"
import {ProductExperience} from "@/components/chat-first/experience"
vi.mock("@/auth",()=>({useAuth:()=>({user:{id:"user-1",username:"reader",permissions:[]},can:()=>false})}))
vi.mock("@/components/chat-first/layout",async()=>({ChatFirstLayout:(await import("react-router-dom")).Outlet}))
const catalog={trees:[{id:"tree-1",name:"Writing assistant",description:"Helps write",ready:true},{id:"draft",name:"Draft assistant",description:"",ready:false}],cli_download:"/api/workspace/downloads/cli",cli_version:"0.1.0"}
beforeEach(async()=>{vi.restoreAllMocks();await i18n.changeLanguage("en");vi.spyOn(api,"workspaceCatalog").mockResolvedValue(catalog);vi.spyOn(api,"assistantModels").mockResolvedValue({models:[{id:"model-1",label:"Assistant One",provider_type:"ollama",local:true}],default_model_id:null})})
afterEach(()=>vi.unstubAllGlobals())
function mount(page:React.ReactNode, path="/"){return render(<MemoryRouter initialEntries={[path]}>{page}</MemoryRouter>)}
it("shows all apps and downloads without developer grants",async()=>{mount(<WorkspacePage/>);expect(await screen.findByText("Writing assistant")).toBeInTheDocument();expect(screen.queryByText("AgentTree Chat")).not.toBeInTheDocument();expect(screen.getByText("Case Study Apps")).toBeInTheDocument();expect(screen.queryByText("Draft assistant")).not.toBeInTheDocument();expect(screen.getByRole("link",{name:/Download CLI/})).toHaveAttribute("href",catalog.cli_download)})
it("keeps apps visible when no Tree is granted",async()=>{vi.spyOn(api,"workspaceCatalog").mockResolvedValue({...catalog,trees:[]});mount(<WorkspacePage/>);expect(await screen.findByText(/No ready Trees/)).toBeInTheDocument();expect(screen.getAllByRole("link",{name:/Start chatting/})).toHaveLength(1)})
it("does not invent a download when no package is available",async()=>{vi.spyOn(api,"workspaceCatalog").mockResolvedValue({...catalog,cli_download:null});mount(<AppsPage/>);await screen.findByText(/not an .exe installer/);expect(screen.queryByRole("link",{name:/Download CLI/})).not.toBeInTheDocument()})
it("keeps chat outside the app launcher",async()=>{mount(<AppLauncher/>);fireEvent.click(screen.getByRole("button",{name:"Open app launcher"}));expect(screen.getByRole("dialog")).toBeInTheDocument();expect(screen.queryByRole("link",{name:"AgentTree Chat"})).not.toBeInTheDocument()})
const saved={id:"room-1",tree_id:"tree-1",title:"Hello",messages:[{id:"q",role:"user" as const,text:"Hello",status:"completed",run_id:"run-1"},{id:"a",role:"assistant" as const,text:"Here is your answer",status:"completed",run_id:"run-1"}],active_run_id:null,created_at:"2026-10-09",updated_at:"2026-10-09"}
it("closes the Chat-first options after sending so the next chat action is reachable",async()=>{
 const primary={...saved,tree_id:null,conversation:{state:"DIRECT_CHAT"},messages:saved.messages.map(message=>({...message,run_id:null}))}
 vi.spyOn(api,"createChatSession").mockResolvedValue({...primary,messages:[]})
 vi.spyOn(api,"sendChatMessage").mockResolvedValue(primary)
 vi.spyOn(api,"getChatSession").mockResolvedValue(primary)
 render(<MemoryRouter initialEntries={["/chat?layout=chat-first"]}><Routes>
  <Route element={<ProductExperience loading={null}/>}><Route path="chat" element={<UserChatPage/>}/></Route>
 </Routes></MemoryRouter>)
 try {
  const summary=await screen.findByLabelText("Team and execution options")
  const options=summary.closest("details")!
  options.open=true
  fireEvent.change(screen.getByRole("textbox",{name:"Your message"}),{target:{value:"Hello"}})
  fireEvent.click(screen.getByRole("button",{name:"Send message"}))
  expect(options).not.toHaveAttribute("open")
  expect(await screen.findByText("Here is your answer")).toBeInTheDocument()
 } finally { localStorage.removeItem("agenttree.experience.user-1") }
})
it("persists a turn, starts a new room and reopens the saved history",async()=>{
 const secureOnly=vi.spyOn(crypto,"randomUUID").mockImplementation(()=>{throw new Error("Unavailable on HTTP LAN")});vi.spyOn(api,"createChatSession").mockResolvedValue({...saved,messages:[]});vi.spyOn(api,"sendChatMessage").mockResolvedValue(saved);vi.spyOn(api,"getChatSession").mockResolvedValue(saved);vi.spyOn(api,"chatHistory").mockResolvedValue({items:[{id:saved.id,tree_id:saved.tree_id,title:saved.title,updated_at:saved.updated_at,available:true}],next_offset:null})
 mount(<UserChatPage/>,"/chat?tree=tree-1");await waitFor(()=>expect(screen.getByRole("button",{name:"Choose Tree"})).toHaveTextContent("Writing assistant"));fireEvent.change(screen.getByRole("textbox"),{target:{value:"Hello"}});fireEvent.click(screen.getByRole("button",{name:"Send message"}));expect(await screen.findByText("Here is your answer")).toBeInTheDocument();expect(api.sendChatMessage).toHaveBeenCalledWith("room-1","Hello","fast",expect.stringMatching(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/),[]);expect(secureOnly).not.toHaveBeenCalled()
 fireEvent.click(screen.getByRole("button",{name:"New chat"}));await waitFor(()=>expect(screen.queryByText("Here is your answer")).not.toBeInTheDocument());fireEvent.click(screen.getByRole("button",{name:"Chat history"}));fireEvent.click(await screen.findByRole("button",{name:/^Hello$/}));expect(await screen.findByText("Here is your answer")).toBeInTheDocument();expect(api.getChatSession).toHaveBeenCalledWith("room-1")
})
it("restores the saved room after page reload",async()=>{vi.spyOn(api,"getChatSession").mockResolvedValue(saved);render(<MemoryRouter initialEntries={["/chat?session=room-1"]}><UserChatPage/></MemoryRouter>);expect(await screen.findByText("Here is your answer")).toBeInTheDocument()})
it("keeps input if submission fails and reuses the turn identity on retry",async()=>{
 vi.spyOn(api,"createChatSession").mockResolvedValue({...saved,messages:[]});const send=vi.spyOn(api,"sendChatMessage").mockRejectedValueOnce(new Error("internal detail")).mockResolvedValue(saved);vi.spyOn(api,"getChatSession").mockResolvedValue(saved)
 mount(<UserChatPage/>,"/chat?tree=tree-1");await waitFor(()=>expect(screen.getByRole("button",{name:"Choose Tree"})).toHaveTextContent("Writing assistant"));fireEvent.change(screen.getByRole("textbox"),{target:{value:"Try this"}});fireEvent.click(screen.getByRole("button",{name:"Send message"}));expect(await screen.findByRole("alert")).toHaveTextContent("Could not send your message");expect(screen.getByRole("textbox")).toHaveValue("Try this");fireEvent.click(screen.getByRole("button",{name:"Send message"}));await screen.findByText("Here is your answer");expect(send.mock.calls[0][3]).toBe(send.mock.calls[1][3]);expect(api.createChatSession).toHaveBeenCalledTimes(1)
})
it("lets a user chat without a ready Tree and saves the assistant default",async()=>{
 vi.spyOn(api,"workspaceCatalog").mockResolvedValue({...catalog,trees:[]})
 const primary={...saved,tree_id:null,conversation:{state:"DIRECT_CHAT",model_id:"model-1"},messages:saved.messages.map(message=>({...message,run_id:null}))}
 const create=vi.spyOn(api,"createChatSession").mockResolvedValue({...primary,messages:[]})
 const send=vi.spyOn(api,"sendChatMessage").mockResolvedValue(primary)
 const save=vi.spyOn(api,"saveAssistantPreference").mockResolvedValue({default_model_id:"model-1"})
 mount(<UserChatPage/>)
 const pill=await screen.findByRole("button",{name:"Primary Assistant model"})
 fireEvent.click(pill)
 const listbox=await screen.findByRole("listbox",{name:"Primary Assistant model"})
 fireEvent.click(within(listbox).getByRole("option",{name:/Assistant One/}))
 fireEvent.click(pill)
 const reopened=await screen.findByRole("listbox",{name:"Primary Assistant model"})
 fireEvent.click(within(reopened).getByRole("button",{name:"Use as default"}))
 await waitFor(()=>expect(save).toHaveBeenCalledWith("model-1"))
 fireEvent.click(pill)
 const afterSave=await screen.findByRole("listbox",{name:"Primary Assistant model"})
 await waitFor(()=>expect(within(afterSave).queryByRole("button",{name:"Use as default"})).not.toBeInTheDocument())
 fireEvent.change(screen.getByRole("textbox",{name:"Your message"}),{target:{value:"Hello"}})
 fireEvent.click(screen.getByRole("button",{name:"Send message"}))
 expect(await screen.findByText("Here is your answer")).toBeInTheDocument()
 expect(create).toHaveBeenCalledWith(null,"model-1")
 expect(send).toHaveBeenCalledWith("room-1","Hello","fast",expect.any(String),[],undefined,
   {retry_of_assistant_id:undefined,share_attachments_with_cloud:false})
})
it("resumes watching a pending room and allows starting another chat",async()=>{
 const get=vi.spyOn(api,"getChatSession").mockResolvedValue({...saved,active_run_id:"pending",messages:[saved.messages[0],{...saved.messages[1],text:"",status:"running"}]})
 vi.spyOn(api,"chatRun").mockResolvedValue({status:"running"} as Awaited<ReturnType<typeof api.chatRun>>)
 render(<MemoryRouter initialEntries={["/chat?session=room-1"]}><UserChatPage/></MemoryRouter>)
 await screen.findAllByText("Hello");await waitFor(()=>expect(api.chatRun).toHaveBeenCalledWith("pending"));expect(screen.getByRole("textbox")).toBeDisabled();expect(screen.getByRole("button",{name:"Stop execution"})).toBeInTheDocument();expect(screen.getByRole("button",{name:"Choose Tree"})).toBeDisabled()
 fireEvent.click(screen.getByRole("button",{name:"New chat"}));await waitFor(()=>expect(screen.getByRole("textbox")).not.toBeDisabled());expect(get).toHaveBeenCalledTimes(1)
})
it("shows live milestones in plain language, streams only the answer, and keeps activity open when the reply is saved",async()=>{
 const stream = new EventTarget()
 const close = vi.fn()
 const listen = vi.fn(stream.addEventListener.bind(stream))
 vi.stubGlobal("EventSource", class {
  addEventListener = listen
  close = close
 })
 const running = {...saved, active_run_id:"run-1", messages:[saved.messages[0],{...saved.messages[1],text:"",status:"running"}]}
 const room = vi.spyOn(api,"getChatSession").mockResolvedValue(running)
 const run = vi.spyOn(api,"chatRun").mockResolvedValue({status:"running"} as Awaited<ReturnType<typeof api.chatRun>>)
 const activity = (sequence: number, type: string, metadata = {}): LiveEvent => ({
  sequence, type, agent_id:"agent", agent_name:"Internal agent", payload:{ metadata }, created_at:"2026-11-28T08:00:00Z",
 })
 const emit = (type: string, data: object) => stream.dispatchEvent(new MessageEvent(type,{data:JSON.stringify(data)}))
 const plan = activity(2,"execution.phase.started",{phase:"planning"})
 const wait = activity(3,"provider.wait.started",{traffic_request_id:"r",provider:"Cerebras",wait_seconds:4})
 const resume = activity(4,"provider.wait.resumed",{traffic_request_id:"r"})
 const answer = activity(5,"operation.in_flight",{operation_type:"root.synthesis"})
 const done = activity(6,"execution.completed")
 vi.spyOn(api,"chatRunEvents").mockResolvedValue({events:[plan,wait,resume,answer,done],next_after:6,has_more:false})
 render(<MemoryRouter initialEntries={["/chat?session=room-1"]}><UserChatPage/></MemoryRouter>)
 await screen.findByText("Got your message. Getting started…")
 await waitFor(() => expect(listen).toHaveBeenCalledWith("execution.event", expect.any(Function)))
 act(()=>{
  emit("execution.event",plan)
  emit("execution.event",plan)
  emit("execution.event",wait)
 })
 expect(await screen.findByText("This is taking a little longer than usual…")).toBeVisible()
 fireEvent.click(screen.getByText("Activity"))
 expect(await screen.findByText("Paused briefly before continuing")).toBeVisible()
 expect(screen.getAllByText("Started looking over the request")).toHaveLength(1)
 expect(screen.queryByText(/Cerebras|Internal agent/)).not.toBeInTheDocument()
 act(()=>{
  emit("execution.event",resume)
  emit("execution.event",answer)
  emit("agent.output.delta",{role:"specialist",sequence:1,delta:"Intermediate work"})
  emit("agent.output.delta",{role:"root",sequence:2,operation_id:"op",attempt:1,delta:"First draft"})
  emit("agent.output.delta",{role:"root",sequence:3,operation_id:"op",attempt:2,delta:"Saved answer"})
  emit("agent.output.delta",{role:"root",sequence:3,operation_id:"op",attempt:2,delta:"Replay"})
 })
 expect(screen.getByText("Writing the answer…")).toBeVisible()
 expect(screen.getByText("Saved answer")).toBeVisible()
 expect(screen.queryByText(/Intermediate work|First draft|Replay/)).not.toBeInTheDocument()
 room.mockResolvedValue(saved)
 run.mockResolvedValue({status:"completed"} as Awaited<ReturnType<typeof api.chatRun>>)
 expect(await screen.findByText("Here is your answer",{},{timeout:4000})).toBeVisible()
 expect(screen.queryByText("Saved answer")).not.toBeInTheDocument()
 expect(await screen.findByText("Finished the task")).toBeVisible()
})
it("loads historical activity only when opened and follows the private run's event pages",async()=>{
 await i18n.changeLanguage("th")
 vi.spyOn(api,"getChatSession").mockResolvedValue(saved)
 const record = (sequence:number,type:string):LiveEvent => ({
  sequence,type,agent_id:null,agent_name:null,payload:{},created_at:"2026-11-28T08:00:00Z",
 })
 const events = vi.spyOn(api,"chatRunEvents")
  .mockResolvedValueOnce({events:[record(2,"execution.queued")],next_after:2,has_more:true})
  .mockResolvedValueOnce({events:[record(3,"execution.completed")],next_after:3,has_more:false})
 render(<MemoryRouter initialEntries={["/chat?session=room-1"]}><UserChatPage/></MemoryRouter>)
 expect(await screen.findByText("Here is your answer")).toBeVisible()
 expect(events).not.toHaveBeenCalled()
 fireEvent.click(screen.getByText("กิจกรรม"))
 expect(await screen.findByText("ได้รับข้อความแล้ว")).toBeVisible()
 expect(screen.getByText("ทำงานเสร็จแล้ว")).toBeVisible()
 expect(events).toHaveBeenNthCalledWith(2,"run-1",2,expect.any(AbortSignal))
})
it("keeps the history side panel open while switching rooms and chatting",async()=>{
 vi.spyOn(api,"getChatSession").mockResolvedValue(saved);vi.spyOn(api,"chatHistory").mockResolvedValue({items:[{id:saved.id,tree_id:saved.tree_id,title:saved.title,updated_at:saved.updated_at,available:true}],next_offset:null})
 render(<MemoryRouter initialEntries={["/chat?session=room-1"]}><UserChatPage/></MemoryRouter>);await screen.findByText("Here is your answer")
 fireEvent.click(screen.getByRole("button",{name:"Chat history"}));expect(await screen.findByRole("region",{name:"Chat history"})).toBeInTheDocument();fireEvent.click(await screen.findByRole("button",{name:/^Hello$/}));expect(screen.getByRole("region",{name:"Chat history"})).toBeInTheDocument()
 fireEvent.click(screen.getByRole("button",{name:"New chat"}));await waitFor(()=>expect(screen.getByRole("textbox")).toBeEnabled());fireEvent.change(screen.getByRole("textbox"),{target:{value:"Another task"}});expect(screen.getByRole("button",{name:"Send message"})).toBeEnabled();expect(screen.getByRole("region",{name:"Chat history"})).toBeInTheDocument()
 fireEvent.click(screen.getByRole("button",{name:"Chat history"}));expect(screen.queryByRole("region",{name:"Chat history"})).not.toBeInTheDocument()
})
it("renders file downloads directly below an older saved reply",async()=>{
 vi.spyOn(api,"getChatSession").mockResolvedValue({...saved,messages:[saved.messages[0],{...saved.messages[1],attachments:[{id:"file-1",name:"AI-Agent-summary.md",media_type:"text/markdown",size_bytes:32,body_available:true}]}]})
 render(<MemoryRouter initialEntries={["/chat?session=room-1"]}><UserChatPage/></MemoryRouter>);expect(await screen.findByRole("button",{name:"Download AI-Agent-summary.md"})).toBeInTheDocument();expect(screen.getByText("AI-Agent-summary.md").closest("article")).toHaveTextContent("Here is your answer")
})
it("attaches a file, preserves it on submission failure and sends its private identity",async()=>{
 const file={id:"file-1",name:"notes.txt",size_bytes:12,media_type:"text/plain",extraction_status:"ready",excerpt_truncated:false}
 vi.spyOn(api,"createChatSession").mockResolvedValue({...saved,messages:[]});vi.spyOn(api,"uploadChatFileWithProgress").mockResolvedValue(file)
 const send=vi.spyOn(api,"sendChatMessage").mockRejectedValueOnce(new Error("offline")).mockResolvedValue(saved);vi.spyOn(api,"getChatSession").mockResolvedValue(saved)
 const {container}=mount(<UserChatPage/>,"/chat?tree=tree-1");await waitFor(()=>expect(screen.getByRole("button",{name:"Choose Tree"})).toHaveTextContent("Writing assistant"))
 await waitFor(()=>expect(screen.getByRole('button',{name:'Attach files'})).toBeEnabled());fireEvent.change(container.querySelector('input[type="file"]')!,{target:{files:[new File(["Source facts"],"notes.txt")]}})
 await screen.findByText("notes.txt");await waitFor(()=>expect(screen.getByRole("button",{name:"Attach files"})).toBeEnabled())
 fireEvent.change(screen.getByRole("textbox"),{target:{value:"Summarize"}});fireEvent.click(screen.getByRole("button",{name:"Send message"}))
 await screen.findByRole("alert");expect(screen.getByText("notes.txt")).toBeInTheDocument()
 fireEvent.click(screen.getByRole("button",{name:"Send message"}));await screen.findByText("Here is your answer")
 expect(send.mock.calls[0][4]).toEqual(["file-1"]);expect(send.mock.calls[1][3]).toBe(send.mock.calls[0][3]);expect(api.uploadChatFileWithProgress).toHaveBeenCalledTimes(1)
})
it("rejects oversized files before uploading",async()=>{
 const upload=vi.spyOn(api,"uploadChatFileWithProgress");const {container}=mount(<UserChatPage/>,"/chat?tree=tree-1");await waitFor(()=>expect(screen.getByRole("button",{name:"Choose Tree"})).toHaveTextContent("Writing assistant"))
 const file=new File(["tiny"],"oversized.bin");Object.defineProperty(file,"size",{value:50_000_001})
 await waitFor(()=>expect(screen.getByRole('button',{name:'Attach files'})).toBeEnabled());fireEvent.change(container.querySelector('input[type="file"]')!,{target:{files:[file]}})
 expect(await screen.findByRole("alert")).toHaveTextContent("50 MB");expect(upload).not.toHaveBeenCalled()
})
it("shows created-but-unreviewed files and the specific historical routing failure",async()=>{
 vi.spyOn(api,"getChatSession").mockResolvedValue({...saved,messages:[saved.messages[0],{...saved.messages[1],text:"",status:"failed",failure_code:"NO_MATCHING_AGENT",attachments:[{id:"a1",name:"summary.txt",size_bytes:4500,media_type:"text/plain",body_available:true}]}]})
 render(<MemoryRouter initialEntries={["/chat?session=room-1"]}><UserChatPage/></MemoryRouter>)
 expect(await screen.findByText(/files below were created/)).toBeInTheDocument();expect(screen.getByText(/no suitable Agent/)).toBeInTheDocument();expect(screen.getByRole("button",{name:"Download summary.txt"})).toBeEnabled()
})

it("restores the saved Deep mode rather than displaying Fast after reload",async()=>{
 vi.spyOn(api,"getChatSession").mockResolvedValue({...saved,messages:[{...saved.messages[0],mode:"deep"},saved.messages[1]]})
 render(<MemoryRouter initialEntries={["/chat?session=room-1"]}><UserChatPage/></MemoryRouter>);await screen.findByText("Here is your answer")
 const options=screen.getByLabelText("Team and execution options").closest("details")!
 options.open=true
 const group=within(options).getByRole("group",{name:"Working mode"})
 expect(within(group).getByRole("button",{name:"Deep"})).toHaveAttribute("aria-pressed","true")
 expect(within(group).getByRole("button",{name:"Fast"})).toHaveAttribute("aria-pressed","false")
})


it("explains missing action permission and reloads grants without a page refresh",async()=>{
 const catalog=vi.spyOn(api,"workspaceCatalog").mockResolvedValueOnce({trees:[],cli_download:null,cli_version:"0.1.0",access_status:"use_permission_required"}).mockResolvedValue({trees:[{id:"t1",name:"Writing assistant",description:"",ready:true}],cli_download:null,cli_version:"0.1.0",access_status:"ready"})
 mount(<UserChatPage/>);fireEvent.click(screen.getByRole("button",{name:"Choose Tree"}))
 expect(await screen.findByText(/Your account has no chat permission/)).toBeInTheDocument()
 fireEvent.click(screen.getByRole("button",{name:"Try again"}))
 fireEvent.click(await screen.findByRole("button",{name:"Choose team"}))
 await waitFor(()=>expect(screen.getByRole("button",{name:"Choose Tree"})).toHaveTextContent("Writing assistant"))
 expect(catalog).toHaveBeenCalledTimes(2)
})
it("distinguishes missing Tree grants from a Tree that is not ready",async()=>{
 vi.spyOn(api,"workspaceCatalog").mockResolvedValue({trees:[{id:"t1",name:"Draft helper",description:"",ready:false}],cli_download:null,cli_version:"0.1.0",access_status:"trees_not_ready"});mount(<UserChatPage/>);fireEvent.click(screen.getByRole("button",{name:"Choose Tree"}));expect(await screen.findByText(/Your allowed Trees are not ready yet/)).toBeInTheDocument();expect(screen.queryByRole("button",{name:"Choose team"})).not.toBeInTheDocument()
})

it("submits typed clarification choices for the current requirement version",async()=>{
 const requirements={version:3,status:"needs_input" as const,reason:"missing_user_input",specification:{
  objective:"Compare schedules",deliverables:["Comparison table"],constraints:null,capabilities:[],output_format:null,
  language:"English",tools:[],verification:[],preferences:[],missing_information:["constraints"],unresolved_assumptions:[],conflicts:[],
 }}
 const direct={...saved,tree_id:null,conversation:{state:"CLARIFYING",requirements,
  questions:[{field:"constraints",prompt:"What is the weekly time limit?",kind:"single_choice" as const,options:["2 hours","4 hours"],optional:false}]},
  messages:saved.messages.map(message=>({...message,run_id:null}))}
 const clarified={...direct,conversation:{state:"TEAM_REQUIRED",requirements:{...requirements,version:4,status:"ready" as const,
  reason:"independent_verification",specification:{...requirements.specification,constraints:["2 hours"],missing_information:[]}},questions:[]}}
 vi.spyOn(api,"getChatSession").mockResolvedValue(direct)
 const submit=vi.spyOn(api,"submitClarifications").mockResolvedValue(clarified)
 mount(<UserChatPage/>,"/chat?session=room-1")
 fireEvent.click(await screen.findByRole("radio",{name:"2 hours"}))
 fireEvent.click(screen.getByRole("button",{name:"Submit answers"}))
 expect(await screen.findByRole("heading",{name:"This task needs a team"})).toBeInTheDocument()
 expect(submit).toHaveBeenCalledWith("room-1",3,[{field:"constraints",choices:["2 hours"]}],expect.any(String),"en")
 expect(screen.queryByRole("radio",{name:"2 hours"})).not.toBeInTheDocument()
})

it("restores an Assistant turn and ignores older streamed snapshots",async()=>{
 const stream=new EventTarget()
 const listen=vi.fn(stream.addEventListener.bind(stream))
 vi.stubGlobal("EventSource",class {addEventListener=listen;close=vi.fn()})
 const direct={...saved,tree_id:null,messages:saved.messages.map(message=>({...message,run_id:null}))}
 const active={id:"a",phase:"running" as const,model_id:"model-1",preview:"Saved prefix",sequence:3}
 const running={...direct,messages:[direct.messages[0],{...direct.messages[1],text:"",status:"running"}],
  conversation:{state:"EXECUTING",active_turn:active}}
 const receive=vi.spyOn(api,"getChatSession").mockResolvedValue(running)
 mount(<UserChatPage/>,"/chat?session=room-1")
 await screen.findByText("Saved prefix")
 await waitFor(()=>expect(listen).toHaveBeenCalledWith("assistant.snapshot",expect.any(Function)))
 const emit=(event:string, data:object)=>stream.dispatchEvent(new MessageEvent(event,{data:JSON.stringify(data)}))
 act(()=>{
  emit("assistant.snapshot",{...active,preview:"New streamed text",sequence:5})
  emit("assistant.snapshot",{...active,preview:"Older snapshot",sequence:4})
 })
 expect(await screen.findByText("New streamed text")).toBeVisible()
 expect(screen.queryByText("Older snapshot")).not.toBeInTheDocument()
 receive.mockResolvedValue({...direct,conversation:{state:"DIRECT_CHAT",active_turn:null}})
 act(()=>emit("assistant.finished",{}))
 expect(await screen.findByText("Here is your answer")).toBeVisible()
})

it("authorizes a bound team and approves a blueprint without opening the Architect page",async()=>{
 const version=3
 const requirement={version,status:"ready" as const,reason:"independent_verification",specification:{
  objective:"Review a timetable",deliverables:["Checklist"],constraints:[],capabilities:[],output_format:null,language:"English",
  tools:[],verification:[],preferences:[],missing_information:[],unresolved_assumptions:[],conflicts:[],
 }}
 const base={...saved,tree_id:"tree-1",conversation_version:12,conversation:{
  state:"TEAM_REQUIRED",requirements:requirement,bound_version_id:"v1"
 },messages:[]}
 const step={id:"l-1",requirement_version:version,state:"AWAITING_APPROVAL",phase:"AWAITING_APPROVAL",
  architect_job_id:"j1",architect_stage:"team_assembly",team_id:"tree-1",team_version_id:null,run_id:null,
  knowledge_status:"DISABLED",gate_reason:null,preview:{id:"p1",name:"Review team",agents:[{name:"Reviewer",role:"specialist",model:"Local Model"}]},
  error_code:null,missing_requirements:[],can_retry:false,can_continue_research:false,cancel_requested:false}
 const read=vi.spyOn(api,"getChatSession").mockResolvedValue(base)
 const author=vi.spyOn(api,"authorizeTeamLifecycle").mockResolvedValue(step)
 vi.spyOn(api,"getTeamLifecycle").mockResolvedValue(step)
 const update=vi.spyOn(api,"changeTeamLifecycle").mockResolvedValue({...step,state:"TEAM_READY",phase:"TEAM_READY",team_version_id:"v1"})
 mount(<UserChatPage/>,"/chat?session=room-1")
 fireEvent.click(await screen.findByRole("button",{name:"Use the bound team"}))
 fireEvent.click(screen.getByRole("button",{name:"Authorize"}))
 expect(await screen.findByText("Reviewer · Specialist · Local Model")).toBeInTheDocument()
 expect(author).toHaveBeenCalledWith("room-1",expect.objectContaining({action:"use_bound_team",requirement_version:version}))
 fireEvent.click(screen.getByRole("button",{name:"Approve and bind"}))
 await screen.findByRole("button",{name:"Start team execution"})
 expect(update).toHaveBeenCalledWith("room-1","l-1","approve",{proposal_id:"p1",execute:false},false,undefined)
 expect(read).toHaveBeenCalledWith("room-1")
 expect(screen.queryByRole("link",{name:"Open Architect job"})).not.toBeInTheDocument()
})
