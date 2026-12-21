#!/usr/bin/env bash
# check.sh — every automated check for this project, one command.
#   ./check.sh           full: tests, lint, types, dependency audit, SAST, secrets, browser tests
#   ./check.sh --quick   tests only (used by the git pre-commit hook and the edit hooks)
# Prints a table: PASS / FAIL / WARN / NOT RUN (with why). Exit 1 if anything FAILs.
# Detects the stack (Python venv+tests, Node package.json, .NET *.csproj); skips what's absent.
# Template: ~/sweng/templates/check.sh. Don't pipe into grep -q / awk exit (pipefail trap).
set -uo pipefail
cd "$(dirname "$0")"
QUICK=0; [[ "${1:-}" == "--quick" ]] && QUICK=1
LOG="$(mktemp -d)"; trap 'rm -rf "$LOG"' EXIT
declare -a ROWS=(); FAILED=0
c_ok=$'\e[32m'; c_bad=$'\e[31m'; c_warn=$'\e[33m'; c_dim=$'\e[90m'; c_off=$'\e[0m'

# step NAME BLOCKING(1|0) CMD...   runs CMD, records PASS/FAIL (or WARN if non-blocking)
step() {
  local name="$1" blocking="$2"; shift 2
  local f="$LOG/$(echo "$name" | tr -c 'a-zA-Z0-9' _).log"
  printf '%s… ' "$name"
  if "$@" >"$f" 2>&1; then ROWS+=("PASS|$name|"); echo "${c_ok}pass${c_off}"
  elif [[ "$blocking" == 1 ]]; then ROWS+=("FAIL|$name|see output above"); FAILED=1
    echo "${c_bad}FAIL${c_off}"; tail -n 30 "$f" | sed 's/^/    /'
  else ROWS+=("WARN|$name|advisory, see output above"); echo "${c_warn}warn${c_off}"
    tail -n 8 "$f" | sed 's/^/    /'; fi
}
skip() { ROWS+=("NOT RUN|$1|$2"); echo "$1… ${c_dim}not run: $2${c_off}"; }
have() { command -v "$1" >/dev/null 2>&1; }

PY=0; [[ -x .venv/bin/python ]] && PY=1
NODE=0; [[ -f package.json ]] && NODE=1
NET=0; shopt -s globstar nullglob; csproj=(**/*.csproj); [[ ${#csproj[@]} -gt 0 ]] && NET=1

# ---------- tests (always) ----------
if [[ $PY == 1 && -d tests ]]; then step "python tests" 1 .venv/bin/python -m pytest -q tests
elif [[ $PY == 1 ]]; then skip "python tests" "no tests/ folder"; fi
if [[ $NODE == 1 ]] && node -e 'process.exit(require("./package.json").scripts?.test?0:1)'; then
  step "node tests" 1 env CI=1 npm test --silent
fi
[[ $NET == 1 ]] && step "dotnet tests" 1 dotnet test --nologo -v q
[[ $PY == 0 && $NODE == 0 && $NET == 0 ]] && skip "tests" "no recognised stack"

if [[ $QUICK == 0 ]]; then
  # ---------- lint / types ----------
  RUFF=$(command -v ruff || echo ~/.local/share/nvim/mason/bin/ruff)
  PYRIGHT=$(command -v pyright || echo ~/.local/share/nvim/mason/bin/pyright)
  if [[ $PY == 1 ]]; then
    [[ -x $RUFF ]] && step "ruff lint" 1 "$RUFF" check . --exclude .venv,node_modules || skip "ruff lint" "ruff not installed"
    [[ -x $PYRIGHT ]] && step "pyright types" 0 "$PYRIGHT" --pythonpath .venv/bin/python . || skip "pyright types" "pyright not installed"
  fi
  if [[ $NODE == 1 && -d node_modules ]]; then
    [[ -f tsconfig.json ]] && step "tsc types" 1 npx --no-install tsc --noEmit
    node -e 'const p=require("./package.json");process.exit((p.devDependencies||{}).eslint||(p.dependencies||{}).eslint?0:1)' \
      && step "eslint" 1 npx --no-install eslint .
  elif [[ $NODE == 1 ]]; then skip "tsc/eslint" "node_modules missing (npm ci)"; fi
  [[ $NET == 1 ]] && step "dotnet format" 1 dotnet format --verify-no-changes

  # ---------- dependencies ----------
  if [[ $PY == 1 && -f requirements.txt ]]; then
    have uvx && step "pip-audit (CVEs)" 1 uvx --quiet pip-audit -r requirements.txt || skip "pip-audit" "uvx missing"
  fi
  [[ $NODE == 1 && -f package-lock.json ]] && step "npm audit (CVEs)" 1 npm audit --omit=dev --audit-level=moderate
  [[ $NET == 1 ]] && step "dotnet vulnerable pkgs" 1 bash -c '! dotnet list package --vulnerable --include-transitive 2>&1 | grep -E "^\s+>"'

  # ---------- security scanners ----------
  if [[ $PY == 1 ]]; then
    have uvx && step "bandit (SAST)" 1 uvx --quiet bandit -q -r . -x ./.venv,./tests,./node_modules -ll -ii || skip "bandit" "uvx missing"
  fi
  have gitleaks && step "gitleaks (secrets, history)" 1 gitleaks git -q --no-banner . || skip "gitleaks" "not installed: sudo pacman -S gitleaks"
  if have semgrep; then step "semgrep (SAST)" 1 semgrep scan --config auto --error --quiet --exclude .venv --exclude node_modules
  elif have opengrep; then step "opengrep (SAST)" 1 opengrep scan --config auto --error --quiet
  else skip "semgrep" "not installed: pipx install semgrep"; fi

  # ---------- browser: flows, screenshots, accessibility, visual baselines ----------
  if [[ -f e2e/playwright.config.ts || -f e2e/playwright.config.js ]]; then
    if [[ -d e2e/node_modules ]]; then step "playwright e2e + a11y + visual" 1 bash -c 'cd e2e && npx --no-install playwright test'
    else skip "playwright e2e" "run: cd e2e && npm ci && npx playwright install chromium webkit"; fi
  else skip "browser tests" "no e2e/ (UI not checked automatically)"; fi
fi

# ---------- summary ----------
echo; echo "== check.sh $([[ $QUICK == 1 ]] && echo --quick || echo full) — $(git rev-parse --short HEAD 2>/dev/null) $([[ -n "$(git status --porcelain 2>/dev/null)" ]] && echo '(+uncommitted)')"
for r in "${ROWS[@]}"; do
  IFS='|' read -r st name why <<<"$r"
  case $st in PASS) col=$c_ok;; FAIL) col=$c_bad;; WARN) col=$c_warn;; *) col=$c_dim;; esac
  printf '  %s%-8s%s %-34s %s\n' "$col" "$st" "$c_off" "$name" "$why"
done
[[ $QUICK == 1 ]] && echo "  (quick mode: tests only — run ./check.sh for everything)"
exit $FAILED
