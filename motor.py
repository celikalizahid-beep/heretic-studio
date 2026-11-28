# Heretic Studio - yerel motor (llama.cpp) indirme ve yönetimi.
# Yalnızca Python standart kütüphanesi.

import hashlib
import json
import re
import shutil
import sys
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
