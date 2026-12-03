# Panduan Setup Testnet (Spot / Futures), Telegram 2-Arah & Forward Test 24×7 — Octaviq v7.1

Panduan langkah demi langkah untuk menghubungkan **Octaviq Quant Terminal v7.1** ke **Exchange Testnet** (Spot maupun Perpetual Futures 2-Arah LONG + SHORT), mengaktifkan **Telegram 2-Arah Remote Control**, dan menjalankan bot **24×7 nonstop** di Windows atau VPS.

---

## Bagian 1 — Mendapatkan API Key & Secret Testnet (Gratis, Tanpa Risiko Uang Asli)

Pilih salah satu exchange sandbox di bawah ini sesuai mode market yang ingin diuji:

### A. Binance Spot Testnet (Rekomendasi Awal — LONG Only)
1. Buka situs resmi **Binance Spot Testnet**: <https://testnet.binance.vision/>
2. Klik **Log In with GitHub** lalu otorisasi akun GitHub Anda.
3. Di bagian **API Keys**, klik **Generate HMAC_SHA256 Key**.
4. Isi label (misalnya `Octaviq-Spot-Testnet`), lalu simpan **API Key** dan **Secret Key** yang muncul (**Secret Key hanya ditampilkan sekali**).
5. Saldo virtual USDT/BTC/ETH otomatis tersedia di akun Spot Testnet Anda.

### B. Binance USDT-M Futures Testnet (Untuk Mode Perpetual Futures LONG + SHORT)
1. Buka situs resmi **Binance Futures Testnet**: <https://testnet.binancefuture.com/>
2. Login menggunakan akun GitHub / Google / email testnet Anda.
3. Di panel bawah halaman utama, buka tab **API Key**.
4. Salin **API Key** dan **API Secret** (atau klik **Generate API Key** jika belum ada).
5. Akun testnet Anda otomatis mendapatkan dana simulasi (misalnya 3.000–15.000 USDT).

> [!NOTE]
> Jangan pernah memasukkan API Key **Live Mainnet** dengan izin *Withdraw*! Untuk pengujian aman, gunakan `EXCHANGE_TESTNET` terlebih dahulu.

### C. Bybit Testnet (Spot & Unified Futures)
1. Buka situs resmi **Bybit Testnet**: <https://testnet.bybit.com/>
2. Daftar / login akun khusus testnet (berbeda dari akun mainnet).
3. Klik ikon profil → **API** → **Create New Key** → pilih **System-generated API Keys**.
4. Atur izin:
   - **API Transaction**: *Read-Write*
   - **Unified Trading / Contract / Spot**: Centang *Orders* & *Positions*
   - **Withdraw / Asset Transfer**: **JANGAN dicentang**
5. Klik **Submit** dan simpan **API Key** + **API Secret**.
6. **Klaim Dana Simulasi (USDT Testnet):** di header atas halaman `testnet.bybit.com`, klik **Assets** → **Unified Trading** (atau tombol **Request Test Funds / Deposit Testnet**) untuk mengklaim USDT gratis (misalnya 10.000 USDT) agar mode 2-Arah (`futures`) siap membuka order LONG & SHORT.

> [!TIP]
> Jika ingin memakai **Binance Futures Testnet** (`testnet.binancefuture.com`) secara terpisah dari Binance Spot Testnet, Octaviq menyimpan kunci Futures secara terpisah di `BINANCE_FUTURES_TESTNET_API_KEY` / `BINANCE_FUTURES_TESTNET_API_SECRET` sehingga kunci Spot Anda tetap aman.

---

## Bagian 2 — Membuat Telegram Bot & Mendapatkan Chat ID

### 1. Buat Bot via `@BotFather`
1. Buka aplikasi Telegram, cari akun resmi **`@BotFather`** (centang biru).
2. Kirim perintah `/newbot`.
3. Masukkan **Nama Tampilan Bot** (contoh: `Octaviq Trader Alert`).
4. Masukkan **Username Bot** (wajib diakhiri `bot`, contoh: `octaviq_quant_bot`).
5. `@BotFather` akan membalas pesan berisi **HTTP API Token** berbentuk seperti:
   `7123456789:AAHxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx`
   Simpan token ini sebagai **TELEGRAM BOT TOKEN**.

### 2. Aktifkan Chat & Ambil **Chat ID**
1. Klik link `t.me/<username_bot_anda>` dari balasan `@BotFather`, lalu tekan tombol **START** (wajib agar bot diizinkan mengirim pesan ke Anda).
2. Untuk mengetahui angka **Chat ID** Anda:
   - Cari bot **`@userinfobot`** di Telegram, tekan **START**, dan salin angka di baris `Id:` (contoh: `987654321`).
   - *Alternatif manual via browser:* buka `https://api.telegram.org/bot<TOKEN_ANDA>/getUpdates` setelah mengirim pesan `"halo"` ke bot Anda, lalu baca nilai `"chat":{"id": ...}`.

### 3. Perintah Remote Control Telegram 2-Arah (dari HP)

Setelah token & Chat ID terisi dan switch **Aktifkan Telegram 2-Way Remote Control** menyala di Tab `05 // Configuration`, Anda bisa langsung mengontrol bot dari Telegram (hanya `telegram_chat_id` milik Anda yang diotorisasi):

| Perintah | Fungsi |
| :--- | :--- |
| `/help` | Menampilkan daftar perintah dan status ringkas |
| `/status` | Ekuitas, Cash, Daily/Total PnL, Mode, Status WebSocket |
| `/positions` | Daftar posisi LONG/SHORT terbuka, Entry, Mark Price, uPnL, SL |
| `/pnl` | Win Rate, Profit Factor, Realized/Unrealized PnL, Drawdown |
| `/scan` | Menjalankan **Dynamic Coin Scanner v6** dan menampilkan Top 5 koin |
| `/cycle` | Memicu 1 siklus analisa + eksekusi segera |
| `/resume` | Menyalakan loop forward test 24×7 |
| `/pause` | Menjeda loop trading sementara |
| `/kill` | Mengaktifkan Emergency Kill-Switch & menjeda bot |
| `/unkill` | Melepas Kill-Switch (lalu kirim `/resume` untuk lanjut) |

---

## Bagian 3 — Memasukkan Kredensial di Dashboard Octaviq v7.1

1. Buka dashboard Octaviq (<http://127.0.0.1:8000/>) dan login dengan akun operator Anda.
2. Klik tab **05 // Configuration** (tombol shortcut keyboard `5`).
3. Isi **Section `04 // TELEGRAM & DISCORD ALERTS`**:
   - **TELEGRAM BOT TOKEN (.ENV)**: tempel token dari `@BotFather`.
   - **TELEGRAM CHAT ID**: tempel angka ID dari `@userinfobot`.
   - Klik **Save All Configuration** terlebih dahulu (atau isi bagian broker sekaligus).
   - Klik **Send Test Alert** → pastikan pesan test masuk ke Telegram Anda.
4. Isi **Section `03 // EXECUTION BROKER, FUTURES & RECONCILE`**:
   - **EXECUTION MODE**: pilih **`EXCHANGE_TESTNET (Sandbox)`**.
   - **MARKET TYPE**:
     - Pilih **`Spot Market (1x)`** jika memakai kunci Binance Spot Testnet.
     - Pilih **`Perpetual Futures (Isolated)`** jika memakai kunci Binance Futures Testnet / Bybit Testnet. Atur **FUTURES LEVERAGE** `1x–5x` (rekomendasi awal `2x` atau `3x`) dan centang **Aktifkan Short Selling** bila ingin sinyal `SELL` membuka posisi `SHORT`.
   - **TESTNET EXCHANGE**: pilih `Binance Testnet` atau `Bybit Testnet`.
   - **TESTNET API KEY (.ENV)** & **TESTNET API SECRET (.ENV)**: tempel kunci testnet Anda.
   - Centang **Pasang Exchange-Native Stop-Loss** dan **Private User Data WebSocket** agar trigger SL/fill dari exchange tersinkron dalam milidetik.
5. Klik **Save All Configuration**.
6. Klik **Test Connection** → pastikan status berubah hijau: `CONNECTED (BINANCE/BYBIT SANDBOX)` dan saldo USDT testnet tampil.
7. Buka sidebar kiri → klik **Start Bot** untuk mengaktifkan siklus forward test otomatis!

> [!TIP]
> Seluruh secret (`GEMINI_API_KEY`, `TESTNET_API_KEY`, `TESTNET_API_SECRET`, `TELEGRAM_BOT_TOKEN`) otomatis disimpan ke file `.env` lokal dan di-mask di tampilan web.

---

## Bagian 4 — Menjalankan Forward Test 24×7 Tanpa Henti

Agar bot terus berjalan meskipun Anda menutup browser atau laptop:

### Opsi 1 — Windows Auto-Start 24×7 (Tanpa VPS Tambahan)
Jalankan skrip PowerShell berikut dari terminal administrator/user untuk mendaftarkan Windows Scheduled Task (`Octaviq-TradingBot`) yang otomatis menyala saat laptop/PC hidup dan restart otomatis bila terjadi error:
```powershell
cd "D:\source\My Project\bottrading"
powershell -ExecutionPolicy Bypass -File .\deploy\install_windows_autostart.ps1
Start-ScheduledTask -TaskName "Octaviq-TradingBot"
```

### Opsi 2 — VPS Ubuntu via PM2 (Rekomendasi 24×7 Sejati, Port 8100)
Skrip [`deploy/deploy_vps.sh`](../deploy/deploy_vps.sh) + [`deploy/ecosystem.config.cjs`](../deploy/ecosystem.config.cjs) menyinkronkan project ke VPS dan menjalankan bot melalui PM2 pada `127.0.0.1:8100`.

1. Salin `.env` Anda ke `~/octaviq-bot/.env` di VPS (jangan pernah commit `.env` ke Git).
2. Jalankan `./deploy/deploy_vps.sh` dari Git Bash / WSL.
3. Buka dashboard secara terenkripsi dari laptop via SSH tunnel:
   ```bash
   ssh -N -L 8100:127.0.0.1:8100 vps
   ```
   Lalu buka `http://127.0.0.1:8100/`.

### Opsi 3 — Docker Compose / Systemd + Caddy HTTPS
Untuk server baru dengan Docker / root access, tersedia juga `docker-compose.yml`, [`deploy/octaviq.service`](../deploy/octaviq.service), dan [`deploy/Caddyfile.example`](../deploy/Caddyfile.example).

### Checklist Monitoring Forward Test (Minimal 7–14 Hari Sebelum `EXCHANGE_LIVE`)
- Cek tab **04 // ML & Drift** minimal setiap 2–3 hari untuk memantau `LIVE ACC`, `OOS AUC`, dan `OOS BRIER SCORE`.
- Cek tab **03 // AI Analytics** untuk memastikan `NET AI VALUE-ADD` positif dan Gemini melakukan veto saat terjadi news shock.
- Cek badge **USER WS** dan **FEED** di sidebar kiri agar selalu `LIVE` hijau.
- Lakukan backup berkala atau verifikasi auto-backup SQLite di Section `07 // PRODUCTION OPS`.
