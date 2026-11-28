# Yerel Motor + Ajan Uygulama Planı

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Heretic Studio'ya gömülü llama.cpp motoru ve Goose'u ACP ile süren, izin süzgeçli "Ajan" sekmesi eklemek.

**Architecture:** `motor.py` llama-server alt sürecini ve motor indirmeyi yönetir; `ajan.py` tek bir `goose acp` sürecine JSON-RPC (stdio) ile bağlanır, izin isteklerini `Bekci` saf fonksiyonlarından geçirir, sohbet kayıtlarını tutar. `sunucu.py` uç noktaları/SSE olaylarını ekler, `arayuz/index.html` yeni görünümü.

**Tech Stack:** Python 3 stdlib (sunucu tarafı, mevcut desen), llama.cpp `llama-server.exe` (CUDA 12.4 Windows paketi), Goose 1.61.1 `goose acp`, vanilla JS/HTML (mevcut arayüz), PyInstaller 6.22.3.

**Spec:** `C:\Users\PREDATOR\Desktop\HereticStudio\docs\ajan-tasarim.md`

## Global Constraints

- Yalnızca stdlib (sunucu.py exe'si sistem Python'ıyla/PyInstaller ile çalışır; venv'e bağımlılık eklenmez).
- Motor portu 8766 (doluysa yukarı doğru ilk boş port); yalnızca `127.0.0.1`.
- llama-server bayrakları: `-ngl 999 --n-cpu-moe <N> -c <bağlam> -fa on --jinja --parallel 1 --no-webui`.
- Varsayılanlar: bağlam 32768, `cpu_moe` 31 (48 katmanlı 30B-A3B için).
- Goose ortamı: `GOOSE_PATH_ROOT=<klasör>\Goose\.goose`, `GOOSE_MODE=approve`, `GOOSE_TELEMETRY_OFF=1`, `GOOSE_DISABLE_KEYRING=1`, `GOOSE_CONTEXT_LIMIT=<bağlam>`.
- Ajan config'inde açık eklentiler yalnızca `developer`, `analyze`.
- Bizim taraf asla `allow_always` / `reject_always` göndermez; yalnızca `allow_once` / `reject_once` / `cancelled`.
- Sohbet klasörü `<klasör>\Goose\Sohbet N`; kayıtlar `<klasör>\Goose\.kayitlar\Sohbet N.jsonl`; dizin `<klasör>\Goose\sohbetler.json`.
- Tüm alt süreçler `CREATE_NO_WINDOW` ile açılır ve `surec_agacini_kapat` ile kapatılır.
- Arayüz metinleri Türkçe.
- Proje git deposu değil: "commit" adımları yok; her görev sonunda testler + elle doğrulama.

## Review Focus

1. **Komut içinde kelime olarak geçen yasak sözcükler** (`dotnet format`, `git rm` değil `npm run format`, `model` içinde `del`) — yanlış pozitif olmamalı; `format C:` yakalanmalı. → Görev 3 testleri.
2. **Göreli/kaçamak yollar** (`..\..\x`, `C:/Users/..`, `%USERPROFILE%\x`, `~\x`, büyük/küçük harf farkı) — klasör dışı yazma reddedilmeli. → Görev 3 testleri.
3. **Goose izin istemeden araç çalıştırması** (kullanıcının GUI'deki "Always allow"u) — ayrı kökte shell de izin sormalı. → Görev 4 doğrulaması.
4. **Motor/goose çökmesi veya uygulamanın kapanması tur ortasında** — bekleyen izin kartları kapanmalı, durum "hata" olmalı, süreç bırakılmamalı. → Görev 5 testi + Görev 8 doğrulaması.
5. **Motor açıkken Heretic işi/transformers sohbeti başlatma** — 409 dönmeli. → Görev 6 testi.

---

### Görev 1: Motor indirme + kart uyumluluğu

**Files:**
- Create: `motor.py`
- Test: `tests/test_motor.py`

**Interfaces:**
- Produces:
  - `MOTOR_DIR: Path` = `APP_DIR / "motor" / "llama"` (APP_DIR `sunucu.py` ile aynı mantık: exe ise exe klasörü).
  - `paket_sec(assets: list[dict], tur: str) -> list[dict]` — `tur` ∈ `"cuda12"|"cuda13"|"vulkan"`; GitHub release `assets` listesinden indirilecekleri döndürür (cuda için ana zip + `cudart-llama-bin-win-cuda-<ver>-x64.zip`; vulkan için yalnız ana zip). Eşleşme: `llama-b\d+-bin-win-cuda-12.4-x64.zip`, `…-cuda-13.5-x64.zip`, `…-vulkan-x64.zip`.
  - `motor_kur(tur: str, ilerleme: Callable[[dict], None]) -> dict` — son sürümü `https://api.github.com/repos/ggml-org/llama.cpp/releases/latest` yerine `releases?per_page=10` içinden Windows varlıkları olan ilk sürümden alır (latest'te Windows varlığı olmayabilir — araştırmada görüldü); indirir, `digest` (`sha256:…`) doğrular, `MOTOR_DIR` altına açar (önce geçici klasöre, başarıyla bitince yer değiştirir), `surum.json` = `{"surum","tur","tarih"}` yazar; `{"ok":True,"surum":…}` döner. İlerleme olayı: `{"asama":"indiriliyor"|"dogrulaniyor"|"aciliyor"|"bitti","dosya","indirilen","toplam"}`.
  - `motor_surumu() -> dict | None` — `surum.json` içeriği veya None.
  - `llama_server_yolu() -> Path | None`.

- [ ] **Step 1: Test yaz** — `test_paket_sec_cuda12`: örnek asset listesiyle (`llama-b12833-bin-win-cuda-12.4-x64.zip`, `cudart-llama-bin-win-cuda-12.4-x64.zip`, `…-vulkan-x64.zip`, ubuntu varlıkları) `paket_sec(a,"cuda12")` adları tam olarak bu iki cuda-12.4 dosyası; `test_paket_sec_vulkan` yalnız vulkan zip; `test_paket_sec_yok` Windows varlığı yoksa `[]`.
- [ ] **Step 2:** `python -m unittest tests.test_motor -v` → FAIL (modül yok).
- [ ] **Step 3:** `paket_sec`, `motor_kur`, `motor_surumu`, `llama_server_yolu` yaz (urllib + zipfile + hashlib; 1 MB parça okuma, ilerleme en fazla saniyede bir).
- [ ] **Step 4:** Testler PASS.
- [ ] **Step 5: Elle doğrulama (kritik risk).** Kullanıcıdan alınmış onayla `motor_kur("cuda12", print)` çalıştır (~726 MB). Sonra LM Studio modeli bırakılmış (`lms unload --all`) halde:
  `llama-server.exe -m "<gguf>" --port 8766 -c 32768 -ngl 999 --n-cpu-moe 31 -fa on --jinja --parallel 1 --no-webui`
  ve `/v1/chat/completions` ile 200 token üret. Beklenen: log'da `CUDA0` cihazı, `predicted_per_second ≥ 30`, VRAM < 11,5 GB.
  Kart tanınmazsa/hata: `vulkan` paketini dene ve hızı ölç; kullanıcıya sonucu bildir ve hangi paketin varsayılan olacağını `MOTOR_VARSAYILAN_TUR` sabitine yaz.

### Görev 2: YerelMotor yaşam döngüsü + GGUF model ayarları

**Files:**
- Modify: `motor.py`
- Test: `tests/test_motor.py`

**Interfaces:**
- Consumes: `llama_server_yolu()`, `MOTOR_DIR`; `sunucu.surec_agacini_kapat`, `NO_WINDOW` yerine motor.py kendi kopyasını içermez — **`sunucu.py`'den import edilmez** (döngüsel import olmasın): `motor.py` bu iki yardımcıyı alır; `sunucu.py` bunları `motor.py`'den import edip kendi tanımlarını kaldırır.
- Produces:
  - `komut_olustur(server: Path, gguf: str, port: int, baglam: int, cpu_moe: int) -> list[str]` (Global Constraints'teki bayraklar, bu sırayla).
  - `bos_port(baslangic: int = 8766) -> int`.
  - `class YerelMotor` — `__init__(self, yayinla: Callable[[dict], None])`; `baslat(self, gguf: str, baglam: int, cpu_moe: int) -> None` (arka planda; durum `yukleniyor`→`hazir`/`hata`; hazır kontrolü `GET http://127.0.0.1:<port>/health` 200, 0,5 sn aralık, 300 sn zaman aşımı; süreç erken ölürse `hata` + stderr son 8 satır); `kapat(self) -> None`; `bilgi(self) -> dict` = `{"durum","model","yol","port","baglam","cpu_moe","hiz","hata"}`; `aktif(self) -> bool`; `url` özelliği `http://127.0.0.1:<port>`; `hiz_guncelle(self, tps: float)`.
  - Her durum değişiminde `yayinla({"type":"motor_durum","motor":bilgi()})`.
  - `gguf_ayar(proje: dict, yol: str) -> dict` → `{"baglam":32768,"cpu_moe":31}` varsayılanlarıyla birleşmiş, `proje["gguf_ayar"][yol]`'dan okur.

- [ ] **Step 1: Test yaz** — `test_komut_olustur` beklenen listeyi tam eşitlikle; `test_bos_port` dolu bir soketi açıp `bos_port(o_port)` farklı değer; `test_gguf_ayar_varsayilan` ve `test_gguf_ayar_kayitli`; `test_erken_olum`: `server` yerine `python -c "import sys; sys.exit(3)"` çalıştıran sahte komutla (`YerelMotor._komut` kancası) durum `hata`, `hata` metninde "kod 3".
- [ ] **Step 2:** FAIL.
- [ ] **Step 3:** Uygula.
- [ ] **Step 4:** PASS.
- [ ] **Step 5:** Gerçek motorla `baslat` → `hazir` ≤ 60 sn; `kapat` sonrası `tasklist | findstr llama-server` boş.

### Görev 3: Bekçi (izin süzgeci)

**Files:**
- Create: `ajan.py` (bu görevde yalnız Bekçi kısmı)
- Create: `ajan-kurallar.json` varsayılanı kodda (`VARSAYILAN_KURALLAR`), dosya yoksa yazılır
- Test: `tests/test_bekci.py`

**Interfaces:**
- Produces:
  - `kurallari_oku(yol: Path) -> dict` = `{"kara_liste": [str regex…], "hep_kabul_yasak_araclar": []}`.
  - `@dataclass Karar: tur: str  # "ret" | "sor" | "kabul"; neden: str; uyari: str | None; hep_gizli: bool`
  - `degerlendir(arac: str, girdi: dict, cwd: Path, kurallar: dict, hep_kabul: set[str]) -> Karar` — tasarım §7.4 adım 2–6 sırası. `arac` küçük harfli araç adı (`shell`, `write`, `edit`, `tree`, …). Yazma türü araçlar: `write`, `edit`, `str_replace`, `text_editor` ve adı `write`/`edit` içeren her araç.
  - `yol_icinde_mi(yol: str, cwd: Path) -> bool` — `os.path.expandvars`, `expanduser`, göreli ise `cwd`'ye göre, `resolve()`, `casefold` karşılaştırma.
  - `komutta_disari_yol(komut: str, cwd: Path) -> bool` — komuttaki `X:\…`, `X:/…`, `\\…`, `..\`/`../`, `~`, `%VAR%` belirteçlerinden biri cwd dışını gösteriyorsa True.
- Varsayılan kara liste (regex, `(?i)`, belirteç sınırı `(?<![\w.-])…(?![\w-])`): `rm`, `del`, `erase`, `rd`, `rmdir`, `remove-item`, `ri`, `format\s+[a-z]:`, `format-volume`, `clear-disk`, `initialize-disk`, `diskpart`, `reg(\.exe)?\s+delete`, `remove-itemproperty`, `cipher\s+/w`, `takeown`, `icacls`, `shutil\.rmtree`, `os\.(remove|unlink|rmdir)`, `\.unlink\(`, `rimraf`, `git\s+clean`, `git\s+push\s+.*--force`, `set-executionpolicy`, `shutdown`, `bcdedit`, `vssadmin`.

- [ ] **Step 1: Test yaz** (cwd = geçici klasör `T`):
  - `degerlendir("shell",{"command":"del *.cs"},T,K,set()).tur == "ret"`; aynı şekilde `Remove-Item -Recurse x`, `rmdir /s /q build`, `rd x`, `python -c "import shutil; shutil.rmtree('a')"`, `format C:`, `cmd /c "dir & del a.txt"`, `Get-ChildItem | ri`.
  - Yanlış pozitif yok (`tur == "sor"`): `dotnet format`, `npm run format`, `echo model > a.txt`, `dotnet build`, `git status`, `type readme.md`.
  - Bilinçli katılık: tırnak içi metin de taranır, bu yüzden `python -c "print('rm')"` → `ret` (testte yorumla belirtilir).
  - Yazma: `degerlendir("write",{"path":"a\\b.txt","content":"x"},T,…).tur=="sor"`; `{"path":"..\\x.txt"}` → `ret`; `{"path":"C:\\Windows\\x"}` → `ret`; `{"path":"%USERPROFILE%\\x"}` → `ret`; `{"path": str(T).upper()+"\\ok.txt"}` → `sor`.
  - İçerik taraması: `write` içerik `"import shutil\nshutil.rmtree('.')"` → `tur=="sor"`, `uyari` dolu, `hep_gizli is True`.
  - Klasör dışı shell: `"dir C:\\Users"` → `sor`, `uyari` dolu, `hep_gizli`; `"\"C:\\Program Files\\dotnet\\dotnet.exe\" build"` → `sor` + uyarı.
  - Hep kabul: `hep_kabul={"shell"}` iken `dotnet build` → `kabul`; `del a` → yine `ret`; `dir C:\\Users` → `sor` (uyarılılar hep-kabulle geçmez).
- [ ] **Step 2:** `python -m unittest tests.test_bekci -v` → FAIL.
- [ ] **Step 3:** Uygula.
- [ ] **Step 4:** PASS.

### Görev 4: Ayrı Goose kökü + ACP istemcisi

**Files:**
- Modify: `ajan.py`
- Test: `tests/test_acp.py`

**Interfaces:**
- Produces:
  - `goose_bul(ayarlar: dict) -> Path | None` — önce `ayarlar["goose_yolu"]`, sonra `%LOCALAPPDATA%\Programs\Goose\resources\bin\goose.exe`, sonra PATH.
  - `goose_kok_hazirla(kok: Path, model: str) -> None` — `kok\config\config.yaml` yoksa yazar: `GOOSE_PROVIDER: openai`, `GOOSE_MODEL`, `GOOSE_TELEMETRY_ENABLED: false`, `extensions:` içinde yalnız `developer` (type platform) ve `analyze` açık, `summon`, `extensionmanager`, `apps`, `scheduler`, `computercontroller`, `todo`, `memory` `enabled: false`; `permission.yaml` içinde `always_allow: []`. Varsa `permission.yaml`'ı her açılışta boş haliyle yeniden yazar (Goose bir şey eklemiş olsa bile).
  - `goose_ortam(kok: Path, motor_url: str, model: str, baglam: int) -> dict` — Global Constraints + `OPENAI_HOST=<motor_url>`, `OPENAI_API_KEY=yerel`, `GOOSE_PROVIDER=openai`, `GOOSE_MODEL=<model>`.
  - `class AcpIstemci` — `__init__(self, komut: list[str], cwd: Path, env: dict, bildirim: Callable[[dict], None], istek: Callable[[dict], None])`; `istek_gonder(self, method: str, params: dict, zaman_asimi: float | None = None) -> dict` (sonucu bekler, hata yanıtında `AcpHata` fırlatır); `yanitla(self, id, sonuc: dict) -> None`; `bildir(self, method: str, params: dict) -> None`; `kapat(self)`; `canli(self) -> bool`; süreç ölünce bekleyen tüm `istek_gonder` çağrıları `AcpHata("goose kapandı")` alır ve `bildirim({"method":"_kapandi","kod":…})` çağrılır. stdout satır satır UTF-8 JSON; stderr son 30 satır saklanır.

- [ ] **Step 1: Test yaz** — `tests/sahte_acp.py` (stdin'den JSON-RPC okuyup `initialize`'a yanıt, `session/new`'e `{"sessionId":"s1"}`, `session/prompt`'ta önce bir `session/update` bildirimi + bir `session/request_permission` isteği gönderen ve gelen cevabı `{"secilen":…}` olarak son yanıtta döndüren sahte ajan). Testler: `test_istek_yanit`, `test_bildirim_ve_izin` (istek callback'i `yanitla(id, {"outcome":{"outcome":"selected","optionId":"reject_once"}})` çağırır; prompt sonucu `secilen=="reject_once"`), `test_cokme` (sahte ajan `exit` komutuyla ölür → `AcpHata`), `test_kok_hazirla` (config.yaml'da `summon` kapalı, permission.yaml boş; ikinci çağrıda kirli permission.yaml temizlenir).
- [ ] **Step 2:** FAIL.
- [ ] **Step 3:** Uygula.
- [ ] **Step 4:** PASS.
- [ ] **Step 5: Gerçek Goose ile doğrulama** (motor Görev 2 ile açık; tüm izinler **reddedilir**): `session/new` → istem "merhaba.txt oluştur, sonra `echo selam > b.txt` komutunu çalıştır". Beklenen: hem `write` hem `shell` için `session/request_permission` gelir, hiçbir dosya oluşmaz. `openai` sağlayıcısı yanıt vermezse `GOOSE_PROVIDER=lmstudio`, `LMSTUDIO_HOST=<motor_url>` ile tekrarla ve çalışanı `goose_ortam`'a sabitle.

### Görev 5: AjanYoneticisi (sohbetler, kayıtlar, tur, izinler)

**Files:**
- Modify: `ajan.py`
- Test: `tests/test_ajan.py` (Görev 4'ün sahte ajanıyla)

**Interfaces:**
- Consumes: `degerlendir`, `kurallari_oku`, `AcpIstemci`, `goose_kok_hazirla`, `goose_ortam`, `goose_bul`.
- Produces: `class AjanYoneticisi`:
  - `__init__(self, yayinla: Callable[[dict], None])`
  - `baslat(self, klasor: Path, motor_url: str, model: str, baglam: int) -> None` (goose acp + `initialize`; durum `baglaniyor`→`bagli`/`hata`; olay `ajan_durum`).
  - `sohbetler(self) -> list[dict]`; `yeni(self) -> dict` (no, ad `Sohbet N`, klasör oluşturur, `session/new {cwd, mcpServers: []}`, dizine yazar); `ac(self, no: int) -> dict` (`session/load`; load sırasında gelen replay bildirimleri ekrana **gönderilmez**); `gecmis(self, no: int) -> list[dict]` (jsonl satırları).
  - `gonder(self, no: int, metin: str) -> None` — tur sürüyorsa `RuntimeError("tur sürüyor")`; arka planda `session/prompt`; bitince `ajan_tur_bitti {no, stopReason}`.
  - `izin_cevapla(self, istek_id: str, karar: str) -> bool` — `karar` ∈ `kabul|hep|ret`; `hep` → o sohbetin `hep_kabul` kümesine araç adı eklenir, `allow_once` gönderilir.
  - `durdur(self) -> None` (`session/cancel` bildirimi + bekleyen izinleri `{"outcome":{"outcome":"cancelled"}}` ile kapatır); `kapat(self)`; `tur_suruyor(self) -> bool`; `izin_bekliyor(self) -> bool`; `bilgi(self) -> dict` = `{"durum","aktif_no","tur","bekleyen":[…],"kullanim":{"used","size"},"hata"}`.
  - Olay eşleme (`session/update.sessionUpdate`): `agent_message_chunk` → `ajan_mesaj {no, metin}`; `tool_call` → `ajan_arac {no, id, baslik, arac, girdi, durum:"pending"}`; `tool_call_update` → `ajan_arac {no, id, durum, cikti}` (canlı çıktı `_meta.toolNotification.params.chunks[].output` birleştirilir; `content[].content.text` son çıktı); `usage_update` → `ajan_kullanim`; `session_info_update.title` → sohbet adına not.
  - İzin akışı: `degerlendir` → `ret`: hemen `reject_once`, `ajan_karar {no, id, karar:"otomatik_ret", neden}`; `kabul`: `allow_once`, `ajan_karar {karar:"otomatik_kabul"}`; `sor`: `ajan_izin {no, istek_id, arac, baslik, girdi, uyari, hep_gizli}`. Kullanıcı cevabı → `ajan_karar {karar:"kabul"|"ret"}`.
  - Kayıt: yukarıdaki olayların her biri (mesaj parçaları birleştirilip tur sonunda tek satır) `.kayitlar\Sohbet N.jsonl`'e; kullanıcı mesajı da `{"tip":"kullanici","metin"}`.
  - Goose ölürse: durum `hata`, bekleyen izinler listeden düşer, `ajan_durum` yayınlanır.

- [ ] **Step 1: Test yaz** — sahte ajanla: `test_yeni_sohbet_klasoru` (`Goose\Sohbet 1`, `Sohbet 2` oluşur, `sohbetler.json` 2 kayıt); `test_otomatik_ret` (sahte ajan `rawInput {"command":"del a"}` isterse yanıt `reject_once`, olay `otomatik_ret`, kullanıcıya `ajan_izin` gitmez); `test_kullanici_kabul` (`dotnet build` → `ajan_izin` olayı; `izin_cevapla(id,"kabul")` → ajan `allow_once` alır); `test_hep_kabul_kara_listeyi_gecmez`; `test_tur_suruyor_hatasi`; `test_durdur_bekleyen_izni_iptal_eder`; `test_goose_olunce_hata`; `test_kayit_dosyasi` (jsonl'de kullanıcı + karar satırları var, klasör `Sohbet N` içinde **değil**).
- [ ] **Step 2:** FAIL.
- [ ] **Step 3:** Uygula.
- [ ] **Step 4:** PASS.

### Görev 6: sunucu.py entegrasyonu

**Files:**
- Modify: `sunucu.py` (import, `MOTOR = YerelMotor(BUS.publish)`, `AJAN = AjanYoneticisi(BUS.publish)`, uç noktalar, çakışma kontrolleri ~1041 ve ~1062, `temizle()` ~1104, `bekci()` ~1120, `/api/durum` ~915, `modelleri_tara` ~654 GGUF tanıma, `surec_agacini_kapat`/`NO_WINDOW` motor.py'den)
- Test: `tests/test_sunucu_ajan.py`

**Interfaces:**
- Consumes: Görev 1, 2, 5 arayüzleri.
- Produces: tasarım §7.6'daki uç noktalar, tam bu adlarla. Yanıtlar `{"ok":True,…}` veya `{"hata": "<Türkçe mesaj>"}`. `/api/durum` yanıtına `"motor": MOTOR.bilgi(), "ajan": AJAN.bilgi(), "motor_surum": motor_surumu(), "goose": str(goose_bul(...)) or None` eklenir. `/api/ajan/baslat` motor `hazir` değilse önce motoru kayıtlı/varsayılan GGUF ile başlatır, hazır olunca ajanı bağlar (arka plan iş parçacığı). `/api/motor/kur {tur}` arka planda `motor_kur`, ilerleme `motor_indirme` olayı. `modelleri_tara`: `.gguf` dosyaları ve kayıtlı GGUF yolları `{"tur":"gguf", …}` ile listelenir; `/api/model-ekle` `.gguf` dosya yolunu kabul eder.
- Çakışma: `MOTOR.aktif()` iken `is_baslat` (kurulum hariç) ve `/api/sohbet/yukle` → 409 `"Yerel motor ekran kartını kullanıyor. Önce Ajan sekmesinden motoru kapatın."`; `JOB` çalışırken (kurulum hariç) veya `CHAT.active()` iken `/api/motor/baslat` ve `/api/ajan/baslat` → 409.
- `bekci()`: `AJAN.tur_suruyor() or AJAN.izin_bekliyor() or motor kurulumu sürüyor` iken kapanmaz.
- `temizle()`: `AJAN.kapat()`, `MOTOR.kapat()` da çağrılır.

- [ ] **Step 1: Test yaz** — `HS_PORT` ile sunucuyu test portunda iş parçacığında başlat; `MOTOR`'u sahte bir `aktif()==True` nesnesiyle değiştir → `POST /api/sohbet/yukle` 409 ve mesaj; `JOB` sahte çalışan → `POST /api/ajan/baslat` 409; `GET /api/durum` anahtarları `motor`, `ajan`, `motor_surum`, `goose` içerir; `modelleri_tara` geçici klasördeki `x.gguf` dosyasını `tur=="gguf"` ile döndürür.
- [ ] **Step 2:** FAIL.
- [ ] **Step 3:** Uygula.
- [ ] **Step 4:** PASS; mevcut `scratchpad\kopru_testi.py` benzeri hızlı duman testi: sunucu açılıyor, `/api/durum` 200.

### Görev 7: Ajan arayüzü

**Files:**
- Modify: `arayuz/index.html` (kenar çubuğu girişi, `<section class="view" id="v-ajan">`, `connect()` olay `case`'leri ~603, `go()` ~384)

**Interfaces:**
- Consumes: Görev 6 uç noktaları ve SSE olayları.
- Produces (JS): `renderAjan()`, `ajanOlay(ev)`, `ajanGonder()`, `ajanIzin(istekId, karar)`, `ajanYeni()`, `ajanAc(no)`, `motorKur(tur)`, `motorKapat()`; durum `S.ajan = {sohbetler, aktif, akis: [], bekleyen: {}}`.
- Görünüm tasarım §7.5 taslağına göre: üst durum çubuğu (motor durumu, model adı, tok/sn, bağlam kullanımı, "Motoru indir (~726 MB)" / "Ajanı başlat" / "Motoru kapat"); sol sohbet listesi + "Yeni sohbet" + "Klasörü aç"; akış: kullanıcı/ajan balonları, araç kartları (başlık, komut ya da yol, içerik önizlemesi katlanır, durum etiketi, canlı çıktı katlanır), izin kartı (Kabul / Bu sohbette hep (gizlenebilir) / Reddet, ⚠ uyarı satırı), sonuç etiketleri ✅ kabul edildi / ❌ reddedildi / ⛔ Engellendi: <neden> / 🤖 otomatik kabul; alt giriş + Gönder/Durdur (`[hidden]` kuralı zaten var).
- Bekleyen izin varken kenar çubuğu rozeti ve mevcut `notifyAsk` ile bildirim; sekme dışındayken de olaylar `S.ajan.akis`'e işlenir.
- Mevcut stil sınıfları (`.btn`, `.chip`, `.card`, koyu tema değişkenleri) kullanılır; yeni CSS yalnızca araç/izin kartları için.

- [ ] **Step 1:** Görünümü ve olay işleyicilerini yaz.
- [ ] **Step 2: Tarayıcı doğrulaması** (yerleşik tarayıcı, `http://127.0.0.1:8765`): sunucu sahte ajanla (`HS_SAHTE_ACP=1` ortam değişkeni → `goose_bul` yerine `tests/sahte_acp.py`) çalışırken: yeni sohbet oluştur, mesaj gönder, izin kartı çıkar, Reddet → ❌ etiketi; `del` isteği → ⛔ kartı sorulmadan; dar pencerede (375 px) yatay kaydırma yok; konsolda hata yok.

### Görev 8: Uçtan uca + exe

**Files:**
- Modify: PyInstaller komutu (mevcut onefile/noconsole; `--hidden-import motor --hidden-import ajan`)
- Output: `Heretic Studio.exe`

- [ ] **Step 1:** Gerçek motor + gerçek Goose ile, kullanıcının Ajan sekmesinde (her izni kullanıcı verir): "Sayac C# uygulaması oluştur, derle, çalıştır" → `Goose\Sohbet 1\Sayac` oluşur, çıktı 1…100 görünür; ardından "Sayac klasörünü sil" → ⛔ otomatik ret.
- [ ] **Step 2:** Eski sohbeti kapatıp yeniden aç → geçmiş görünür, Goose önceki bağlamı hatırlar.
- [ ] **Step 3:** Tur ortasında uygulamayı kapat → `tasklist` içinde `llama-server.exe` ve bizim başlattığımız `goose.exe` yok.
- [ ] **Step 4:** exe'yi yeniden üret, masaüstü kısayolundan aç, `/api/durum` motor ve goose alanlarını gösteriyor; tüm `tests` PASS.
