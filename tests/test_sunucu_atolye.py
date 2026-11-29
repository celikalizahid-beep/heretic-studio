"""Atölye sunucu uç noktaları (Task 5)."""
import http.client
import json
import os
import queue
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import ajan
import atolye
import sunucu
from tests import test_sunucu_ajan as tsa

HAZIR = {"jdk": "j", "jdk_surum": "21", "sdk": "s", "platform": "android-36", "build_tools": "36.0.0",
         "adb": "adb.exe", "hazir": True, "eksikler": []}
EKSIK = dict(HAZIR, hazir=False, eksikler=["Android SDK"])


def bekle(kosul, sn=5.0):
    son = time.time() + sn
    while time.time() < son:
        if kosul():
            return True
        time.sleep(0.02)
    return kosul()


class SahteAtolye:
    def __init__(self):
        self.cagrilar = []
        self._calisiyor = False
        self.hata = None
        self.durdu = threading.Event()
        self.cagrildi = threading.Event()

    def calisiyor(self):
        return self._calisiyor

    def durum(self):
        return {"proje": "", "asama": "bos", "yuzde": 0}

    def yeni(self, klasor, tarif, onay_modu):
        self.cagrilar.append(("yeni", Path(klasor), tarif, onay_modu))
        self.cagrildi.set()
        if self.hata:
            raise self.hata
        return "Uygulama"

    def istek(self, klasor, proje, metin, onay_modu):
        self.cagrilar.append(("istek", Path(klasor), proje, metin, onay_modu))
        self.cagrildi.set()
        if self.hata:
            raise self.hata

    def durdur(self):
        self.cagrilar.append(("durdur",))
        self.durdu.set()

    def projeler(self, klasor):
        return [{"ad": "P1", "asama": "bitti"}]

    def hazirlik_suruyor(self):
        return False

    def hazirlik_durumu(self):
        return {"suruyor": False, "son": None}

    def hazirla(self, klasor):
        self.cagrilar.append(("hazirla", Path(klasor)))
        if self.hata:
            raise self.hata


class BagliAjan(tsa.SahteAjan):
    def __init__(self, durum="bagli"):
        super().__init__()
        self.durum = durum
        self.bekleyen = []

    def baslat(self, *a, **k):
        self.cagrilar.append(("baslat", a, k))
        self.durum = "bagli"
        self.bitti.set()

    def bilgi(self):
        return {"durum": self.durum, "aktif_no": None, "tur": None, "bekleyen": list(self.bekleyen),
                "kullanim": {}, "hata": ""}


class AtolyeTemel(tsa.SunucuTemel):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(sunucu, "ATOLYE", SahteAtolye())
        p.start()
        self.addCleanup(p.stop)
        sunucu.AJAN = BagliAjan()
        a = mock.patch.object(atolye, "android_arac_durumu", return_value=dict(HAZIR))
        self.arac = a.start()
        self.addCleanup(a.stop)
        c = mock.patch.object(atolye, "adb_cihazlar", return_value=[])
        self.cihazlar = c.start()
        self.addCleanup(c.stop)
        self.olaylar = sunucu.BUS.subscribe()
        self.addCleanup(sunucu.BUS.unsubscribe, self.olaylar)

    def proje_yap(self, ad="Yapilacaklar", apk=False):
        p = self.tmp / "Projeler" / ad
        (p / "app" / "src").mkdir(parents=True)
        (p / "gradlew.bat").write_text("@echo off\n")
        (p / "app" / "src" / "Main.kt").write_text("fun main() {}\n")
        (p / "build" / "x").mkdir(parents=True)
        (p / "build" / "x" / "gizli.txt").write_text("x")
        (p / ".atolye").mkdir()
        (p / ".atolye" / "durum.json").write_text(json.dumps({"proje": ad, "asama": "bitti", "yuzde": 100}))
        if apk:
            d = p / "app" / "build" / "outputs" / "apk" / "debug"
            d.mkdir(parents=True)
            (d / "app-debug.apk").write_bytes(b"0" * 123)
        return p

    def olay_bekle(self, tip, sn=5.0):
        son = time.time() + sn
        while time.time() < son:
            try:
                e = self.olaylar.get(timeout=0.1)
            except queue.Empty:
                continue
            if e.get("type") == tip:
                return e
        return None


class Yeni(AtolyeTemel):
    def test_yeni_200_proje_adi(self):
        kod, d = self.post("/api/atolye/yeni", {"tarif": "Yapılacaklar listesi", "onay_modu": True})
        self.assertEqual(kod, 200, d)
        self.assertEqual(d["proje"], "Uygulama")
        self.assertFalse(d["baslatiliyor"])
        self.assertEqual(sunucu.ATOLYE.cagrilar, [("yeni", self.tmp, "Yapılacaklar listesi", True)])

    def test_yeni_calisirken_409(self):
        sunucu.ATOLYE._calisiyor = True
        kod, d = self.post("/api/atolye/yeni", {"tarif": "x"})
        self.assertEqual(kod, 409)
        self.assertIn("hata", d)
        self.assertEqual(sunucu.ATOLYE.cagrilar, [])

    def test_yeni_atolye_runtimeerror_409(self):
        sunucu.ATOLYE.hata = RuntimeError("Atölye çalışıyor")
        kod, d = self.post("/api/atolye/yeni", {"tarif": "x"})
        self.assertEqual(kod, 409)
        self.assertIn("Atölye", d["hata"])

    def test_yeni_ajan_turu_surerken_409(self):
        sunucu.AJAN.tur_suruyor = lambda: True
        kod, d = self.post("/api/atolye/yeni", {"tarif": "x"})
        self.assertEqual(kod, 409)
        self.assertIn("hata", d)
        self.assertEqual(sunucu.ATOLYE.cagrilar, [])

    def test_yeni_bos_tarif_400(self):
        self.assertEqual(self.post("/api/atolye/yeni", {"tarif": "  "})[0], 400)
        self.assertEqual(self.post("/api/atolye/yeni", {"tarif": 5})[0], 400)
        self.assertEqual(sunucu.ATOLYE.cagrilar, [])

    def test_yeni_arac_eksik_409_eksikler(self):
        self.arac.return_value = dict(EKSIK)
        kod, d = self.post("/api/atolye/yeni", {"tarif": "x"})
        self.assertEqual(kod, 409)
        self.assertEqual(d["eksikler"], ["Android SDK"])
        self.assertTrue(d["arac_eksik"])
        sunucu.ATOLYE.hata = atolye.AtolyeAracEksik(["JDK"])
        self.arac.return_value = dict(HAZIR)
        kod, d = self.post("/api/atolye/yeni", {"tarif": "x"})
        self.assertEqual(kod, 409)
        self.assertEqual(d["eksikler"], ["JDK"])

    def test_yeni_klasor_yoksa_400(self):
        sunucu.AYARLAR = dict(sunucu.AYARLAR, klasor=None)
        self.assertEqual(self.post("/api/atolye/yeni", {"tarif": "x"})[0], 400)

    def test_yeni_ajan_bagli_degilse_once_baslatir(self):
        sunucu.AJAN = BagliAjan(durum="durdu")
        with mock.patch.dict(os.environ, {"HS_SAHTE_ACP": "1"}):
            kod, d = self.post("/api/atolye/yeni", {"tarif": "x"})
            self.assertEqual(kod, 200, d)
            self.assertTrue(d["baslatiliyor"])
            self.assertIsNone(d["proje"])
            self.assertTrue(sunucu.ATOLYE.cagrildi.wait(5))
        self.assertEqual(sunucu.AJAN.cagrilar[0][0], "baslat")
        self.assertEqual(sunucu.ATOLYE.cagrilar[0][0], "yeni")
        self.assertTrue(bekle(lambda: not sunucu.ATOLYE_BASLAT_KILIDI.locked()))
        self.assertTrue(bekle(lambda: not sunucu.AJAN_BASLAT_KILIDI.locked()))

    def test_yeni_baslatma_surerken_ikinci_409(self):
        self.assertTrue(sunucu.ATOLYE_BASLAT_KILIDI.acquire(False))
        try:
            self.assertEqual(self.post("/api/atolye/yeni", {"tarif": "x"})[0], 409)
        finally:
            sunucu.ATOLYE_BASLAT_KILIDI.release()

    def test_yeni_ajan_baslamazsa_sonuc_hata_olayi(self):
        sunucu.AJAN = BagliAjan(durum="durdu")
        sunucu.AJAN.baslat = lambda *a, **k: None  # bağlanamadı
        with mock.patch.dict(os.environ, {"HS_SAHTE_ACP": "1"}):
            kod, d = self.post("/api/atolye/yeni", {"tarif": "x"})
            self.assertEqual(kod, 200)
            e = self.olay_bekle("atolye_sonuc")
        self.assertIsNotNone(e)
        self.assertFalse(e["ok"])
        self.assertTrue(e["hata"])
        self.assertEqual(sunucu.ATOLYE.cagrilar, [])
        self.assertTrue(bekle(lambda: not sunucu.ATOLYE_BASLAT_KILIDI.locked()))

    def test_yeni_gpu_cakismasi_409(self):
        sunucu.AJAN = BagliAjan(durum="durdu")
        sunucu.JOB = tsa.SahteIs()
        with mock.patch.dict(os.environ, {"HS_SAHTE_ACP": "1"}):
            kod, d = self.post("/api/atolye/yeni", {"tarif": "x"})
        self.assertEqual(kod, 409)
        self.assertFalse(sunucu.ATOLYE_BASLAT_KILIDI.locked())
        self.assertFalse(sunucu.AJAN_BASLAT_KILIDI.locked())


class Istek(AtolyeTemel):
    def test_gecersiz_proje_adi_400(self):
        self.proje_yap("Yapilacaklar")
        for ad in ("..\\x", "../x", "..", "", "a b", "x" * 41, None, 5, "Yok"):
            kod, _ = self.post("/api/atolye/istek", {"proje": ad, "metin": "renk"})
            self.assertEqual(kod, 400, ad)
        self.assertEqual(sunucu.ATOLYE.cagrilar, [])

    def test_istek_200(self):
        self.proje_yap("Yapilacaklar")
        kod, d = self.post("/api/atolye/istek", {"proje": "Yapilacaklar", "metin": "mavi yap", "onay_modu": False})
        self.assertEqual(kod, 200, d)
        self.assertEqual(d["proje"], "Yapilacaklar")
        self.assertEqual(sunucu.ATOLYE.cagrilar, [("istek", self.tmp, "Yapilacaklar", "mavi yap", False)])

    def test_istek_bos_metin_400(self):
        self.proje_yap("Yapilacaklar")
        self.assertEqual(self.post("/api/atolye/istek", {"proje": "Yapilacaklar", "metin": " "})[0], 400)

    def test_istek_ajan_turu_409(self):
        self.proje_yap("Yapilacaklar")
        sunucu.AJAN.tur_suruyor = lambda: True
        self.assertEqual(self.post("/api/atolye/istek", {"proje": "Yapilacaklar", "metin": "x"})[0], 409)


class YukleVeDigerleri(AtolyeTemel):
    def test_yukle_apk_yok_409(self):
        self.proje_yap("P")
        kod, d = self.post("/api/atolye/yukle", {"proje": "P"})
        self.assertEqual(kod, 409)
        self.assertIn("Önce derleyin", d["hata"])

    def test_yukle_cihaz_yok_409_turkce(self):
        self.proje_yap("P", apk=True)
        kod, d = self.post("/api/atolye/yukle", {"proje": "P"})
        self.assertEqual(kod, 409)
        self.assertIn("USB", d["hata"])
        self.assertIn("telefon", d["hata"].lower())

    def test_yukle_cihaz_var_200(self):
        p = self.proje_yap("P", apk=True)
        self.cihazlar.return_value = ["SERI1"]
        with mock.patch.object(atolye, "adb_yukle", return_value={"ok": True, "cikti": "Success"}) as y:
            kod, d = self.post("/api/atolye/yukle", {"proje": "P"})
        self.assertEqual(kod, 200, d)
        self.assertTrue(d["ok"])
        self.assertEqual(Path(y.call_args[0][1]), p / "app" / "build" / "outputs" / "apk" / "debug" / "app-debug.apk")

    def test_yukle_basarisiz_502(self):
        self.proje_yap("P", apk=True)
        self.cihazlar.return_value = ["SERI1"]
        with mock.patch.object(atolye, "adb_yukle", return_value={"ok": False, "cikti": "INSTALL_FAILED"}):
            kod, d = self.post("/api/atolye/yukle", {"proje": "P"})
        self.assertEqual(kod, 502)
        self.assertIn("INSTALL_FAILED", d["cikti"])

    def test_yukle_gecersiz_ad_400(self):
        self.assertEqual(self.post("/api/atolye/yukle", {"proje": "..\\x"})[0], 400)

    def test_durdur_arka_planda(self):
        kod, d = self.post("/api/atolye/durdur")
        self.assertEqual((kod, d), (200, {"ok": True}))
        self.assertTrue(sunucu.ATOLYE.durdu.wait(5))

    def test_arac_durumu_get_ve_post(self):
        self.cihazlar.return_value = ["S1"]
        kod, d = self.get("/api/atolye/arac-durumu")
        self.assertEqual(kod, 200)
        self.assertTrue(d["hazir"])
        self.assertEqual(d["cihazlar"], ["S1"])
        kod, d = self.post("/api/atolye/arac-durumu")
        self.assertEqual(kod, 200)
        self.assertIn("eksikler", d)

    def test_arac_kur_yonerge(self):
        self.arac.return_value = dict(EKSIK)
        kod, d = self.post("/api/atolye/arac-kur", {"bilesen": "sdk"})
        self.assertEqual(kod, 200)
        self.assertEqual(d["eksikler"], ["Android SDK"])
        self.assertIn("SDK Manager", d["yonerge"])
        self.assertIn("lisans", d["yonerge"].lower())

    def test_projeler(self):
        kod, d = self.get("/api/atolye/projeler")
        self.assertEqual((kod, d["projeler"][0]["ad"]), (200, "P1"))

    def test_proje_detay(self):
        self.proje_yap("P", apk=True)
        kod, d = self.get("/api/atolye/proje?ad=P")
        self.assertEqual(kod, 200, d)
        self.assertEqual(d["ad"], "P")
        self.assertEqual(d["durum"]["asama"], "bitti")
        self.assertIn("app/src/Main.kt", d["dosyalar"])
        self.assertIn("gradlew.bat", d["dosyalar"])
        self.assertFalse(any(f.startswith(("build/", ".atolye/")) or "/build/" in f for f in d["dosyalar"]))
        self.assertTrue(d["apk"].endswith("app-debug.apk"))
        self.assertEqual(d["boyut"], 123)

    def test_proje_detay_gecersiz_400(self):
        self.assertEqual(self.get("/api/atolye/proje?ad=..%5Cx")[0], 400)
        self.assertEqual(self.get("/api/atolye/proje?ad=Yok")[0], 400)
        self.assertEqual(self.get("/api/atolye/proje")[0], 400)

    def test_klasorde_goster(self):
        p = self.proje_yap("P", apk=True)
        with mock.patch.object(sunucu.subprocess, "Popen") as pop:
            kod, _ = self.post("/api/atolye/klasorde-goster", {"proje": "P"})
        self.assertEqual(kod, 200)
        arg = pop.call_args[0][0]
        self.assertIsInstance(arg, list)
        self.assertEqual(arg[:2], ["explorer", "/select,"])
        self.assertTrue(arg[2].endswith("app-debug.apk"))
        self.proje_yap("Q")
        with mock.patch.object(sunucu.subprocess, "Popen") as pop:
            self.assertEqual(self.post("/api/atolye/klasorde-goster", {"proje": "Q"})[0], 200)
        self.assertEqual(pop.call_args[0][0], ["explorer", str(self.tmp / "Projeler" / "Q")])
        with mock.patch.object(sunucu.subprocess, "Popen") as pop:
            self.assertEqual(self.post("/api/atolye/klasorde-goster", {"proje": "..\\x"})[0], 400)
        pop.assert_not_called()
        del p


class Guvenlik(AtolyeTemel):
    UCLAR = ("/api/atolye/yeni", "/api/atolye/istek", "/api/atolye/durdur", "/api/atolye/yukle",
             "/api/atolye/klasorde-goster", "/api/atolye/arac-kur", "/api/atolye/arac-durumu")

    def test_text_plain_415(self):
        for u in self.UCLAR:
            kod, _ = self.istek("POST", u, ham=b'{"tarif":"x","proje":"P"}', basliklar={"Content-Type": "text/plain"})
            self.assertEqual(kod, 415, u)
        self.assertEqual(sunucu.ATOLYE.cagrilar, [])

    def test_yabanci_origin_ve_cross_site_403(self):
        for u in self.UCLAR:
            self.assertEqual(self.istek("POST", u, {"tarif": "x"}, {"Origin": "http://evil.example"})[0], 403, u)
            self.assertEqual(self.istek("POST", u, {"tarif": "x"}, {"Sec-Fetch-Site": "cross-site"})[0], 403, u)
        self.assertEqual(sunucu.ATOLYE.cagrilar, [])


class Butunlesme(AtolyeTemel):
    def test_durum_atolye_anahtari(self):
        kod, d = self.get("/api/durum")
        self.assertEqual(kod, 200)
        self.assertEqual(d["atolye"]["asama"], "bos")

    def test_sohbet_gonder_atolye_calisirken_409(self):
        sunucu.ATOLYE._calisiyor = True
        kod, d = self.post("/api/ajan/gonder", {"no": 1, "metin": "x"})
        self.assertEqual(kod, 409)
        self.assertIn("Atölye", d["hata"])
        self.assertEqual(sunucu.AJAN.cagrilar, [])

    def test_ajan_ve_motor_baslat_klasor_atolye_calisirken_409(self):
        sunucu.ATOLYE._calisiyor = True
        self.assertEqual(self.post("/api/ajan/baslat")[0], 409)
        self.assertEqual(self.post("/api/motor/baslat", {"yol": "x.gguf"})[0], 409)
        self.assertEqual(self.post("/api/klasor", {"yol": str(self.tmp)})[0], 409)

    def test_izin_atolye_karti(self):
        sunucu.AJAN.izin_sonuc = True
        kod, d = self.post("/api/ajan/izin", {"istek_id": "a1", "karar": "kabul", "no": "atolye"})
        self.assertEqual(kod, 200, d)
        self.assertEqual(sunucu.AJAN.cagrilar[-1], ("izin", "a1", "kabul", "atolye"))
        self.assertEqual(self.post("/api/ajan/izin", {"istek_id": "a1", "karar": "kabul", "no": "baska"})[0], 400)

    def test_izin_no_yoksa_atolye_kartini_cevaplamaz(self):
        sunucu.AJAN.izin_sonuc = True
        sunucu.AJAN.bekleyen = [{"type": "ajan_izin", "no": "atolye", "istek_id": "a1"}]
        kod, _ = self.post("/api/ajan/izin", {"istek_id": "a1", "karar": "kabul"})
        self.assertEqual(kod, 409)
        self.assertFalse(any(c[0] == "izin" for c in sunucu.AJAN.cagrilar))
        sunucu.AJAN.bekleyen = [{"type": "ajan_izin", "no": 3, "istek_id": "c1"}]
        self.assertEqual(self.post("/api/ajan/izin", {"istek_id": "c1", "karar": "kabul"})[0], 200)
        self.assertEqual(sunucu.AJAN.cagrilar[-1], ("izin", "c1", "kabul", None))

    def test_bekci_atolye_calisirken_mesgul(self):
        self.assertFalse(sunucu.bekci_mesgul())
        sunucu.ATOLYE._calisiyor = True
        self.assertTrue(sunucu.bekci_mesgul())
        sunucu.ATOLYE._calisiyor = False
        self.assertTrue(sunucu.ATOLYE_BASLAT_KILIDI.acquire(False))
        try:
            self.assertTrue(sunucu.bekci_mesgul())
        finally:
            sunucu.ATOLYE_BASLAT_KILIDI.release()

    def test_temizle_atolyeyi_durdurur(self):
        sunucu.CHAT = mock.Mock()
        sunucu.temizle()
        self.assertIn(("durdur",), sunucu.ATOLYE.cagrilar)

    def test_sse_eslesmemis_vekil_karakter(self):
        veri = sunucu.sse_veri({"type": "atolye_gunluk", "metin": "a\ud800b ğ"})
        self.assertTrue(veri.startswith(b"data: "))
        self.assertEqual(json.loads(veri[6:].decode("utf-8"))["metin"], "a\ud800b ğ")
        self.assertEqual(json.loads(sunucu.sse_veri({"m": "ğ"})[6:].decode("utf-8")), {"m": "ğ"})

    def test_json_yanit_vekil_karakter(self):
        p = self.proje_yap("P")
        try:
            (p / "app" / "src" / "a\ud800.kt").write_text("x")
        except (OSError, UnicodeError):
            self.skipTest("dosya sistemi vekil karakterli adı kabul etmiyor")
        kod, d = self.get("/api/atolye/proje?ad=P")
        self.assertEqual(kod, 200)


class SahteGradle(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sahte_gradle_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_kanca_apk_uretir_ve_durdur_bos(self):
        satirlar = []
        with mock.patch.dict(os.environ, {"ATOLYE_SAHTE_GRADLE": "1"}):
            d = atolye.Derleme(self.tmp, {}, satirlar.append)
            self.assertEqual(d._komut(), [sys.executable, str(atolye.APP_DIR / "tests" / "sahte_gradle.py")])
            with mock.patch.object(atolye.subprocess, "run") as run:
                d._gradle_durdur()
            run.assert_not_called()
            r = d.calistir(zaman_asimi=60)
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["apk"].endswith("app-debug.apk"))
        self.assertTrue((self.tmp / "app" / "build" / "outputs" / "apk" / "debug" / "app-debug.apk").is_file())
        self.assertTrue(any("BUILD SUCCESSFUL" in s for s in satirlar))

    def test_kanca_arac_durumu_hazir(self):
        with mock.patch.dict(os.environ, {"ATOLYE_SAHTE_GRADLE": "1", "ANDROID_HOME": str(self.tmp),
                                          "ANDROID_SDK_ROOT": "", "LOCALAPPDATA": str(self.tmp),
                                          "JAVA_HOME": str(self.tmp), "ProgramFiles": str(self.tmp)}), \
                mock.patch.object(atolye.shutil, "which", return_value=None):
            d = atolye.android_arac_durumu()
        self.assertTrue(d["hazir"])
        self.assertEqual(d["eksikler"], [])
        self.assertTrue(d["sahte"])

    def test_kanca_donmus_exede_yok_sayilir(self):
        with mock.patch.dict(os.environ, {"ATOLYE_SAHTE_GRADLE": "1"}), \
                mock.patch.object(atolye, "DONMUS", True):
            d = atolye.Derleme(self.tmp, {}, lambda s: None)
            self.assertTrue(d._komut()[0].endswith("gradlew.bat"))


class SonIncelemeSunucu(AtolyeTemel):
    def test_yeni_oserror_turkce_500(self):
        sunucu.ATOLYE.hata = FileNotFoundError(2, "The system cannot find the path specified", "sablonlar")
        kod, d = self.post("/api/atolye/yeni", {"tarif": "x"})
        self.assertEqual(kod, 500)
        self.assertIn("Proje klasörü", d["hata"])
        self.assertNotIn("Traceback", d["hata"])

    def test_yeni_baslatma_yolunda_oserror_turkce(self):
        sunucu.AJAN = BagliAjan(durum="durdu")
        sunucu.ATOLYE.hata = PermissionError(13, "Access is denied", "Projeler")
        with mock.patch.dict(os.environ, {"HS_SAHTE_ACP": "1"}):
            self.assertEqual(self.post("/api/atolye/yeni", {"tarif": "x"})[0], 200)
            e = self.olay_bekle("atolye_sonuc")
        self.assertIn("Proje klasörü", e["hata"])

    def test_takili_tur_409_ipucu(self):
        sunucu.AJAN.tur_suruyor = lambda: True
        sunucu.AJAN.atolye_turu_takili = lambda: True
        kod, d = self.post("/api/atolye/yeni", {"tarif": "x"})
        self.assertEqual(kod, 409)
        self.assertIn("Ajanı yeniden başlatın", d["hata"])
        sunucu.AJAN.atolye_turu_takili = lambda: False
        self.assertNotIn("yeniden başlatın", self.post("/api/atolye/yeni", {"tarif": "x"})[1]["hata"])

    def test_sablon_hazirla_sahte(self):
        kod, d = self.post("/api/atolye/sablon-hazirla")
        self.assertEqual((kod, d), (200, {"ok": True}))
        self.assertEqual(sunucu.ATOLYE.cagrilar, [("hazirla", self.tmp)])

    def test_sablon_hazirla_atolye_calisirken_409(self):
        sunucu.ATOLYE._calisiyor = True
        kod, d = self.post("/api/atolye/sablon-hazirla")
        self.assertEqual(kod, 409)
        self.assertIn("Atölye", d["hata"])
        sunucu.ATOLYE._calisiyor = False
        self.assertTrue(sunucu.ATOLYE_BASLAT_KILIDI.acquire(False))
        try:
            self.assertEqual(self.post("/api/atolye/sablon-hazirla")[0], 409)
        finally:
            sunucu.ATOLYE_BASLAT_KILIDI.release()
        self.assertEqual(sunucu.ATOLYE.cagrilar, [])

    def test_sablon_hazirla_arac_eksik_409(self):
        sunucu.ATOLYE.hata = atolye.AtolyeAracEksik(["JDK"])
        kod, d = self.post("/api/atolye/sablon-hazirla")
        self.assertEqual(kod, 409)
        self.assertEqual(d["eksikler"], ["JDK"])

    def test_arac_durumu_gradle_hazir_ve_hazirlik(self):
        with mock.patch.object(atolye, "gradle_onbellek_hazir", return_value=True):
            kod, d = self.get("/api/atolye/arac-durumu")
        self.assertEqual(kod, 200)
        self.assertIs(d["gradle_hazir"], True)
        self.assertEqual(d["hazirlik"], {"suruyor": False, "son": None})

    def test_guvenlik_sablon_hazirla(self):
        u = "/api/atolye/sablon-hazirla"
        self.assertEqual(self.istek("POST", u, ham=b"{}", basliklar={"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.istek("POST", u, {}, {"Origin": "http://evil.example"})[0], 403)
        self.assertEqual(sunucu.ATOLYE.cagrilar, [])


class SablonHazirlaGercek(tsa.SunucuTemel):
    """Gerçek Atolye + sahte Gradle ile /api/atolye/sablon-hazirla."""

    def test_hazirla_200_409_temizlik(self):
        ortam = {"ATOLYE_SAHTE_GRADLE": "1", "SAHTE_GRADLE_BEKLE": "0.3", "GRADLE_USER_HOME": str(self.tmp / "guh")}
        olaylar = sunucu.BUS.subscribe()
        self.addCleanup(sunucu.BUS.unsubscribe, olaylar)
        with mock.patch.dict(os.environ, ortam):
            gercek = atolye.Atolye(sunucu.AJAN, sunucu.BUS.publish)
            with mock.patch.object(sunucu, "ATOLYE", gercek):
                kod, d = self.post("/api/atolye/sablon-hazirla")
                self.assertEqual((kod, d), (200, {"ok": True}))
                kod, d = self.post("/api/atolye/sablon-hazirla")
                self.assertEqual(kod, 409)
                self.assertIn("hazırlanıyor", d["hata"])
                kod, d = self.post("/api/atolye/yeni", {"tarif": "x"})
                self.assertEqual(kod, 409)
                self.assertIn("hazırlanıyor", d["hata"])
                kod, a = self.get("/api/atolye/arac-durumu")
                self.assertTrue(a["hazirlik"]["suruyor"])
                self.assertIs(a["gradle_hazir"], False)
                son, satirlar = None, []
                bitis = time.time() + 30
                while time.time() < bitis and son is None:
                    try:
                        e = olaylar.get(timeout=0.2)
                    except queue.Empty:
                        continue
                    if e.get("type") == "atolye_hazirlik":
                        satirlar.append(e)
                        if e["durum"] in ("bitti", "hata", "durdu"):
                            son = e
                self.assertIsNotNone(son, satirlar)
                self.assertEqual(son["durum"], "bitti", son)
                self.assertTrue(satirlar[0]["soguk"])
                self.assertTrue(any("BUILD SUCCESSFUL" in (e.get("metin") or "") for e in satirlar))
                self.assertFalse((self.tmp / "Projeler" / ".hazirlik").exists())
                self.assertEqual(self.get("/api/atolye/projeler")[1]["projeler"], [])
                kod, a = self.get("/api/atolye/arac-durumu")
                self.assertEqual(a["hazirlik"]["son"]["durum"], "bitti")


class UctanUca(tsa.SunucuTemel):
    """Gerçek AjanYoneticisi + Atolye, sahte ACP ajanı ve sahte Gradle ile /yeni → APK."""

    def test_yeni_sahte_acp_ve_gradle_ile_apk(self):
        senaryo = {"prompt": [{"bildirim": {"update": {"sessionUpdate": "agent_message_chunk",
                                                       "content": {"type": "text", "text": "tamam"}}}}]}
        ortam = {"HS_SAHTE_ACP": "1", "ATOLYE_SAHTE_GRADLE": "1", "SAHTE_SENARYO": json.dumps(senaryo)}
        olaylar = sunucu.BUS.subscribe()
        self.addCleanup(sunucu.BUS.unsubscribe, olaylar)
        with mock.patch.dict(os.environ, ortam):
            gercek = ajan.AjanYoneticisi(sunucu.BUS.publish)
            sunucu.AJAN = gercek
            self.addCleanup(gercek.kapat)
            with mock.patch.object(sunucu, "ATOLYE", atolye.Atolye(gercek, sunucu.BUS.publish)):
                kod, d = self.post("/api/atolye/yeni", {"tarif": "Basit sayaç"})
                self.assertEqual(kod, 200, d)
                sonuc = None
                son = time.time() + 60
                while time.time() < son and sonuc is None:
                    try:
                        e = olaylar.get(timeout=0.2)
                    except queue.Empty:
                        continue
                    if e.get("type") == "atolye_sonuc":
                        sonuc = e
                self.assertIsNotNone(sonuc, "atolye_sonuc gelmedi")
                self.assertTrue(sonuc["ok"], sonuc)
                self.assertTrue(Path(sonuc["apk"]).is_file())
                self.assertTrue(str(Path(sonuc["apk"])).startswith(str(self.tmp / "Projeler")))
                kod, d = self.get("/api/atolye/proje?ad=" + sonuc["proje"])
                self.assertEqual(kod, 200)
                self.assertEqual(d["durum"]["asama"], "bitti")


if __name__ == "__main__":
    unittest.main()
