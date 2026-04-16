#!/usr/bin/env bash
# =============================================================================
# OpenClaw smoke test
# Verifies that the openclaw CLI is reachable and prints version/help output.
# =============================================================================
set -euo pipefail

echo "========================================"
echo "  OpenClaw (Clawbot) Smoke Test"
echo "========================================"
echo ""

if command -v openclaw &>/dev/null; then
    echo "✅ openclaw found at: $(command -v openclaw)"
    echo ""
    echo "--- openclaw --help ---"
    openclaw --help 2>&1 || true
    echo ""
    echo "--- openclaw version ---"
    openclaw --version 2>&1 || openclaw version 2>&1 || true
else
    echo "⚠️  openclaw is not installed or not on PATH."
    echo ""
    echo "Install options:"
    echo "  Option 1 (pip):  pip install clawbot"
    echo "  Option 2 (npm):  npm install -g openclaw"
    echo ""
    echo "After installing, re-run this script to confirm."
    echo ""
    echo "Attempting pip install now..."
    pip install clawbot --quiet 2>&1 && {
        echo "✅ Installed via pip."
        echo ""
        openclaw --help 2>&1 || true
    } || {
        echo "❌ pip install failed. Please install manually."
        exit 1
    }
fi

echo ""
echo "Smoke test complete."
