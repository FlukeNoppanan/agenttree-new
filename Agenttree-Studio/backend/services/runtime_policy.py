"""Effective limits shared by Studio services. Only explicitly scoped controls inherit overrides."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass
import json
import os
from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy import select
from backend.models.provider import ProviderConnection, ProviderModel
from backend.models.runtime_policy import RuntimePolicy
from backend.services.model_presets import local_defaults, model_metadata


@dataclass(frozen=True)
class Control:
    section: str
    default: int
    low: int
    high: int
    unit: str
    en: str
    th: str
    help_en: str
    help_th: str
    scoped: bool = False
    env: str = ""


CONTROLS = {
 "qualification_onboard": Control("qualification",1,0,1,"","Qualify models on onboarding","ตรวจ Model อัตโนมัติเมื่อเพิ่ม Provider","After validating a new connection, discover its inventory and qualify eligible models.","หลังเชื่อมต่อ Provider ใหม่ ให้ค้นหา Model และตรวจเฉพาะรายการที่เข้าเกณฑ์",True),
 "qualification_auto_resume": Control("qualification",1,0,1,"","Automatically continue qualification","ตรวจต่ออัตโนมัติ","Continue transient failures within the saved deadline and retry limits, including after a local restart.","ตรวจต่อเมื่อเกิดข้อผิดพลาดชั่วคราวภายในเวลาและจำนวนครั้งที่บันทึกไว้ รวมหลังเริ่มระบบใหม่",True),
 "qualification_deferred_retries": Control("qualification",2,0,5,"attempts","Deferred qualification retries","จำนวนรอบตรวจซ้ำหลังพัก","Maximum scheduled retries of a failed model after cooldown. Does not reset the batch deadline.","จำกัดจำนวนครั้งที่กลับมาตรวจ Model หลังพัก ทุกครั้งใช้เวลารวมเดิม",True),
 "qualification_cooldown": Control("qualification",15,1,1800,"s","Qualification cooldown","เวลาพักก่อนตรวจซ้ำ","Minimum delay after a temporary failure. Longer provider reset times take precedence.","เวลาพักขั้นต่ำหลังปัญหาชั่วคราว หาก Provider ให้รอนานกว่าจะใช้เวลานั้น",True),
 "failover_mode": Control("failover",1,0,4,"","Model failover policy","นโยบายเปลี่ยน Model","Allow qualified same-connection alternatives using Balanced, Quality First, Availability First or Cost First. Disable to use only the primary.","เลือก Model สำรองที่ผ่านการตรวจใน Connection เดียวกัน ตามนโยบายสมดุล คุณภาพ ความพร้อม หรือประหยัด ปิดเพื่อใช้ตัวหลักเท่านั้น",True),
 "failover_switches": Control("failover",2,0,4,"switches","Model switches per operation","จำนวนครั้งที่เปลี่ยน Model ต่อขั้น","Bounds switches during one logical structured operation.","จำกัดการเปลี่ยน Model ในหนึ่งขั้นตัดสินใจ",True),
 "failover_attempts": Control("failover",6,1,16,"calls","Recovery calls per operation","จำนวนคำขอรวมต่อขั้น","Counts dispatches for the primary, transport retries, structured repairs and fallbacks together.","นับคำขอของ Model หลัก การลองซ้ำ การแก้ผล และ Model สำรองรวมกัน",True),
 "failover_run_calls": Control("failover",256,8,4096,"calls","Structured calls per Run","จำนวนคำขอตัดสินใจต่อ Run","Bounds structured dispatches across the Run, including repairs and switches.","จำกัดคำขอตัดสินใจทั้ง Run รวมรอบแก้ผลและการเปลี่ยน Model"),
 "failover_independent_quota": Control("failover",0,0,1,"","Model has verified independent quota","ยืนยันว่า Model มีโควตาแยก","Administrator confirmation. Eligible only when the failure itself is explicitly model-scoped. Shared and unknown upstream scopes always block switching.","ผู้ดูแลยืนยันว่า Model สำรองใช้โควตาแยก จะใช้เมื่อ Provider ระบุชัดว่าปัญหาอยู่ที่ Model เท่านั้น",True),
 "failover_cross_connection": Control("failover",0,0,1,"","Allow cross-connection failover","อนุญาตสลับข้าม Connection","Opt-in failover across qualified connections within the same residency boundary (local-to-local or cloud-to-cloud). Never sends local Ollama traffic to cloud automatically.","อนุญาตให้สลับข้าม Connection ที่ผ่านการตรวจในขอบเขตเดียวกัน (local↔local หรือ cloud↔cloud) และไม่ส่งข้อมูล Ollama ออกคลาวด์อัตโนมัติ",True),
 "circuit_threshold": Control("failover",2,1,8,"failures","Circuit failure threshold","จำนวนข้อผิดพลาดก่อนพัก Model","Open a model circuit on repeated transient failures within its cooldown window.","พัก Model หลังข้อผิดพลาดชั่วคราวซ้ำในช่วงสังเกต",True),
 "circuit_cooldown": Control("failover",120,5,3600,"s","Model recovery cooldown","เวลาพักก่อนลอง Model หลัก","Allows one recovery operation after the cooldown or a later upstream reset.","ให้หนึ่งงานลองใช้ Model หลักหลังครบเวลาพักหรือเวลาที่ Provider อนุญาต",True),
 "profile_mode": Control("profiles",0,0,2,"","Configuration profile","โปรไฟล์การตั้งค่า","Recommended uses the local preset. Automatic can tighten supported observed quotas. Custom keeps inherited and explicit settings.","แนะนำใช้ค่าเริ่มต้นของระบบ อัตโนมัติปรับลดตามโควตาที่ตรวจพบและรองรับ กำหนดเองใช้ค่าที่สืบทอดและค่าที่ระบุ",True),
 "auto_headroom": Control("profiles",85,50,100,"%","Upstream quota utilization","สัดส่วนการใช้โควตาของ Provider","Applies to administrator-confirmed account quota and to supported observed limits in Automatic mode. Rounded down, minimum one.","ใช้กับโควตาบัญชีที่ยืนยันโดยผู้ดูแล และค่าที่ตรวจพบในโหมดอัตโนมัติ ปัดลงอย่างน้อยหนึ่ง",True),
 "architect_output_ceiling": Control("tokens",8192,256,65536,"tokens","Architect recovery ceiling","เพดาน Token สำหรับกู้คืนการสร้างทีม","Maximum completion budget per Architect call, including reasoning where applicable.","เพดาน Token ต่อคำขอของ Architect รวม reasoning เมื่อ Provider นับรวม",True),
 "runtime_output_ceiling": Control("tokens",8192,256,65536,"tokens","Runtime completion ceiling","เพดาน Token ขาออกของ Runtime","Upper bound for planning, Specialists and reviews. Each operation has its own starting allocation.","เพดานงานวางแผน Specialist และ review แต่ละขั้นมีงบเริ่มต้นต่างกัน",True),
 "unknown_context_tokens": Control("tokens",32768,1024,1048576,"tokens","Local context budget for unknown models","งบ Context ในเครื่องสำหรับโมเดลที่ไม่ทราบขีดจำกัด","Local planning budget used when model context is unavailable. The actual upstream limit may be lower.","งบที่ AgentTree ใช้วางแผนเมื่อไม่ทราบขีดจำกัดจริง Provider อาจรองรับน้อยกว่า",True),
 "context_reserve": Control("tokens",64,32,4096,"tokens","Request framing reserve","งบเผื่อส่วนประกอบของคำขอ","Adds a margin to estimated input for transport and model framing.","บวก Token เผื่อส่วนประกอบที่ protocol และโมเดลเพิ่มให้คำขอ",True),
 "root_planning_tokens": Control("tokens",3072,256,65536,"tokens","Root planning budget","งบวางแผนของ Root","Starting completion budget for Root planning.","งบขาออกเริ่มต้นสำหรับการวางแผนของ Root",True),
 "manager_planning_tokens": Control("tokens",4096,256,65536,"tokens","Manager planning budget","งบวางแผนของ Manager","Starting completion budget for Manager decomposition.","งบขาออกเริ่มต้นสำหรับการแตกงานของ Manager",True),
 "specialist_tokens": Control("tokens",8192,256,65536,"tokens","Specialist generation budget","งบการตอบของ Specialist","Starting completion budget for Specialist work.","งบขาออกเริ่มต้นสำหรับงาน Specialist",True),
 "manager_review_tokens": Control("tokens",3072,256,65536,"tokens","Manager review budget","งบตรวจงานของ Manager","Inherited budgets scale with review input. Explicit values fix the starting allocation.","งบที่สืบทอดจะปรับตามขนาดหลักฐาน ค่าที่ระบุเองกำหนดงบเริ่มต้นตายตัว",True),
 "final_review_tokens": Control("tokens",4096,256,65536,"tokens","Root final review budget","งบตรวจสุดท้ายของ Root","Inherited budgets scale with review input. Explicit values fix the starting allocation.","งบที่สืบทอดจะปรับตามขนาดหลักฐาน ค่าที่ระบุเองกำหนดงบเริ่มต้นตายตัว",True),
 "root_synthesis_tokens": Control("tokens",4096,256,65536,"tokens","Root final synthesis budget","งบสรุปคำตอบสุดท้ายของ Root","Starting completion budget for Root final synthesis.","งบขาออกเริ่มต้นสำหรับการสรุปคำตอบสุดท้ายของ Root",True),
 "adaptive_architect": Control("tokens",1,0,1,"","Architect budget adaptation","การปรับงบ Architect","Adjusts the inherited starting budget by team size and permits a larger budget after truncation.","ปรับงบเริ่มต้นตามขนาดทีม และอนุญาตให้เพิ่มงบเมื่อ Provider ตัดคำตอบ",True),
 "truncation_retries": Control("retry",3,0,3,"attempts","Architect truncation recovery attempts","จำนวนรอบกู้คืนเมื่อคำตอบถูกตัด","Additional limit inside the total design repair budget.","จำกัดจำนวนรอบกู้คืนภายในจำนวนรอบแก้แบบทีมทั้งหมด",True),
 "staged_architect": Control("architect",1,0,1,"","Staged Architect generation","การสร้างทีมแบบหลายขั้น","Uses a validated outline and detailed instructions for larger teams or eligible recovery.","ใช้โครงทีมที่ผ่านการตรวจ แล้วแยกสร้างคำสั่งเมื่อทีมใหญ่หรือเมื่อต้องกู้คืน",True),
 "provider_rph": Control("traffic",0,0,10000000,"requests/h","Local requests per hour","จำนวนคำขอต่อชั่วโมง","Rolling local hourly ceiling. Leave unset for providers without an applicable hourly limit.","เพดานในเครื่องแบบช่วงหนึ่งชั่วโมง เว้นว่างถ้าไม่มีเพดานรายชั่วโมงที่ใช้"),
 "provider_tph": Control("traffic",0,0,10000000000,"tokens/h","Local total tokens per hour","จำนวน Token ทั้งหมดต่อชั่วโมง","Rolling local hourly total-token ceiling with conservative admission estimates.","เพดาน Token รวมในหนึ่งชั่วโมง ใช้ค่าประมาณก่อนส่งคำขอ"),
 "architect_seconds": Control("architect",900,1,86400,"s","Generation deadline","เวลารวมสร้างทีม","Covers queueing, generation, validation and repairs. Increase for slow models.","รวมเวลารอคิว สร้าง ตรวจ และแก้ทีม เพิ่มเมื่อใช้โมเดลที่ช้า",True,"AGENTTREE_ARCHITECT_TIMEOUT_SECONDS"),
 "architect_max_seconds": Control("architect",86400,1,86400,"s","Administrator deadline ceiling","เพดานเวลารวมสร้างทีม","Caps effective generation deadlines across all connections and models.","เพดานเวลารวมสำหรับงานสร้างทีมทุก Provider และ Model"),
 "default_team": Control("architect",6,3,12,"agents","Suggested maximum team size","ขนาดทีมเริ่มต้น","Initial team size in the form and API; the maximum team size still applies.","ค่าเริ่มต้นในหน้าสร้างทีมและ API ภายใต้เพดานจำนวน Agent",True),
 "output_tokens": Control("tokens",4096,256,32768,"tokens","Architect starting output budget","งบ Token เริ่มต้นของ Architect","Starting completion budget for a six-Agent team. Team size adjusts the starting request when this value is inherited.","งบเริ่มต้นสำหรับทีม 6 Agent จำนวน Agent จะปรับงบเริ่มต้นเมื่อใช้ค่าที่สืบทอด",True),
 "repairs": Control("architect",1,0,3,"attempts","Design repairs","จำนวนครั้งที่ให้แก้แบบทีม","Additional attempts after invalid structured output. Higher values can cost more.","จำนวนครั้งที่ให้แก้ JSON หรือแบบทีมที่ผิด เพิ่มแล้วอาจใช้โควตามากขึ้น",True,"AGENTTREE_ARCHITECT_REPAIR_LIMIT"),
 "output_bytes": Control("architect",48000,1024,128000,"bytes","Proposal size limit","ขนาดแบบทีมสูงสุด","Reject larger responses before parsing. Lower limits can reject long designs.","ปฏิเสธผลที่ใหญ่เกินก่อนแปลง JSON ค่าน้อยอาจตัดแบบทีมที่ยาว",True,"AGENTTREE_ARCHITECT_MAX_OUTPUT_BYTES"),
 "team_limit": Control("architect",12,3,12,"agents","Maximum team size","จำนวน Agent สูงสุด","Caps the team size requested by the designer.","จำกัดจำนวน Agent ที่ผู้ใช้ขอให้สร้าง",True,"AGENTTREE_ARCHITECT_MAX_AGENTS"),
 "decision_repairs": Control("review",1,0,3,"attempts","Structured decision repairs","จำนวนรอบแก้คำตัดสิน","Retries malformed routing or review decisions. Never changes a valid rejection.","ให้ Model แก้รูปแบบคำตัดสินที่ไม่ถูกต้อง คำตัดสินที่ถูกต้องยังมีผล"),
 "job_workers": Control("architect",2,1,4,"jobs","Active generation jobs","งานสร้างทีมพร้อมกัน","Limits simultaneous Architect workers in this process.","จำกัดจำนวนงานสร้างทีมที่ประมวลผลพร้อมกันในโปรเซสนี้"),
 "job_queue": Control("architect",12,0,100,"jobs","Waiting generation jobs","งานสร้างทีมที่รอได้","Reject new submissions once all worker and queue slots are occupied.","ปฏิเสธงานใหม่เมื่อจำนวนงานถึงเพดาน worker รวมกับคิว"),
 "transport_seconds": Control("timeout",900,1,86400,"s","Cloud generation timeout","เวลารอโมเดลคลาวด์","Transport timeout for a generation attempt. The operation deadline can stop it sooner.","เวลารอการตอบของคลาวด์ต่อครั้ง งานยังอยู่ภายใต้เวลารวม",True),
 "local_seconds": Control("timeout",1800,1,86400,"s","Ollama generation timeout","เวลารอโมเดล Ollama","Allows local inference to take several minutes per request.","อนุญาตให้โมเดลในเครื่องใช้เวลาหลายนาทีต่อคำขอ",True),
 "probe_seconds": Control("qualification",300,1,86400,"s","Qualification probe timeout","เวลารอการทดสอบหนึ่งครั้ง","Limits waiting for one generation or structured probe request.","จำกัดเวลารอต่อคำขอที่ใช้ตรวจคุณสมบัติโมเดล",True),
 "qualification_seconds": Control("qualification",1800,1,86400,"s","Model verification deadline","เวลารวมตรวจหนึ่งโมเดล","Shared deadline for the generation and role checks of one model.","รวมเวลาสำหรับตรวจการตอบและทุกบทบาทของโมเดลหนึ่งตัว",True),
 "batch_seconds": Control("qualification",7200,1,86400,"s","Verification batch deadline","เวลารวมตรวจทั้งชุด","Pause a verification batch after this elapsed time and keep completed checks for resume.","หยุดชุดตรวจเมื่อหมดเวลา เก็บผลที่ผ่านไว้ให้ตรวจต่อในครั้งถัดไป"),
 "qualification_retries": Control("qualification",1,0,3,"attempts","Ungoverned probe retries","รอบลองซ้ำสำหรับ probe ที่ไม่มี governor","Retry transient probe failures only when the transport has no shared retry policy.","ลอง probe ซ้ำเมื่อเกิดปัญหาชั่วคราว เฉพาะ transport ที่ยังไม่ได้ลองซ้ำผ่าน governor",True),
 "provider_rpm": Control("traffic",0,0,6000,"requests/min","Local requests per minute","จำนวนคำขอต่อนาที","Rolling limit per shared quota scope. Zero uses upstream signals alone.","จำกัดคำขอในรอบ 60 วินาทีต่อกลุ่มโควตา ค่า 0 ใช้เฉพาะสัญญาณจากผู้ให้บริการ"),
 "provider_concurrency": Control("traffic",2,1,32,"requests","Concurrent provider requests","คำขอพร้อมกัน","Maximum simultaneous requests sharing one quota scope.","จำกัดจำนวนคำขอพร้อมกันที่ใช้โควตากลุ่มเดียวกัน"),
 "provider_interval_ms": Control("traffic",0,0,60000,"ms","Minimum dispatch interval","เวลาขั้นต่ำระหว่างส่งคำขอ","Spaces requests even when free slots remain.","เว้นระยะระหว่างส่งคำขอแม้ยังมีช่องว่าง"),
 "provider_retries": Control("retry",2,0,5,"attempts","Provider retries","การลอง Provider ซ้ำ","Additional attempts for eligible transient failures within the wait budget.","จำนวนครั้งที่ลองซ้ำได้หลังข้อผิดพลาดชั่วคราวภายในเวลาที่เหลือ",True),
 "queue_seconds": Control("traffic",90,1,86400,"s","Provider queue wait","เวลารอคิว Provider","Maximum cumulative wait for admission and backoff in one request.","จำกัดเวลารวมรอคิวและรอก่อนลองซ้ำในหนึ่งคำขอ",True),
 "quota_group": Control("traffic",0,0,999999,"ID","Shared quota group","กลุ่มโควตาร่วม","Give connections sharing an upstream account the same positive group number. Zero uses the credential and endpoint.","กำหนดเลขกลุ่มเดียวกันให้ Connection ที่ใช้บัญชีโควตาร่วมกัน ค่า 0 จัดกลุ่มตาม credential และ endpoint",True),
 "provider_tpm": Control("traffic",0,0,10000000,"tokens/min","Estimated token budget","งบ Token ต่อนาที","Reserve estimated input and output tokens per minute and reconcile reported usage. Zero disables the local budget.","สำรอง Token ขาเข้าและขาออกโดยประมาณ แล้วปรับตามยอดที่ Provider รายงาน ค่า 0 ปิดงบในเครื่อง"),
 "provider_rpd": Control("traffic",0,0,10000000,"requests/24h","Rolling daily requests","จำนวนคำขอต่อ 24 ชั่วโมง","Counts dispatched requests over the last 24 hours. Zero disables this local limit.","นับคำขอที่ส่งในรอบ 24 ชั่วโมง ค่า 0 ปิดเพดานนี้"),
 "provider_tpd": Control("traffic",0,0,10000000000,"tokens/24h","Rolling daily tokens","งบ Token รวมต่อ 24 ชั่วโมง","Reserves input and output against the last 24 hours. Zero disables this local limit.","สำรอง Token ขาเข้าและขาออกในรอบ 24 ชั่วโมง ค่า 0 ปิดเพดานนี้"),
 "uncached_tpm": Control("traffic",0,0,10000000,"tokens/min","Uncached tokens per minute","งบ Token ที่ไม่ใช้ cache ต่อนาที","Assumes no cache hits until the provider reports cached input. Zero disables this local limit.","คิดว่าไม่มี cache hit จนกว่าจะมีตัวเลขจาก Provider ค่า 0 ปิดเพดานนี้"),
 "uncached_tpd": Control("traffic",0,0,10000000000,"tokens/24h","Rolling daily uncached tokens","งบ Token ที่ไม่ใช้ cache ต่อ 24 ชั่วโมง","Uses conservative uncached reservations over the last 24 hours.","สำรอง Token แบบไม่หัก cache ในรอบ 24 ชั่วโมงแล้วปรับตามยอดที่รายงาน"),
 "burst_capacity": Control("traffic",0,0,6000,"requests","Short request burst","จำนวนคำขอที่ส่งติดกัน","Paces the configured RPM after this many immediate requests. Zero disables extra pacing.","เมื่อส่งติดกันครบจำนวนนี้จะเว้นตาม RPM ค่า 0 ปิดการเว้นเพิ่ม"),
 "backoff_jitter_ms": Control("retry",500,0,30000,"ms","Local backoff jitter","การสุ่มเพิ่มเวลารอก่อน retry","Adds a random delay up to this value to local backoff. Upstream Retry-After is used as supplied.","สุ่มเพิ่มเวลารอได้ไม่เกินค่านี้เฉพาะ backoff ในเครื่อง เคารพ Retry-After จาก Provider",True),
 "backoff_seconds": Control("retry",2,1,120,"s","Initial retry delay","เวลารอก่อนลองซ้ำ","Initial exponential delay when a transient failure supplies no retry time.","เวลารอเริ่มต้นเมื่อ Provider ไม่ระบุเวลาลองใหม่",True),
 "backoff_max": Control("retry",30,1,600,"s","Maximum local backoff","เพดานรอก่อนลองซ้ำ","Caps locally computed exponential delay. An upstream Retry-After remains binding.","เพดานเวลาถอยที่คำนวณเอง ค่า Retry-After จาก Provider ยังมีผล",True),
 "queue_capacity": Control("traffic",64,1,256,"requests","Provider waiting queue","ความจุคิว Provider","Maximum number of waiting requests across provider scopes in one process.","เพดานจำนวนคำขอที่รอเข้าทุกกลุ่ม Provider ในโปรเซสเดียว",True),
 "connect_seconds": Control("timeout",30,1,600,"s","Discovery connection timeout","เวลาสร้างการเชื่อมต่อสำหรับ Discovery","Connection limit for HTTP model discovery. The shorter discovery limit wins.","จำกัดเวลาสร้างการเชื่อมต่อ HTTP สำหรับค้นหา Model ภายในเวลาค้นหารวม",True),
 "discovery_seconds": Control("timeout",60,1,3600,"s","Discovery I/O timeout","เวลารอ Discovery","HTTP read, write and pool timeout for model listing and connection tests.","จำกัดเวลารออ่าน เขียน และยืม connection เมื่อค้นหา Model หรือทดสอบการเชื่อมต่อ",True),
 "agent_seconds": Control("execution",900,1,86400,"s","Agent turn deadline","เวลารวมของ Agent ต่อหนึ่งรอบ","Bounds a single Agent turn including provider calls and Tool continuations. The run deadline still applies.","จำกัดเวลาของ Agent หนึ่งรอบ รวมการเรียก Provider และ Tool ภายใต้เวลารวม Run"),
 "run_workers": Control("execution",4,1,32,"runs","Active Run workers","จำนวน Run พร้อมกัน","Core workers available at next backend startup. Higher values increase resource use.","จำนวน Core worker หลังเริ่ม backend ครั้งถัดไป ค่าสูงใช้ทรัพยากรมากขึ้น"),
 "run_queue": Control("execution",32,1,256,"runs","Pending Run capacity","จำนวน Run ที่รอได้","Core and Studio admission queue capacity at next backend startup.","จำนวน Run ที่รอเข้า Core และ Studio ได้หลังเริ่ม backend ครั้งถัดไป"),
 "tool_seconds": Control("execution",5,1,3600,"s","Tool invocation wait","เวลารอ Tool","Limits each Core Tool invocation including MCP. A late result cannot commit.","จำกัดเวลารอผล Tool รวมถึง MCP เมื่อหมดเวลา Core ทิ้งผลที่มาถึงภายหลัง"),
 "tool_calls": Control("execution",8,1,128,"calls","Tool call budget","จำนวนครั้งที่เรียก Tool","Default calls per session; an explicit administrator setting caps Tree overrides.","จำนวนการเรียก Tool ต่อ session เมื่อ admin ตั้งค่าจะเป็นเพดานของ Tree"),
 "beat_seconds": Control("recovery",10,1,20,"s","Generation worker heartbeat","ช่วงส่ง heartbeat","Time between durable worker signals. Smaller values detect cancellation sooner but write more frequently.","ช่วงระหว่างบันทึกว่า worker ยังทำงาน ค่าน้อยเห็นการยกเลิกเร็วขึ้นแต่เขียนฐานข้อมูลถี่ขึ้น"),
 "stale_seconds": Control("recovery",60,30,600,"s","Interrupted worker threshold","เวลาตรวจ worker ที่หยุด","On startup or status read, mark a job interrupted after its heartbeat has been absent this long. Retry is explicit.","เมื่อเริ่มระบบหรือเปิดสถานะ หากขาด heartbeat นานถึงค่านี้จะเปลี่ยนเป็น interrupted ผู้ใช้เลือกเริ่มใหม่เอง"),
 "refresh_ms": Control("monitoring",800,250,10000,"ms","Generation status refresh","ช่วงอ่านสถานะงาน","Interval between completed status reads while watching generation.","ช่วงเวลาระหว่างการอ่านสถานะเมื่อเปิดหน้าสร้างทีม"),
 "run_seconds": Control("execution",3600,1,86400,"s","Total run deadline","เวลารวมของ Run","Includes queue time. A shorter operation deadline still applies.","รวมเวลารอคิว ถ้า Run ขอเวลาสั้นกว่าจะใช้ค่าที่สั้นกว่า"),
 "chat_run_seconds": Control("execution",140,30,3600,"s","Chat turn run deadline","เวลารวมต่อรอบแชตทีม","Bounds a user chat team turn so slow providers cannot stall the chat room.","จำกัดเวลารวมต่อหนึ่งรอบแชตทีม เพื่อป้องกันไม่ให้ห้องแชตค้างนานเกินกำหนด"),
 "assistant_turn_seconds": Control("timeout",300,30,3600,"s","Primary Assistant turn deadline","เวลารวมต่อรอบของ Primary Assistant","Bounds one Primary Assistant reply turn including queue wait and failover.","จำกัดเวลารวมต่อหนึ่งรอบคำตอบของ Primary Assistant รวมเวลารอคิวและสลับโมเดล",True),
 "manager_revisions": Control("review",2,0,12,"attempts","Manager revision budget","รอบแก้ของ Specialist","Caps corrections a Manager may request. A Tree may select fewer.","เพดานการแก้งานที่ Manager ขอจาก Specialist แต่ละ Tree กำหนดให้น้อยกว่าได้"),
 "root_revisions": Control("review",1,0,12,"attempts","Root reconsideration budget","รอบทบทวนของ Root","Caps reconsiderations and eligible direct corrections. A Tree may select fewer.","จำกัดรอบคืนให้ Manager ทบทวนหรือแก้คำตอบตรงของ Root แต่ละ Tree ลดค่าได้"),
}


ACCOUNT_CAPACITY = {"account_context_tokens":"context", "account_input_tokens":"input_limit",
                    "account_completion_tokens":"completion"}
ACCOUNT_QUOTAS = {"account_rpm":"provider_rpm", "account_rph":"provider_rph", "account_rpd":"provider_rpd",
                  "account_tpm":"provider_tpm", "account_tph":"provider_tph", "account_tpd":"provider_tpd",
                  "account_uncached_tpm":"uncached_tpm", "account_uncached_tpd":"uncached_tpd"}
ACCOUNT_FIELDS = ACCOUNT_CAPACITY.keys() | ACCOUNT_QUOTAS.keys()
_CONTROLS_ACCOUNT_CAPACITY = [
    ("account_context_tokens", "Account model context", "Context ของ Model ในบัญชี"),
    ("account_input_tokens", "Account model input limit", "เพดาน Token ขาเข้าของบัญชี"),
    ("account_completion_tokens", "Account model completion limit", "เพดาน Token ขาออกของบัญชี"),
]
for key, label, label_th in _CONTROLS_ACCOUNT_CAPACITY:
    CONTROLS[key] = Control("accountLimits",0,0,100_000_000,"tokens",label,label_th,
        "Enter a verified limit for this exact Model from the Provider dashboard. Leave unset when unknown.",
        "ระบุค่าที่ตรวจจากหน้า Provider ของ Model นี้ เว้นว่างเมื่อยังไม่ทราบ",True)
for field, key in ACCOUNT_QUOTAS.items():
    limit = CONTROLS[key]
    CONTROLS[field] = Control("accountLimits",0,0,limit.high,limit.unit,
        limit.en.replace("Local ", "Account ").replace("Uncached ", "Account uncached "),
        "โควตาบัญชี · " + limit.th,
        "Use the account dashboard value. AgentTree enforces a local reserve below this ceiling.",
        "ใช้ค่าจากหน้าบัญชี ระบบบังคับใช้เพดานในเครื่องต่ำกว่าค่านี้เพื่อเผื่อการใช้งาน",True)
CONTROLS["context_ceiling_tokens"] = Control("tokens",0,0,100_000_000,"tokens",
    "Administrator context ceiling","เพดาน Context ที่ผู้ดูแลกำหนด",
    "Maximum combined input and completion for this scope. Leave unset to use the known model capacity.",
    "จำกัดผลรวม Token ขาเข้าและขาออกในขอบเขตนี้ เว้นว่างเพื่อใช้ความจุของ Model ที่ทราบ",True)


def _account_data(model_row):
    values = model_row.values if model_row else {}
    return {**{target: values[key] for key,target in ACCOUNT_CAPACITY.items() if values.get(key)},
            "quota": {target: values[key] for key,target in ACCOUNT_QUOTAS.items() if values.get(key)}}


def _account_recommendations(account, percent):
    return {key:max(1, limit * percent // 100) for key,limit in account.get("quota", {}).items()}


def default(key):
    spec = CONTROLS[key]
    raw = os.getenv(spec.env) if spec.env else None
    if raw is None:
        return spec.default
    try:
        value = int(raw)
        if spec.low <= value <= spec.high:
            return value
    except ValueError:
        pass
    from backend.services.errors import RunRequestError
    raise RunRequestError("ARCHITECT_CONFIGURATION", "An Architect server limit is invalid.", status_code=503)


QUOTA_LIMITS = {"provider_rpm", "provider_rph", "provider_rpd", "provider_concurrency", "provider_tpm", "provider_tph", "provider_tpd",
                "uncached_tpm", "uncached_tpd", "provider_interval_ms", "burst_capacity"}
QUOTA_KEYS = QUOTA_LIMITS | {"queue_capacity"}
FAMILY_RECOMMENDATIONS = {"provider_rpm", "provider_concurrency", "provider_interval_ms", "burst_capacity"}


def resolve(db, connection=None, model=None, *, rows=None, group=None, family=None):
    if connection and family is None:
        item = db.get(ProviderConnection, connection)
        family = item.provider_type if item else None
    tail = ([f"provider/{connection}"] if connection else []) + ([f"model/{model}"] if model else [])
    if rows is None:
        rows = {row.scope: row for row in db.scalars(select(RuntimePolicy).where(
            RuntimePolicy.scope.in_(["system", *tail, f"family/{family}"])))}
    provider = rows.get(f"provider/{connection}")
    group = group or (provider.values.get("quota_group") if provider else None)
    scope_order = ["system"]
    if family:
        scope_order.append(f"family/{family}")
    if group:
        quota_scope = f"quota/{group}"
        scope_order.append(quota_scope)
        if quota_scope not in rows:
            row = db.get(RuntimePolicy, quota_scope)
            if row:
                rows[quota_scope] = row
    scope_order.extend(tail)
    target = scope_order[-1]
    values = {key: default(key) for key in CONTROLS}
    sources = {key: "default" for key in CONTROLS}
    for scope in scope_order:
        if scope in rows:
            for key, value in rows[scope].values.items():
                if key in CONTROLS and (key not in ACCOUNT_FIELDS or scope == f"model/{model}"):
                    values[key], sources[key] = value, scope
    if family and values["profile_mode"] != 2:
        stored = db.get(ProviderModel, model) if model else None
        recommendation = local_defaults(family, stored.model_id if stored else None)
        account = _account_data(rows.get(f"model/{model}"))
        for key, value in _account_recommendations(account, values["auto_headroom"]).items():
            recommendation[key] = min(recommendation.get(key, value), value)
        for key, value in recommendation.items():
            if sources[key] == "default":
                values[key], sources[key] = value, "recommended"
    if sources["profile_mode"] == "default" and any(source in scope_order for key, source in sources.items()
                                                      if key != "profile_mode" and key not in ACCOUNT_FIELDS):
        # Legacy explicit options still take precedence over inherited defaults.
        values["profile_mode"], sources["profile_mode"] = 2, "legacy"
    if sources["architect_output_ceiling"] == "default" and sources["output_tokens"] in scope_order:
        values["architect_output_ceiling"], sources["architect_output_ceiling"] = values["output_tokens"], sources["output_tokens"]
    bounds = [(rows[scope].values[key], scope) for scope in scope_order if scope in rows
              for key in ("context_ceiling_tokens", "unknown_context_tokens") if rows[scope].values.get(key)]
    if bounds:
        values["context_ceiling_tokens"], sources["context_ceiling_tokens"] = min(bounds)
    for key in ("architect_output_ceiling", "runtime_output_ceiling"):
        for scope in scope_order:
            configured = rows[scope].values.get(key) if scope in rows else None
            if configured is not None and configured < values[key]:
                values[key], sources[key] = configured, scope
    for key, ceiling in (("architect_seconds","architect_max_seconds"), ("default_team","team_limit")):
        if values[key] > values[ceiling]:
            values[key], sources[key] = values[ceiling], sources[ceiling]
    return values, sources, rows.get(target)


def scope_parts(db, scope):
    if scope == "system":
        return None, None
    kind, _, identity = scope.partition("/")
    if kind == "quota" and identity.isascii() and identity.isdecimal() and 1 <= len(identity) <= 6 and str(int(identity)) == identity and 1 <= int(identity) <= 999999:
        return None, None
    if kind == "provider" and db.get(ProviderConnection, identity):
        return identity, None
    if kind == "model" and (item := db.get(ProviderModel, identity)):
        return item.provider_connection_id, identity
    raise HTTPException(404, "Unknown policy scope")


def setting_allowed(key, scope):
    if key == "failover_independent_quota" or key in ACCOUNT_FIELDS:
        return scope.startswith("model/")
    if key == "quota_group":
        return scope.startswith("provider/")
    if scope == "system":
        return True
    if scope.startswith("quota/"):
        return key in QUOTA_KEYS
    if scope.startswith("model/"):
        return CONTROLS[key].scoped or key in QUOTA_KEYS
    return CONTROLS[key].scoped or key in QUOTA_KEYS


def describe(db, scope, *, overrides=None):
    from backend.schemas.provider import ProviderType
    family = scope.removeprefix("family/") if scope.startswith("family/") else None
    if family and family not in {item.value for item in ProviderType}:
        raise HTTPException(404, "Unknown provider family")
    identities = (None, None) if family else scope_parts(db, scope)
    if identities[0]:
        family = db.get(ProviderConnection, identities[0]).provider_type
    stored = db.get(ProviderModel, identities[1]) if identities[1] else None
    recommendations = local_defaults(family, stored.model_id if stored else None) if family else {}
    group = int(scope.split("/")[1]) if scope.startswith("quota/") else None
    rows = None
    if overrides is not None:
        scopes = {"system", scope, f"family/{family}", f"provider/{identities[0]}", f"model/{identities[1]}"}
        rows = {row.scope: row for row in db.scalars(select(RuntimePolicy).where(RuntimePolicy.scope.in_(scopes)))}
        prior = rows.get(scope)
        rows[scope] = SimpleNamespace(values=overrides, revision=prior.revision if prior else 0)
    values, sources, row = resolve(db, *identities, group=group, family=family, rows=rows)
    policy = provider_policy(db, *identities, policy_rows=rows) if identities[0] else {}
    metadata = policy.get("_model_metadata") or {}
    recommendations.update(metadata.get("recommended", {}))
    layers = policy.get("_traffic_layers", [])
    return {"scope":scope, "revision":row.revision if row else 0, "overrides":row.values if row else {},
            "model_metadata": policy.get("_model_metadata"),
            "context_ceiling": policy.get("context_ceiling_tokens") or None,
            "profile_source": sources["profile_mode"],
            "controls":{key:{**asdict(spec), "default":recommendations.get(key, default(key)), "value":values[key], "source":sources[key],
                             "restart_required":key in {"run_workers", "run_queue"},
                             "layered_limit": key in QUOTA_LIMITS,
                             "quota_ceilings": [{"scope": name, "value": limits[key]} for name, limits in layers
                                                if key in QUOTA_LIMITS and limits.get(key, 0) > 0]}
                        for key,spec in CONTROLS.items() if setting_allowed(key, scope)}}


active_policy = ContextVar("studio_provider_policy", default=None)


@contextmanager
def use_policy(values):
    token = active_policy.set(values)
    try:
        yield
    finally:
        active_policy.reset(token)


def provider_policy(db, connection, identity, *, family_name=None, policy_rows=None):
    """Resolve request options and independent aggregate/local quota ceilings."""
    if family_name is None:
        item = db.get(ProviderConnection, connection)
        family_name = item.provider_type if item else None
    values, sources, _ = resolve(db, connection, identity, family=family_name, rows=policy_rows)
    family = f"family/{family_name}" if family_name else None
    group = f"quota/{values['quota_group']}" if values["quota_group"] else None
    if policy_rows is None:
        ids = [part for part in ("system", family, group, f"provider/{connection}",
                                f"model/{identity}" if identity else None) if part]
        policy_rows = {row.scope: row for row in db.scalars(select(RuntimePolicy).where(RuntimePolicy.scope.in_(ids)))}
    rows = {scope:row.values for scope,row in policy_rows.items()}
    aggregate = {key:default(key) for key in QUOTA_LIMITS}
    if not group:
        for key in FAMILY_RECOMMENDATIONS:
            if sources[key] == "recommended":
                aggregate[key] = values[key]
    for scope in ("system", group or family):
        aggregate.update({key:value for key,value in rows.get(scope, {}).items() if key in QUOTA_LIMITS})
    layers = [("aggregate", aggregate)]
    for scope in ([family] if group else []) + [f"provider/{connection}", f"model/{identity}" if identity else None]:
        overrides = {key:value for key,value in rows.get(scope, {}).items() if key in QUOTA_LIMITS}
        if identity and scope == f"model/{identity}":
            overrides.update({key:values[key] for key in QUOTA_LIMITS - FAMILY_RECOMMENDATIONS if sources[key] == "recommended"})
        if overrides:
            if overrides.get("burst_capacity"):
                overrides.setdefault("provider_rpm", values["provider_rpm"])
            layers.append((scope, {"provider_concurrency":32, **overrides}))
    source_kinds = {"system", "default"}
    values["_traffic_sources"] = {key:(source if source in source_kinds else source.split("/",1)[0])
                                 for key,source in sources.items() if key in QUOTA_KEYS | {
                                     "queue_seconds", "provider_retries", "transport_seconds", "local_seconds"}}
    account = _account_data(policy_rows.get(f"model/{identity}")) if identity else {}
    hard_account = _account_recommendations(account, values["auto_headroom"])
    if hard_account:
        layers.append(("account", {"provider_concurrency":32, **hard_account}))
    values["_traffic_layers"] = layers
    values["_context_policy_source"] = sources["context_ceiling_tokens"].split("/", 1)[0]
    bound = sources["context_ceiling_tokens"]
    override = rows.get(bound, {})
    values["_context_settings_control"] = "unknown_context_tokens" if (
        override.get("unknown_context_tokens") == values["context_ceiling_tokens"] and
        override.get("context_ceiling_tokens") != values["context_ceiling_tokens"]
    ) else "context_ceiling_tokens"
    values["_context_settings_scope"] = bound if bound == "system" or bound.startswith(("provider/", "model/", "family/")) else (
        f"model/{identity}" if identity else "system"
    )
    stored = db.get(ProviderModel, identity) if identity else None
    if stored is not None:
        values["_model_metadata"] = model_metadata(family_name, stored.model_id, json.loads(stored.metadata_json or "{}"), stored.discovered_at, account=account)
        values["_model_metadata"]["recommended"].update({
            key:min(values["_model_metadata"]["recommended"].get(key, limit), limit)
            for key,limit in hard_account.items()})
    values["_fixed_architect_output"] = sources["output_tokens"] not in {"default", "recommended"}
    values["_stage_output"] = {operation: values[key] for operation,key in {
        "root_planning":"root_planning_tokens", "decomposition":"manager_planning_tokens",
        "specialist":"specialist_tokens", "manager_review":"manager_review_tokens", "manager_synthesis":"manager_review_tokens",
        "final_review":"final_review_tokens", "root_synthesis":"root_synthesis_tokens"}.items() if sources[key] != "default"}
    return values


def model_policy(db, connection_id, model_id):
    identity = db.scalar(select(ProviderModel.id).where(
        ProviderModel.provider_connection_id == connection_id, ProviderModel.model_id == model_id))
    return provider_policy(db, connection_id, identity)
