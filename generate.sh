#!/usr/bin/env bash
set +x
set -euo pipefail

# ============================================
# External LLM API Configuration (Live Run Only)
# ============================================
API_BASE_URL="${API_BASE_URL:-}"
API_KEY="${API_KEY:-}"
MODEL="${MODEL:-}"
# Live generation uses the registered medium reasoning effort.
# Offline verification (--verify) and re-evaluation (--evaluate) require NO API or network.

# ============================================
# Evaluation & Runtime Configuration
# ============================================
# Scientific compute device for --check-env and --evaluate (cpu or cuda; default auto-detects cpu on macOS).
DEVICE="${DEVICE:-}"

# Output parent directory for new evaluation or generation runs (relative to submission root).
OUTPUT_DIR="${OUTPUT_DIR:-}"

# Optional overrides for external generation inputs and the additional JSON copy.
DATASET_PATH="${DATASET_PATH:-}"
SEED_PATH="${SEED_PATH:-}"
TARGET_EXPORTS="${TARGET_EXPORTS:-}"
OUTPUT_JSON="${OUTPUT_JSON:-}"

caller_dir="$PWD"
if [[ -n "${C4_PYTHON:-}" && "$C4_PYTHON" != /* && "$C4_PYTHON" == */* ]]; then
  C4_PYTHON="$caller_dir/$C4_PYTHON"
fi
project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
cd -- "$project_dir"

load_api_env() {
  local env_file="$project_dir/.api.env"
  [[ -f "$env_file" ]] || return 0
  local line key val
  while IFS= read -r line || [[ -n "$line" ]]; do
    line="${line%$'\r'}"
    [[ -z "$line" || "$line" == \#* ]] && continue
    [[ "$line" == *=* ]] || continue
    key="${line%%=*}"
    val="${line#*=}"
    case "$key" in
      API_BASE_URL) [[ -z "$API_BASE_URL" ]] && API_BASE_URL="$val" ;;
      API_KEY)      [[ -z "$API_KEY" ]] && API_KEY="$val" ;;
      MODEL)        [[ -z "$MODEL" ]] && MODEL="$val" ;;
    esac
  done < "$env_file"
  return 0
}

api_configured() {
  [[ -n "${API_BASE_URL//[[:space:]]/}" && -n "${MODEL//[[:space:]]/}" && -n "${API_KEY//[[:space:]]/}" ]]
}

if [[ $# -eq 0 ]]; then
  load_api_env
  if api_configured; then
    set -- --run
  else
    echo '包根目录 input.json 已包含本次提交的 1,000 个晶体结构，可用 --verify 或 --evaluate input.json 核验。'
    echo '重新生成请先运行 bash generate.sh --API setup，或导出 API_BASE_URL、MODEL 和 API_KEY，然后运行 bash generate.sh 即可按默认目标生成 1,000 个结构。'
    set -- --help
  fi
fi
if [[ $# -ge 2 && ( "$1" == "--API" || "$1" == "--api" ) && "$2" == "setup" ]]; then
  shift 2
  set -- --setup-api "$@"
fi
case "$1" in
  --run-dir|--seeds|--reference|--target-exports|--output) set -- --run "$@" ;;
  --api-setup|--API-setup) shift; set -- --setup-api "$@" ;;
esac

case "$1" in
  --help|-h)
    cat <<'HELP'
Usage: bash generate.sh [--help | --setup | --setup-resources | --API setup | --run | --smoke-test | --resume RUN_DIR | --verify | --check-env | --evaluate [structures.json]]
  --setup        Install the environment and verified public resources, then check the installation.
  --setup-resources  Download missing or damaged scientific assets and verify all 21 files.
  --API setup    Configure local external LLM API settings (.api.env, mode 0600, gitignored).
                 Aliases: --setup-api, --api-setup. Options: --show, --test, --clear, --from-env.
  --help         Show available modes and input options.
  No arguments   With API credentials, start --run. Otherwise show the archived input and this help.
  --run          Generate valid structures (default 1,000), then evaluate and settle them.
                 Reads API_BASE_URL, MODEL and API_KEY from env or .api.env (env takes precedence).
                 Compatible services must support structured responses and medium reasoning effort.
  --run-dir DIR  New run directory (default runs/stage_a_<timestamp>).
  --seeds PATH   External CSV or JSON seeds (SEED_PATH). Default: packaged 400 seeds.
  --reference PATH  Novelty reference CSV or JSON (DATASET_PATH) for generation and evaluation.
  --target-exports N  Positive generation target (TARGET_EXPORTS). Offline smoke target is 2.
  --output PATH  Additional copy of the settled input.json (OUTPUT_JSON).
  --resume DIR   Continue an explicit run from its last committed outer batch.
  --smoke-test   Offline two-crystal test using a deterministic ballot and the real physics workers.
  --verify       Verify the registered delivery inputs, final CIFs, scientific counts,
                 experiment receipts and package text offline with the Python standard library.
  --check-env    Verify Python dependencies, CHGNet weights, and scientific resource SHA-256s.
  --evaluate     Re-evaluate structures (default: archived input.json) from scratch with untouched V5
                 CHGNet relaxation, convex-hull stability, novelty against DATASET_PATH, and
                 dual-cell XBERT topology screening. Pass the new run's input.json to evaluate a delivery.
Use C4_PYTHON=/absolute/path/to/python to select an existing Python environment, and
C4_RESOURCE_ROOT=/absolute/path/to/resources (or scripts/setup_resources.py) for large assets.
HELP
    exit 0 ;;
  --setup)
    [[ $# -eq 1 ]] || exit 2
    bash scripts/setup_env.sh
    .venv/bin/python -B scripts/setup_resources.py --download
    C4_PYTHON="$project_dir/.venv/bin/python" C4_RESOURCE_ROOT="$project_dir/runtime/resources" exec bash generate.sh --check-env ;;
  --setup-resources)
    [[ $# -eq 1 ]] || exit 2
    setup_python="${PYTHON_BIN:-python3}"
    if [[ -x .venv/bin/python ]]; then setup_python=.venv/bin/python; fi
    exec "$setup_python" -B scripts/setup_resources.py --download ;;
  --setup-api)
    shift
    setup_python="${C4_PYTHON:-}"
    if [[ -z "$setup_python" || ! -x "$setup_python" ]]; then
      if [[ -x "$project_dir/.venv/bin/python" ]]; then
        setup_python="$project_dir/.venv/bin/python"
      else
        setup_python="${PYTHON_BIN:-python3}"
      fi
    fi
    unset C4_PYTHON
    export API_BASE_URL API_KEY MODEL
    exec "$setup_python" -B scripts/setup_api.py "$@" ;;
  --API|--api)
    echo 'Use: bash generate.sh --API setup [--show | --test | --clear | --from-env]' >&2
    exit 2 ;;
  --verify)
    [[ $# -eq 1 ]] || { echo 'Use --verify alone.' >&2; exit 2; }
    verify_python="${C4_PYTHON:-}"
    if [[ -z "$verify_python" || ! -x "$verify_python" ]]; then
      if [[ -x "$project_dir/.venv/bin/python" ]]; then
        verify_python="$project_dir/.venv/bin/python"
      else
        verify_python="python3"
      fi
    fi
    unset C4_PYTHON
    exec "$verify_python" -I -B scripts/portable.py --verify ;;
  --check-env|--evaluate|--run|--smoke-test|--resume) ;;
  *)
    echo 'Unknown mode. Use bash generate.sh --help.' >&2
    exit 2 ;;
esac

case "$1" in
  --run|--resume) load_api_env ;;
esac
if [[ "$1" == "--run" ]] && ! api_configured; then
  echo 'Set API_BASE_URL, MODEL and API_KEY or use bash generate.sh --API setup.' >&2
  exit 2
fi

runner="${C4_PYTHON:-}"
if [[ -z "$runner" ]]; then
  if [[ -x "$project_dir/.venv/bin/python" ]]; then
    runner="$project_dir/.venv/bin/python"
  fi
fi
if [[ -z "$runner" || ! -x "$runner" ]]; then
  echo 'Python environment unavailable. Set C4_PYTHON=/abs/path/to/python or run bash generate.sh --setup.' >&2
  exit 2
fi

unset C4_PYTHON
export API_BASE_URL API_KEY MODEL
export DATASET_PATH SEED_PATH TARGET_EXPORTS OUTPUT_JSON DEVICE OUTPUT_DIR
export MPLBACKEND=Agg
case "$1" in
  --run|--smoke-test|--resume|--evaluate) cd -- "$caller_dir" ;;
esac
exec "$runner" -B "$project_dir/scripts/portable.py" "$@"
