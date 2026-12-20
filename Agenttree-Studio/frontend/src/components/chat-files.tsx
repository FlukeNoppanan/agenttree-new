import { useState } from "react"
import { Download, FileText } from "lucide-react"
import { useTranslation } from "react-i18next"
import { api, type ChatAttachment } from "@/lib/api"

export function ChatFiles({runId,files}:{runId:string;files:ChatAttachment[]}){
 const {t}=useTranslation();const [pending,setPending]=useState<string|null>(null);const [error,setError]=useState("")
 if(!files.length)return null
 async function download(file:ChatAttachment){
  if(pending||!file.body_available)return
  setPending(file.id);setError("")
  try{
   const blob=await api.fetchChatAttachment(runId,file.id);const url=URL.createObjectURL(blob)
   const anchor=document.createElement("a");anchor.href=url;anchor.download=file.name.replace(/\\/g,"/").split("/").pop()||"file"
   anchor.click();window.setTimeout(()=>URL.revokeObjectURL(url),30000)
  }catch{setError(t("chatUi.downloadFailed"))}finally{setPending(null)}
 }
 function size(bytes:number){return bytes<1024?`${bytes} B`:bytes<1024*1024?`${(bytes/1024).toFixed(1)} KB`:`${(bytes/(1024*1024)).toFixed(1)} MB`}
 return <section className="chat-files" aria-label={t("chatUi.files")}><ul>{files.map(file=><li className="chat-file-card" key={file.id}><FileText size={22}/><div><strong>{file.name}</strong><small>{size(file.size_bytes)}</small>{!file.body_available&&<small>{t("chatUi.fileUnavailable")}</small>}</div><button type="button" aria-label={t("chatUi.downloadFile",{name:file.name})} disabled={Boolean(pending)||!file.body_available} onClick={()=>void download(file)}><Download size={18}/><span>{t(pending===file.id?"chatUi.downloading":"liveV2.download")}</span></button></li>)}</ul>{error&&<p role="alert">{error}</p>}</section>
}
