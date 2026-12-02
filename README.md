# Production AI Agent（Jetson Orin Nano 離線生產 Agent）

> 繁體中文快速上手（含 API Key、Llama Chat 截圖）：[`README.zh-TW.md`](README.zh-TW.md)

在工廠區網或完全離線環境中運行：接收 Windows Fixture PC 的測試 log → 正規化存入 SQLite → 以 SQL/Python 做良率、Multi-up 失敗分析、規則引擎 → 由本地 LLM（PydanticAI）**只負責解釋證據**，產生工程師摘要。
實作依據：`production_ai_agent_jetson_cursor_spec.md`（Phase 0–3 的垂直切片）。

> **核心原則**：Python 控制執行、狀態、權限與生產邏輯；LLM 只做解釋。LLM 永遠不計算 yield / FPY / 風險分數，也沒有任何寫入或控制工具。

---

## 1. Download / Run / Release

Repo: [willnien10005914/production_agent](https://github.com/willnien10005914/production_agent)

### Download

```bash
# A) Git clone (code only; model via install or release zip)
git clone git@github.com:willnien10005914/production_agent.git
cd production_agent

# B) GitHub Release zip (code + GGUF model + temp/ FCT samples when published)
#    https://github.com/willnien10005914/production_agent/releases
curl -L -o production-agent-v0.1.zip \
  https://github.com/willnien10005914/production_agent/releases/download/v0.1/production-agent-v0.1.zip
unzip production-agent-v0.1.zip && cd production-agent-v0.1
```

Works on **Jetson Orin**, **x86 Ubuntu**, and **Windows**.
- Jetson / Ubuntu: `llama-server` via `./run.sh llm` (see below).
- Windows: **Ollama** (uses NVIDIA GPU when available, e.g. RTX 4090) via `.\run.ps1` — see section 2B and `RELEASE.txt`.

### Install & run

```bash
./install.sh                 # .venv, deps, .env, DB, llama-server for this arch
# If the zip already contains models/*.gguf, skip --pull-model.
# Otherwise: ./install.sh --pull-model

# Only needed if app/web/llama-chat/ is missing (release zip usually includes it):
./scripts/build_llama_chat.sh

./run.sh llm                 # llama-server on :8080
./run.sh                     # agent + UI → http://<host-ip>:8000/
# Optional:
./run.sh demo                # synthetic DEMO data
./run.sh sandbox             # seed XU6 sandbox from temp/ FCT + TRD
./run.sh status              # health + LLM
SKIP_SANDBOX=1 ./run.sh      # start without auto-seeding sandbox
```

繁體中文 UI 操作（API Key、Skills）：[`README.zh-TW.md`](README.zh-TW.md)

**統一 Web UI**：`:8000` 提供修改過的 **Llama Chat**。左側對話；側欄 **Production dashboard / Skills / Tools**。舊版 Dashboard：`/legacy`。llama-server 由 agent 同源代理（`/v1`、`/props`…）。

`install.sh` 選項：

| 選項 | 說明 |
|---|---|
| `--pull-model` | 下載 Qwen2.5-1.5B Instruct GGUF 到 `models/`（預設**不會**自動下載） |
| `--skip-llama` | 不安裝 `llama-server` |
| `--use-ollama` | 改走 Ollama（不安裝 llama-server；`--pull-model` 時改 `ollama pull`） |
| `--wheelhouse DIR` | 離線安裝：先在同架構、同 Python 版本的連網機器執行 `pip download -d wheels -r requirements.txt`，再把 `wheels/` 帶過來 |
| `--with-systemd` | 安裝並啟用 `production-agent.service` + `llama-server.service`（需要 sudo） |
| `--python PATH` | 指定 Python（需 ≥ 3.10） |
| `--skip-tests` | 略過安裝後自我測試 |

`run.sh` 子命令：`start`（預設）、`llm`、`llm-stop`、`demo`、`sandbox`、`status`、`test`、`initdb`、`collector`。

### Release to GitHub

Pack **code + model + temp/ test logs** (portable; llama-server is installed per-host):

```bash
./release.sh -v0.1                 # → dist/production-agent-v0.1.zip|.tar.gz + SHA256SUMS
# ./release.sh -v0.1 --with-llama-server   # also pack THIS host's llama-server (not portable)
# ./release.sh -v0.1 --no-model            # omit GGUF
# ./release.sh -v0.1 --format zip

git add release.sh README.md README.zh-TW.md .gitignore
git commit -m "Add release.sh and document download/run/release."
git push origin main

# Publish GitHub Release + upload archives (needs gh auth)
gh release create v0.1 \
  dist/production-agent-v0.1.zip \
  dist/production-agent-v0.1.tar.gz \
  dist/SHA256SUMS-v0.1.txt \
  --title "v0.1" \
  --notes-file dist/production-agent-v0.1/RELEASE.txt
```

**Python 版本**：規格建議 3.11+。JetPack 6（Ubuntu 22.04）內建 3.10，本專案需要 **≥ 3.10**。安裝時**不會**更動系統 Python，全部裝在 `.venv`。若你要 3.11+，用 `./install.sh --python /path/to/python3.11`。
## 2. 本地 LLM 設定（任選其一，皆為 OpenAI 相容端點）

LLM 只透過 `app/agent/llm_provider.py` 這一個 adapter 存取，換 runtime 只改 `.env`：

```bash
# A) llama.cpp / llama-server（預設，Jetson CUDA）
./install.sh --pull-model
./run.sh llm
# .env:  LLM_BASE_URL=http://127.0.0.1:8080/v1
#        LLM_MODEL=qwen2.5-1.5b-instruct
#        LLM_MODEL_PATH=models/qwen2.5-1.5b-instruct-q4_k_m.gguf

# B) Ollama (recommended on Windows)
./install.sh --use-ollama --pull-model   # Linux
# Windows PowerShell:
#   ollama pull qwen2.5:1.5b
#   .\run.ps1
# .env:  LLM_BASE_URL=http://127.0.0.1:11434/v1   LLM_MODEL=qwen2.5:1.5b
```

- 預設模型是 **Qwen2.5-1.5B-Instruct Q4_K_M GGUF**（約 1.1GB），適合 Orin Nano 8GB。
- `install.sh` 會把 CUDA 版 `llama-server` 裝到 `third_party/llama-server/current/`（Jetson / Ubuntu）。
- **Windows**：用 Ollama（`.\run.ps1`）。有 NVIDIA GPU（例如 RTX 4090）時 Ollama 會走 GPU；agent 會為 Llama Chat 合成 `/props`，避免顯示 Server unavailable。
- 一次只載入一個模型、context 從 8K 起；`./run.sh status` 或畫面右上角可看 LLM 是否連得上。
- `LLM_OUTPUT_MODE=prompted`（預設）把 JSON schema 放進 prompt，**不依賴模型的 tool calling**，對小模型較穩；若你的模型 tool calling 可靠，可改 `tool`。
- **LLM 掛掉時**：收資料、SQL 分析、規則引擎、Dashboard 全部照常，分析任務自動退回「確定性報告」（報告會標示 `generated_by: deterministic_fallback`）。
- 沒有 GPU 的 Intel 筆電：同樣可用（`llama-server` CPU 版或 Ollama CPU）；本專案本身是純 CPU、約數十 MB RAM。

## 3. 架構

```
Fixture PC (collector, 純標準庫)          Jetson / Intel NB
  讀 log(offset) → 本地 SQLite 佇列 ──HTTP──► FastAPI ─► ingestion（冪等、逐筆 ACK）─► SQLite(WAL)
  逐筆 ACK 後才刪佇列                              │
                                                  ├─ analytics / rule_engine（確定性）
                                                  └─ Agent Controller ─ 固定 workflow ─► 唯讀 tools
                                                          │                                 │
                                                          └─ PydanticAI ─► 本地 LLM（只解釋證據，可缺席）
```

| 路徑 | 內容 |
|---|---|
| `app/services/ingestion_service.py` | 驗證、時區強制、冪等寫入；**commit 後才 ACK** |
| `app/services/analytics_service.py` | yield / FPY / 分佈 / 趨勢 / Multi-up（SQL+Python） |
| `app/services/rule_engine.py` + `config/rules.json` | 可設定、版本化規則與風險分數 |
| `app/tools/production_tools.py` | 6 個唯讀、參數化的 tool（**沒有**通用 SQL / shell tool） |
| `app/agent/controller.py` | 任務路由、權限、工具上限/逾時、稽核、輸出驗證 |
| `app/agent/policies.py` | 各任務允許的 tools 與固定 workflow、系統提示、prompt 版本 |
| `app/skills/*/SKILL.md` | 版本控管的程序說明（Skill **不授予權限**，權限由 policies 決定） |
| `collector/windows_collector/` | Windows 收集器 + log parser 介面 |
| `app/web/index.html` | 離線 Dashboard + 對話（無 CDN，純靜態） |

任務類型：`log_analysis`、`multiup_analysis`、`fixture_diagnosis`、`yield_analysis`、`risk_assessment`、`daily_summary`、`manufacturing_sandbox`。未知類型被拒絕；聊天若無法歸類則進入**無生產資料/無工具**的一般問答。
### 指標定義（寫死在程式與 API 回應的 `definitions`）
- **unit** = 時間窗內不同的 `serial_number`。
- **Yield %** = 時間窗內「沒有任何 FAIL/ERROR 紀錄」的 unit ÷ unit 總數。
- **FPY %** = 每個 test_item 的**第一次**結果皆為 PASS 的 unit ÷ unit 總數（之後的 retest 不計入 FPY）。
- **失敗率** = (FAIL+ERROR) ÷ 非 SKIP 紀錄。
- 這些定義（尤其 retest 政策）請與製造工程師確認後再作為正式指標。

### 規則（`config/rules.json`，每則警示含 rule id+版本、時間窗、觀測值、門檻、證據 ID、嚴重度、建議調查）
`R-MULTIUP-001` 同一 panel 同測項多位置失敗；`R-CHANNEL-001` 同一治具 channel 對同測項跨多序號重複失敗；`R-YIELD-001` 樣本數足夠時失敗率超門檻；`R-FIXTURE-001` 失敗特徵吻合治具歷史中的 known_issue。
Board position 與 fixture channel **分開保存**；只有在 `fixture_channel_map` 有明確對應時才會比較，否則報告會註明「未定義對應」。

## 4. API（`X-API-Key` header = `.env` 的 `AGENT_API_KEY`）

| Method | Endpoint | 說明 |
|---|---|---|
| GET | `/api/v1/health` | 服務、DB schema、RAM/swap/溫度（無需 key） |
| GET | `/api/v1/health/llm` | 本地 LLM 是否可連、模型是否存在（無需 key） |
| POST | `/api/v1/events/batch` | 收 Fixture PC 事件，逐筆回 `accepted/duplicates/rejected` |
| GET | `/api/v1/production/summary?hours=24&station_id=` | 確定性指標 |
| GET | `/api/v1/dashboard` | Dashboard 用的彙總 |
| GET | `/api/v1/alerts` | 規則警示 + 風險分數 |
| POST | `/api/v1/agent/chat` | 自然語言（自動路由）：`{"message":"分析最近8小時 multi-up 失敗"}` |
| POST | `/api/v1/agent/analyze` | 指定任務：`{"task_type":"multiup_analysis","hours":8,"station_id":"ICT-01"}` |
| GET | `/api/v1/agent/tasks/{id}` | 任務結果 + 工具呼叫稽核 |

```bash
KEY=$(grep ^AGENT_API_KEY .env | cut -d= -f2)
curl -s -H "X-API-Key: $KEY" "http://127.0.0.1:8000/api/v1/production/summary?hours=24" | python3 -m json.tool
curl -s -H "X-API-Key: $KEY" -H 'Content-Type: application/json' \
  -d '{"task_type":"fixture_diagnosis","hours":8}' http://127.0.0.1:8000/api/v1/agent/analyze | python3 -m json.tool
```
事件格式見規格 §6（`event_time` 必須含時區，例如 `2026-11-30T09:30:15.123+08:00`；無時區會被拒絕）。

## 5. Windows Fixture PC collector

只用 Python 標準庫（3.8+），免安裝套件：
1. 把 `collector/` 資料夾複製到 Fixture PC（例如 `C:\ProductionCollector\collector`）。
2. 複製 `collector_config.example.json` → `collector_config.json`，填入 `endpoint`（Jetson IP）、`api_key`、`station_id`、`fixture_id`、`log_globs`。
3. 在 `C:\ProductionCollector` 執行 `collector\run_collector.bat`（或做成 Windows 排程/服務）。

行為：以 byte offset 增量讀取（不是「讀最後 N 行」）、只處理完整行、偵測 rotation/truncation、事件與 offset 同一交易寫入本地佇列、**確定性 event_id**（重讀不會重複）、指數退避重送、伺服器 ACK 後才刪除；被伺服器拒絕的事件進 `dead_letter` 表。
**接你自己的 log 格式**：在 `collector/windows_collector/parsers.py` 新增一個 `parse_line()` 類別並註冊到 `PARSERS`，config 的 `parser` 填名稱。範例格式見該檔開頭。
已知限制：log 被改名輪替後，舊檔剩餘未讀的尾端不會再被讀取；請讓 collector 掃描間隔遠小於輪替週期。

## 6. 安全與邊界（規格 §12）
- API 皆需 `X-API-Key`（`.env` 空白 = 關閉驗證，**僅限 localhost 測試**）。預設只綁 `127.0.0.1`；要讓 Fixture PC 連入，把 `.env` 的 `AGENT_HOST` 改成 `0.0.0.0`（或工廠網卡 IP）。**目前未內建 TLS**：請依工廠網路政策置於反向代理（如 nginx/caddy）或內網隔離之後。
- 不要把 Ollama (11434) / llama-server (8080) / DB 暴露到不受信任網路。
- LLM 沒有：shell、任意 Python、任意 SQL、寫入、停線/放行/隔離權限。報告一律 `requires_engineer_review=true`，假設一律標示「未確認」，LLM 引用的證據 ID 若不存在會被移除，無證據的假設會被丟棄。
- 稽核：`agent_tasks`、`analysis_records`（模型/prompt 版本）、`tool_audit`（每次工具呼叫）。
- 不含任何雲端相依或外部遙測。Dashboard 明確標示 DEMO 資料。

## 7. 測試與驗證狀態（請務必讀）

```bash
./run.sh test        # 37 個測試
```
- **已在開發環境實際執行並通過**：資料庫遷移、冪等寫入/重複/逐筆拒絕、時區正規化、yield/FPY（含 retest）、分佈、4 條規則、風險分數、唯讀 tools、collector（重啟續讀、半行、斷網重送、ACK 遺失、rotation/truncation、dead-letter、不可解析行）、Dashboard JS 語法。
- **Controller / 路由 / 政策**：邏輯測試通過，但開發環境沒有網路，**無法安裝真正的 `pydantic`**，所以這 6 個測試當時是用簡化替代品跑的；在你的 Jetson 上 `install.sh` 裝好真正套件後會用真的 pydantic 執行（請看 `./run.sh test` 是否 `skipped=0`）。
- **未能驗證（需在你的裝置上確認）**：FastAPI 路由實際啟動與 HTTP 呼叫、**PydanticAI 與你選定的本地模型實際串接**（版本 API 與模型輸出品質）、ARM64 套件安裝、記憶體/延遲/溫度、Dashboard 在瀏覽器的實際呈現。第一次請依序執行：`./install.sh` → `./run.sh` → `./run.sh status` → 開網頁 → `./run.sh demo` → 在對話框測試。
- 規格 Phase 4（FTS5/RAG）、Phase 5（壓力/資安審查）**尚未實作**；`fixture_history` 與 `fixture_channel_map` 目前以 SQL 手動維護（尚無匯入 UI）。

## 8. 疑難排解
| 現象 | 處理 |
|---|---|
| `venv creation failed` | `sudo apt install python3-venv` 後重跑 |
| pip 離線失敗 | 用 `--wheelhouse`（見上） |
| 右上 `LLM: down (deterministic mode)` | 確認 Ollama/llama-server 已啟動、`LLM_BASE_URL`、`LLM_MODEL`；`curl $LLM_BASE_URL/models` |
| 報告 limitations 出現 `LLM not used: ...` | 內容即錯誤原因（逾時、模型不存在、輸出不合 schema…）；可調高 `AGENT_ANALYSIS_TIMEOUT_S` |
| 分析回 429 | 同時只跑一個分析，稍後重試 |
| Fixture PC 一直重送 | 看 collector 日誌與 `GET /api/v1/health`；伺服器 DB 不可用時不會 ACK（設計如此） |

## 9. 目錄
```
install.sh  run.sh  release.sh  .env.example  requirements.txt  pyproject.toml
config/rules.json
app/{main.py,config.py,schemas.py,agent/,api/,services/,tools/,database/,skills/,sandbox/,web/}
collector/{windows_collector/,collector_config.example.json,run_collector.bat}
scripts/{init_db.py,demo_data.py,sandbox_xu6_simulate.py,build_llama_chat.sh}
tests/   patches/llama-chat/   deploy/systemd/
temp/（本機 FCT 樣本，版控忽略；會打進 release 包）  dist/（release 產物，版控忽略）
data/（執行後產生，不進版控）
```
