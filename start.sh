#!/usr/bin/env bash
# One-command setup & launcher for macOS and Linux
# Usage: ./start.sh
set -euo pipefail

cd "$(dirname "$0")"

if ! command -v docker >/dev/null 2>&1; then
  echo "ERROR: Docker CLI not found. Please install and start Docker Desktop (https://www.docker.com/products/docker-desktop/), then re-run ./start.sh." >&2
  exit 1
fi

ensure_docker_running() {
  if docker info >/dev/null 2>&1; then
    return 0
  fi

  if [ "$(uname -s)" = "Darwin" ] && [ -d "/Applications/Docker.app" ]; then
    echo "Docker Desktop is not running. Launching Docker Desktop..."
    open -a Docker >/dev/null 2>&1 || true
    local waited=0
    while [ "$waited" -lt 45 ]; do
      if docker info >/dev/null 2>&1; then
        echo "Docker Desktop is ready."
        return 0
      fi
      sleep 3
      waited=$((waited + 3))
    done
  fi

  echo "ERROR: Docker daemon is not running. Please start Docker Desktop / Docker Engine and re-run ./start.sh." >&2
  exit 1
}

get_env() {
  local key="$1"
  [ -f .env ] || return 0
  KEY="$key" awk '
    BEGIN { key = ENVIRON["KEY"] }
    {
      if (index($0, key "=") == 1) {
        val = substr($0, length(key) + 2)
        gsub(/^[[:space:]]+|[[:space:]]+$/, "", val)
        if ((substr(val, 1, 1) == "\"" && substr(val, length(val), 1) == "\"") ||
            (substr(val, 1, 1) == "\x27" && substr(val, length(val), 1) == "\x27")) {
          val = substr(val, 2, length(val) - 2)
        }
        print val
        exit
      }
    }
  ' .env
}

set_env() {
  local key="$1"
  local val="$2"
  local tmp_file
  (
    umask 077
    tmp_file="$(mktemp "${PWD}/.env.tmp.XXXXXX")"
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
    chmod 600 .env 2>/dev/null || true
  )
}

ensure_host_ollama() {
  local target_model="$1"
  [ -n "$target_model" ] || target_model="qwen3:4b"

  if ! command -v ollama >/dev/null 2>&1; then
    if [ "$(uname -s)" = "Darwin" ] && command -v brew >/dev/null 2>&1 && [ -t 0 ]; then
      printf "Ollama is not installed. Install Ollama via Homebrew now? [Y/n]: "
      read -r INSTALL_OLLAMA
      case "${INSTALL_OLLAMA:-Y}" in
        [Yy]*|"")
          echo "Installing Ollama via Homebrew..."
          brew install ollama
          ;;
        *)
          echo "Install Ollama with 'brew install ollama' or from https://ollama.com/download, then re-run ./start.sh." >&2
          exit 1
          ;;
      esac
    else
      echo "ERROR: Ollama CLI not found. Install it via 'brew install ollama' (macOS) or https://ollama.com/download, then re-run ./start.sh." >&2
      exit 1
    fi
  fi

  if ! curl -fsS --max-time 2 http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
    echo "Host Ollama is not running. Starting Ollama..."
    local ollama_log_dir="${HOME:-.}/.cache/jobtrack"
    mkdir -p "$ollama_log_dir" && chmod 700 "$ollama_log_dir" 2>/dev/null || true
    local ollama_log="${ollama_log_dir}/ollama.log"
    if [ "$(uname -s)" = "Darwin" ]; then
      if [ -d "/Applications/Ollama.app" ]; then
        open -a Ollama >/dev/null 2>&1 || true
      elif command -v brew >/dev/null 2>&1 && brew list ollama >/dev/null 2>&1; then
        brew services start ollama >/dev/null 2>&1 || nohup ollama serve >"$ollama_log" 2>&1 &
      else
        nohup ollama serve >"$ollama_log" 2>&1 &
      fi
    else
      nohup ollama serve >"$ollama_log" 2>&1 &
    fi

    local waited=0
    while [ "$waited" -lt 15 ]; do
      if curl -fsS --max-time 2 http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
        break
      fi
      sleep 1
      waited=$((waited + 1))
    done

    if ! curl -fsS --max-time 2 http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
      echo "ERROR: Host Ollama did not respond on http://127.0.0.1:11434." >&2
      echo "Start it manually ('brew services start ollama' or 'ollama serve') and re-run ./start.sh." >&2
      exit 1
    fi
  fi

  local match_tag="$target_model"
  case "$match_tag" in
    *:*) ;;
    *) match_tag="${target_model}:latest" ;;
  esac

  if ollama list 2>/dev/null | awk 'NR>1 {print $1}' | grep -Fxq -e "$target_model" -e "$match_tag"; then
    echo "Host Ollama is running with model '${target_model}' ready."
  else
    echo "Pulling Ollama model '${target_model}'..."
    ollama pull "$target_model"
  fi
}

PROFILE=""

if [ ! -f .env ]; then
  cp .env.example .env
  chmod 600 .env 2>/dev/null || true
  echo ""
  echo "=== JobTrack First-Time Setup ==="
  echo "Choose how you want to run the AI job scorer (see docs/MODELS.md for hardware details):"
  echo "  1) macOS Apple Silicon (native Mac Ollama w/ Metal GPU — auto-starts & pulls qwen3:4b, \$0)"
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
      echo "Configured native macOS Ollama (qwen3:4b). On 16 GB+ Macs you can upgrade LOCAL_LLM_MODEL=qwen3:8b in .env."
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
  PROFILE="$(get_env COMPOSE_PROFILE_HINT)"
fi

ensure_docker_running

LLM_PROVIDER_VAL="$(get_env LLM_PROVIDER)"
[ -n "$LLM_PROVIDER_VAL" ] || LLM_PROVIDER_VAL="ollama"
LOCAL_LLM_URL_VAL="$(get_env LOCAL_LLM_URL)"
LOCAL_LLM_MODEL_VAL="$(get_env LOCAL_LLM_MODEL)"
[ -n "$LOCAL_LLM_MODEL_VAL" ] || LOCAL_LLM_MODEL_VAL="qwen3:4b"

USING_HOST_OLLAMA=0
if [ -z "$PROFILE" ] && [ "$LLM_PROVIDER_VAL" = "ollama" ]; then
  case "$LOCAL_LLM_URL_VAL" in
    ""|"http://host.docker.internal:11434"|"http://localhost:11434"|"http://127.0.0.1:11434")
      USING_HOST_OLLAMA=1
      ensure_host_ollama "$LOCAL_LLM_MODEL_VAL"
      ;;
  esac
fi

echo ""
if [ -n "$PROFILE" ]; then
  echo "Starting JobTrack with Docker Compose profile '${PROFILE}'..."
  docker compose --profile "$PROFILE" up -d --build
else
  echo "Starting JobTrack..."
  docker compose up -d --build
fi

if [ "$USING_HOST_OLLAMA" -eq 1 ]; then
  echo "Checking container -> host Ollama connectivity..."
  CONTAINER_OK=0
  for _ in 1 2 3 4 5; do
    if docker compose exec -T app python -c "import urllib.request; urllib.request.urlopen('http://host.docker.internal:11434/api/tags', timeout=5).read()" >/dev/null 2>&1; then
      CONTAINER_OK=1
      break
    fi
    sleep 1
  done
  if [ "$CONTAINER_OK" -eq 1 ]; then
    echo "Verified: Docker container can reach host Ollama (model: ${LOCAL_LLM_MODEL_VAL})."
  else
    echo "WARNING: Docker container could not reach host Ollama at http://host.docker.internal:11434."
    echo "  If Ollama is bound only to 127.0.0.1 or blocked by a firewall, restart Ollama with OLLAMA_HOST=0.0.0.0 behind a host firewall blocking external LAN access to port 11434 (see docs/MODELS.md)."
  fi
fi

echo ""
echo "JobTrack is starting at http://localhost:8000"
echo "1) Open http://localhost:8000 -> Settings & Resume"
echo "2) Upload your resume (.pdf/.md) and add your Target Roles"
echo "3) Click 'Run Scrape' in the top bar!"
