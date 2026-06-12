# ARIA Quickstart

Get ARIA running in 5 minutes.

## Prerequisites

- macOS (or Linux for development)
- Python 3.11+
- Node.js 18+
- Ollama Cloud API key ([get one here](https://ollama.com))

## Setup

```bash
# 1. Clone and enter
cd aria

# 2. Python setup
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 3. Configure
cp .env.example .env
# Edit .env and add: OLLAMA_API_KEY=your_key_here

# 4. Frontend setup
cd frontend
npm install
cd ..

# 5. (Optional) Generate SSL cert for HTTPS
./scripts/generate_ssl.sh

# 6. Initialize database
python scripts/init_db.py
```

## Run

```bash
# Terminal 1: Backend
source .venv/bin/activate
python server.py

# Terminal 2: Frontend
cd frontend
npm run dev
```

Open **http://localhost:5173** in Chrome.

## First Steps

1. Click the microphone button (or type in the text box).
2. Say: "ARIA, remember I have a meeting tomorrow at 3pm."
3. ARIA will confirm and save it to memory.
4. Say: "What do I have tomorrow?"
5. ARIA will recall your meeting.

## Troubleshooting

| Problem | Solution |
|---------|----------|
| Microphone not working | Grant browser mic permission in System Settings → Privacy |
| Backend won't start | Check `.env` has `OLLAMA_API_KEY` set |
| Frontend 404 | Run `npm install` in `frontend/` first |
| SSL warnings | Normal for self-signed cert; click "Advanced → Proceed" |

## Next Steps

- Edit `vault/profile.md` to personalize ARIA
- Try: "ARIA, add a task: read the React docs"
- Try: "ARIA, create a note called Weekend Plan"
- Try: "ARIA, give me a briefing for today"

Full docs: [README.md](./README.md)
