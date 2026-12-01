# Backlog char3d-dev

Daftar temuan yang belum dikerjakan. Belum ada yang dijadwalkan; NEXUS menetapkan prioritas dan pembagian tugas setelah Boss setuju. Perbaikan dilakukan di `char3d-dev` dengan tes regresi dan diverifikasi SENTINEL. `char3d-stable` tidak diubah (ADR 0001).

## Prasyarat hosting (char3d.achiera.com)
- [ ] **Isolasi engine per sesi.** Implementasi cabang item 16 lulus tes lokal Linux: dua MCP mendapat port, PID Blender dan workspace berbeda; adegan terpisah; EOF dan SIGKILL melepas listener. Restart membuat sesi baru. Port eksplisit tetap dapat dibagi. Menunggu review ATLAS dan PASS SENTINEL untuk hosting.
- [ ] **Identitas engine (ADR 0001).** Pada cabang item 16, tes lokal membandingkan `ping` listener dengan `engine_status`, executable/PID dan path bootstrap. Lokasi workspace peminjam yang berbeda tidak menimpa laporan engine. Menunggu verifikasi SENTINEL.
- [ ] Autentikasi socket per sesi sebelum menerima perintah, termasuk mutasi dan shutdown. Pemeriksaan identitas listener oleh MCP belum mengautentikasi pemanggil.
- [ ] Untuk hosting, batasi seluruh pohon proses per sesi beserta anggaran CPU, RAM, waktu dan disk, termasuk worker render turunannya.
- [ ] Tambahkan kontrol penerimaan hosting dengan batas dua engine aktif dan perilaku antre/tolak yang dapat diuji. Ketiga butir ini merupakan pekerjaan lanjutan.
- [ ] Untuk hosting, tambahkan retensi berbasis umur bagi folder sesi pensiun yang masih menyimpan `renders/` atau `imports/`. Usulan awal 7 hari dan dapat diatur lewat variabel lingkungan. Verifikasi kepemilikan folder dan gunakan lock sesi hidup (misalnya `flock`) sebelum menyapu agar sesi aktif selalu terlindungi.

## Bug dari produksi Mas Seno (MUSE, 2026-12-01, versi `4bd5a23`)
Bukti: `~/projects/jangan-keluar-malam/characters/seno/base/CATATAN-tahap1.md` (bagian "Kendala alat char3d"), file mentah `characters/seno/base/tahap1/seno-base-v1-raw.blend`, render `characters/seno/base/renders/tahap1-v1/`.
- [ ] **create_human: proporsi dan geometri cacat.** `create_human(style="stylized", gender="male", height=1.75, build=0.85, arm_angle=35)` menghasilkan 6,0 kepala; tabung leher menembus cangkang bahu (75 face saling tembus, 14 face terlipat >90° di leher, 4 di bahu) dan 3 vertex lepas (z 1,404 / 1,299 / 1,291). *Prioritas tinggi: memengaruhi semua tokoh.*
- [ ] **render_views: nama sisi terbalik.** `view="left"` memotret dari -X (sisi kanan tokoh yang menghadap -Y), `"right"` dari +X. *Prioritas tinggi: membuat review dan audit salah sisi.*
- [ ] **create_human hanya manekin:** tanpa jari, tanpa wajah, tanpa UV.
- [ ] **render_preview(objects=[...]) tidak memperbesar** ke objek yang dipilih; framing tetap seluruh tubuh.
- [ ] **Tidak ada alat edit vertex/sculpt**; penyesuaian proporsi harus lewat Blender headless.

## Lain-lain
- [ ] Commit `4bd5a23` (Higgsfield reference benchmark kit) hanya ada di char3d-stable, belum di `dev/realism-polish`. Pertimbangkan cherry-pick untuk mengukur kerja realisme.
