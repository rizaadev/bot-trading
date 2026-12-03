# Octaviq — UI Design System & Consistency Standard (`v7.1`)

> **Archetype:** *Swiss Precision Quant Terminal* — Obsidian Graphite & Signal Amber  
> **Scope:** Seluruh antarmuka web lokal (`web/index.html`, `web/static/styles.css`, `web/static/sentinel.js`, `web/static/app.js`) dan seluruh fitur/tab di masa depan.

---

## 1. Filosofi Desain & Prinsip Inti

Octaviq bukan dashboard SaaS generik; ia adalah **instrumen eksekusi dan riset kuantitatif**. Setiap piksel harus melayani kejelasan keputusan, keterbacaan angka dalam hitungan milidetik, dan konsistensi struktural.

1. **Architectural Flush-Pane Geometry (Tanpa Card-in-Card):**  
   Antarmuka dibangun sebagai satu kesatuan konsol terstruktur yang dipisahkan oleh garis *hairline* `1px solid`, bukan tumpukan kotak membulat (*rounded cards*) yang melayang dengan jarak dan bayangan tebal.
2. **Restraint & Precision Signaling:**  
   Warna adalah sinyal data, bukan dekorasi. Permukaan tetap netral (*matte obsidian graphite*), sementara warna hanya muncul untuk menandai fokus aktif (**Signal Amber**), arah/profit (**Jade**), risiko/veto (**Vermilion**), atau pemisah garis teknikal (**Ice Steel**).
3. **Typography-First Information Density:**  
   Hierarki dibangun lewat ketepatan ukuran huruf, bobot, spasi huruf (*tracking*), dan keselarasan angka tabular (`tabular-nums`), sehingga data padat tetap terasa tenang dan lapang.
4. **Zero-Hallucination UI Contract:**  
   Setiap angka, grafik, bar indikator, dan status di layar **wajib berasal dari respons REST/WebSocket nyata**. Dilarang keras menampilkan angka simulasi palsu, *placeholder chart*, atau metrik dekoratif tanpa sumber backend.

---

## 2. Kontrak Anti-Slop (Aturan Larangan Mutlak)

Setiap perubahan UI wajib mematuhi larangan berikut agar tampilan tidak pernah kembali menjadi *generic AI dashboard slop*:

| Dilarang (Anti-Pattern) | Wajib Digunakan (Standar Octaviq) |
| :--- | :--- |
| Latar gelap kebiruan generik (`#0f172a`, `#0c1017`, `#121722`) | **Pure Neutral Obsidian Graphite** (`#08090B`, `#0D0E12`, `#13151B`, `#191C24`) tanpa bias biru/ungu. |
| Kotak membulat di dalam kotak membulat (`border-radius: 10px–16px` + `gap: 14px`) | **Flush Architectural Panes** (`border-radius: 0`) dengan pembatas `1px solid #1C1E24`. |
| Bayangan lembut besar (`box-shadow: 0 8px 24px ...`) pada panel statis | Kedalaman dibangun murni lewat **tangga luminansi permukaan + hairline 1px**. Bayangan hanya untuk elemen mengambang (`modal`, `toast`). |
| Gradien AI neon (ungu/cyan/biru-hijau pelangi) pada tombol, header, atau progress bar | Warna solid terkalibrasi atau strip semantik datar. |
| Ikon "AI Sparkle" (bintang 4 sudut) & emoji OS mentah (`🚀`, `🔥`, `⚡`, `📊`) | Ikon vektor **SVG stroke 1.6px–1.8px** yang netral & teknis (terminal, radar, slider, shield, waveform). |
| Badge pil membulat penuh (`border-radius: 999px`) di mana-mana | **Precision Stamps** (`border-radius: 2px–3px`, uppercase monospace) & **Square Status LEDs** (`5px × 5px`). |
| Toolbar chart terpecah jadi 2 baris acak pada desktop (`>= 1280px`) | Toolbar chart wajib **1 baris rapat (`42px`)** tanpa *wrapping* pada layar desktop. |
| `window.confirm()` / `window.alert()` bawaan browser | Modal konfirmasi kustom (`#confirmModal`) dan toast terminal (`#toastContainer`). |

---

## 3. Sistem Warna & Token Semantik

Semua warna **wajib** memakai CSS custom properties pada `:root`. Dilarang melakukan *hardcode* warna acak di luar token berikut (kecuali konfigurasi canvas JavaScript yang harus sinkron 1:1 dengan token di bawah):

### 3.1 Tangga Permukaan (*Matte Obsidian Graphite*)
| Token | Hex | Peran |
| :--- | :--- | :--- |
| `--bg-void` | `#08090B` | Kanvas dasar, celah struktur, track bar cekung |
| `--bg-pane` | `#0D0E12` | Permukaan panel utama, kanvas TradingView chart |
| `--bg-surface` | `#13151B` | Header pane, header tabel, latar input & tombol sekunder |
| `--bg-elevated` | `#191C24` | Hover baris, kontrol aktif, modal, toast |
| `--border-hairline` | `#1C1E24` | Pembatas struktural `1px` antar pane dan baris tabel |
| `--border-strong` | `#2C303A` | Batas kontrol interaktif (input, select, tombol outline) |

### 3.2 Hierarki Tinta (*Neutral Ink*)
| Token | Hex | Peran |
| :--- | :--- | :--- |
| `--ink-primary` | `#F2F3F5` | Nilai KPI utama, harga live, judul aktif |
| `--ink-secondary` | `#B2B7C4` | Teks isi, alasan AI, nama instrumen, label aktif |
| `--ink-muted` | `#6A7080` | Micro-caps header, metadata, sumbu chart, placeholder |

### 3.3 Aksen Merek & Sinyal Pasar
| Token | Hex | Soft Tint | Border Tint | Peran Ketat |
| :--- | :--- | :--- | :--- | :--- |
| `--accent` (**Signal Amber**) | `#E5A93C` | `rgba(229, 169, 60, 0.11)` | `rgba(229, 169, 60, 0.34)` | Identitas Octaviq, indikator tab aktif (`2px`), fokus input, EMA50, mode fallback/peringatan moderat. Maksimal ~8% area layar. |
| `--pos` (**Jade**) | `#16C784` | `rgba(22, 199, 132, 0.10)` | `rgba(22, 199, 132, 0.30)` | Profit, candle naik, sinyal BUY, status LIVE/HEALTHY, tombol Start Bot. |
| `--neg` (**Vermilion**) | `#EA4359` | `rgba(234, 67, 89, 0.10)` | `rgba(234, 67, 89, 0.32)` | Loss, candle turun, sinyal SELL/VETO, Kill-Switch, risiko/drift tinggi. |
| `--tech` (**Ice Steel**) | `#5B9BF8` | `rgba(91, 155, 248, 0.10)` | `rgba(91, 155, 248, 0.30)` | Khusus indikator sekunder (garis `EMA21`, bar bobot `LightGBM`, mode `PAPER LOCAL`). Tidak boleh dipakai sebagai warna dekoratif umum. |

---

## 4. Sistem Tipografi & Angka Tabular

Octaviq memakai pasangan optik **2 keluarga font** yang dirancang bersama untuk antarmuka finansial dan sains:
- **UI & Prosa:** `'IBM Plex Sans', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif`
- **Angka, Kode, Label Teknis:** `'IBM Plex Mono', 'Cascadia Code', Consolas, monospace`

### Skala Tipografi Resmi
| Peran | Font | Ukuran | Bobot | Tracking / Transform |
| :--- | :--- | :--- | :--- | :--- |
| KPI Hero Figure | IBM Plex Mono | `20px` | `600` | `-0.025em`, `tabular-nums` |
| Live Price Header | IBM Plex Mono | `16px` | `600` | `-0.02em`, `tabular-nums` |
| Workspace View Title | IBM Plex Sans | `14.5px` | `600` | `-0.01em` |
| Pane Header / Table Title | IBM Plex Mono | `10.5px` | `600` | `0.10em`, `uppercase` |
| Body / AI Reasoning | IBM Plex Sans | `12.5px` | `400` | `line-height: 1.5` |
| Table Cell / Control | IBM Plex Sans / Mono | `12px` | `400–500` | Angka wajib `.mono.num` |
| Micro-Label / Axis / Stamp | IBM Plex Mono | `10px` | `600` | `0.08em`, `uppercase` |

### Aturan Numerik Wajib
1. Setiap angka yang berubah secara dinamis (harga, PnL, %, AUC, Sharpe, drawdown, timestamp, qty) **wajib** memiliki kelas `.mono` (`font-variant-numeric: tabular-nums`) agar kolom tidak bergeser (*jitter*) saat pembaruan WebSocket.
2. Semua kolom angka pada tabel wajib rata kanan (`.num`), baik pada `<th>` maupun `<td>`.
3. Nilai profit positif selalu menyertakan tanda `+` (`+$124.50`, `+1.84%`). Nilai drawdown selalu menyertakan tanda `-` (`-4.02%`).

---

## 5. Arsitektur Tata Letak & Grid Spasial

### 5.1 Geometri App-Shell
- **Grid Utama Desktop:** `224px` fixed-sticky Left Rail + `minmax(0, 1fr)` Main Workspace.
- **Keselarasan Horizontal Header:** Tinggi `.sidebar-brand` (`50px`) **wajib identik** dengan tinggi `.command-bar` (`50px`) sehingga garis *hairline* horizontal menyambung lurus tanpa patahan dari kiri ke kanan layar.
- **Account Telemetry Ribbon:** Pita penuh 5 kolom (`grid-template-columns: repeat(5, minmax(0, 1fr))`) di bawah Command Bar pada Tab Live, dibatasi `1px solid var(--border-hairline)` tanpa *margin* melayang.
- **Live Split Deck:** `minmax(0, 1fr)` Execution Canvas (Chart + 4×2 Telemetry Matrix + Blotter Tables) di kiri dan `388px` Intelligence Rail (AI Audit Feed + Equity Curve + Market Wire) di kanan, dipisahkan 1 garis vertikal `1px`.

### 5.2 Skala Spasi & Sudut
- **Basis Spasi:** Kelipatan `4px` (`4, 8, 12, 16, 20px`).
- **Radius Sudut Ketat:**
  - `0px`: Seluruh pane struktural, pita KPI, pembatas tabel, header bar.
  - `2px–3px`: Tombol, input, select, stamps, segmented controls, progress track.
  - `4px`: Modal konfirmasi & toast notifikasi.

### 5.3 Breakpoint Responsif
- `<= 1220px`: Split kanan-kiri pada Live Deck beralih menjadi 1 kolom vertikal; sidebar tetap di kiri hingga `<= 1024px`.
- `<= 1024px`: App-shell beralih menjadi 1 kolom (sidebar menjadi top navigation bar ringkas); KPI Ribbon menjadi 2–3 kolom; Settings grid menjadi 1 kolom.
- `<= 680px`: Telemetry Matrix 4×2 menjadi 2×4; tombol perintah menumpuk rapi tanpa *horizontal overflow*.

---

## 6. Tata Bahasa Komponen (*Component Grammar*)

### 6.1 Tombol (*Button Hierarchy*)
Tinggi standar: `30px` (`btn-sm`: `26px`). Radius `3px`.
- **Primary Action (`.btn-primary`):** Solid `--pos` (`#16C784`) dengan teks gelap `#04140D`. Hanya untuk aksi eksekusi utama per konteks (*Start Bot*, *Run Backtest*, *Save Settings*).
- **Secondary Action (`.btn-secondary`):** Permukaan `--bg-surface` dengan border `--border-strong`. Untuk aksi operasional reguler (*Run Cycle*, ekspor CSV).
- **Accent / Precision Action (`.btn-accent`):** Border `--accent-border`, tinta `--accent`, latar `--accent-soft`. Untuk aksi analitik/validasi khusus (*Validate AI*, *Apply Best Params*, *Retrain All*).
- **Danger Outline / Solid (`.btn-danger-outline` / `.btn-danger`):** Khusus *Kill-Switch*, *Close Position*, dan *Reset Account*.
- **Ghost Icon Button (`.btn-ghost`):** Transparan dengan border halus untuk tombol sekunder ringan (*Refresh*).

### 6.2 Stamps & LED Status
- **Precision Stamp (`.stamp`):** Persegi tajam (`border-radius: 2px`), `IBM Plex Mono`, `10px`, uppercase, `padding: 2px 6px`, `1px` border semantik. Digunakan untuk `BUY`, `SELL`, `VETO`, `APPROVE`, `SIDEWAYS`, `PAPER`, `TESTNET`.
- **Hardware LED (`.led`):** Kotak kecil `5px × 5px` (`border-radius: 1px`). Berdenyut lembut *hanya* pada koneksi aktif `STREAM: LIVE`.

### 6.3 Navigasi & Sub-Tab
- **Sidebar Nav Item (`.tab-btn`):** Penanda aktif berupa garis vertikal kiri `2px solid var(--accent)` + latar `--bg-surface` + tinta `--ink-primary`. Keycap pintasan (`1`–`5`) rata kanan dengan `IBM Plex Mono 10px`.
- **Underline Tabs (`.subtab-btn` & `.tf-pill`):** Penanda aktif berupa garis bawah `2px solid var(--accent)` yang menyatu tepat di atas garis *hairline* kontainer.

### 6.4 Formulir & Mechanical Switch
- Input/Select: tinggi `32px`, latar `--bg-void` atau `--bg-surface`, border `1px solid var(--border-strong)`, fokus `border-color: var(--accent)` tanpa *glow* berlebihan.
- Mechanical Toggle (`.switch-input`): Track persegi tajam (`32px × 16px`, `border-radius: 2px`) dengan tuas geser kotak (`10px × 10px`, `border-radius: 1px`). Saat aktif: track `--pos-soft`, border `--pos-border`, tuas `--pos`.

### 6.5 Tabel Data Institusional (`.data-table`)
- Header strip: latar `--bg-surface`, teks `--ink-muted`, `IBM Plex Mono 10px uppercase`, `border-bottom: 1px solid var(--border-strong)`.
- Baris: tinggi padat (`8px 12px`), pembatas `1px solid var(--border-hairline)`, hover `#14161D`.
- Empty state: teks singkat yang langsung menjelaskan langkah berikutnya.

### 6.6 Grafik TradingView Lightweight Charts
- Background: `#0D0E12` (menyatu 100% dengan `--bg-pane`, tanpa border kotak dalam).
- Gridlines: `#161820`.
- Text / Axis: `#6A7080`, `IBM Plex Mono 10.5px`.
- Candle Up/Down: `#16C784` / `#EA4359` tanpa border candle.
- Volume Histogram: `rgba(22, 199, 132, 0.22)` / `rgba(234, 67, 89, 0.22)`, skala 18% bawah (`scaleMargins: { top: 0.82, bottom: 0 }`), dan **WAJIB** menyetel `lastValueVisible: false` serta `priceLineVisible: false` agar label volume tidak pernah menabrak sumbu harga!
- Garis EMA: `EMA21` (`#5B9BF8`, 1.5px), `EMA50` (`#E5A93C`, 1.5px), keduanya `lastValueVisible: false, priceLineVisible: false`.

### 6.7 Live Kinetic Sentinel (`Octaviq Sentinel MK-VIII`) & Disiplin Gerakan
- **Full-Viewport Overlay Non-Blocking (`pointer-events: none`):** Kanvas `#sentinelRoamCanvas` merender transparan penuh (`100vw × 100vh`) pada `z-index: 60` di atas antarmuka sehingga automaton laba-laba dapat berpatroli di batas struktural dan *negative space* tanpa menghalangi klik tombol/tabel, sementara panel kontrol & tape real-time (`00 // OCTAVIQ SENTINEL`) berada flush di puncak Right Intelligence Rail.
- **Anti-Blocking & Hover Fade Intelligence:** Automaton memilih *negative-space waypoints* (sudut grid chart, rel vertikal kanan, tepi watchlist), dapat dipanggil ke koordinat tertentu lewat `dblclick`, meredup halus (`opacity ≈ 0.24`) saat kursor berada di dekat sentinel atau di atas `#mainChart`, `.data-table`, `form`, dan modal, serta membalik arah *callout pill* ke bawah bila dekat KPI atas (`y < 145px`).
- **Aturan Stabilitas Renderer:** Ukuran kanvas hanya boleh disinkronkan lewat `window.innerWidth`/`window.innerHeight` dengan clamp DPR (`1..2`) pada event `window.resize` (dilarang keras memasang `ResizeObserver` langsung pada `<canvas>` agar tidak pernah memicu loop realokasi buffer/crash Chrome), dan loop `requestAnimationFrame` jeda otomatis saat `document.hidden === true`.
- **Materialitas & Kinematika Berbasis State Nyata (Zero Fake Telemetry):**
  - Automaton laba-laba 8-kaki bi-metalik (*Obsidian × Brushed Titanium*, 2-link analytical Inverse Kinematics + femur *armor polygon* + patella *3-ring servo bearing* + *bilateral cheek plates* + 6 optik pelacak arah + abdomen *chevron* 3-lapis dengan *Tourbillon Tick Reactor*) beroperasi 100% mengikuti state backend & tick WebSocket nyata:
    - `STANDBY`: berpatroli tenang di perimeter dashboard dengan tag HUD jujur (`STANDBY`).
    - `PATROL`: berpatroli aktif dengan mikro-HUD real-time simbol + harga pasar nyata saat `bot_running = true`.
    - `SCANNING` / `AI_VALIDATING`: mempercepat langkah dengan retikel optik *Signal Amber* / *Ice Steel* saat `bot_activity` atau analisis Gemini berjalan.
    - `EXECUTING`: lonjakan ke tabel posisi + gelombang riak `Jade` (profit/buy) atau `Vermilion` (short/SL) saat eksekusi order/fill.
    - `LOCKDOWN`: merapat protektif dengan optik *Vermilion* penuh saat `Kill-Switch` aktif.
- **Anti-Noise & Aksesibilitas:** Operator dapat menonaktifkan roaming kapan saja via tombol `ROAM: ON/OFF`, `prefers-reduced-motion: reduce` dipatuhi penuh, fokus keyboard `:focus-visible` memakai `#E5A93C`, kolom `AKSI` Open Positions bersifat *sticky* (`.col-sticky-action`), dan `OctaviqAudio` selalu dalam kondisi **OFF secara default**.

---

## 7. Integritas Data & Aturan Real-Time

1. **Watchlist Hydration:** Saat aplikasi dimuat (`boot()`), seluruh simbol watchlist wajib dihidrasi harga & perubahan periodenya secara paralel dari `/api/market` sehingga tidak ada baris mati (`--`) pada sidebar.
2. **Transparansi Fallback:** Jika `GEMINI_API_KEY` belum terpasang, status wajib jujur menampilkan `HEURISTIC` (amber), bukan `LIVE`.
3. **Sinkronisasi Multi-Tab:** Perubahan watchlist atau parameter dari *Optimizer* / *Configuration* wajib menyinkronkan dropdown simbol dan sidebar watchlist secara otomatis tanpa reload halaman.

---

## 8. Daftar Periksa Konsistensi Sebelum Rilis (Pre-Merge UI QA)

Sebelum perubahan UI dianggap selesai, verifikasi seluruh poin berikut:
- [ ] Tidak ada warna baru di luar token `:root` pada `styles.css`.
- [ ] Tidak ada emoji OS mentah, ikon AI sparkle, atau gradien pelangi.
- [ ] Tidak ada card-in-card dengan sudut membulat besar (`> 4px`) atau drop shadow pada panel statis.
- [ ] Garis header sidebar (`50px`) dan command bar (`50px`) sejajar tepat 1 piksel.
- [ ] Toolbar chart tetap 1 baris di lebar `1440px` dan `1280px`.
- [ ] Label sumbu harga chart bersih (tidak bertabrakan dengan nilai volume).
- [ ] Seluruh simbol pada Watchlist terisi harga nyata setelah `boot()`.
- [ ] `node --check web/static/sentinel.js` dan `node --check web/static/app.js` lulus tanpa galat.
- [ ] Seluruh formulir (`#backtestForm`, `#portfolioForm`, `#settingsForm`) lulus `checkValidity() == true` pada nilai default.
- [ ] Kolom `AKSI` Open Positions tetap terlihat tanpa terpotong di lebar `1280px` & `1440px`.
- [ ] Seluruh test suite backend (`pytest -v`) lulus 100% (termasuk pengecekan `"Octaviq Quant Terminal"` pada `GET /`).
- [ ] Screenshot headless Chrome (`1440×960` dan `1280×800`) pada tab utama & konfigurasi diperiksa secara visual sebelum dilaporkan selesai.

---

## 9. Penambahan Komponen v7.0 – v7.1 (Quant Scanner, Guard, Smart Maker & Sentinel MK-VIII)

1. **Dynamic Coin Scanner Table (`#scannerResultWrap`)**: Menggunakan `--bg-void` dengan batas luar `1px solid var(--border-hairline)`, header `IBM Plex Mono 10px`, dan pewarnaan status hanya memakai `stamp-pos` (`BULLISH`), `stamp-neg` (`BEARISH`), dan `stamp-muted` (`NEUTRAL`).
2. **Correlation Guard & Smart Maker Controls**: Menambahkan opsi `SMART_MAKER` di `03 // EXECUTION BROKER` bersama tombol *Preset 2-Way Futures*, serta input `MAX PAIR CORRELATION` dan `MAX PORTFOLIO HEAT (%)` di `06 // RISK GUARDRAILS` tanpa mengubah grid hairline `settings-matrix`.
3. **Telegram 2-Way Remote Control Badge (`#tgBotStatusBadge`)**: Ditempatkan inline di header `04 // TELEGRAM & DISCORD ALERTS` dengan status jujur (`2-WAY LIVE`, `2-WAY READY`, atau `2-WAY OFF`).
4. **Sticky Action Column (`.col-sticky-action`) & Settings Dirty Strip (`.settings-strip-sticky`)**: Menjaga akses tombol `Close` pada tabel posisi dan `Save All Configuration` pada tab Settings selalu dapat diakses tanpa pergeseran tata letak.
5. **Cache-Busting `?v=7.1`**: Seluruh aset statis (`/static/styles.css?v=7.1`, `/static/sentinel.js?v=7.1`, `/static/app.js?v=7.1`) wajib selaras dengan header server `Cache-Control: no-cache, must-revalidate`.
