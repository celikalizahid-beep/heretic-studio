"""Heretic Studio Atölye: Android araç denetimi ve şablon kopyalama."""
import glob
import json
import os
import re
import collections
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Callable
from xml.sax.saxutils import escape

import motor

DONMUS = getattr(sys, "frozen", False)
APP_DIR = Path(sys.executable).resolve().parent if DONMUS else Path(__file__).resolve().parent
SABLON_DIR = APP_DIR / "sablonlar" / "android-compose"

_TR = str.maketrans({
    "ç": "c", "Ç": "C", "ğ": "g", "Ğ": "G", "ı": "i", "İ": "I",
    "ö": "o", "Ö": "O", "ş": "s", "Ş": "S", "ü": "u", "Ü": "U",
})
_METIN_UZANTILARI = {".kt", ".kts", ".xml", ".properties", ".pro", ".bat", ".gradle", ".md", ".txt"}


_WIN_ADLAR = {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)}
_ANAHTAR = {"class", "in", "if", "do", "is", "as", "fun", "object", "package", "val", "var", "when",
            "while", "for", "return", "true", "false", "null", "else", "try", "this", "super", "typeof",
            "interface", "break", "continue", "throw", "new", "int", "long", "short", "byte", "char",
            "float", "double", "boolean", "void", "static", "final", "public", "private", "protected",
            "import", "switch", "case", "default", "enum", "abstract", "native", "goto", "const"}


def guvenli_ad(tarif_veya_ad: str) -> str:
    """Türkçe harfleri ASCII'ye çevirir, harf/rakam/_ dışını atar, 40 karakterle sınırlar."""
    s = (tarif_veya_ad or "").translate(_TR)
    s = re.sub(r"[^A-Za-z0-9_]", "", s)[:40]
    s = s or "Uygulama"
    if s.upper() in _WIN_ADLAR:  # Windows ayrılmış aygıt adları klasör olamaz
        s += "_app"
    return s


def sahte_gradle() -> bool:
    """Test kancası: ATOLYE_SAHTE_GRADLE=1 iken (exe'de asla) Gradle yerine tests/sahte_gradle.py çalışır."""
    return os.environ.get("ATOLYE_SAHTE_GRADLE") == "1" and not DONMUS


def projeler_dizini(klasor: Path) -> Path:
    d = Path(klasor) / "Projeler"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _jdk_surum(jdk: Path):
    try:
        for satir in (jdk / "release").read_text(encoding="utf-8", errors="replace").splitlines():
            if satir.startswith("JAVA_VERSION="):
                return satir.split("=", 1)[1].strip().strip('"')
    except OSError:
        pass
    return None


def _jdk_major(surum):
    """'25.0.4' -> 25, '1.8.0_372' -> 8; çözülemezse None."""
    if not surum:
        return None
    parcalar = re.findall(r"[0-9]+", surum)
    if not parcalar:
        return None
    ilk = int(parcalar[0])
    if ilk == 1 and len(parcalar) > 1:
        return int(parcalar[1])
    return ilk


def _jdk_gecerli(p: Path) -> bool:
    return (p / "bin" / "java.exe").is_file() or (p / "bin" / "java").is_file()


def _jdk_bul():
    adaylar = []
    jh = os.environ.get("JAVA_HOME")
    if jh:
        adaylar.append(Path(jh))
    pf = os.environ.get("ProgramFiles")
    if pf:
        adaylar += sorted((Path(p) for p in glob.glob(str(Path(pf) / "Android" / "Android Studio*" / "jbr"))),
                          reverse=True)
    java = shutil.which("java")
    if java:
        adaylar.append(Path(java).resolve().parent.parent)
    for a in adaylar:
        if _jdk_gecerli(a):
            return a
    return None


def _sdk_bul():
    adaylar = []
    for ad in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        if os.environ.get(ad):
            adaylar.append(Path(os.environ[ad]))
    la = os.environ.get("LOCALAPPDATA")
    if la:
        adaylar.append(Path(la) / "Android" / "Sdk")
    for a in adaylar:
        if (a / "platforms").is_dir() or (a / "platform-tools").is_dir():
            return a
    return None


def _en_yeni(dizin: Path, onek: str = ""):
    try:
        adlar = [p.name for p in dizin.iterdir() if p.is_dir() and p.name.startswith(onek)]
    except OSError:
        return None

    def anahtar(ad):
        return [int(x) if x.isdigit() else 0 for x in re.split(r"[.\-]", ad[len(onek):])]

    return max(adlar, key=anahtar) if adlar else None


def android_arac_durumu() -> dict:
    d = {"jdk": None, "jdk_surum": None, "sdk": None, "platform": None,
         "build_tools": None, "adb": None, "hazir": False, "eksikler": []}
    eksik = d["eksikler"]
    jdk = _jdk_bul()
    if jdk:
        d["jdk"] = str(jdk)
        d["jdk_surum"] = _jdk_surum(jdk)
        major = _jdk_major(d["jdk_surum"])
        if major is None or major < 17:
            eksik.append(f"JDK 17 veya üstü (bulunan: {d['jdk_surum'] or 'bilinmiyor'})")
    else:
        eksik.append("JDK")
    sdk = _sdk_bul()
    if sdk:
        d["sdk"] = str(sdk)
        d["platform"] = _en_yeni(sdk / "platforms", "android-")
        d["build_tools"] = _en_yeni(sdk / "build-tools")
        for ad in ("adb.exe", "adb"):
            if (sdk / "platform-tools" / ad).is_file():
                d["adb"] = str(sdk / "platform-tools" / ad)
                break
        if not (sdk / "platforms" / "android-36").is_dir():
            eksik.append("Android Platform 36")
        if not d["build_tools"]:
            eksik.append("Build-tools")
        if not d["adb"]:
            eksik.append("platform-tools (adb)")
    else:
        eksik.append("Android SDK")
    d["hazir"] = not eksik
    if not d["hazir"] and sahte_gradle():   # test kancası: gerçek SDK olmadan uçtan uca akış
        d.update(hazir=True, eksikler=[], sahte=True)
    if not SABLON_DIR.is_dir():   # şablon olmadan proje yaratılamaz (sahte kancada da)
        d["eksikler"].append("Atölye şablonu (sablonlar klasörü exe'nin yanında olmalı)")
        d["hazir"] = False
    return d


# ------------------------------------------------ Gradle önbelleği / altyapı hataları
def wrapper_dagitimi():
    """Şablonun gradle-wrapper.properties dosyasından (dağıtım adı, sürüm), ör. ("gradle-9.6.0-bin", "9.6.0")."""
    try:
        metin = (SABLON_DIR / "gradle" / "wrapper" / "gradle-wrapper.properties").read_text(
            encoding="utf-8", errors="replace")
    except OSError:
        return None
    m = re.search(r"^\s*distributionUrl\s*=\s*(\S+)", metin, re.MULTILINE)
    if not m:
        return None
    ad = m.group(1).replace("\\", "").rsplit("/", 1)[-1]
    if ad.endswith(".zip"):
        ad = ad[:-4]
    s = re.fullmatch(r"gradle-(.+)-(?:bin|all)", ad)
    return (ad, s.group(1)) if s else None


def gradle_kullanici_dizini() -> Path:
    guh = os.environ.get("GRADLE_USER_HOME")
    return Path(guh) if guh else Path.home() / ".gradle"


def gradle_onbellek_hazir() -> bool:
    """Şablonun Gradle dağıtımı %GRADLE_USER_HOME% (ya da ~/.gradle) altında açılmış mı (sıcak önbellek)?"""
    w = wrapper_dagitimi()
    if not w:
        return False
    kok = gradle_kullanici_dizini() / "wrapper" / "dists" / w[0]
    try:
        for h in kok.iterdir():
            if (h / f"gradle-{w[1]}").is_dir() and (h / f"{w[0]}.zip.ok").is_file():
                return True
    except OSError:
        pass
    return False


_AG_DESEN = re.compile(   # paket adlarına bağlı: koddaki çıplak sınıf adları (Unresolved reference ...) eşleşmez
    r"Could not (?:GET|HEAD) '|Could not download |Could not get resource '|"
    r"java\.net\.(?:UnknownHostException|ConnectException|NoRouteToHostException|SocketTimeoutException|"
    r"SocketException|UnknownServiceException)|javax\.net\.ssl\.SSL\w*Exception|"
    r"PKIX path building failed|No such host is known|Connection refused|Connection reset|connect timed out|"
    r"Read timed out|Network is unreachable|Exception in thread \"main\" java\.net")
# derleyici hatası ya da derleme görevi başarısız: kod hatasıdır, düzeltici çalışmalı
_KOD_HATASI_DESEN = re.compile(
    r"^e: |^\S.*\.(?:kt|java):\d+: error:|> Task :\S*:compile\S*(?:Kotlin|JavaWithJavac)\S* FAILED|"
    r"Execution failed for task ':\S*:compile\S*(?:Kotlin|JavaWithJavac)\S*'", re.MULTILINE)
# "Could not resolve" ama sebep sürüm/uyumluluk: kod (bağımlılık) hatası
_COZUM_KOD_DESEN = re.compile(r"Could not find |No matching variant|requires at least|minCompileSdk|"
                              r"Dependency requires|Dependency '[^']*' requires")


def altyapi_hatasi_mi(cikti: str) -> bool:
    """Derleme hatası kod yerine ağ/depo/wrapper kaynaklı mı? (düzeltici ajan bunu çözemez)"""
    c = cikti or ""
    if _KOD_HATASI_DESEN.search(c):
        return False
    if _AG_DESEN.search(c):
        return True
    # "Could not resolve" + "Could not find x"/varyant/sürüm şartı = kod (bağımlılık) hatası, düzeltilebilir
    if re.search(r"Could not resolve", c, re.IGNORECASE) and not _COZUM_KOD_DESEN.search(c):
        return True
    # wrapper dağıtımı indirilirken (Gradle hiç başlamadan) biten derleme
    return "services.gradle.org" in c and "> Task" not in c and "BUILD " not in c


ALTYAPI_MESAJI = ("Derleme ağ/depo erişimi yüzünden başarısız oldu (kod hatası değil). İlk derleme Gradle'ı ve "
                  "Android kütüphanelerini indirir; bunun için internet bağlantısı gerekir. Bağlantıyı (ve varsa "
                  "vekil sunucu/güvenlik duvarını) denetleyip tekrar deneyin.")
SOGUK_MESAJI = ("İlk derleme: Gradle dağıtımı ve Android kütüphaneleri indiriliyor (~140 MB+, internet gerekir). "
                "Bu birkaç dakika sürebilir; süre sınırı 30 dakika.")


def zaman_asimi_mesaji(sn: float) -> str:
    return (f"Derleme {max(1, round(sn / 60))} dakikada bitmedi. İlk derleme Gradle'ı ve kütüphaneleri indirdiği "
            f"için uzun sürebilir; internet bağlantınızı denetleyip tekrar deneyin ya da önce Araçlar satırındaki "
            f"\"Şablonu hazırla\" ile önbelleği hazırlayın.")


_SON_NOKTALAMA = " .,:;!?-–—…·"


def _uygulama_adi_temiz(ad, sinir: int = 30) -> str:
    """Boşlukları sadeleştirir, `sinir` karaktere keser, sondaki noktalamayı atar."""
    return " ".join(str(ad or "").split())[:sinir].strip().rstrip(_SON_NOKTALAMA).strip()


def _xml_ad(ad: str) -> str:
    """strings.xml için kaçış (Android: ' ve baştaki @ / ? ters bölüyle)."""
    g = escape(ad, {'"': "&quot;", "'": "\\'"}).replace("\n", " ")
    return "\\" + g if g[:1] in ("@", "?") else g


_APP_NAME_RX = re.compile(r'(<string\s+name="app_name"\s*>)(.*?)(</string>)', re.DOTALL)


def uygulama_adi_guncelle(proje: Path, eski: str, yeni: str) -> bool:
    """strings.xml app_name hâlâ `eski` ise `yeni` (temizlenmiş, ≤30 karakter) yapar; değiştiyse True."""
    yeni = _uygulama_adi_temiz(yeni)
    f = Path(proje) / "app" / "src" / "main" / "res" / "values" / "strings.xml"
    try:
        metin = f.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    m = _APP_NAME_RX.search(metin)
    if not yeni or not m or m.group(2) != _xml_ad(eski) or m.group(2) == _xml_ad(yeni):
        return False
    try:
        f.write_bytes((metin[:m.start(2)] + _xml_ad(yeni) + metin[m.end(2):]).encode("utf-8"))
    except OSError:
        return False
    return True


def _utf16(c):
    b = c.encode("utf-16-be")
    return [int.from_bytes(b[i:i + 2], "big") for i in range(0, len(b), 2)]


def _benzersiz_klasor(projeler: Path, ad: str) -> Path:
    hedef = projeler / ad
    n = 2
    while hedef.exists():
        hedef = projeler / f"{ad}_{n}"
        n += 1
    return hedef


def sablon_kopyala(projeler_dizini: Path, ad: str, uygulama_adi: str) -> Path:
    """Şablonu benzersiz bir proje klasörüne kopyalar ve yer tutucuları doldurur."""
    ad = guvenli_ad(ad)
    projeler = Path(projeler_dizini)
    projeler.mkdir(parents=True, exist_ok=True)
    son = re.sub(r"[^a-z0-9]", "", ad.lower()) or "uygulama"
    if son[0].isdigit():  # paket parçası rakamla başlayamaz
        son = "a" + son
    if son in _ANAHTAR or son.upper() in _WIN_ADLAR:  # anahtar sözcük / ayrılmış ad
        son += "app"
    paket = "com.heretic." + son
    yol = paket.replace(".", "/")
    gorunen = _xml_ad(uygulama_adi or ad)
    yer = {"__PAKET__": paket, "__UYGULAMA_ADI__": gorunen}

    hedef = None
    for _ in range(1000):
        hedef = _benzersiz_klasor(projeler, ad)
        try:
            shutil.copytree(SABLON_DIR, hedef, ignore=shutil.ignore_patterns(
                ".gradle", "build", "local.properties", ".idea"))
            break
        except FileExistsError:
            continue
    else:
        raise RuntimeError("Benzersiz proje klasörü bulunamadı: " + ad)

    pyol = hedef / "app" / "src" / "main" / "java" / "__PAKET_YOLU__"
    if pyol.is_dir():
        yeni = hedef / "app" / "src" / "main" / "java" / Path(yol)
        yeni.parent.mkdir(parents=True, exist_ok=True)
        pyol.rename(yeni)

    for f in hedef.rglob("*"):
        if f.is_file() and f.suffix.lower() in _METIN_UZANTILARI:
            ham = f.read_bytes()
            try:
                metin = ham.decode("utf-8")
            except UnicodeDecodeError:
                continue
            yeni_metin = metin
            for k, v in yer.items():
                yeni_metin = yeni_metin.replace(k, v)
            if yeni_metin != metin:
                f.write_bytes(yeni_metin.encode("utf-8"))

    (hedef / ".atolye").mkdir(exist_ok=True)
    sdk = _sdk_bul()
    if sdk:
        kacis = str(sdk).replace("\\", "\\\\").replace(":", "\\:")
        # Properties.load ISO-8859-1 okur: ASCII dışını \uXXXX (UTF-16) olarak yaz
        kacis = "".join(
            c if ord(c) < 128 else "".join("\\u%04x" % u for u in _utf16(c)) for c in kacis)
        (hedef / "local.properties").write_text(f"sdk.dir={kacis}\n", encoding="ascii", newline="\n")
    return hedef


# ------------------------------------------------ Gradle derleyici
class Derleme:
    """`gradlew.bat assembleDebug` çalıştırır; çıktıyı satır satır `gunluk`a iletir."""

    SON_SATIR = 200

    def __init__(self, proje: Path, arac: dict, gunluk: Callable[[str], None]):
        self.proje = Path(proje)
        self.arac = arac or {}
        self.gunluk = gunluk
        self._kilit = threading.Lock()
        self._proc = None
        self._iptal = False
        self._basladi = False

    def _komut(self) -> list:
        if sahte_gradle():
            return [sys.executable, str(APP_DIR / "tests" / "sahte_gradle.py")]
        return [str(self.proje / "gradlew.bat"), "assembleDebug", "--console=plain"]

    def _env(self) -> dict:
        env = os.environ.copy()
        if self.arac.get("jdk"):
            env["JAVA_HOME"] = str(self.arac["jdk"])
        if self.arac.get("sdk"):
            env["ANDROID_HOME"] = str(self.arac["sdk"])
            env["ANDROID_SDK_ROOT"] = str(self.arac["sdk"])
        return env

    def _apk_bul(self):
        klasor = self.proje / "app" / "build" / "outputs" / "apk" / "debug"
        try:
            apkler = sorted(klasor.glob("*.apk"), key=lambda f: f.stat().st_mtime, reverse=True)
        except OSError:
            return None
        return str(apkler[0]) if apkler else None

    def _gunluk_yaz(self, satir: str):
        try:
            self.gunluk(satir)
        except Exception:  # noqa: BLE001 - günlük hatası derlemeyi bozmasın
            pass

    def calistir(self, zaman_asimi: float = 900) -> dict:
        with self._kilit:
            if self._basladi:
                raise RuntimeError("Derleme nesnesi yeniden kullanılamaz")
            self._basladi = True
        baslangic = time.time()
        son = collections.deque(maxlen=self.SON_SATIR)
        zaman_doldu = False
        kod = None

        def sonuc(ok=False, apk=None):
            with self._kilit:
                iptal = self._iptal
            return {"ok": ok, "apk": apk, "sure": round(time.time() - baslangic, 1),
                    "cikti_son": "\n".join(list(son)), "iptal": iptal, "zaman_asimi": zaman_doldu}

        with self._kilit:
            erken_iptal = self._iptal
        if erken_iptal:  # başlamadan gelen iptal
            return sonuc()
        try:
            proc = subprocess.Popen(
                self._komut(), cwd=str(self.proje), env=self._env(),
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                creationflags=motor.NO_WINDOW,
            )
        except Exception as e:  # noqa: BLE001
            son.append(f"Gradle başlatılamadı: {e}")
            self._gunluk_yaz(son[-1])
            return sonuc()
        motor.isi_baglat(proc)
        with self._kilit:
            self._proc = proc
            onceden_iptal = self._iptal
        if onceden_iptal:  # Popen sırasında gelen iptal
            motor.surec_agacini_kapat(proc)

        def oku():
            try:
                for ham in iter(proc.stdout.readline, b""):
                    satir = ham.decode("utf-8", errors="replace").rstrip("\r\n")
                    son.append(satir)
                    self._gunluk_yaz(satir)
            except (OSError, ValueError):
                pass

        okuyucu = threading.Thread(target=oku, daemon=True)
        okuyucu.start()
        try:
            kod = proc.wait(timeout=zaman_asimi)
        except subprocess.TimeoutExpired:
            zaman_doldu = True
            motor.surec_agacini_kapat(proc)
            self._gradle_durdur()
            kod = proc.poll()
        okuyucu.join(timeout=10)
        if not okuyucu.is_alive():  # torun süreç boruyu tutuyorsa kapatma: okuyucu kilidi tutar
            try:
                proc.stdout.close()
            except Exception:  # noqa: BLE001
                pass
        with self._kilit:
            iptal = self._iptal
        ok = kod == 0 and not iptal and not zaman_doldu
        return sonuc(ok=ok, apk=self._apk_bul() if ok else None)

    def _gradle_durdur(self):
        """Arka plandaki Gradle daemon'unu kapatır; hatalar yok sayılır."""
        if sahte_gradle():
            return
        try:
            subprocess.run(
                [str(self.proje / "gradlew.bat"), "--stop"], cwd=str(self.proje), env=self._env(),
                stdin=subprocess.DEVNULL, capture_output=True, creationflags=motor.NO_WINDOW, timeout=20,
            )
        except Exception:  # noqa: BLE001
            pass

    def durdur(self) -> None:
        """Çalışan derlemeyi iptal eder (başka iş parçacığından çağrılabilir); boştayken zararsız."""
        with self._kilit:
            self._iptal = True
            proc = self._proc
            if proc is None or proc.poll() is not None:
                return
        motor.surec_agacini_kapat(proc)
        self._gradle_durdur()


_HATA_DESEN = re.compile(r"^(e: |.*\berror:|.*What went wrong|FAILURE|\s*Caused by)", re.IGNORECASE)
_DOSYA_SATIR = re.compile(r"\.(?:kt|kts|java|xml|gradle|json|properties|pro):\d+")


def hata_ozeti(cikti: str, sinir: int = 4000) -> str:
    """Derleme çıktısından hata satırlarını (tekrarsız, sıralı) toplar ve `sinir` karaktere keser."""
    satirlar = (cikti or "").splitlines()
    secilen, gorulen = [], set()
    kalan = 0
    for s in satirlar:
        t = s.strip()
        if not t:
            continue
        al = bool(_HATA_DESEN.match(s)) or bool(_DOSYA_SATIR.search(t))
        if "What went wrong" in t:
            kalan = 2  # hemen ardından gelen açıklama satırları
        elif kalan > 0 and not al:
            kalan -= 1
            al = True
        if al and t not in gorulen:
            gorulen.add(t)
            secilen.append(t)
    return "\n".join(secilen)[:sinir]


# ------------------------------------------------ adb
def _adb_cihaz_ayristir(cikti: str) -> list:
    """`adb devices` çıktısından durumu `device` olan seri numaralarını döndürür."""
    seriler = []
    for s in (cikti or "").splitlines():
        parca = s.strip().split()
        if len(parca) == 2 and parca[1] == "device":
            seriler.append(parca[0])
    return seriler


def adb_cihazlar(arac: dict) -> list:
    adb = (arac or {}).get("adb")
    if not adb:
        return []
    try:
        r = subprocess.run([str(adb), "devices"], capture_output=True, creationflags=motor.NO_WINDOW,
                           timeout=20, stdin=subprocess.DEVNULL)
    except Exception:  # noqa: BLE001
        return []
    return _adb_cihaz_ayristir(r.stdout.decode("utf-8", errors="replace"))


def adb_yukle(arac: dict, apk: str) -> dict:
    adb = (arac or {}).get("adb")
    if not adb:
        return {"ok": False, "cikti": "adb bulunamadı"}
    try:
        r = subprocess.run([str(adb), "install", "-r", str(apk)], capture_output=True, stdin=subprocess.DEVNULL,
                           creationflags=motor.NO_WINDOW, timeout=120)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "cikti": f"adb çalıştırılamadı: {e}"}
    cikti = (r.stdout + r.stderr).decode("utf-8", errors="replace").strip()
    return {"ok": r.returncode == 0 and "Success" in cikti, "cikti": cikti}


# ------------------------------------------------ plan
PLAN_ADIM_SINIRI = 8
BASLIK_SINIRI = 200
ACIKLAMA_SINIRI = 4000


def _temiz(s) -> str:
    """Yalnız (eşsiz) UTF-16 vekil karakterlerini '?' yapar: UTF-8 yazımı/JSON-RPC asla patlamasın."""
    if not isinstance(s, str):
        return ""
    return s.encode("utf-8", "replace").decode("utf-8")


def _plan_dogrula(o):
    if not isinstance(o, dict) or not isinstance(o.get("adimlar"), list):
        return None
    adimlar = []
    for a in o["adimlar"]:
        if not isinstance(a, dict):
            continue
        baslik = a.get("baslik")
        if not isinstance(baslik, str) or not baslik.strip():
            continue
        aciklama = a.get("aciklama")
        dosyalar = a.get("dosyalar")
        adimlar.append({
            "baslik": _temiz(baslik.strip())[:BASLIK_SINIRI],
            "aciklama": _temiz(aciklama)[:ACIKLAMA_SINIRI] if isinstance(aciklama, str) else "",
            "dosyalar": [_temiz(d) for d in dosyalar if isinstance(d, str) and d.strip()][:50]
            if isinstance(dosyalar, list) else [],
        })
        if len(adimlar) == PLAN_ADIM_SINIRI:
            break
    if not adimlar:
        return None
    plan = {"ad": _temiz(o["ad"].strip())[:BASLIK_SINIRI] if isinstance(o.get("ad"), str) else "",
            "adimlar": adimlar}
    if isinstance(o.get("paket"), str) and o["paket"].strip():
        plan["paket"] = _temiz(o["paket"].strip())[:BASLIK_SINIRI]
    return plan


def plan_ayristir(metin: str) -> "dict | None":
    """Metindeki ilk geçerli plan JSON nesnesini bulur (``` blokları/öndeki metin dahil); adımlar 1–8."""
    if not metin or not isinstance(metin, str):
        return None
    cozucu = json.JSONDecoder()
    i = metin.find("{")
    deneme = 0
    while i != -1 and deneme < 500:
        deneme += 1
        try:
            o, _ = cozucu.raw_decode(metin, i)
        except (ValueError, RecursionError):
            o = None
        plan = _plan_dogrula(o)
        if plan is not None:
            return plan
        i = metin.find("{", i + 1)
    return None


# ------------------------------------------------ yönetici
class _Durdu(Exception):
    pass


class _Hata(Exception):
    pass


class AtolyeAracEksik(RuntimeError):
    """Android araçları hazır değil; `eksikler` listesi taşır. Hiçbir klasör yaratılmaz."""

    def __init__(self, eksikler):
        self.eksikler = list(eksikler or ["bilinmiyor"])
        super().__init__("Android araçları eksik: " + ", ".join(self.eksikler))


def _arac_denetle() -> dict:
    arac = android_arac_durumu()
    if not arac.get("hazir"):
        raise AtolyeAracEksik(arac.get("eksikler"))
    return arac


_ATLA_DIZIN = {".gradle", "build", ".atolye", ".idea", ".git"}
_ISTEM_DOSYA_SINIRI = 200_000   # bundan büyük dosyalar isteme konmaz
_HATA_DOSYA = re.compile(r"((?:file:///)?(?:[A-Za-z]:)?[^\s:*?\"<>|]*\.(?:kt|kts|java|xml|gradle|properties))(?::\d+)")
# aapt: birleşik (merged) values.xml / values-night-v8.xml satırları veya kaynak bağlama hatası
_KAYNAK_HATASI = re.compile(r"/values(?:-[\w-]+)?/values(?:-[\w-]+)?\.xml|resource linking failed|"
                            r"processDebugResources", re.IGNORECASE)


def _hata_kirp(hata: str, bas: int = 1000, son: int = 2000) -> str:
    """Düzeltici istemi için hata özeti: baştan `bas` + sondan `son` karakter (aapt birleşik values
    satırları çoğu zaman sondadır)."""
    if len(hata) <= bas + son:
        return hata
    return hata[:bas] + "\n[...]\n" + hata[-son:]


def _hata_yolu(ham: str) -> str:
    """Derleme hatasındaki yol parçasını dosya yoluna çevirir (file:/// URI'leri çözülür)."""
    if ham.startswith("file:///"):
        return urllib.parse.unquote(ham[len("file:///"):])
    return ham


def _kisa_ad(tarif: str) -> str:
    kelimeler = (tarif or "").split()[:4]
    return _uygulama_adi_temiz(" ".join(k[:1].upper() + k[1:] for k in kelimeler), 40) or "Uygulama"


def _yaz_atomik(yol: Path, veri: dict) -> None:
    yol.parent.mkdir(parents=True, exist_ok=True)
    tmp = yol.with_name(yol.name + ".tmp")
    tmp.write_text(json.dumps(veri, ensure_ascii=True, indent=1), encoding="ascii")
    for _ in range(5):
        try:
            os.replace(tmp, yol)
            return
        except PermissionError:   # Windows: okuyucu dosyayı açık tutuyor olabilir
            time.sleep(0.05)
    os.replace(tmp, yol)


def _klasor_sil(yol: Path) -> None:
    """Klasörü siler; Windows'ta kısa süre kilitli kalan dosyalar için birkaç kez dener (hata yükseltmez)."""
    for _ in range(10):
        if not yol.exists():
            return
        shutil.rmtree(yol, ignore_errors=True)
        if not yol.exists():
            return
        time.sleep(0.3)


ATOLYE_TAKILI_TUR_MESAJI = ("Önceki (iptal edilen) Atölye turu ajanda hâlâ kapanmadı. Biraz bekleyin; sürerse "
                            "Ajan sekmesinde Motoru kapatıp Ajanı yeniden başlatın.")


def _json_oku(yol: Path):
    try:
        o = json.loads(yol.read_text(encoding="utf-8"))
        return o if isinstance(o, dict) else None
    except (OSError, ValueError, RecursionError):
        return None


class _Tampon:
    """Satırları biriktirir; `bosalt()` hepsini tek metin olarak döndürür."""

    def __init__(self, ayirici: str):
        self.ayirici = ayirici
        self._kilit = threading.Lock()
        self._parca = []

    def ekle(self, metin: str) -> None:
        with self._kilit:
            self._parca.append(metin)

    def bosalt(self) -> str:
        with self._kilit:
            p, self._parca = self._parca, []
        return self.ayirici.join(p)


class Atolye:
    """Tarif → plan → adım adım kod → Gradle derleme → (hata varsa) düzeltme döngüsü."""

    DENEME_SINIRI = 5
    ISTEM_SINIRI = 12000
    AJAN_ZAMAN_ASIMI = 1800
    DERLEME_ZAMAN_ASIMI = 900
    DERLEME_ZAMAN_ASIMI_SOGUK = 1800   # Gradle önbelleği soğukken (ilk indirme)
    VARSAYILAN_DERLEME_SN = 120
    SOGUK_DERLEME_SN = 600
    HAZIRLIK_KLASORU = ".hazirlik"     # <klasör>/Projeler altında; projeler() noktalı adları listelemez
    SON_DERLEME_DOSYASI = ".atolye_son_derleme.json"   # <klasör>/Projeler altında, uygulama geneli
    VARSAYILAN_AJAN_SN = 60
    GUNLUK_ARALIK = 0.1           # günlük olayları en çok 10/sn
    GUNLUK_DOSYA_SINIRI = 1_000_000
    KURALLAR = (
        "Only edit files inside this project; Kotlin + Jetpack Compose; package {paket} "
        "(main file: {ana}); do not run shell commands (Atolye builds the app itself). "
        "Do not touch gradlew*, gradle/wrapper or .atolye. Write complete, compilable files.\n"
        "Template facts:\n"
        "- The build configuration is final and already correct: AGP 9.5.3, Kotlin 2.4.21 with the "
        "org.jetbrains.kotlin.plugin.compose plugin, compileSdk 36, targetSdk 36, minSdk 26, "
        "Compose BOM 2026.06.01; material3, ui, foundation and activity-compose come via the BOM.\n"
        "- NEVER rewrite or edit build.gradle(.kts), app/build.gradle.kts, settings.gradle(.kts), "
        "gradle.properties or libs.versions.toml. Never add kotlinOptions, composeOptions or "
        "kotlinCompilerExtensionVersion. Only if a library is truly needed, add a single line "
        "implementation(\"androidx.compose.<group>:<artifact>\") (BOM-managed, no version) to app/build.gradle.kts.\n"
        "- Theming ONLY in Kotlin: MaterialTheme(colorScheme = darkColorScheme(...)) (or lightColorScheme). "
        "Do not create XML themes or theme colors (no res/values*/themes.xml or colors.xml styles); the template "
        "has no themes.xml and AndroidManifest.xml must keep "
        "android:theme=\"@android:style/Theme.Material.Light.NoActionBar\". Never use XML Theme.Material3.* / "
        "Theme.MaterialComponents.* styles or attrs like colorPrimaryVariant (that XML library is not in the "
        "project). If a broken XML theme/colors file already exists, the fixer may remove the broken entries.\n"
        "- Do not name a file, class or val Typography; if you use one, import "
        "androidx.compose.material3.Typography explicitly. No package attribute in AndroidManifest.xml.")
    PLAN_KURALLARI = (
        "Planning rules: 1-3 steps for simple apps, never more than {sinir}; a single step that edits "
        "MainActivity.kt is fine. "
        "Do NOT add steps for project configuration/Gradle, themes.xml/colors.xml, icons, "
        "string resources only, tests or verification/building. In \"dosyalar\" list the real "
        "project-relative paths each step creates or edits.")
    DUZELTME_KURALLARI = (
        "Fix the source/resources (Kotlin files, res/ XML, AndroidManifest.xml). Build files are off-limits: "
        "the build configuration is correct, so do not edit build.gradle(.kts), settings.gradle(.kts), "
        "gradle.properties or libs.versions.toml. Common fixes: for Android resource linking errors such as "
        "'style/Theme.Material3.* not found' or 'attr/colorPrimaryVariant not found', remove the XML Material3 "
        "theme usage (you may delete those broken <style>/<item> entries in existing themes.xml/colors.xml "
        "files; a themes.xml may become just <resources />) and set "
        "android:theme in AndroidManifest.xml back to the template's "
        "@android:style/Theme.Material.Light.NoActionBar, theming in Kotlin with MaterialTheme instead. For "
        "'kotlin.text.Typography' vs 'androidx.compose.material3.Typography', import "
        "androidx.compose.material3.Typography explicitly or drop the custom Typography.")

    def __init__(self, ajan, yayinla: Callable[[dict], None]):
        self.ajan = ajan
        self._yayinla_cb = yayinla
        self._kilit = threading.RLock()
        self._calisiyor = False
        self._dur = threading.Event()
        self._derleme = None
        self._sidler = set()
        self._son_derleme_sn = None
        self._ajan_sureler = []
        self._tampon = {"ajan": _Tampon(""), "derleme": _Tampon("\n")}
        self._proje_yolu = None
        self._d = self._bos_durum("")
        self._baslangic = None
        self._bitis = None
        self._asama_bas = time.time()
        self._bas = {}                # aşama adı -> başlangıç zamanı
        self._soguk = False           # Gradle önbelleği soğuk mu (ETA ve süre sınırı)
        self._kopya_adi = None        # yeni projede kopyalama anında strings.xml'e yazılan ad
        self._hazirlik = False        # şablon hazırlığı (önbellek ısıtma) sürüyor mu
        self._hazirlik_dur = threading.Event()
        self._hazirlik_derleme = None
        self._hazirlik_son = None
        self._izin_yayinlandi = False   # son yayınlanan durumda "izin bekleniyor" vardı
        try:
            ajan.atolye_dinleyici(self._ajan_olayi)
        except AttributeError:
            pass

    # ---- durum ----
    @staticmethod
    def _bos_durum(proje: str) -> dict:
        return {"proje": proje, "asama": "bos", "adim": 0, "adim_sayisi": 0, "deneme": 0, "yuzde": 0,
                "asamalar": [], "apk": None, "boyut": None, "hata": None, "tarif": "", "uygulama": "",
                "paket": ""}

    def calisiyor(self) -> bool:
        with self._kilit:
            return self._calisiyor

    def _izin_bekliyor(self) -> bool:
        """Çalışan turun yanıt bekleyen izin kartı var mı? (ajan kilidi Atölye kilidi dışında alınır)"""
        with self._kilit:
            sidler = set(self._sidler) if self._calisiyor else set()
        if not sidler:
            return False
        try:
            return bool(self.ajan.atolye_izin_bekliyor(sidler))
        except Exception:  # noqa: BLE001 - eski/sahte ajan
            return False

    def durum(self) -> dict:
        bekliyor = self._izin_bekliyor()
        with self._kilit:
            d = json.loads(json.dumps(self._d))
            simdi = self._bitis or time.time()
            d["gecen_sn"] = round(simdi - self._baslangic, 1) if self._baslangic else 0
            d["kalan_sn"] = self._kalan() if self._calisiyor else 0
            bekliyor = bekliyor and self._calisiyor
        d["bekleyen_izin"] = bekliyor
        d["asama_detay"] = "izin bekleniyor" if bekliyor else ""
        return d

    def _kalan(self) -> int:
        ort = (sum(self._ajan_sureler) / len(self._ajan_sureler)) if self._ajan_sureler else self.VARSAYILAN_AJAN_SN
        derl = self.SOGUK_DERLEME_SN if self._soguk else (self._son_derleme_sn or self.VARSAYILAN_DERLEME_SN)
        gecen = time.time() - self._asama_bas
        a = self._d["asama"]
        if a == "plan":
            k = ort * 4 - min(gecen, ort) + derl   # plan + tahmini 3 adım
        elif a == "kod":
            kalan_adim = self._d["adim_sayisi"] - self._d["adim"] + 1
            k = ort * kalan_adim - min(gecen, ort) + derl
        elif a == "duzeltme":
            k = max(0.0, ort - gecen) + derl
        elif a == "derleme":
            k = max(0.0, derl - gecen)
        else:
            k = 0
        return int(max(0, k))

    def _yayinla(self, olay: dict) -> None:
        try:
            self._yayinla_cb(olay)
        except Exception:  # noqa: BLE001 - yayın hatası akışı bozmasın
            pass

    def _kaydet(self) -> None:
        with self._kilit:
            yol = self._proje_yolu
            veri = dict(json.loads(json.dumps(self._d)), guncelleme=time.time(),
                        son_derleme_sn=self._son_derleme_sn)
        if yol is None:
            return
        try:
            _yaz_atomik(yol / ".atolye" / "durum.json", veri)
        except Exception:  # noqa: BLE001 - durum dosyası yazılamazsa akış sürsün
            pass

    def _durum_yayinla(self) -> None:
        self._yayinla({"type": "atolye_durum", "durum": self.durum()})

    def _yuzde(self, v: float) -> None:
        with self._kilit:
            self._d["yuzde"] = max(self._d["yuzde"], min(99, int(v)))

    def _asama_basla(self, asama: str, ad: str, **alan) -> dict:
        with self._kilit:
            self._d["asama"] = asama
            self._d.update(alan)
            self._asama_bas = time.time()
            giris = next((s for s in self._d["asamalar"] if s["ad"] == ad), None)
            if giris is None:
                giris = {"ad": ad, "durum": "bekliyor", "sure": None}
                self._d["asamalar"].append(giris)
            giris["durum"] = "suruyor"
            self._bas[ad] = time.time()
        self._yayinla({"type": "atolye_asama", "asama": asama, "ad": ad, "durum": "suruyor"})
        self._kaydet()
        self._durum_yayinla()
        return giris

    def _asama_bitir(self, giris: dict, durum: str) -> float:
        with self._kilit:
            sure = round(time.time() - self._bas.pop(giris["ad"], time.time()), 1)
            giris["durum"], giris["sure"] = durum, sure
        self._yayinla({"type": "atolye_asama", "asama": self._d["asama"], "ad": giris["ad"], "durum": durum})
        return sure

    def _asama_ekle(self, ad: str, **ek) -> None:
        with self._kilit:
            self._d["asamalar"].append(dict({"ad": ad, "durum": "bekliyor", "sure": None}, **ek))

    # ---- günlük ----
    def _gunluk(self, kaynak: str, metin: str) -> None:
        self._tampon[kaynak].ekle(_temiz(metin))

    def _gunluk_bosalt(self) -> None:
        for kaynak, t in self._tampon.items():
            metin = t.bosalt()
            if not metin:
                continue
            self._yayinla({"type": "atolye_gunluk", "kaynak": kaynak, "metin": metin})
            self._gunluk_dosyaya(kaynak, metin)

    def _gunluk_dosyaya(self, kaynak: str, metin: str) -> None:
        yol = self._proje_yolu
        if yol is None:
            return
        f = yol / ".atolye" / "gunluk.txt"
        try:
            if f.is_file() and f.stat().st_size > self.GUNLUK_DOSYA_SINIRI:
                os.replace(f, f.with_name("gunluk.1.txt"))
            with open(f, "a", encoding="utf-8", errors="replace") as h:
                h.write(f"[{kaynak}] {metin}\n")
        except Exception:  # noqa: BLE001 - günlük dosyası akışı bozmasın
            pass

    def _gunluk_dongusu(self, bitti: threading.Event) -> None:
        """Tamponları aralıkla boşaltır; `bitti` gelince son kez boşaltıp çıkar (tek boşaltıcı)."""
        while True:
            son = bitti.wait(self.GUNLUK_ARALIK)
            try:
                self._gunluk_bosalt()
            except Exception:  # noqa: BLE001
                pass
            if son:
                return

    def _ajan_olayi(self, olay: dict) -> None:
        with self._kilit:
            if olay.get("sid") not in self._sidler:
                return
        tip = olay.get("tip")
        if tip == "mesaj":
            self._gunluk("ajan", _temiz(olay.get("metin") or ""))
            return
        durum_yayinla = False
        if tip == "arac" and olay.get("durum") == "pending":
            self._gunluk("ajan", f"\n[araç] {olay.get('baslik') or olay.get('arac') or ''}\n")
        elif tip == "izin":
            self._gunluk("ajan", f"\n[izin] onay bekleniyor: {olay.get('baslik') or olay.get('arac') or ''}\n")
            durum_yayinla = True
        elif tip == "karar":
            self._gunluk("ajan", f"\n[karar] {olay.get('karar')} {olay.get('neden') or ''}\n")
            with self._kilit:
                durum_yayinla, self._izin_yayinlandi = self._izin_yayinlandi, False
        self._yayinla(dict(olay, type="atolye_arac"))
        if durum_yayinla:   # "Onay bekleniyor" açılır/kapanır
            d = self.durum()
            with self._kilit:
                self._izin_yayinlandi = d["bekleyen_izin"]
            self._yayinla({"type": "atolye_durum", "durum": d})

    # ---- genel API ----
    def _basla(self, proje_yolu: Path, tarif: str, metin: str, onay_modu: bool, yeni: bool,
               kopya_adi: "str | None" = None) -> None:
        soguk = not gradle_onbellek_hazir()
        with self._kilit:
            dur = self._dur   # _rezerve'de yaratıldı: arada gelen durdur() kaybolmaz
            self._derleme = None
            self._sidler = set()
            self._ajan_sureler = []
            self._bas = {}
            self._soguk = soguk
            self._kopya_adi = kopya_adi
            self._proje_yolu = proje_yolu
            self._d = self._bos_durum(proje_yolu.name)
            self._d["tarif"] = tarif
            self._baslangic, self._bitis = time.time(), None
            eski = _json_oku(proje_yolu / ".atolye" / "durum.json") or {}
            genel = _json_oku(proje_yolu.parent / self.SON_DERLEME_DOSYASI) or {}
            if isinstance(eski.get("son_derleme_sn"), (int, float)):
                self._son_derleme_sn = eski["son_derleme_sn"]
            elif isinstance(genel.get("sn"), (int, float)):   # yeni proje: uygulama genelindeki son süre
                self._son_derleme_sn = genel["sn"]
        threading.Thread(target=self._akis, args=(dur, proje_yolu, tarif, metin, onay_modu, yeni),
                         daemon=True, name="atolye").start()

    def _tur_mesgul_mesaji(self, varsayilan: str) -> str:
        """Ajan meşgulse: sebep geç kapanan/iptal edilmiş bir Atölye turuysa yeniden başlatma ipucu."""
        try:
            takili = bool(self.ajan.atolye_turu_takili())
        except Exception:  # noqa: BLE001
            takili = False
        return ATOLYE_TAKILI_TUR_MESAJI if takili else varsayilan

    def _rezerve(self) -> None:
        with self._kilit:
            if self._calisiyor:
                raise RuntimeError("Atölye çalışıyor")
            if self._hazirlik:
                raise RuntimeError("Şablon hazırlanıyor; bitmesini bekleyin ya da durdurun")
            try:
                sohbet = bool(self.ajan.tur_suruyor())
            except Exception:  # noqa: BLE001
                sohbet = False
            if sohbet:
                raise RuntimeError(self._tur_mesgul_mesaji("Ajan turu sürüyor; bitmesini bekleyin"))
            self._calisiyor = True
            self._dur = threading.Event()

    def yeni(self, klasor: Path, tarif: str, onay_modu: bool) -> str:
        """Şablonu kopyalar, akışı arka planda başlatır, proje klasör adını döndürür.

        Hatalar (hiçbiri klasör yaratmaz, durum değişmez): ValueError (boş tarif),
        RuntimeError (Atölye ya da Ajan turu sürüyor), AtolyeAracEksik (Android araçları eksik)."""
        tarif = _temiz(tarif).strip()
        if not tarif:
            raise ValueError("Uygulama tarifi boş")
        self._rezerve()
        try:
            _arac_denetle()
            uyg = _kisa_ad(tarif)
            proje = sablon_kopyala(projeler_dizini(Path(klasor)), guvenli_ad(uyg), uyg)
            self._basla(proje, tarif, tarif, onay_modu, True, kopya_adi=uyg)
        except BaseException:
            with self._kilit:
                self._calisiyor = False
            raise
        return proje.name

    def _proje_bul(self, klasor: Path, proje: str) -> Path:
        if not proje or not isinstance(proje, str) or proje.startswith(".") or Path(proje).name != proje \
                or "/" in proje or "\\" in proje or ":" in proje:
            raise ValueError("Geçersiz proje adı")
        yol = Path(klasor) / "Projeler" / proje
        if not (yol / "gradlew.bat").is_file():
            raise ValueError("Proje bulunamadı: " + proje)
        return yol

    def istek(self, klasor: Path, proje: str, metin: str, onay_modu: bool) -> None:
        with self._kilit:
            if self._calisiyor:
                raise RuntimeError("Atölye çalışıyor")
        yol = self._proje_bul(klasor, proje)
        metin = _temiz(metin).strip()
        if not metin:
            raise ValueError("İstek metni boş")
        self._rezerve()
        try:
            _arac_denetle()
            eski = _json_oku(yol / ".atolye" / "durum.json") or {}
            self._basla(yol, _temiz(str(eski.get("tarif") or "")), metin, onay_modu, False)
        except BaseException:
            with self._kilit:
                self._calisiyor = False
            raise

    def durdur(self) -> None:
        """Atölye koşusunu ve/veya şablon hazırlığını durdurur; boştayken zararsız."""
        d = hd = None
        with self._kilit:
            if self._hazirlik:
                self._hazirlik_dur.set()
                hd = self._hazirlik_derleme
            if self._calisiyor:
                self._dur.set()
                d = self._derleme
        for x in (d, hd):
            if x is not None:
                x.durdur()

    # ---- şablon hazırlığı (tasarım §7.6): Gradle önbelleğini ısıtır ----
    def hazirlik_suruyor(self) -> bool:
        with self._kilit:
            return self._hazirlik

    def hazirlik_durumu(self) -> dict:
        with self._kilit:
            return {"suruyor": self._hazirlik, "son": dict(self._hazirlik_son) if self._hazirlik_son else None}

    def hazirla(self, klasor: Path) -> None:
        """Şablonu <klasör>/Projeler/.hazirlik altına kopyalayıp bir kez derler (arka planda), sonra siler.
        Atölye koşusuyla aynı anda çalışmaz. Hatalar: RuntimeError (Atölye/hazırlık sürüyor), AtolyeAracEksik."""
        with self._kilit:
            if self._calisiyor:
                raise RuntimeError("Atölye çalışıyor")
            if self._hazirlik:
                raise RuntimeError("Şablon zaten hazırlanıyor")
            arac = _arac_denetle()
            self._hazirlik = True
            self._hazirlik_dur = threading.Event()
            self._hazirlik_derleme = None
            dur = self._hazirlik_dur
        try:
            threading.Thread(target=self._hazirlik_akis, args=(Path(klasor), arac, dur),
                             daemon=True, name="atolye-hazirlik").start()
        except BaseException:
            with self._kilit:
                self._hazirlik = False
            raise

    def _hazirlik_akis(self, klasor: Path, arac: dict, dur: threading.Event) -> None:
        bas = time.time()
        durum, hata = "hata", None
        tampon, bitti = _Tampon("\n"), threading.Event()
        kok = None

        def bosalt():
            while True:
                son = bitti.wait(0.25)
                metin = tampon.bosalt()
                if metin:
                    self._yayinla({"type": "atolye_hazirlik", "durum": "suruyor", "metin": _temiz(metin)})
                if son:
                    return
        t = threading.Thread(target=bosalt, daemon=True)
        try:
            soguk = not gradle_onbellek_hazir()
            self._yayinla({"type": "atolye_hazirlik", "durum": "basladi", "soguk": soguk})
            t.start()
            try:
                kok = projeler_dizini(klasor) / self.HAZIRLIK_KLASORU
                _klasor_sil(kok)
                if soguk:
                    tampon.ekle(SOGUK_MESAJI)
                proje = sablon_kopyala(kok, "Hazirlik", "Hazirlik")
                d = Derleme(proje, arac, tampon.ekle)
                with self._kilit:
                    if dur.is_set():
                        raise _Durdu()
                    self._hazirlik_derleme = d
                r = d.calistir(zaman_asimi=self.DERLEME_ZAMAN_ASIMI_SOGUK)
                if dur.is_set() or r["iptal"]:
                    durum, hata = "durdu", "Durduruldu"
                elif r["ok"]:
                    durum = "bitti"
                elif r["zaman_asimi"]:
                    hata = zaman_asimi_mesaji(self.DERLEME_ZAMAN_ASIMI_SOGUK)
                elif altyapi_hatasi_mi(r["cikti_son"]):
                    hata = ALTYAPI_MESAJI
                else:
                    hata = "Şablon derlenemedi:\n" + (hata_ozeti(r["cikti_son"]) or r["cikti_son"][-2000:])
            except _Durdu:
                durum, hata = "durdu", "Durduruldu"
            except OSError as e:
                hata = f"Şablon kopyalanamadı ya da derleme klasörü hazırlanamadı: {e}"
            except Exception as e:  # noqa: BLE001
                hata = f"Beklenmeyen hata: {e}"
        finally:
            try:
                if kok is not None:
                    _klasor_sil(kok)
            finally:
                bitti.set()
                if t.is_alive():
                    t.join(5)
                son = {"durum": durum, "hata": hata, "sure": round(time.time() - bas, 1), "zaman": time.time()}
                with self._kilit:
                    self._hazirlik = False
                    self._hazirlik_derleme = None
                    self._hazirlik_son = son
                self._yayinla(dict(son, type="atolye_hazirlik"))

    def projeler(self, klasor: Path) -> list:
        kok = Path(klasor) / "Projeler"
        try:
            klasorler = [p for p in kok.iterdir() if p.is_dir() and not p.name.startswith(".")]
        except OSError:
            return []
        liste = []
        for p in klasorler:
            d = _json_oku(p / ".atolye" / "durum.json")
            try:
                mtime = p.stat().st_mtime
            except OSError:
                mtime = 0
            if d is None:
                liste.append({"ad": p.name, "asama": "bilinmiyor", "yuzde": 0, "apk": None, "boyut": None,
                              "tarif": "", "uygulama": "", "guncelleme": mtime})
                continue
            g = d.get("guncelleme")
            liste.append({"ad": p.name, "asama": str(d.get("asama") or "bilinmiyor"),
                          "yuzde": d.get("yuzde") if isinstance(d.get("yuzde"), int) else 0,
                          "apk": d.get("apk") if isinstance(d.get("apk"), str) else None,
                          "boyut": d.get("boyut") if isinstance(d.get("boyut"), int) else None,
                          "tarif": str(d.get("tarif") or ""), "uygulama": str(d.get("uygulama") or ""),
                          "guncelleme": g if isinstance(g, (int, float)) else mtime})
        liste.sort(key=lambda x: x["guncelleme"], reverse=True)
        return liste

    # ---- yardımcılar ----
    def _dur_kontrol(self, dur: threading.Event) -> None:
        if dur.is_set():
            raise _Durdu()

    @staticmethod
    def _paket(proje: Path) -> str:
        try:
            m = re.search(r'namespace\s*=\s*"([^"]+)"',
                          (proje / "app" / "build.gradle.kts").read_text(encoding="utf-8", errors="replace"))
            if m:
                return m.group(1)
        except OSError:
            pass
        return "com.heretic.app"

    @staticmethod
    def _dosya_listesi(proje: Path, sinir: int = 200) -> list:
        sonuc = []
        for kok, dizinler, dosyalar in os.walk(proje):
            rel = Path(kok).relative_to(proje)
            dizinler[:] = sorted(d for d in dizinler if d not in _ATLA_DIZIN
                                 and not (rel == Path("gradle") and d == "wrapper"))
            for f in sorted(dosyalar):
                if f.endswith(".tmp") or f.startswith("gradlew") or f == "local.properties":
                    continue
                sonuc.append((rel / f).as_posix())
                if len(sonuc) >= sinir:
                    return sonuc
        return sonuc

    @staticmethod
    def _proje_ici(proje: Path, yol: str) -> "str | None":
        """`yol` proje içindeyse proje köküne göre göreli yolu (posix) döndürür."""
        try:
            kok = proje.resolve()
            p = Path(yol.strip().strip('"\''))
            p = (p if p.is_absolute() else kok / p).resolve()
            a, b = os.path.normcase(str(kok)), os.path.normcase(str(p))
            if os.path.commonpath([a, b]) != a or a == b:
                return None
            rel = Path(os.path.relpath(str(p), str(kok)))
        except (OSError, ValueError):
            return None
        if rel.parts and rel.parts[0] in (".atolye", ".gradle", "build"):
            return None
        return rel.as_posix()

    def _dosya_icerigi(self, proje: Path, rel: str) -> "str | None":
        f = proje / rel
        try:
            if not f.is_file() or f.stat().st_size > _ISTEM_DOSYA_SINIRI:
                return None
            ham = f.read_bytes()
        except OSError:
            return None
        if b"\x00" in ham[:4096]:
            return None
        try:
            return ham.decode("utf-8")
        except UnicodeDecodeError:
            return None

    def _istem(self, bas: str, proje: Path, dosyalar: list) -> str:
        """`bas` + dosya içerikleri; toplam ≤ ISTEM_SINIRI (önce dosya içerikleri kırpılır)."""
        sinir = self.ISTEM_SINIRI
        if len(bas) > sinir - 500:
            bas = bas[:sinir - 520] + "\n...[truncated]\n"
        parcalar, kalan, gorulen = [bas], sinir - len(bas), set()
        for ham in dosyalar:
            rel = self._proje_ici(proje, ham)
            if rel is None or rel in gorulen:
                continue
            gorulen.add(rel)
            icerik = self._dosya_icerigi(proje, rel)
            if icerik is None:
                if (proje / rel).exists():
                    continue   # ikili / çok büyük dosya
                ek = f"\n--- {rel} (new file) ---\n"
                if len(ek) > kalan:
                    break
                parcalar.append(ek)
                kalan -= len(ek)
                continue
            bas_s, son_s = f"\n--- {rel} ---\n", "\n--- end ---\n"
            yer = kalan - len(bas_s) - len(son_s)
            if yer < 200:
                break
            if len(icerik) > yer:
                icerik = icerik[:yer - 20] + "\n...[truncated]"
            ek = bas_s + icerik + son_s
            parcalar.append(ek)
            kalan -= len(ek)
        return _temiz("".join(parcalar)[:sinir])

    @staticmethod
    def _duzeltme_dosyalari(proje: Path, hata: str) -> list:
        """Hata özetindeki proje dosyaları; aapt birleşik values*.xml hatasında projenin res/values*/*.xml
        dosyaları ve AndroidManifest.xml (tema orada bağlanır) da eklenir."""
        dosyalar = [_hata_yolu(m.group(1)) for m in _HATA_DOSYA.finditer(hata)]
        if _KAYNAK_HATASI.search(hata):
            res = proje / "app" / "src" / "main" / "res"
            try:
                for d in sorted(res.glob("values*")):
                    if d.is_dir():
                        dosyalar += [f.relative_to(proje).as_posix() for f in sorted(d.glob("*.xml"))]
            except OSError:
                pass
            dosyalar.append("app/src/main/AndroidManifest.xml")
        return dosyalar

    @staticmethod
    def _plan_ozeti(plan: dict, sinir: int = 3000) -> str:
        satirlar = [f"{i}. {a['baslik']}: {a['aciklama']}" for i, a in enumerate(plan["adimlar"], 1)]
        return "\n".join(satirlar)[:sinir]

    def _ajan_turu(self, dur: threading.Event, cwd: Path, onay: bool, istemler: list) -> list:
        """Yeni oturum açar, istemleri sırayla gönderir (callable ise önceki yanıtla çağrılır), kapatır."""
        self._dur_kontrol(dur)
        try:
            sid = self.ajan.atolye_oturumu(cwd, onay_modu=onay)
        except RuntimeError as e:
            raise _Hata("Ajan (Goose) bağlı değil; önce Ajan sekmesinden başlatın. (" + str(e) + ")")
        with self._kilit:
            self._sidler.add(sid)
        yanitlar = []
        try:
            for ist in istemler:
                if callable(ist):
                    ist = ist(yanitlar)
                    if ist is None:
                        break
                self._dur_kontrol(dur)
                try:
                    r = self.ajan.atolye_istem(sid, ist, zaman_asimi=self.AJAN_ZAMAN_ASIMI, durdur=dur)
                except KeyError:   # AJAN.kapat()/yeniden başlatma Atölye oturumunu sildi
                    raise _Hata("Ajan kapatıldı; Atölye durdu. Ajanı yeniden başlatıp tekrar deneyin.")
                except RuntimeError as e:
                    if "tur sürüyor" in str(e):
                        raise _Hata(self._tur_mesgul_mesaji(
                            "Ajan sekmesinde bir tur sürüyor; bitince tekrar deneyin."))
                    raise _Hata("Ajan hatası: " + str(e))
                except UnicodeError as e:
                    raise _Hata("Ajan hatası: " + str(e))
                self._gunluk("ajan", "\n")
                self._dur_kontrol(dur)
                if r.get("hata"):
                    raise _Hata("Ajan hatası: " + str(r["hata"]))
                yanitlar.append(r)
        finally:
            try:
                self.ajan.atolye_kapat(sid)
            except Exception:  # noqa: BLE001
                pass
        return yanitlar

    # ---- akış ----
    def _akis(self, dur, proje: Path, tarif: str, metin: str, onay: bool, yeni: bool) -> None:
        gunluk_bitti = threading.Event()
        bosaltici = None
        sonuc = {"ok": False, "apk": None, "boyut": None, "hata": None}
        son = "hata"
        try:
            try:
                bosaltici = threading.Thread(target=self._gunluk_dongusu, args=(gunluk_bitti,), daemon=True)
                bosaltici.start()
                self._akis_ic(dur, proje, tarif, metin, onay, yeni, sonuc)
                son = "bitti"
            except _Durdu:
                son, sonuc["hata"] = "durdu", "Durduruldu"
            except _Hata as e:
                sonuc["hata"] = str(e)
            except Exception as e:  # noqa: BLE001
                sonuc["hata"] = f"Beklenmeyen hata: {e}"
            finally:
                self._bitir(son, sonuc)
                gunluk_bitti.set()
                if bosaltici is not None and bosaltici.is_alive():
                    bosaltici.join(timeout=5)   # tek boşaltıcı: son boşaltmayı o yapar
            self._kaydet()
            self._yayinla({"type": "atolye_asama", "asama": son, "ad": son, "durum": son})
            self._durum_yayinla()   # son anlık görüntü, _calisiyor temizlenmeden (yeni koşu karışmaz)
        except BaseException:  # noqa: BLE001 - temizlik hatası koşuyu kilitlemesin
            pass
        finally:
            with self._kilit:
                self._calisiyor = False
            self._yayinla({"type": "atolye_sonuc", "proje": proje.name, "ok": son == "bitti",
                           "apk": sonuc["apk"], "boyut": sonuc["boyut"], "hata": sonuc["hata"]})

    def _bitir(self, son: str, sonuc: dict) -> None:
        with self._kilit:
            self._derleme = None
            simdi = time.time()
            for s in self._d["asamalar"]:
                if s["durum"] == "suruyor":
                    s["durum"] = "durdu" if son == "durdu" else "hata"
                    s["sure"] = round(simdi - self._bas.pop(s["ad"], simdi), 1)
                elif s["durum"] == "bekliyor":
                    s["durum"] = "atlandi"   # örn. düzeltme sırasında durdurulunca sıradaki derleme
            self._bas = {}
            self._d["asama"] = son
            self._d["hata"] = sonuc["hata"]
            if son == "bitti":
                self._d["yuzde"] = 100
                self._d["apk"], self._d["boyut"] = sonuc["apk"], sonuc["boyut"]
            self._bitis = simdi
            self._sidler = set()

    def _akis_ic(self, dur, proje: Path, tarif: str, metin: str, onay: bool, yeni: bool, sonuc: dict) -> None:
        arac = android_arac_durumu()
        if not arac.get("hazir"):
            raise _Hata("Android araçları eksik: " + ", ".join(arac.get("eksikler") or ["bilinmiyor"]))
        self._dur_kontrol(dur)
        paket = self._paket(proje)
        with self._kilit:
            self._d["paket"] = paket
        ana = f"app/src/main/java/{paket.replace('.', '/')}/MainActivity.kt"
        kurallar = self.KURALLAR.format(paket=paket, ana=ana)

        # 1) plan
        giris = self._asama_basla("plan", "plan")
        liste = "\n".join(self._dosya_listesi(proje))
        sema = ('{"ad": "<short app name>", "paket": "%s", "adimlar": [{"baslik": "<step title>", '
                '"aciklama": "<what to do>", "dosyalar": ["<path relative to project root>"]}]}' % paket)
        if yeni:
            gorev = f"Plan a new Android app.\nApp description (user's words):\n{tarif[:3000]}\n"
        else:
            gorev = (f"Plan a change to an existing Android app.\nApp description: {tarif[:1500]}\n"
                     f"Change request (user's words):\n{metin[:3000]}\n")
        plan_istemi = self._istem(
            f"You are the planner for an Android app project (Kotlin + Jetpack Compose, single module "
            f"'app', package {paket}).\n{gorev}\nProject files:\n{liste[:4000]}\n\n"
            f"Break the work into small steps; each step lists the files it will create or edit. "
            f"{self.PLAN_KURALLARI.format(sinir=PLAN_ADIM_SINIRI)}\nRules for the coders: {kurallar}\n"
            f"Do not edit any files yourself and do not run commands. Reply with ONLY a JSON object of this "
            f"form and nothing else:\n{sema}\nCurrent {ana} (the coders edit it):\n", proje, [ana])
        tekrar = ("Your previous reply was not valid JSON. Reply with ONLY a valid JSON object of this form, "
                  "no other text:\n" + sema)
        yanitlar = self._ajan_turu(dur, proje, onay, [
            plan_istemi,
            lambda y: None if plan_ayristir(y[-1].get("metin") or "") else tekrar])
        plan = None
        for r in yanitlar:
            plan = plan or plan_ayristir(r.get("metin") or "")
        if plan is None:
            plan = {"ad": _kisa_ad(tarif), "adimlar": [{
                "baslik": "Uygulamayı yaz" if yeni else "İsteği uygula",
                "aciklama": tarif if yeni else metin, "dosyalar": [ana]}]}
            self._gunluk("ajan", "\n[plan] JSON plan alınamadı; tek adımlı plan kullanılıyor.\n")
        self._ajan_sureler.append(self._asama_bitir(giris, "bitti"))
        n = len(plan["adimlar"])
        with self._kilit:
            kopya_adi = self._kopya_adi
        if yeni and kopya_adi and plan.get("ad") and uygulama_adi_guncelle(proje, kopya_adi, plan["ad"]):
            plan["ad"] = _uygulama_adi_temiz(plan["ad"])   # telefonda görünen ad = planın adı
        with self._kilit:
            self._d["adim_sayisi"] = n
            self._d["uygulama"] = plan.get("ad") or self._d["uygulama"] or _kisa_ad(tarif)
        for i, a in enumerate(plan["adimlar"], 1):
            self._asama_ekle(f"kod:{i}", baslik=a["baslik"])
        self._asama_ekle("derleme:1")
        self._yuzde(10)
        ozet = self._plan_ozeti(plan)
        baglam = (f"App description: {tarif[:2000]}\n" if tarif else "") + \
                 (f"Change request: {metin[:2000]}\n" if not yeni else "")

        # 2) kod adımları
        for i, a in enumerate(plan["adimlar"], 1):
            giris = self._asama_basla("kod", f"kod:{i}", adim=i)
            istem = self._istem(
                f"You are implementing step {i}/{n} of an Android app plan.\nRules: {kurallar}\n"
                f"{baglam}\nPlan summary:\n{ozet}\n\nCurrent step {i}: {a['baslik']}\n{a['aciklama'][:2000]}\n"
                f"\nEdit the project files directly with your file tools. Edit the existing code shown below "
                f"instead of rewriting it from memory; keep `package {paket}`. Files for this step and "
                f"{ana} (current contents):\n", proje, list(a["dosyalar"]) + [ana])
            self._ajan_turu(dur, proje, onay, [istem])
            self._ajan_sureler.append(self._asama_bitir(giris, "bitti"))
            self._yuzde(10 + 50 * i / n)

        # 3) derleme / düzeltme döngüsü
        with self._kilit:
            self._d["adim"] = 0
        for deneme in range(1, self.DENEME_SINIRI + 1):
            giris = self._asama_basla("derleme", f"derleme:{deneme}", deneme=deneme)
            self._yuzde(60 + 30 * (deneme - 1) / self.DENEME_SINIRI)
            soguk = not gradle_onbellek_hazir()
            zaman = self.DERLEME_ZAMAN_ASIMI_SOGUK if soguk else self.DERLEME_ZAMAN_ASIMI
            with self._kilit:
                self._soguk = soguk
            if soguk:
                self._gunluk("derleme", SOGUK_MESAJI)
            d = Derleme(proje, arac, lambda s: self._gunluk("derleme", s))
            with self._kilit:
                self._dur_kontrol(dur)
                self._derleme = d
            r = d.calistir(zaman_asimi=zaman)
            with self._kilit:
                self._derleme = None
            self._dur_kontrol(dur)
            if r["ok"] and r["apk"]:
                if not soguk:   # ilk (indirmeli) derlemenin süresi tahmini bozmasın
                    with self._kilit:
                        self._son_derleme_sn = r["sure"]
                    try:
                        _yaz_atomik(proje.parent / self.SON_DERLEME_DOSYASI, {"sn": r["sure"]})
                    except Exception:  # noqa: BLE001
                        pass
                with self._kilit:
                    self._soguk = False
                self._asama_bitir(giris, "bitti")
                self._yuzde(90)
                sonuc["ok"], sonuc["apk"] = True, r["apk"]
                try:
                    sonuc["boyut"] = Path(r["apk"]).stat().st_size
                except OSError:
                    sonuc["boyut"] = None
                return
            self._asama_bitir(giris, "hata")
            hata = hata_ozeti(r["cikti_son"])
            # altyapı hataları (süre aşımı, ağ/depo/wrapper) düzeltici ajana gönderilmez
            if r["zaman_asimi"]:
                raise _Hata(zaman_asimi_mesaji(zaman))
            if not r["ok"] and altyapi_hatasi_mi(r["cikti_son"]):
                ayrinti = hata or (r["cikti_son"] or "")[-1500:]
                raise _Hata(ALTYAPI_MESAJI + ("\n\n" + ayrinti[:1500] if ayrinti.strip() else ""))
            if r["ok"]:
                hata = "Derleme başarılı ama APK bulunamadı (app/build/outputs/apk/debug)."
            if not hata.strip():
                hata = (r["cikti_son"] or "Derleme başarısız (çıktı yok)")[-4000:]
            if deneme == self.DENEME_SINIRI:
                raise _Hata(f"{self.DENEME_SINIRI} derleme denemesi başarısız oldu. Son hata:\n{hata}")
            # düzeltme
            self._asama_ekle(f"duzeltme:{deneme}")
            self._asama_ekle(f"derleme:{deneme + 1}")
            giris = self._asama_basla("duzeltme", f"duzeltme:{deneme}")
            istem = self._istem(
                f"The Gradle build of this Android app failed (attempt {deneme}/{self.DENEME_SINIRI}). "
                f"Fix the errors by editing the project files.\n{self.DUZELTME_KURALLARI}\n"
                f"Rules: {kurallar}\n{baglam[:800]}\n"
                f"Plan summary:\n{ozet[:1000]}\n\nBuild errors:\n{_hata_kirp(hata)}\n\n"
                f"Relevant files (full current contents):\n",
                proje, self._duzeltme_dosyalari(proje, hata))
            self._ajan_turu(dur, proje, onay, [istem])
            self._ajan_sureler.append(self._asama_bitir(giris, "bitti"))
            self._yuzde(60 + 30 * deneme / self.DENEME_SINIRI)
