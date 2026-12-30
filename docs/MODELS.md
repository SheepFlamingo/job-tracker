# Hardware-to-Model Reference Guide (`docs/MODELS.md`)

Running a **local LLM** keeps your daily job scoring completely free (**\$0/month in API tokens**) and private—your resume never leaves your computer. You do **not** need a high-end GPU; choose the row below that matches your machine.

---

## 1. Quick Hardware-to-Model Matrix

| Your Hardware | Recommended Model (`LOCAL_LLM_MODEL`) | Quant / Format | Disk Size | RAM / VRAM Needed | Est. Speed / Job | Recommended Setup |
|---|---|---|---|---|---|---|
| **Basic Laptop (No GPU, 8 GB RAM)** | `qwen3:1.7b` | `Q4_K_M` (4-bit) | ~1.4 GB | ~2.5 GB RAM | ~8–15s | `--profile local-cpu` + `LOCAL_LLM_CTX=8192` |
| **Standard Laptop / PC (No GPU, 16 GB+ RAM)** | `qwen2.5:3b` *(or `qwen3:4b`)* | `Q4_K_M` (4-bit) | ~1.9 GB | ~3.5 GB RAM | ~6–12s | `--profile local-cpu` + `LOCAL_LLM_CTX=12288` |
| **Budget AMD GPU — 4 GB VRAM** *(e.g. AMD Radeon RX 570 4 GB)* | `qwen3:1.7b` *(or `qwen2.5:3b`)* | `Q4_K_M` (4-bit) | ~1.4–1.9 GB | ~2.5–3.2 GB VRAM | ~4–8s | Native Ollama w/ Vulkan (`OLLAMA_VULKAN=1`) or LM Studio (Vulkan), `LOCAL_LLM_CTX=8192` *(or `--profile local-cpu`)* |
| **Budget AMD GPU — 8 GB VRAM** *(e.g. AMD Radeon RX 570 8 GB, RX 580 8 GB)* | `qwen3:4b` | `Q4_K_M` (4-bit) | ~2.6 GB | ~3.8 GB VRAM | ~3–6s | Native Ollama w/ Vulkan (`OLLAMA_VULKAN=1`) or LM Studio (Vulkan), `LOCAL_LLM_CTX=12288` *(or `--profile local-cpu`)* |
| **Entry NVIDIA GPU (4–6 GB VRAM)** *(RTX 3050, 2060, 1660)* | `qwen3:4b` | `Q4_K_M` (4-bit) | ~2.6 GB | ~3.8 GB VRAM | ~3–5s | `--profile local-gpu` + `LOCAL_LLM_CTX=16384` |
| **Mid/High NVIDIA GPU (8–12 GB VRAM)** *(RTX 3060 12GB, 3080, 4060, 4070)* | **`qwen3:8b`** *(Sweet Spot)* | `Q4_K_M` (4-bit) | ~5.0 GB | ~6.1 GB VRAM | ~2–4s | `--profile local-gpu` + `LOCAL_LLM_CTX=16384` |
| **Enthusiast NVIDIA GPU (16–24 GB+ VRAM)** *(RTX 3090, 4080, 4090)* | `qwen3:14b` | `Q4_K_M` (4-bit) | ~9.3 GB | ~11.0 GB VRAM | ~2–4s | `--profile local-gpu` + `LOCAL_LLM_CTX=16384` |
| **Apple Silicon Mac (M1–M4, 8 GB Unified)** | `qwen3:4b` | `Q4_K_M` (4-bit) | ~2.6 GB | ~4.0 GB Unified | ~3–5s | Native Mac Ollama (`host.docker.internal:11434`) |
| **Apple Silicon Mac (M1–M4, 16 GB+ Unified)** | **`qwen3:8b`** *(or `qwen3:14b` on 24 GB+)* | `Q4_K_M` (4-bit) | ~5.0 GB | ~6.5 GB Unified | ~2–4s | Native Mac Ollama (`host.docker.internal:11434`) |
| **Any Machine — Cloud API (No Local Model)** | `gemini-helium` or `gpt-4o-mini` | Cloud API | 0 GB | 0 GB | ~1–2s | Default Compose (no local LLM profile) |

> **Why `qwen3:4b` / `qwen3:8b`?** They follow strict JSON schemas reliably, handle long job descriptions cleanly, and run fast when `LOCAL_LLM_THINK=false` is enabled. Smaller models (`1.7b` / `3b`) still handle resume-to-job matching well—just review your first dry run and tune your `Confidence Threshold` slider in **Settings & Resume** if scores feel slightly stricter or looser than expected.

---

## 2. How to Check Your Hardware in 10 Seconds

- **Windows:** Press `Ctrl + Shift + Esc` → **Performance** tab → check **Memory** (System RAM) and **GPU** (**Dedicated GPU Memory** = VRAM). Or run `nvidia-smi` in PowerShell.
- **macOS:** Click the **Apple menu () → About This Mac** → check **Chip** (M1/M2/M3/M4) and **Memory** (Unified RAM).
- **Linux:** Run `nvidia-smi` (for NVIDIA VRAM) and `free -h` (for System RAM).

---

## 3. Step-by-Step Model Setup by Platform

### A. Windows & Linux (Docker Compose — Automatic Pull)

1. Set your chosen model in `.env` (or let `./start.ps1` / `./start.sh` set it for you):
   ```env
   LLM_PROVIDER=ollama
   LOCAL_LLM_MODEL=qwen3:8b
   LOCAL_LLM_CTX=16384
   LOCAL_LLM_THINK=false
   MODEL_STORAGE_PATH=./models
   ```
   *(Want weights stored on a secondary drive like `D:`? Set `MODEL_STORAGE_PATH=D:/job-tracker-models` and ensure that drive is enabled in **Docker Desktop → Settings → Resources → File Sharing**.)*

2. Start with the profile matching your hardware—the bundled `ollama-pull-gpu` / `ollama-pull-cpu` helper downloads `LOCAL_LLM_MODEL` automatically on first launch:
   - **With NVIDIA GPU:**
     ```bash
     docker compose --profile local-gpu up -d --build
     ```
   - **CPU-only (No GPU, or AMD GPU without native Vulkan setup):**
     ```bash
     docker compose --profile local-cpu up -d --build
     ```

### B. Budget AMD Radeon GPUs on Windows / Linux (e.g., AMD Radeon RX 570 4 GB / 8 GB)

Docker Desktop's `--profile local-gpu` uses the NVIDIA Container Toolkit (**NVIDIA-only**), and AMD ROCm does not officially support older Polaris cards such as the **AMD Radeon RX 570 (`gfx803`)**. You have two clean ways to run **$0 local scoring** on an RX 570:

- **Option 1 — GPU-Accelerated via Native Vulkan (Recommended for Speed):**
  1. **Native Ollama (Vulkan):** Install Ollama directly on Windows/Linux from [ollama.com](https://ollama.com/download), set the environment variable `OLLAMA_VULKAN=1` before starting Ollama, and pull the model matching your RX 570's VRAM:
     ```bash
     # RX 570 4 GB VRAM (fits fully in 4 GB with room for Windows desktop):
     ollama pull qwen3:1.7b     # or: ollama pull qwen2.5:3b

     # RX 570 8 GB VRAM:
     ollama pull qwen3:4b
     ```
     Then set these lines in `.env` and start only the app container (`docker compose up -d --build`):
     ```env
     LLM_PROVIDER=ollama
     LOCAL_LLM_URL=http://host.docker.internal:11434
     LOCAL_LLM_MODEL=qwen3:1.7b   # or qwen3:4b on the 8 GB RX 570
     LOCAL_LLM_CTX=8192           # 12288 on the 8 GB RX 570
     ```
  2. **Alternative — LM Studio (Vulkan):** If you prefer a GUI, install [LM Studio](https://lmstudio.ai/) (enable Vulkan GPU offload in settings), download a `Q4_K_M` GGUF of `Qwen3-1.7B` (4 GB card) or `Qwen3-4B` (8 GB card), start LM Studio's Local Server on port `1234`, and set in `.env`:
     ```env
     LLM_PROVIDER=openai
     LOCAL_LLM_URL=http://host.docker.internal:1234/v1
     LOCAL_LLM_MODEL=<your-loaded-model-id>
     LOCAL_LLM_API_KEY=local
     ```
- **Option 2 — Zero Extra Software (CPU-Only Docker Profile):**
  If you want pure one-command Docker with nothing installed outside Docker Desktop, run `--profile local-cpu` with `LOCAL_LLM_MODEL=qwen2.5:3b` (16 GB+ system RAM) or `qwen3:1.7b` (8 GB system RAM) and `LOCAL_LLM_CTX=8192`.

### C. macOS Apple Silicon (Recommended: Native Ollama for Metal GPU Speed)

Docker Desktop on macOS runs a Linux VM and cannot pass Apple Metal GPU acceleration into containers. For **5–10× faster scoring** on M1/M2/M3/M4 Macs, keep Ollama running natively on macOS and point the `job-tracker` container to `http://host.docker.internal:11434`.

#### Automatic Setup (Recommended)
Run `./start.sh` and pick Option **`1`** (the default on macOS). The script automatically:
1. Launches **Docker Desktop** if it isn't running yet.
2. Starts native macOS **Ollama** (opening `Ollama.app`, starting `brew services start ollama`, or launching `ollama serve`).
3. Pulls `LOCAL_LLM_MODEL` (default `qwen3:4b`) if it isn't already installed.
4. Builds/starts the `job-tracker` container and verifies `http://host.docker.internal:11434/api/tags` is reachable from inside Docker.

#### Manual Setup
1. Install Ollama natively on macOS from [ollama.com](https://ollama.com/download) (or `brew install ollama`), **start the daemon**, and pull your tier's model:
   ```bash
   # Start Ollama (choose whichever matches how you installed it):
   open -a Ollama                  # if installed via Ollama.app
   # or:
   brew services start ollama      # if installed via Homebrew
   # or (foreground):
   ollama serve

   # Pull the model for your Mac:
   ollama pull qwen3:4b            # 8 GB unified RAM (or fast default)
   # or:
   ollama pull qwen3:8b            # 16 GB+ unified RAM
   ```
2. Set these lines in `.env`:
   ```env
   LLM_PROVIDER=ollama
   LOCAL_LLM_URL=http://host.docker.internal:11434
   LOCAL_LLM_MODEL=qwen3:4b
   ```
3. Launch only the app container (no Docker Ollama profile needed):
   ```bash
   docker compose up -d --build
   ```
4. **Verify Docker → Host Ollama Connectivity:**
   ```bash
   docker compose exec -T app python -c "import urllib.request; print(urllib.request.urlopen('http://host.docker.internal:11434/api/tags', timeout=5).read().decode())"
   ```
   > **Troubleshooting:** If the container cannot reach `http://host.docker.internal:11434`, ensure Ollama is running and not blocked by a local firewall. When bound strictly to `127.0.0.1`, restart Ollama with `OLLAMA_HOST=0.0.0.0` so the Docker Desktop bridge can connect.

### D. Cloud API Option (Zero Local Downloads)

Free-tier cloud keys have strict requests-per-minute limits that can throttle large daily batches, so local Ollama is recommended for \$0 daily automation. If you prefer a paid pay-as-you-go cloud key (typically a few cents per hundred jobs):

- **OpenAI:**
  ```env
  LLM_PROVIDER=openai
  OPENAI_API_KEY=sk-...
  # LOCAL_LLM_URL=https://api.openai.com/v1   # optional (auto-defaulted when blank)
  # LOCAL_LLM_MODEL=gpt-4o-mini               # optional (auto-defaulted when blank)
  ```
- **Google Gemini (includes automatic fallback chain on 503/429 spikes):**
  ```env
  LLM_PROVIDER=gemini
  GEMINI_API_KEY=AIza...
  GEMINI_MODEL=gemini-helium
  ```

---

## 4. Pulling Models Directly from Hugging Face (Optional)

Ollama can pull any GGUF directly from Hugging Face using the `hf.co/<org>/<repo>:<quant>` syntax:

```bash
# Example: pull Qwen3-8B Q4_K_M directly from Hugging Face into the Docker Ollama container
# (use `job-tracker-ollama-cpu` instead if you started with --profile local-cpu)
docker exec job-tracker-ollama-gpu ollama pull hf.co/Qwen/Qwen3-8B-GGUF:Q4_K_M
```

Then set `LOCAL_LLM_MODEL=hf.co/Qwen/Qwen3-8B-GGUF:Q4_K_M` in `.env`. *(Public Hugging Face models do not require a token; for gated repos, set `HF_TOKEN` in `.env`.)*

---

## 5. Switching Models & Quick Tuning Tips

- **To switch models anytime:** Update `LOCAL_LLM_MODEL` in `.env` and re-run `docker compose --profile local-gpu up -d` (or `local-cpu`). The `ollama-pull-gpu` / `ollama-pull-cpu` container pulls the new model automatically.
- **VRAM auto-unload:** Dockerized Ollama is configured with `OLLAMA_KEEP_ALIVE=5m`, `OLLAMA_FLASH_ATTENTION=1`, and `OLLAMA_KV_CACHE_TYPE=q8_0`, so GPU memory is automatically freed 5 minutes after each scrape finishes (won't interfere with gaming or creative apps).
- **First job feels slow?** The very first job in a run loads the model from disk into VRAM/RAM (especially if `MODEL_STORAGE_PATH` is on an external or secondary Windows drive). Jobs 2+ run at full speed (2–5 seconds each on GPU).
- **Running tight on memory?** Drop one row down in the matrix above or lower `LOCAL_LLM_CTX=8192` in `.env`.
- **Keep `LOCAL_LLM_THINK=false`:** Disables verbose chain-of-thought preamble on Qwen3 models so structured JSON scoring runs 4–6× faster.
