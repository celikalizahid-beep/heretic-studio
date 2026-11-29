# Heretic Studio - yerel motor (llama.cpp) indirme ve yönetimi.
# Yalnızca Python standart kütüphanesi.

import collections
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path

DONMUS = getattr(sys, "frozen", False)
APP_DIR = Path(sys.executable).resolve().parent if DONMUS else Path(__file__).resolve().parent
MOTOR_DIR = APP_DIR / "motor" / "llama"
MOTOR_VARSAYILAN_TUR = "cuda12"

RELEASES_URL = "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=10"
USER_AGENT = "HereticStudio-motor/1.0"

_ANA = {
    "cuda12": r"llama-b\d+-bin-win-cuda-12\.4-x64\.zip",
    "cuda13": r"llama-b\d+-bin-win-cuda-13\.5-x64\.zip",
    "vulkan": r"llama-b\d+-bin-win-vulkan-x64\.zip",
}
_CUDART = {
    "cuda12": r"cudart-llama-bin-win-cuda-12\.4-x64\.zip",
    "cuda13": r"cudart-llama-bin-win-cuda-13\.5-x64\.zip",
}


def paket_sec(assets, tur):
    """Release varlıklarından `tur` için indirilecek zip'leri döndürür."""
    if tur not in _ANA:
        raise ValueError(f"Bilinmeyen motor türü: {tur}")
    ana = [a for a in assets if re.fullmatch(_ANA[tur], a.get("name", ""))]
    if not ana:
        return []
    sonuc = ana[:1]
    if tur in _CUDART:
        cudart = [a for a in assets if re.fullmatch(_CUDART[tur], a.get("name", ""))][:1]
        if not cudart:
            return []
        sonuc += cudart
    return sonuc


def _istek(url):
    return urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})


def _surum_bul(tur):
    with urllib.request.urlopen(_istek(RELEASES_URL), timeout=30) as r:
        surumler = json.load(r)
    for s in surumler:
        if s.get("draft"):
            continue
        paket = paket_sec(s.get("assets", []), tur)
        if paket:
            return s.get("tag_name", ""), paket
    raise RuntimeError("Windows varlığı olan llama.cpp sürümü bulunamadı.")


INDIRME_PENCERE_SN = 10.0


def indirme_tahmini(ornekler, toplam):
    """ornekler: [(monotonic_sn, indirilen_bayt), ...] (eskiden yeniye). Son ~10 sn'lik ortalama hızla
    {"yuzde", "hiz" (bayt/sn), "kalan_sn"} döner; hesaplanamayan alan None olur."""
    son_t, son_b = ornekler[-1] if ornekler else (0.0, 0)
    yuzde = min(100.0, son_b * 100.0 / toplam) if toplam else None
    pencere = [o for o in ornekler if son_t - o[0] <= INDIRME_PENCERE_SN]
    hiz = kalan = None
    if len(pencere) >= 2 and pencere[-1][0] > pencere[0][0]:
        hiz = (pencere[-1][1] - pencere[0][1]) / (pencere[-1][0] - pencere[0][0])
        if hiz > 0 and toplam:
            kalan = max(0.0, (toplam - son_b) / hiz)
    return {"yuzde": None if yuzde is None else round(yuzde, 1),
            "hiz": None if hiz is None else round(hiz),
            "kalan_sn": None if kalan is None else round(kalan)}


def _indir(asset, hedef, ilerleme):
    ad = asset["name"]
    toplam = int(asset.get("size") or 0)
    h = hashlib.sha256()
    indirilen = 0
    son = 0.0
    ornekler = collections.deque([(time.monotonic(), 0)], maxlen=64)
    with urllib.request.urlopen(_istek(asset["browser_download_url"]), timeout=60) as r, open(hedef, "wb") as f:
        toplam = toplam or int(r.headers.get("Content-Length") or 0)
        while True:
            parca = r.read(1024 * 1024)
            if not parca:
                break
            f.write(parca)
            h.update(parca)
            indirilen += len(parca)
            simdi = time.monotonic()
            if simdi - son >= 1.0:
                son = simdi
                ornekler.append((simdi, indirilen))
                ilerleme(dict({"asama": "indiriliyor", "dosya": ad, "indirilen": indirilen, "toplam": toplam},
                              **indirme_tahmini(list(ornekler), toplam)))
    if toplam and indirilen != toplam:
        raise RuntimeError(f"{ad}: indirme eksik ({indirilen} / {toplam} bayt).")
    ilerleme({"asama": "indiriliyor", "dosya": ad, "indirilen": indirilen, "toplam": toplam or indirilen,
              "yuzde": 100.0, "hiz": None, "kalan_sn": 0})
    digest = asset.get("digest") or ""
    if not digest.startswith("sha256:") or len(digest) <= 7:
        raise RuntimeError(f"{ad}: sha256 özeti eksik veya tanınmayan biçimde, doğrulanamadı.")
    ilerleme({"asama": "dogrulaniyor", "dosya": ad, "indirilen": indirilen, "toplam": toplam or indirilen})
    if h.hexdigest().lower() != digest[7:].lower():
        raise RuntimeError(f"{ad}: sha256 doğrulaması başarısız.")


def motor_kur(tur, ilerleme):
    """Son llama.cpp sürümünü indirip MOTOR_DIR altına kurar."""
    surum, paket = _surum_bul(tur)
    kok = MOTOR_DIR.parent
    kok.mkdir(parents=True, exist_ok=True)
    gecici = kok / "_kurulum"
    if gecici.exists():
        shutil.rmtree(gecici)
    acilan = gecici / "acilan"
    acilan.mkdir(parents=True)
    try:
        zipler = []
        for a in paket:
            z = gecici / a["name"]
            _indir(a, z, ilerleme)
            zipler.append(z)
        for z in zipler:
            ilerleme({"asama": "aciliyor", "dosya": z.name, "indirilen": 0, "toplam": 0})
            with zipfile.ZipFile(z) as zf:
                zf.extractall(acilan)
        if not list(acilan.rglob("llama-server.exe")):
            raise RuntimeError("Arşivde llama-server.exe bulunamadı.")
        (acilan / "surum.json").write_text(json.dumps({
            "surum": surum, "tur": tur,
            "tarih": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        }, ensure_ascii=False), encoding="utf-8")
        eski = kok / "_eski"
        if eski.exists():
            shutil.rmtree(eski)
        if MOTOR_DIR.exists():
            MOTOR_DIR.rename(eski)
        try:
            acilan.rename(MOTOR_DIR)
        except OSError:
            if eski.exists():
                eski.rename(MOTOR_DIR)
            raise
        if eski.exists():
            shutil.rmtree(eski, ignore_errors=True)
    finally:
        shutil.rmtree(gecici, ignore_errors=True)
    ilerleme({"asama": "bitti", "dosya": "", "indirilen": 0, "toplam": 0})
    return {"ok": True, "surum": surum}


def motor_surumu():
    try:
        return json.loads((MOTOR_DIR / "surum.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def llama_server_yolu():
    if not MOTOR_DIR.is_dir():
        return None
    for p in MOTOR_DIR.rglob("llama-server.exe"):
        return p
    return None


NO_WINDOW = 0x08000000 if os.name == "nt" else 0
MOTOR_PORT = 8766
VARSAYILAN_BAGLAM = 32768
VARSAYILAN_CPU_MOE = 31
HAZIR_ZAMAN_ASIMI = 300
HAZIR_ARALIK = 0.5


# ------------------------------------------------ Win32 iş nesnesi (Job Object)
# Uygulama temiz kapanmasa bile (çökme, Görev Yöneticisi) llama-server ve goose ölsün diye
# her biri KILL_ON_JOB_CLOSE bayraklı tek bir iş nesnesine bağlanır. Uygulamanın kendisi bağlanmaz:
# tutamaç süreç ölünce kapanır, Windows da işteki her süreci öldürür.
_IS = None
_IS_KILIDI = threading.Lock()


def is_nesnesi_olustur():
    """KILL_ON_JOB_CLOSE bayraklı yeni bir iş nesnesi tutamacı; olmazsa None."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class _Temel(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class _Gc(ctypes.Structure):
            _fields_ = [(ad, ctypes.c_uint64) for ad in ("ReadOperationCount", "WriteOperationCount",
                        "OtherOperationCount", "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

        class _Genis(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", _Temel), ("IoInfo", _Gc),
                        ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        h = k32.CreateJobObjectW(None, None)
        if not h:
            raise OSError(ctypes.get_last_error(), "CreateJobObjectW")
        bilgi = _Genis()
        bilgi.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k32.SetInformationJobObject(h, 9, ctypes.byref(bilgi), ctypes.sizeof(bilgi)):  # Extended
            hata = ctypes.get_last_error()
            k32.CloseHandle(h)
            raise OSError(hata, "SetInformationJobObject")
        return h
    except Exception as e:  # noqa: BLE001
        print(f"İş nesnesi oluşturulamadı (alt süreçler kapanışta kendiliğinden ölmeyebilir): {e}")
        return None


def is_kapat(h):
    if h and os.name == "nt":
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle(h)


def isi_baglat(proc, is_=None):
    """Popen sürecini iş nesnesine bağlar (varsayılan: uygulama genelindeki tek iş). Hata olursa
    yalnızca kaydeder ve False döner; süreç çalışmaya devam eder."""
    global _IS
    if os.name != "nt" or proc is None:
        return False
    if is_ is None:
        with _IS_KILIDI:
            if _IS is None:
                _IS = is_nesnesi_olustur() or 0
            is_ = _IS
    if not is_:
        return False
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        if not k32.AssignProcessToJobObject(is_, int(proc._handle)):
            raise OSError(ctypes.get_last_error(), "AssignProcessToJobObject")
        return True
    except Exception as e:  # noqa: BLE001
        print(f"Süreç iş nesnesine bağlanamadı (pid {getattr(proc, 'pid', '?')}): {e}")
        return False


# ------------------------------------------------ yükleme süresi tahmini
YUKLEME_KAYIT = APP_DIR / "motor" / "yukleme-sureleri.json"
YUKLEME_YAYIN_ARALIK = 1.0


def _yukleme_kayitlari():
    try:
        v = json.loads(Path(YUKLEME_KAYIT).read_text(encoding="utf-8"))
        return v if isinstance(v, dict) else {}
    except (OSError, ValueError):
        return {}


def yukleme_tahmini_sn(gguf):
    """(tahmini_sn, tahmin_mi). Önceki başarılı yükleme süresi yoksa dosya boyutundan (~1 sn / GB)."""
    kayit = _yukleme_kayitlari().get(str(gguf))
    if isinstance(kayit, (int, float)) and kayit > 0:
        return float(kayit), False
    try:
        gb = Path(gguf).stat().st_size / 1e9
    except OSError:
        return 30.0, True
    return max(5.0, gb * 1.0), True


def yukleme_suresi_kaydet(gguf, sn):
    try:
        kayitlar = _yukleme_kayitlari()
        kayitlar[str(gguf)] = round(float(sn), 1)
        Path(YUKLEME_KAYIT).parent.mkdir(parents=True, exist_ok=True)
        gecici = Path(str(YUKLEME_KAYIT) + ".tmp")
        gecici.write_text(json.dumps(kayitlar, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(gecici, YUKLEME_KAYIT)
    except Exception as e:  # noqa: BLE001
        print(f"Yükleme süresi kaydedilemedi: {e}")


def surec_agacini_kapat(proc):
    if proc is None or proc.poll() is not None:
        return
    try:
        subprocess.run(
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
            capture_output=True,
            creationflags=NO_WINDOW,
            timeout=15,
        )
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    try:
        proc.wait(timeout=5)
    except Exception:
        pass
    try:
        if proc.stderr:
            proc.stderr.close()
    except Exception:
        pass


def komut_olustur(server, gguf, port, baglam, cpu_moe):
    return [
        str(server), "-m", str(gguf), "--host", "127.0.0.1", "--port", str(port),
        "-ngl", "999", "--n-cpu-moe", str(cpu_moe), "-c", str(baglam),
        "-fa", "on", "--jinja", "--parallel", "1", "--no-webui",
    ]


def bos_port(baslangic=MOTOR_PORT):
    for port in range(baslangic, baslangic + 200):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise RuntimeError("Boş port bulunamadı.")


def gguf_ayar(proje, yol):
    sonuc = {"baglam": VARSAYILAN_BAGLAM, "cpu_moe": VARSAYILAN_CPU_MOE}
    kayitli = ((proje or {}).get("gguf_ayar") or {}).get(yol)
    if isinstance(kayitli, dict):
        for k in sonuc:
            if k in kayitli:
                sonuc[k] = kayitli[k]
    return sonuc


class YerelMotor:
    """llama-server sürecini başlatır, hazır olmasını bekler ve kapatır."""

    def __init__(self, yayinla):
        self._yayinla = yayinla
        self._kilit = threading.RLock()
        self._proc = None
        self._nesil = 0
        self._durum = "kapali"
        self._model = ""
        self._yol = ""
        self._port = None
        self._baglam = 0
        self._cpu_moe = 0
        self._hiz = None
        self._hata = ""
        self._yukleme_bas = None   # monotonic
        self._yukleme_tahmin = None  # (tahmini_sn, tahmin_mi)
        self._yukleme_sure = None  # hazır olunca gerçek süre

    @property
    def url(self):
        return f"http://127.0.0.1:{self._port}" if self._port else ""

    def _yukleme(self):
        if self._durum == "hazir" and self._yukleme_sure is not None:
            sn = round(self._yukleme_sure, 1)
            return {"gecen_sn": sn, "tahmini_sn": sn, "yuzde": 100, "tahmin": False}
        if self._durum != "yukleniyor" or self._yukleme_bas is None or not self._yukleme_tahmin:
            return None
        tahmini, tahmin_mi = self._yukleme_tahmin
        gecen = max(0.0, time.monotonic() - self._yukleme_bas)
        if gecen > tahmini:  # tahmin aşıldı: kalan süreyi sıfıra değil, biraz ileriye kaydır
            tahmini = gecen + 5.0
        return {"gecen_sn": round(gecen, 1), "tahmini_sn": round(tahmini, 1),
                "yuzde": min(99, int(gecen / tahmini * 100)) if tahmini > 0 else 0, "tahmin": tahmin_mi}

    def bilgi(self):
        with self._kilit:
            return {
                "durum": self._durum, "model": self._model, "yol": self._yol,
                "port": self._port, "baglam": self._baglam, "cpu_moe": self._cpu_moe,
                "hiz": self._hiz, "hata": self._hata, "yukleme": self._yukleme(),
            }

    def aktif(self):
        with self._kilit:
            return self._durum in ("yukleniyor", "hazir")

    def _komut(self, gguf, port, baglam, cpu_moe):
        server = llama_server_yolu()
        if server is None:
            raise RuntimeError("Motor kurulu değil (llama-server.exe bulunamadı).")
        return komut_olustur(server, gguf, port, baglam, cpu_moe)

    def _yay(self):
        try:
            self._yayinla({"type": "motor_durum", "motor": self.bilgi()})
        except Exception:
            pass

    def _ayarla(self, nesil, **alanlar):
        with self._kilit:
            if nesil != self._nesil:
                return False
            for k, v in alanlar.items():
                setattr(self, "_" + k, v)
        self._yay()
        return True

    def baslat(self, gguf, baglam, cpu_moe):
        self.kapat()
        try:
            port = bos_port()
            hata = ""
        except Exception as e:
            port = None
            hata = f"Motor başlatılamadı: {e}"
        tahmin = yukleme_tahmini_sn(gguf)
        with self._kilit:
            self._nesil += 1
            nesil = self._nesil
            self._durum = "yukleniyor" if port else "hata"
            self._model = Path(gguf).stem
            self._yol = str(gguf)
            self._port = port
            self._baglam = baglam
            self._cpu_moe = cpu_moe
            self._hiz = None
            self._hata = hata
            self._yukleme_bas = time.monotonic()
            self._yukleme_tahmin = tahmin
            self._yukleme_sure = None
        self._yay()
        if port:
            threading.Thread(target=self._calistir, args=(nesil, port, gguf, baglam, cpu_moe), daemon=True).start()

    def _calistir(self, nesil, port, gguf, baglam, cpu_moe):
        proc = None
        try:
            komut = self._komut(gguf, port, baglam, cpu_moe)
            proc = subprocess.Popen(
                komut, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE, creationflags=NO_WINDOW,
            )
            isi_baglat(proc)
        except Exception as e:
            self._ayarla(nesil, durum="hata", hata=f"Motor başlatılamadı: {e}")
            return
        with self._kilit:
            if nesil != self._nesil:
                surec_agacini_kapat(proc)
                return
            self._proc = proc
        son = collections.deque(maxlen=8)

        def oku():
            try:
                for satir in iter(proc.stderr.readline, b""):
                    son.append(satir.decode("utf-8", "replace").rstrip())
            except (ValueError, OSError):
                pass
            finally:
                try:
                    proc.stderr.close()
                except Exception:
                    pass

        okuyucu = threading.Thread(target=oku, daemon=True)
        okuyucu.start()
        url = f"http://127.0.0.1:{port}/health"
        acici = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        bitis = time.monotonic() + HAZIR_ZAMAN_ASIMI
        son_yayin = time.monotonic()
        while time.monotonic() < bitis:
            with self._kilit:
                if nesil != self._nesil:
                    return
            if time.monotonic() - son_yayin >= YUKLEME_YAYIN_ARALIK:  # arayüz yüzdeyi güncellesin
                son_yayin = time.monotonic()
                self._yay()
            kod = proc.poll()
            if kod is not None:
                okuyucu.join(timeout=2)
                self._ayarla(nesil, durum="hata", hata=f"Motor beklenmedik şekilde kapandı (kod {kod}).\n" + "\n".join(son))
                return
            try:
                with acici.open(url, timeout=2) as r:
                    if r.status == 200:
                        with self._kilit:
                            sure = time.monotonic() - (self._yukleme_bas or time.monotonic())
                        if self._ayarla(nesil, durum="hazir", yukleme_sure=sure):
                            yukleme_suresi_kaydet(gguf, sure)
                        break
            except Exception:
                pass
            time.sleep(HAZIR_ARALIK)
        else:
            surec_agacini_kapat(proc)
            self._ayarla(nesil, durum="hata", hata="Motor zaman aşımına uğradı (300 sn).\n" + "\n".join(son))
            return
        # hazır: süreç sonradan ölürse bildir
        while True:
            with self._kilit:
                if nesil != self._nesil:
                    return
            kod = proc.poll()
            if kod is not None:
                okuyucu.join(timeout=2)
                self._ayarla(nesil, durum="hata", hata=f"Motor beklenmedik şekilde kapandı (kod {kod}).\n" + "\n".join(son))
                return
            time.sleep(1)

    def kapat(self):
        with self._kilit:
            self._nesil += 1
            proc, self._proc = self._proc, None
            degisti = self._durum != "kapali"
            self._durum = "kapali"
            self._hiz = None
            self._hata = ""
        surec_agacini_kapat(proc)
        if degisti:
            self._yay()

    def hiz_guncelle(self, tps):
        with self._kilit:
            if self._durum != "hazir":
                return
            self._hiz = tps
        self._yay()
