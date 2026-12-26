#!/usr/bin/env bash
# One-command setup & launcher for macOS and Linux
# Usage: ./start.sh
set -euo pipefail

cd "$(dirname "$0")"

if ! command -v docker >/dev/null 2>&1; then
  echo "ERROR: Docker CLI not found. Please install and start Docker Desktop (https://www.docker.com/products/docker-desktop/), then re-run ./start.sh." >&2
  exit 1
fi

set_env() {
  local key="$1"
  local val="$2"
  local tmp_file=".env.tmp.$$"
  KEY="$key" VAL="$val" awk '
    BEGIN { key = ENVIRON["KEY"]; val = ENVIRON["VAL"]; found = 0 }
    {
      line = $0
      sub(/^[[:space:]]*#?[[:space:]]*/, "", line)
      if (index(line, key "=") == 1) {
        if (!found) {
          print key "=" val
          found = 1
        }
      } else {
        print $0
      }
    }
    END {
      if (!found) print key "=" val
    }
  ' .env > "$tmp_file" && mv "$tmp_file" .env
}

PROFILE=""

if [ ! -f .env ]; then
  cp .env.example .env
  echo ""
  echo "=== JobTrack First-Time Setup ==="
  echo "Choose how you want to run the AI job scorer (see docs/MODELS.md for hardware details):"
  echo "  1) macOS Apple Silicon (uses native Mac Ollama w/ Metal GPU — fastest on Mac, \$0)"
  echo "  2) Linux NVIDIA GPU (8 GB+ VRAM -> qwen3:8b, \$0)"
  echo "  3) Linux NVIDIA GPU (4-6 GB VRAM -> qwen3:4b, \$0)"
  echo "  4) Budget AMD GPU (e.g. RX 570 4/8 GB via native Vulkan Ollama — see docs/MODELS.md, \$0)"
  echo "  5) CPU-only laptop/PC (No GPU -> qwen2.5:3b, \$0)"
  echo "  6) Cloud API - OpenAI (gpt-4o-mini, requires OPENAI_API_KEY)"
  echo "  7) Cloud API - Google Gemini (gemini-helium, requires GEMINI_API_KEY)"
  printf "Enter choice [1-7] (default: 1 on macOS, 5 on Linux): "
  read -r CHOICE
  if [ -z "$CHOICE" ]; then
    if [ "$(uname -s)" = "Darwin" ]; then CHOICE="1"; else CHOICE="5"; fi
  fi

  case "$CHOICE" in
    1)
      set_env LLM_PROVIDER ollama
      set_env LOCAL_LLM_URL http://host.docker.internal:11434
      set_env LOCAL_LLM_MODEL qwen3:4b
      set_env LOCAL_LLM_CTX 16384
      echo "Tip: Make sure native macOS Ollama is running and run: ollama pull qwen3:4b (or qwen3:8b on 16GB+ Macs)."
      ;;
    2)
      set_env LLM_PROVIDER ollama
      set_env LOCAL_LLM_MODEL qwen3:8b
      set_env LOCAL_LLM_CTX 16384
      PROFILE="local-gpu"
      ;;
    3)
      set_env LLM_PROVIDER ollama
      set_env LOCAL_LLM_MODEL qwen3:4b
      set_env LOCAL_LLM_CTX 16384
      PROFILE="local-gpu"
      ;;
    4)
      set_env LLM_PROVIDER ollama
      set_env LOCAL_LLM_URL http://host.docker.internal:11434
      set_env LOCAL_LLM_MODEL qwen3:1.7b
      set_env LOCAL_LLM_CTX 8192
      echo "Tip: Start native Ollama with OLLAMA_VULKAN=1 and run: ollama pull qwen3:1.7b (4 GB RX 570) or qwen3:4b (8 GB RX 570 — update LOCAL_LLM_MODEL in .env). See docs/MODELS.md."
      ;;
    5)
      set_env LLM_PROVIDER ollama
      set_env LOCAL_LLM_MODEL qwen2.5:3b
      set_env LOCAL_LLM_CTX 12288
      PROFILE="local-cpu"
      ;;
    6)
      printf "Paste your OPENAI_API_KEY: "
      read -r API_KEY
      set_env LLM_PROVIDER openai
      set_env OPENAI_API_KEY "$API_KEY"
      set_env LOCAL_LLM_URL https://api.openai.com/v1
      set_env LOCAL_LLM_MODEL gpt-4o-mini
      ;;
    7)
      printf "Paste your GEMINI_API_KEY: "
      read -r API_KEY
      set_env LLM_PROVIDER gemini
      set_env GEMINI_API_KEY "$API_KEY"
      ;;
    *)
      set_env LLM_PROVIDER ollama
      set_env LOCAL_LLM_MODEL qwen2.5:3b
      set_env LOCAL_LLM_CTX 12288
      PROFILE="local-cpu"
      ;;
  esac
  set_env COMPOSE_PROFILE_HINT "$PROFILE"
else
  PROFILE="$(grep -E '^[[:space:]]*COMPOSE_PROFILE_HINT=' .env | head -n 1 | cut -d'=' -f2- | tr -d '[:space:]' || true)"
fi

echo ""
if [ -n "$PROFILE" ]; then
  echo "Starting JobTrack with Docker Compose profile '${PROFILE}'..."
  docker compose --profile "$PROFILE" up -d --build
else
  echo "Starting JobTrack..."
  docker compose up -d --build
fi

echo ""
echo "JobTrack is starting at http://localhost:8000"
echo "1) Open http://localhost:8000 -> Settings & Resume"
echo "2) Upload your resume (.pdf/.md) and add your Target Roles"
echo "3) Click 'Run Scrape' in the top bar!"
