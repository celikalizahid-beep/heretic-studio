# Uygulama Atölyesi (APK) Uygulama Planı

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Heretic Studio'ya, yerel Qwen3-Coder ile tarif edilen bir Android uygulamasını alt ajanlarla yazıp derleyen ve kurulabilir debug APK veren "Atölye" sekmesi eklemek.

**Architecture:** `atolye.py` Android araç denetimi, şablon kopyalama, Gradle derleme/hata özeti, adb ve aşamaları yöneten `Atolye` sınıfını içerir; alt ajanlar `ajan.py`'deki mevcut Goose ACP altyapısında açılan ayrı oturumlardır ve Atölye izin politikasıyla Bekçi'den geçer. `sunucu.py` uç noktaları/SSE'yi, `arayuz/index.html` Atölye görünümünü ekler.

**Tech Stack:** Python 3 stdlib, Goose 1.61.1 ACP, llama.cpp `llama-server`, Android Gradle Plugin + Kotlin + Jetpack Compose, Android SDK 36, Android Studio JBR (OpenJDK 25), vanilla JS.

**Spec:** `C:\Users\PREDATOR\Desktop\HereticStudio\docs\atolye-tasarim.md`

## Global Constraints

- Sunucu tarafı yalnızca stdlib; mevcut dosyaların satır sonları korunur, dosyalar baştan yazılmaz.
- Projeler `<Heretic klasörü>\Projeler\<ad>`; meta `Projeler\<ad>\.atolye\` (Bekçi bu klasöre yazmayı reddeder).
- Paket adı biçimi `com.heretic.<küçük_harf_ve_rakam>`; proje adı `[A-Za-z0-9_]{1,40}`.
- Derleme komutu `gradlew.bat assembleDebug --console=plain`, `JAVA_HOME` = bulunan JDK, `ANDROID_HOME` = SDK; zaman aşımı 15 dk; APK `app\build\outputs\apk\debug\*.apk`.
- En fazla 5 derleme–düzeltme turu.
- Atölye oturumlarında kabuk (shell) araçları otomatik reddedilir; proje içi uyarısız istekler otomatik kabul (Onay modu açıksa sorulur); `.atolye\`, `gradle\wrapper\`, `gradlew`, `gradlew.bat` yazımı reddedilir.
- Bizim taraf asla `allow_always`/`reject_always` göndermez.
- Yüzde ağırlıkları: plan 10, kod adımları toplam 50, derleme 30, sonuç 10.
- Tüm alt süreçler `CREATE_NO_WINDOW`, `motor.isi_baglat`, `surec_agacini_kapat` ile yönetilir.
- Arayüz metinleri Türkçe; Goose/derleme çıktısı her zaman textContent/esc ile gösterilir.
- Testler: `py -3 -m unittest tests.test_atolye tests.test_sunucu_ajan tests.test_ajan tests.test_acp tests.test_bekci tests.test_motor`.

## Review Focus

1. **Türkçe/boşluklu/özel karakterli tarif ve proje adı** — ad güvenli hale getirilmeli, aynı ad varsa `_2` eklenmeli. → Task 1 test.
2. **Modelin JSON yerine açıklama + JSON yazması** (``` bloklu, önünde metin) — plan yine ayrıştırılmalı. → Task 4 test.
3. **Gradle ilk çalıştırmada uzun süre sessiz kalması / internet yokken** — zaman aşımı ve anlaşılır hata. → Task 2 test (sahte gradlew).
4. **Derleme sırasında Durdur / uygulama kapanışı** — Gradle süreç ağacı ve daemon'u bırakılmamalı (`--no-daemon` veya `gradlew --stop`). → Task 2 test.
5. **Ajan Kotlin dosyasını `app/src/main/java/...` dışına yazması veya `AndroidManifest.xml`'i bozması** — derleme hatası düzeltici turuna gider, 5 turdan sonra temiz hata ekranı. → Task 4 test.

---

### Task 1: Android araç denetimi + doğrulanmış şablon

**Files:**
- Create: `atolye.py` (bu görevde: araç denetimi + şablon), `sablonlar/android-compose/` (tam Gradle projesi, `gradlew`, `gradlew.bat`, `gradle/wrapper/*`), `tests/test_atolye.py`

**Interfaces:**
- Produces:
  - `android_arac_durumu() -> dict` = `{"jdk": str|None, "jdk_surum": str|None, "sdk": str|None, "platform": str|None, "build_tools": str|None, "adb": str|None, "hazir": bool, "eksikler": [str]}` — JDK sırası: `JAVA_HOME`, `C:\Program Files\Android\Android Studio*\jbr`, PATH; SDK: `ANDROID_HOME`, `ANDROID_SDK_ROOT`, `%LOCALAPPDATA%\Android\Sdk`.
  - `guvenli_ad(tarif_veya_ad: str) -> str` (ASCII'ye çevirir: ç→c, ğ→g, ı→i, ö→o, ş→s, ü→u; diğerleri atılır; boşsa `Uygulama`).
  - `sablon_kopyala(projeler_dizini: Path, ad: str, uygulama_adi: str) -> Path` — benzersiz klasör (`ad`, `ad_2`…), yer tutucuları (`__PAKET__`, `__UYGULAMA_ADI__`, paket klasör yolu) değiştirir, `.atolye/` oluşturur; paket `com.heretic.<ad.lower()>`.
  - `SABLON_DIR: Path`, `projeler_dizini(klasor: Path) -> Path`.

- [ ] **Step 1: Sürümleri belirle ve şablonu gerçek derle.** JBR 25 ile çalışan Gradle wrapper + AGP + Kotlin + Compose BOM sürümlerini seç (compileSdk/targetSdk 36, minSdk 26). Şablon: tek `MainActivity` + Compose "Merhaba" ekranı, `__PAKET__` yer tutucuları. Geçici kopyada `gradlew.bat assembleDebug --console=plain --no-daemon` çalıştır; APK oluşmalı. Sürümleri ve süreyi rapora yaz. (Wrapper JAR/Gradle dağıtım indirmesi kullanıcı tarafından onaylandı.)
- [ ] **Step 2: Testleri yaz** — `test_guvenli_ad` (`"Yapılacaklar Listesi!"` → `"YapilacaklarListesi"`, `""` → `"Uygulama"`, 60 karakter → 40'a kısalır); `test_sablon_kopyala_benzersiz` (iki kez → `X`, `X_2`); `test_yer_tutucu_kalmaz` (kopyada `__PAKET__` geçen dosya yok; `app/src/main/java/com/heretic/x/MainActivity.kt` var); `test_arac_durumu_alanlari` (anahtarlar tam; sahte ortamda `hazir` False ve `eksikler` dolu).
- [ ] **Step 3:** `py -3 -m unittest tests.test_atolye -v` → FAIL.
- [ ] **Step 4:** Uygula.
- [ ] **Step 5:** PASS; gerçek makinede `android_arac_durumu()["hazir"] is True` çıktısını rapora ekle. Commit.

### Task 2: Derleyici, hata özeti, adb

**Files:**
- Modify: `atolye.py`
- Test: `tests/test_atolye.py` (sahte `gradlew.bat` betikleriyle)

**Interfaces:**
- Consumes: `android_arac_durumu()`, `motor.NO_WINDOW`, `motor.isi_baglat`, `motor.surec_agacini_kapat`.
- Produces:
  - `class Derleme` — `__init__(self, proje: Path, arac: dict, gunluk: Callable[[str], None])`; `calistir(self, zaman_asimi: float = 900) -> dict` = `{"ok": bool, "apk": str|None, "sure": float, "cikti_son": str, "iptal": bool, "zaman_asimi": bool}`; `durdur(self) -> None` (süreç ağacını kapatır, ardından `gradlew --stop`). Komut: `[proje/"gradlew.bat", "assembleDebug", "--console=plain"]`, env `JAVA_HOME`, `ANDROID_HOME`, `ANDROID_SDK_ROOT`.
  - `hata_ozeti(cikti: str, sinir: int = 4000) -> str` — `e: `, `error:`, `What went wrong`, `FAILURE`, `Caused by` satırlarını ve dosya:satır referanslarını sırayla toplar, tekrarı atar, `sinir` ile keser.
  - `adb_cihazlar(arac: dict) -> list[str]`; `adb_yukle(arac: dict, apk: str) -> dict` = `{"ok", "cikti"}` (`adb install -r`).

- [ ] **Step 1: Test yaz** — sahte `gradlew.bat` (stdout'a satır yazıp `app\build\outputs\apk\debug\app-debug.apk` oluşturan) → `ok True`, `apk` yolu dolu, günlük satırları callback'e geldi; hata veren sahte → `ok False`, `cikti_son` dolu; `zaman_asimi=1` ile uyuyan sahte → `zaman_asimi True`, süreç kalmaz; `durdur()` çalışırken → `iptal True`; `hata_ozeti` örnek Kotlin hatası (`e: file:///C:/p/app/src/main/java/com/heretic/x/MainActivity.kt:12:5 Unresolved reference: foo`) ve AGP hatasıyla içerik + sınır testi; `adb_cihazlar` sahte adb çıktısını ayrıştırır.
- [ ] **Step 2:** FAIL. **Step 3:** Uygula. **Step 4:** PASS + Task 1'in gerçek şablonunu `Derleme` ile derle (gerçek APK). Commit.

### Task 3: Atölye oturumları ve izin politikası (ajan.py)

**Files:**
- Modify: `ajan.py` (AjanYoneticisi'ye Atölye oturum API'si ve politika)
- Test: `tests/test_ajan.py` (sahte ajanla)

**Interfaces:**
- Consumes: `degerlendir`, `AjanYoneticisi`, `tests/sahte_acp.py` (`SAHTE_SENARYO`).
- Produces (AjanYoneticisi):
  - `atolye_oturumu(self, cwd: Path, onay_modu: bool = False) -> str` → yeni ACP oturumu (`session/new {cwd}`), politika `"atolye"` ile işaretli; sohbet listesine eklenmez.
  - `atolye_istem(self, sid: str, metin: str, zaman_asimi: float = 1800, durdur: threading.Event | None = None) -> dict` = `{"metin": str, "stopReason": str, "araclar": [{"arac","baslik","karar"}]}` — tur bitene kadar bekler; olayları `atolye_olay` callback'ine (kurucuda opsiyonel `atolye_yayinla`) `{"tip":"mesaj"|"arac"|"karar", ...}` olarak iletir; `durdur` set edilirse `session/cancel`.
  - `atolye_kapat(self, sid: str) -> None`.
  - Politika (Atölye oturumları için `_istek` içinde): Bekçi `degerlendir(arac, girdi, cwd, kurallar, set())` → `ret` ise ret; araç `shell`/adı `shell` içeren → `reject_once` (neden "Atölye'de komut çalıştırılmaz; derlemeyi Atölye yapar"); yol `.atolye`, `gradle/wrapper`, `gradlew`, `gradlew.bat` altına yazma → ret; `sor` + uyarısız + `onay_modu False` → `allow_once` (karar "otomatik_kabul"); uyarılı veya `onay_modu True` → kullanıcıya `ajan_izin` (mevcut kart akışı, `no` yerine `"atolye"` işaretli).
  - Ajan sohbeti ile Atölye aynı anda tur çalıştıramaz: `tur_suruyor()` Atölye turunu da kapsar; çakışmada `RuntimeError("tur sürüyor")`.

- [ ] **Step 1: Test yaz** — sahte ajan senaryolarıyla: shell isteği → reject_once; proje içi write → allow_once otomatik; `.atolye/x` write → ret; uyarılı (`..\x`) → ret (Bekçi); `onay_modu=True` → `ajan_izin` olayı ve `izin_cevapla` ile kabul; `atolye_istem` dönen `metin` birleştirilmiş ajan mesajı; Ajan sohbeti turu sürerken `atolye_istem` → RuntimeError; durdur event → cancelled.
- [ ] **Step 2:** FAIL. **Step 3:** Uygula. **Step 4:** Tüm suite PASS. Commit.

### Task 4: Yönetici (Atolye sınıfı)

**Files:**
- Modify: `atolye.py`
- Test: `tests/test_atolye.py` (sahte ajan + sahte gradlew)

**Interfaces:**
- Consumes: Task 1–3 arayüzleri.
- Produces:
  - `plan_ayristir(metin: str) -> dict | None` — ilk geçerli JSON nesnesini bulur (``` blokları ve öndeki metin dahil); şema `{"ad": str, "paket"?: str, "adimlar": [{"baslik": str, "aciklama": str, "dosyalar": [str]}]}`; adım sayısı 1–8'e kırpılır.
  - `class Atolye` — `__init__(self, ajan: AjanYoneticisi, yayinla: Callable[[dict], None])`; `yeni(self, klasor: Path, tarif: str, onay_modu: bool) -> str` (proje adı döner, arka planda çalışır); `istek(self, klasor: Path, proje: str, metin: str, onay_modu: bool) -> None`; `durdur(self) -> None`; `durum(self) -> dict` = `{"proje","asama","adim","adim_sayisi","deneme","yuzde","gecen_sn","kalan_sn","asamalar":[{"ad","durum","sure"}],"apk","hata"}`; `calisiyor(self) -> bool`; `projeler(self, klasor: Path) -> list[dict]`.
  - Aşama akışı (spec §7.3): plan (1 oturum; JSON değilse 1 tekrar; yine değilse tek adımlı plan) → her adım için yeni oturum (istem: adım + plan özeti + ilgili dosyaların içeriği, toplam ≤ 12k karakter) → `Derleme` → hata varsa `hata_ozeti` ile yeni düzeltici oturumu → tekrar (≤5) → `bitti`/`hata`.
  - İstem metinleri (Türkçe değil İngilizce yazılabilir; model İngilizcede daha iyi): kod için "Only edit files inside this project; Kotlin + Jetpack Compose; package com.heretic.<ad>; do not run shell commands".
  - Olaylar: `atolye_durum` (durum()), `atolye_asama` (aşama değişimi), `atolye_gunluk` (`{"kaynak":"ajan"|"derleme","metin"}`; derleme satırları ≤10/sn birleştirilir), `atolye_sonuc` (`{"ok","apk","boyut","hata"}`).
  - `durum.json` her aşamada `.atolye/` altına yazılır; `projeler()` bunları okur.
  - Kalan süre: biten aşamaların ortalamasından; derleme için son başarılı derleme süresi (yoksa 120 sn).

- [ ] **Step 1: Test yaz** — `plan_ayristir`: düz JSON; önünde açıklama + ```json bloğu; bozuk → None; 12 adım → 8. `Atolye` sahte ajan + sahte gradlew ile: başarılı akış (plan 2 adım → 2 kod oturumu → derleme ok → `atolye_sonuc ok`, `yuzde == 100`, `.atolye/durum.json` var); ilk derleme hatalı ikinci başarılı (düzeltici oturumuna `hata_ozeti` metni gitti, `deneme == 2`); hep hatalı → 5 deneme sonra `hata`, sonsuz döngü yok; `durdur()` derleme sırasında → `durdu`, süreç kalmaz; JSON üretmeyen planlayıcı → tek adımlı plan.
- [ ] **Step 2:** FAIL. **Step 3:** Uygula. **Step 4:** PASS. Commit.

### Task 5: Sunucu entegrasyonu

**Files:**
- Modify: `sunucu.py`
- Test: `tests/test_sunucu_ajan.py` (veya yeni `tests/test_sunucu_atolye.py`)

**Interfaces:**
- Consumes: Task 1–4.
- Produces: spec §7.6 uç noktaları tam bu adlarla: GET `/api/atolye/arac-durumu`, `/api/atolye/projeler`, `/api/atolye/proje?ad=`; POST `/api/atolye/yeni {tarif, onay_modu}`, `/api/atolye/istek {proje, metin, onay_modu}`, `/api/atolye/durdur`, `/api/atolye/yukle {proje}`, `/api/atolye/klasorde-goster {proje}`. `ATOLYE = Atolye(AJAN, BUS.publish)`. Motor/Goose hazır değilse `/yeni` ve `/istek` önce mevcut `ajan_baslat_is` akışını kullanır (aynı GPU kilidi kuralları). Atölye çalışırken: Ajan sohbet turu 409; Heretic işi/transformers sohbet 409 (motor zaten bunu sağlar). `bekci()` Atölye çalışırken kapanmaz; `temizle()` `ATOLYE.durdur()` çağırır. `/api/durum` → `"atolye": ATOLYE.durum()`. HS_SAHTE_ACP ile sahte ajan + motor gerekmez (mevcut kural). `/api/atolye/arac-kur` bu sürümde yalnızca eksik listesini ve Android Studio/SDK Manager yönergesini döndürür (lisans kabulü kullanıcıda).

- [ ] **Step 1: Test yaz** — yeni → 200 + proje adı; çalışırken ikinci yeni → 409; Ajan sohbeti turu sürerken yeni → 409; geçersiz proje adı (`..\x`) → 400; yukle cihaz yokken → 409 Türkçe mesaj; CSRF kuralları yeni uç noktalarda da geçerli (text/plain → 415).
- [ ] **Step 2:** FAIL. **Step 3:** Uygula. **Step 4:** PASS. Commit.

### Task 6: Atölye arayüzü

**Files:**
- Modify: `arayuz/index.html`

**Interfaces:**
- Consumes: Task 5 uç noktaları ve SSE olayları.
- Produces: kenar çubuğunda "Atölye", `<section class="view" id="v-atolye">` spec §7.5 taslağına göre: araç durumu satırı (eksikse açıklama), proje listesi, tarif kutusu + Oluştur, Onay modu anahtarı, ilerleme çubuğu (%NN · kalan · bitiş ≈ HH:MM), aşama listesi (✓/⏳/✗/· + süre), seçili aşamanın canlı günlüğü (katlanır, `<pre>`, alta yapışık), sonuç kartı (APK adı, boyut, Klasörde göster, Telefona yükle), ek istek kutusu, Durdur. Onay modu açıkken gelen izin kartları Ajan sekmesindeki bileşenle burada da gösterilir.

- [ ] **Step 1:** Uygula (mevcut `api()`, `esc`, `toast`, `confirmBox`, Ajan kart bileşenleri).
- [ ] **Step 2: Tarayıcı doğrulaması** sahte ajan + sahte gradlew ile (`HS_SAHTE_ACP=1`, test için `ATOLYE_SAHTE_GRADLE=1` kancası Task 5'te tanımlanmazsa Task 6 tanımlar: `Derleme` komutu yerine `tests/sahte_gradle.py`): Oluştur → aşamalar ilerler, yüzde artar, sonuç kartı çıkar; hatalı derleme senaryosunda Deneme 2/5 görünür; 375 px'de yatay kaydırma yok; konsol hatası yok; XSS dizesi metin olarak görünür. Commit.

### Task 7: Uçtan uca gerçek deneme + exe (kontrolcü, kullanıcıyla)

- [ ] **Step 1:** Gerçek motor + Goose + gerçek Gradle ile "Basit bir sayaç uygulaması: + ve − butonları, koyu tema" → APK üretilir, boyutu > 1 MB.
- [ ] **Step 2:** Ek istek "Sayıyı büyük ve mavi yap" → yeniden derlenir.
- [ ] **Step 3:** Telefon bağlıysa Telefona yükle; değilse APK klasörde.
- [ ] **Step 4:** Derleme sırasında uygulamayı kapat → `java.exe`/Gradle daemon, `llama-server.exe`, `goose.exe` kalmaz.
- [ ] **Step 5:** exe yeniden üretilir (`--hidden-import motor --hidden-import ajan --hidden-import atolye`; `sablonlar/` exe'nin yanında durur); tüm testler PASS.
