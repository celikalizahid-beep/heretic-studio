import hashlib
import io
import json
import sys
import time
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import motor


def _a(ad):
    return {"name": ad, "browser_download_url": "https://x/" + ad, "size": 1, "digest": "sha256:ab"}


ORNEK = [_a(n) for n in [
    "llama-b12833-bin-win-cuda-12.4-x64.zip",
    "cudart-llama-bin-win-cuda-12.4-x64.zip",
    "llama-b12833-bin-win-cuda-13.5-x64.zip",
    "cudart-llama-bin-win-cuda-13.5-x64.zip",
    "llama-b12833-bin-win-vulkan-x64.zip",
    "llama-b12833-bin-ubuntu-x64.tar.gz",
    "llama-b12833-bin-ubuntu-vulkan-x64.tar.gz",
]]


class PaketSecTest(unittest.TestCase):
    def test_paket_sec_cuda12(self):
        ad = sorted(x["name"] for x in motor.paket_sec(ORNEK, "cuda12"))
        self.assertEqual(ad, ["cudart-llama-bin-win-cuda-12.4-x64.zip",
                              "llama-b12833-bin-win-cuda-12.4-x64.zip"])

    def test_paket_sec_cuda13(self):
        ad = sorted(x["name"] for x in motor.paket_sec(ORNEK, "cuda13"))
        self.assertEqual(ad, ["cudart-llama-bin-win-cuda-13.5-x64.zip",
                              "llama-b12833-bin-win-cuda-13.5-x64.zip"])

    def test_paket_sec_vulkan(self):
        ad = [x["name"] for x in motor.paket_sec(ORNEK, "vulkan")]
        self.assertEqual(ad, ["llama-b12833-bin-win-vulkan-x64.zip"])

    def test_paket_sec_yok(self):
        linux = [x for x in ORNEK if "win" not in x["name"]]
        self.assertEqual(motor.paket_sec(linux, "cuda12"), [])
        self.assertEqual(motor.paket_sec(linux, "vulkan"), [])

    def test_paket_sec_cudart_eksik(self):
        eksik = [x for x in ORNEK if not x["name"].startswith("cudart")]
        self.assertEqual(motor.paket_sec(eksik, "cuda12"), [])
        self.assertEqual(len(motor.paket_sec(eksik, "vulkan")), 1)


def _zip(dosyalar):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for ad, v in dosyalar.items():
            z.writestr(ad, v)
    return b.getvalue()


class _Yanit(io.BytesIO):
    def __init__(self, veri):
        super().__init__(veri)
        self.headers = {"Content-Length": str(len(veri))}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class MotorKurTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name) / "motor" / "llama"
        p = mock.patch.object(motor, "MOTOR_DIR", self.dir)
        p.start()
        self.addCleanup(p.stop)
        self.ana = _zip({"llama-server.exe": b"exe"})
        self.cud = _zip({"cudart64_12.dll": b"dll"})

    def _kur(self, digest_ana=None, size_ana=None, digest_cud=None, tur="cuda12"):
        veri = {"https://x/ana.zip": self.ana, "https://x/cud.zip": self.cud}
        h = lambda b: "sha256:" + hashlib.sha256(b).hexdigest()
        ana = {"name": "llama-b1-bin-win-cuda-12.4-x64.zip", "browser_download_url": "https://x/ana.zip",
               "size": len(self.ana) if size_ana is None else size_ana,
               "digest": h(self.ana) if digest_ana is None else digest_ana}
        cud = {"name": "cudart-llama-bin-win-cuda-12.4-x64.zip", "browser_download_url": "https://x/cud.zip",
               "size": len(self.cud), "digest": h(self.cud) if digest_cud is None else digest_cud}
        if digest_ana == "":
            del ana["digest"]
        surumler = [{"tag_name": "b1", "assets": [ana, cud]}]

        def urlopen(istek, timeout=None):
            url = istek.full_url
            if "releases" in url:
                return _Yanit(json.dumps(surumler).encode())
            return _Yanit(veri[url])

        with mock.patch.object(motor.urllib.request, "urlopen", urlopen):
            return motor.motor_kur(tur, lambda e: None)

    def _eski_motor(self):
        self.dir.mkdir(parents=True)
        (self.dir / "eski.txt").write_text("eski")

    def _hata(self, **kw):
        self._eski_motor()
        with self.assertRaises(RuntimeError) as c:
            self._kur(**kw)
        self.assertTrue((self.dir / "eski.txt").exists())
        self.assertIsNone(motor.llama_server_yolu())
        return str(c.exception)

    def test_mutlu_yol(self):
        self.assertEqual(self._kur(), {"ok": True, "surum": "b1"})
        self.assertTrue(motor.llama_server_yolu().is_file())
        self.assertTrue((self.dir / "cudart64_12.dll").is_file())
        self.assertEqual(motor.motor_surumu()["surum"], "b1")
        self.assertEqual(motor.motor_surumu()["tur"], "cuda12")

    def test_digest_uyusmuyor(self):
        self.assertIn("doğrulaması başarısız", self._hata(digest_ana="sha256:" + "0" * 64))

    def test_digest_yok(self):
        self.assertIn("özeti eksik", self._hata(digest_ana=""))

    def test_digest_taninmayan(self):
        self.assertIn("özeti eksik", self._hata(digest_ana="md5:abc"))

    def test_boyut_uyusmuyor(self):
        self.assertIn("indirme eksik", self._hata(size_ana=len(self.ana) + 5))




class YerelMotorTest(unittest.TestCase):
    def test_komut_olustur(self):
        sunucu = Path("C:/m/llama-server.exe")
        self.assertEqual(
            motor.komut_olustur(sunucu, "C:/m/model.gguf", 8766, 32768, 31),
            [str(sunucu), "-m", "C:/m/model.gguf", "--host", "127.0.0.1", "--port", "8766",
             "-ngl", "999", "--n-cpu-moe", "31", "-c", "32768", "-fa", "on",
             "--jinja", "--parallel", "1", "--no-webui"])

    def test_bos_port(self):
        import socket
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        try:
            dolu = s.getsockname()[1]
            self.assertNotEqual(motor.bos_port(dolu), dolu)
        finally:
            s.close()

    def test_gguf_ayar_varsayilan(self):
        self.assertEqual(motor.gguf_ayar({}, "a.gguf"), {"baglam": 32768, "cpu_moe": 31})

    def test_gguf_ayar_kayitli(self):
        proje = {"gguf_ayar": {"a.gguf": {"baglam": 8192}}}
        self.assertEqual(motor.gguf_ayar(proje, "a.gguf"), {"baglam": 8192, "cpu_moe": 31})
        self.assertEqual(motor.gguf_ayar(proje, "b.gguf"), {"baglam": 32768, "cpu_moe": 31})

    def test_erken_olum(self):
        olaylar = []
        m = motor.YerelMotor(olaylar.append)
        sahte = [sys.executable, "-c", "import sys; sys.stderr.write('patladi'); sys.exit(3)"]
        with mock.patch.object(m, "_komut", return_value=sahte):
            m.baslat("x.gguf", 1024, 1)
            for _ in range(100):
                if m.bilgi()["durum"] in ("hata", "hazir"):
                    break
                time.sleep(0.1)
        b = m.bilgi()
        self.assertEqual(b["durum"], "hata")
        self.assertIn("kod 3", b["hata"])
        self.assertIn("patladi", b["hata"])
        self.assertFalse(m.aktif())
        durumlar = [o["motor"]["durum"] for o in olaylar if o["type"] == "motor_durum"]
        self.assertEqual(durumlar[0], "yukleniyor")
        self.assertEqual(durumlar[-1], "hata")

    def test_kapat_ve_hiz(self):
        olaylar = []
        m = motor.YerelMotor(olaylar.append)
        m.hiz_guncelle(41.5)
        self.assertIsNone(m.bilgi()["hiz"])
        m._durum = "hazir"
        m.hiz_guncelle(41.5)
        self.assertEqual(m.bilgi()["hiz"], 41.5)
        m.kapat()
        self.assertEqual(m.bilgi()["durum"], "kapali")

    def test_bos_port_hatasi(self):
        olaylar = []
        m = motor.YerelMotor(olaylar.append)
        with mock.patch.object(motor, "bos_port", side_effect=RuntimeError("yok")):
            m.baslat("x.gguf", 1024, 1)
        self.assertEqual(m.bilgi()["durum"], "hata")
        self.assertIn("yok", m.bilgi()["hata"])
        self.assertEqual(olaylar[-1]["motor"]["durum"], "hata")

    def _sahte_sunucu(self, port):
        kod = chr(10).join([
            "import http.server,sys",
            "class H(http.server.BaseHTTPRequestHandler):",
            "    def do_GET(self):",
            "        self.send_response(200); self.end_headers(); self.wfile.write(b'ok')",
            "    def log_message(self,*a): pass",
            "http.server.HTTPServer(('127.0.0.1',int(sys.argv[1])),H).serve_forever()",
        ])
        return [sys.executable, "-c", kod, str(port)]

    def test_hazir_olur_ve_kapat_surec_birakmaz(self):
        olaylar = []
        m = motor.YerelMotor(olaylar.append)
        with mock.patch.object(m, "_komut", side_effect=lambda g, port, b, c: self._sahte_sunucu(port)):
            m.baslat("x.gguf", 1024, 1)
            for _ in range(100):
                if m.bilgi()["durum"] != "yukleniyor":
                    break
                time.sleep(0.1)
            self.assertEqual(m.bilgi()["durum"], "hazir")
            proc = m._proc
            m.kapat()
        self.assertIsNotNone(proc.poll())
        self.assertEqual(m.bilgi()["durum"], "kapali")

    def test_yukleniyorken_kapat(self):
        m = motor.YerelMotor(lambda e: None)
        bekle = [sys.executable, "-c", "import time; time.sleep(60)"]
        with mock.patch.object(m, "_komut", return_value=bekle):
            m.baslat("x.gguf", 1024, 1)
            for _ in range(50):
                if m._proc is not None:
                    break
                time.sleep(0.1)
            proc = m._proc
            self.assertIsNotNone(proc)
            m.kapat()
        self.assertIsNotNone(proc.poll())
        time.sleep(1)
        self.assertEqual(m.bilgi()["durum"], "kapali")

    def _gecikmeli_sunucu(self, port, gecikme):
        kod = chr(10).join([
            "import http.server,sys,time",
            "time.sleep(float(sys.argv[2]))",
            "class H(http.server.BaseHTTPRequestHandler):",
            "    def do_GET(self):",
            "        self.send_response(200); self.end_headers(); self.wfile.write(b'ok')",
            "    def log_message(self,*a): pass",
            "http.server.HTTPServer(('127.0.0.1',int(sys.argv[1])),H).serve_forever()",
        ])
        return [sys.executable, "-c", kod, str(port), str(gecikme)]

    def test_yukleme_yuzdesi_ve_sure_kaydi(self):
        olaylar = []
        m = motor.YerelMotor(olaylar.append)
        gguf = Path(_KAYIT_DIR.name) / "m.gguf"
        gguf.write_bytes(b"x" * 10)
        with mock.patch.object(m, "_komut", side_effect=lambda g, port, b, c: self._gecikmeli_sunucu(port, 2.5)):
            m.baslat(str(gguf), 1024, 1)
            y0 = m.bilgi()["yukleme"]
            self.assertEqual(y0["tahmini_sn"], 5.0)  # geçmiş yok: boyuttan, en az 5 sn
            self.assertTrue(y0["tahmin"])
            time.sleep(1.5)
            y = m.bilgi()["yukleme"]
            self.assertGreater(y["gecen_sn"], 1.0)
            self.assertTrue(0 < y["yuzde"] <= 99)
            for _ in range(100):
                if m.bilgi()["durum"] != "yukleniyor":
                    break
                time.sleep(0.1)
            b = m.bilgi()
            self.assertEqual(b["durum"], "hazir")
            self.assertEqual(b["yukleme"]["yuzde"], 100)
            m.kapat()
        self.assertIsNone(m.bilgi()["yukleme"])
        ara = [o["motor"]["yukleme"] for o in olaylar if o["motor"]["durum"] == "yukleniyor"]
        self.assertGreaterEqual(len(ara), 2)  # yükleme sürerken saniyede bir yayın
        tahmini, tahmin_mi = motor.yukleme_tahmini_sn(str(gguf))
        self.assertFalse(tahmin_mi)
        self.assertTrue(2.0 <= tahmini < 10.0)

    def test_yukleme_tahmini_boyuttan(self):
        gguf = Path(_KAYIT_DIR.name) / "buyuk.gguf"
        with open(gguf, "wb") as f:
            f.truncate(17 * 10 ** 9)  # seyrek dosya
        try:
            self.assertEqual(motor.yukleme_tahmini_sn(str(gguf)), (17.0, True))
        finally:
            gguf.unlink()
        self.assertEqual(motor.yukleme_tahmini_sn("yok.gguf"), (30.0, True))


class IndirmeTahminiTest(unittest.TestCase):
    def test_hiz_ve_kalan(self):
        orn = [(0.0, 0), (1.0, 10), (2.0, 20)]
        t = motor.indirme_tahmini(orn, 100)
        self.assertEqual(t, {"yuzde": 20.0, "hiz": 10, "kalan_sn": 8})

    def test_yalnizca_son_10_sn(self):
        orn = [(0.0, 0), (1.0, 1000), (12.0, 1100), (22.0, 2100)]  # eski hızlı patlama sayılmaz
        t = motor.indirme_tahmini(orn, 10100)
        self.assertEqual(t["hiz"], 100)
        self.assertEqual(t["kalan_sn"], 80)

    def test_hesaplanamayan(self):
        self.assertEqual(motor.indirme_tahmini([(0.0, 5)], 0), {"yuzde": None, "hiz": None, "kalan_sn": None})
        self.assertEqual(motor.indirme_tahmini([(0.0, 0), (1.0, 0)], 50)["kalan_sn"], None)


@unittest.skipUnless(sys.platform == "win32", "Win32 iş nesnesi")
class IsNesnesiTest(unittest.TestCase):
    def test_is_kapaninca_cocuk_olur(self):
        import subprocess
        h = motor.is_nesnesi_olustur()
        self.assertTrue(h)
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            self.assertTrue(motor.isi_baglat(p, h))
            self.assertIsNone(p.poll())
            motor.is_kapat(h)
            p.wait(timeout=5)
            self.assertIsNotNone(p.poll())
        finally:
            if p.poll() is None:
                p.kill()

    def test_hata_yumusak(self):
        class Sahte:
            _handle = 0
            pid = 1
        self.assertFalse(motor.isi_baglat(Sahte(), motor.is_nesnesi_olustur()))


_KAYIT_DIR = None


def setUpModule():
    global _KAYIT_DIR, _kayit_yama
    _KAYIT_DIR = tempfile.TemporaryDirectory()
    _kayit_yama = mock.patch.object(motor, "YUKLEME_KAYIT", Path(_KAYIT_DIR.name) / "yukleme.json")
    _kayit_yama.start()


def tearDownModule():
    _kayit_yama.stop()
    _KAYIT_DIR.cleanup()


if __name__ == "__main__":
    unittest.main()
