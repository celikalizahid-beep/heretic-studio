import http.client
import json
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import motor
import sunucu

MOTOR_ACIK = "Yerel motor ekran kartını kullanıyor. Önce Ajan sekmesinden motoru kapatın."


class SahteMotor:
    def __init__(self, aktif=False, durum="kapali"):
        self._aktif, self.durum = aktif, durum
        self.cagrilar = []
        self.url = "http://127.0.0.1:9"

    def aktif(self):
        return self._aktif

    def bilgi(self):
        return {"durum": self.durum, "model": "m", "yol": "m.gguf", "port": 9, "baglam": 1000,
                "cpu_moe": 3, "hiz": None, "hata": ""}

    def baslat(self, gguf, baglam, cpu_moe):
        self.cagrilar.append(("baslat", str(gguf), baglam, cpu_moe))

    def kapat(self):
        self.cagrilar.append(("kapat",))


class SahteAjan:
    def __init__(self):
        self.cagrilar = []
        self.bitti = threading.Event()
        self.izin_sonuc = False

    def baslat(self, *a, **k):
        self.cagrilar.append(("baslat", a, k))
        self.bitti.set()

    def kapat(self):
        self.cagrilar.append(("kapat",))

    def bilgi(self):
        return {"durum": "durdu", "aktif_no": None, "tur": None, "bekleyen": [], "kullanim": {}, "hata": ""}

    def tur_suruyor(self):
        return False

    def izin_bekliyor(self):
        return False

    def sohbetler(self):
        return [{"no": 1, "ad": "Sohbet 1"}]

    def gecmis(self, no):
        return [{"tip": "kullanici", "metin": "a", "no": no}]

    def izin_cevapla(self, istek_id, karar, no=None):
        self.cagrilar.append(("izin", istek_id, karar, no))
        return self.izin_sonuc

    def durdur(self):
        self.cagrilar.append(("durdur",))

    def gonder(self, no, metin):
        self.cagrilar.append(("gonder", no, metin))

    def yeniden_adlandir(self, no, ad):
        self.cagrilar.append(("adlandir", no, ad))
        if no != 1:
            raise KeyError(no)
        if not ad.strip():
            raise ValueError("Ad 1-80 karakter olmalı")
        return {"no": no, "ad": "Sohbet 1", "baslik": ad, "elle_ad": True}


class _Sunucu(ThreadingHTTPServer):
    def handle_error(self, request, client_address):  # istemci bağlantı kapatma gürültüsü
        pass


class SunucuTemel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = _Sunucu(("127.0.0.1", 0), sunucu.Handler)
        cls.srv.daemon_threads = True
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sunucu_ajan_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        for ad in ("AYARLAR", "MOTOR", "AJAN", "JOB", "CHAT"):
            p = mock.patch.object(sunucu, ad, getattr(sunucu, ad))
            p.start()
            self.addCleanup(p.stop)
        sunucu.AYARLAR = dict(sunucu.AYARLAR, klasor=str(self.tmp))
        sunucu.MOTOR = SahteMotor()
        sunucu.AJAN = SahteAjan()
        sunucu.JOB = None
        g = mock.patch.object(sunucu, "goose_bul", return_value=Path("goose.exe"))
        g.start()
        self.addCleanup(g.stop)
        sunucu.KAPANIYOR.clear()
        self.addCleanup(sunucu.KAPANIYOR.clear)

    def istek(self, yontem, yol, govde=None, basliklar=None, ham=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            data = ham if ham is not None else (json.dumps(govde).encode("utf-8") if govde is not None else None)
            h = {"Content-Type": "application/json"} if data is not None else {}
            h.update(basliklar or {})
            c.request(yontem, yol, body=data, headers=h)
            r = c.getresponse()
            return r.status, json.loads(r.read().decode("utf-8"))
        finally:
            c.close()

    def get(self, yol):
        return self.istek("GET", yol)

    def post(self, yol, govde=None):
        return self.istek("POST", yol, govde or {})


class Guvenlik(SunucuTemel):
    def origin(self):
        return f"http://127.0.0.1:{self.port}"

    def test_text_plain_415(self):
        kod, _ = self.istek("POST", "/api/ajan/gonder", ham=b'{"no":1,"metin":"x"}',
                            basliklar={"Content-Type": "text/plain"})
        self.assertEqual(kod, 415)
        self.assertEqual(sunucu.AJAN.cagrilar, [])

    def test_adlandir_200_400_404_415(self):
        kod, d = self.post("/api/ajan/adlandir", {"no": 1, "ad": "Yeni"})
        self.assertEqual((kod, d["sohbet"]["baslik"]), (200, "Yeni"))
        kod, d = self.post("/api/ajan/adlandir", {"no": 1, "ad": "  "})
        self.assertEqual(kod, 400)
        self.assertIn("80", d["hata"])
        self.assertEqual(self.post("/api/ajan/adlandir", {"no": 1, "ad": 5})[0], 400)
        self.assertEqual(self.post("/api/ajan/adlandir", {"no": "x", "ad": "a"})[0], 400)
        self.assertEqual(self.post("/api/ajan/adlandir", {"no": 7, "ad": "a"})[0], 404)
        n = len(sunucu.AJAN.cagrilar)
        kod, _ = self.istek("POST", "/api/ajan/adlandir", ham=b'{"no":1,"ad":"x"}',
                            basliklar={"Content-Type": "text/plain"})
        self.assertEqual(kod, 415)
        self.assertEqual(len(sunucu.AJAN.cagrilar), n)

    def test_yabanci_origin_403(self):
        kod, _ = self.istek("POST", "/api/ajan/durdur", {}, {"Origin": "http://evil.example"})
        self.assertEqual(kod, 403)
        kod, _ = self.istek("POST", "/api/ajan/durdur", {}, {"Origin": f"http://127.0.0.1:{self.port + 1}"})
        self.assertEqual(kod, 403)
        self.assertEqual(sunucu.AJAN.cagrilar, [])

    def test_cross_site_403(self):
        kod, _ = self.istek("POST", "/api/ajan/durdur", {}, {"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(kod, 403)

    def test_ayni_origin_json_tamam(self):
        for o in (f"http://127.0.0.1:{self.port}", f"http://localhost:{self.port}"):
            kod, _ = self.istek("POST", "/api/ajan/durdur", {}, {"Origin": o, "Sec-Fetch-Site": "same-origin"})
            self.assertEqual(kod, 200)
        kod, _ = self.istek("POST", "/api/ajan/durdur", {}, {"Content-Type": "application/json; charset=utf-8"})
        self.assertEqual(kod, 200)

    def test_json_nesnesi_degil_400(self):
        kod, d = self.istek("POST", "/api/ajan/durdur", [1, 2])
        self.assertEqual(kod, 400)
        self.assertIn("hata", d)

    def test_yabanci_host_403(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            c.putrequest("POST", "/api/ajan/durdur", skip_host=True)
            c.putheader("Host", "evil.example")
            c.putheader("Content-Type", "application/json")
            c.putheader("Content-Length", "2")
            c.endheaders(b"{}")
            self.assertEqual(c.getresponse().status, 403)
        finally:
            c.close()
        self.assertEqual(sunucu.AJAN.cagrilar, [])

    def test_kur_tur_metin_degil_400(self):
        self.assertEqual(self.post("/api/motor/kur", {"tur": ["cuda12"]})[0], 400)

    def test_model_ekle_goreli_gguf_400(self):
        (self.tmp / "g.gguf").write_bytes(b"0")
        self.assertEqual(self.post("/api/model-ekle", {"yol": "g.gguf"})[0], 400)

    def test_gecmis_ajan_baslamadiysa_bos(self):
        sunucu.AJAN.sohbetler = lambda: []
        kod, d = self.get("/api/ajan/gecmis?no=1")
        self.assertEqual((kod, d), (200, {"gecmis": []}))

    def test_yeni_beklenmeyen_hata_sizdirmaz(self):
        def bozuk():
            raise ValueError("gizli ayrıntı C:\\x")
        sunucu.AJAN.yeni = bozuk
        with mock.patch("traceback.print_exc"):
            kod, d = self.post("/api/ajan/yeni")
        self.assertEqual(kod, 409)
        self.assertNotIn("gizli", d["hata"])


class Yarislar(SunucuTemel):
    def test_motor_baslat_kurulum_surerken_409(self):
        g = self.tmp / "a.gguf"
        g.write_bytes(b"0")
        self.assertTrue(sunucu.KURULUM_KILIDI.acquire(False))
        try:
            kod, d = self.post("/api/motor/baslat", {"yol": str(g)})
            self.assertEqual(kod, 409)
            self.assertEqual(self.post("/api/ajan/baslat")[0], 409)
        finally:
            sunucu.KURULUM_KILIDI.release()
        self.assertEqual(sunucu.MOTOR.cagrilar, [])
        self.assertFalse(sunucu.AJAN_BASLAT_KILIDI.locked())

    def test_kur_ajan_baslarken_409_ve_kilit_birakilir(self):
        self.assertTrue(sunucu.AJAN_BASLAT_KILIDI.acquire(False))
        try:
            self.assertEqual(self.post("/api/motor/kur", {"tur": "cuda12"})[0], 409)
        finally:
            sunucu.AJAN_BASLAT_KILIDI.release()
        self.assertFalse(sunucu.KURULUM_KILIDI.locked())

    def test_motor_baslat_ajan_baslarken_409(self):
        g = self.tmp / "a.gguf"
        g.write_bytes(b"0")
        self.assertTrue(sunucu.AJAN_BASLAT_KILIDI.acquire(False))
        try:
            with mock.patch.object(sunucu, "llama_server_yolu", return_value=Path("x.exe")):
                self.assertEqual(self.post("/api/motor/baslat", {"yol": str(g)})[0], 409)
        finally:
            sunucu.AJAN_BASLAT_KILIDI.release()

    def test_ajan_baslat_is_motor_baslatmadan_cakismayi_yeniden_denetler(self):
        g = self.tmp / "a.gguf"
        g.write_bytes(b"0")
        sunucu.JOB = SahteIs()           # kapı geçildikten sonra başlayan iş
        q = sunucu.BUS.subscribe()
        self.addCleanup(sunucu.BUS.unsubscribe, q)
        self.assertTrue(sunucu.AJAN_BASLAT_KILIDI.acquire(False))
        sunucu.ajan_baslat_is(self.tmp, str(g), False)   # kilidi kendisi bırakır
        self.assertEqual(sunucu.MOTOR.cagrilar, [])
        self.assertEqual(sunucu.AJAN.cagrilar, [])
        olay = q.get_nowait()
        self.assertEqual((olay["type"], olay["durum"]), ("ajan_durum", "hata"))

    def test_ajan_baslat_is_kapanirken_vazgecer(self):
        g = self.tmp / "a.gguf"
        g.write_bytes(b"0")
        sunucu.KAPANIYOR.set()
        self.assertTrue(sunucu.AJAN_BASLAT_KILIDI.acquire(False))
        sunucu.ajan_baslat_is(self.tmp, str(g), False)
        self.assertEqual(sunucu.MOTOR.cagrilar, [])
        self.assertEqual(sunucu.AJAN.cagrilar, [])

    def test_ajan_baslat_is_motor_bekleme_sirasinda_kapanma(self):
        g = self.tmp / "a.gguf"
        g.write_bytes(b"0")
        m = SahteMotor(durum="yukleniyor")
        m._aktif = True
        sunucu.MOTOR = m
        sunucu.KAPANIYOR.set()
        self.assertTrue(sunucu.AJAN_BASLAT_KILIDI.acquire(False))
        sunucu.ajan_baslat_is(self.tmp, str(g), False)
        self.assertEqual(sunucu.AJAN.cagrilar, [])

    def test_bekci_baslatma_asamasinda_mesgul(self):
        self.assertTrue(sunucu.AJAN_BASLAT_KILIDI.acquire(False))
        try:
            self.assertTrue(sunucu.bekci_mesgul())
        finally:
            sunucu.AJAN_BASLAT_KILIDI.release()
        sunucu.MOTOR = SahteMotor(aktif=True, durum="yukleniyor")
        self.assertTrue(sunucu.bekci_mesgul())

    def test_temizle_kapaniyor_bayragini_koyar(self):
        sunucu.CHAT = mock.Mock()
        sunucu.temizle()
        self.assertTrue(sunucu.KAPANIYOR.is_set())


class SahteIs:
    kind = "yeni"

    def running(self):
        return True


class DurumVeModeller(SunucuTemel):
    def test_motor_ve_nowindow_motor_modulunden(self):
        self.assertIs(sunucu.NO_WINDOW, motor.NO_WINDOW)
        self.assertIs(sunucu.surec_agacini_kapat, motor.surec_agacini_kapat)

    def test_durum_yeni_anahtarlar(self):
        kod, d = self.get("/api/durum")
        self.assertEqual(kod, 200)
        for k in ("motor", "ajan", "motor_surum", "goose"):
            self.assertIn(k, d)
        self.assertEqual(d["ajan"]["durum"], "durdu")

    def test_modelleri_tara_gguf(self):
        (self.tmp / "x.gguf").write_bytes(b"0" * 10)
        (self.tmp / "alt").mkdir()
        (self.tmp / "alt" / "y.GGUF").write_bytes(b"0")
        liste = sunucu.modelleri_tara(self.tmp)
        gguf = {m["ad"]: m for m in liste if m.get("tur") == "gguf"}
        self.assertIn("x.gguf", gguf)
        self.assertIn("y.GGUF", gguf)
        self.assertEqual(gguf["x.gguf"]["yol"], str(self.tmp / "x.gguf"))
        self.assertEqual(gguf["x.gguf"]["ayar"]["baglam"], motor.VARSAYILAN_BAGLAM)

    def test_modelleri_tara_kayitli_gguf(self):
        dis = Path(tempfile.mkdtemp(prefix="gguf_dis_"))
        self.addCleanup(shutil.rmtree, dis, ignore_errors=True)
        g = dis / "z.gguf"
        g.write_bytes(b"0")
        sunucu.proje_yaz(self.tmp, {"modeller": [str(g)]})
        liste = [m for m in sunucu.modelleri_tara(self.tmp) if m.get("tur") == "gguf"]
        self.assertEqual(len(liste), 1)
        self.assertTrue(liste[0]["kayitli"])

    def test_model_ekle_gguf(self):
        g = self.tmp / "k.gguf"
        g.write_bytes(b"0")
        kod, d = self.post("/api/model-ekle", {"yol": str(g)})
        self.assertEqual(kod, 200)
        self.assertIn(str(g), sunucu.proje_oku(self.tmp)["modeller"])
        kod, d = self.post("/api/model-ekle", {"yol": str(self.tmp / "yok.gguf")})
        self.assertEqual(kod, 400)

    def test_bekci_mesgul(self):
        self.assertFalse(sunucu.bekci_mesgul())
        sunucu.AJAN.tur_suruyor = lambda: True
        self.assertTrue(sunucu.bekci_mesgul())
        sunucu.AJAN.tur_suruyor = lambda: False
        sunucu.AJAN.izin_bekliyor = lambda: True
        self.assertTrue(sunucu.bekci_mesgul())
        sunucu.AJAN.izin_bekliyor = lambda: False
        self.assertTrue(sunucu.KURULUM_KILIDI.acquire(False))
        try:
            self.assertTrue(sunucu.bekci_mesgul())
        finally:
            sunucu.KURULUM_KILIDI.release()

    def test_temizle_motor_ve_ajani_kapatir(self):
        sunucu.CHAT = mock.Mock()
        sunucu.temizle()
        self.assertIn(("kapat",), sunucu.AJAN.cagrilar)
        self.assertIn(("kapat",), sunucu.MOTOR.cagrilar)


class Cakismalar(SunucuTemel):
    def test_sohbet_yukle_motor_acikken_409(self):
        sunucu.MOTOR = SahteMotor(aktif=True, durum="hazir")
        kod, d = self.post("/api/sohbet/yukle", {"yol": str(self.tmp)})
        self.assertEqual(kod, 409)
        self.assertEqual(d["hata"], MOTOR_ACIK)

    def test_is_baslat_motor_acikken_409(self):
        sunucu.MOTOR = SahteMotor(aktif=True, durum="hazir")
        kod, d = self.post("/api/is/baslat", {"tur": "yeni", "model": "m"})
        self.assertEqual(kod, 409)
        self.assertEqual(d["hata"], MOTOR_ACIK)

    def test_ajan_baslat_is_calisirken_409(self):
        sunucu.JOB = SahteIs()
        kod, d = self.post("/api/ajan/baslat")
        self.assertEqual(kod, 409)
        self.assertIn("hata", d)
        self.assertEqual(sunucu.AJAN.cagrilar, [])

    def test_motor_baslat_is_calisirken_409(self):
        g = self.tmp / "a.gguf"
        g.write_bytes(b"0")
        sunucu.JOB = SahteIs()
        with mock.patch.object(sunucu, "llama_server_yolu", return_value=Path("x.exe")):
            kod, d = self.post("/api/motor/baslat", {"yol": str(g)})
        self.assertEqual(kod, 409)
        self.assertEqual(sunucu.MOTOR.cagrilar, [])

    def test_ajan_ve_motor_baslat_sohbet_acikken_409(self):
        g = self.tmp / "a.gguf"
        g.write_bytes(b"0")
        sunucu.CHAT = mock.Mock()
        sunucu.CHAT.active.return_value = True
        self.assertEqual(self.post("/api/ajan/baslat")[0], 409)
        with mock.patch.object(sunucu, "llama_server_yolu", return_value=Path("x.exe")):
            self.assertEqual(self.post("/api/motor/baslat", {"yol": str(g)})[0], 409)

    def test_ajan_baslat_zaten_baslatiliyor_409(self):
        with mock.patch.dict("os.environ", {"HS_SAHTE_ACP": "1"}):
            self.assertTrue(sunucu.AJAN_BASLAT_KILIDI.acquire(False))
            try:
                kod, d = self.post("/api/ajan/baslat")
            finally:
                sunucu.AJAN_BASLAT_KILIDI.release()
        self.assertEqual(kod, 409)

    def test_motor_kur_motor_acikken_409(self):
        sunucu.MOTOR = SahteMotor(aktif=True, durum="hazir")
        self.assertEqual(self.post("/api/motor/kur", {"tur": "cuda12"})[0], 409)


class AjanUcNoktalari(SunucuTemel):
    def test_sahte_acp_motorsuz_baslar(self):
        with mock.patch.dict("os.environ", {"HS_SAHTE_ACP": "1"}):
            kod, d = self.post("/api/ajan/baslat")
            self.assertEqual(kod, 200)
            self.assertTrue(d["ok"])
            self.assertTrue(sunucu.AJAN.bitti.wait(5))
        _, a, k = sunucu.AJAN.cagrilar[0]
        self.assertEqual(a[0], self.tmp)
        self.assertEqual(a[1], "http://127.0.0.1:1")
        self.assertEqual(k["komut"][0], sys.executable)
        self.assertTrue(k["komut"][1].endswith("sahte_acp.py"))
        self.assertEqual(sunucu.MOTOR.cagrilar, [])
        # kilit iş parçacığı bitince bırakılır
        for _ in range(50):
            if not sunucu.AJAN_BASLAT_KILIDI.locked():
                break
            threading.Event().wait(0.05)
        self.assertFalse(sunucu.AJAN_BASLAT_KILIDI.locked())

    def test_ajan_baslat_motorsuz_gguf_yoksa_400(self):
        with mock.patch.object(sunucu, "llama_server_yolu", return_value=Path("x.exe")):
            kod, d = self.post("/api/ajan/baslat")
        self.assertEqual(kod, 400)
        self.assertIn("hata", d)

    def test_ajan_baslat_motor_kurulu_degil_400(self):
        (self.tmp / "a.gguf").write_bytes(b"0")
        with mock.patch.object(sunucu, "llama_server_yolu", return_value=None):
            kod, d = self.post("/api/ajan/baslat")
        self.assertEqual(kod, 400)

    def test_ajan_baslat_motoru_baslatip_baglar(self):
        g = self.tmp / "model-x.gguf"
        g.write_bytes(b"0")
        m = SahteMotor()
        m.baslat = lambda *a: (m.cagrilar.append(("baslat",) + a), setattr(m, "durum", "hazir"))
        sunucu.MOTOR = m
        with mock.patch.object(sunucu, "llama_server_yolu", return_value=Path("x.exe")):
            kod, d = self.post("/api/ajan/baslat")
            self.assertEqual(kod, 200)
            self.assertTrue(sunucu.AJAN.bitti.wait(5))
        self.assertEqual(m.cagrilar[0][1], str(g))
        _, a, k = sunucu.AJAN.cagrilar[0]
        self.assertEqual(a[1], m.url)
        self.assertEqual(a[2], "m")
        self.assertEqual(a[3], 1000)

    def test_sohbetler_ve_gecmis(self):
        kod, d = self.get("/api/ajan/sohbetler")
        self.assertEqual((kod, d["sohbetler"][0]["no"]), (200, 1))
        kod, d = self.get("/api/ajan/gecmis?no=1")
        self.assertEqual((kod, d["gecmis"][0]["tip"]), (200, "kullanici"))
        self.assertEqual(self.get("/api/ajan/gecmis?no=abc")[0], 400)

    def test_izin(self):
        kod, d = self.post("/api/ajan/izin", {"istek_id": "i1", "karar": "kabul"})
        self.assertEqual(kod, 409)
        self.assertIn("hata", d)
        sunucu.AJAN.izin_sonuc = True
        kod, d = self.post("/api/ajan/izin", {"istek_id": "i1", "karar": "hep", "no": 2})
        self.assertEqual((kod, d), (200, {"ok": True}))
        self.assertEqual(sunucu.AJAN.cagrilar[-1], ("izin", "i1", "hep", 2))
        self.assertEqual(self.post("/api/ajan/izin", {"istek_id": "i1", "karar": "x"})[0], 400)

    def test_gonder_dogrulama(self):
        self.assertEqual(self.post("/api/ajan/gonder", {"no": 1, "metin": "  "})[0], 400)
        self.assertEqual(self.post("/api/ajan/gonder", {"no": "a", "metin": "x"})[0], 400)
        kod, d = self.post("/api/ajan/gonder", {"no": 1, "metin": "selam"})
        self.assertEqual((kod, d), (200, {"ok": True}))
        self.assertEqual(sunucu.AJAN.cagrilar[-1], ("gonder", 1, "selam"))

    def test_gonder_tur_suruyor_409(self):
        def hata(no, metin):
            raise RuntimeError("tur sürüyor")
        sunucu.AJAN.gonder = hata
        self.assertEqual(self.post("/api/ajan/gonder", {"no": 1, "metin": "x"})[0], 409)

    def test_durdur_kapat(self):
        self.assertEqual(self.post("/api/ajan/durdur")[0], 200)
        self.assertEqual(self.post("/api/ajan/kapat")[0], 200)
        self.assertEqual([c[0] for c in sunucu.AJAN.cagrilar], ["durdur", "kapat"])


class MotorUcNoktalari(SunucuTemel):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(sunucu, "llama_server_yolu", return_value=Path("x.exe"))
        p.start()
        self.addCleanup(p.stop)

    def test_baslat_ayari_kullanir(self):
        g = self.tmp / "a.gguf"
        g.write_bytes(b"0")
        sunucu.proje_yaz(self.tmp, {"gguf_ayar": {str(g): {"baglam": 4096, "cpu_moe": 7}}})
        kod, d = self.post("/api/motor/baslat", {"yol": str(g)})
        self.assertEqual(kod, 200)
        self.assertEqual(sunucu.MOTOR.cagrilar[-1], ("baslat", str(g), 4096, 7))
        self.assertEqual(sunucu.proje_oku(self.tmp)["son_gguf"], str(g))

    def test_baslat_gecersiz_yol(self):
        self.assertEqual(self.post("/api/motor/baslat", {"yol": str(self.tmp / "yok.gguf")})[0], 400)
        (self.tmp / "a.txt").write_text("x")
        self.assertEqual(self.post("/api/motor/baslat", {"yol": str(self.tmp / "a.txt")})[0], 400)

    def test_kapat_ajani_da_kapatir(self):
        kod, _ = self.post("/api/motor/kapat")
        self.assertEqual(kod, 200)
        self.assertEqual(sunucu.AJAN.cagrilar[0], ("kapat",))
        self.assertEqual(sunucu.MOTOR.cagrilar[0], ("kapat",))

    def test_ayar_kaydeder(self):
        g = str(self.tmp / "a.gguf")
        kod, d = self.post("/api/motor/ayar", {"yol": g, "baglam": 8192, "cpu_moe": 12})
        self.assertEqual(kod, 200)
        self.assertEqual(sunucu.proje_oku(self.tmp)["gguf_ayar"][g], {"baglam": 8192, "cpu_moe": 12})
        self.assertEqual(self.post("/api/motor/ayar", {"yol": g, "baglam": "abc"})[0], 400)
        self.assertEqual(self.post("/api/motor/ayar", {"yol": g, "baglam": 10})[0], 400)

    def test_kur_gecersiz_tur_400(self):
        self.assertEqual(self.post("/api/motor/kur", {"tur": "yok"})[0], 400)

    def test_kur_ilerleme_olaylari(self):
        olaylar = []
        bitti = threading.Event()

        def sahte_kur(tur, ilerleme):
            ilerleme({"asama": "indiriliyor", "dosya": "a.zip", "indirilen": 1, "toplam": 2})
            return {"ok": True}

        q = sunucu.BUS.subscribe()
        self.addCleanup(sunucu.BUS.unsubscribe, q)
        with mock.patch.object(sunucu, "motor_kur", sahte_kur):
            kod, d = self.post("/api/motor/kur", {"tur": "cuda12"})
            self.assertEqual((kod, d), (200, {"ok": True}))
            for _ in range(100):
                if not sunucu.KURULUM_KILIDI.locked():
                    break
                threading.Event().wait(0.05)
        while not q.empty():
            olaylar.append(q.get_nowait())
        mi = [o for o in olaylar if o.get("type") == "motor_indirme"]
        self.assertEqual(mi[0]["asama"], "indiriliyor")
        self.assertEqual(mi[0]["indirilen"], 1)

    def test_kur_hata_olayi(self):
        def bozuk(tur, ilerleme):
            raise OSError("ağ yok")

        q = sunucu.BUS.subscribe()
        self.addCleanup(sunucu.BUS.unsubscribe, q)
        with mock.patch.object(sunucu, "motor_kur", bozuk):
            self.assertEqual(self.post("/api/motor/kur", {"tur": "cuda12"})[0], 200)
            for _ in range(100):
                if not sunucu.KURULUM_KILIDI.locked():
                    break
                threading.Event().wait(0.05)
        olaylar = []
        while not q.empty():
            olaylar.append(q.get_nowait())
        son = [o for o in olaylar if o.get("type") == "motor_indirme"][-1]
        self.assertEqual(son["asama"], "hata")
        self.assertIn("ağ yok", son["hata"])

    def test_kur_zaten_suruyor_409(self):
        self.assertTrue(sunucu.KURULUM_KILIDI.acquire(False))
        try:
            self.assertEqual(self.post("/api/motor/kur", {"tur": "cuda12"})[0], 409)
        finally:
            sunucu.KURULUM_KILIDI.release()


class SonDuzeltmeler(SunucuTemel):
    def test_dosya_sec_diyalogu_cagirir(self):
        with mock.patch.object(sunucu, "dosya_sec_dialog", return_value="C:\\m\\a.gguf") as d:
            kod, v = self.post("/api/dosya-sec", {"baslik": "GGUF seçin", "filtre": "X (*.x)|*.x"})
        self.assertEqual((kod, v), (200, {"yol": "C:\\m\\a.gguf"}))
        d.assert_called_once_with("GGUF seçin")  # istemcinin filtresi yok sayılır
        with mock.patch.object(sunucu, "dosya_sec_dialog", return_value=None) as d:
            kod, v = self.post("/api/dosya-sec", {})
        self.assertEqual((kod, v), (200, {"yol": None}))
        d.assert_called_once_with("Dosya seçin")
        self.assertEqual(sunucu.GGUF_FILTRESI, "GGUF modelleri (*.gguf)|*.gguf")

    def test_diyaloglar_istek_metnini_betige_gommez(self):
        kotu = "a\u2019;Write-Output INJECTED;\u2019'\"$(calc)`"
        cagri = []

        def sahte_run(komut, **k):
            cagri.append((komut, k))
            return mock.Mock(stdout="C:\\x\\a.gguf\r\n".encode("utf-8"))
        with mock.patch.object(sunucu.subprocess, "run", side_effect=sahte_run):
            kod, v = self.post("/api/dosya-sec", {"baslik": kotu, "filtre": kotu})
            self.assertEqual((kod, v), (200, {"yol": "C:\\x\\a.gguf"}))
            kod, v = self.post("/api/klasor-sec", {"baslik": kotu, "baslangic": kotu + "2"})
            self.assertEqual(kod, 200)
        self.assertEqual(len(cagri), 2)
        for komut, k in cagri:
            betik = komut[-1]
            self.assertNotIn("INJECTED", betik)
            self.assertNotIn("\u2019", betik)
            self.assertNotIn("calc", betik)
            self.assertEqual(k["env"]["HS_DIYALOG_BASLIK"], kotu)
        self.assertIn("$f.Filter='GGUF modelleri (*.gguf)|*.gguf'", cagri[0][0][-1])
        self.assertEqual(cagri[1][1]["env"]["HS_DIYALOG_BASLANGIC"], kotu + "2")

    def test_ajan_baslat_goose_yoksa_motoru_baslatmaz(self):
        (self.tmp / "a.gguf").write_bytes(b"0")
        with mock.patch.object(sunucu, "goose_bul", return_value=None), \
                mock.patch.object(sunucu, "llama_server_yolu", return_value=Path("x.exe")):
            kod, d = self.post("/api/ajan/baslat")
        self.assertEqual(kod, 400)
        self.assertIn("Goose bulunamadı", d["hata"])
        self.assertTrue(d["goose_yok"])
        self.assertEqual(sunucu.MOTOR.cagrilar, [])
        self.assertEqual(sunucu.AJAN.cagrilar, [])
        self.assertFalse(sunucu.AJAN_BASLAT_KILIDI.locked())

    def test_sahte_acp_donmus_exede_yok_sayilir(self):
        with mock.patch.dict("os.environ", {"HS_SAHTE_ACP": "1"}), \
                mock.patch.object(sunucu, "DONMUS", True), \
                mock.patch.object(sunucu, "goose_bul", return_value=None):
            kod, d = self.post("/api/ajan/baslat")
        self.assertEqual(kod, 400)
        self.assertEqual(sunucu.AJAN.cagrilar, [])

    def test_sohbet_yukle_gguf_400(self):
        g = self.tmp / "a.gguf"
        g.write_bytes(b"0")
        for yol in (str(g), '"' + str(g).upper() + '"'):
            kod, d = self.post("/api/sohbet/yukle", {"yol": yol})
            self.assertEqual(kod, 400)
            self.assertEqual(d["hata"], "GGUF modelleri Ajan sekmesindeki yerel motorla çalışır.")

    def test_ajan_hata_ajan_durumunu_da_ayarlar(self):
        alinan = []
        sunucu.AJAN.hata_bildir = alinan.append
        sunucu._ajan_hata("motor patladı")
        self.assertEqual(alinan, ["motor patladı"])

    def test_temizle_baslatma_kilidini_bekler(self):
        sunucu.CHAT = mock.Mock()
        self.assertTrue(sunucu.AJAN_BASLAT_KILIDI.acquire(False))
        threading.Timer(0.4, sunucu.AJAN_BASLAT_KILIDI.release).start()
        import time
        t0 = time.monotonic()
        sunucu.temizle()
        self.assertGreaterEqual(time.monotonic() - t0, 0.35)
        self.assertFalse(sunucu.AJAN_BASLAT_KILIDI.locked())
        self.assertEqual(sunucu.AJAN.cagrilar.count(("kapat",)), 2)


if __name__ == "__main__":
    unittest.main()
