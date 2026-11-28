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


def _indir(asset, hedef, ilerleme):
    ad = asset["name"]
    toplam = int(asset.get("size") or 0)
    h = hashlib.sha256()
    indirilen = 0
    son = 0.0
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
                ilerleme({"asama": "indiriliyor", "dosya": ad, "indirilen": indirilen, "toplam": toplam})
    if toplam and indirilen != toplam:
        raise RuntimeError(f"{ad}: indirme eksik ({indirilen} / {toplam} bayt).")
    ilerleme({"asama": "indiriliyor", "dosya": ad, "indirilen": indirilen, "toplam": toplam or indirilen})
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

    @property
    def url(self):
        return f"http://127.0.0.1:{self._port}" if self._port else ""

    def bilgi(self):
        with self._kilit:
            return {
                "durum": self._durum, "model": self._model, "yol": self._yol,
                "port": self._port, "baglam": self._baglam, "cpu_moe": self._cpu_moe,
                "hiz": self._hiz, "hata": self._hata,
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
        while time.monotonic() < bitis:
            with self._kilit:
                if nesil != self._nesil:
                    return
            kod = proc.poll()
            if kod is not None:
                okuyucu.join(timeout=2)
                self._ayarla(nesil, durum="hata", hata=f"Motor beklenmedik şekilde kapandı (kod {kod}).\n" + "\n".join(son))
                return
            try:
                with acici.open(url, timeout=2) as r:
                    if r.status == 200:
                        self._ayarla(nesil, durum="hazir")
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
