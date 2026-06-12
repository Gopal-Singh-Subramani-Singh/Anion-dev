#!/usr/bin/env bash
# ARIA setup helper — creates .env from .env.example and guides the user.

set -euo pipefail

cd "$(dirname "$0")/.."

echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo "  ARIA Setup"
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo

# 1. Check .env
if [[ -f .env ]]; then
  echo "✓ .env already exists."
  read -p "  Overwrite it? (y/N): " -n 1 -r
  echo
  if [[ ! $REPLY =~ ^[Yy]$ ]]; then
    echo "  Keeping existing .env."
  else
    cp .env.example .env
    echo "  Overwrote .env from .env.example."
  fi
else
  cp .env.example .env
  echo "✓ Created .env from .env.example."
fi

echo
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo "  Required: Ollama Cloud API Key"
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo
echo "ARIA needs an Ollama Cloud API key to run."
echo "Get one at: https://ollama.com"
echo
read -p "Paste your Ollama API key (or press Enter to skip): " api_key

if [[ -n "$api_key" ]]; then
  # Use sed to replace the OLLAMA_API_KEY line in .env
  if [[ "$OSTYPE" == "darwin"* ]]; then
    sed -i '' "s|^OLLAMA_API_KEY=.*|OLLAMA_API_KEY=${api_key}|" .env
  else
    sed -i "s|^OLLAMA_API_KEY=.*|OLLAMA_API_KEY=${api_key}|" .env
  fi
  echo "✓ Saved API key to .env."
else
  echo "⚠ Skipped. You'll need to edit .env manually before running ARIA."
fi

echo
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo "  Optional: Your Name"
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo
read -p "Your name (for ARIA to address you): " user_name

if [[ -n "$user_name" ]]; then
  if [[ "$OSTYPE" == "darwin"* ]]; then
    sed -i '' "s|^USER_NAME=.*|USER_NAME=${user_name}|" .env
  else
    sed -i "s|^USER_NAME=.*|USER_NAME=${user_name}|" .env
  fi
  echo "✓ Saved name to .env."
fi

echo
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo "  Setup complete!"
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo
echo "Next steps:"
echo "  1. Install Python dependencies:"
echo "       python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt"
echo "  2. Install frontend dependencies:"
echo "       cd frontend && npm install && cd .."
echo "  3. Initialize the database:"
echo "       python scripts/init_db.py"
echo "  4. Start the backend:"
echo "       python server.py"
echo "  5. Start the frontend (in another terminal):"
echo "       cd frontend && npm run dev"
echo
echo "See QUICKSTART.md for details."
