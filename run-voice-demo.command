#!/bin/bash
# Talk to the VigilMyID receptionist with your voice, in your browser. No phone line needed.
# Test mode stays on: nothing is really texted or dialled; you see everything on the page.
cd "$(dirname "$0")"
echo "VigilMyID voice agent - talk-to-it demo"
echo
if ! command -v python3 >/dev/null; then
  echo "Python 3 is needed. Install it from https://www.python.org/downloads/ and run this again."
  read -p "Press Enter to close."; exit 1
fi
if [ ! -d .venv ]; then
  echo "First run: setting things up (about a minute)..."
  python3 -m venv .venv || { read -p "Setup failed. Press Enter to close."; exit 1; }
fi
.venv/bin/pip install -q anthropic flask twilio >/dev/null 2>&1
if [ -z "$ANTHROPIC_API_KEY" ]; then
  echo "Paste your Claude API key (from console.anthropic.com > API keys)."
  echo "It won't show as you paste, and it isn't saved anywhere."
  read -s -p "Key: " ANTHROPIC_API_KEY; echo
fi
if [ -z "$ELEVENLABS_API_KEY" ]; then
  echo
  echo "Optional, for a realistic voice: paste your ElevenLabs API key"
  echo "(elevenlabs.io > Developers > API keys). Or just press Enter to use your Mac's voice."
  read -s -p "ElevenLabs key: " ELEVENLABS_API_KEY; echo
fi
if [ -n "$ELEVENLABS_API_KEY" ] && [ -z "$ELEVENLABS_VOICE_ID" ]; then
  echo "Optional: paste an ElevenLabs voice ID (Voices > pick one > Copy voice ID), or press Enter for the default."
  read -p "Voice ID: " ELEVENLABS_VOICE_ID
  [ -z "$ELEVENLABS_VOICE_ID" ] && unset ELEVENLABS_VOICE_ID
fi
export ELEVENLABS_API_KEY ELEVENLABS_VOICE_ID
DEMO_KEY=$(LC_ALL=C tr -dc 'a-z0-9' </dev/urandom | head -c 16)
export ANTHROPIC_API_KEY DEMO_KEY VOICE_DRY_RUN=1 VOICE_DB=demo.db TEAM_EMAIL=joemattjust2003@gmail.com
echo "Checking the key..."
.venv/bin/python - <<'PY' || { read -p "Fix the key problem above, then run this again. Press Enter to close."; exit 1; }
import anthropic, sys
try:
    anthropic.Anthropic().messages.create(model="claude-opus-5-5", max_tokens=16, messages=[{"role": "user", "content": "hi"}])
    print("Key works.")
except anthropic.AuthenticationError:
    sys.exit("That key was rejected. Copy it again from console.anthropic.com (it starts with sk-ant-).")
except anthropic.APIStatusError as e:
    sys.exit(f"Claude said: {e.status_code} {e.message}")
except anthropic.APIConnectionError:
    sys.exit("Couldn't reach Claude. Check the internet connection.")
PY
URL="http://localhost:8765/demo?key=$DEMO_KEY"
echo
echo "Opening $URL"
echo "Use Chrome or Safari, and allow the microphone when asked."
echo "Leave this window open while you talk. Press Ctrl+C here to stop."
(sleep 2; open -a "Google Chrome" "$URL" 2>/dev/null || open "$URL") &
.venv/bin/python -c "from voice_agent.server import create_app; create_app().run(host='127.0.0.1', port=8765)" 2>&1 | grep -v " 200 -$"
