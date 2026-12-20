import { useEffect, useRef, useState } from "react"
import { Mic, MicOff, Download } from "lucide-react"
import { useTranslation } from "react-i18next"

interface Recognition {
 processLocally: boolean; lang: string; continuous: boolean; interimResults: boolean
 onresult: ((event: {resultIndex:number; results:ArrayLike<{isFinal:boolean;0:{transcript:string}}>})=>void)|null
 onerror: ((event:{error:string})=>void)|null; onend:(()=>void)|null
 start():void; stop():void; abort():void
}
interface RecognitionConstructor {
 new():Recognition
 available(options:{langs:string[];processLocally:true}):Promise<string>
 install?(options:{langs:string[];processLocally:true}):Promise<boolean>
}
export function ChatDictation({disabled,scope,onText}:{disabled:boolean;scope:string;onText:(text:string)=>void}) {
 const {t,i18n}=useTranslation();const [recording,setRecording]=useState(false);const [preparing,setPreparing]=useState(false)
 const [notice,setNotice]=useState("");const [pack,setPack]=useState(false)
 const active=useRef<Recognition|null>(null);const generation=useRef(0);const textHandler=useRef(onText);textHandler.current=onText
 const language=i18n.language.startsWith("th")?"th-TH":"en-US"
 const constructor=()=> {const engines=window as unknown as {SpeechRecognition?:RecognitionConstructor;webkitSpeechRecognition?:RecognitionConstructor};return engines.SpeechRecognition||engines.webkitSpeechRecognition}
 function stop(){generation.current++;const current=active.current;active.current=null;current?.abort();setRecording(false);setPreparing(false)}
 useEffect(()=>{stop();setNotice("");setPack(false);return()=>{generation.current++;active.current?.abort();active.current=null}},[scope,language,disabled])
 async function start(){
  if(disabled||preparing)return
  if(recording){active.current?.stop();return}
  if(!window.isSecureContext){setNotice(t("chatInput.voiceSecure"));return}
  const Engine=constructor()
  if(!Engine?.available){setNotice(t("chatInput.voiceUnsupported"));return}
  const stamp=++generation.current;setPreparing(true);setNotice("")
  try{
   const ready=await Engine.available({langs:[language],processLocally:true});if(stamp!==generation.current)return
   if(ready!=="available"){setPack(ready==="downloadable"||ready==="downloading");setNotice(t(ready==="downloadable"?"chatInput.voicePack":"chatInput.voiceUnsupported"));return}
   const recognition=new Engine()
   if(!("processLocally" in recognition)){setNotice(t("chatInput.voiceUnsupported"));return}
   recognition.processLocally=true;recognition.lang=language;recognition.continuous=true;recognition.interimResults=false
   recognition.onresult=event=>{if(stamp!==generation.current)return;let words="";for(let index=event.resultIndex;index<event.results.length;index++){if(event.results[index].isFinal)words+=event.results[index][0].transcript+" "}if(words.trim())textHandler.current(words.trim())}
   recognition.onerror=()=>{if(stamp===generation.current){setNotice(t("chatInput.voiceError"));active.current=null;recognition.abort();setRecording(false)}}
   recognition.onend=()=>{if(stamp===generation.current){active.current=null;setRecording(false)}}
   active.current=recognition;recognition.start();setRecording(true)
  }catch{if(stamp===generation.current)setNotice(t("chatInput.voiceError"))}
  finally{if(stamp===generation.current)setPreparing(false)}
 }
 async function install(){
  const Engine=constructor();if(!Engine?.install||disabled||preparing)return
  const stamp=++generation.current;setPreparing(true)
  try{const installed=await Engine.install({langs:[language],processLocally:true});if(stamp===generation.current){setPack(!installed);setNotice(t(installed?"chatInput.voicePackReady":"chatInput.voiceError"))}}
  catch{if(stamp===generation.current)setNotice(t("chatInput.voiceError"))}finally{if(stamp===generation.current)setPreparing(false)}
 }
 return <div className="chat-dictation"><button type="button" className={recording?"recording":""} disabled={disabled||preparing} aria-pressed={recording} aria-label={t(recording?"chatInput.voiceStop":"chatInput.voice")} onClick={()=>void start()}>{recording?<MicOff size={18}/>:<Mic size={18}/>}</button>{recording&&<small role="status">{t("chatInput.listening")}</small>}{notice&&<small role="status">{notice}</small>}{pack&&<button type="button" disabled={disabled||preparing} onClick={()=>void install()}><Download size={16}/>{t("chatInput.installPack")}</button>}</div>
}
