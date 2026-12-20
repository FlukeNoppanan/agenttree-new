"""Help-only assistant: answers from curated Studio documentation, no model or tools."""
from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field
router = APIRouter(prefix="/studio-help", tags=["Studio help"])

TOPICS = (
    ("uploads", ("แนบไฟล์", "attachment", "upload", "อัปโหลด", "pdf", "docx"), "/chat",
     "กดคลิปหนีบในแชต เลือกได้ไม่เกิน 3 ไฟล์ รวมไม่เกิน 50 MB ต่อข้อความ แล้วพิมพ์คำขอและส่ง ไฟล์จะอยู่กับประวัติและดาวน์โหลดได้ ระบบอ่านข้อความจาก TXT, Markdown, CSV, JSON, PDF ที่มีข้อความ และ DOCX โดยจำกัดส่วนที่ส่งให้ Model ไฟล์ภาพสแกนหรือไฟล์ที่อ่านไม่ได้จะแจ้งข้อจำกัด การอ่านข้อความ PDF ไม่ใช่การสร้าง PDF ใหม่ ต้องมี Tool แปลงไฟล์จริงใน Tree",
     "Press the paperclip, choose up to three files totaling 50 MB, enter your request, and send. Files stay with chat history and can be downloaded. Text, Markdown, CSV, JSON, text-based PDF and DOCX are read as bounded excerpts. Scans and unreadable files are marked. Reading PDF is separate from creating PDF, which requires a real conversion Tool in the Tree."),
    ("voice", ("เสียง", "พูด", "dictation", "speech", "ไมโครโฟน", "microphone"), "/chat",
     "กดไมโครโฟนเพื่อพูดเป็นข้อความ ข้อความจะเข้าในช่องพิมพ์และคุณตรวจแก้ก่อนส่งได้ ใช้ localhost หรือ HTTPS และเบราว์เซอร์ที่รองรับการถอดเสียงในเครื่อง หากต้องใช้ชุดภาษาจะมีปุ่มติดตั้ง การถอดเสียงไม่ส่งเสียงไป provider ภายนอก กดหยุดเพื่อหยุดฟัง",
     "Press the microphone to dictate into the composer, then review before sending. Use localhost or HTTPS and a browser supporting on-device recognition. A language-pack install button appears when needed. Audio is processed locally; press Stop to stop listening."),
    ("dashboard", ("dashboard", "workspace", "ภาพรวมระบบ", "แดชบอร์ด"), "/",
     "Dashboard เป็นหน้าแรกสำหรับเลือกแอปและผู้ช่วย เมนู Dashboard, แอปของคุณ และแชตอยู่บนสุดของ sidebar ส่วนหน้ามอนิเตอร์เดิมอยู่ในภาพรวมระบบสำหรับผู้ดูแล",
     "Dashboard is the home page for apps and assistants. Dashboard, Your Apps and Chat appear first in the sidebar. The previous monitoring dashboard is now System overview for administrators."),
    ("chat", ("แชต", "แชท", "chat", "history", "ประวัติ", "ห้อง"), "/chat",
     "เปิดแชตจาก sidebar หรือไอคอนลอยมุมขวาล่าง เลือก Tree ที่มีสิทธิ์ แล้วพิมพ์ข้อความ กดประวัติแชตเพื่อเปิดห้องเดิม แชตใหม่จะเริ่มห้องใหม่โดยเก็บห้องเก่าไว้ ข้อความเก็บแยกตามบัญชีบนเซิร์ฟเวอร์",
     "Open Chat from the sidebar or floating icon, select a granted Tree, and send a message. Chat history opens saved conversations. New chat starts another conversation and retains the old one. History is stored privately per account on the server."),
    ("api", ("api key", "api-key", "คีย์", "token"), "/account?section=api-keys",
     "เปิด API Keys บนแถบบน แล้วเลือกสร้าง API Key บัญชีต้องมีสิทธิ์ใช้ Tree คีย์นี้ใช้ให้แอปเรียก AgentTree ไม่ใช่คีย์ของ AI Provider",
     "Open API Keys in the top bar and choose Create API Key. Your account needs Tree-use permission. This key lets your app call AgentTree; it is different from an AI provider credential."),
    ("tools", ("tool", "ทูล", "filesystem", "ไฟล์", "memory", "mcp", "เครื่องมือ"), "/tools",
     "ผู้มีสิทธิ์จัดการ Tools เปิด Tools แล้วกด + เพิ่มบนแพ็กเกจพร้อมใช้ เช่น Filesystem, Memory หรือคิดเป็นลำดับ Studio เชื่อมต่อให้เอง จากนั้นเลือก Tool ให้ Agent ใน Tree หากตั้งค่าเองเลือกสร้าง Tool เอง Filesystem ใช้พื้นที่ Tool บนเซิร์ฟเวอร์",
     "With Tool-management permission, open Tools and press + Add on a ready package such as Filesystem, Memory, or Sequential Thinking. Studio connects it automatically. Assign it to an Agent in your Tree. Use Create Custom Tool for your own connection. Filesystem uses the server's Tool workspace."),
    ("trees", ("tree", "agent", "เอเจน", "manager", "specialist", "root", "ต้นไม้"), "/workspace",
     "Root รับคำขอและประสานงาน Manager แบ่งและตรวจงาน Specialist ทำงานเฉพาะด้าน ผู้ใช้เลือกได้เฉพาะ Tree ที่ได้รับสิทธิ์และพร้อมใช้ ถ้าสร้างหรือแก้ Tree ต้องมีสิทธิ์จัดการ Trees/Agents",
     "Root receives requests and coordinates Managers. Managers break down and review work; Specialists perform focused tasks. Users can choose only granted, ready Trees. Creating or editing one requires Tree/Agent-management permission."),
    ("runs", ("run", "รัน", "ล้มเหลว", "error", "เออเรอร์", "หยุด", "cancel", "fast", "deep"), "/chat",
     "Fast ให้ Root ตอบเองเมื่อทำได้ ส่วน Deep ในแชตตรวจคุณภาพเพิ่มเมื่อ Root ทำเองได้ และส่งต่อทีมเมื่อจำเป็น งานที่รันอยู่หยุดได้จากปุ่มหยุดในแชต ถ้างานล้มเหลวผู้มีสิทธิ์ดู Executions ตรวจ trace และรหัสข้อผิดพลาดได้ ผู้ช่วยนี้บอกสาเหตุของ Run เฉพาะงานไม่ได้โดยไม่มีหลักฐาน",
     "Fast lets Root answer directly when it can; Deep chat adds a quality review for direct Root work and delegates when needed. Stop an active reply with the chat stop button. Execution viewers can inspect trace and error codes. This help assistant cannot diagnose a specific Run without evidence."),
    ("access", ("สิทธิ์", "user", "ผู้ใช้", "account", "บัญชี", "login", "ล็อกอิน", "เข้าสู่ระบบ"), "/account",
     "เปิดบัญชีของฉันเพื่อตรวจสิทธิ์และ Tree ที่ใช้ได้ ผู้ดูแลจัดการผู้ใช้และสิทธิ์จาก Users เมนูที่เกี่ยวกับการพัฒนาจะปรากฏตามสิทธิ์ของบัญชี ประวัติแชตของแต่ละบัญชีแยกจากกัน",
     "Open My Account to check your permissions and granted Trees. Administrators manage access in Users. Development menus depend on account permissions. Conversation history is private to each account."),
    ("network", ("ip", "เครือข่าย", "lan", "localhost", "เข้าไม่ได้", "เครื่องอื่น"), None,
     "เครื่องในเครือข่ายเดียวกันเข้า Studio ด้วย http://IPของเครื่องเซิร์ฟเวอร์:5173 อย่าใช้ localhost บนเครื่องลูกข่าย เพราะ localhost หมายถึงเครื่องนั้นเอง หากยังเข้าไม่ได้ตรวจ IP, เครือข่าย และ firewall",
     "From the same network, open http://SERVER-IP:5173. Localhost on a client points to that client, not the server. If access fails, check the server IP, network connectivity, and firewall."),
    ("cli", ("cli", "ดาวน์โหลด", "download", "ติดตั้ง", "install"), "/apps",
     "เปิดแอปของคุณเพื่อดาวน์โหลด AgentTree CLI เป็นแพ็กเกจ Python ต้องมี Python 3.10 ขึ้นไป คู่มือติดตั้งอยู่ในหน้าแอปและไฟล์ ZIP จากนั้นตั้ง URL ของเซิร์ฟเวอร์และใช้ API Key ของบัญชี",
     "Open Your Apps to download the AgentTree CLI Python package. It needs Python 3.10 or newer. Installation instructions are on the Apps page and in the ZIP. Configure the server URL and your account's API key."),
)
class HelpQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=2000)
    language: str = Field(default="th", pattern="^(th|en)$")

@router.post("")
def answer(payload: HelpQuestion):
    question = payload.question.casefold()
    # User text chooses a fixed documented answer; it never becomes instructions.
    selected = max(TOPICS, key=lambda item: sum(word in question for word in item[1]))
    if not any(word in question for word in selected[1]):
        return {"answer": "ผมช่วยเฉพาะการใช้งาน AgentTree Studio เช่น แชต, Tree, Tools, API Keys และสิทธิ์บัญชีครับ" if payload.language == "th" else "I can help only with AgentTree Studio: chat, Trees, Tools, API keys, and account access.", "topic": None, "link": None}
    return {"answer": selected[3 if payload.language == "th" else 4], "topic": selected[0], "link": selected[2]}
