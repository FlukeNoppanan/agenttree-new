import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { beforeEach, afterEach, expect, it, vi } from "vitest"
import i18n from "@/i18n"
import { ChatDictation } from "./chat-dictation"
let current: FakeRecognition
class FakeRecognition {
 static available=vi.fn().mockResolvedValue("available")
 static install=vi.fn().mockResolvedValue(true)
 processLocally=false;lang="";continuous=false;interimResults=false
 onresult:((event:unknown)=>void)|null=null;onerror:((event:unknown)=>void)|null=null;onend:(()=>void)|null=null
 start=vi.fn();stop=vi.fn(()=>this.onend?.());abort=vi.fn()
 constructor(){current=this}
}
beforeEach(async()=>{await i18n.changeLanguage("en");vi.stubGlobal("isSecureContext",true);vi.stubGlobal("SpeechRecognition",FakeRecognition);FakeRecognition.available.mockResolvedValue("available");FakeRecognition.install.mockResolvedValue(true)})
afterEach(()=>{vi.unstubAllGlobals();vi.clearAllMocks()})
it("dictates locally into the draft without sending audio or submitting",async()=>{
 const onText=vi.fn();const {unmount}=render(<ChatDictation disabled={false} scope="one" onText={onText}/>)
 fireEvent.click(screen.getByRole("button",{name:"Dictate a message"}));await screen.findByText(/Listening/)
 expect(FakeRecognition.available).toHaveBeenCalledWith({langs:["en-US"],processLocally:true})
 expect(current.processLocally).toBe(true);expect(current.start).toHaveBeenCalledOnce()
 current.onresult?.({resultIndex:0,results:[{isFinal:false,0:{transcript:"interim"}},{isFinal:true,0:{transcript:"My dictated words"}}]})
 expect(onText).toHaveBeenCalledOnce();expect(onText).toHaveBeenCalledWith("My dictated words")
 unmount();expect(current.abort).toHaveBeenCalledOnce()
})
it("stops and discards late results when changing chats",async()=>{
 const onText=vi.fn();const {rerender}=render(<ChatDictation disabled={false} scope="one" onText={onText}/>)
 fireEvent.click(screen.getByRole("button",{name:"Dictate a message"}));await screen.findByText(/Listening/)
 const previous=current;rerender(<ChatDictation disabled={false} scope="two" onText={onText}/>)
 previous.onresult?.({resultIndex:0,results:[{isFinal:true,0:{transcript:"Late words"}}]})
 expect(previous.abort).toHaveBeenCalled();expect(onText).not.toHaveBeenCalled()
})
it("explains HTTP LAN limitations without opening a microphone",async()=>{
 vi.stubGlobal("isSecureContext",false);render(<ChatDictation disabled={false} scope="one" onText={vi.fn()}/>)
 fireEvent.click(screen.getByRole("button",{name:"Dictate a message"}));expect(await screen.findByText(/Use localhost or HTTPS/)).toBeInTheDocument()
 expect(FakeRecognition.available).not.toHaveBeenCalled()
})
it("offers explicit language-pack installation and never falls back to remote recognition",async()=>{
 FakeRecognition.available.mockResolvedValue("downloadable");render(<ChatDictation disabled={false} scope="one" onText={vi.fn()}/>)
 fireEvent.click(screen.getByRole("button",{name:"Dictate a message"}));const button=await screen.findByRole("button",{name:"Install language pack"})
 expect(FakeRecognition.install).not.toHaveBeenCalled();fireEvent.click(button)
 await screen.findByText(/Language pack ready/);expect(FakeRecognition.install).toHaveBeenCalledWith({langs:["en-US"],processLocally:true})
})
it("rejects a browser without the on-device API",async()=>{
 vi.stubGlobal("SpeechRecognition",undefined);render(<ChatDictation disabled={false} scope="one" onText={vi.fn()}/>)
 fireEvent.click(screen.getByRole("button",{name:"Dictate a message"}));expect(await screen.findByText(/does not support on-device/)).toBeInTheDocument()
})
