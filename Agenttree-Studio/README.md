# AgentTree Studio

AgentTree Studio คือ Web Application สำหรับออกแบบ ตั้งค่า ทดสอบ ตรวจสอบ และเชื่อมต่อ Multi-Agent Tree ที่ทำงานด้วย [AgentTree Core](https://github.com/FlukeNoppanan/Agenttree) โดยมี **Chat-First UI / Primary Assistant**, **AI Team Architect**, **Visual Builder**, **Guided Wizard**, และ **Public API v3** อยู่ใน workflow เดียวกัน

**Application version: 0.1.0** · Core wheel: **`0.2.3rc3`** · โครงการปริญญานิพนธ์ระดับปริญญาตรี / research prototype

## ภาพรวม

Tree กำหนดว่า Agent แต่ละตัวมีบทบาทอะไร เหมาะกับงานประเภทใด และใช้ Model หรือ Tool ใด ไม่ได้เป็น workflow ที่ลาก Node ชนิดใดมาต่อกันก็ได้:

- **Root** ประสานงานระดับ Tree และตรวจผลลัพธ์สุดท้าย
- **Manager** แบ่งงาน มอบหมายให้ Specialist ตรวจผล และขอแก้ไขตามขอบเขตที่กำหนด
- **Specialist** ทำงานเฉพาะด้านตาม Capability, Model และ Tools ที่ได้รับ

Orchestration Engine เป็น runtime/controller ที่ควบคุมการทำงาน ไม่ใช่ AI Agent อีกตัวหนึ่ง Studio เก็บ configuration และ Execution ส่วน Core เป็น framework package แยก repository

## ความสามารถหลัก

| ส่วน | สิ่งที่ใช้งานได้ |
| --- | --- |
| Chat-First UI & Primary Assistant | หน้าแชทหลักสำหรับผู้ใช้ทั่วไปพร้อมจัดการสนทนา (Conversations), แนบไฟล์/PDF, เลือก Primary Assistant และสลับไปหน้า Workspace/Studio ได้ทันที |
| AI Team Architect | Multi-stage AI Team Architect ที่ออกแบบโครงสร้าง Root/Manager/Specialist, กำหนด Tools/Skills และสร้าง Draft เพื่ออนุมัติเป็น Tree พร้อมใช้งาน |
| Build | Visual Builder พร้อม drag/drop, hierarchy connections, shared Tool/MCP nodes, Inspector, Undo/Redo และ Auto Layout; Guided Wizard ใช้ Tree model เดียวกัน |
| Configure | Provider/Model แยกตาม Agent, Capability, Instructions, Tools และ backend-authoritative readiness |
| Templates | เริ่มจาก Template หรือ Blank Tree และบันทึก Tree เป็น Template ตามกติกาการตัด environment bindings ที่มีอยู่ |
| Providers | การเชื่อมต่อ Provider, model discovery และ qualification เพื่อแยก Model ที่พบออกจาก Model ที่ใช้งานกับ AgentTree ได้ |
| Tools / MCP | Built-in Tools, HTTP Tools, MCP stdio / Streamable HTTP และ Artifact Output; Tools เป็นทรัพยากร ไม่ใช่ Agent |
| Test | Playground และ Chat Workspace สร้าง Run จริงพร้อมติดตามสถานะแบบ real-time |
| Inspect | Executions, Live View, durable events, Execution Trace, final result, Artifacts และ cancellation |
| Connect | **Public API V1/V2/V3** (OpenAPI spec ใน [docs/public-api-v3.openapi.json](docs/public-api-v3.openapi.json)), Incoming Webhook และ outgoing Result Destination |
| Access & Security | Sessions, Users, permissions, Tree grants แบบ selected/all, API Keys, Security Events, Production fail-fast guards และ Trusted-Proxy Rate Limiting |
| Operations & Maintenance | `compose.prod.yaml` (Nginx production frontend + secure cookies) และ `scripts/prune_runtime_db.py` สำหรับ retention pruning และ `VACUUM` ของ `data/runtime.sqlite3` |
| UX | Getting Started, Welcome พร้อม temporary snooze, Light/Dark และ English/Thai |

## สถาปัตยกรรม

```mermaid
flowchart TD
    User[User / External Application] --> UI[React + TypeScript Frontend]
    User --> API[FastAPI Studio Backend]
    UI --> API
    API --> DB[(PostgreSQL)]
    API --> Runs[Studio Runs / Events / SSE / Artifacts]
    Runs --> Core[AgentTree Core package]
    Core --> Engine[Orchestration Engine - controller]
    Engine --> Root[Root]
    Root --> Manager[Managers]
    Manager --> Specialist[Specialists]
    Engine --> Bindings[Provider / Model / Tool / MCP bindings]
    Engine --> Result[FinalResult / Trace / Artifact]
    Result --> Runs
```

Frontend ใช้ `/api` proxy ไปยัง backend ใน Docker network ส่วน URL ที่ผู้ใช้เรียกใช้เป็น URL ของ deployment ไม่ใช่ชื่อ container ภายใน PostgreSQL เก็บข้อมูล Studio; Artifact bodies อยู่ใน persistent storage ของ backend

## Workflow การใช้งาน

1. เข้าสู่ระบบ เปิด **Getting Started** จาก top bar เมื่อต้องการคำแนะนำ
2. เชื่อมต่อ **AI Provider** และเลือก Model ที่ผ่าน qualification
3. กด **Create Tree** แล้วเลือก **Visual Builder** หรือ **Guided Wizard**; ใช้ Template หรือ Blank Tree ตามงาน
4. ตั้งค่า Root, Manager และ Specialist ให้ครบ ตรวจ issues จน Tree พร้อมใช้งาน
5. เปิด **Playground** ใส่ input จริงเพื่อทดสอบ Tree
6. ดู Result และเปิด **Execution Trace** ของ Run เดียวกันเพื่อตรวจการมอบหมายงาน การ review และการใช้ Tools
7. เปิด **Connect** เมื่อต้องการนำ Tree ไปใช้ผ่าน API หรือ Webhook

Tree ที่สร้างด้วย Wizard เปิดแก้ใน Builder ได้ และทั้งสองแบบใช้ runtime เดียวกับ API

## การติดตั้งและใช้งาน

การติดตั้งจาก release bundle ใช้ Docker และ Docker Compose พร้อม Core wheel ที่อยู่ใน `.release/core/` ตรวจ wheel ด้วย `(cd .release/core && sha256sum -c SHA256SUMS)` ก่อน build

การสร้าง wheel จาก source ต้องมี Git, Python 3.12 และ Core checkout ที่ตรงกับ release snapshot วาง Core ที่ `../Agenttree` หรือส่ง path ให้ script ใช้ toolchain จาก `requirements-build.lock` เพื่อให้ได้ wheel พร้อม checksum เดิม

```bash
git clone https://github.com/FlukeNoppanan/Agenttree.git
git clone https://github.com/FlukeNoppanan/agenttree-studio.git Agenttree-Studio
cd Agenttree-Studio
python3.12 -m venv .venv-build
.venv-build/bin/python -m pip install -r requirements-build.lock
AGENTTREE_BUILD_PYTHON=.venv-build/bin/python ./scripts/build_core_release.sh
cp .env.example .env
docker compose up -d --build
docker compose ps
```

สร้าง Studio release bundle จาก checkout ที่ตรวจแล้วด้วย `python3 scripts/package_studio_release.py .release/verification/agenttree-studio.tar.gz` คำสั่งนี้รวม Core wheel และ checksum ใช้ไฟล์ตาม allowlist และเก็บข้อมูลใน `.env`, `data/` และ local workspace ไว้ภายนอก bundle

ใช้ `cp` สำหรับการติดตั้งใหม่เท่านั้น อย่าเขียนทับ `.env` เดิม ตั้งค่า password ใน `.env` ก่อนเปิดให้เครือข่ายอื่นเข้าใช้งาน Bootstrap Admin ใช้เฉพาะ database ใหม่และไม่เปลี่ยน password ของ User ที่มีอยู่แล้ว

- Studio: [http://localhost:5173](http://localhost:5173)
- Backend API documentation: [http://localhost:8000/docs](http://localhost:8000/docs)
- PostgreSQL อยู่ภายใน Compose network

สำรอง PostgreSQL volume, `studio_key` volume และ `workspace` ร่วมกัน เพราะ encryption key และ Artifact bodies ต้องอยู่คู่กับ database อย่าใช้ `docker compose down -v` หากต้องการเก็บข้อมูลเดิม

Compose สำหรับการติดตั้งใหม่ใช้ PostgreSQL 16 พร้อม pgvector ซึ่ง Migration `0025_native_retrieval` ต้องใช้ สำหรับ PostgreSQL จาก Compose รุ่น Alpine เดิม ให้เก็บ volume เดิมไว้และทดสอบ logical backup/restore ไปยัง volume ใหม่ก่อนเปลี่ยนระบบ รวม Runtime Journal และค่ากุญแจเดิมในแผนกู้คืนด้วย

ดูรายละเอียดเพิ่มเติมใน [Getting Started](docs/getting-started.md) และ [Core runtime integration](docs/core-runtime-integration.md)

### Production Deployment (`compose.prod.yaml`)

สำหรับ deployment แบบ production ให้ใช้ [compose.prod.yaml](compose.prod.yaml) แทน `compose.yaml` (ซึ่งใช้ `vite dev` สำหรับ development):

- Frontend build ด้วย `frontend/Dockerfile.railway` (Nginx production bundle) และส่งต่อ `X-Forwarded-For` ไปยัง backend
- Backend รันในโหมด `AGENTTREE_STUDIO_DEPLOYMENT=production` พร้อม `AGENTTREE_STUDIO_SECURE_COOKIES=true` และ `AGENTTREE_STUDIO_TRUST_PROXY_HEADERS=true`
- บังคับกำหนด `POSTGRES_PASSWORD`, `AGENTTREE_STUDIO_ENCRYPTION_KEY`, `AGENTTREE_STUDIO_ADMIN_USERNAME`, `AGENTTREE_STUDIO_ADMIN_PASSWORD` (>= 12 ตัวอักษรและไม่ใช่ค่า default) และ `AGENTTREE_STUDIO_PUBLIC_ORIGIN` (HTTPS) ผ่าน environment แบบ fail-fast

### การดูแลพื้นที่จัดเก็บ (`scripts/prune_runtime_db.py`)

ฐานข้อมูล SQLite ของ runtime (`data/runtime.sqlite3`) เก็บประวัติ checkpoints, durable events และ operations ซึ่งอาจโตขึ้นตามการใช้งาน สามารถตรวจสอบและลบข้อมูลเก่าที่จบงานแล้ว (terminal states เท่านั้น) พร้อม `VACUUM` ได้ด้วย:

```bash
# ตรวจสอบจำนวนแถวและขนาดข้อมูลที่จะถูกลบ (read-only)
.venv/bin/python scripts/prune_runtime_db.py --db data/runtime.sqlite3 --retention-days 14 --dry-run

# ลบข้อมูลเก่าและ VACUUM (ควรหยุด backend ก่อนรัน)
.venv/bin/python scripts/prune_runtime_db.py --db data/runtime.sqlite3 --retention-days 14
```

### ตรวจสอบ local development

เมื่อมี Python virtual environment ที่ติดตั้ง [requirements-dev.txt](requirements-dev.txt) แล้ว (production image ใช้ `requirements-docker.txt` โดยไม่รวม `pytest`):

```bash
.venv/bin/python -m pytest -q
cd frontend
npm ci
npm test
npx tsc -b
npm run build
```

Docker ใช้ PostgreSQL; direct backend development ใช้ SQLite เป็นค่าเริ่มต้นเมื่อไม่ได้กำหนด database URL จึงควรตรวจ environment ให้ตรงกับงานที่กำลังทดสอบ

## Environment

ดูค่าเริ่มต้นและคำอธิบายใน [.env.example](.env.example) ตารางนี้แสดงเฉพาะชื่อ ไม่ใช่ credentials:

| ตัวแปร | ใช้สำหรับ |
| --- | --- |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | PostgreSQL ใน Compose |
| `FRONTEND_PORT`, `BACKEND_PORT` | Host ports |
| `AGENTTREE_STUDIO_DATABASE_URL` | Direct backend development; Compose ประกอบ URL จาก `POSTGRES_*` |
| `AGENTTREE_STUDIO_ENCRYPTION_KEY` | Fernet key; หากว่างใน Docker จะสร้างและเก็บใน volume |
| `AGENTTREE_STUDIO_ADMIN_USERNAME`, `AGENTTREE_STUDIO_ADMIN_PASSWORD` | Bootstrap Admin ของ database ใหม่ |
| `AGENTTREE_STUDIO_SECURE_COOKIES` | Cookie สำหรับ deployment ที่ใช้ HTTPS (บังคับ `true` ใน production) |
| `AGENTTREE_STUDIO_TRUST_PROXY_HEADERS` | เปิดอ่าน `X-Forwarded-For` / `X-Real-IP` สำหรับ rate limiter เมื่ออยู่หลัง trusted reverse proxy (default `false`) |
| `AGENTTREE_STUDIO_CORS_ORIGINS` | รายการ CORS origins คั่นด้วยจุลภาค (fallback เป็น `localhost`/`127.0.0.1` ตาม `FRONTEND_PORT`) |
| `AGENTTREE_PUBLIC_API_CORS_ORIGINS` | Browser origins ที่อนุญาตให้เรียก Bearer Public API |
| `AGENTTREE_STUDIO_PUBLIC_ORIGIN` | Public origin สำหรับ Connect examples และ Webhook URLs |
| `AGENTTREE_STUDIO_ARTIFACT_ROOT`, `AGENTTREE_STUDIO_MAX_ARTIFACT_BYTES` | Artifact storage/size configuration ของ backend; ตรวจ Compose สำหรับค่าที่ส่งเข้า container |

## Provider ที่รองรับ

Studio มี adapter สำหรับ **OpenAI, Gemini, Ollama, Groq, OpenRouter, Cerebras และ OpenAI-compatible endpoints** การพบชื่อ Model ไม่ได้แปลว่า Model นั้นรองรับ structured decisions หรือ Tools ที่ Tree ต้องใช้ ต้องตรวจ qualification และ readiness ก่อน Run

Credentials อ้างอิงผ่าน Secrets ที่เข้ารหัส ไม่ควรใส่ค่า Secret ลงใน Tree JSON, README หรือภาพหน้าจอ

## API และ Integration

- **[Public API V3](docs/public-api-v3.openapi.json)**: API รุ่นล่าสุดรองรับ conversation/session, streaming/background runs และการควบคุม concurrency
- **[Public API V2](docs/public-api-v2.md)**: integration แบบ background Run พร้อม status, SSE/replay, result, cancellation และ Artifacts
- **[Public API V1](docs/public-api-v1.md)**: synchronous Tree invocation สำหรับการใช้งานที่ต้องการคำตอบใน request เดียว
- **Incoming Webhook**: authenticated ingress สร้าง Run ผ่าน infrastructure เดิม ตรวจสถานะเจ้าของและสิทธิ์ Tree ไม่ใช่ Result Destination
- **Result Destination**: ส่งผลลัพธ์ออกเมื่อ Run เสร็จตาม configuration ที่มีอยู่ ไม่ใช่ Tool ของ Agent

จัดการ API Keys จาก **Account → API Keys** ค่า raw key แสดงครั้งเดียว ระบบเก็บ hash และผูกสิทธิ์กับ User ปัจจุบัน การอนุญาตให้เรียก Tree ยังขึ้นกับ action permissions และ Tree grants

## Thesis Baseline

- Application version: **0.1.0**
- Historical functional baseline: **`thesis-baseline-v0.1`** — `6438d29e96c8fdff577bc5858e5c23ca090705a2`
- UI/documentation revision: ดูสถานะ tag **`thesis-baseline-v0.1.1`** และ SHA ที่ยืนยันแล้วใน [revision manifest](docs/thesis-baseline-v0.1.1.md)
- Core frozen runtime: **`thesis-baseline-v0.1`** — `f01856b99a079c01e00c60988d3657819c95a188`

v0.1.1 เป็นงาน UI/documentation บน functional baseline เดิม ไม่ได้เปลี่ยน orchestration, Public API หรือ database schema ส่วน Core branch อาจมี README commit ใหม่กว่า frozen runtime tag

ดู [historical verification](docs/verification-thesis-baseline-v0.1/report.md) และ [post-freeze verification](docs/verification-post-freeze-ui-polish/report.md)

## สถานะโครงการและกรณีศึกษา

โครงการนี้เป็น research prototype สำหรับปริญญานิพนธ์ ไม่ได้อ้างว่าเป็น enterprise production-ready platform กรณีศึกษาต่อไปนี้ **อยู่ในแผน ยังไม่ได้เริ่มใน revision นี้**:

1. Wazuh → AgentTree → Discord
2. Network Configuration
3. Software Development

## สถานะโมดูล Experimental / NOT CERTIFIED

โมดูลต่อไปนี้อยู่ในโค้ดฐานเพื่อการวิจัยและพัฒนา แต่มีสถานะ **`Experimental / NOT CERTIFIED`** สำหรับการใช้งานระดับ production:

- **Self-Learning (AKAA / RKSA)**: ระบบวิเคราะห์ความเพียงพอของความรู้และการค้นคว้าภายนอกใน AI Team Architect ยังอยู่ระหว่างการปรับปรุงและยังไม่ผ่านการรับรองการใช้งานจริงแบบอัตโนมัติสมบูรณ์
- **Million-Record ANN Retrieval**: โครงสร้างการจัดดัชนีและค้นหาเวกเตอร์ขนาดใหญ่ (pgvector / ANN) ยังไม่ได้ผ่านการทดสอบ benchmark และ certification ที่ระดับข้อมูลหลักล้านเรคคอร์ด

## ข้อจำกัด

- Execution ที่กำลังทำงานอยู่ผูกกับ process ของ backend; browser reload reattach ได้ผ่าน persisted Run แต่ backend restart ไม่ใช่การรับประกัน recovery ของ active work และ Studio ทำเครื่องหมาย Run ที่กู้คืนไม่ได้เป็น failed
- Canvas coordinates/preferences บางส่วนอยู่ใน browser-local storage ไม่ได้เป็น shared layout ใน database
- ความสามารถและ quota ของ Provider/Model แตกต่างกัน ไม่มีการรับประกันว่า Model ทุกตัวใช้ได้หรือ fallback ไป Provider อื่นโดยอัตโนมัติ
- Docker/SDK dependencies ไม่ได้ทำให้ build เป็น hermetic snapshot ของ upstream ทุกส่วน
- A2A และ distributed multi-node execution ยังไม่ได้เป็นความสามารถที่พร้อมใช้งาน

## License

Repository ยังไม่มี LICENSE file ที่ประกาศ license เฉพาะ จึงไม่ระบุชื่อ license แทนเจ้าของโครงการ
