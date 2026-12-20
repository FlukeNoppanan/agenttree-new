import { useState } from "react"
import { Paperclip, Download } from "lucide-react"
import { useTranslation } from "react-i18next"
import { api, type ChatUpload } from "@/lib/api"
export function ChatUploads({sessionId,files}:{sessionId:string;files:ChatUpload[]}){
 const {t}=useTranslation();const [pending,setPending]=useState(false);const [error,setError]=useState(false)
 async function download(file:ChatUpload){setPending(true);setError(false);try{const blob=await api.fetchChatUpload(sessionId,file.id);const url=URL.createObjectURL(blob);const anchor=document.createElement("a");anchor.href=url;anchor.download=file.name;anchor.click();setTimeout(()=>URL.revokeObjectURL(url),30000)}catch{setError(true)}finally{setPending(false)}}
 if(!files.length)return null
 return <section className="chat-files" aria-label={t("chatInput.attach")}><ul>{files.map(file=><li className="chat-file-card" key={file.id}><Paperclip size={18}/><div><strong>{file.name}</strong><small>{(file.size_bytes<1_000_000?(file.size_bytes/1000).toFixed(1)+" KB":(file.size_bytes/1_000_000).toFixed(1)+" MB")} · {file.extraction_status === "ready" && file.excerpt_truncated && file.excerpt_characters != null ? t("chatInput.excerptScope", {count:file.excerpt_characters}) : t(file.extraction_status!=="ready"?"chatInput.unreadable":file.excerpt_truncated?"chatInput.truncated":"chatInput.readable")}</small></div><button type="button" disabled={pending} aria-label={t("chatUi.downloadFile",{name:file.name})} onClick={()=>void download(file)}><Download size={18}/>{t("liveV2.download")}</button></li>)}</ul>{error&&<p role="alert">{t("chatUi.downloadFailed")}</p>}</section>
}
