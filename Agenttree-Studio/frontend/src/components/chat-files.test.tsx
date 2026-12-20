import {fireEvent,render,screen,waitFor} from "@testing-library/react"
import {beforeEach,afterEach,it,expect,vi} from "vitest"
import i18n from "@/i18n"
import {api} from "@/lib/api"
import {ChatFiles} from "./chat-files"
const file={id:"real-file",name:"AI-Agent-summary.md",media_type:"text/markdown",size_bytes:1024,body_available:true}
const createDescriptor=Object.getOwnPropertyDescriptor(URL,"createObjectURL")
const revokeDescriptor=Object.getOwnPropertyDescriptor(URL,"revokeObjectURL")
beforeEach(async()=>{await i18n.changeLanguage("en");Object.defineProperty(URL,"createObjectURL",{configurable:true,value:vi.fn(()=>"blob:chat-file")});Object.defineProperty(URL,"revokeObjectURL",{configurable:true,value:vi.fn()})})
afterEach(()=>{vi.restoreAllMocks();if(createDescriptor)Object.defineProperty(URL,"createObjectURL",createDescriptor);else Reflect.deleteProperty(URL,"createObjectURL");if(revokeDescriptor)Object.defineProperty(URL,"revokeObjectURL",revokeDescriptor);else Reflect.deleteProperty(URL,"revokeObjectURL")})
it("downloads a real attachment using its Run and database identity",async()=>{
 const fetch=vi.spyOn(api,"fetchChatAttachment").mockResolvedValue(new Blob(["# AI Agent"]))
 let name="";let href="";vi.spyOn(HTMLAnchorElement.prototype,"click").mockImplementation(function(this:HTMLAnchorElement){name=this.download;href=this.href})
 render(<ChatFiles runId="private-run" files={[file]}/>);fireEvent.click(screen.getByRole("button",{name:"Download AI-Agent-summary.md"}));await waitFor(()=>expect(name).toBe(file.name));expect(href).toBe("blob:chat-file");expect(fetch).toHaveBeenCalledWith("private-run","real-file")
})
it("keeps failed download errors in the chat and permits a retry",async()=>{
 vi.spyOn(api,"fetchChatAttachment").mockRejectedValue(new Error("internal filesystem path"))
 render(<ChatFiles runId="run" files={[file]}/>);fireEvent.click(screen.getByRole("button",{name:/Download/}));expect(await screen.findByRole("alert")).toHaveTextContent("Could not download the file");expect(screen.queryByText("internal filesystem path")).not.toBeInTheDocument();expect(screen.getByRole("button",{name:/Download/})).toBeEnabled()
})
it("does not offer a working download for missing bodies",()=>{render(<ChatFiles runId="run" files={[{...file,body_available:false}]}/>);expect(screen.getByRole("button",{name:/Download/})).toBeDisabled();expect(screen.getByText("This file is unavailable")).toBeInTheDocument()})
