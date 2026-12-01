#!/bin/bash
# HomeMaster Voice Server — Beelink setup script
# Run as your normal user (not root)
set -e

echo "=== HomeMaster Voice Server Setup ==="

# ─── System deps ─────────────────────────────────────────────────
echo "[1/5] Installing system packages..."
sudo apt-get update -qq
sudo apt-get install -y python3 python3-pip python3-venv ffmpeg wget curl

# ─── Python venv ─────────────────────────────────────────────────
echo "[2/5] Creating Python virtualenv..."
python3 -m venv ~/voice-server-env
source ~/voice-server-env/bin/activate

pip install --upgrade pip -q
pip install \
  wyoming \
  faster-whisper \
  anthropic \
  requests \
  numpy -q

echo "Python deps installed."

# ─── Piper TTS ───────────────────────────────────────────────────
echo "[3/5] Installing Piper TTS..."
PIPER_VERSION="1.2.0"
PIPER_DIR="$HOME/piper"
mkdir -p "$PIPER_DIR"

# Download piper binary for amd64
PIPER_URL="https://github.com/rhasspy/piper/releases/download/${PIPER_VERSION}/piper_linux_x86_64.tar.gz"
wget -q --show-progress -O /tmp/piper.tar.gz "$PIPER_URL"
tar -xzf /tmp/piper.tar.gz -C "$PIPER_DIR" --strip-components=1
rm /tmp/piper.tar.gz

# Add piper to PATH
echo "export PATH=\"\$HOME/piper:\$PATH\"" >> ~/.bashrc

# Download voice model
VOICE_DIR="$HOME/piper/voices"
mkdir -p "$VOICE_DIR"
MODEL="en_US-lessac-medium"
wget -q --show-progress \
  "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/${MODEL}.onnx" \
  -O "$VOICE_DIR/${MODEL}.onnx"
wget -q --show-progress \
  "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/${MODEL}.onnx.json" \
  -O "$VOICE_DIR/${MODEL}.onnx.json"
echo "Piper installed with voice: $MODEL"

# ─── Systemd service ─────────────────────────────────────────────
echo "[4/5] Setting up systemd service..."
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

cat > /tmp/homemaster-voice.service << EOF
[Unit]
Description=HomeMaster Voice Pipeline Server
After=network.target

[Service]
Type=simple
User=$USER
WorkingDirectory=$SCRIPT_DIR
Environment="PATH=$HOME/piper:$HOME/voice-server-env/bin:/usr/local/bin:/usr/bin:/bin"
Environment="ANTHROPIC_API_KEY=${ANTHROPIC_API_KEY}"
Environment="HA_TOKEN=${HA_TOKEN}"
ExecStart=$HOME/voice-server-env/bin/python3 $SCRIPT_DIR/voice_server.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

sudo mv /tmp/homemaster-voice.service /etc/systemd/system/homemaster-voice.service
sudo systemctl daemon-reload
sudo systemctl enable homemaster-voice
echo "Systemd service installed: homemaster-voice"

# ─── Firewall ────────────────────────────────────────────────────
echo "[5/5] Opening firewall port 10700..."
if command -v ufw &>/dev/null; then
  sudo ufw allow 10700/tcp comment "HomeMaster Voice Server"
  echo "UFW rule added for port 10700"
else
  echo "UFW not found — make sure port 10700 is accessible on your network"
fi

echo ""
echo "=== Setup complete! ==="
echo ""
echo "Before starting, make sure these env vars are set:"
echo "  export ANTHROPIC_API_KEY=your_key_here"
echo "  export HA_TOKEN=your_ha_token_here"
echo ""
echo "Then start the server:"
echo "  sudo systemctl start homemaster-voice"
echo "  sudo journalctl -u homemaster-voice -f   # watch logs"
echo ""
echo "Point your ESP32 voice_assistant to: <server-ip>:10700"
