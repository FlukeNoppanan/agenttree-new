import {render,screen,fireEvent} from "@testing-library/react"
import {MemoryRouter} from "react-router-dom"
import {beforeEach,it,expect,vi} from "vitest"
import i18n from "@/i18n"
import {api} from "@/lib/api"
import {FloatingAssistants} from "./floating-assistants"
beforeEach(async()=>{vi.restoreAllMocks();await i18n.changeLanguage("en")})
it("offers a help-only conversation without duplicating Chat navigation",async()=>{
 const help=vi.spyOn(api,"studioHelp").mockResolvedValue({answer:"Open the floating chat icon.",topic:"chat",link:"/chat"})
 const tree=vi.spyOn(api,"sendChatMessage")
 render(<MemoryRouter><FloatingAssistants/></MemoryRouter>)
 expect(screen.queryByRole("link",{name:"Open chat"})).not.toBeInTheDocument()
 fireEvent.click(screen.getByRole("button",{name:"Ask Studio assistant"}));expect(screen.getByRole("dialog",{name:"Studio assistant"})).toHaveTextContent("Help with AgentTree Studio only")
 fireEvent.click(screen.getByRole("button",{name:"How do I open chat history?"}));expect(await screen.findByText(/Open Chat from the sidebar/)).toBeInTheDocument();expect(help).toHaveBeenCalledWith("How do I open chat history?","en");expect(tree).not.toHaveBeenCalled()
 fireEvent.click(screen.getByRole("button",{name:"Close"}));expect(screen.queryByRole("dialog")).not.toBeInTheDocument()
})
