#!/bin/bash
# ========================================
#   Dual-Model Teaching Assistant - Start
# ========================================

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PORT=8100

echo ""
echo "  ========================================"
echo "    Dual-Model Teaching Assistant"
echo "  ========================================"
echo ""

# Check and kill existing process on port
echo "[1/3] Checking port ${PORT}..."
PID=$(lsof -ti:${PORT} 2>/dev/null)
if [ -n "$PID" ]; then
  echo "  Port ${PORT} in use (PID: ${PID}), killing..."
  kill -9 $PID 2>/dev/null
fi
echo "  Port check done"
echo ""

# Check Python dependencies
echo "[2/3] Checking dependencies..."
cd "$SCRIPT_DIR"
if ! python3 -c "import flask" 2>/dev/null; then
  echo "  Installing Flask..."
  pip3 install flask flask-cors
fi
echo "  Dependencies ready"
echo ""

# Start server
echo "[3/3] Starting server..."
cd "$SCRIPT_DIR"
python3 app.py &
SERVER_PID=$!
echo "  Server PID: $SERVER_PID"
sleep 3

echo ""
echo "  ========================================"
echo "    Server running at http://localhost:${PORT}"
echo "  ========================================"
echo ""

# Open browser (macOS / Linux)
if command -v open &>/dev/null; then
  open "http://localhost:${PORT}"
elif command -v xdg-open &>/dev/null; then
  xdg-open "http://localhost:${PORT}"
fi

echo "Press Ctrl+C to stop..."
wait $SERVER_PID
