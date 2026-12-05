# İkinci hedef: ayrı LGPL FFmpeg yapısı — plan (taslak)

**Durum: onaylandı (05.12.2026, ASSMA K458).** Workflow yazılıyor; ilk koşu kullanıcıyla birlikte yapılacak.
**Kaynak kararlar (ASSMA reposu):** K243 (kodlayıcılar ayrı LGPL FFmpeg yapısında, ayrı süreçte; H.264 = Media
Foundation), K446 (waveform SE ile kare kare aynı yerde: `aresample=async=1:first_pts=0`), K438 (peak önbelleği,
spektrogram), K453 (Audio Extract: işaretli kanallar → WAV), K441 (ses karşılaştırma / Stem Subtract).

## 1. Ne için
| İş | FFmpeg'den ne lazım | Karar |
|---|---|---|
| Waveform (peak) ve spektrogram | sesi çözüp ham PCM olarak boruya (pipe) vermek; zaman düzeltmesi `aresample=async=1:first_pts=0` | K438, K446 |
| Audio Extract | seçili kanalları ayırıp WAV yazmak (PCM ise bit bit kopya) | K453 |
| Ses karşılaştırma / Stem Subtract | iki kaynağı çözüp aynı zaman çizgisine getirmek | K441 |
| Proxy (sonra) | video H.264'e **Media Foundation** ile (`h264_mf`), ses PCM ya da AAC (`aac_mf`) | K243 |

libmpv bu işleri yapamaz: oynatıcıdır, dosyaya yazmaz; çözdüğü örnekleri dışarı vermez.

## 2. Biçim: `ffmpeg.exe` + `ffprobe.exe`, paylaşılan DLL'lerle, ayrı klasörde
- ASSMA bunları **ayrı süreç** olarak çalıştırır (K243): çökerse ASSMA düşmez, iş iptal edilebilir, ilerleme okunur.
  ASSMA'ya bağlanmaz (link yok).
- **Paylaşılan (shared) yapı:** `avcodec-*.dll`, `avformat-*.dll`, `avfilter-*.dll`, `swresample-*.dll`, … + iki küçük
  exe. Neden statik değil:
  1. `ffmpeg.exe` ile `ffprobe.exe` aynı DLL'leri kullanır — iki kat yer tutmaz.
  2. LGPL'nin 'kullanıcı kütüphaneyi değiştirebilmeli' koşulu en doğrudan böyle karşılanır (DLL değiştirilir).
- Paket içinde kendi klasörü: `tools/ffmpeg/`. libmpv-2.dll FFmpeg'i kendi içinde (statik) taşıdığı için ad çakışması yok.
- `ffprobe`: akışların kanal düzeni ve etiketleri için JSON çıktı (K453'teki kanal listesi); `ffmpeg`'in ekran
  yazısını ayrıştırmak kırılgan olurdu.

## 3. Yapım: libmpv ile **aynı FFmpeg, aynı araç zinciri**
- Aynı imaj (sabit digest, bizim kopyamız) ve `pins.lock`'taki aynı FFmpeg commit'i (`4b0fad0c…`).
  **Neden önemli:** waveform'u çizen çözücü ile oynatan çözücü aynı kod olmalı — sesin hangi örnekten başladığı, gecikme
  (priming / delay) ve boşluk davranışı ikisinde aynı olsun. K446'nın 'kare kare aynı' ölçütünün temeli bu.
- Yapılandırma: imajın `FF_CONFIGURE` değeri, S2'deki gibi `tools/ff_profile.py` ile dönüştürülür (yeni profil
  **`tool`**):
  - **Çözücüler, demuxer'lar, ses filtreleri:** S2 ile aynı (oynatıcıyla aynı listeler — denetlenir).
  - **Kodlayıcılar:** hepsi kapalı, yalnız izin listesi açık:
    `pcm_s16le, pcm_s24le, pcm_s32le, pcm_f32le` (WAV / boru), `h264_mf`, `aac_mf` (Media Foundation: kodlayıcıyı
    Windows taşır, lisansı Microsoft'ta — bizim yapıda patent sorusu taşıyan kodlayıcı yok).
  - **Muxer'lar:** yalnız `wav`, `w64` (4 GB üstü), `pcm_f32le` / `pcm_s16le` (boru; `-f f32le` / `-f s16le`), `mp4`, `mov` (proxy).
  - **Protokoller:** yalnız `file`, `pipe` (ağ yok).
  - **Programlar:** `ffmpeg`, `ffprobe`; `ffplay` yok.
  - **Dış kütüphaneler:** S2'de çıkarılanlar burada da yok (libssh, LAME, TwoLAME, GME, Chromaprint, aribb24, soxr,
    GMP, SRT, ZeroMQ …); yalnız kodlayıcı olan dış kütüphaneler (x264 zaten yok; vpx / aom / svt-av1 / rav1e / kvazaar /
    vvenc / openh264 / opus / vorbis / theora / webp kodlayıcı tarafları) kapalı.
- `--disable-gpl` / `--disable-nonfree` (CONFIG_GPL 0, CONFIG_NONFREE 0), `--disable-network`.

## 4. Denetimler (biri kırmızıysa yayın çıkmaz) — libmpv'dekilerin aynısı, artı ikisi
1. **Lisans kapısı** (`tools/ffmpeg_inventory.py`; `inventory.py` meson'a özgü olduğu için ayrı betik, aynı yöntem: map
   dosyası + `licences.tsv`, artı çalışma zamanı içe aktarımları): exe'lerin ve DLL'lerin bağlandığı her kütüphane `licences.tsv`'de; GPL,
   nonfree, bilinmeyen = dur.
2. **Bileşen listeleri** (`tools/ff_components.py`): kodlayıcılar **tam olarak** izin listesi; protokoller yalnız
   yerel; çözücü / demuxer / filtre listeleri S2 yayınıyla aynı.
3. **Çözme eşitliği (yeni, K446 için; `tools/parity_test.py`, ilk koşularda bilgi amaçlı, `strict_parity` ile kapı):** aynı test dosyalarını `ffmpeg.exe` ile ve libmpv (`decode_probe.c`) ile çöz;
   ham PCM örneklerinin SHA-256'sı ve **ilk örneğin zamanı** aynı olmalı. Waveform ile oynatmanın aynı yerde olmasının
   kanıtı.
4. **Zaman testi (yeni, K446):** kendi yaptığımız tık dosyaları (`tools/make_timing_media.sh`, `tools/timing_test.py`; libmpv iş akışı
   değişmesin diye ayrı betik; flaş gerekmedi, video zamanı çözme eşitliğinde): başta ve
   ortada ses boşluğu olan, tıkın zamanı bilinen dosyalar. `aresample=async=1:first_pts=0` ile çıkan PCM'de tık tam
   beklenen örnekte olmalı (± 1 örnek). SE issue #15385'teki 0,7 sn kayma burada yakalanır.
5. **Media Foundation:** Wine'da MF yok — `h264_mf` / `aac_mf` yalnız *derlendi mi* diye denetlenir (listede var mı);
   gerçek kodlama ASSMA'nın Windows CI'ında (`windows-latest`) kısa bir dosyayla denenir.
6. **Karşılaştırma raporu** (`compare_builds.py`): S2 yayınıyla FFmpeg yapılandırma farkı, bileşen sayıları.

## 5. Yayın içeriği
- `ffmpeg-lgpl-…zip`: `ffmpeg.exe`, `ffprobe.exe`, DLL'ler, `LICENSE.LGPL`, `MANIFEST.json`, `INVENTORY.md`,
  `PROFILE-CHECKS.md`, `DECODE-TEST.md`, `TIMING-TEST.md`, `licences/`.
- Kaynaklar: FFmpeg (aynı commit) + bağlanan her LGPL kütüphanenin kaynağı — K274 gereği dağıtım paketinde
  `licenses/ffmpeg/sources/` altında (libmpv'ninkiyle aynı yöntem; çoğu kütüphane zaten libmpv kaynaklarında var,
  paket üreticisi aynı dosyayı iki kez koymaz).
- `SHA256SUMS.txt`.

## 6. ASSMA tarafı (bu repoda değil)
- `Assma.Media`: `FfmpegRunner` — süreç başlatma, iptal, ilerleme, hata metni; ilk kullanıcı peak üretici (K438).
- Paketleme: `tools/ffmpeg/` + kaynaklar; `Lisans_Plani.md` güncellenir; dağıtım ve test paketleri.

## 7. Açık noktalar
- **Boyut tahmini** (doğrulanmadı): paylaşılan DLL'ler ~70–100 MB (çözücüler ve dış çözücü kütüphaneleri büyük).
  İlk koşu gerçek sayıyı verir; büyükse AV1 / VVC gibi yayıncılıkta kullanılmayan dış çözücüler tartışılır (oynatıcıyla
  aynı olma ilkesine karşı tartılarak).
- **Windows'un 'N' sürümleri:** Media Foundation kodlayıcıları yok — proxy / AAC orada çalışmaz, program nedenini
  söyler. WAV, waveform, spektrogram MF'ye bağlı değil, her yerde çalışır.
- **Sıra:** önce waveform ve WAV için gerekenler (PCM yolu); `h264_mf` / `aac_mf` aynı yapıda derlenir ama ASSMA'da
  proxy işi geldiğinde kullanılır.

## 8. Uygulama (05.12.2026)
- İş akışı: `.github/workflows/build-ffmpeg-tool.yml` (build → image-sources, test-media → test → release).
- Betikler: `tools/build_ffmpeg_tool.sh`, `tools/ff_profile.py` (`tool`), `tools/tool_components.py`,
  `tools/ffmpeg_inventory.py`, `tools/make_timing_media.sh`, `tools/timing_test.py`, `tools/parity_test.py`.
- Zaman testi yerelde (Linux ffmpeg ile) 7/7 geçti: WAV, MOV, 0,5 sn geç başlayan MOV / MKV, AAC, ortasında 0,5 sn
  boşluk olan MKV — tık beklenen örnekte.
