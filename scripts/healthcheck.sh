#!/usr/bin/env bash
# ============================================================
# IB Gateway Health Check Script
# ============================================================
# Checks if IB Gateway API ports are reachable and accepting
# connections. Can be used standalone or with Docker healthcheck.
#
# Usage:
#   ./scripts/healthcheck.sh                    # Check default ports
#   ./scripts/healthcheck.sh --host 192.168.1.5 # Remote host
#   ./scripts/healthcheck.sh --paper-only       # Check paper port only
#   ./scripts/healthcheck.sh --live-only        # Check live port only
#   ./scripts/healthcheck.sh --verbose          # Verbose output
#
# Exit codes:
#   0 = Healthy (at least one port is reachable)
#   1 = Unhealthy (no ports reachable)
# ============================================================

set -euo pipefail

# ---- Defaults ----
HOST="${IBGATEWAY_HOST:-127.0.0.1}"
PAPER_PORT="${PAPER_PORT:-4002}"
LIVE_PORT="${LIVE_PORT:-4001}"
VNC_PORT="${VNC_PORT:-6080}"
TIMEOUT="${HEALTH_TIMEOUT:-5}"
VERBOSE=false
CHECK_PAPER=true
CHECK_LIVE=true
CHECK_VNC=false

# ---- Colors ----
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# ---- Parse arguments ----
while [[ $# -gt 0 ]]; do
  case $1 in
    --host)
      HOST="$2"
      shift 2
      ;;
    --paper-only)
      CHECK_LIVE=false
      shift
      ;;
    --live-only)
      CHECK_PAPER=false
      shift
      ;;
    --vnc)
      CHECK_VNC=true
      shift
      ;;
    --verbose|-v)
      VERBOSE=true
      shift
      ;;
    --timeout)
      TIMEOUT="$2"
      shift 2
      ;;
    --help|-h)
      head -30 "$0" | grep "^#" | sed 's/^# \?//'
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      exit 1
      ;;
  esac
done

# ---- Helper functions ----
log() {
  if [[ "$VERBOSE" == "true" ]]; then
    echo -e "$1"
  fi
}

check_port() {
  local host="$1"
  local port="$2"
  local name="$3"

  if command -v nc &>/dev/null; then
    nc -z -w "$TIMEOUT" "$host" "$port" 2>/dev/null
  elif command -v timeout &>/dev/null; then
    timeout "$TIMEOUT" bash -c "echo >/dev/tcp/$host/$port" 2>/dev/null
  else
    # Fallback: Python
    python3 -c "
import socket, sys
try:
    s = socket.socket()
    s.settimeout($TIMEOUT)
    s.connect(('$host', $port))
    s.close()
    sys.exit(0)
except:
    sys.exit(1)
" 2>/dev/null
  fi
}

# ---- Main health check ----
echo -e "${BLUE}IB Gateway Health Check${NC}"
echo -e "Host: ${HOST}"
echo "-----------------------------------"

HEALTHY=false
CHECKS_PASSED=0
CHECKS_FAILED=0

# Check paper trading port
if [[ "$CHECK_PAPER" == "true" ]]; then
  if check_port "$HOST" "$PAPER_PORT" "Paper API"; then
    echo -e "${GREEN}✓${NC} Paper API (${HOST}:${PAPER_PORT}) - REACHABLE"
    HEALTHY=true
    ((CHECKS_PASSED++))
  else
    echo -e "${RED}✗${NC} Paper API (${HOST}:${PAPER_PORT}) - UNREACHABLE"
    ((CHECKS_FAILED++))
  fi
fi

# Check live trading port
if [[ "$CHECK_LIVE" == "true" ]]; then
  if check_port "$HOST" "$LIVE_PORT" "Live API"; then
    echo -e "${GREEN}✓${NC} Live API  (${HOST}:${LIVE_PORT}) - REACHABLE"
    HEALTHY=true
    ((CHECKS_PASSED++))
  else
    echo -e "${RED}✗${NC} Live API  (${HOST}:${LIVE_PORT}) - UNREACHABLE"
    ((CHECKS_FAILED++))
  fi
fi

# Check VNC port (optional)
if [[ "$CHECK_VNC" == "true" ]]; then
  if check_port "$HOST" "$VNC_PORT" "VNC"; then
    echo -e "${GREEN}✓${NC} VNC       (${HOST}:${VNC_PORT}) - REACHABLE"
    ((CHECKS_PASSED++))
  else
    echo -e "${YELLOW}⚠${NC} VNC       (${HOST}:${VNC_PORT}) - UNREACHABLE (optional)"
  fi
fi

echo "-----------------------------------"

# ---- Summary ----
if [[ "$HEALTHY" == "true" ]]; then
  echo -e "${GREEN}✓ HEALTHY${NC} - IB Gateway is reachable (${CHECKS_PASSED} port(s) up)"
  exit 0
else
  echo -e "${RED}✗ UNHEALTHY${NC} - IB Gateway is not reachable"
  echo ""
  echo "Troubleshooting:"
  echo "  1. Check if container is running: docker compose ps"
  echo "  2. Check container logs: docker compose logs ibgateway"
  echo "  3. IB Gateway needs ~90s to start on first run"
  echo "  4. 2FA: Check VNC at http://${HOST}:${VNC_PORT} to complete login"
  exit 1
fi
