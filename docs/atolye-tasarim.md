# Heretic Studio — Uygulama Atölyesi (APK) Tasarımı

Tarih: 2026-11-29 · Durum: onay bekliyor

## 1. Amaç ve neden

Kullanıcı, Heretic Studio içinde Claude Code benzeri bir ortam istiyor: bir uygulamayı
tarif eder, yerel Qwen3-Coder-30B modeli işi **alt ajanlara bölerek** yazar, ortam
**derler** ve sonunda **çalışan bir Android APK** verir. Her adımın ilerlemesi ekranda görünür.
Öncelik: "tam" (gerçek, kurulabilir) APK.

## 2. Hedefler

1. Yeni **"Atölye"** sekmesi: tek bir metin kutusuna uygulama tarifi → "Oluştur".
2. Her proje `<Heretic klasörü>\Projeler\<ad>` altında, **önceden derlendiği doğrulanmış**
   bir Kotlin + Jetpack Compose şablonundan başlar.
3. **Yönetici** (bizim kodumuz) işi aşamalara böler ve her aşama için ayrı bir alt ajan
   (ayrı Goose oturumu) çalıştırır:
   1. **Planlayıcı** — tarifi 3–8 somut adıma böler (JSON plan).
   2. **Kodlayıcı** — her plan adımı için ayrı bir oturum; yalnızca proje klasöründeki
      dosyaları yazar/düzenler.
   3. **Derleyici** — model değil, bizim kodumuz: `gradlew assembleDebug` çalıştırır.
   4. **Düzeltici** — derleme hata verirse hata özetini alan yeni bir oturum; düzeltir,
      tekrar derlenir (en fazla 5 tur).
4. Sonuç ekranı: APK yolu, boyutu, "Klasörde göster", telefon bağlıysa **"Telefona yükle"**
   (`adb install -r`).
5. **İlerleme**: aşama listesi (✓ / ⏳ / ✗), genel yüzde, her aşamanın canlı günlüğü,
   geçen süre ve tahmini kalan süre; derleme turu "Deneme 2/5".
6. Aynı projeye sonradan **ek istek** verilebilir ("butonu maviye çevir") → yeni
   plan/kod/derleme döngüsü mevcut proje üzerinde.

## 3. Hedef olmayanlar (bu sürümde yok)

- Eklenti (MCP) ekleme arayüzü — sonraki sürüm (Goose zaten destekliyor; izin süzgeci
  tasarımı ayrıca yapılacak).
- Windows EXE, web, Python şablonları — sonraki sürüm (aynı Yönetici yapısına şablon eklemek).
- Release/imzalı APK, Play Store paketi (AAB). Bu sürüm **debug APK** üretir (telefona
  kurulabilir, dağıtıma değil).
- Emülatör yönetimi.
- Alt ajanların aynı anda çalışması (tek ekran kartı; sırayla).

## 4. Anti-hedefler

- Alt ajanların izin süzgecini (Bekçi) atlaması.
- Ajanın proje klasörü dışına yazması veya kabuk komutu çalıştırması.
- Bir hata yüzünden sonsuz derleme/düzeltme döngüsü.
- Kullanıcının sonuçta "derlendi" yazısı görüp elinde APK olmaması.

## 5. Kısıtlar ve bulgular (bu bilgisayarda doğrulandı)

- Android SDK: `%LOCALAPPDATA%\Android\Sdk` — platform `android-36`, build-tools `36.0.0`,
  platform-tools (adb), cmdline-tools/latest, lisans klasörü var.
- JDK: PATH'te yok; Android Studio'nun JBR'si var:
  `C:\Program Files\Android\Android Studio1\jbr` (OpenJDK 25.0.4). Gradle/AGP sürümleri
  buna uyumlu seçilmeli; uymazsa Temurin JDK 17/21 indirme yedeği.
- `~/.gradle/caches` mevcut (daha önce derleme yapılmış).
- Disk: 641 GB boş. İnternet ~1,4 MB/sn.
- Mevcut altyapı: `ajan.py` (Bekçi, AcpIstemci, AjanYoneticisi), `motor.py` (yerel
  llama-server), `sunucu.py` (uç noktalar, SSE, GPU kilidi, CSRF). Model 32k bağlam.

## 6. Yaklaşımlar

| Yol | Özet | Sonuç |
|---|---|---|
| **A. Kotlin + Compose şablonu + Yönetici** | Doğrulanmış şablon, alt ajanlar dosya yazar, derlemeyi bizim kodumuz yapar | **Seçildi** — tam yerel APK |
| B. Capacitor (HTML/JS sarma) | Model web kodu yazar | Hızlı ama "web gibi"; kullanıcı tam APK istedi |
| C. .NET MAUI | C# | Android tarafı ağır, yerel model için riskli |

Alt ajan yöntemi: Goose'un kendi alt ajanı (summon) Bekçi'yi atladığı için kapalı kalır;
**her alt ajan bizim açtığımız ayrı bir ACP oturumudur**, hepsi Bekçi'den geçer. Ayrı oturum
ayrıca her alt ajanın bağlamını küçük tutar (32k sınırı).

## 7. Tasarım

### 7.1 Dosyalar

```
HereticStudio\
  atolye.py              Yönetici (aşamalar, durum, olaylar), derleyici, adb
  sablonlar\android-compose\   doğrulanmış şablon (gradlew, app/, settings.gradle.kts …)
  tests\test_atolye.py
```
`sunucu.py` yeni uç noktalar, `arayuz/index.html` yeni "Atölye" görünümü, `ajan.py`'ye
küçük eklemeler (oturum açma/istem gönderme yardımcıları, Atölye izin politikası).

### 7.2 Android araçları denetimi

- `android_arac_durumu() -> {jdk, sdk, platform, build_tools, adb, hazir, eksikler[]}`:
  JDK önce `JAVA_HOME`, sonra Android Studio JBR yolları; SDK `ANDROID_HOME` /
  `%LOCALAPPDATA%\Android\Sdk`.
- Eksik varsa Atölye ekranı ne eksik olduğunu ve "Kur" düğmesini gösterir. Kurulum
  `sdkmanager` ile; **lisans kabulü kullanıcıya bırakılır** (lisans metni gösterilir,
  kullanıcı onaylar). JDK eksikse resmi Temurin paketi (özet doğrulamalı) indirilir.
- "Şablonu hazırla": şablonu geçici klasörde bir kez derler (Gradle dağıtımı ve bağımlılıklar
  önbelleğe iner); süre ve sonuç gösterilir.

### 7.3 Yönetici (atolye.py)

- Durum makinesi: `bos → plan → kod(i/N) → derleme(k/5) → [duzeltme(k) → derleme] → bitti | hata | durdu`.
- Planlayıcı oturumu: istemde tarif + şablonun dosya listesi + kurallar ("yalnızca JSON
  döndür: `{"ad","paket","adimlar":[{"baslik","aciklama","dosyalar":[...]}]}`"). JSON
  ayrıştırılamazsa bir kez "yalnızca geçerli JSON" uyarısıyla tekrar; yine olmazsa tek
  adımlı plan.
- Kodlayıcı: her adım için **yeni oturum** (cwd = proje klasörü); istemde adım + plan özeti +
  ilgili dosyaların mevcut içeriği (boyut sınırlı).
- Derleyici: `gradlew.bat assembleDebug --console=plain` (JAVA_HOME = bulunan JDK,
  ANDROID_HOME ayarlı), canlı çıktı olay olarak; zaman aşımı 15 dk; APK
  `app\build\outputs\apk\debug\*.apk`.
- Düzeltici: derleme çıktısından hata satırlarını (`e: `, `error:`, `FAILURE`, `What went wrong`)
  ve dosya:satır bilgisini ayıklar (en çok ~4k karakter), yeni oturuma verir. 5 turdan sonra
  dur ve hata ekranı göster (son hata özeti + "Ajanla devam et" seçeneği).
- Paket adı/uygulama adı şablonda yer tutucudur; Yönetici plandaki `ad`/`paket` ile
  değiştirir (doğrulanmış biçim: `com.heretic.<küçük_harf>`).
- Proje meta: `Projeler\<ad>\.atolye\durum.json` (aşamalar, süreler, son APK) ve günlükler;
  bu klasör Bekçi tarafından yazmaya kapalıdır.

### 7.4 Atölye izin politikası (Bekçi üzerine)

- Atölye oturumlarında cwd = proje klasörü; Bekçi her istekten yine geçer.
- **Kabuk (shell) komutları otomatik reddedilir** ("derlemeyi Atölye yapar") — derleme ve
  adb bizim sabit komutlarımızdır, modelin komut çalıştırmasına gerek yok.
- Proje klasörü **içinde** `write`/`edit`/`tree`/okuma araçları ve uyarısız istekler
  **otomatik kabul** (her alt ajan için ayrı ayrı onay istemek akışı kilitler).
  Uyarılı (⚠) istekler ve `.atolye\`, `gradle\wrapper`, `gradlew*` dosyalarına yazma
  kullanıcıya sorulur / reddedilir.
- Ekranda "Onay modu" anahtarı: kapalıysa yukarıdaki gibi; açıksa her dosya yazımı
  Ajan sekmesindeki gibi sorulur.

### 7.5 Arayüz — Atölye sekmesi

```
┌ Atölye ───────────────────────────────────────────────────────────┐
│ Android araçları: ✓ JDK 25 · ✓ SDK 36 · ✓ adb · telefon: bağlı değil │
├───────────────┬──────────────────────────────────────────────────┤
│ + Yeni proje  │ Tarif: [ Basit bir yapılacaklar listesi uygulaması ] │
│ Yapilacaklar ●│ [Oluştur]                         Onay modu: ○      │
│ HesapMakinesi │ ██████████████░░░░░░  %68 · kalan ~4 dk · ≈ 01:12   │
│               │ ✓ Plan (5 adım)                       0:42          │
│               │ ✓ 1/5 Ana ekran ve liste              1:10          │
│               │ ⏳ 2/5 Görev ekleme diyaloğu   ▸ canlı günlük        │
│               │ · 3/5 … · Derleme · Sonuç                           │
│               │ ── Sonuç ── app-debug.apk (6,2 MB) [Klasörde göster] │
│               │ [Telefona yükle] [Yeni istek: ______ ] [Gönder]      │
└───────────────┴──────────────────────────────────────────────────┘
```
- Yüzde: aşama ağırlıklarıyla (plan 10, kod adımları toplam 50, derleme 30, sonuç 10);
  kalan süre geçmiş aşama sürelerinden tahmin.
- Motor/ajan Ajan sekmesiyle ortaktır (aynı motor, aynı Goose süreci); Atölye çalışırken
  Ajan sohbeti tur başlatamaz (409) ve tersi.

### 7.6 Sunucu uç noktaları

POST `/api/atolye/arac-durumu` (GET de olur), `/api/atolye/arac-kur {bilesen}`,
`/api/atolye/sablon-hazirla`, `/api/atolye/yeni {tarif}`, `/api/atolye/istek {proje, metin}`,
`/api/atolye/durdur`, `/api/atolye/yukle {proje}` (adb), GET `/api/atolye/projeler`,
`/api/atolye/proje?ad=`. SSE: `atolye_durum`, `atolye_asama`, `atolye_gunluk`,
`atolye_sonuc`, `atolye_arac`.

## 8. Kullanıcının verdiği kararlar

- Öncelik APK; "tam APK verebilen yol" → Kotlin + Compose şablonu (Yol A).
- İş alt ajanlara bölünecek, ilerleme gösterilecek.
- Qwen3-Coder (yerel) kullanılacak.

## 9. Benim kararlarım (düzeltilebilir)

- Debug APK (imzasız dağıtım değil).
- Kabuk komutları Atölye'de tamamen kapalı; proje içi dosya yazımı varsayılan otomatik kabul
  (Bekçi kontrolüyle), "Onay modu" ile her yazım sorulabilir.
- En fazla 5 derleme–düzeltme turu; derleme zaman aşımı 15 dk.
- Projeler `<Heretic klasörü>\Projeler\<ad>`.
- Eklenti arayüzü ve diğer platformlar sonraki sürüm.

## 10. Uygulayıcıya kalanlar

- Şablon için JBR 25 ile çalışan Gradle/AGP/Kotlin/Compose sürüm üçlüsünü bulup **gerçekten
  derleyerek** sabitlemek (çevrimdışı önbellek durumu dahil).
- Goose `edit`/`write` araçlarının Kotlin dosyalarını doğru yazdığını gerçek motorla bir
  örnek projede doğrulamak.
- Hata ayıklama (Gradle çıktısından anlamlı hata özeti) için örnek hatalarla birim testleri.
