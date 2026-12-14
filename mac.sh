#!/bin/bash
# Klipin untuk macOS (Intel atau Apple Silicon), tanpa Homebrew.
# Pertama kali: install semua yang dibutuhkan ke folder ini (tools/ dan .venv/), lalu buka dashboard.
# Berikutnya: langsung buka dashboard.
# Cara pakai:  bash mac.sh
set -e
cd "$(dirname "$0")"
ROOT="$(pwd)"
# Semua file milik kamu (pengaturan, klip, program pendukung) disimpan di ~/Klipin,
# jadi folder aplikasi ini boleh diganti versi baru kapan saja tanpa kehilangan apa pun.
export KLIPIN_HOME="$HOME/Klipin"
BIN="$KLIPIN_HOME/tools/bin"
VENV="$KLIPIN_HOME/venv"
mkdir -p "$BIN"
export PATH="$BIN:$PATH"
export UV_PYTHON_INSTALL_DIR="$KLIPIN_HOME/tools/python"
TMP="$(mktemp -d)"

# Sudah jalan? Cukup buka dashboard-nya.
if curl -s -o /dev/null --max-time 2 "http://127.0.0.1:8000/"; then
  echo "Klipin sudah jalan. Membuka dashboard..."
  open "http://127.0.0.1:8000"
  exit 0
fi

MACOS="$(sw_vers -productVersion)"
ARCH="$(uname -m)"
echo "== Klipin | macOS $MACOS | $ARCH =="
if [ "${MACOS%%.*}" -lt 11 ]; then
  echo "macOS kamu ($MACOS) terlalu lama. Klipin butuh macOS 11 (Big Sur) atau lebih baru."
  exit 1
fi

step() { echo; echo ">> $1"; }

# 1. uv: pengelola Python (download Python 3.12 sendiri, tidak mengganggu Python bawaan Mac)
if [ ! -x "$BIN/uv" ]; then
  step "Download uv (pengelola Python)"
  if [ "$ARCH" = "arm64" ]; then T="aarch64-apple-darwin"; else T="x86_64-apple-darwin"; fi
  curl -fL# "https://github.com/astral-sh/uv/releases/latest/download/uv-$T.tar.gz" -o "$TMP/uv.tgz"
  tar -xzf "$TMP/uv.tgz" -C "$TMP"
  cp "$TMP/uv-$T/uv" "$BIN/uv"
  chmod +x "$BIN/uv"
fi

# 2. ffmpeg + ffprobe (build statis, sudah termasuk libass untuk subtitle)
get_ff() {  # $1 = ffmpeg | ffprobe
  [ -x "$BIN/$1" ] && return 0
  if [ "$ARCH" = "arm64" ]; then A="arm64"; else A="x64"; fi
  if curl -fL# "https://github.com/eugeneware/ffmpeg-static/releases/latest/download/$1-darwin-$A.gz" -o "$TMP/$1.gz"; then
    gunzip -f "$TMP/$1.gz" && mv "$TMP/$1" "$BIN/$1"
  else
    echo "   Sumber pertama gagal, coba sumber cadangan..."
    if [ "$1" = "ffmpeg" ]; then U="https://evermeet.cx/ffmpeg/getrelease/zip"; else U="https://evermeet.cx/ffmpeg/getrelease/ffprobe/zip"; fi
    curl -fL# "$U" -o "$TMP/$1.zip" && unzip -o -q "$TMP/$1.zip" -d "$BIN"
  fi
  chmod +x "$BIN/$1"
  xattr -d com.apple.quarantine "$BIN/$1" 2>/dev/null || true
}
if [ ! -x "$BIN/ffmpeg" ] || [ ! -x "$BIN/ffprobe" ]; then
  step "Download ffmpeg (sekitar 50 MB)"
  get_ff ffmpeg
  get_ff ffprobe
fi

# 3. Deno (dipakai yt-dlp untuk download dari YouTube). Kalau gagal, Klipin tetap jalan.
if [ ! -x "$BIN/deno" ]; then
  step "Download Deno"
  if [ "$ARCH" = "arm64" ]; then T="aarch64-apple-darwin"; else T="x86_64-apple-darwin"; fi
  if curl -fL# "https://github.com/denoland/deno/releases/latest/download/deno-$T.zip" -o "$TMP/deno.zip"; then
    unzip -o -q "$TMP/deno.zip" -d "$BIN" && chmod +x "$BIN/deno"
  else
    echo "   (Deno gagal didownload. Download dari YouTube mungkin bermasalah, sisanya tetap jalan.)"
  fi
fi

# 4. Python 3.12 + library
if [ ! -x "$VENV/bin/python" ]; then
  step "Siapkan Python 3.12"
  uv venv --python 3.12 "$VENV"
fi
step "Cek library Python (pertama kali agak lama)"
uv pip install --python "$VENV/bin/python" -q -r requirements.txt

# 5. Config + pindahkan data dari versi lama (kalau ada)
[ -f config.toml ] && [ ! -f "$KLIPIN_HOME/config.toml" ] && mv config.toml "$KLIPIN_HOME/config.toml"
[ -d data ] && [ ! -d "$KLIPIN_HOME/data" ] && mv data "$KLIPIN_HOME/data"
if [ ! -f "$KLIPIN_HOME/config.toml" ]; then
  cp config.example.toml "$KLIPIN_HOME/config.toml"
  echo "   Pengaturan dibuat: ~/Klipin/config.toml"
fi

# 6. Ikon Klipin di Desktop (klik dua kali untuk membuka Klipin)
SHORTCUT="$HOME/Desktop/Klipin.command"
printf '#!/bin/bash\nbash "%s/mac.sh"\n' "$ROOT" > "$SHORTCUT"
chmod +x "$SHORTCUT"

if ! ffmpeg -hide_banner -filters 2>/dev/null | grep -q " ass "; then
  echo "PERINGATAN: ffmpeg ini tidak punya libass, subtitle tidak bisa dibakar ke video."
fi
rm -rf "$TMP"

echo
echo "=================================================================="
echo " Klipin siap! Dashboard terbuka di browser: http://127.0.0.1:8000"
echo " Biarkan jendela ini terbuka (boleh di-minimize)."
echo " Untuk mematikan: klik tombol 'Stop Klipin' di dashboard."
echo " Lain kali: klik dua kali ikon 'Klipin' di Desktop."
echo "=================================================================="
( sleep 4; open "http://127.0.0.1:8000" ) &
exec "$VENV/bin/python" -m klipin web
