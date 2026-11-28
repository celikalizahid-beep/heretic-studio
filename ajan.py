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
        r"rimraf", r"git\s+(-\w\s+\S+\s+)*clean", r"git\s+(?:-\w\s+\S+\s+)*reset\b[^;&|]*--hard",
        r"git\s+(?:-\w\s+\S+\s+)*push\b[^;&|]*(\s-f\b|--force|--mirror|--prune|\s\+|--delete|\s-d\b|\s:\S)[^;&|]*",
        r"git\s+(?:-\w\s+\S+\s+)*branch\b[^;&|\n]*\s(?-i:-[a-zA-Z]*D[a-zA-Z]*)",
        r"git\s+(?:-\w\s+\S+\s+)*branch\b(?=[^;&|\n]*\s(?-i:-[a-zA-Z]*d[a-zA-Z]*|--delete)(?![\w-]))"
        r"(?=[^;&|\n]*\s(?-i:-[a-zA-Z]*f[a-zA-Z]*|--force)(?![\w-]))",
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

from motor import NO_WINDOW, surec_agacini_kapat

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
        self._okuyucu = threading.Thread(target=self._oku, daemon=True)
        self._err_okuyucu = threading.Thread(target=self._stderr_oku, daemon=True)
        self._izleyici = threading.Thread(target=self._izle, daemon=True)
        for t in (self._okuyucu, self._err_okuyucu, self._izleyici):
            t.start()

    def canli(self) -> bool:
        return self._proc.poll() is None and not self._kapandi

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
