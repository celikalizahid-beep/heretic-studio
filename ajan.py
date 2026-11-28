"""Ajan modu: Goose ile konuşan istemci ve izin süzgeci (Bekçi).

Yalnızca stdlib. Bu dosya birkaç bölümden oluşur; her bölüm başlığıyla ayrılır.
"""
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

# =============================================================================
# BEKÇİ (izin süzgeci) — tasarım §7.4
# Kara liste bir emniyet kemeridir, garanti değildir. Ana savunma: her şeyin
# onaya düşmesi + klasör sınırı. Yanlış negatif (silmenin geçmesi), yanlış
# pozitiften kötüdür.
# =============================================================================

VARSAYILAN_KURALLAR = {
    "kara_liste": [
        r"rm", r"del", r"erase", r"rd", r"rmdir", r"remove-item", r"ri",
        r"format\s+[a-z]:", r"format-volume", r"clear-disk", r"initialize-disk",
        r"diskpart", r"reg(\.exe)?\s+delete", r"remove-itemproperty",
        r"cipher\s+/w", r"takeown", r"icacls",
        r"shutil\.rmtree", r"os\.(remove|unlink|rmdir)", r"\.unlink\(",
        r"rimraf", r"git\s+clean", r"git\s+push\s+.*--force",
        r"set-executionpolicy", r"shutdown", r"bcdedit", r"vssadmin",
    ],
    "hep_kabul_yasak_araclar": [],
}

YAZMA_ARACLARI = {"write", "edit", "str_replace", "text_editor"}
_YOL_ANAHTARLARI = ("path", "file_path", "filepath", "target_file")
_ICERIK_ANAHTARLARI = ("content", "file_text", "new_string", "new_str", "text")


@dataclass
class Karar:
    tur: str  # "ret" | "sor" | "kabul"
    neden: str = ""
    uyari: "str | None" = None
    hep_gizli: bool = False


def kurallari_oku(yol: Path) -> dict:
    """Kural dosyasını okur; yoksa varsayılanı yazar. Bozuksa varsayılanı döner."""
    yol = Path(yol)
    varsayilan = {k: list(v) for k, v in VARSAYILAN_KURALLAR.items()}
    if not yol.exists():
        try:
            yol.parent.mkdir(parents=True, exist_ok=True)
            with open(yol, "w", encoding="utf-8", newline="\n") as f:
                json.dump(varsayilan, f, ensure_ascii=False, indent=2)
                f.write("\n")
        except OSError:
            pass
        return varsayilan
    try:
        veri = json.loads(yol.read_text(encoding="utf-8"))
        if not isinstance(veri, dict):
            return varsayilan
    except (OSError, ValueError):
        return varsayilan
    kara = veri.get("kara_liste")
    yasak = veri.get("hep_kabul_yasak_araclar")
    return {
        "kara_liste": [str(s) for s in kara] if isinstance(kara, list) else varsayilan["kara_liste"],
        "hep_kabul_yasak_araclar": [str(s).lower() for s in yasak] if isinstance(yasak, list) else [],
    }


def _desen_derle(desen: str):
    """Belirteç sınırı ekler: ('(?<![\\w.-])' önde, '(?![\\w-])' sonda)."""
    onek = "" if desen.startswith("\\.") else r"(?<![\w.-])"
    sonek = "" if desen.endswith("\\(") else r"(?![\w-])"
    try:
        return re.compile("(?i)" + onek + "(?:" + desen + ")" + sonek)
    except re.error:
        return None


def _kara_liste_eslesmesi(metin: str, kurallar: dict) -> "str | None":
    for desen in kurallar.get("kara_liste", []):
        rx = _desen_derle(desen)
        if rx is not None:
            m = rx.search(metin)
            if m:
                return m.group(0).strip()
    return None


def yol_icinde_mi(yol: str, cwd: Path) -> bool:
    """Yol (ortam değişkenleri/~ açıldıktan sonra) cwd içinde mi? Emin değilse False."""
    try:
        p = os.path.expanduser(os.path.expandvars(str(yol).strip().strip("\"'")))
        if "%" in p or "$env:" in p.lower():  # açılamayan değişken
            return False
        if not p:
            return False
        pp = Path(p)
        if not pp.is_absolute():
            pp = Path(cwd) / pp
        a = str(pp.resolve()).casefold()
        b = str(Path(cwd).resolve()).casefold()
        return os.path.commonpath([a, b]) == b
    except (OSError, ValueError):
        return False


_DRIVE_RX = re.compile(r"(?<![\w])[A-Za-z]:[\\/]\S*")
_TOKEN_RX = re.compile(r"""[^\s"'<>|&;,()=]+""")


def _cwd_ifadelerini_cikar(komut: str, cwd: Path) -> str:
    for s in {str(cwd), str(Path(cwd).resolve())}:
        parcalar = [re.escape(p) for p in re.split(r"[\\/]", s)]
        rx = r"[\\/]".join(parcalar) + r"(?![\w-])"
        komut = re.sub(rx, ".", komut, flags=re.IGNORECASE)
    return komut


def komutta_disari_yol(komut: str, cwd: Path) -> bool:
    """Komuttaki bir yol belirteci cwd dışını gösteriyorsa True."""
    komut = _cwd_ifadelerini_cikar(komut, cwd)
    for tok in _TOKEN_RX.findall(komut):
        aday = None
        m = _DRIVE_RX.search(tok)
        if m:
            aday = tok[m.start():]
        elif tok.startswith("\\\\") or tok.startswith("//"):
            aday = tok
        elif tok == "~" or tok.startswith("~\\") or tok.startswith("~/"):
            aday = tok
        elif "$env:" in tok.lower() or re.search(r"%[A-Za-z_]\w*%", tok):
            return True
        elif ".." in re.split(r"[\\/]", tok):
            aday = tok
        if aday is None:
            continue
        if aday.startswith("\\\\") or aday.startswith("//"):
            return True
        if not yol_icinde_mi(aday, cwd):
            return True
    return False


def _yazma_araci_mi(arac: str) -> bool:
    return arac in YAZMA_ARACLARI or "write" in arac or "edit" in arac


def _metin(girdi: dict, anahtarlar) -> str:
    return "\n".join(str(girdi[k]) for k in anahtarlar if isinstance(girdi.get(k), (str, int, float)))


def degerlendir(arac: str, girdi: dict, cwd: Path, kurallar: dict, hep_kabul: set) -> Karar:
    """Tasarım §7.4 adım 2-6 sırası."""
    arac = (arac or "").lower()
    girdi = girdi if isinstance(girdi, dict) else {}
    komut = girdi.get("command")
    komut = komut if isinstance(komut, str) else ""

    # 2. Kara liste (komut)
    if komut:
        es = _kara_liste_eslesmesi(komut, kurallar)
        if es:
            return Karar("ret", f"yasaklı komut ({es})")

    yazma = _yazma_araci_mi(arac)
    uyarilar = []

    # 3. Klasör sınırı
    if yazma:
        for k in _YOL_ANAHTARLARI:
            yol = girdi.get(k)
            if isinstance(yol, str) and yol.strip() and not yol_icinde_mi(yol, cwd):
                return Karar("ret", "sohbet klasörü dışına yazma")
    if komut and komutta_disari_yol(komut, cwd):
        uyarilar.append("Klasör dışına erişiyor")

    # 4. Yazılan içerik taraması
    if yazma:
        es = _kara_liste_eslesmesi(_metin(girdi, _ICERIK_ANAHTARLARI), kurallar)
        if es:
            uyarilar.append(f"Yazılan içerikte tehlikeli ifade var ({es})")

    uyari = "; ".join(uyarilar) if uyarilar else None
    yasak_hep = arac in [str(a).lower() for a in kurallar.get("hep_kabul_yasak_araclar", [])]
    hep_gizli = bool(uyari) or yasak_hep

    # 5. Bu sohbette hep kabul
    if arac in hep_kabul and not hep_gizli:
        return Karar("kabul", "bu sohbette hep kabul", None, False)

    # 6. Kalan her şey kullanıcıya
    return Karar("sor", "", uyari, hep_gizli)
