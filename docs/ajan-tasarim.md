# Heretic Studio — Yerel Motor + Ajan (Goose) Tasarımı

Tarih: 2026-11-28 · Durum: onay bekliyor

## 1. Amaç ve neden

Kullanıcı, sansürsüz Qwen3-Coder-30B (GGUF) modelini **LM Studio olmadan**, doğrudan
Heretic Studio içinden çalıştırmak ve bu modeli **Goose** ajanına bağlayıp tek bir
arayüzden kod yazdırmak, derletmek ve çalıştırmak istiyor. Goose'un yaptığı her şeyi
(mesajlar, araç çağrıları, izin istekleri) görmek, izinleri tek tek Kabul/Reddet ile
yönetmek, tehlikeli işlemlerin **sorulmadan** reddedilmesini ve **her sohbetin kendi
klasöründe** çalışmasını istiyor.

## 2. Hedefler

1. **Yerel motor:** llama.cpp'nin resmi `llama-server.exe` sürümü Heretic Studio'ya gömülür.
   Uygulama onu görünmez başlatır, GGUF modelini yükler, kapatır.
2. **Ajan sekmesi:** Goose, `goose acp` (Agent Client Protocol, stdio üzerinde JSON-RPC)
   ile bağlanır. Goose'un tüm araçları/eklentileri Goose'un kendisinde çalışır, arayüz bizim.
3. **Sohbet başına klasör:** `<Heretic klasörü>\Goose\Sohbet 1`, `Sohbet 2`, …
   Goose her sohbette yalnızca kendi klasöründe (cwd) çalışır.
4. **Bekçi (izin süzgeci):** Goose'un her izin isteği önce kurallardan geçer:
   - Kara listedeki komutlar (silme, biçimlendirme…) → **otomatik ret**, ekranda ⛔ ile gösterilir.
   - Klasör dışına yazma/düzenleme → **otomatik ret**.
   - Geri kalan her şey → ekranda **Kabul / Bu sohbette hep kabul / Reddet** kartı.
5. Her kararın sonucu sohbet akışında kalıcı görünür (✅ kabul, ❌ ret, ⛔ otomatik engel).

## 3. Hedef olmayanlar (bu sürümde yok)

- Goose'un kendi arayüzündeki eklenti mağazası, tarifler (recipes), zamanlayıcı ayarları.
- Normal **Sohbet** sekmesinde GGUF desteği (motor bunu mümkün kılar; sonraki adım).
- Heretic çıktılarını GGUF'a çevirme.
- Ollama veya LM Studio desteği.
- Birden fazla sohbetin aynı anda çalışması (tek ekran kartı; aynı anda bir tur).

## 4. Anti-hedefler (çalışsa bile başarısızlık sayılır)

- Kullanıcının Goose penceresindeki "Always allow" ayarlarının bizim ajana sızması.
- Goose'un bizim haberimiz olmadan komut çalıştırabilmesi (izin istemeden).
- Uygulamanın kapanınca arkada `llama-server` / `goose` süreci bırakması.
- Ekran kartı çakışması (motor açıkken Heretic eğitimi başlaması veya tersi).

## 5. Kısıtlar ve bulgular (araştırmada doğrulandı)

- Donanım: RTX 5070 Ti Laptop (12 GB VRAM, Blackwell), 31 GB RAM, sürücü 577.13 (CUDA ≤ 12.9).
- Model: `C:\Users\PREDATOR\.lmstudio\models\mradermacher\Qwen3-Coder-30B-A3B-Instruct-Heretic-i1-GGUF\Qwen3-Coder-30B-A3B-Instruct-Heretic.i1-Q4_K_M.gguf`
  (17,28 GB, 48 katman MoE). LM Studio'da çalışan ayar: 32k bağlam, tüm katmanlar GPU,
  MoE uzmanlarının %65'i CPU → ~37–39 token/sn, VRAM ~10,2 GB.
- llama.cpp Windows paketleri (GitHub `ggml-org/llama.cpp`, sürüm `bNNNNN`):
  `llama-bNNNNN-bin-win-cuda-12.4-x64.zip` (~353 MB) + `cudart-llama-bin-win-cuda-12.4-x64.zip` (~373 MB),
  `…-cuda-13.5-x64.zip` (sürücü ≥ 580 ister), `…-vulkan-x64.zip` (~38 MB, her sürücüde çalışır).
  **Risk:** CUDA 12.4 derlemesinin Blackwell (sm_120) kartta çalışıp çalışmadığı denenmedi.
- Goose 1.61.1 kurulu: `%LOCALAPPDATA%\Programs\Goose\resources\bin\goose.exe`.
  `goose acp` doğrulandı: `initialize` → `loadSession: true`; `session/new {cwd}` →
  `modes: auto|approve|smart_approve`; `session/request_permission` seçenekleri
  `allow_once, allow_always, reject_once, reject_always`; araç bilgisi
  `params.toolCall.rawInput` (`{"command": …}` shell için, `{"path","content"}` write için) ve
  `session/update` içindeki `_meta.goose.toolCall.toolName` / `extensionName`.
  Akış güncellemeleri: `agent_message_chunk`, `tool_call`, `tool_call_update`
  (`status`, `content`, `rawOutput`, canlı çıktı `_meta.toolNotification`), `usage_update`
  (`used`, `size`), `session_info_update` (`title`). Tur sonu: `session/prompt` cevabı `stopReason`.
- **Kritik bulgu:** Kullanıcının Goose penceresinde verdiği "Always allow" kararları
  `%APPDATA%\Block\goose\config\permission.yaml` içine yazılmış (`shell, tree, edit`).
  Bu yüzden ACP testinde `shell` komutları **izin sorulmadan** çalıştı. Çözüm: ajanı ayrı
  bir Goose kök klasörüyle çalıştırmak (`GOOSE_PATH_ROOT`, ikili dosyada mevcut).

## 6. Yaklaşımlar

| Yol | Özet | Sonuç |
|---|---|---|
| **A. Gömülü `llama-server.exe`** | Resmi llama.cpp paketi `motor\` klasörüne iner, alt süreç olarak çalışır | **Seçildi** — LM Studio ile aynı motor/hız, tam kontrol |
| B. `llama-cpp-python` | venv'e Python kütüphanesi | Windows + CUDA derlemesi zahmetli, yeni modellere geç destek |
| C. transformers motoru | mevcut `sohbet_motoru.py` | GGUF'u verimsiz çalıştırır (~1–2 tok/sn), elendi |

Ajan tarafı için Goose arayüzünü kopyalamak yerine **ACP istemcisi** olmak seçildi: Goose'un
tüm yetenekleri hazır gelir, biz yalnızca arayüz + izin süzgeci yazarız.

## 7. Tasarım

### 7.1 Yeni dosyalar

```
HereticStudio\
  motor.py          YerelMotor sınıfı (llama-server yönetimi, motor indirme/güncelleme)
  ajan.py           AjanYoneticisi (goose acp istemcisi), Bekci (izin süzgeci), sohbet kayıtları
  ajan-kurallar.json  kara liste + ayarlar (kullanıcı düzenleyebilir; yoksa varsayılan yazılır)
  motor\llama\       indirilen llama.cpp dosyaları + surum.json (exe'ye gömülmez)
  docs\ajan-tasarim.md
```
`sunucu.py` yeni uç noktaları ve olay türlerini ekler; `arayuz/index.html` yeni "Ajan" görünümünü.

### 7.2 Yerel motor (`motor.py`)

- **Motor kurulumu:** "Motoru indir" düğmesi GitHub API'den son sürümü bulur, paketleri
  indirir, her dosyanın GitHub `digest` (sha256) değerini doğrular, `motor\llama\` içine
  açar, `surum.json` yazar. İlerleme `motor_indirme` olayı ile ekrana gelir.
  Varsayılan paket: **CUDA 12.4 + cudart 12.4**. Kurulumdan sonra kısa bir yükleme testi;
  CUDA kartı tanımazsa kullanıcıya iki seçenek: Vulkan paketi (hemen, daha yavaş olabilir)
  veya NVIDIA sürücüsünü güncelleyip CUDA 13.5 paketi.
- **Başlatma komutu:**
  `llama-server.exe -m <gguf> --host 127.0.0.1 --port 8766 -c <bağlam> -ngl 999 --n-cpu-moe <N> -fa on --jinja --parallel 1 --no-webui`
  (`--jinja` Goose'un araç çağrıları için zorunlu.) Port doluysa 8766'dan yukarı boş port aranır.
- **Model ayarları** her GGUF için `heretic-studio.json` içinde: `baglam` (varsayılan 32768),
  `cpu_moe` (varsayılan: 30B-A3B için 31 = 48 katmanın ~%65'i). Arayüzde düzenlenebilir.
- **Durumlar:** `yok → kuruluyor → kapali → yukleniyor → hazir → hata`. Hazır kontrolü:
  `GET /health` 200. Hız bilgisi her cevabın `timings` alanından (`predicted_per_second`).
- **GGUF modeller** Modeller listesine eklenebilir (dosya seç), `.gguf` tanınır.
- Kapanış: süreç ağacı kapatılır (`surec_agacini_kapat`), uygulama kapanırken de.

### 7.3 Ajan (`ajan.py`)

- **Goose bulunamazsa** Ajan sekmesi indirme bağlantısı gösterir (goose.exe yolu otomatik aranır,
  ayarlardan değiştirilebilir).
- **Tek `goose acp` süreci**, tüm sohbetler için. Ortam değişkenleri:
  - `GOOSE_PATH_ROOT=<klasör>\Goose\.goose` → ayrı config, ayrı `permission.yaml`, ayrı oturumlar.
  - `GOOSE_MODE=approve`, `GOOSE_TELEMETRY_OFF=1`, `GOOSE_DISABLE_KEYRING=1`,
    `GOOSE_CONTEXT_LIMIT=<bağlam>`.
  - Sağlayıcı: `GOOSE_PROVIDER=openai`, `OPENAI_HOST=http://127.0.0.1:<port>`,
    `OPENAI_API_KEY=yerel`, `GOOSE_MODEL=<model adı>`. (Uygulamada ilk iş doğrulanacak;
    çalışmazsa `lmstudio` sağlayıcısı + `LMSTUDIO_HOST` denenecek.)
- **Ayrı config içeriği** (ilk açılışta yazılır): yalnızca `developer` ve `analyze` eklentileri açık.
  `summon` (alt ajanlar), `extensionmanager`, `apps`, `scheduler`, `computercontroller`
  **kapalı** — alt ajanların ya da yeni eklentilerin izin süzgecini atlamaması için.
  `permission.yaml` boş; biz asla `allow_always` göndermeyiz, böylece Goose hiçbir şeyi kalıcı
  olarak "hep izinli" kaydetmez.
- **Sohbetler:** `<klasör>\Goose\sohbetler.json` = `[{no, ad, klasor, session_id, olusturma, son}]`.
  "Yeni sohbet" → sıradaki numara, klasör oluşturulur, `session/new {cwd}`.
  Eski sohbete dönüş → `session/load` (Goose hafızası geri gelir).
  Ekran geçmişi bizim kaydımızdan gelir: `<klasör>\Goose\.kayitlar\Sohbet N.jsonl`
  (mesajlar, araç kartları, kararlar). Kayıtlar sohbet klasörünün **dışında** tutulur,
  ajan onları görmez/değiştiremez.
- **Tur yönetimi:** aynı anda tek tur. "Durdur" → `session/cancel`. Bekleyen izin varken
  durdurulursa izin `cancelled` ile kapatılır.

### 7.4 Bekçi (izin süzgeci)

Her `session/request_permission` için sırayla:

1. **Bilgiyi çıkar:** araç adı (`tool_call` güncellemesindeki `toolName`, yoksa başlığın ilk
   kelimesi), `rawInput.command`, `rawInput.path`, `rawInput.content`.
2. **Kara liste (komut):** `ajan-kurallar.json` içindeki desenler, büyük/küçük harf duyarsız,
   kelime sınırıyla. Varsayılan: `rm, del, erase, rd, rmdir, Remove-Item, ri, format <sürücü>:,
   Format-Volume, Clear-Disk, Initialize-Disk, diskpart, reg delete, Remove-ItemProperty,
   cipher /w, takeown, icacls, shutil.rmtree, os.remove, os.unlink, os.rmdir, .unlink(,
   rimraf, git clean, git push --force, Set-ExecutionPolicy, shutdown, bcdedit, vssadmin`.
   Eşleşirse → `reject_once` + ekranda ⛔ "Engellendi: <neden>".
3. **Klasör sınırı:** `write`/`edit` türü araçlarda `path`, sohbet klasörüne göre çözülür
   (`..`, mutlak yol, `~`, ortam değişkenleri açılır). Klasör dışıysa → otomatik ret.
   Shell komutunda klasör dışı mutlak yol veya `..\` geçiyorsa → otomatik ret **yapılmaz**,
   kart ⚠ "Klasör dışına erişiyor" uyarısıyla kullanıcıya sorulur ve "hep kabul" seçeneği
   gizlenir.
4. **Yazılan içerik taraması:** `write`/`edit` içeriğinde kara liste deseni varsa (ör. dosyaya
   `shutil.rmtree` yazmak) → otomatik ret değil, ⚠ uyarılı kart, "hep kabul" gizli.
5. **"Bu sohbette hep kabul et":** yalnızca o sohbet + o araç adı için hafızada tutulur;
   sonraki isteklerde 2–4. adımlar **yine çalışır**, sonra `allow_once` otomatik gönderilir.
6. Kalan her şey → Kabul (`allow_once`) / Reddet (`reject_once`) kartı.

Not (kullanıcıya da söylenecek): kara liste bir emniyet kemeridir, garanti değildir
(ör. kendi yazdığı bir betiği çalıştırmak). Ana savunma: her şeyin onaya düşmesi + klasör sınırı.

### 7.5 Arayüz

```
┌ Ajan ────────────────────────────────────────────────────────────┐
│ Motor: ● hazır · Qwen3-Coder-30B · 38 tok/sn   [Motoru kapat]     │
│ Goose: ● bağlı · bağlam 5,1k / 32k                                │
├───────────────┬──────────────────────────────────────────────────┤
│ + Yeni sohbet │ Siz: Sayac uygulaması yaz                          │
│ Sohbet 3  ●   │ Goose: Proje oluşturuyorum...                      │
│ Sohbet 2      │ ┌ 🛠 shell · dotnet new console -n Sayac ─────────┐│
│ Sohbet 1      │ │ [Kabul] [Bu sohbette hep] [Reddet]              ││
│               │ └─────────────────────────────────────────────────┘│
│ 📁 klasörü aç │ ✅ write · Program.cs (kabul edildi)  ▸ çıktı      │
│               │ ⛔ shell · del *.cs — Engellendi: silme komutu     │
│               │ [ mesaj yaz...                    ] [Gönder][Durdur]│
└───────────────┴──────────────────────────────────────────────────┘
```
- Kenar çubuğuna "Ajan" girişi; bekleyen izin varken rozet + masaüstü bildirimi (mevcut `notifyAsk`).
- Araç kartı: başlık, komut/yol, yazılacak içerik önizlemesi (katlanır), durum
  (bekliyor / çalışıyor / tamamlandı / başarısız), çıktı (katlanır, canlı akar).
- Motor yoksa: "Motoru indir (~726 MB)" düğmesi. Model seçimi: kayıtlı GGUF listesi.
- Sohbet satırında "Klasörde göster" (mevcut `/api/klasorde-goster`).

### 7.6 Sunucu uç noktaları ve olaylar

POST: `/api/motor/kur`, `/api/motor/baslat {yol}`, `/api/motor/kapat`, `/api/motor/ayar {yol, baglam, cpu_moe}`,
`/api/ajan/baslat`, `/api/ajan/yeni`, `/api/ajan/ac {no}`, `/api/ajan/gonder {no, metin}`,
`/api/ajan/izin {istek_id, karar: kabul|hep|ret}`, `/api/ajan/durdur`, `/api/ajan/kapat`.
GET: `/api/ajan/sohbetler`, `/api/ajan/gecmis?no=N`.
SSE olayları: `motor_durum`, `motor_indirme`, `ajan_durum`, `ajan_mesaj` (parça), `ajan_arac`
(oluştu/güncellendi), `ajan_izin` (yeni istek), `ajan_karar`, `ajan_tur_bitti`, `ajan_kullanim`.

### 7.7 Çakışmalar ve yaşam döngüsü

- Motor açıkken: Heretic işi (`yeni/devam/ek`) ve transformers sohbeti 409 ile engellenir;
  tersi de geçerli. Kurulum işi (`kurulum`) engellenmez.
- Bekçi (otomatik kapanma): ajan turu sürerken veya izin beklerken kapanmaz; istemci yokken
  ve tur yokken mevcut kurala göre kapanır ve `temizle()` motoru + goose'u kapatır.
- exe yeniden üretilir (PyInstaller, yeni modüller dahil); `motor\` exe'nin yanında durur.

## 8. Kullanıcının verdiği kararlar

- LM Studio yerine Heretic Studio içine gömülü motor (Yol A).
- Goose ajan olarak, istekler ve Kabul/Reddet görünür.
- Her sohbet `Goose\Sohbet N` klasöründe.
- Silme/biçimlendirme komutları otomatik reddedilir.

## 9. Benim kararlarım (kullanıcı düzeltebilir)

- Motor portu 8766, ayrı Goose kökü `Goose\.goose`, kayıtlar `Goose\.kayitlar`.
- Klasör dışı shell erişimi otomatik ret değil, uyarılı onay (derleyici yolları gibi meşru
  kullanımları kırmamak için); klasör dışı **yazma** otomatik ret.
- `summon`, `extensionmanager`, `apps`, `scheduler` ajan için kapalı.
- Varsayılan motor paketi CUDA 12.4; çalışmazsa Vulkan / CUDA 13.5 seçeneği.
- GitHub eklentisi bu sürümde yok; ayrı config'e sonradan eklenecek (token kullanıcı tarafından girilir).

## 10. Uygulayıcıya kalanlar

- `openai` sağlayıcısının llama-server ile çalıştığını doğrulamak (yoksa `lmstudio`).
- Ayrı köke geçince `shell` dahil her aracın gerçekten izin sorduğunu test etmek.
- CUDA 12.4 paketinin bu kartta çalıştığını ve hızın ≥ 30 tok/sn olduğunu ölçmek.
- Kara liste eşleşmesini birim testleriyle sınamak (yanlış pozitif: `format` kelimesi geçen
  `dotnet format` gibi durumlar — `format` yalnızca sürücü harfiyle birlikte eşleşmeli).
