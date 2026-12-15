# Klipin

Tool clipping lokal: tempel link video (YouTube, Twitch VOD, X) atau file, lalu Klipin otomatis:

1. download video (`yt-dlp`)
2. analisis audio + grafik **"Most replayed"** YouTube untuk cari momen paling seru
3. transkrip lokal pakai **Whisper** (`faster-whisper`, Indonesia/Inggris, timestamp per kata)
4. potong 20–59 detik, ubah ke **9:16 (1080x1920)**
5. subtitle gaya klipper (huruf besar, kata yang diucapkan disorot kuning, efek pop) + teks hook di atas
6. tampilkan di dashboard: preview, edit hook / waktu mulai-selesai, render ulang, Approve / Buang, Download

Semua jalan di PC sendiri. Tidak pakai Claude, tidak ada biaya API.

## Instalasi

Butuh: **Python 3.11+**, **ffmpeg**, dan **Deno** (dipakai yt-dlp untuk YouTube).

**Windows** (PowerShell):
```powershell
winget install Python.Python.3.12 Gyan.FFmpeg DenoLand.Deno Git.Git
git clone https://github.com/<akun-kamu>/klipin.git
cd klipin
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy config.example.toml config.toml
```

**macOS (Intel atau Apple Silicon, tanpa Homebrew, tanpa ngetik)**:
1. Di GitHub klik **Code → Download ZIP**, lalu klik dua kali zip-nya di Downloads.
2. Buka folder `klipin-main`, **klik kanan** `Klipin.command` → **Open** → **Open** (hanya pertama kali, karena macOS memblokir file dari internet).
3. Pertama kali dia otomatis memasang semuanya (±10–15 menit), lalu dashboard terbuka di browser.
4. Setelah itu muncul ikon **Klipin** di Desktop. Lain kali cukup klik dua kali ikon itu.

Matikan lewat tombol **Stop Klipin** di dashboard. Update lewat **cek update** di pojok kanan atas.
Klip, pengaturan (`config.toml`), dan program pendukung disimpan di folder `~/Klipin`, jadi aman saat ganti versi. Butuh macOS 11 (Big Sur) atau lebih baru.

**Linux**: `sudo apt install python3-venv ffmpeg` + Deno dari deno.com, lalu sama.

### GPU NVIDIA (opsional tapi sangat disarankan)
Dengan GPU, Whisper `large-v3` jauh lebih akurat dan cepat. faster-whisper butuh CUDA 12 + cuDNN 9:
```bash
pip install nvidia-cublas-cu12 nvidia-cudnn-cu12
```
Kalau muncul error CUDA/cuDNN, set `model = "small"` di `config.toml` dulu supaya tetap jalan di CPU.
Untuk render lebih cepat di GPU, set `encoder = "h264_nvenc"`.

Saat pertama jalan, model Whisper otomatis didownload (small ±500 MB, large-v3 ±3 GB).

## Cara pakai

```bash
python -m klipin web
```
Atau klik dua kali `start.bat` (Windows) / jalankan `./start.sh`. Buka http://127.0.0.1:8000, tempel link, pilih layout, klik **Proses**.

Atau tanpa dashboard:
```bash
python -m klipin run "https://www.youtube.com/watch?v=..." --clips 6 --layout blur
```

Hasil ada di `data/jobs/<nomor>/clips/` (di Mac: `~/Klipin/data/jobs/<nomor>/clips/`).

### Layout
| Layout | Cocok untuk |
|---|---|
| `blur` | gameplay (GTA, Valorant): video di tengah, background blur |
| `crop` | podcast / 1 orang bicara: crop tengah penuh |
| `split` | streamer dengan facecam: facecam di atas, gameplay di bawah. Atur posisi facecam di `config.toml` → `facecam` |

## Cara Klipin memilih momen
Setiap detik video diberi skor dari:
- **Most replayed** (YouTube heatmap): bagian yang paling sering diputar ulang penonton. Sinyal paling kuat.
- **Lonjakan volume**: teriakan, ketawa, ledakan.
- **Kata reaksi** di transkrip: "anjir", "gila", "no way", dll. (bisa diubah di `config.toml`).
- **Kecepatan bicara**.

Video panjang (stream 3 jam) tidak ditranskrip semua: Klipin cari kandidat dulu dari audio + heatmap, lalu hanya bagian itu yang ditranskrip. Jauh lebih cepat di CPU.

## AI lokal (opsional, gratis): hook dan pemilihan momen lebih pintar
Tanpa AI, hook dibuat dari template (contoh: "WINDAH NABRAK", "WINDAH KAGET PARAH").
Dengan **Ollama** (AI yang jalan di komputer sendiri, gratis, tanpa internet), setiap kandidat momen dinilai
"seberapa viral" dan hook-nya ditulis seperti judul Shorts yang ramai.
1. Download Ollama dari https://ollama.com/download dan pasang seperti aplikasi biasa, lalu buka.
2. Di Terminal jalankan sekali: `ollama pull qwen2.5:3b` (±2 GB).
3. Selesai. Dashboard akan menulis "AI lokal: aktif".

## Campaign (klip yang dibayar)
Buka menu **Campaign** di dashboard. Tambahkan campaign yang sudah kamu ikuti (Clippo, Content Rewards, Clipster, dll.) dan salin aturannya:
video sumber (boleh dengan batas menit, mis. `link | 02:42:00-04:50:00`), channel kreator, hashtag wajib, teks wajib di caption,
bahasa (Indonesia/Inggris), durasi klip, platform, dan catatan aturan. Klik **Bikin klip**: Klipin hanya memotong dari bagian yang diizinkan,
mengikuti durasi dan bahasa, lalu di **Siap Posting** hashtag wajib sudah terpasang dan aturan campaign tampil di samping klip.
Autopilot ikut memantau channel kreator campaign. Video dari kreator tanpa campaign atau izin diberi peringatan karena rawan Content ID.

## Gaya klip
Di halaman utama ada pilihan **Gaya klip**:
- **TikTok clipper** (default): seperti klip Bigmo di TikTok. Video utuh selebar layar dengan bar hitam, teks besar 1-2 kata di tengah (kata yang diucapkan jadi pink), hook kecil di atas video, `@kreator` di bawah video, durasi 8-30 detik, caption pendek dengan emoji.
- **Shorts headline**: kotak hook besar di atas, background blur, 15-45 detik.

## Pembuka 2 detik (cold open)
Aturan "menangkan 5 detik pertama": tiap klip dibuka dengan kilasan 2 detik dari momen puncaknya, baru lanjut ke awal cerita. Matikan dengan `cold_open_seconds = 0` di bagian `[clip]` pada `config.toml`.

## Riset Viral
Menu **Riset Viral**: isi kata kunci (mis. "Windah GTA 6" atau nama kreator campaign), klik **Riset sekarang**. Klipin mencari Shorts bulan ini yang paling cepat naik views-nya dan mempelajari panjang video, gaya hook/judul, dan hashtag. Gaya itu disimpan per campaign (atau umum) dan otomatis dipakai: panjang klip, contoh hook untuk AI lokal, dan hashtag tambahan. Jalan di komputer sendiri, gratis.

## Roadmap
- [x] Fase 1: link → klip 9:16 bersubtitle + dashboard review
- [x] Autopilot: cari video baru dari kata pencarian / channel, ranking views per jam, klip otomatis (ON/OFF, batas per hari, daftar kreator yang diizinkan)
- [x] Siap Posting: judul, caption, hashtag untuk YouTube Shorts, TikTok, IG Reels + tanda sudah diposting
- [ ] Upload otomatis (perlu audit API platform, atau layanan perantara)
- [x] LLM lokal (Ollama) untuk menilai momen dan menulis judul
- [x] Riset Viral: pelajari gaya Shorts yang sedang naik per niche/campaign
- [x] Mode Campaign: aturan per campaign, batas menit VOD, hashtag wajib, hook bahasa Inggris
- [ ] Fase 4: TikTok / Instagram, multi akun, statistik views & estimasi penghasilan
