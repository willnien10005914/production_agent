# Production AI Agent（繁體中文使用說明）

在 Jetson Orin 上以 **Llama Chat** 作為統一介面：左側對話（本機 Qwen2.5），右側顯示 **Skills / Tools / Dashboard**。

完整技術說明、下載／執行／發佈指令：[`README.md`](README.md)  
Repo：https://github.com/willnien10005914/production_agent

![Llama Chat + Skills 側欄](docs/screenshots/01-llama-chat-skills.png)

---

## 0. 下載、執行、發佈（摘要）

```bash
# 下載原始碼
git clone git@github.com:willnien10005914/production_agent.git && cd production_agent

# 或下載 GitHub Release（含模型與 temp/ 測試 log）
# https://github.com/willnien10005914/production_agent/releases

# 安裝並執行
./install.sh          # 若 zip 已含 models/*.gguf 可不加 --pull-model
./run.sh llm
./run.sh              # http://<Jetson-IP>:8000/

# 打包並上傳 Release
./release.sh -v0.1
git add -A && git commit -m "Release packaging" && git push origin main
gh release create v0.1 dist/production-agent-v0.1.zip \
  dist/production-agent-v0.1.tar.gz dist/SHA256SUMS-v0.1.txt \
  --title "v0.1" --notes-file dist/production-agent-v0.1/RELEASE.txt
```

---

## 1. 開啟網頁

瀏覽器請連到 Jetson 的 IP（USB 網路常見為 `192.168.55.1`），**不要**用你筆電自己的 `localhost`：

```text
http://192.168.55.1:8000/
```

啟動服務（在 Jetson 上）：

```bash
cd ~/production-agent
./run.sh llm    # llama-server（:8080，本機）
./run.sh        # 統一 UI + API（:8000）
```
---

## 2. API Key（必填）

右側側欄 **Skills / Tools / Dashboard** 都會要求 `X-API-Key`，請貼上：

```text
ruKk2o9ZdeeJMrt_gQN6k9CIcJuw9amt
```

此金鑰對應本機 `.env` 的：

```bash
AGENT_API_KEY=ruKk2o9ZdeeJMrt_gQN6k9CIcJuw9amt
```

貼上後按側欄 **Refresh**（或 Dashboard 的 Refresh）。

> 若之後重新執行 `./install.sh` 且重新產生 `.env`，金鑰可能變更，請以 `grep ^AGENT_API_KEY= .env` 為準。

---

## 3. 畫面說明

### Skills（技能）— 可選取並在聊天中執行

1. 右側 **Skills** 點選一個技能（例如 `yield_analysis`）  
2. 上方會顯示 **Active skill**；聊天框上方也會提示 *Next message runs skill*  
3. 在左側輸入問題後送出 → 會呼叫 `/api/v1/agent/analyze`（執行該 skill 的固定工具流程）  
4. 要改回一般 Qwen 對話：按 **Clear** / **Use normal chat**

![Skills 面板](docs/screenshots/01-llama-chat-skills.png)

### Tools（工具）

列出固定的唯讀生產工具（例如 `get_test_summary`、`get_multiup_failures`）。工具為程式碼審查後的 Python，不會由模型任意新增寫入型工具。

![Tools 面板](docs/screenshots/02-llama-chat-tools.png)

### Dashboard（儀表板）

良率、失敗分布、規則告警、collector 狀態與 LLM 連線狀態。

![Dashboard 面板](docs/screenshots/03-llama-chat-dashboard.png)

### 搜尋（保留）

Llama Chat 對話搜尋仍可用：

- 快捷鍵：`Ctrl+K`（macOS：`Cmd+K`）
- 側欄搜尋圖示

![對話搜尋](docs/screenshots/04-llama-chat-search.png)

---

## 4. 模型與 LLM

| 項目 | 設定 |
|------|------|
| 介面 | `http://192.168.55.1:8000/`（客製 Llama Chat） |
| 推論伺服器 | `llama-server` → `http://127.0.0.1:8080/v1`（由 agent 同源代理） |
| 模型 | Qwen2.5-1.5B-Instruct Q4_K_M GGUF |
| `.env` | `LLM_BASE_URL=http://127.0.0.1:8080/v1`<br>`LLM_MODEL=qwen2.5-1.5b-instruct`<br>`LLM_MODEL_PATH=models/qwen2.5-1.5b-instruct-q4_k_m.gguf` |

畫面底部模型標籤應顯示類似：`qwen2.5 1.5B instruct`。

### Windows（Ollama，建議）

本機有 NVIDIA GPU（如 RTX 4090）時，Ollama Windows 會透過內建 `llama-server` 使用 GPU。

```powershell
ollama pull qwen2.5:1.5b
# .env:
#   LLM_BASE_URL=http://127.0.0.1:11434/v1
#   LLM_MODEL=qwen2.5:1.5b
.\run.ps1
```

開啟 `http://127.0.0.1:8000/`，貼上 API Key 後 Refresh。Agent 會為 Ollama 合成 `/props`，避免 Llama Chat 顯示 Server unavailable。



---

## 5. 常見問題

| 現象 | 處理 |
|------|------|
| Skills / Tools / Dashboard 顯示連線失敗 | 用 `http://192.168.55.1:8000/`，不要用筆電 `localhost`；確認 `./run.sh` 在跑 |
| `401 Unauthorized` | 貼上上方 API Key 後 Refresh |
| `LLM: down` | 先執行 `./run.sh llm`，再重整頁面 |
| 舊版純儀表板 | 開啟 `http://192.168.55.1:8000/legacy` |

---

## 6. 相關檔案

- 英文／完整技術說明：[`README.md`](README.md)
- 截圖目錄：[`docs/screenshots/`](docs/screenshots/)
- 環境變數範例：[`.env.example`](.env.example)
