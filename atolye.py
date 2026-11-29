"""Heretic Studio Atölye: Android araç denetimi ve şablon kopyalama."""
import glob
import os
import re
import shutil
import sys
from pathlib import Path
from xml.sax.saxutils import escape

DONMUS = getattr(sys, "frozen", False)
APP_DIR = Path(sys.executable).resolve().parent if DONMUS else Path(__file__).resolve().parent
SABLON_DIR = APP_DIR / "sablonlar" / "android-compose"

_TR = str.maketrans({
    "ç": "c", "Ç": "C", "ğ": "g", "Ğ": "G", "ı": "i", "İ": "I",
    "ö": "o", "Ö": "O", "ş": "s", "Ş": "S", "ü": "u", "Ü": "U",
})
_METIN_UZANTILARI = {".kt", ".kts", ".xml", ".properties", ".pro", ".bat", ".gradle", ".md", ".txt"}


def guvenli_ad(tarif_veya_ad: str) -> str:
    """Türkçe harfleri ASCII'ye çevirir, harf/rakam/_ dışını atar, 40 karakterle sınırlar."""
    s = (tarif_veya_ad or "").translate(_TR)
    s = re.sub(r"[^A-Za-z0-9_]", "", s)[:40]
    return s or "Uygulama"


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
        if not d["platform"]:
            eksik.append("Android platformu")
        if not d["build_tools"]:
            eksik.append("Build-tools")
        if not d["adb"]:
            eksik.append("platform-tools (adb)")
    else:
        eksik.append("Android SDK")
    d["hazir"] = not eksik
    return d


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
        (hedef / "local.properties").write_text(f"sdk.dir={kacis}\n", encoding="utf-8", newline="\n")
    return hedef
