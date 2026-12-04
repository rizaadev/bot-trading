# Octaviq v7.3 — Autonomous Crypto Quant Terminal

**Octaviq** (*Obsidian Graphite & Titanium Signal*) adalah platform trading kripto kuantitatif *hybrid* (Paper Trading, Exchange Testnet, hingga Exchange Live bersyarat) yang memadukan **Ensemble ML**, **Gemini 4 Trade & Sentiment Validator**, **Quant Research Lab**, **Dynamic Coin Scanner**, **2-Way Telegram Remote Control**, dan automaton kinematik real-time **Octaviq Sentinel MK-VIII**.

---

## Arsitektur & Fitur Utama

- **Ensemble ML & Purged Walk-Forward CV** (`LightGBM + XGBoost` + *Out-of-Fold Platt Calibration*): 46 fitur teknikal kausal, multi-timeframe `4H`/`1D`, serta konteks lintas aset BTC tanpa *lookahead bias*.
- **Regime Switching & Model Drift Monitor:** Menyesuaikan *threshold* dan *position sizing* pada rezim `TRENDING_UP`, `TRENDING_DOWN`, `SIDEWAYS`, maupun `HIGH_VOLATILITY`, lengkap dengan pengarsipan *outcome* prediksi pasca auto-retrain.
- **Derivatives & Sentimen Kausal:** *Funding Rate* (Binance Perp dengan fallback OKX), *Open Interest*, dan *Fear & Greed Index* melalui penyelarasan `merge_asof` berbasis `timestamp`.
- **Quant Intelligence v7.3:**
  - *Bayesian Log-Odds Signal Fusion* yang menggabungkan probabilitas prior ML terkalibrasi dengan bukti *Order Book Imbalance (OBI)*, *Funding Rate*, *Open Interest*, dan *Fear & Greed*.
  - *Expected Value (`EV_net`) Entry Gate* & *Fractional Kelly Sizing* opsional (Quarter/Half-Kelly) sebelum eksekusi.
  - *Pre-Trade Microstructure Vetting* (cek spread real-time, kedalaman order book USD, OBI wall guard, funding crowding, dan *anti-whipsaw cooldown* per koin).
  - *Multi-Strategy Crew* (`Trend Rider`, `Dip Hunter`, `Breakout Momentum`, `Deriv Contrarian`) dengan atribusi PnL per strategi dan *auto-throttle / auto-pause* saat streak kekalahan.
  - *Live Telemetry Dashboard*: *Decision Funnel Real-Time*, *Pipeline & Crew Status Strip*, *Mini Order Book Depth*, *Peta Korelasi Watchlist*, *Target Milestone Ekuitas*, dan grafik *Forward Monte Carlo Ruin Cone*.
- **Gemini 4 Interactions API (`google-genai`):** Validasi sinyal *LONG* dan *SHORT* dengan *Google Search Grounding*, *Structured Output*, perlindungan anti-*prompt injection* untuk RSS, dan *Heuristic Fallback* deterministik saat mode offline.
- **Quant Research Lab:**
  - *Single-Asset & Multi-Asset Portfolio Backtester* (mendukung *Spot* dan *Perpetual Futures Isolated Leverage* hingga 5×, pemeriksaan likuidasi sebelum SL/TP, dan simulasi *funding* 8-jam akurat).
  - *Walk-Forward Parameter Optimizer* (*65% train / 35% unseen holdout* + peringatan *overfitting*).
  - *Monte Carlo Stress Test (1,000×)* dengan *compounding* ekuitas kronologis, VaR 5%, dan probabilitas *ruin*.
- **Manajemen Risiko & Eksekusi:** `MARKET`, `LIMIT_IOC`, `SMART_MAKER` (chase + fallback), *Partial TP1 + Break-Even SL*, *Correlation & Portfolio Heat Guard*, *Emergency Kill-Switch*, dan *User Data WebSocket*.
- **Octaviq Sentinel MK-VIII:** Automaton laba-laba 8-kaki *2-link Inverse Kinematics* bermaterial *Obsidian × Brushed Titanium* dengan *Tourbillon Tick Reactor* berbasis data WebSocket nyata (*zero fake telemetry*).
- **Keamanan Produksi (v7.1 Hardened):** Autentikasi operator `PBKDF2-SHA256`, cookie `HttpOnly`, proteksi CSRF `Origin`, pembatasan `?token=` khusus WebSocket, penyimpanan model `.joblib` atomik dengan proteksi *path traversal*, dan ekspor CSV aman terhadap injeksi formula (`CWE-1236`).

---

## Menjalankan Secara Lokal

1. *(Opsional)* Salin template konfigurasi lalu sesuaikan kredensial Anda (jangan pernah meng-commit `.env`):
   ```powershell
   Copy-Item .env.example .env
   ```

2. Jalankan server terminal lokal:
   ```powershell
   .\.venv\Scripts\python.exe -m bot.main
   ```

3. Buka browser ke <http://127.0.0.1:8000>.

---

## Menjalankan Unit & Regression Tests

```powershell
.\.venv\Scripts\pytest.exe -v
```

> **Penafian:** Perangkat lunak ini ditujukan untuk riset kuantitatif, pengujian strategi, dan simulasi *paper/testnet trading*. Tidak ada jaminan keuntungan finansial dan bukan merupakan saran investasi.
