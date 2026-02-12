#!/usr/bin/env bash
# ╔══════════════════════════════════════════════════════════════════╗
# ║  validate.sh — Run before & after every AI / vibe coding edit  ║
# ║  Usage:  ./validate.sh          (full: lint + test)            ║
# ║          ./validate.sh --quick  (fast: test only)              ║
# ╚══════════════════════════════════════════════════════════════════╝
set -euo pipefail

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color
BOLD='\033[1m'

# cd to script's directory (backend root)
cd "$(dirname "$0")"

QUICK=false
if [[ "${1:-}" == "--quick" ]]; then
  QUICK=true
fi

pass() { echo -e "  ${GREEN}✓ $1${NC}"; }
fail() { echo -e "  ${RED}✗ $1${NC}"; }
step() { echo -e "\n${BLUE}${BOLD}▶ $1${NC}"; }

ERRORS=0

# ─── Step 1: Lint (Ruff) ────────────────────────────────────────
step "Running Ruff (Linting)..."
# Using --exit-zero to treat as warnings only for now (legacy code)
if python3.11 -m ruff check . --exit-zero; then
  pass "Lint checks passed (warnings ignored for legacy code)"
else
  fail "Lint FAILED"
  ERRORS=$((ERRORS + 1))
fi

# ─── Step 2: Tests ──────────────────────────────────────────────
step "Running tests..."
# Using python -m pytest to ensure sys.path is correct
if python3.11 -m pytest; then
  pass "All tests passed"
else
  fail "Tests FAILED"
  ERRORS=$((ERRORS + 1))
fi

# ─── Summary ────────────────────────────────────────────────────
echo ""
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
if [[ $ERRORS -eq 0 ]]; then
  echo -e "${GREEN}${BOLD}  ✅ ALL CHECKS PASSED — safe to commit${NC}"
else
  echo -e "${RED}${BOLD}  ❌ $ERRORS CHECK(S) FAILED — DO NOT commit${NC}"
fi
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo ""

exit $ERRORS
