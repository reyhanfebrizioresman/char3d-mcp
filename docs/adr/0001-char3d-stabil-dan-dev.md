# ADR-0001 — Pisahkan char3d produksi (Seno) dan char3d-dev

- Tanggal: 2026-12-01
- Status: Diterima (lampu hijau Boss, room SHIRO CORP)
- Pemilik: ATLAS (CTO)

## Konteks
- Fase "poles realisme" akan mengubah engine char3d.
- Proyek jangan-keluar-malam (Mas Seno) memakai char3d. Sebelum keputusan ini, pendaftaran
  global di Claude, Codex dan Antigravity menunjuk ke checkout utama
  `~/projects/char3d-engine`. Folder itu terus berganti branch, jadi perubahan engine
  langsung terpakai di produksi Seno.
- MCP char3d tersambung ke port 9876 (atau `CHAR3D_PORT`) dan memakai Blender mana pun
  yang sudah hidup di port itu, apa pun foldernya. Dua nama MCP tanpa port terpisah bisa
  diam-diam memakai engine yang salah.

## Keputusan
1. Arti "serealistis mungkin": hanya untuk jalur manusia realistis
   (`create_realistic_human`, material, Cycles). Seno tetap stylized sesuai brief.
   Perbaikan umum (cahaya, render, rig, deformasi) boleh menguntungkan Seno, tetapi
   tampilannya tidak ikut berubah jadi realistis.
2. Dua versi engine dengan nama, folder, port dan workspace sendiri:

   | Nama MCP | Folder | Kode | CHAR3D_PORT | CHAR3D_WORKSPACE |
   |---|---|---|---|---|
   | `char3d` (produksi Seno) | `~/projects/char3d-stable` | detached di `4bd5a23` (tag lokal `seno-prod-4bd5a23`) | 9876 | `~/projects/char3d-stable/output` |
   | `char3d-dev` | `~/projects/char3d-dev` | branch `dev/realism-polish` dari `main` (`95f1ddd`) | 9877 | `~/projects/char3d-dev/output` |

   Diterapkan di `~/.claude.json` (user scope), `~/.codex/config.toml`,
   `~/.gemini/config/mcp_config.json` (lewat `agy mcp`), dan `.mcp.json` proyek
   jangan-keluar-malam.
3. Batas Colab untuk fase poles: maksimal 5 compute unit per putaran eksperimen, total 20.
   Render video tetap minta izin Boss bila perkiraannya di atas 10 unit.

## Aturan turunan
- Semua kerja engine di `char3d-dev` (atau worktree turunan `main`), tidak pernah di
  `char3d-stable`.
- `char3d-stable` pindah versi hanya dengan persetujuan Boss setelah audit PRISM dan tidak
  ada regresi pada render acuan stylized Seno. Caranya: `git -C ~/projects/char3d-stable
  checkout --detach <commit>`, lalu catat di ADR baru.
- Perbaikan realisme masuk sebagai opsi atau preset yang punya nomor versi. Default dan
  jalur stylized/toon tidak diubah.
- Model dan aset bersama tetap di `~/.local/share/char3d` (dipakai kedua versi).

## Verifikasi (2026-12-01)
- `engine_status` dari `char3d` dan `char3d-dev` di Claude, Codex dan agy melaporkan
  workspace berbeda (stable/output vs dev/output).
- Port dibuktikan dari proses: `char3d-dev` menyalakan Blender dengan
  `char3d-dev/engine/bootstrap.py --port 9877`. Port 9876 saat verifikasi dipegang Blender
  milik sesi MUSE yang dijalankan dari checkout lama `char3d-engine`, yang ada di commit
  yang sama (`4bd5a23`). Sesi berikutnya akan menyalakan Blender dari `char3d-stable`.
- Catatan: kolom `workspace` di `engine_status` berasal dari konfigurasi klien, bukan dari
  engine yang sedang hidup, jadi tidak membuktikan kode mana yang jalan. Backlog dev:
  `ping` sebaiknya melaporkan folder engine dan port.

## Implementasi di cabang item 16 (2026-12-01)
- Untuk MCP tanpa `CHAR3D_PORT`, Blender mengikat loopback pada port 0; OS memilih
  port saat bind. MCP menerima pemberitahuan setelah listen dan memeriksa identitas
  Blender pada koneksi yang akan membawa perintah. Workspace privat dibuat dalam
  `CHAR3D_WORKSPACE/sessions/` (induk default `output/`). Inisialisasi MCP dan
  daftar alat tersedia tanpa Blender. Perintah pertama yang memerlukan Blender
  memulai engine.
- Satu proses penjaga menunggu EOF pada pipe milik MCP dan mematikan serta menuai
  proses Blender anaknya, termasuk bila MCP mendapat SIGKILL sebelum bootstrap siap.
  Dengan port eksplisit, klien tetap bisa menumpang dan hanya pemilik mengakhiri
  Blender saat keluar normal. Pemetaan produksi/dev pada keputusan di atas tetap berlaku.
- `ping` dan `engine_status` melaporkan `engine_root` (folder checkout pada tabel),
  `engine_dir` (folder modul engine), `workspace`, `pid`, `instance_id` dan `port`.
  Hasil lokal: `tests/test_session_isolation.py` pada Linux, Blender 5.2.4 LTS.
  Bukti ini berasal dari worktree dan fixture terisolasi; review ATLAS, QA SENTINEL
  dan keputusan hosting masih terpisah.
- Untuk pustaka bersama milik satu proyek, atur `CHAR3D_PROJECTS_DIR` dan/atau
  `CHAR3D_EXPORTS_DIR` pada sesi yang bersangkutan. Scene tetap dimulai kosong.
  Impor dan render tetap privat. Kebijakan penyimpanan dan retensi log tersedia
  di bagian pengaturan README.

### Aktivasi saat diadopsi di dev

1. Pada pendaftaran `char3d-dev` di setiap klien yang akan memakai isolasi,
   hapus variabel `CHAR3D_PORT` (termasuk nilai `9877`). Periksa juga lingkungan
   yang diwarisi proses klien. Variabel ini harus absen saat MCP dimulai.
2. Periksa file yang dibaca `run_mcp.sh` melalui `CHAR3D_ENV_FILE` atau lokasi
   default `~/.config/char3d/env`. Pastikan file untuk dev tidak menyetel kembali
   `CHAR3D_PORT`. Jika file lama dipakai juga oleh produksi, pilih file terpisah
   untuk dev. Pertahankan port eksplisit `9876` dan workspace produksi Seno.
3. Mulai dua proses MCP dev baru. Bandingkan `engine_status` keduanya. Keduanya
   harus menunjukkan `engine_root` checkout dev yang diadopsi serta memiliki
   nilai `port`, `pid`, `instance_id` dan `workspace` yang berbeda. Proyek lama
   tetap berada di workspace asal dan dapat dibuka dengan path absolut.

## Cara membatalkan
Cadangan konfigurasi: `~/.claude.json.bak-char3d-20261201`,
`~/.codex/config.toml.bak-char3d-20261201`. Untuk agy: `agy mcp remove`, lalu tambahkan
lagi. `.mcp.json` jangan-keluar-malam: lihat `git diff`.
