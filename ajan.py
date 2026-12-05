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


# git'in alt komuttan önceki genel seçenekleri: -C yol, -c a=b, -P, --no-pager, --git-dir=.git, --git-dir .git;
# seçenek ve argümanları tırnaklı olabilir (-C "my dir", -c x='a b'); git.exe de olur.
_TIRNAK = r""""[^"\n]*"|'[^'\n]*'"""
_GIT = (r"git(?:\.exe)?(?:\s+-(?:" + _TIRNAK + r"""|[^\s;&|"'])*"""
        r"(?:\s+(?:" + _TIRNAK + r"""|[^\s;&|"'-])(?:""" + _TIRNAK + r"""|[^\s;&|"'])*)?)*?\s+""")
_GIT_V2 = r"git(?:\s+-[^\s;&|]*(?:\s+[^\s;&|-][^\s;&|]*)?)*?\s+"


def _git_kurallari(g):
    return (
        g + r"clean", g + r"reset\b[^;&|\n]*--hard",
        g + r"push\b[^;&|\n]*(\s-f\b|--force|--mirror|--prune|\s\+|--delete|\s-d\b|\s:\S)[^;&|\n]*",
        g + r"branch\b[^;&|\n]*\s(?-i:-[a-zA-Z]*D[a-zA-Z]*)",
        g + r"branch\b(?=[^;&|\n]*\s(?-i:-[a-zA-Z]*d[a-zA-Z]*|--delete)(?![\w-]))"
        r"(?=[^;&|\n]*\s(?-i:-[a-zA-Z]*f[a-zA-Z]*|--force)(?![\w-]))",
    )


# Önceki sürümlerin varsayılan desenleri: kullanıcının kural dosyasında görülürse yenileriyle değiştirilir.
ESKI_VARSAYILAN_DESENLER = (
    r"git\s+(-\w\s+\S+\s+)*clean", r"git\s+(?:-\w\s+\S+\s+)*reset\b[^;&|]*--hard",
    r"git\s+(?:-\w\s+\S+\s+)*push\b[^;&|]*(\s-f\b|--force|--mirror|--prune|\s\+|--delete|\s-d\b|\s:\S)[^;&|]*",
    r"git\s+(?:-\w\s+\S+\s+)*branch\b[^;&|\n]*\s(?-i:-[a-zA-Z]*D[a-zA-Z]*)",
    r"git\s+(?:-\w\s+\S+\s+)*branch\b(?=[^;&|\n]*\s(?-i:-[a-zA-Z]*d[a-zA-Z]*|--delete)(?![\w-]))"
    r"(?=[^;&|\n]*\s(?-i:-[a-zA-Z]*f[a-zA-Z]*|--force)(?![\w-]))",
) + _git_kurallari(_GIT_V2)

VARSAYILAN_KURALLAR = {
    "kara_liste": [
        r"rm", r"del", r"erase", r"rd", r"rmdir", r"remove-item", r"ri",
        r"format\s+[a-z]:", r"format-volume", r"clear-disk", r"initialize-disk",
        r"diskpart", r"reg(\.exe)?\s+delete", r"remove-itemproperty",
        r"cipher\s+/w", r"takeown", r"icacls",
        r"shutil\.rmtree", r"os\.(remove|unlink|rmdir|removedirs)", r"\.unlink\(", r"\.rmdir\(",
        r"rimraf", r"\.rmtree\(", *_git_kurallari(_GIT),
        r"set-executionpolicy", r"shutdown", r"bcdedit", r"vssadmin",
        r"\[(System\.)?IO\.(File|Directory)\]::Delete", r"::Delete\(", r"\.Delete\(", r"(?:%|foreach(?:-object)?)\s+Delete", r"robocopy\b[^;&|]*/(MIR|PURGE)",
        r"restart-computer", r"stop-computer", r"clear-content", r"invoke-expression",
        r"(?:^|[\r\n;&|({])\s*clc(?![\w.-])",
        r"(?:^|[\r\n;&|({])\s*iex(?=\s*(?:[$\"'(@{]|$|[\r\n;&|)}]|-c))",
        r"""__import__\(\s*['"]os['"]\s*\)\.(remove|unlink|rmdir)""",
        r"-enc(odedcommand)?", r"-ec",
        # powershell/pwsh \u00e7a\u011fr\u0131s\u0131nda -Command/-File arg\u00fcman\u0131ndan \u00f6nceki herhangi bir -e\u2026 / /e\u2026 / \u2013e\u2026
        r"(?:powershell|pwsh)(?:\.exe)?(?![\w-])"
        r"(?:\s+(?![-\u2013\u2014/]+(?:" + _onek_zinciri("command") + "|" + _onek_zinciri("file")
        + r"|cwa|commandwithargs)(?![\w-]))[^\s;&|]+)*?"
        r"\s+[-\u2013\u2014/]+(?:" + _onek_zinciri("encodedcommand") + r"|ec)",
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
    if any(d in ESKI_VARSAYILAN_DESENLER for d in sonuc["kara_liste"]):
        # eski varsayılanlarla yazılmış dosya: eski desenleri at, yeni varsayılanları ekle (özel desenler kalır)
        kalan = [d for d in sonuc["kara_liste"] if d not in ESKI_VARSAYILAN_DESENLER]
        sonuc["kara_liste"] = kalan + [d for d in varsayilan["kara_liste"] if d not in kalan]
    gecersiz = [d for d in sonuc["kara_liste"] if _desen_derle(d) is None]
    if gecersiz:
        gecerli = [d for d in sonuc["kara_liste"] if d not in gecersiz]
        sonuc["gecersiz_desenler"] = gecersiz
        sonuc["kara_liste"] = gecerli + [d for d in varsayilan["kara_liste"] if d not in gecerli]
    return sonuc


@functools.lru_cache(maxsize=None)
def _desen_derle(desen: str):
    """Belirteç sınırı ekler: ('(?<![\\w.-])' önde, '(?![\\w-])' sonda). Geçersizse None."""
    onek = "" if desen.startswith(("\\.", "(?:^|")) else r"(?<![\w.-])"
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


_AYGITLAR = frozenset({"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
                      | {f"{a}{n}" for a in ("COM", "LPT") for n in range(1, 10)})


def yol_icinde_mi(yol: str, cwd: Path) -> bool:
    """Yol (ortam değişkenleri/~ açıldıktan sonra) cwd içinde mi? Emin değilse False."""
    try:
        p = os.path.expanduser(os.path.expandvars(str(yol).strip().strip("\"'")))
        if "%" in p or re.search(r"\$\{?[A-Za-z_]", p) or any(ord(c) < 32 for c in p):
            return False  # açılamayan değişken ($env:, $HOME, %X%) / NUL ve denetim karakterleri
        drive, rest = os.path.splitdrive(p)
        if not p or ":" in rest:  # boş / akış (ADS) yolu
            return False
        if drive and rest[:1] not in ("\\", "/"):  # sürücüye göreli: D:x
            return False
        if any(parca.split(".")[0].strip().upper() in _AYGITLAR for parca in re.split(r"[\\/]", rest)):
            return False  # CON, NUL, COM1 ... (nul.txt dahil) aygıt adları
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
_HIVE_RX = re.compile(r"(?<![\w$])(?:hkcu|hklm|hkcr|hku|hkcc):|registry::", re.IGNORECASE)
_PROVIDER_RX = re.compile(r"(?<![\w$])(?:env|cert|function|variable|alias|wsman|temp):"
                          r"(?=[\\/]|\s*(?:$|[|;&)]))", re.IGNORECASE)
_BILINEN_SECENEKLER = {
    "nologo", "quiet", "verbose", "help", "restore", "force", "build", "rebuild", "clean", "target",
    "property", "version", "minimal", "normal", "diag", "diagnostic", "verbosity", "maxcpucount",
    "nodereuse", "detailedsummary",
}
_CD_BITISIK_RX = re.compile(r"^(?:cd|chdir|pushd)(?:\\|/|\.\.)", re.IGNORECASE)
_CD_CIKIS_RX = re.compile(r"(?<![\w.-])(?:(?:cd|chdir|pushd|sl|set-location)\s+[-/](?:\s|$)|popd(?![\w-]))",
                          re.IGNORECASE)
_SECENEK_RX = re.compile(r"^/[A-Za-z][\w-]*(?::[^\\/]*)?$")
_KACIS_RX = re.compile(r"^\\(?:[ntrbfv0]|b\w+)$")


def _secenek_mi(tok: str) -> bool:
    """/p:X, /nologo, /s gibi anahtarlar (yol değil). /Windows, /Users yol sayılır."""
    if not _SECENEK_RX.match(tok):
        return False
    govde = tok[1:]
    return ":" in govde or len(govde) <= 4 or govde.lower() in _BILINEN_SECENEKLER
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


def _disari_mi(komut: str, cwd: Path, ham: bool = True, atla: "set | None" = None,
               harita: "list | None" = None) -> bool:
    """cwd ifadeleri önceden çıkarılmış metni tarar.

    Ham geçişte tırnak içindeki kaçış/sürücü benzeri metinler ("A: 1", "\\bfoo") `atla` kümesine
    normalleştirilmiş metindeki KONUMLARIYLA eklenir (`harita`: ham indeks -> normal indeks);
    tırnaksız geçiş yalnız o konumdaki belirteci atlar, aynı metnin başka bir geçişini değil."""
    atla = atla if atla is not None else set()

    def atlanir(m):
        return (not ham) and m.start() in atla

    def kaydet(m):
        if harita is not None:
            atla.add(harita[m.start()])
    if (_PS_DEGISKEN_RX.search(komut) or _PROVIDER_RX.search(komut) or _HIVE_RX.search(komut)
            or _CD_CIKIS_RX.search(komut)):
        return True
    for m in _TOKEN_RX.finditer(komut):
        tok = m.group(0)
        sonraki = komut[m.end():m.end() + 1]
        onceki = komut[m.start() - 1:m.start()] if m.start() else ""
        if _CD_BITISIK_RX.match(tok):
            return True
        if _DRIVE_BARE_RX.match(tok):
            if atlanir(m):
                continue
            # "A: 1" gibi tırnak içi metin değil, gerçek sürücü belirteci ("D: " hâlâ sürücü)
            kalan = komut[m.end():].lstrip()
            if ham and onceki in ("\"", "'") and sonraki.isspace() and kalan and kalan[0] not in "\"'":
                kaydet(m)
                continue
            return True
        if _KACIS_RX.match(tok):
            if atlanir(m):
                continue
            if ham and onceki in ("\"", "'"):
                kaydet(m)
                continue
            if len(tok) == 2:  # tek karakterlik kaçış
                continue
        if _secenek_mi(tok):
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
    harita, n = [], 0
    for ch in komut:
        harita.append(n)
        if ch not in "^`\"'":
            n += 1
    atla = set()
    return (_disari_mi(komut, cwd, True, atla, harita)
            or _disari_mi(_normalize(komut), cwd, False, atla))


# --- Yazma araçları: ters denetim -------------------------------------------
# İçerik alanları dışındaki HER metin ve HER sözlük anahtarı (her derinlikte) gezilir.
# Yol benzeri olup klasör dışını gösteren değer: yol anahtarı altında ya da sözlük
# anahtarıysa ret, başka yerdeyse uyarılı sor. Derinlik taşması / JSON dışı tür: uyarılı sor.
_DERINLIK = 32
_ICERIK_ANAHTARLARI = frozenset({
    "content", "file_text", "text", "old_str", "new_str", "old_string", "new_string",
    "old", "new", "patch", "diff", "input", "body", "data",
    # Goose `edit` (FileEditParams {path, before, after}) ve benzer arama/değiştir alanları
    "before", "after", "replacement", "search", "replace", "code", "source_code", "new_text", "old_text"})
_YOL_ANAHTAR_RX = re.compile(
    r"path|file(?!_text)|dest|dst|src|source|target|dir|output|location|uri|url|into|^to$|^out$|^loc$|name$",
    re.IGNORECASE)
_URL_RX = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]+://")
_MUTLAK_BAS_RX = re.compile(r"^(?:[A-Za-z]:[\\/]|[\\/]{2}|~|%|\$|file:)", re.IGNORECASE)
_YALNIZ_AYRAC_RX = re.compile(r"^[\\/*]+$")
_YOL_ISARET_RX = re.compile(r"^[A-Za-z]:|%[A-Za-z_][\w()]*%|\$\{?env:|\$\{?home\b", re.IGNORECASE)


def _yol_bicimli(s: str) -> bool:
    """Metin bir dosya yoluna benziyor mu? (http(s) vb. URL'ler yol değildir; file:// yoldur.)"""
    t = s.strip().strip("\"'")
    if not t:
        return False
    if t.lower().startswith("file:"):
        return True
    if _URL_RX.match(t) and "\\" not in t:
        return False
    return "\\" in t or "/" in t or t.startswith(("~", "..")) or bool(_YOL_ISARET_RX.search(t))


def _uri_coz(s: str) -> str:
    """file:///C:/x -> C:/x ; file://sunucu/pay -> \\\\sunucu\\pay ; diğerleri aynen."""
    t = s.strip().strip("\"'")
    if not t.lower().startswith("file:"):
        return s
    from urllib.parse import unquote, urlsplit
    u = urlsplit(t)
    yol = unquote(u.path)
    if u.netloc and u.netloc.lower() != "localhost":
        return "\\\\" + u.netloc + yol.replace("/", "\\")
    if re.match(r"^/[A-Za-z]:", yol):
        yol = yol[1:]
    return yol or "/"


def _yapi_sorunu(obj, derinlik=0) -> "str | None":
    """JSON dışı tür ya da aşırı iç içelik varsa açıklama döner."""
    if derinlik > _DERINLIK:
        return "Girdi çok derin iç içe"
    if obj is None or isinstance(obj, (str, bool, int, float)):
        return None
    if isinstance(obj, dict):
        for k, v in obj.items():
            if not isinstance(k, str):
                return "Beklenmeyen girdi türü"
            s = _yapi_sorunu(v, derinlik + 1)
            if s:
                return s
        return None
    if isinstance(obj, (list, tuple)):
        for v in obj:
            s = _yapi_sorunu(v, derinlik + 1)
            if s:
                return s
        return None
    return "Beklenmeyen girdi türü"


class _YazmaDenetimi:
    def __init__(self, cwd: Path, yama_araci: bool):
        self.cwd = cwd
        self.yama_araci = yama_araci
        self.ret = []      # klasör dışı kesin hedefler
        self.uyarilar = []
        self.yollar = []   # bulunan hedef yollar ("yol anlaşılamadı" denetimi için)

    def _uyar(self, metin):
        if metin not in self.uyarilar:
            self.uyarilar.append(metin)

    def yol(self, s: str, yol_anahtari: bool, deger: bool = True):
        t = s.strip()
        bosluklu = any(c.isspace() for c in t)
        if yol_anahtari:
            # Yol alanı: metnin TAMAMI tek yoldur (bölünmez). Değerde boşluksuz ':' (ADS) da yol sayılır.
            bicimli = _yol_bicimli(s) or (deger and ":" in t and not bosluklu and not _URL_RX.match(t))
            if bicimli and not yol_icinde_mi(_uri_coz(s), self.cwd):
                self.ret.append(s)
            return
        # Yol alanı olmayan değer: çok satırlı metin ve yalnız ayraçtan oluşan belirteç yol değildir.
        if not _yol_bicimli(s) or "\n" in s or "\r" in s or _YALNIZ_AYRAC_RX.match(t):
            return
        if not bosluklu or _MUTLAK_BAS_RX.match(t.strip("\"'")):
            if yol_icinde_mi(_uri_coz(t), self.cwd):
                return  # tek başına çözülebilen, klasör içi yol
            if not bosluklu:
                self._uyar("Girdide klasör dışı yol var")
                return
        # Düzyazı: cwd ifadeleri çıkarılır, kalan belirteçler tek tek denetlenir.
        for tok in _cwd_ifadelerini_cikar(t, self.cwd).split():
            if _YALNIZ_AYRAC_RX.match(tok) or not _yol_bicimli(tok):
                continue
            if not yol_icinde_mi(_uri_coz(tok), self.cwd):
                self._uyar("Girdide klasör dışı yol var")
                return

    def gez(self, obj, anahtar="", derinlik=0, ust_yol=False):
        if derinlik > _DERINLIK:
            self._uyar("Girdi çok derin iç içe")
            return
        k = anahtar.lower()
        if isinstance(obj, str):
            icerik = k in _ICERIK_ANAHTARLARI
            # Yama alanı / yama aracı; ayrıca içerik olmayan alanlardaki çok satırlı metin
            # (ör. edit {"changes": "<diff>"}). Sıradan dosya içeriği hiç ayrıştırılmaz.
            if (self.yama_araci or k in ("patch", "diff", "input") or "patch" in k or "diff" in k
                    or (not icerik and ("\n" in obj or "\r" in obj))):
                _yama_incele(obj, self)
            if icerik:
                return
            yol_anahtari = ust_yol or bool(_YOL_ANAHTAR_RX.search(anahtar))
            if yol_anahtari and obj.strip():
                self.yollar.append(obj)
            if k in _YOL_ANAHTARLARI and obj.strip() and not yol_icinde_mi(obj, self.cwd):
                self.ret.append(obj)  # birincil yol alanı: biçimden bağımsız
            self.yol(obj, yol_anahtari)
        elif isinstance(obj, dict):
            for ak, v in obj.items():
                if not isinstance(ak, str):
                    self._uyar("Beklenmeyen girdi türü")
                    continue
                self.yol(ak, True, deger=False)
                self.gez(v, ak, derinlik + 1, ust_yol or bool(_YOL_ANAHTAR_RX.search(anahtar)))
        elif isinstance(obj, (list, tuple)):
            for v in obj:
                self.gez(v, anahtar, derinlik + 1, ust_yol)
        elif obj is None or isinstance(obj, (bool, int, float)):
            if k in _YOL_ANAHTARLARI:
                self._uyar("Yazılacak yol anlaşılamadı")
        else:
            self._uyar("Beklenmeyen girdi türü")


# --- Yama başlıkları -----------------------------------------------------------
_HUNK_RX = re.compile(r"^@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@")
_CODEX_RX = re.compile(r"^\*\*\*\s*(?:(?:add|update|delete)\s*file|move\s*to)\s*:\s*(.*)$", re.IGNORECASE)
_CODEX_BENZER_RX = re.compile(r"^\*\*\*\s*(?:add|update|delete|move)\b", re.IGNORECASE)
_CODEX_SINIR_RX = re.compile(r"^\*\*\*\s*(begin|end)\s+patch\b", re.IGNORECASE)
_BIRLESIK_RX = re.compile(r"^(---|\+\+\+)[ \t]+(.*)$")
_BAGLAM_ARALIK_RX = re.compile(r"^(?:\*\*\* \d+(?:,\d+)? \*\*\*\*|--- \d+(?:,\d+)? ----)\s*$")
_UZANTI_RX = re.compile(r"^(?:rename|copy)\s+(?:from|to)\s+(.*)$", re.IGNORECASE)
_GIT_YOL = r'(?:"((?:[^"\\]|\\.)*)"|(\S+))'
_GIT_RX = re.compile(r"^diff --git\s+" + _GIT_YOL + r"\s+" + _GIT_YOL + r"\s*$")
_GIT_BOSLUKLU_RX = re.compile(r"^diff --git\s+a/(.+) b/(.+)$")


_C_KACIS = {"n": "\n", "t": "\t", "r": "\r", "a": "\a", "b": "\b", "f": "\f", "v": "\v"}


def _c_tirnak_coz(s: str) -> str:
    """git'in C tırnaklamasını çözer: \\056 (sekizlik bayt), \\n, \\", \\\\ ..."""
    out = bytearray()
    i = 0
    while i < len(s):
        ch = s[i]
        if ch == "\\" and i + 1 < len(s):
            m = re.match(r"[0-7]{1,3}", s[i + 1:])
            if m:
                out.append(int(m.group(0), 8) & 0xFF)
                i += 1 + len(m.group(0))
                continue
            out += _C_KACIS.get(s[i + 1], s[i + 1]).encode("utf-8")
            i += 2
            continue
        out += ch.encode("utf-8")
        i += 1
    return out.decode("utf-8", "replace")


def _yama_yolu(ham: str, onek=True) -> "str | None":
    """Başlık yolunu temizler: tırnak, sekmeden sonraki tarih, a/ b/ öneki. Bozuksa None."""
    s = ham.strip()
    if s.startswith('"'):
        m = re.match(r'"((?:[^"\\]|\\.)*)"', s)
        if not m:
            return None
        s = _c_tirnak_coz(m.group(1))
    else:
        s = s.split("\t")[0].strip()
    if s in ("/dev/null", "NUL", "nul"):
        return ""
    if onek and re.match(r"^[ab]/", s):
        s = s[2:]
    return s


def _yama_incele(metin: str, d: "_YazmaDenetimi"):
    """Yama/diff metnindeki hedef dosya yollarını denetler.

    Yalnızca başlık bölgesindeki (bir dosya bölümünün ilk @@'sinden önce) ve doğrudan
    eşleşmiş '--- '/'+++ ' satırları başlıktır; sayılı hunk gövdesi sayıya göre tüketilir.
    Kesin başlık dışarıdaysa ret; belirsiz/bozuk başlık uyarılı sor."""
    def kesin(ham, onek=True):
        p = _yama_yolu(ham, onek)
        if p is None or (onek is False and not p):
            d._uyar("Yama başlığı anlaşılamadı")
            return
        if p:
            d.yollar.append(p)
            if not yol_icinde_mi(p, d.cwd):
                d.ret.append(p)

    def belirsiz(ham):
        p = _yama_yolu(ham)
        if p and _yol_bicimli(p) and not yol_icinde_mi(p, d.cwd):
            d._uyar("Yama başlığı anlaşılamadı")

    def yarim_hunk():
        if hunk and kalan is not None and (kalan[0] > 0 or kalan[1] > 0):
            d._uyar("Yama hunk satır sayısı tutmuyor")

    satirlar = metin.splitlines()
    # Durumdan bağımsız aday başlıklar: '--- X' + '+++ Y' + '@@' üçlüsü nerede olursa olsun
    # (aşırı sayılı bir hunk'ın yuttuğu sonraki dosya başlığı dahil) kesin başlık sayılır.
    for j in range(len(satirlar) - 2):
        m = _BIRLESIK_RX.match(satirlar[j])
        n = _BIRLESIK_RX.match(satirlar[j + 1])
        if m and n and m.group(1) == "---" and n.group(1) == "+++" and satirlar[j + 2].startswith("@@"):
            for g in (m.group(2), n.group(2)):
                p = _yama_yolu(g)
                if p and not yol_icinde_mi(p, d.cwd):
                    d.ret.append(p)
    hunk = False
    kalan = None  # sayılı hunk: [eski, yeni]; sayısız: None
    i = 0
    while i < len(satirlar):
        s = satirlar[i]
        sonraki = satirlar[i + 1] if i + 1 < len(satirlar) else None
        i += 1
        # Bölüm başlatanlar (hunk gövdesi ' ', '+', '-', '\' ile başlar; bunlar olamaz)
        if s.startswith("diff --git"):
            yarim_hunk()
            hunk = False
            m = _GIT_RX.match(s)
            if m:
                for tirnakli, ham in ((m.group(1), m.group(2)), (m.group(3), m.group(4))):
                    kesin('"%s"' % tirnakli if tirnakli is not None else ham)
            else:
                m = _GIT_BOSLUKLU_RX.match(s)
                if m:
                    kesin(m.group(1), onek=False)
                    kesin(m.group(2), onek=False)
                else:
                    d._uyar("Yama başlığı anlaşılamadı")
            continue
        if s.startswith("Index:"):
            yarim_hunk()
            hunk = False
            kesin(s[len("Index:"):], onek=False)
            continue
        if hunk:
            c = s[:1]
            if kalan is not None:
                if c in (" ", "-", "+", "\\") or s == "":
                    if c != "\\":
                        if c != "+":
                            kalan[0] -= 1
                        if c != "-":
                            kalan[1] -= 1
                    if kalan[0] <= 0 and kalan[1] <= 0:
                        hunk = False
                    continue
                yarim_hunk()  # sayı bitmeden @@ / başlık / başka satır geldi
                hunk = False
            else:
                if c in (" ", "-", "+", "\\") or s == "":
                    m = _BIRLESIK_RX.match(s)
                    n = _BIRLESIK_RX.match(sonraki) if sonraki is not None else None
                    if m and n and m.group(1) == "---" and n.group(1) == "+++":
                        belirsiz(m.group(2))
                        belirsiz(n.group(2))
                    continue
                if not s.startswith("@@"):
                    hunk = False
        # Başlık bölgesi
        t = s.lstrip()
        if t.startswith("***"):
            # Codex biçimi satırları her yerde başlıktır; '*** Begin Patch' hiçbir denetimi kapatmaz.
            m = _CODEX_RX.match(t)
            if m:
                kesin(m.group(1), onek=False)
                continue
            if _CODEX_BENZER_RX.match(t):
                d._uyar("Yama başlığı anlaşılamadı")
                continue
            if _CODEX_SINIR_RX.match(t) or t.startswith("****") or _BAGLAM_ARALIK_RX.match(t):
                continue
            # bağlam diff'i: '*** eski' + '--- yeni'
            if s.startswith(("*** ", "***\t")) and sonraki is not None and _BIRLESIK_RX.match(sonraki) \
                    and sonraki.startswith("---") and not _BAGLAM_ARALIK_RX.match(sonraki):
                kesin(s[3:])
                kesin(_BIRLESIK_RX.match(sonraki).group(2))
                i += 1
                continue
            belirsiz(t[3:])
            continue
        if s.startswith("@@"):
            hunk = True
            m = _HUNK_RX.match(s)
            kalan = [int(m.group(1) or 1), int(m.group(2) or 1)] if m else None
            if kalan is not None and kalan[0] <= 0 and kalan[1] <= 0:
                hunk = False
            continue
        m = _BIRLESIK_RX.match(s)
        if m:
            n = _BIRLESIK_RX.match(sonraki) if sonraki is not None else None
            if m.group(1) == "---" and n and n.group(1) == "+++":
                kesin(m.group(2))
                kesin(n.group(2))
                i += 1
            else:
                belirsiz(m.group(2))
            continue
        m = _UZANTI_RX.match(s)
        if m:
            kesin(m.group(1), onek=False)
    yarim_hunk()  # metin, sayılı hunk bitmeden sona erdi


def _yazma_araci_mi(arac: str) -> bool:
    if "todo" in arac:
        return False
    return arac in YAZMA_ARACLARI or any(p in arac for p in _YAZMA_PARCALARI)


def _metinler(obj, derinlik=0) -> list:
    """Bir girdideki tüm metinleri (iç içe liste/sözlük dahil) düzleştirir."""
    if derinlik > _DERINLIK or obj is None or isinstance(obj, bool):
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

    sorun = _yapi_sorunu(girdi)
    if sorun:
        uyarilar.append(sorun)

    # 3. Klasör sınırı (yazma araçları: ters denetim, bkz. _YazmaDenetimi)
    if yazma:
        d = _YazmaDenetimi(cwd, "patch" in arac)
        d.gez(girdi)
        if d.ret:
            return Karar("ret", "sohbet klasörü dışına yazma")
        if not d.yollar:
            d._uyar("Yazılacak yol anlaşılamadı")
        uyarilar += [u for u in d.uyarilar if u not in uyarilar]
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


# =============================================================================
# GOOSE KÖKÜ VE ACP İSTEMCİSİ — tasarım §7.3
# Goose ayrı bir kök klasörde (GOOSE_PATH_ROOT) çalışır: kullanıcının kendi Goose
# penceresindeki "Always allow" kararları (permission.yaml) bize bulaşmasın.
# Gözlenen yerleşim: <kok>\config\{config.yaml,permission.yaml}, <kok>\data, <kok>\state.
# =============================================================================
import shutil
import subprocess
import threading
from collections import deque

from motor import NO_WINDOW, isi_baglat, surec_agacini_kapat

GOOSE_EKLENTILERI_ACIK = ("developer", "analyze")
# (anahtar, type, name, display_name, description, timeout) — Goose 1.61.1 varsayılan config'inden.
GOOSE_EKLENTILERI = (
    ("computercontroller", "builtin", "computercontroller", "Computer Controller",
     "General computer control tools that don't require you to be a developer or engineer.", 300),
    ("analyze", "platform", "analyze", "Analyze",
     "Analyze code structure with tree-sitter: directory overviews, file details, symbol call graphs", None),
    ("extensionmanager", "platform", "Extension Manager", "Extension Manager",
     "Enable extension management tools for discovering, enabling, and disabling extensions", None),
    ("todo", "platform", "todo", "Todo",
     "Enable a todo list for goose so it can keep track of what it is doing", None),
    ("developer", "platform", "developer", "Developer",
     "Write and edit files, and execute shell commands", None),
    ("summon", "platform", "summon", "Summon", "Load knowledge and delegate tasks to subagents", None),
    ("chatrecall", "platform", "chatrecall", "Chat Recall",
     "Search past conversations and load session summaries for contextual memory", None),
    ("summarize", "platform", "summarize", "Summarize",
     "Load files/directories and get an LLM summary in a single call", None),
    ("apps", "platform", "apps", "Apps", "Create and manage custom Goose apps through chat.", None),
    ("tom", "platform", "tom", "Top Of Mind", "Inject custom context into every turn", None),
    ("code_execution", "platform", "code_execution", "Code Mode",
     "Goose will make extension calls through code execution, saving tokens", None),
    ("scheduler", "platform", "scheduler", "Scheduler", "Create and manage scheduled recipe execution", None),
    ("autovisualiser", "builtin", "autovisualiser", "Auto Visualiser",
     "Data visualization and UI generation tools", 300),
    ("memory", "builtin", "memory", "Memory", "Teach goose your preferences as you go.", 300),
    ("tutorial", "builtin", "tutorial", "Tutorial", "Access interactive tutorials and guides", 300),
)
PERMISSION_BOS = "user:\n  always_allow: []\n  ask_before: []\n  never_allow: []\n"


def goose_bul(ayarlar: dict) -> "Path | None":
    yol = (ayarlar or {}).get("goose_yolu")
    if yol and Path(yol).is_file():
        return Path(yol)
    yerel = os.environ.get("LOCALAPPDATA")
    if yerel:
        p = Path(yerel) / "Programs" / "Goose" / "resources" / "bin" / "goose.exe"
        if p.is_file():
            return p
    bulunan = shutil.which("goose")
    return Path(bulunan) if bulunan else None


def _eklenti_blogu() -> str:
    satir = ["extensions:"]
    for anahtar, tur, ad, gorunen, acik, zaman in GOOSE_EKLENTILERI:
        satir += [f"  {anahtar}:", f"    enabled: {'true' if anahtar in GOOSE_EKLENTILERI_ACIK else 'false'}",
                  f"    type: {tur}", f"    name: {json.dumps(ad)}",
                  f"    description: {json.dumps(acik)}", f"    display_name: {json.dumps(gorunen)}"]
        if zaman:
            satir.append(f"    timeout: {zaman}")
        satir.append("    bundled: true")
    return "\n".join(satir) + "\n"


def _config_metni(model: str) -> str:
    return ("GOOSE_PROVIDER: openai\n" f"GOOSE_MODEL: {json.dumps(model)}\n"
            "GOOSE_TELEMETRY_ENABLED: false\n" + _eklenti_blogu())


def _eklentileri_yenile(metin: str) -> str:
    """Var olan config'te `extensions:` bloğunu bizimkiyle değiştirir (yoksa sona ekler)."""
    satirlar = metin.splitlines()
    out, i, bulundu = [], 0, False
    while i < len(satirlar):
        if satirlar[i].startswith("extensions:"):
            bulundu = True
            out.append(_eklenti_blogu().rstrip("\n"))
            i += 1
            while i < len(satirlar) and (not satirlar[i].strip() or satirlar[i][0] in " \t-#"):
                i += 1
            continue
        out.append(satirlar[i])
        i += 1
    if not bulundu:
        out.append(_eklenti_blogu().rstrip("\n"))
    return "\n".join(out) + "\n"


def goose_kok_hazirla(kok: Path, model: str) -> None:
    cfg = Path(kok) / "config"
    cfg.mkdir(parents=True, exist_ok=True)
    yol = cfg / "config.yaml"
    if yol.exists():
        # Goose bir şey açmış olsa bile eklentiler her açılışta yeniden sabitlenir.
        yol.write_text(_eklentileri_yenile(yol.read_text(encoding="utf-8")), encoding="utf-8", newline="\n")
    else:
        yol.write_text(_config_metni(model), encoding="utf-8", newline="\n")
    # Goose araya "always_allow" yazmış olsa bile her açılışta sıfırlanır.
    (cfg / "permission.yaml").write_text(PERMISSION_BOS, encoding="utf-8", newline="\n")


def goose_ortam(kok: Path, motor_url: str, model: str, baglam: int) -> dict:
    # Kullanıcının GOOSE_*/OPENAI_* değişkenleri ve vekil sunucular ajana sızmasın.
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("GOOSE_", "OPENAI_"))
           and k.upper() not in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY")}
    env.update({
        "GOOSE_PATH_ROOT": str(kok),
        "GOOSE_MODE": "approve",
        "GOOSE_TELEMETRY_OFF": "1",
        "GOOSE_DISABLE_KEYRING": "1",
        "GOOSE_CONTEXT_LIMIT": str(baglam),
        "GOOSE_PROVIDER": "openai",
        "GOOSE_MODEL": model,
        "OPENAI_HOST": motor_url,
        "OPENAI_API_KEY": "yerel",
        "NO_PROXY": "127.0.0.1,localhost",
        "no_proxy": "127.0.0.1,localhost",
    })
    return env


class AcpHata(Exception):
    def __init__(self, mesaj, kod=None):
        super().__init__(mesaj)
        self.kod = kod


class AcpIstemci:
    """goose acp ile JSON-RPC 2.0 (satır satır, stdio).

    Okuyucu iş parçacığı yanıtları ve bildirimleri işler (bildirim callback'i hızlı olmalı).
    Ajandan gelen istekler (session/request_permission ...) her biri kendi iş parçacığında
    `istek` callback'ine verilir; callback bloklayabilir ve içinden istek_gonder / yanitla
    çağrılabilir. Callback hata fırlatırsa ajana JSON-RPC hata yanıtı gider (asla izin değil).
    Süreç ölümü stdout EOF'una değil, ayrı bir proc.wait() izleyicisine bağlıdır.
    """

    def __init__(self, komut, cwd, env, bildirim, istek):
        self._bildirim_cb, self._istek_cb = bildirim, istek
        self._kilit = threading.Lock()
        self._yaz_kilidi = threading.Lock()
        self._bekleyen = {}
        self._sayac = 0
        self._kapandi = False
        self._kapandi_gonderildi = False
        self.stderr_son = deque(maxlen=30)
        self._proc = subprocess.Popen(
            komut, cwd=str(cwd), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, creationflags=NO_WINDOW)
        isi_baglat(self._proc)  # uygulama çökerse goose da ölsün (Win32 iş nesnesi)
        self._okuyucu = threading.Thread(target=self._oku, daemon=True)
        self._err_okuyucu = threading.Thread(target=self._stderr_oku, daemon=True)
        self._izleyici = threading.Thread(target=self._izle, daemon=True)
        for t in (self._okuyucu, self._err_okuyucu, self._izleyici):
            t.start()

    def canli(self) -> bool:
        return self._proc.poll() is None and not self._kapandi

    def stderr_bekle(self, sn: float = 0.5) -> None:
        """Süreç öldüyse stderr okuyucusunun son satırları toplamasına kısa süre tanır."""
        if self._proc.poll() is not None:
            self._err_okuyucu.join(sn)

    def _stderr_oku(self):
        try:
            for ham in self._proc.stderr:
                self.stderr_son.append(ham.decode("utf-8", "replace").rstrip())
        except Exception:
            pass

    def _izle(self):
        try:
            self._proc.wait()
        except Exception:
            pass
        # sürecin son çıktısı okuyucuya ulaşsın diye kısa bekle (torun boruyu tutuyorsa EOF gelmez)
        self._okuyucu.join(0.3)
        self._kapandi_bildir()

    def _oku(self):
        try:
            for ham in self._proc.stdout:
                try:
                    m = json.loads(ham.decode("utf-8", "replace"))
                except ValueError:
                    continue
                if not isinstance(m, dict):
                    continue
                try:
                    self._isle(m)
                except Exception:
                    pass
        except Exception:
            pass
        self._kapandi_bildir()

    def _isle(self, m):
        if "method" in m:
            if "id" in m:
                threading.Thread(target=self._istek_calistir, args=(m,), daemon=True).start()
            else:
                self._bildirim_cb(m)
            return
        with self._kilit:
            bek = self._bekleyen.pop(m.get("id"), None)
        if bek is None:
            return
        bek["yanit"] = m
        bek["olay"].set()

    def _istek_calistir(self, m):
        try:
            self._istek_cb(m)
        except Exception as e:
            try:
                self._yaz({"jsonrpc": "2.0", "id": m.get("id"),
                           "error": {"code": -32603, "message": f"istemci hatası: {e}"}})
            except AcpHata:
                pass

    def _kapandi_bildir(self):
        with self._kilit:
            if self._kapandi_gonderildi:
                return
            self._kapandi_gonderildi = True
            self._kapandi = True
        try:
            self._proc.wait(timeout=5)
        except Exception:
            pass
        try:
            self._bildirim_cb({"method": "_kapandi", "kod": self._proc.poll()})
        except Exception:
            pass
        with self._kilit:
            bekleyenler = list(self._bekleyen.values())
            self._bekleyen.clear()
        for b in bekleyenler:
            b["yanit"] = None
            b["olay"].set()

    def _yaz(self, obj):
        veri = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
        try:
            with self._yaz_kilidi:
                self._proc.stdin.write(veri)
                self._proc.stdin.flush()
        except (OSError, ValueError):
            raise AcpHata("goose kapandı")

    def istek_gonder(self, method, params, zaman_asimi=None) -> dict:
        bek = {"olay": threading.Event(), "yanit": None}
        with self._kilit:
            if self._kapandi or self._proc.poll() is not None:
                raise AcpHata("goose kapandı")
            self._sayac += 1
            i = self._sayac
            self._bekleyen[i] = bek
        try:
            self._yaz({"jsonrpc": "2.0", "id": i, "method": method, "params": params})
        except AcpHata:
            with self._kilit:
                self._bekleyen.pop(i, None)
            raise
        if not bek["olay"].wait(zaman_asimi):
            with self._kilit:
                self._bekleyen.pop(i, None)
            raise AcpHata(f"{method}: zaman aşımı")
        y = bek["yanit"]
        if y is None:
            raise AcpHata("goose kapandı")
        if "error" in y:
            e = y["error"] or {}
            raise AcpHata(str(e.get("message") or e), e.get("code"))
        return y.get("result") or {}

    def yanitla(self, id, sonuc: dict) -> None:
        try:
            self._yaz({"jsonrpc": "2.0", "id": id, "result": sonuc})
        except AcpHata:
            pass

    def bildir(self, method, params) -> None:
        try:
            self._yaz({"jsonrpc": "2.0", "method": method, "params": params})
        except AcpHata:
            pass

    def kapat(self):
        # önce süreci öldür (stdin kapatmak dolu boruda bloklayabilir), sonra boruları kapat
        surec_agacini_kapat(self._proc)
        for boru in (self._proc.stdin, self._proc.stdout, self._proc.stderr):
            try:
                boru.close()
            except Exception:
                pass
        for t in (self._okuyucu, self._err_okuyucu, self._izleyici):
            t.join(2)


# =============================================================================
# AJAN YÖNETİCİSİ — tasarım §7.3: tek goose acp süreci, sohbetler, kayıtlar, tur, izinler
# =============================================================================
import sys
import time
import uuid

from motor import APP_DIR


def _ilk_kelime(baslik: str) -> str:
    m = re.match(r"\s*([\w.-]+)", baslik or "")
    return m.group(1) if m else ""


def _arac_adi_meta(u: dict) -> str:
    return str((((u.get("_meta") or {}).get("goose") or {}).get("toolCall") or {}).get("toolName") or "")


# Atölye'nin kendi yönettiği, ajanın yazamayacağı yerler (proje köküne göre)
ATOLYE_KORUNAN_DIZINLER = ((".atolye",), ("gradle", "wrapper"))
ATOLYE_KORUNAN_DOSYALAR = ("gradlew", "gradlew.bat")


def _yol_parcalari(p: Path) -> list:
    # Windows ad sonundaki nokta/boşlukları yok sayar ("gradlew." == "gradlew"); büyük/küçük harf duyarsız
    return [x.rstrip(". ").casefold() if x.rstrip(". ") else x.casefold() for x in p.parts]


def _atolye_goreli(yol: str, cwd: Path):
    """Yolun cwd'ye göre parçaları (casefold); boş yol / proje dışı -> None. Çözülemezse hata yükseltir."""
    p = os.path.expanduser(os.path.expandvars(_uri_coz(str(yol)).strip().strip("\"'")))
    if not p:
        return None
    pp = Path(p)
    if not pp.is_absolute():
        pp = Path(cwd) / pp
    hedef = _yol_parcalari(pp.resolve())
    kok = _yol_parcalari(Path(cwd).resolve())
    if hedef[:len(kok)] != kok:
        return None
    goreli = hedef[len(kok):]
    if goreli and ":" in goreli[-1]:   # NTFS akışı (ad:akış[:tür], ör. "local.properties::$DATA") = aynı dosya
        ad = goreli[-1].split(":", 1)[0].rstrip(". ")
        goreli = goreli[:-1] + [ad] if ad else goreli[:-1]
    return goreli


def atolye_korunan_mu(yol: str, cwd: Path) -> bool:
    """Yol (cwd'ye göre çözülmüş) Atölye'nin korunan dosya/klasörlerinden birini mi gösteriyor?
    Çözülemeyen yol güvenli tarafta kalır (True)."""
    try:
        goreli = _atolye_goreli(yol, cwd)
    except (OSError, ValueError):
        return True
    if goreli is None:
        return False
    if any(goreli[:len(d)] == list(d) for d in ATOLYE_KORUNAN_DIZINLER):
        return True
    return len(goreli) == 1 and goreli[0] in ATOLYE_KORUNAN_DOSYALAR


# Atölye'nin kendi gradlew'u çalıştırdığı derleme betikleri/ayarları: yazma her zaman kullanıcıya sorulur,
# içerikte komut çalıştırma deseni varsa reddedilir (tasarım §7.3).
ATOLYE_BETIK_KOMUT_RX = re.compile(
    r"\bExec\b|exec\s*\{|commandLine|ProcessBuilder|Runtime\.getRuntime|javaexec|providers\.exec", re.IGNORECASE)


def atolye_betik_mi(yol: str, cwd: Path) -> bool:
    """Yol bir Gradle derleme betiği/ayarı mı (*.gradle(.kts), settings.gradle*, gradle.properties,
    local.properties, gradle/*.toml, buildSrc/**)? Çözülemeyen yol güvenli tarafta kalır (True)."""
    try:
        goreli = _atolye_goreli(yol, cwd)
    except (OSError, ValueError):
        return True
    if not goreli:
        return False
    ad = goreli[-1]
    return (ad.endswith(".gradle.kts") or ad.endswith(".gradle") or ad.startswith("settings.gradle")
            or ad in ("gradle.properties", "local.properties")
            or (goreli[0] == "gradle" and ad.endswith(".toml")) or goreli[0] == "buildsrc")


def _metinde_desen(obj, rx, derinlik=0) -> bool:
    """Girdideki herhangi bir metin değeri `rx` ile eşleşiyor mu?"""
    if derinlik > _DERINLIK:
        return True
    if isinstance(obj, str):
        return bool(rx.search(obj))
    if isinstance(obj, dict):
        return any(_metinde_desen(v, rx, derinlik + 1) for v in obj.values())
    if isinstance(obj, (list, tuple)):
        return any(_metinde_desen(v, rx, derinlik + 1) for v in obj)
    return False


# Varsayılan açık eklentilerin (GOOSE_EKLENTILERI_ACIK: developer, analyze) salt-okuma araçları.
# Gerçek Goose'un gönderdiği araç listesi: analyze, edit, load_skill, read_image, shell, tree, write.
ATOLYE_OKUMA_ARACLARI = frozenset({"tree", "analyze"})


# Atölye'de komut anahtarı istisnası ve otomatik kabul alan yazma araçları: yalnız developer
# eklentisinin tam adları (gerçek liste: write, edit; eski sürümlerde text_editor). Ada "edit"/"write"
# içeren başka araçlar (ör. ext__edit_and_run) yazma sayılmaz.
ATOLYE_YAZMA_ARACLARI = frozenset({"write", "edit", "text_editor"})


def _atolye_yazma_araci_mi(ad: str) -> bool:
    onek, _, kok = str(ad).lower().rpartition("__")
    return onek in ("", "developer") and kok in ATOLYE_YAZMA_ARACLARI


def _atolye_okuma_araci_mi(ad: str) -> bool:
    ad = str(ad).lower()
    onek, _, kok = ad.rpartition("__")
    if onek and onek not in ("developer", "analyze"):
        return False
    return kok in ATOLYE_OKUMA_ARACLARI


# Yol argümanlı dosya okuyucular. Model read_image'ı kaynak dosya okuyucu gibi kullanıyor (gerçek koşu 2):
# yol proje içi bir metin dosyasıysa okuma sayılır (otomatik kabul), proje dışıysa ret; gerçek resim karta.
ATOLYE_DOSYA_OKUMA_ARACLARI = frozenset({"read_image", "read_file"})
ATOLYE_METIN_UZANTILARI = frozenset({".kt", ".kts", ".xml", ".java", ".json", ".properties", ".md", ".txt",
                                     ".pro", ".gradle"})


def _atolye_dosya_okuma(adlar: list, girdi, cwd: Path) -> "str | None":
    """Metin dosyası okuyan read_image/read_file çağrısı: "ic" (proje içi), "dis" (proje dışı); değilse None."""
    if not adlar or not isinstance(girdi, dict):
        return None
    for ad in adlar:
        onek, _, kok = str(ad).lower().rpartition("__")
        if onek not in ("", "developer") or kok not in ATOLYE_DOSYA_OKUMA_ARACLARI:
            return None
    yollar = [v for k, v in girdi.items() if isinstance(k, str) and k.lower() in _YOL_ANAHTARLARI]
    if len(yollar) != 1 or not isinstance(yollar[0], str) or not yollar[0].strip():
        return None
    try:
        uzanti = Path(_uri_coz(yollar[0]).strip().strip("\"'")).suffix.lower()
    except (OSError, ValueError):
        return None
    if uzanti not in ATOLYE_METIN_UZANTILARI:
        return None
    try:
        goreli = _atolye_goreli(yollar[0], cwd)
    except (OSError, ValueError):
        return "dis"
    if not goreli:
        return "dis"
    # korunan yerler (.atolye, gradle/wrapper, gradlew*) ve local.properties (SDK yolu) kartta sorulur;
    # öteki derleme betiklerini okumak zararsız
    if (any(goreli[:len(d)] == list(d) for d in ATOLYE_KORUNAN_DIZINLER)
            or (len(goreli) == 1 and goreli[0] in ATOLYE_KORUNAN_DOSYALAR) or goreli[-1] == "local.properties"):
        return None
    return "ic"


def _komut_anahtari_var(obj, derinlik=0) -> bool:
    """Girdinin herhangi bir derinliğinde komut anahtarı (command/cmd/script/code) var mı?"""
    if derinlik > _DERINLIK:
        return True   # taranamayan derinlik: güvenli taraf
    if isinstance(obj, dict):
        return any((isinstance(k, str) and k.lower() in _KOMUT_ANAHTARLARI) or _komut_anahtari_var(v, derinlik + 1)
                   for k, v in obj.items())
    if isinstance(obj, (list, tuple)):
        return any(_komut_anahtari_var(v, derinlik + 1) for v in obj)
    return False


def _yazma_hedefleri(arac: str, girdi, cwd: Path) -> list:
    """Bekçi'nin yazma aracı yol çıkarımı (yol alanları + yama başlıkları)."""
    d = _YazmaDenetimi(cwd, "patch" in arac)
    d.gez(girdi)
    return list(d.yollar) + list(d.ret)


class AjanYoneticisi:
    KURALLAR_YOLU = APP_DIR / "ajan-kurallar.json"

    def __init__(self, yayinla, atolye_yayinla=None):
        self._yayinla_cb = yayinla
        self._atolye_cb = atolye_yayinla
        self._kilit = threading.RLock()
        self._yeni_kilidi = threading.Lock()
        self._kayit_kilidi = threading.Lock()
        self._json_kilidi = threading.Lock()
        self._istemci = None
        self._nesil = 0              # her baslat/kapat'ta artar; eski süreç callback'leri yok sayılır
        self._kapali = False
        self._durum = "durdu"
        self._hata = ""
        self._klasor = None
        self._goose = None
        self._kurallar = None
        self._sohbetler = []
        self._yuklu = set()          # bu süreçte new/load edilmiş session_id'ler
        self._yukleniyor = None      # session/load sırasında replay'i bastırılan session_id
        self._aktif_no = None
        self._tur = None             # çalışan turun sohbet no'su
        self._iptal = set()          # durdur() çağrılmış sohbet no'ları (sonraki gonder'e dek)
        self._bekleyen = {}          # yerel token -> {"acp_id", "secenekler", "no", "tid", ...}
        self._hep = {}               # no -> {araç adları}
        self._araclar = {}           # (no, toolCallId) -> {"arac","girdi","baslik","cikti"}
        self._mesaj = {}             # no -> tur boyunca biriken mesaj parçaları
        self._kullanim = {"used": 0, "size": 0}
        self.son_tur_sonucu = {}
        self._atolye = {}            # Atölye session_id -> {"cwd","onay","metin","araclar","bilgi","iptal"}
        self._atolye_tur = None      # çalışan Atölye turunun session_id'si

    # ---- yardımcılar ----
    def _yayinla(self, olay: dict) -> None:
        try:
            self._yayinla_cb(olay)
        except Exception:
            pass

    def _atolye_yayinla(self, olay: dict) -> None:
        if self._atolye_cb is None:
            return
        try:
            self._atolye_cb(olay)
        except Exception:
            pass

    def _durum_yayinla(self, durum: str, hata: str = "") -> None:
        with self._kilit:
            self._durum, self._hata = durum, hata
        self._yayinla({"type": "ajan_durum", "durum": durum, "hata": hata})

    def _kayit_yolu(self, no: int) -> Path:
        return self._goose / ".kayitlar" / f"Sohbet {no}.jsonl"

    def _kayit_yaz(self, no: int, kayit: dict) -> None:
        if self._goose is None:
            return
        try:
            with self._kayit_kilidi:
                yol = self._kayit_yolu(no)
                yol.parent.mkdir(parents=True, exist_ok=True)
                with open(yol, "a", encoding="utf-8", newline="\n") as f:
                    f.write(json.dumps(kayit, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def _mesaj_bosalt(self, no: int) -> None:
        with self._kilit:
            parcalar = self._mesaj.pop(no, None)
        if parcalar:
            self._kayit_yaz(no, {"tip": "ajan_mesaj", "metin": "".join(parcalar)})

    def _olay(self, olay: dict, kaydet: bool = True) -> None:
        """Olayı ekrana yayınlar; kaydet ise (type -> tip) sohbet kaydına da yazar."""
        self._yayinla(olay)
        no = olay.get("no")
        if kaydet and isinstance(no, int):   # Atölye olayları (no="atolye") kayda yazılmaz
            self._mesaj_bosalt(no)
            k = {("tip" if a == "type" else a): v for a, v in olay.items() if a != "no"}
            self._kayit_yaz(no, k)

    def _sohbet(self, no: int) -> "dict | None":
        with self._kilit:
            for s in self._sohbetler:
                if s["no"] == no:
                    return s
        return None

    def _no_session(self, sid) -> "int | None":
        with self._kilit:
            for s in self._sohbetler:
                if s["session_id"] == sid:
                    return s["no"]
        return None

    def _sohbetler_kaydet(self) -> None:
        # tek yazma kilidi: anlık görüntü + geçici dosya + replace birlikte; geçici ad benzersiz
        with self._json_kilidi:
            with self._kilit:
                veri = json.dumps(self._sohbetler, ensure_ascii=False, indent=2)
            yol = self._goose / "sohbetler.json"
            gecici = yol.with_name(f"sohbetler.json.{uuid.uuid4().hex}.tmp")
            try:
                gecici.write_text(veri, encoding="utf-8", newline="\n")
                os.replace(gecici, yol)
            finally:
                try:
                    gecici.unlink()
                except OSError:
                    pass

    def _sohbetleri_oku(self) -> list:
        yol = self._goose / "sohbetler.json"
        if not yol.exists():
            return []
        ham = None
        for deneme in range(3):
            try:
                ham = yol.read_text(encoding="utf-8")
                break
            except OSError as e:
                if deneme == 2:   # geçerli olabilecek dosyayı kenara koyma
                    raise RuntimeError(f"sohbetler.json okunamadı: {e}")
                time.sleep(0.1)
        try:
            veri = json.loads(ham)
            if not isinstance(veri, list):
                raise ValueError("liste değil")
            return [d for d in veri if isinstance(d, dict) and isinstance(d.get("no"), int)
                    and d.get("session_id") and d.get("klasor")]
        except ValueError:
            try:
                os.replace(yol, yol.with_name(f"sohbetler.json.bozuk-{time.strftime('%Y%m%d-%H%M%S')}"))
            except OSError:
                pass
            return []

    def _sonraki_no(self) -> int:
        """Dizindeki, diskteki Sohbet N klasörlerinden ve kayıtlardan en büyük N'in bir fazlası."""
        enb = max([s["no"] for s in self._sohbetler] + [0])
        rx = re.compile(r"^Sohbet (\d+)(?:\.jsonl)?$")
        for dizin in (self._goose, self._goose / ".kayitlar"):
            try:
                for ad in os.listdir(dizin):
                    m = rx.match(ad)
                    if m:
                        enb = max(enb, int(m.group(1)))
            except OSError:
                pass
        return enb + 1

    def _istemci_al(self):
        with self._kilit:
            ist = self._istemci
            if ist is None or self._durum != "bagli" or not ist.canli():
                raise RuntimeError("Goose bağlı değil")
            return ist

    # ---- yaşam döngüsü ----
    def baslat(self, klasor: Path, motor_url: str, model: str, baglam: int,
               komut: "list | None" = None, ayarlar: "dict | None" = None) -> None:
        self._kapat(sessiz=True)
        klasor = Path(klasor)
        with self._kilit:
            self._nesil += 1
            nesil = self._nesil
            self._kapali = False
            self._goose = klasor / "Goose"
            self._klasor = klasor
            self._bekleyen.clear()
            self._yuklu.clear()
            self._araclar.clear()
            self._hep.clear()
            self._mesaj.clear()
            self._iptal.clear()
            self._tur = None
            self._aktif_no = None
            self._atolye.clear()
            self._atolye_tur = None
        self._durum_yayinla("baglaniyor")
        ist = None
        try:
            self._goose.mkdir(parents=True, exist_ok=True)
            self._sohbetler = self._sohbetleri_oku()
            self._kurallar = kurallari_oku(self.KURALLAR_YOLU)
            if komut is None:
                exe = goose_bul(ayarlar or {})
                if exe is None:
                    raise RuntimeError("goose.exe bulunamadı")
                komut = [str(exe), "acp"]
            kok = self._goose / ".goose"
            goose_kok_hazirla(kok, model)
            env = goose_ortam(kok, motor_url, model, baglam)
            # Süreç dizini boş, nötr bir klasör: Bekçi göreli yolları "Sohbet N"e göre çözer, goose da
            # oturum cwd'sini session/new ile alır. Goose\ olsaydı göreli yollar .kayitlar'a ulaşırdı.
            calisma = kok / "cwd"
            calisma.mkdir(parents=True, exist_ok=True)
            ist = AcpIstemci(komut, calisma, env,
                             lambda m, n=nesil: self._bildirim(m, n),
                             lambda m, n=nesil: self._istek(m, n))
            with self._kilit:
                eski = nesil != self._nesil or self._kapali
                if not eski:
                    self._istemci = ist
            if eski:   # baslat sürerken kapat/baslat araya girdi: bu istemci artık kimsenin
                ist.kapat()
                return
            ist.istek_gonder("initialize", {"protocolVersion": 1, "clientCapabilities": {}}, 60)
        except Exception as e:
            with self._kilit:
                gecerli = nesil == self._nesil and not self._kapali
            if gecerli:
                mesaj = str(e) or "Goose başlatılamadı"
                if ist is not None:
                    ist.stderr_bekle()
                    son = [s for s in list(ist.stderr_son)[-5:] if s.strip()]
                    if son:
                        mesaj += "\n" + "\n".join(son)
                self._istemci_birak()
                self._durum_yayinla("hata", mesaj)
            elif ist is not None:
                threading.Thread(target=ist.kapat, daemon=True).start()
            return
        with self._kilit:
            if self._kapali or nesil != self._nesil or self._durum == "hata":
                return
            self._durum, self._hata = "bagli", ""
        self._yayinla({"type": "ajan_durum", "durum": "bagli", "hata": ""})

    def _istemci_birak(self) -> None:
        with self._kilit:
            ist, self._istemci = self._istemci, None
        if ist is not None:
            threading.Thread(target=ist.kapat, daemon=True).start()

    def _kapat(self, sessiz: bool) -> None:
        with self._kilit:
            onceki = self._durum
            self._nesil += 1
            self._kapali = True
            ist, self._istemci = self._istemci, None
            self._bekleyen.clear()
            self._tur = None
            self._atolye.clear()
            self._atolye_tur = None
            self._durum = "durdu"
        if ist is not None:
            ist.kapat()
        if not sessiz and onceki != "durdu":
            self._yayinla({"type": "ajan_durum", "durum": "durdu", "hata": ""})

    def kapat(self) -> None:
        self._kapat(sessiz=False)

    def sohbetler(self) -> list:
        with self._kilit:
            return [dict(s) for s in self._sohbetler]

    def bilgi(self) -> dict:
        with self._kilit:
            return {"durum": self._durum, "aktif_no": self._aktif_no, "tur": self._tur,
                    "bekleyen": [self._izin_olayi(i, b) for i, b in self._bekleyen.items()],
                    "kullanim": dict(self._kullanim), "hata": self._hata}

    def tur_suruyor(self) -> bool:
        with self._kilit:
            return self._tur is not None or self._atolye_tur is not None

    def izin_bekliyor(self) -> bool:
        with self._kilit:
            return bool(self._bekleyen)

    # ---- sohbetler ----
    def yeniden_adlandir(self, no: int, ad: str) -> dict:
        """Yalnız görünen adı değiştirir (klasör aynı kalır); Goose başlığı artık ezmez."""
        if not isinstance(ad, str):
            raise ValueError("Ad 1-80 karakter olmalı")
        ad = "".join(c for c in ad if not (c < " " or c == "\x7f" or "\ud800" <= c <= "\udfff")).strip()
        if not 1 <= len(ad) <= 80:
            raise ValueError("Ad 1-80 karakter olmalı")
        s = self._sohbet(no)
        if s is None:
            raise KeyError(no)
        with self._kilit:
            eski = (s.get("baslik"), s.get("elle_ad"))
            s["baslik"], s["elle_ad"] = ad, True
            kopya = dict(s)
        try:
            self._sohbetler_kaydet()
        except OSError as e:
            with self._kilit:
                for anahtar, deger in zip(("baslik", "elle_ad"), eski):
                    if deger is None:
                        s.pop(anahtar, None)
                    else:
                        s[anahtar] = deger
            raise RuntimeError(f"sohbetler.json yazılamadı: {e}")
        self._yayinla({"type": "ajan_sohbetler", "no": no})
        return kopya

    def yeni(self) -> dict:
        ist = self._istemci_al()
        with self._yeni_kilidi:
            with self._kilit:
                no = self._sonraki_no()
            ad = f"Sohbet {no}"
            klasor = self._goose / ad
            klasor.mkdir(parents=True, exist_ok=True)
            sonuc = ist.istek_gonder("session/new", {"cwd": str(klasor), "mcpServers": []}, 60)
            simdi = time.strftime("%Y-%m-%dT%H:%M:%S")
            kayit = {"no": no, "ad": ad, "klasor": str(klasor), "session_id": sonuc["sessionId"],
                     "olusturma": simdi, "son": simdi}
            with self._kilit:
                self._sohbetler.append(kayit)
            try:
                try:
                    self._sohbetler_kaydet()
                except OSError:
                    time.sleep(0.05)
                    self._sohbetler_kaydet()
            except OSError as e:
                with self._kilit:
                    if kayit in self._sohbetler:
                        self._sohbetler.remove(kayit)
                raise RuntimeError(f"sohbetler.json yazılamadı: {e}")
            with self._kilit:
                self._yuklu.add(kayit["session_id"])
                self._aktif_no = no
            return dict(kayit)

    def hata_bildir(self, mesaj: str) -> None:
        """Başlatma ajan dışında (motor) başarısız olduysa: bağlı istemci yoksa durumu "hata" yapar,
        böylece /api/durum yoklaması hatayı "durdu" ile ezmez."""
        with self._kilit:
            if self._istemci is None:
                self._durum, self._hata = "hata", mesaj
        self._yayinla({"type": "ajan_durum", "durum": "hata", "hata": mesaj})

    def _hata_yayinla(self, mesaj: str) -> None:
        with self._kilit:
            durum = self._durum
        self._yayinla({"type": "ajan_durum", "durum": durum, "hata": mesaj})

    def ac(self, no: int) -> dict:
        ist = self._istemci_al()
        s = self._sohbet(no)
        if s is None:
            raise KeyError(no)
        if s["session_id"] not in self._yuklu:
            with self._kilit:
                self._yukleniyor = s["session_id"]
            try:
                ist.istek_gonder("session/load", {"sessionId": s["session_id"], "cwd": s["klasor"],
                                                  "mcpServers": []}, 120)
            except AcpHata as e:
                mesaj = f"Sohbet {no} yüklenemedi: {e}"
                self._hata_yayinla(mesaj)
                raise RuntimeError(mesaj)
            finally:
                with self._kilit:
                    self._yukleniyor = None
            with self._kilit:
                self._yuklu.add(s["session_id"])
        with self._kilit:
            self._aktif_no = no
        return dict(s)

    def gecmis(self, no: int) -> list:
        yol = self._kayit_yolu(no)
        out = []
        try:
            for satir in yol.read_text(encoding="utf-8").splitlines():
                try:
                    out.append(json.loads(satir))
                except ValueError:
                    pass
        except OSError:
            pass
        return out

    # ---- tur ----
    def gonder(self, no: int, metin: str) -> None:
        ist = self._istemci_al()
        s = self._sohbet(no)
        if s is None:
            raise KeyError(no)
        with self._kilit:
            if self._tur is not None or self._atolye_tur is not None:
                raise RuntimeError("tur sürüyor")
            yuklu = s["session_id"] in self._yuklu
        if not yuklu:
            self.ac(no)   # bu süreçte yüklenmemiş oturum: önce session/load (hata -> RuntimeError)
        with self._kilit:
            if self._tur is not None or self._atolye_tur is not None:
                raise RuntimeError("tur sürüyor")
            self._tur = no
            self._aktif_no = no
            self._iptal.discard(no)
            nesil = self._nesil
        self._kayit_yaz(no, {"tip": "kullanici", "metin": metin})
        threading.Thread(target=self._tur_calistir, args=(ist, s, metin, nesil), daemon=True).start()

    def _tur_calistir(self, ist, s: dict, metin: str, nesil: int) -> None:
        no = s["no"]
        neden, sonuc, hata = "hata", {}, ""
        try:
            sonuc = ist.istek_gonder("session/prompt", {
                "sessionId": s["session_id"], "prompt": [{"type": "text", "text": metin}]}, None)
            neden = sonuc.get("stopReason") or "end_turn"
        except AcpHata as e:
            hata = str(e)
        except Exception as e:
            hata = str(e) or "beklenmeyen hata"
        with self._kilit:
            if nesil != self._nesil:
                return
            self.son_tur_sonucu = sonuc
            self._tur = None
            s["son"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            artik = [(i, self._bekleyen.pop(i)) for i in [i for i, b in self._bekleyen.items() if b["no"] == no]]
        for _, b in artik:   # tur bitti ama izin açık kaldı: ajan beklemesin
            ist.yanitla(b["acp_id"], {"outcome": {"outcome": "cancelled"}})
            self._olay({"type": "ajan_karar", "no": no, "id": b["tid"], "karar": "iptal"})
        try:
            self._sohbetler_kaydet()
        except OSError:
            pass
        olay = {"type": "ajan_tur_bitti", "no": no, "stopReason": neden}
        if hata:
            olay["hata"] = hata
        self._olay(olay)

    def durdur(self) -> None:
        with self._kilit:
            no = self._tur
            ist = self._istemci
            if no is not None:
                self._iptal.add(no)
            # yalnız sohbet izinleri; Atölye kartları Atölye turunun kendi durdur'una aittir
            sohbet = [i for i, b in self._bekleyen.items() if b["no"] != "atolye"]
            bekleyenler = [self._bekleyen.pop(i) for i in sohbet]
        s = self._sohbet(no) if no is not None else None
        if ist is not None and s is not None:
            ist.bildir("session/cancel", {"sessionId": s["session_id"]})
        for b in bekleyenler:
            if ist is not None:
                ist.yanitla(b["acp_id"], {"outcome": {"outcome": "cancelled"}})
            self._olay({"type": "ajan_karar", "no": b["no"], "id": b["tid"], "karar": "iptal"})

    # ---- izinler ----
    @staticmethod
    def _izin_olayi(istek_id: str, b: dict) -> dict:
        o = {"type": "ajan_izin", "no": b["no"], "istek_id": istek_id, "id": b["tid"], "arac": b["arac"],
             "baslik": b["baslik"], "girdi": b["girdi"], "uyari": b["uyari"],
             "hep_gizli": b["hep_gizli"]}
        if "sid" in b:
            o["sid"] = b["sid"]
        return o

    @staticmethod
    def _secenek(secenekler, tur: str) -> "str | None":
        for o in secenekler or []:
            if isinstance(o, dict) and o.get("kind") == tur and o.get("optionId"):
                return o["optionId"]
        return None

    def _yanit_sec(self, ist, acp_id, secenekler, tur: str) -> None:
        sec = self._secenek(secenekler, tur)
        if sec is None:   # istenen türde seçenek yok: asla uydurma id gönderme
            ist.yanitla(acp_id, {"outcome": {"outcome": "cancelled"}})
        else:
            ist.yanitla(acp_id, {"outcome": {"outcome": "selected", "optionId": sec}})

    def _istek(self, m: dict, nesil: int) -> None:
        if m.get("method") != "session/request_permission":
            raise AcpHata(f"desteklenmeyen istek: {m.get('method')}")
        p = m.get("params") or {}
        acp_id = m.get("id")
        secenekler = p.get("options") or []
        with self._kilit:
            ist = self._istemci
            gecerli = nesil == self._nesil and not self._kapali and self._durum != "hata"
        if ist is None or not gecerli:
            return
        no = self._no_session(p.get("sessionId"))
        tc = p.get("toolCall") or {}
        tid = tc.get("toolCallId")
        if no is None:
            with self._kilit:
                atolye = p.get("sessionId") in self._atolye
            if atolye:
                self._atolye_istek(ist, acp_id, secenekler, p.get("sessionId"), tc, nesil)
                return
        s = self._sohbet(no) if no is not None else None
        if s is None:
            self._yanit_sec(ist, acp_id, secenekler, "reject_once")
            return
        with self._kilit:
            iptal = no in self._iptal or self._tur != no
        if iptal:
            ist.yanitla(acp_id, {"outcome": {"outcome": "cancelled"}})
            self._olay({"type": "ajan_karar", "no": no, "id": tid, "karar": "iptal"})
            return
        with self._kilit:
            bilgi = (self._araclar.get((no, tid)) or {}) if tid else {}
        baslik, girdi, arac, supheli, _ = self._arac_cozumle(tc, bilgi)
        with self._kilit:
            hep = set() if supheli or not arac else set(self._hep.get(no, ()))
        karar = degerlendir(arac, girdi if girdi is not None else {}, Path(s["klasor"]),
                            self._kurallar or {}, hep)
        if karar.tur in ("ret", "kabul"):
            with self._kilit:   # durdur() ile yarış: karar + yanıt aynı kilit altında
                if nesil != self._nesil or self._kapali:
                    return
                if no in self._iptal or self._tur != no:
                    ist.yanitla(acp_id, {"outcome": {"outcome": "cancelled"}})
                    sonuc, neden = "iptal", ""
                else:
                    self._yanit_sec(ist, acp_id, secenekler, "reject_once" if karar.tur == "ret" else "allow_once")
                    sonuc, neden = ("otomatik_ret" if karar.tur == "ret" else "otomatik_kabul"), karar.neden
                self._olay({"type": "ajan_karar", "no": no, "id": tid, "karar": sonuc, "neden": neden}
                           if neden else {"type": "ajan_karar", "no": no, "id": tid, "karar": sonuc})
        else:
            istek_id = uuid.uuid4().hex
            b = {"acp_id": acp_id, "secenekler": secenekler, "no": no, "tid": tid, "arac": arac,
                 "baslik": baslik, "girdi": girdi, "uyari": karar.uyari,
                 "hep_gizli": karar.hep_gizli or supheli}
            iptal = False
            with self._kilit:
                if nesil != self._nesil or self._kapali or self._durum == "hata":
                    return
                if no in self._iptal or self._tur != no:
                    iptal = True
                else:
                    self._bekleyen[istek_id] = b
                    # yayın kilit altında: durdur()'un "iptal" olayından önce sıralanır
                    self._olay(self._izin_olayi(istek_id, b))
            if iptal:
                ist.yanitla(acp_id, {"outcome": {"outcome": "cancelled"}})
                self._olay({"type": "ajan_karar", "no": no, "id": tid, "karar": "iptal"})

    @staticmethod
    def _arac_cozumle(tc: dict, bilgi: dict):
        """İzin isteği + önceki tool_call bildiriminden (baslik, girdi, arac, supheli, gercek_adlar)."""
        baslik = tc.get("title") or bilgi.get("baslik") or ""
        girdi = tc.get("rawInput") if tc.get("rawInput") is not None else bilgi.get("girdi")
        # yalnızca gerçek _meta adları güvenilir; başlıktan türetilen ad "hep" için sayılmaz
        ad_bildirim = str(bilgi.get("meta") or "")
        ad_istek = _arac_adi_meta(tc)
        arac = ad_istek or ad_bildirim or _ilk_kelime(baslik)
        supheli = (not (ad_bildirim or ad_istek)) or bool(ad_bildirim and ad_istek and ad_bildirim != ad_istek)
        return baslik, girdi, arac, supheli, [a for a in (ad_istek, ad_bildirim) if a]

    def izin_cevapla(self, istek_id: str, karar: str, no: "int | str | None" = None) -> bool:
        if karar not in ("kabul", "hep", "ret"):
            return False
        with self._kilit:
            b = self._bekleyen.get(istek_id)
            ist = self._istemci
            if b is None or ist is None or (no is not None and b["no"] != no):
                return False
            del self._bekleyen[istek_id]
            if karar == "hep" and not b["hep_gizli"] and b["arac"]:
                self._hep.setdefault(b["no"], set()).add(str(b["arac"]).lower())
            if "sid" in b:   # Atölye kartı: karar yanıttan önce tur sonucuna yazılır
                self._atolye_karar_yaz(b["sid"], b["tid"], "ret" if karar == "ret" else "kabul")
        self._yanit_sec(ist, b["acp_id"], b["secenekler"], "reject_once" if karar == "ret" else "allow_once")
        self._olay({"type": "ajan_karar", "no": b["no"], "id": b["tid"],
                    "karar": "ret" if karar == "ret" else "kabul"})
        if "sid" in b:
            self._atolye_yayinla({"tip": "karar", "sid": b["sid"], "id": b["tid"],
                                  "karar": "ret" if karar == "ret" else "kabul"})
        return True

    # ---- bildirimler ----
    def _bildirim(self, m: dict, nesil: int) -> None:
        with self._kilit:
            if nesil != self._nesil:
                return
        yontem = m.get("method")
        if yontem == "_kapandi":
            self._kapandi(m.get("kod"))
        elif yontem == "session/update":
            self._guncelle(m.get("params") or {})

    def _kapandi(self, kod) -> None:
        with self._kilit:
            if self._kapali or self._durum == "hata":
                return
            self._bekleyen.clear()
        self._durum_yayinla("hata", f"Goose kapandı (kod {kod})")

    def _guncelle(self, p: dict) -> None:
        sid = p.get("sessionId")
        with self._kilit:
            if sid is not None and sid == self._yukleniyor:
                return  # session/load geçmiş tekrarı: ekrana gönderilmez
        no = self._no_session(sid)
        u = p.get("update") or {}
        tur = u.get("sessionUpdate")
        if no is None and tur:
            with self._kilit:
                atolye = sid in self._atolye
            if atolye:
                self._atolye_guncelle(sid, tur, u)
                return
        if no is None or not tur:
            return
        if tur == "agent_message_chunk":
            metin = (u.get("content") or {}).get("text") or ""
            if metin:
                with self._kilit:
                    self._mesaj.setdefault(no, []).append(metin)
                self._yayinla({"type": "ajan_mesaj", "no": no, "metin": metin})
        elif tur == "tool_call":
            tid = u.get("toolCallId")
            baslik = u.get("title") or ""
            meta = _arac_adi_meta(u)
            arac = meta or _ilk_kelime(baslik)
            girdi = u.get("rawInput")
            with self._kilit:
                self._araclar[(no, tid)] = {"arac": arac, "meta": meta, "girdi": girdi,
                                            "baslik": baslik, "cikti": ""}
            self._olay({"type": "ajan_arac", "no": no, "id": tid, "baslik": baslik, "arac": arac,
                        "girdi": girdi, "durum": "pending"})
        elif tur == "tool_call_update":
            tid = u.get("toolCallId")
            with self._kilit:
                bilgi = self._araclar.setdefault((no, tid), {"arac": "", "meta": "", "girdi": None, "baslik": "", "cikti": ""})
                cikti = self._cikti_biriktir(bilgi, u)
            durum = u.get("status") or "in_progress"
            self._olay({"type": "ajan_arac", "no": no, "id": tid, "durum": durum, "cikti": cikti},
                       kaydet=durum in ("completed", "failed"))
        elif tur == "usage_update":
            with self._kilit:
                self._kullanim = {"used": u.get("used", 0), "size": u.get("size", 0)}
            self._olay({"type": "ajan_kullanim", "no": no, "used": u.get("used", 0), "size": u.get("size", 0)},
                       kaydet=False)
        elif tur == "session_info_update":
            baslik = u.get("title")
            s = self._sohbet(no)
            if baslik and s is not None and not s.get("elle_ad"):
                with self._kilit:
                    s["baslik"] = baslik
                try:
                    self._sohbetler_kaydet()
                except OSError:
                    pass

    @staticmethod
    def _cikti_biriktir(bilgi: dict, u: dict) -> str:
        """tool_call_update'teki akış parçalarını / son metni bilgi["cikti"]ye işler (kilit altında)."""
        chunks = ((((u.get("_meta") or {}).get("toolNotification") or {}).get("params") or {})
                  .get("chunks") or [])
        for c in chunks:
            if isinstance(c, dict):
                bilgi["cikti"] += str(c.get("output") or "")
        metinler = []
        for c in u.get("content") or []:
            ic = c.get("content") if isinstance(c, dict) else None
            if isinstance(ic, dict) and ic.get("type") == "text":
                metinler.append(str(ic.get("text") or ""))
        if metinler:
            bilgi["cikti"] = "".join(metinler)
        return bilgi["cikti"]

    # ---- Atölye oturumları ----
    # Atölye, planlayıcı/kodlayıcı/düzeltici için ayrı ACP oturumları açar. Bunlar sohbet listesine
    # girmez, kayıt/klasör almaz; cwd proje klasörüdür. Bir anda tek tur (sohbet ya da Atölye).
    ATOLYE_IPTAL_TOLERANSI = 10.0   # session/cancel sonrası ajanın turu kapatması için beklenen süre (sn)
    ATOLYE_SHELL_NEDENI = "Atölye'de komut çalıştırılmaz; derlemeyi Atölye yapar"
    ATOLYE_KORUNAN_NEDENI = "Atölye'nin korunan dosyalarına yazma (.atolye, gradle/wrapper, gradlew)"
    ATOLYE_BETIK_NEDENI = ("Atölye'de derleme betiğine komut eklenemez (Exec, commandLine, ProcessBuilder…); "
                           "derlemeyi Atölye çalıştırır")
    ATOLYE_BETIK_UYARISI = "Gradle derleme betiği değişikliği: Atölye derlerken bu betiği çalıştırır, inceleyin"
    ATOLYE_DIS_OKUMA_NEDENI = "Atölye'de proje dışı dosya okunmaz"
    ATOLYE_KART_ZAMAN_ASIMI = 600   # sn; yanıtlanmayan Atölye izin kartı bundan sonra reddedilir
    ATOLYE_KART_NEDENI = "İzin kartı {dk} dakika yanıtlanmadı; otomatik reddedildi"

    def atolye_dinleyici(self, cb) -> None:
        """Atölye olaylarının ({"tip": "mesaj"|"arac"|"karar", "sid", ...}) gideceği callback'i ayarlar."""
        with self._kilit:
            self._atolye_cb = cb

    def atolye_oturumu(self, cwd: Path, onay_modu: bool = False) -> str:
        ist = self._istemci_al()
        cwd = Path(cwd).resolve()
        sonuc = ist.istek_gonder("session/new", {"cwd": str(cwd), "mcpServers": []}, 60)
        sid = sonuc["sessionId"]
        with self._kilit:
            self._atolye[sid] = {"cwd": cwd, "onay": bool(onay_modu), "metin": [], "araclar": {},
                                 "bilgi": {}, "iptal": False, "politika": "atolye"}
        return sid

    def atolye_kapat(self, sid: str) -> None:
        with self._kilit:
            a = self._atolye.pop(sid, None)
            calisiyor = self._atolye_tur == sid
            ist = self._istemci
            artik = self._atolye_bekleyen_al(sid)
        if a is None:
            return
        if calisiyor and ist is not None:
            ist.bildir("session/cancel", {"sessionId": sid})
        self._atolye_bekleyen_iptal(ist, sid, artik)

    def atolye_istem(self, sid: str, metin: str, zaman_asimi: float = 1800,
                     durdur: "threading.Event | None" = None) -> dict:
        ist = self._istemci_al()
        with self._kilit:
            a = self._atolye.get(sid)
            if a is None:
                raise KeyError(sid)
            if self._tur is not None or self._atolye_tur is not None:
                raise RuntimeError("tur sürüyor")
            self._atolye_tur = sid
            a.update(metin=[], araclar={}, bilgi={}, iptal=False)
            nesil = self._nesil
        sonuc, bitti = {}, threading.Event()

        def calis():
            try:
                sonuc["r"] = ist.istek_gonder("session/prompt", {
                    "sessionId": sid, "prompt": [{"type": "text", "text": metin}]}, None)
            except Exception as e:
                sonuc["hata"] = str(e) or "beklenmeyen hata"
            finally:
                bitti.set()
        iptal_neden, tolerans = None, None
        try:
            threading.Thread(target=calis, daemon=True).start()
            son = time.monotonic() + max(0.0, float(zaman_asimi))
            while not bitti.wait(0.05):
                if iptal_neden is None:
                    if durdur is not None and durdur.is_set():
                        iptal_neden = "durduruldu"
                    elif time.monotonic() >= son:
                        iptal_neden = "zaman aşımı"
                    if iptal_neden:
                        self._atolye_iptal(ist, sid)
                        tolerans = time.monotonic() + self.ATOLYE_IPTAL_TOLERANSI
                    else:
                        self._atolye_kart_zaman_asimi(ist, sid)
                elif time.monotonic() >= tolerans:
                    break   # ajan iptali kapatmadı: yine de dön (geç gelen yanıt yok sayılır)
        finally:
            gec = not bitti.is_set()   # tolerans doldu, eski prompt hâlâ sürüyor
            with self._kilit:
                if nesil == self._nesil and self._atolye_tur == sid and not gec:
                    self._atolye_tur = None
                a = self._atolye.get(sid)
                toplam = "".join(a["metin"]) if a else ""
                araclar = [dict(v) for v in a["araclar"].values()] if a else []
                artik = self._atolye_bekleyen_al(sid)
                if sonuc.get("r") is not None and nesil == self._nesil:
                    self.son_tur_sonucu = sonuc["r"]
            self._atolye_bekleyen_iptal(ist, sid, artik)
            if gec:
                # tur, prompt yanıtı gelene dek meşgul kalır: yeni tur geç olayları yutmasın
                threading.Thread(target=self._atolye_gec_bitis, args=(sid, nesil, bitti, sonuc),
                                 daemon=True).start()
        out = {"metin": toplam, "stopReason": "", "araclar": araclar}
        if iptal_neden:
            out["stopReason"] = "cancelled"
            if iptal_neden == "zaman aşımı":
                out["hata"] = "zaman aşımı"
        elif "hata" in sonuc:
            out["stopReason"], out["hata"] = "hata", sonuc["hata"]
        else:
            out["stopReason"] = (sonuc.get("r") or {}).get("stopReason") or "end_turn"
        return out

    def atolye_turu_takili(self) -> bool:
        """Meşguliyetin sebebi iptal edilmiş/kapatılmış ama ajanın henüz bitirmediği bir Atölye turu mu?
        (Ajan yanıt vermezse yalnız ajanı yeniden başlatmak turu serbest bırakır.)"""
        with self._kilit:
            sid = self._atolye_tur
            if sid is None:
                return False
            a = self._atolye.get(sid)
            return a is None or bool(a["iptal"])

    def _atolye_gec_bitis(self, sid: str, nesil: int, bitti: threading.Event, sonuc: dict) -> None:
        while not bitti.wait(0.5):
            with self._kilit:
                if nesil != self._nesil or self._atolye_tur != sid:
                    return   # baslat/kapat ya da atolye_kapat turu zaten sıfırladı
        with self._kilit:
            if nesil == self._nesil and self._atolye_tur == sid:
                self._atolye_tur = None
                if sonuc.get("r") is not None:
                    self.son_tur_sonucu = sonuc["r"]

    def _atolye_iptal(self, ist, sid: str) -> None:
        with self._kilit:
            a = self._atolye.get(sid)
            if a is not None:
                a["iptal"] = True
            artik = self._atolye_bekleyen_al(sid)
        ist.bildir("session/cancel", {"sessionId": sid})
        self._atolye_bekleyen_iptal(ist, sid, artik)

    def _atolye_bekleyen_al(self, sid: str) -> list:
        """Bu Atölye oturumunun açık izin kartlarını sözlükten çıkarır (kilit altında çağrılır)."""
        with self._kilit:
            return [self._bekleyen.pop(i) for i in [i for i, b in self._bekleyen.items() if b.get("sid") == sid]]

    def _atolye_bekleyen_iptal(self, ist, sid: str, bekleyenler: list) -> None:
        for b in bekleyenler:
            self._atolye_karar_yaz(sid, b["tid"], "iptal")
            if ist is not None:
                ist.yanitla(b["acp_id"], {"outcome": {"outcome": "cancelled"}})
            self._olay({"type": "ajan_karar", "no": "atolye", "id": b["tid"], "karar": "iptal"}, kaydet=False)
            self._atolye_yayinla({"tip": "karar", "sid": sid, "id": b["tid"], "karar": "iptal"})

    def _atolye_iptal_mi(self, sid: str) -> bool:
        with self._kilit:
            a = self._atolye.get(sid)
            return a is None or a["iptal"] or self._atolye_tur != sid

    def _atolye_arac(self, sid: str, tid, arac: str = "", baslik: str = "") -> None:
        """Turun araç listesine kayıt (yoksa açar; bilinen ad/başlık boşsa doldurur)."""
        with self._kilit:
            a = self._atolye.get(sid)
            if a is None or self._atolye_tur != sid:
                return
            k = a["araclar"].setdefault(tid, {"arac": "", "baslik": "", "karar": ""})
            if arac:
                k["arac"] = arac
            if baslik and not k["baslik"]:
                k["baslik"] = baslik

    def _atolye_karar_yaz(self, sid: str, tid, karar: str) -> None:
        with self._kilit:
            a = self._atolye.get(sid)
            if a is not None and tid in a["araclar"]:
                a["araclar"][tid]["karar"] = karar

    def _atolye_istek(self, ist, acp_id, secenekler, sid: str, tc: dict, nesil: int) -> None:
        """Atölye politikası: Bekçi ret > shell > korunan yol > (uyarısız ve onay kapalı) otomatik kabul >
        kullanıcıya kart. Hiçbir zaman allow_always/reject_always seçilmez."""
        tid = tc.get("toolCallId")
        with self._kilit:
            a = self._atolye.get(sid)
            bilgi = dict(a["bilgi"].get(tid) or {}) if (a is not None and tid) else {}
            cwd, onay = (a["cwd"], a["onay"]) if a is not None else (None, True)
        if a is None:
            self._yanit_sec(ist, acp_id, secenekler, "reject_once")
            return
        baslik, girdi, arac, supheli, adlar = self._arac_cozumle(tc, bilgi)
        self._atolye_arac(sid, tid, arac, baslik)
        if self._atolye_iptal_mi(sid):
            ist.yanitla(acp_id, {"outcome": {"outcome": "cancelled"}})
            self._atolye_karar_yaz(sid, tid, "iptal")
            self._atolye_yayinla({"tip": "karar", "sid": sid, "id": tid, "karar": "iptal"})
            return
        girdi_ = girdi if girdi is not None else {}
        karar = degerlendir(arac, girdi_, cwd, self._kurallar or {}, set())
        adlar_k = [str(x).lower() for x in adlar + [arac]]
        turler = [str(k).lower() for k in (tc.get("kind"), bilgi.get("kind")) if k]
        # korunan yol denetimi geniş (Bekçi'nin alt dize sınıflaması); istisna/kabul yalnız tam adlarla
        yazma = any(_yazma_araci_mi(x) for x in adlar_k)
        bilinen_yazma = bool(adlar) and all(_atolye_yazma_araci_mi(x) for x in adlar)
        shell = (any("shell" in x for x in adlar_k) or any(k == "execute" or "shell" in k for k in turler)
                 or (not bilinen_yazma and _komut_anahtari_var(girdi_)))
        hedefler = _yazma_hedefleri(arac.lower(), girdi_, cwd) if yazma else []
        korunan = yazma and any(atolye_korunan_mu(y, cwd) for y in hedefler)
        # derleme betikleri: Atölye'nin gradlew'u çalıştırır -> komut deseni ret, kalan her yazma karta
        betik = yazma and any(atolye_betik_mi(y, cwd) for y in hedefler)
        betik_komut = betik and _metinde_desen(girdi_, ATOLYE_BETIK_KOMUT_RX)
        # read_image/read_file ile metin dosyası okuma: proje içi okuma sayılır, proje dışı reddedilir
        dosya_okuma = None if (yazma or shell) else _atolye_dosya_okuma(adlar, girdi_, cwd)
        # otomatik kabul yalnız izin listesinde: yazma araçları ve bilinen salt-okuma araçları
        # (gerçek _meta adlarının hepsi listede olmalı); kalan her araç karta düşer
        izinli = (bilinen_yazma or (bool(adlar) and all(_atolye_okuma_araci_mi(x) for x in adlar))
                  or dosya_okuma == "ic")
        uyari = karar.uyari or ("Araç adı doğrulanamadı" if supheli else None) \
            or (self.ATOLYE_BETIK_UYARISI if betik else None)
        sonuc, neden = None, ""
        if karar.tur == "ret":
            sonuc, neden = "otomatik_ret", karar.neden
        elif shell:
            sonuc, neden = "otomatik_ret", self.ATOLYE_SHELL_NEDENI
        elif korunan:
            sonuc, neden = "otomatik_ret", self.ATOLYE_KORUNAN_NEDENI
        elif betik_komut:
            sonuc, neden = "otomatik_ret", self.ATOLYE_BETIK_NEDENI
        elif dosya_okuma == "dis":
            sonuc, neden = "otomatik_ret", self.ATOLYE_DIS_OKUMA_NEDENI
        elif izinli and not uyari and not onay and not betik:
            sonuc = "otomatik_kabul"
        if sonuc:
            with self._kilit:   # iptal ile yarış: karar + yanıt aynı kilit altında
                if nesil != self._nesil or self._kapali:
                    return
                if self._atolye_iptal_mi(sid):
                    ist.yanitla(acp_id, {"outcome": {"outcome": "cancelled"}})
                    sonuc, neden = "iptal", ""
                else:
                    # karar yanıttan önce yazılır: tur sonucu anlık görüntüsü kararı kaçırmasın
                    self._atolye_karar_yaz(sid, tid, sonuc)
                    self._yanit_sec(ist, acp_id, secenekler,
                                    "allow_once" if sonuc == "otomatik_kabul" else "reject_once")
            if sonuc == "iptal":
                self._atolye_karar_yaz(sid, tid, "iptal")
            olay = {"tip": "karar", "sid": sid, "id": tid, "karar": sonuc}
            if neden:
                olay["neden"] = neden
            self._atolye_yayinla(olay)
            return
        istek_id = uuid.uuid4().hex
        b = {"acp_id": acp_id, "secenekler": secenekler, "no": "atolye", "sid": sid, "tid": tid,
             "arac": arac, "baslik": baslik, "girdi": girdi, "uyari": uyari, "hep_gizli": True,
             "zaman": time.monotonic()}   # ATOLYE_KART_ZAMAN_ASIMI için
        iptal = False
        with self._kilit:
            if nesil != self._nesil or self._kapali or self._durum == "hata":
                return
            if self._atolye_iptal_mi(sid):
                iptal = True
            else:
                self._bekleyen[istek_id] = b
                self._olay(self._izin_olayi(istek_id, b), kaydet=False)
        if iptal:
            ist.yanitla(acp_id, {"outcome": {"outcome": "cancelled"}})
            self._atolye_karar_yaz(sid, tid, "iptal")
            self._atolye_yayinla({"tip": "karar", "sid": sid, "id": tid, "karar": "iptal"})
        else:   # Atölye ilerlemesi "Onay bekleniyor" göstersin
            self._atolye_yayinla({"tip": "izin", "sid": sid, "id": tid, "arac": arac, "baslik": baslik})

    def atolye_izin_bekliyor(self, sidler) -> bool:
        """Verilen Atölye oturumlarından birinin yanıt bekleyen izin kartı var mı?"""
        sidler = set(sidler or ())
        with self._kilit:
            return any(b.get("sid") in sidler for b in self._bekleyen.values() if "sid" in b)

    def _atolye_kart_zaman_asimi(self, ist, sid: str) -> None:
        """ATOLYE_KART_ZAMAN_ASIMI boyunca yanıtlanmayan Atölye kartlarını reddeder (reject_once)."""
        simdi = time.monotonic()
        with self._kilit:
            eski = [i for i, b in self._bekleyen.items() if b.get("sid") == sid
                    and simdi - b.get("zaman", simdi) >= self.ATOLYE_KART_ZAMAN_ASIMI]
            bitenler = [self._bekleyen.pop(i) for i in eski]
            for b in bitenler:   # karar yanıttan önce yazılır (izin_cevapla ile aynı sıra)
                self._atolye_karar_yaz(sid, b["tid"], "otomatik_ret")
        neden = self.ATOLYE_KART_NEDENI.format(dk=max(1, round(self.ATOLYE_KART_ZAMAN_ASIMI / 60)))
        for b in bitenler:
            self._yanit_sec(ist, b["acp_id"], b["secenekler"], "reject_once")
            # ana kanalda "ret": arayüz kartı kapatır (otomatik_* kararlar kart kapatmaz)
            self._olay({"type": "ajan_karar", "no": "atolye", "id": b["tid"], "karar": "ret", "neden": neden},
                       kaydet=False)
            self._atolye_yayinla({"tip": "karar", "sid": sid, "id": b["tid"], "karar": "otomatik_ret",
                                  "neden": neden})

    def _atolye_guncelle(self, sid: str, tur: str, u: dict) -> None:
        if tur == "agent_message_chunk":
            metin = (u.get("content") or {}).get("text") or ""
            if metin:
                with self._kilit:
                    a = self._atolye.get(sid)
                    if a is not None and self._atolye_tur == sid:
                        a["metin"].append(metin)
                self._atolye_yayinla({"tip": "mesaj", "sid": sid, "metin": metin})
        elif tur == "tool_call":
            tid = u.get("toolCallId")
            baslik = u.get("title") or ""
            meta = _arac_adi_meta(u)
            arac = meta or _ilk_kelime(baslik)
            girdi = u.get("rawInput")
            with self._kilit:
                a = self._atolye.get(sid)
                if a is not None:
                    a["bilgi"][tid] = {"arac": arac, "meta": meta, "girdi": girdi, "baslik": baslik,
                                       "kind": u.get("kind") or "", "cikti": ""}
            self._atolye_arac(sid, tid, arac, baslik)
            self._atolye_yayinla({"tip": "arac", "sid": sid, "id": tid, "arac": arac, "baslik": baslik,
                                  "girdi": girdi, "durum": "pending"})
        elif tur == "tool_call_update":
            tid = u.get("toolCallId")
            with self._kilit:
                a = self._atolye.get(sid)
                if a is None:
                    return
                bilgi = a["bilgi"].setdefault(tid, {"arac": "", "meta": "", "girdi": None, "baslik": "",
                                                    "kind": "", "cikti": ""})
                cikti = self._cikti_biriktir(bilgi, u)
            self._atolye_yayinla({"tip": "arac", "sid": sid, "id": tid, "durum": u.get("status") or "in_progress",
                                  "cikti": cikti})
