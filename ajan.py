"""Ajan modu: Goose ile konuşan istemci ve izin süzgeci (Bekçi).

Yalnızca stdlib. Bu dosya birkaç bölümden oluşur; her bölüm başlığıyla ayrılır.
"""
import functools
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

def _onek_zinciri(s: str) -> str:
    """'enc' -> 'e(?:n(?:c)?)?' : PowerShell parametre öneklerinin tümü."""
    r = ""
    for ch in reversed(s[1:]):
        r = "(?:" + ch + r + ")?"
    return s[0] + r


VARSAYILAN_KURALLAR = {
    "kara_liste": [
        r"rm", r"del", r"erase", r"rd", r"rmdir", r"remove-item", r"ri",
        r"format\s+[a-z]:", r"format-volume", r"clear-disk", r"initialize-disk",
        r"diskpart", r"reg(\.exe)?\s+delete", r"remove-itemproperty",
        r"cipher\s+/w", r"takeown", r"icacls",
        r"shutil\.rmtree", r"os\.(remove|unlink|rmdir|removedirs)", r"\.unlink\(", r"\.rmdir\(",
        r"rimraf", r"git\s+(-\w\s+\S+\s+)*clean", r"git\s+reset\b.*--hard",
        r"git\s+push\b.*(\s-f\b|--force|\s\+|--delete|\s-d\b|\s:\S).*",
        r"git\s+branch\s+-D",
        r"set-executionpolicy", r"shutdown", r"bcdedit", r"vssadmin",
        r"\[(System\.)?IO\.(File|Directory)\]::Delete", r"::Delete\(", r"\.Delete\(", r"%\s+Delete", r"robocopy\b.*/(MIR|PURGE)",
        r"restart-computer", r"stop-computer", r"clear-content", r"clc", r"invoke-expression", r"iex",
        r"""__import__\(\s*['"]os['"]\s*\)\.(remove|unlink|rmdir)""",
        r"-enc(odedcommand)?", r"-ec",
        r"(?:powershell|pwsh)(?:\.exe)?\b.*[-\u2013\u2014/]" + _onek_zinciri("encodedcommand"),
    ],
    "hep_kabul_yasak_araclar": [],
}

YAZMA_ARACLARI = {"write", "edit", "str_replace", "text_editor", "create_file", "save", "apply_patch"}
_YAZMA_PARCALARI = ("write", "edit", "save", "create_file", "patch")
_YOL_ANAHTARLARI = ("path", "file_path", "filepath", "target_file",
                    "destination", "new_path", "target", "old_path")
_KOMUT_ANAHTARLARI = ("command", "cmd", "script", "code")


@dataclass
class Karar:
    tur: str  # "ret" | "sor" | "kabul"
    neden: str = ""
    uyari: "str | None" = None
    hep_gizli: bool = False


def kurallari_oku(yol: Path) -> dict:
    """Kural dosyasını okur; yoksa varsayılanı yazar. Bozuksa varsayılanı döner.

    Geçersiz regex varsa kayıt altına alınır ("gecersiz_desenler") ve varsayılanlar
    kara listeye eklenir (sessizce atılmaz)."""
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
    sonuc = {
        "kara_liste": [str(s) for s in kara] if isinstance(kara, list) else varsayilan["kara_liste"],
        "hep_kabul_yasak_araclar": [str(s).lower() for s in yasak] if isinstance(yasak, list) else [],
    }
    gecersiz = [d for d in sonuc["kara_liste"] if _desen_derle(d) is None]
    if gecersiz:
        gecerli = [d for d in sonuc["kara_liste"] if d not in gecersiz]
        sonuc["gecersiz_desenler"] = gecersiz
        sonuc["kara_liste"] = gecerli + [d for d in varsayilan["kara_liste"] if d not in gecerli]
    return sonuc


@functools.lru_cache(maxsize=None)
def _desen_derle(desen: str):
    """Belirteç sınırı ekler: ('(?<![\\w.-])' önde, '(?![\\w-])' sonda). Geçersizse None."""
    onek = "" if desen.startswith("\\.") else r"(?<![\w.-])"
    sonek = "" if desen.endswith("\\(") else r"(?![\w-])"
    try:
        return re.compile("(?i)" + onek + "(?:" + desen + ")" + sonek)
    except re.error:
        return None


def _normalize(metin: str) -> str:
    """Kabuk kaçışlarını (^ ` ve tırnaklar) kaldırır: ^d^e^l, `r`m, R""m -> del, rm, Rm."""
    return re.sub(r"[\^`\"']", "", metin)


def _kara_liste_eslesmesi(metin: str, kurallar: dict) -> "str | None":
    derlenmis = [_desen_derle(d) for d in kurallar.get("kara_liste", [])]
    if any(r is None for r in derlenmis):  # geçersiz desen: varsayılanlar da devrede kalsın
        derlenmis += [_desen_derle(d) for d in VARSAYILAN_KURALLAR["kara_liste"]]
    for taranan in (metin, _normalize(metin)):
        for rx in derlenmis:
            if rx is not None:
                m = rx.search(taranan)
                if m:
                    return m.group(0).strip()
    return None


def yol_icinde_mi(yol: str, cwd: Path) -> bool:
    """Yol (ortam değişkenleri/~ açıldıktan sonra) cwd içinde mi? Emin değilse False."""
    try:
        p = os.path.expanduser(os.path.expandvars(str(yol).strip().strip("\"'")))
        if "%" in p or "$env:" in p.lower():  # açılamayan değişken
            return False
        drive, rest = os.path.splitdrive(p)
        if not p or ":" in rest:  # boş / akış (ADS) yolu
            return False
        if drive and rest[:1] not in ("\\", "/"):  # sürücüye göreli: D:x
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
_DRIVE_BARE_RX = re.compile(r"^[A-Za-z]:(?![\\/])")
_PROVIDER_RX = re.compile(r"(?<![\w$])(?:hkcu|hklm|hkcr|hku|hkcc|env|cert|function|variable|alias):"
                          r"(?=[\\/]|\s*(?:$|[|;&)]))", re.IGNORECASE)
_CD_BITISIK_RX = re.compile(r"^(?:cd|chdir|pushd)(?:\\|\.\.)", re.IGNORECASE)
_CD_CIKIS_RX = re.compile(r"(?<![\w.-])(?:(?:cd|chdir|pushd|sl|set-location)\s+-(?:\s|$)|popd(?![\w-]))",
                          re.IGNORECASE)
_SECENEK_RX = re.compile(r"^/[A-Za-z][\w-]*(?::[^\\/]*)?$")
_KACIS_RX = re.compile(r"^\\(?:[ntrbfv0]|b\w+)$")
_PS_DEGISKEN_RX = re.compile(r"\$\{?(?:env:|home\b|profile\b|pshome\b|pwd\b)", re.IGNORECASE)
_TOKEN_RX = re.compile(r"""[^\s"'<>|&;,()=]+""")
_ISARET_RX = re.compile(r"\.\.(?:[\\/]|$)")


def _cwd_ifadelerini_cikar(komut: str, cwd: Path) -> str:
    # cwd yalnızca bir yol ayracı, tırnak, ayraç karakteri veya sonla bitiyorsa çıkarılır;
    # "<cwd> - Kopya" ya da "<cwd>.bak" gibi kardeş klasörler bu yüzden görünür kalır.
    for s in {str(cwd), str(Path(cwd).resolve())}:
        parcalar = [re.escape(p) for p in re.split(r"[\\/]", s)]
        rx = r"[\\/]".join(parcalar) + r"""(?=[\\/"';|&)]|$)"""
        komut = re.sub(rx, ".", komut, flags=re.IGNORECASE)
    return komut


def _disari_mi(komut: str, cwd: Path, ham: bool = True) -> bool:
    """cwd ifadeleri önceden çıkarılmış metni tarar."""
    if _PS_DEGISKEN_RX.search(komut) or _PROVIDER_RX.search(komut) or _CD_CIKIS_RX.search(komut):
        return True
    for m in _TOKEN_RX.finditer(komut):
        tok = m.group(0)
        sonraki = komut[m.end():m.end() + 1]
        onceki = komut[m.start() - 1:m.start()] if m.start() else ""
        if _CD_BITISIK_RX.match(tok):
            return True
        if ham and _DRIVE_BARE_RX.match(tok):
            # "A: 1" gibi tırnak içi metin değil, gerçek sürücü belirteci
            if not (onceki in ("\"", "'") and sonraki.isspace()):
                return True
        if _KACIS_RX.match(tok):
            continue
        if _SECENEK_RX.match(tok):
            continue
        if re.search(r"%[A-Za-z_]\w*%", tok):
            return True
        if tok.startswith("\\\\") or tok.startswith("//"):
            return True
        if tok.startswith("\\"):  # kök-göreli: \Windows\x, cd \
            if tok == "\\" and sonraki in ("\"", "'"):
                continue  # kaçışlı tırnak
            return True
        if tok.startswith("/") and (len(tok) > 3 or "/" in tok[1:]):
            return True
        aday = None
        d = _DRIVE_RX.search(tok)
        if d:
            aday = tok[d.start():]
        elif tok == "~" or tok.startswith("~\\") or tok.startswith("~/"):
            aday = tok
        elif _ISARET_RX.search(tok):
            if re.fullmatch(r"[A-Za-z]+\.\.", tok):  # cd..
                return True
            aday = tok
        if aday is not None and not yol_icinde_mi(aday, cwd):
            return True
    return False


def komutta_disari_yol(komut: str, cwd: Path) -> bool:
    """Komuttaki bir yol belirteci cwd dışını gösteriyorsa True."""
    komut = _cwd_ifadelerini_cikar(str(komut), cwd)  # tırnaklar silinmeden önce
    return _disari_mi(komut, cwd) or _disari_mi(_normalize(komut), cwd, ham=False)


def _yazma_araci_mi(arac: str) -> bool:
    if "todo" in arac:
        return False
    return arac in YAZMA_ARACLARI or any(p in arac for p in _YAZMA_PARCALARI)


def _metinler(obj, derinlik=0) -> list:
    """Bir girdideki tüm metinleri (iç içe liste/sözlük dahil) düzleştirir."""
    if derinlik > 8 or obj is None or isinstance(obj, bool):
        return []
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, (int, float)):
        return [str(obj)]
    if isinstance(obj, dict):
        return [t for v in obj.values() for t in _metinler(v, derinlik + 1)]
    if isinstance(obj, (list, tuple)):
        return [t for v in obj for t in _metinler(v, derinlik + 1)]
    return []


def _birlestir(obj) -> str:
    return " ".join(_metinler(obj))


def degerlendir(arac: str, girdi: dict, cwd: Path, kurallar: dict, hep_kabul: set) -> Karar:
    """Tasarım §7.4 adım 2-6 sırası."""
    arac = (arac or "").lower()
    yazma = _yazma_araci_mi(arac)

    # Beklenmeyen girdi türü: yine de taranır, ama asla "kabul" olmaz.
    if not isinstance(girdi, dict):
        es = _kara_liste_eslesmesi(_birlestir(girdi), kurallar)
        if es:
            return Karar("ret", f"yasaklı komut ({es})")
        return Karar("sor", "", "Beklenmeyen girdi biçimi", True)

    # 2. Taranacak komut metni. Komut anahtarları (command/cmd/script/code; liste olabilir)
    # kara listeye takılırsa ret; komut olmayan alanlardaki isabet yalnızca uyarıdır.
    # Yazma araçlarında yalnız "command" komut sayılır (içerik adım 4'te taranır).
    uyarilar = []
    if yazma:
        komut = _birlestir(girdi.get("command"))
        digerleri = ""
    else:
        komut = _birlestir({k: v for k, v in girdi.items() if k in _KOMUT_ANAHTARLARI})
        digerleri = _birlestir({k: v for k, v in girdi.items() if k not in _KOMUT_ANAHTARLARI})
    if komut:
        es = _kara_liste_eslesmesi(komut, kurallar)
        if es:
            return Karar("ret", f"yasaklı komut ({es})")
        if re.search(r"(?:^|[\s;|(])[&.]\s*\(", komut):  # &('r'+'m') x: dinamik komut adı
            uyarilar.append("Dinamik komut adı")
    elif not yazma and not digerleri:
        uyarilar.append("Girdi okunamadı")
    if digerleri:
        es = _kara_liste_eslesmesi(digerleri, kurallar)
        if es:
            uyarilar.append(f"Girdide tehlikeli ifade var ({es})")
    cmd = girdi.get("command")
    if not yazma and "command" in girdi and not (
            isinstance(cmd, str) or (isinstance(cmd, list) and all(isinstance(c, str) for c in cmd))):
        uyarilar.append("Komut biçimi beklenmedik")

    # 3. Klasör sınırı
    if yazma:
        yollar = [girdi.get(k) for k in _YOL_ANAHTARLARI if k in girdi]
        gecerli = [y for y in yollar if isinstance(y, str) and y.strip()]
        for yol in gecerli:
            if not yol_icinde_mi(yol, cwd):
                return Karar("ret", "sohbet klasörü dışına yazma")
        if not gecerli or len(gecerli) != len(yollar):
            uyarilar.append("Yazılacak yol anlaşılamadı")
    tum = _birlestir(girdi)
    if tum and komutta_disari_yol(komut if yazma else tum, cwd):
        uyarilar.append("Klasör dışına erişiyor")

    # 4. Yazılan içerik taraması (yol anahtarları dışındaki her metin, iç içe olanlar dahil)
    if yazma:
        icerik = _birlestir({k: v for k, v in girdi.items() if k not in _YOL_ANAHTARLARI})
        es = _kara_liste_eslesmesi(icerik, kurallar)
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
