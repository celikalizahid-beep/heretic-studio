"""Heretic Studio Atölye: Android araç denetimi ve şablon kopyalama."""
import glob
import os
import re
import collections
import shutil
import subprocess
import sys
import threading
import time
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
    return d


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
    gorunen = escape(uygulama_adi or ad, {'"': "&quot;", "'": "\\'"}).replace("\n", " ")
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
