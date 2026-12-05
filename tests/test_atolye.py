import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import ajan
import atolye

SAHTE = str(Path(__file__).with_name("sahte_acp.py"))


class GuvenliAdTesti(unittest.TestCase):
    def test_guvenli_ad(self):
        self.assertEqual(atolye.guvenli_ad("Yapılacaklar Listesi!"), "YapilacaklarListesi")
        self.assertEqual(atolye.guvenli_ad(""), "Uygulama")
        self.assertEqual(atolye.guvenli_ad("!!!"), "Uygulama")
        self.assertEqual(atolye.guvenli_ad("Çağrı Şöğüt İ"), "CagriSogutI")
        self.assertEqual(len(atolye.guvenli_ad("a" * 60)), 40)


class SablonTesti(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dizin = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_sablon_kopyala_benzersiz(self):
        a = atolye.sablon_kopyala(self.dizin, "X", "Deneme")
        b = atolye.sablon_kopyala(self.dizin, "X", "Deneme")
        self.assertEqual(a.name, "X")
        self.assertEqual(b.name, "X_2")
        self.assertTrue((a / ".atolye").is_dir())

    def test_yer_tutucu_kalmaz(self):
        p = atolye.sablon_kopyala(self.dizin, "X", "Benim Uygulamam")
        self.assertTrue((p / "app/src/main/java/com/heretic/x/MainActivity.kt").is_file())
        for f in p.rglob("*"):
            if f.is_file() and f.suffix in (".kt", ".kts", ".xml", ".properties", ".bat", ".pro"):
                metin = f.read_text(encoding="utf-8")
                self.assertNotIn("__PAKET", metin, f)
                self.assertNotIn("__UYGULAMA_ADI__", metin, f)
        kt = (p / "app/src/main/java/com/heretic/x/MainActivity.kt").read_text(encoding="utf-8")
        self.assertIn("package com.heretic.x", kt)
        self.assertIn("Benim Uygulamam", (p / "app/src/main/res/values/strings.xml").read_text(encoding="utf-8"))
        self.assertTrue((p / "gradlew.bat").is_file())
        self.assertTrue((p / "gradle/wrapper/gradle-wrapper.jar").is_file())

    def test_uygulama_adi_xml_kacis(self):
        p = atolye.sablon_kopyala(self.dizin, "Y", 'A & B <"c">')
        s = (p / "app/src/main/res/values/strings.xml").read_text(encoding="utf-8")
        self.assertIn("A &amp; B &lt;", s)

    def test_projeler_dizini(self):
        d = atolye.projeler_dizini(self.dizin)
        self.assertEqual(d, self.dizin / "Projeler")
        self.assertTrue(d.is_dir())


class AracDurumuTesti(unittest.TestCase):
    ANAHTARLAR = {"jdk", "jdk_surum", "sdk", "platform", "build_tools", "adb", "hazir", "eksikler"}

    def test_arac_durumu_alanlari(self):
        d = atolye.android_arac_durumu()
        self.assertEqual(set(d), self.ANAHTARLAR)
        self.assertIsInstance(d["hazir"], bool)
        self.assertIsInstance(d["eksikler"], list)

    def test_sahte_ortamda_hazir_degil(self):
        with tempfile.TemporaryDirectory() as t:
            env = {"JAVA_HOME": t, "ANDROID_HOME": t, "ANDROID_SDK_ROOT": t,
                   "LOCALAPPDATA": t, "ProgramFiles": t, "PATH": t}
            with mock.patch.dict(os.environ, env, clear=True):
                d = atolye.android_arac_durumu()
        self.assertEqual(set(d), self.ANAHTARLAR)
        self.assertFalse(d["hazir"])
        self.assertTrue(d["eksikler"])
        self.assertIsNone(d["jdk"])
        self.assertIsNone(d["sdk"])


    def _sahte(self, kok, jdk_surum="25.0.4", platform="android-36"):
        jdk = Path(kok) / "jdk"
        (jdk / "bin").mkdir(parents=True)
        (jdk / "bin" / "java.exe").write_text("")
        (jdk / "release").write_text(f'JAVA_VERSION="{jdk_surum}"\n')
        sdk = Path(kok) / "sdk"
        (sdk / "platforms" / platform).mkdir(parents=True)
        (sdk / "build-tools" / "36.0.0").mkdir(parents=True)
        (sdk / "platform-tools").mkdir()
        (sdk / "platform-tools" / "adb.exe").write_text("")
        return {"JAVA_HOME": str(jdk), "ANDROID_HOME": str(sdk), "LOCALAPPDATA": str(kok),
                "ProgramFiles": str(kok), "PATH": str(kok)}

    def _durum(self, **kw):
        with tempfile.TemporaryDirectory() as t:
            env = self._sahte(t, **kw)
            with mock.patch.dict(os.environ, env, clear=True):
                return atolye.android_arac_durumu()

    def test_tam_sahte_ortam_hazir(self):
        d = self._durum()
        self.assertTrue(d["hazir"], d["eksikler"])

    def test_sablon_klasoru_yoksa_eksik(self):
        yok = Path(tempfile.gettempdir()) / "hs_olmayan_sablon_klasoru"
        with mock.patch.object(atolye, "SABLON_DIR", yok):
            d = self._durum()
            with mock.patch.dict(os.environ, {"ATOLYE_SAHTE_GRADLE": "1"}):
                d2 = atolye.android_arac_durumu()
        for x in (d, d2):
            self.assertFalse(x["hazir"])
            self.assertTrue(any("Atölye şablonu" in e and "sablonlar" in e for e in x["eksikler"]), x["eksikler"])

    def test_platform_36_sart(self):
        for p in ("android-35", "android-37"):
            d = self._durum(platform=p)
            self.assertFalse(d["hazir"])
            self.assertIn("Android Platform 36", d["eksikler"])

    def test_jdk_17_alti_hazir_degil(self):
        d = self._durum(jdk_surum="11.0.2")
        self.assertFalse(d["hazir"])
        self.assertTrue(any("JDK 17" in e for e in d["eksikler"]))
        self.assertTrue(self._durum(jdk_surum="17.0.1")["hazir"])
        self.assertFalse(self._durum(jdk_surum="1.8.0_372")["hazir"])


class IsimGuvenligiTesti(unittest.TestCase):
    def test_windows_ayrilmis_ad(self):
        for ad in ("CON", "nul", "COM1", "lpt9"):
            self.assertEqual(atolye.guvenli_ad(ad), ad + "_app")
        self.assertEqual(atolye.guvenli_ad("Console"), "Console")

    def test_paket_rakamla_baslar(self):
        with tempfile.TemporaryDirectory() as t:
            p = atolye.sablon_kopyala(Path(t), "123abc", "X")
            self.assertTrue((p / "app/src/main/java/com/heretic/a123abc/MainActivity.kt").is_file())
            self.assertIn("package com.heretic.a123abc",
                          (p / "app/src/main/java/com/heretic/a123abc/MainActivity.kt").read_text(encoding="utf-8"))

    def test_paket_anahtar_sozcuk(self):
        with tempfile.TemporaryDirectory() as t:
            for ad, seg in (("class", "classapp"), ("When", "whenapp"), ("NUL", "nulapp")):
                p = atolye.sablon_kopyala(Path(t), ad, "X")
                self.assertTrue((p / f"app/src/main/java/com/heretic/{seg}/MainActivity.kt").is_file(), ad)

    def test_klasor_dongusu_tukenir(self):
        with tempfile.TemporaryDirectory() as t:
            with mock.patch.object(atolye, "_benzersiz_klasor", return_value=Path(t) / "var"):
                with mock.patch.object(atolye.shutil, "copytree", side_effect=FileExistsError):
                    with self.assertRaises(RuntimeError):
                        atolye.sablon_kopyala(Path(t), "X", "X")


class LocalPropertiesTesti(unittest.TestCase):
    def test_ascii_disi_sdk_yolu_kacislanir(self):
        with tempfile.TemporaryDirectory() as t:
            sdk = Path(t) / "Şule" / "Sdk"
            (sdk / "platform-tools").mkdir(parents=True)
            with mock.patch.dict(os.environ, {"ANDROID_HOME": str(sdk)}):
                p = atolye.sablon_kopyala(Path(t) / "P", "X", "X")
            ham = (p / "local.properties").read_bytes()
            ham.decode("ascii")  # saf ASCII olmalı
            self.assertIn(b"\\u015eule", ham)


class DerlemeTesti(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.proje = Path(self.tmp.name)
        self.arac = {"jdk": None, "sdk": None, "adb": None}
        self.satirlar = []

    def tearDown(self):
        self.tmp.cleanup()

    def _gradlew(self, *satirlar):
        # derleme sonrası `gradlew --stop` temizliği hemen dönmeli
        metin = '@echo off\r\nif "%1"=="--stop" exit /b 0\r\n' + "\r\n".join(satirlar) + "\r\n"
        (self.proje / "gradlew.bat").write_bytes(metin.encode("ascii"))

    def _derleme(self):
        return atolye.Derleme(self.proje, self.arac, self.satirlar.append)

    def test_basarili_derleme(self):
        self._gradlew("echo basliyor",
                      r"mkdir app\build\outputs\apk\debug",
                      r"echo x> app\build\outputs\apk\debug\app-debug.apk",
                      "echo BUILD SUCCESSFUL", "exit /b 0")
        r = self._derleme().calistir(zaman_asimi=30)
        self.assertTrue(r["ok"])
        self.assertTrue(r["apk"].endswith("app-debug.apk"))
        self.assertTrue(Path(r["apk"]).is_file())
        self.assertIn("BUILD SUCCESSFUL", self.satirlar)
        self.assertFalse(r["iptal"] or r["zaman_asimi"])
        self.assertIn("BUILD SUCCESSFUL", r["cikti_son"])

    def test_hatali_derleme(self):
        self._gradlew("echo e: Unresolved reference: foo", "echo kotlin patladi 1>&2", "exit /b 1")
        r = self._derleme().calistir(zaman_asimi=30)
        self.assertFalse(r["ok"])
        self.assertIsNone(r["apk"])
        self.assertIn("Unresolved reference", r["cikti_son"])
        self.assertIn("kotlin patladi", r["cikti_son"])

    @staticmethod
    def _ping_var(boyut):
        """Komut satırında `-l <boyut>` geçen ping.exe sürecinin sayısı (benzersiz boyut = ayırt edici işaret)."""
        ps = ("(Get-CimInstance Win32_Process -Filter \"Name='PING.EXE'\" | "
              "Where-Object { $_.CommandLine -match '-l %d ' }  | Measure-Object).Count" % boyut)
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True,
                           creationflags=0x08000000, timeout=30)
        return int(r.stdout.strip() or 0)

    def test_ping_denetimi_canli_sureci_gorur(self):
        p = subprocess.Popen(["ping", "-n", "20", "-l", "1301", "127.0.0.1"], stdout=subprocess.DEVNULL,
                             creationflags=0x08000000)
        try:
            self.assertEqual(self._ping_var(1301), 1)
        finally:
            p.kill()
            p.wait()

    def test_zaman_asimi_sureci_kapatir(self):
        self._gradlew("echo basla", "ping -n 30 -l 1302 127.0.0.1 >nul", "echo bitti > bitti.txt")
        d = self._derleme()
        t0 = time.time()
        r = d.calistir(zaman_asimi=1)
        self.assertLess(time.time() - t0, 15)
        self.assertTrue(r["zaman_asimi"])
        self.assertFalse(r["ok"])
        self.assertIsNotNone(d._proc.poll())
        self.assertEqual(self._ping_var(1302), 0)  # torun süreç de ölmeli
        self.assertFalse((self.proje / "bitti.txt").exists())

    def test_durdur_iptal_eder(self):
        self._gradlew("echo basla", "ping -n 30 -l 1303 127.0.0.1 >nul", "echo bitti > bitti.txt")
        d = self._derleme()
        th = threading.Timer(1.0, d.durdur)
        th.start()
        r = d.calistir(zaman_asimi=60)
        th.join()
        self.assertTrue(r["iptal"])
        self.assertFalse(r["ok"])
        self.assertIsNotNone(d._proc.poll())
        self.assertEqual(self._ping_var(1303), 0)
        self.assertFalse((self.proje / "bitti.txt").exists())

    def test_durdur_bos_guvenli(self):
        self._derleme().durdur()

    def test_baslamadan_iptal(self):
        self._gradlew("echo basla > basladi.txt")
        d = self._derleme()
        d.durdur()
        t0 = time.time()
        r = d.calistir(zaman_asimi=30)
        self.assertLess(time.time() - t0, 5)
        self.assertTrue(r["iptal"])
        self.assertFalse(r["ok"])
        self.assertFalse((self.proje / "basladi.txt").exists())

    def test_yeniden_kullanim_reddedilir(self):
        self._gradlew("echo tamam")
        d = self._derleme()
        d.calistir(zaman_asimi=30)
        with self.assertRaises(RuntimeError):
            d.calistir(zaman_asimi=30)


class HataOzetiTesti(unittest.TestCase):
    KOTLIN = ("> Task :app:compileDebugKotlin FAILED\n"
              "e: file:///C:/p/app/src/main/java/com/heretic/x/MainActivity.kt:12:5 Unresolved reference: foo\n"
              "e: file:///C:/p/app/src/main/java/com/heretic/x/MainActivity.kt:12:5 Unresolved reference: foo\n"
              "gurultu satiri\n"
              "FAILURE: Build failed with an exception.\n"
              "* What went wrong:\n"
              "Execution failed for task ':app:compileDebugKotlin'.\n"
              "> Compilation error. See log for more details\n"
              "Caused by: org.gradle.api.GradleException: Compilation error\n")

    def test_icerik_ve_tekrar(self):
        o = atolye.hata_ozeti(self.KOTLIN)
        self.assertIn("MainActivity.kt:12:5 Unresolved reference: foo", o)
        self.assertEqual(o.count("Unresolved reference"), 1)
        self.assertIn("FAILURE: Build failed", o)
        self.assertIn("What went wrong", o)
        self.assertIn("Caused by", o)
        self.assertNotIn("gurultu", o)

    def test_agp_hatasi(self):
        o = atolye.hata_ozeti("noise\nerror: resource drawable/foo not found\n"
                              "app\\src\\main\\res\\values\\a.xml:3: AAPT: bad\nmore noise\n")
        self.assertIn("error: resource drawable/foo not found", o)
        self.assertIn("a.xml:3", o)
        self.assertNotIn("noise", o)

    def test_ag_adresi_satiri_eslesmez(self):
        o = atolye.hata_ozeti("baglandi 127.0.0.1:5555 tamam\nhost example.com:8080 acik\n"
                              "e: x/Main.kt:3:1 Hata\n")
        self.assertEqual(o, "e: x/Main.kt:3:1 Hata")

    def test_sinir(self):
        girdi = "\n".join(f"e: hata numara {i} " + "x" * 50 for i in range(200))
        self.assertLessEqual(len(atolye.hata_ozeti(girdi, sinir=500)), 500)
        self.assertEqual(atolye.hata_ozeti("", 100), "")


class JsonOkuTesti(unittest.TestCase):
    def test_derin_json_cokmez(self):
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "d.json"
            f.write_text("[" * 100000, encoding="utf-8")
            self.assertIsNone(atolye._json_oku(f))
            f.write_text('{"a":' * 100000, encoding="utf-8")
            self.assertIsNone(atolye._json_oku(f))


class AdbTesti(unittest.TestCase):
    def test_cihaz_ayristir(self):
        cikti = ("List of devices attached\n* daemon started successfully\n"
                 "R58M123\tdevice\nemulator-5554\toffline\nABC999\tunauthorized\n192.168.1.5:5555\tdevice\n\n")
        self.assertEqual(atolye._adb_cihaz_ayristir(cikti), ["R58M123", "192.168.1.5:5555"])

    def test_adb_yoksa_bos(self):
        self.assertEqual(atolye.adb_cihazlar({"adb": None}), [])
        self.assertEqual(atolye.adb_cihazlar({"adb": "C:/yok/adb.exe"}), [])
        self.assertFalse(atolye.adb_yukle({"adb": None}, "x.apk")["ok"])

    def test_adb_yukle_sahte_adb(self):
        with tempfile.TemporaryDirectory() as t:
            bat = Path(t) / "adb.bat"
            bat.write_bytes(b"@echo off\r\necho Performing Streamed Install\r\necho Success\r\nexit /b 0\r\n")
            r = atolye.adb_yukle({"adb": str(bat)}, "x.apk")
            self.assertTrue(r["ok"])
            self.assertIn("Success", r["cikti"])
            bat.write_bytes(b"@echo off\r\necho Failure [INSTALL_FAILED]\r\nexit /b 1\r\n")
            self.assertFalse(atolye.adb_yukle({"adb": str(bat)}, "x.apk")["ok"])

class PlanAyristirTesti(unittest.TestCase):
    PLAN = {"ad": "Sayac", "paket": "com.heretic.sayac",
            "adimlar": [{"baslik": "Arayuz", "aciklama": "butonlar", "dosyalar": ["a.kt"]},
                        {"baslik": "Tema", "aciklama": "koyu", "dosyalar": []}]}

    def test_duz_json(self):
        p = atolye.plan_ayristir(json.dumps(self.PLAN))
        self.assertEqual(p["ad"], "Sayac")
        self.assertEqual(p["paket"], "com.heretic.sayac")
        self.assertEqual([a["baslik"] for a in p["adimlar"]], ["Arayuz", "Tema"])
        self.assertEqual(p["adimlar"][0]["dosyalar"], ["a.kt"])

    def test_aciklama_ve_kod_blogu(self):
        metin = "Tamam, plan {şöyle}:\n```json\n" + json.dumps(self.PLAN, indent=2) + "\n```\nBaşka bir şey?"
        p = atolye.plan_ayristir(metin)
        self.assertIsNotNone(p)
        self.assertEqual(len(p["adimlar"]), 2)

    def test_bozuk(self):
        self.assertIsNone(atolye.plan_ayristir("bu bir plan değil"))
        self.assertIsNone(atolye.plan_ayristir('{"ad": "x", "adimlar": [}'))
        self.assertIsNone(atolye.plan_ayristir('{"ad": "x", "adimlar": []}'))
        self.assertIsNone(atolye.plan_ayristir('{"ad": "x"}'))
        self.assertIsNone(atolye.plan_ayristir(""))
        self.assertIsNone(atolye.plan_ayristir(None))

    def test_eksik_alanlar_tamamlanir(self):
        p = atolye.plan_ayristir('{"ad": "x", "adimlar": [{"baslik": "b"}, {"aciklama": "basliksiz"}, 5]}')
        self.assertEqual(p["adimlar"], [{"baslik": "b", "aciklama": "", "dosyalar": []}])

    def test_derin_ic_ice_json(self):
        for metin in ("[" * 100000, '{"a":' * 100000, '{"adimlar": ' + "[" * 100000):
            self.assertIsNone(atolye.plan_ayristir(metin))

    def test_baslik_siniri(self):
        p = atolye.plan_ayristir(json.dumps({"ad": "x", "adimlar": [{"baslik": "b" * 1000}]}))
        self.assertEqual(len(p["adimlar"][0]["baslik"]), 200)

    def test_adim_siniri(self):
        plan = {"ad": "x", "adimlar": [{"baslik": f"a{i}", "aciklama": "", "dosyalar": []} for i in range(12)]}
        p = atolye.plan_ayristir(json.dumps(plan))
        self.assertEqual(len(p["adimlar"]), 8)
        self.assertEqual(p["adimlar"][-1]["baslik"], "a7")


def u(metin):
    return {"bildirim": {"update": {"sessionUpdate": "agent_message_chunk",
                                    "content": {"type": "text", "text": metin}}}}


def ping_sayisi(boyut):
    return DerlemeTesti._ping_var(boyut)


HATA_SATIRI = "e: file:///C:/x/app/src/main/java/com/heretic/x/MainActivity.kt:12:5 Unresolved reference: foo"
BASARI = [r"if not exist app\build\outputs\apk\debug mkdir app\build\outputs\apk\debug",
          r"echo apkapkapk> app\build\outputs\apk\debug\app-debug.apk",
          "echo BUILD SUCCESSFUL", "exit /b 0"]
HATA = ["echo > Task :app:compileDebugKotlin FAILED", "echo " + HATA_SATIRI,
        "echo FAILURE: Build failed with an exception.", "exit /b 1"]


class AtolyeAkisTesti(unittest.TestCase):
    PLAN = {"ad": "Sayac", "adimlar": [
        {"baslik": "Arayuz", "aciklama": "arti eksi butonlari",
         "dosyalar": ["app/src/main/java/com/heretic/sayac/MainActivity.kt"]},
        {"baslik": "Tema", "aciklama": "koyu tema", "dosyalar": ["app/src/main/res/values/strings.xml"]}]}

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="atolye_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        eski_kural = ajan.AjanYoneticisi.KURALLAR_YOLU
        ajan.AjanYoneticisi.KURALLAR_YOLU = self.tmp / "ajan-kurallar.json"
        self.addCleanup(setattr, ajan.AjanYoneticisi, "KURALLAR_YOLU", eski_kural)
        eski_env = os.environ.get("SAHTE_SENARYO")
        self.addCleanup(lambda: os.environ.__setitem__("SAHTE_SENARYO", eski_env) if eski_env is not None
                        else os.environ.pop("SAHTE_SENARYO", None))
        self.kilit = threading.Lock()
        self.olaylar = []
        self.istemler = []
        self.y = ajan.AjanYoneticisi(lambda o: None)
        self.addCleanup(self.y.kapat)
        gercek = self.y.atolye_istem

        def kayitli(sid, metin, *a, **k):
            with self.kilit:
                self.istemler.append(metin)
            return gercek(sid, metin, *a, **k)
        self.y.atolye_istem = kayitli
        self.a = atolye.Atolye(self.y, self._yayinla)
        self.addCleanup(self._kapat)
        self.arac = {"jdk": None, "sdk": None, "adb": None, "hazir": True, "eksikler": []}
        p = mock.patch.object(atolye, "android_arac_durumu", side_effect=lambda: dict(self.arac))
        p.start()
        self.addCleanup(p.stop)
        self.bat = self.tmp / "sahte_gradlew.bat"
        self.gradlew(*BASARI)
        for ad, deger in (("_komut", lambda d: [str(self.bat)]), ("_gradle_durdur", lambda d: None)):
            p = mock.patch.object(atolye.Derleme, ad, deger)
            p.start()
            self.addCleanup(p.stop)

    def _kapat(self):
        self.a.durdur()
        self.bekle(lambda: not self.a.calisiyor(), 30)

    def _yayinla(self, o):
        with self.kilit:
            self.olaylar.append(o)

    def bul(self, tur):
        with self.kilit:
            return [o for o in self.olaylar if o.get("type") == tur]

    @staticmethod
    def bekle(kosul, sn=30):
        son = time.time() + sn
        while time.time() < son:
            if kosul():
                return True
            time.sleep(0.02)
        return False

    def gradlew(self, *satirlar):
        self.bat.write_bytes(("@echo off\r\n" + "\r\n".join(satirlar) + "\r\n").encode("ascii"))

    def baslat(self, promptlar):
        os.environ["SAHTE_SENARYO"] = json.dumps({"promptlar": promptlar})
        self.y.baslat(self.tmp, "http://127.0.0.1:1", "m", 4096, komut=[sys.executable, SAHTE])

    def plan_cevabi(self, plan=None):
        return [u("Plan hazır:\n```json\n"), u(json.dumps(plan or self.PLAN)), u("\n```\n")]

    def calistir(self, tarif="Sayac", sn=60):
        ad = self.a.yeni(self.tmp, tarif, False)
        self.assertTrue(self.bekle(lambda: not self.a.calisiyor(), sn), self.a.durum())
        return ad, self.tmp / "Projeler" / ad

    def test_basarili_akis(self):
        self.baslat([self.plan_cevabi(), [u("adim tamam")]])
        ad, proje = self.calistir()
        d = self.a.durum()
        self.assertEqual(d["asama"], "bitti", d)
        self.assertEqual(d["yuzde"], 100)
        self.assertEqual(d["proje"], ad)
        self.assertEqual(d["adim_sayisi"], 2)
        self.assertEqual(d["deneme"], 1)
        self.assertTrue(d["apk"].endswith("app-debug.apk"))
        self.assertIsNone(d["hata"])
        self.assertEqual(len(self.istemler), 3)   # plan + 2 kod
        sonuc = self.bul("atolye_sonuc")
        self.assertEqual(len(sonuc), 1)
        self.assertTrue(sonuc[0]["ok"])
        self.assertEqual(sonuc[0]["boyut"], Path(d["apk"]).stat().st_size)
        self.assertGreater(sonuc[0]["boyut"], 0)
        dj = json.loads((proje / ".atolye" / "durum.json").read_text(encoding="utf-8"))
        self.assertEqual(dj["asama"], "bitti")
        self.assertEqual(dj["apk"], d["apk"])
        self.assertTrue(all(s["durum"] == "bitti" for s in d["asamalar"]), d["asamalar"])
        self.assertEqual([s["ad"] for s in d["asamalar"]], ["plan", "kod:1", "kod:2", "derleme:1"])
        yuzdeler = [o["durum"]["yuzde"] for o in self.bul("atolye_durum")]
        self.assertEqual(yuzdeler, sorted(yuzdeler))
        self.assertNotIn(100, yuzdeler[:-1])
        self.assertTrue(any(o["asama"] == "derleme" for o in self.bul("atolye_asama")))
        self.assertTrue(any(o["kaynak"] == "ajan" and "adim tamam" in o["metin"] for o in self.bul("atolye_gunluk")))
        self.assertTrue(any(o["kaynak"] == "derleme" and "BUILD SUCCESSFUL" in o["metin"]
                            for o in self.bul("atolye_gunluk")))
        self.assertEqual(self.y._atolye, {})   # bütün oturumlar kapandı
        # kodlayıcı istemi kuralları ve paket adını içerir
        kod = self.istemler[1]
        self.assertIn("Only edit files inside this project", kod)
        self.assertIn("do not run shell commands", kod)
        self.assertIn("com.heretic.", kod)
        self.assertIn("arti eksi butonlari", kod)
        self.assertIn("Tema", kod)   # plan özeti
        self.assertIn("class MainActivity", kod)   # ilgili dosyanın içeriği
        self.assertTrue((proje / ".atolye" / "gunluk.txt").is_file())

    def test_ilk_derleme_hatali_ikinci_basarili(self):
        sayac = self.tmp / "sayac.txt"
        self.gradlew(f'if exist "{sayac}" goto ok', f'echo 1> "{sayac}"', *HATA, ":ok", *BASARI)
        self.baslat([self.plan_cevabi(), [u("tamam")]])
        self.calistir()
        d = self.a.durum()
        self.assertEqual(d["asama"], "bitti", d)
        self.assertEqual(d["deneme"], 2)
        self.assertEqual(len(self.istemler), 4)   # plan + 2 kod + 1 düzeltme
        self.assertIn("Unresolved reference: foo", self.istemler[3])
        self.assertIn("MainActivity.kt:12:5", self.istemler[3])
        self.assertEqual([s["ad"] for s in d["asamalar"]][-3:], ["derleme:1", "duzeltme:1", "derleme:2"])
        self.assertEqual(d["asamalar"][-3]["durum"], "hata")
        yuzdeler = [o["durum"]["yuzde"] for o in self.bul("atolye_durum")]
        self.assertEqual(yuzdeler, sorted(yuzdeler))
        self.assertEqual(yuzdeler[-1], 100)

    def test_hep_hatali_bes_denemede_biter(self):
        self.gradlew(*HATA)
        self.baslat([self.plan_cevabi(), [u("tamam")]])
        self.calistir(sn=90)
        d = self.a.durum()
        self.assertEqual(d["asama"], "hata", d)
        self.assertEqual(d["deneme"], 5)
        self.assertLess(d["yuzde"], 100)
        self.assertIn("Unresolved reference", d["hata"])
        self.assertEqual(len(self.istemler), 3 + 4)   # 4 düzeltme turu
        self.assertEqual(sum(1 for s in d["asamalar"] if s["ad"].startswith("derleme")), 5)
        sonuc = self.bul("atolye_sonuc")
        self.assertEqual(len(sonuc), 1)
        self.assertFalse(sonuc[0]["ok"])
        yuzdeler = [o["durum"]["yuzde"] for o in self.bul("atolye_durum")]
        self.assertEqual(yuzdeler, sorted(yuzdeler))
        self.assertEqual(self.y._atolye, {})

    def test_durdur_derleme_sirasinda(self):
        self.gradlew("echo basla", "ping -n 30 -l 1311 127.0.0.1 >nul", "echo bitti")
        self.baslat([self.plan_cevabi(), [u("tamam")]])
        self.a.yeni(self.tmp, "sayaç", False)
        self.assertTrue(self.bekle(lambda: self.a.durum()["asama"] == "derleme"))
        self.assertTrue(self.bekle(lambda: ping_sayisi(1311) == 1, 15))
        t0 = time.time()
        self.a.durdur()
        self.assertTrue(self.bekle(lambda: not self.a.calisiyor(), 20))
        self.assertLess(time.time() - t0, 20)
        d = self.a.durum()
        self.assertEqual(d["asama"], "durdu", d)
        self.assertIsNone(d["apk"])
        self.assertEqual(ping_sayisi(1311), 0)
        self.assertEqual(self.y._atolye, {})

    def test_durdur_ajan_turu_sirasinda(self):
        self.baslat([[{"iptal_bekle": True}]])
        self.a.yeni(self.tmp, "sayaç", False)
        self.assertTrue(self.bekle(lambda: self.a.durum()["asama"] == "plan" and self.y.tur_suruyor()))
        self.a.durdur()
        self.assertTrue(self.bekle(lambda: not self.a.calisiyor(), 20))
        self.assertEqual(self.a.durum()["asama"], "durdu")
        self.assertEqual(self.y._atolye, {})
        self.assertFalse(self.y.tur_suruyor())

    def test_json_uretmeyen_planlayici_tek_adim(self):
        self.baslat([[u("Sorry, I can't produce JSON.")]])
        self.calistir()
        d = self.a.durum()
        self.assertEqual(d["asama"], "bitti", d)
        self.assertEqual(d["adim_sayisi"], 1)
        self.assertEqual(len(self.istemler), 3)   # plan + JSON tekrarı + 1 kod
        self.assertIn("JSON", self.istemler[1])

    def test_ikinci_istekte_json(self):
        self.baslat([[u("hmm")], self.plan_cevabi(), [u("tamam")]])
        self.calistir()
        self.assertEqual(self.a.durum()["adim_sayisi"], 2)
        self.assertEqual(len(self.istemler), 4)

    def test_calisirken_ikinci_yeni_reddedilir(self):
        self.baslat([[{"iptal_bekle": True}]])
        self.a.yeni(self.tmp, "sayaç", False)
        self.assertTrue(self.a.calisiyor())
        with self.assertRaisesRegex(RuntimeError, "Atölye çalışıyor"):
            self.a.yeni(self.tmp, "başka", False)
        with self.assertRaisesRegex(RuntimeError, "Atölye çalışıyor"):
            self.a.istek(self.tmp, "x", "y", False)

    def test_ajan_bagli_degil(self):
        self.calistir()
        d = self.a.durum()
        self.assertEqual(d["asama"], "hata")
        self.assertIn("Ajan", d["hata"])
        self.assertFalse(self.bul("atolye_sonuc")[0]["ok"])

    def test_araclar_eksik(self):
        self.arac.update(hazir=False, eksikler=["JDK", "Android SDK"])
        self.baslat([self.plan_cevabi()])
        with self.assertRaises(atolye.AtolyeAracEksik) as cm:
            self.a.yeni(self.tmp, "Sayac", False)
        self.assertIn("JDK", str(cm.exception))
        self.assertIn("Android SDK", str(cm.exception))
        self.assertEqual(cm.exception.eksikler, ["JDK", "Android SDK"])
        self.assertIsInstance(cm.exception, RuntimeError)
        self.assertFalse(self.a.calisiyor())
        self.assertFalse((self.tmp / "Projeler" / "Sayac").exists())
        proje = atolye.sablon_kopyala(atolye.projeler_dizini(self.tmp), "Mevcut", "Mevcut")
        with self.assertRaises(atolye.AtolyeAracEksik):
            self.a.istek(self.tmp, proje.name, "x", False)
        self.assertFalse(self.a.calisiyor())
        self.assertEqual(self.istemler, [])

    def test_araclar_akista_eksik_cikarsa_hata(self):
        sayac = [0]

        def durum():
            sayac[0] += 1
            return dict(self.arac, hazir=sayac[0] == 1, eksikler=[] if sayac[0] == 1 else ["JDK"])
        self.baslat([self.plan_cevabi()])
        with mock.patch.object(atolye, "android_arac_durumu", side_effect=durum):
            self.calistir()
        d = self.a.durum()
        self.assertEqual(d["asama"], "hata")
        self.assertIn("JDK", d["hata"])

    def _terminal_ve_yeniden(self):
        self.assertIn(self.a.durum()["asama"], ("bitti", "hata", "durdu"))
        self.assertEqual(len(self.bul("atolye_sonuc")), 1)
        self.assertFalse(self.a.calisiyor())
        self.gradlew(*BASARI)
        ad = self.a.yeni(self.tmp, "Ikinci", False)   # sonraki yeni kabul edilir
        self.assertTrue(self.bekle(lambda: not self.a.calisiyor()))
        self.assertTrue(ad)

    def test_yalniz_vekil_karakter(self):
        vekil, vekil2 = chr(0xD800), chr(0xDFFF)
        plan = dict(self.PLAN, ad="X" + vekil + "Y")
        self.baslat([[u(vekil + " plan:\n```json\n" + json.dumps(plan) + "\n```")], [u("tamam " + vekil2)]])
        self.calistir(tarif="Sayac " + vekil + " uygulamasi")
        self.assertEqual(self.a.durum()["asama"], "bitti", self.a.durum())
        dj = json.loads((self.tmp / "Projeler" / "SayacUygulamasi" / ".atolye" / "durum.json")
                        .read_text(encoding="utf-8"))
        self.assertEqual(dj["asama"], "bitti")
        self._terminal_ve_yeniden()

    def test_temizlik_hatasi_akisi_kilitlemez(self):
        self.baslat([self.plan_cevabi(), [u("tamam")]])
        with mock.patch.object(atolye.Atolye, "_kaydet", side_effect=UnicodeEncodeError("utf-8", "x", 0, 1, "bad")):
            ad = self.a.yeni(self.tmp, "Sayac", False)
            self.assertTrue(self.bekle(lambda: not self.a.calisiyor()))
        self.assertTrue(ad)
        self._terminal_ve_yeniden()

    def test_gunluk_yayini_hatasi_akisi_kilitlemez(self):
        self.baslat([self.plan_cevabi(), [u("tamam")]])
        with mock.patch.object(atolye.Atolye, "_gunluk_bosalt", side_effect=RuntimeError("bozuk")):
            self.calistir()
        self._terminal_ve_yeniden()

    def test_duzeltme_sirasinda_durdur(self):
        self.gradlew(*HATA)
        self.baslat([self.plan_cevabi(), [u("tamam")], [u("tamam")], [{"iptal_bekle": True}]])
        self.a.yeni(self.tmp, "Sayac", False)
        self.assertTrue(self.bekle(lambda: self.a.durum()["asama"] == "duzeltme" and self.y.tur_suruyor()))
        self.a.durdur()
        self.assertTrue(self.bekle(lambda: not self.a.calisiyor(), 20))
        d = {s["ad"]: s["durum"] for s in self.a.durum()["asamalar"]}
        self.assertEqual(self.a.durum()["asama"], "durdu")
        self.assertEqual(d["duzeltme:1"], "durdu")
        self.assertEqual(d["derleme:2"], "atlandi")
        self.assertNotIn("bekliyor", d.values())

    def test_son_durum_yayini_calisirken(self):
        gorulen = []
        eski = self.a._yayinla_cb

        def yay(o):
            if o.get("type") in ("atolye_durum", "atolye_sonuc"):
                gorulen.append((o["type"], o.get("durum", {}).get("asama"), self.a.calisiyor()))
            eski(o)
        self.a._yayinla_cb = yay
        self.baslat([self.plan_cevabi(), [u("tamam")]])
        self.calistir()
        son_durum = [g for g in gorulen if g[0] == "atolye_durum"][-1]
        self.assertEqual(son_durum[1], "bitti")
        self.assertTrue(son_durum[2])   # son anlık görüntü _calisiyor temizlenmeden önce
        self.assertEqual(gorulen[-1][0], "atolye_sonuc")

    def test_istek_mevcut_projede(self):
        proje = atolye.sablon_kopyala(atolye.projeler_dizini(self.tmp), "Mevcut", "Mevcut")
        (proje / "buyuk.txt").write_text("B" * 50000, encoding="utf-8")
        (self.tmp / "gizli.txt").write_text("GIZLI_ICERIK", encoding="utf-8")
        plan = {"ad": "Mevcut", "adimlar": [{"baslik": "Renk", "aciklama": "mavi yap",
                                             "dosyalar": ["buyuk.txt", "../../gizli.txt", str(self.tmp / "gizli.txt"),
                                                          "app/src/main/java/com/heretic/mevcut/MainActivity.kt"]}]}
        self.baslat([self.plan_cevabi(plan), [u("tamam")]])
        self.a.istek(self.tmp, "Mevcut", "Sayıyı mavi yap", False)
        self.assertTrue(self.bekle(lambda: not self.a.calisiyor()))
        d = self.a.durum()
        self.assertEqual(d["asama"], "bitti", d)
        self.assertEqual(d["proje"], "Mevcut")
        self.assertIn("Sayıyı mavi yap", self.istemler[0])
        self.assertIn("MainActivity.kt", self.istemler[0])   # dosya listesi
        for i in self.istemler:
            self.assertLessEqual(len(i), 12000)
        self.assertIn("BBBB", self.istemler[1])
        self.assertNotIn("GIZLI_ICERIK", self.istemler[1])
        self.assertFalse((self.tmp / "Projeler" / "Mevcut_2").exists())

    def test_istek_gecersiz_proje(self):
        for ad in ("..\\x", "../x", "", "yok"):
            with self.assertRaises(ValueError):
                self.a.istek(self.tmp, ad, "x", False)

    def test_derleme_gunlugu_birlestirilir(self):
        self.gradlew("for /L %%i in (1,1,300) do echo satir %%i", *BASARI)
        self.baslat([self.plan_cevabi(), [u("tamam")]])
        self.calistir()
        self.assertEqual(self.a.durum()["asama"], "bitti")
        derleme = [o["metin"] for o in self.bul("atolye_gunluk") if o["kaynak"] == "derleme"]
        birlesik = "\n".join(derleme)
        self.assertIn("satir 1\n", birlesik)
        self.assertIn("satir 300", birlesik)
        sure = [s["sure"] for s in self.a.durum()["asamalar"] if s["ad"] == "derleme:1"][0]
        self.assertLessEqual(len(derleme), int(sure * 10) + 3)
        self.assertLess(len(derleme), 300)

    def test_projeler_listesi(self):
        self.assertEqual(self.a.projeler(self.tmp), [])
        pd = atolye.projeler_dizini(self.tmp)
        for ad, zaman in (("Eski", 100), ("Yeni", 200)):
            (pd / ad / ".atolye").mkdir(parents=True)
            (pd / ad / ".atolye" / "durum.json").write_text(
                json.dumps({"asama": "bitti", "guncelleme": zaman, "apk": None}), encoding="utf-8")
        (pd / "Bozuk" / ".atolye").mkdir(parents=True)
        (pd / "Bozuk" / ".atolye" / "durum.json").write_text("{bozuk", encoding="utf-8")
        (pd / "Ciplak").mkdir()
        (pd / "dosya.txt").write_text("x")
        liste = self.a.projeler(self.tmp)
        adlar = [p["ad"] for p in liste]
        self.assertEqual(set(adlar), {"Eski", "Yeni", "Bozuk", "Ciplak"})
        self.assertLess(adlar.index("Yeni"), adlar.index("Eski"))
        bozuk = [p for p in liste if p["ad"] == "Bozuk"][0]
        self.assertEqual(bozuk["asama"], "bilinmiyor")

    def test_duzeltici_hatali_dosyanin_icerigini_alir(self):
        sayac = self.tmp / "sayac.txt"
        self.gradlew(f'if exist "{sayac}" goto ok', f'echo 1> "{sayac}"',
                     "echo e: file:///%CD:\=/%/app/src/main/java/com/heretic/sayac/MainActivity.kt:3:1 Hata",
                     "exit /b 1", ":ok", *BASARI)
        self.baslat([self.plan_cevabi(), [u("tamam")]])
        self.calistir()
        self.assertEqual(self.a.durum()["asama"], "bitti")
        self.assertIn("--- app/src/main/java/com/heretic/sayac/MainActivity.kt ---", self.istemler[3])
        self.assertIn("class MainActivity", self.istemler[3])

    def test_hata_dosyasi_yolu_cozulur(self):
        proje = self.tmp / "My Proje"
        (proje / "app").mkdir(parents=True)
        uri = "file:///" + str(proje).replace("\\", "/").replace(" ", "%20") + "/app/A.kt"
        bulunan = [m.group(1) for m in atolye._HATA_DOSYA.finditer(f"e: {uri}:3:1 Hata")]
        self.assertEqual([atolye.Atolye._proje_ici(proje, atolye._hata_yolu(b)) for b in bulunan], ["app/A.kt"])

    def test_sohbet_turu_surerken_reddedilir(self):
        with mock.patch.object(self.y, "tur_suruyor", return_value=True):
            with self.assertRaisesRegex(RuntimeError, "Ajan"):
                self.a.yeni(self.tmp, "sayaç", False)
        self.assertFalse(self.a.calisiyor())
        self.assertFalse((self.tmp / "Projeler" / "sayac").exists())

    def test_durum_ic_alan_sizdirmaz(self):
        self.baslat([[{"iptal_bekle": True}]])
        self.a.yeni(self.tmp, "sayaç", False)
        self.assertTrue(self.bekle(lambda: self.a.durum()["asama"] == "plan"))
        d = self.a.durum()
        self.assertTrue(all(set(s) <= {"ad", "durum", "sure", "baslik"} for s in d["asamalar"]), d["asamalar"])
        self.assertGreater(d["kalan_sn"], 0)

    # ---- son inceleme düzeltmeleri ----
    def sicak_onbellek(self, sicak=True):
        guh = self.tmp / "guh"
        if sicak:
            h = guh / "wrapper" / "dists" / atolye.wrapper_dagitimi()[0] / "abc123"
            (h / ("gradle-" + atolye.wrapper_dagitimi()[1])).mkdir(parents=True)
            (h / (atolye.wrapper_dagitimi()[0] + ".zip.ok")).write_text("")
        else:
            guh.mkdir(exist_ok=True)
        p = mock.patch.dict(os.environ, {"GRADLE_USER_HOME": str(guh)})
        p.start()
        self.addCleanup(p.stop)

    def test_altyapi_hatasi_duzeltici_calismaz(self):
        self.sicak_onbellek()
        self.gradlew("echo FAILURE: Build failed with an exception.",
                     "echo Could not resolve com.android.tools.build:gradle:9.5.3.", "exit /b 1")
        self.baslat([self.plan_cevabi(), [u("tamam")]])
        self.calistir()
        d = self.a.durum()
        self.assertEqual(d["asama"], "hata", d)
        self.assertEqual(len(self.istemler), 3)   # plan + 2 kod, düzeltici yok
        self.assertIn("internet", d["hata"])
        self.assertFalse(any(s["ad"].startswith("duzeltme") for s in d["asamalar"]))

    def test_ag_imzalari_altyapi_sayilir(self):
        for metin in ("java.net.UnknownHostException: services.gradle.org", "Could not GET 'https://x'",
                      "PKIX path building failed", "Connection refused: connect", "Read timed out",
                      'Exception in thread "main" java.net.ConnectException',
                      "Could not resolve com.android.tools.build:gradle:9.5.3."):
            self.assertTrue(atolye.altyapi_hatasi_mi(metin), metin)
        for metin in ("e: MainActivity.kt:3:1 Unresolved reference: foo",
                      "Could not resolve all files for configuration ':app:debugRuntimeClasspath'.\n"
                      "   > Could not find com.olmayan:kutuphane:1.0."):
            self.assertFalse(atolye.altyapi_hatasi_mi(metin), metin)

    def test_kod_hatasindaki_ag_adlari_altyapi_sayilmaz(self):
        kt = "e: file:///C:/P/app/src/main/java/com/heretic/x/MainActivity.kt"
        for metin in (f"{kt}:42:18 Unresolved reference 'UnknownHostException'.\n"
                      "> Task :app:compileDebugKotlin FAILED\nFAILURE: Build failed with an exception.",
                      f"{kt}:7:8 Unresolved reference 'SSLHandshakeException'.\n"
                      "> Task :app:compileDebugKotlin FAILED",
                      "> Task :app:compileDebugJavaWithJavac FAILED\nConnection refused in a string literal",
                      "Could not resolve androidx.foo:bar:2.0.\n> No matching variant of androidx.foo:bar:2.0 was found.",
                      "Could not resolve com.x:y:1.0.\n  Dependency requires at least JVM runtime version 21.",
                      "Could not resolve all files\n  > Dependency 'androidx.core:core:1.17.0' requires 'compileSdk'"
                      " to be set to 36 or higher (minCompileSdk)"):
            self.assertFalse(atolye.altyapi_hatasi_mi(metin), metin)
        for metin in ("> Could not GET 'https://dl.google.com/dl/android/maven2/x.pom'.\n"
                      "   > java.net.UnknownHostException: dl.google.com",
                      "javax.net.ssl.SSLHandshakeException: PKIX path building failed",
                      "java.net.ConnectException: Connection refused"):
            self.assertTrue(atolye.altyapi_hatasi_mi(metin), metin)

    def test_kod_hatasi_duzelticiye_gider(self):
        self.sicak_onbellek()
        sayac = self.tmp / "sayac.txt"
        self.gradlew(f'if exist "{sayac}" goto ok', f'echo 1> "{sayac}"',
                     "echo " + HATA_SATIRI.replace("Unresolved reference: foo", "Unresolved reference 'UnknownHostException'."),
                     "echo > Task :app:compileDebugKotlin FAILED", "exit /b 1", ":ok", *BASARI)
        self.baslat([self.plan_cevabi(), [u("tamam")]])
        self.calistir()
        self.assertEqual(self.a.durum()["asama"], "bitti", self.a.durum())
        self.assertEqual(len(self.istemler), 4)   # düzeltici çalıştı

    def test_zaman_asimi_duzeltici_calismaz(self):
        self.sicak_onbellek()
        self.a.DERLEME_ZAMAN_ASIMI = 1
        self.gradlew("echo basla", "ping -n 20 -l 1313 127.0.0.1 >nul", "exit /b 0")
        self.baslat([self.plan_cevabi(), [u("tamam")]])
        self.calistir()
        d = self.a.durum()
        self.assertEqual(d["asama"], "hata", d)
        self.assertEqual(len(self.istemler), 3)
        self.assertIn("bitmedi", d["hata"])
        self.assertTrue(self.bekle(lambda: ping_sayisi(1313) == 0, 10))

    def test_soguk_onbellek_uzun_sure_ve_gunluk(self):
        self.sicak_onbellek(False)
        self.assertFalse(atolye.gradle_onbellek_hazir())
        sureler = []
        gercek = atolye.Derleme.calistir

        def kayit(d, zaman_asimi=900):
            sureler.append(zaman_asimi)
            return gercek(d, zaman_asimi=zaman_asimi)
        self.baslat([self.plan_cevabi(), [u("tamam")]])
        with mock.patch.object(atolye.Derleme, "calistir", kayit):
            self.calistir()
        self.assertEqual(self.a.durum()["asama"], "bitti", self.a.durum())
        self.assertEqual(sureler, [self.a.DERLEME_ZAMAN_ASIMI_SOGUK])
        self.assertEqual(self.a.DERLEME_ZAMAN_ASIMI_SOGUK, 1800)
        self.assertTrue(any(o["kaynak"] == "derleme" and "İlk derleme" in o["metin"] and "MB" in o["metin"]
                            for o in self.bul("atolye_gunluk")))

    def test_soguk_onbellek_eta_600(self):
        self.a._son_derleme_sn = None
        with self.a._kilit:
            self.a._soguk = True
            self.a._d["asama"] = "derleme"
            self.a._asama_bas = time.time()
            self.assertGreater(self.a._kalan(), 590)
            self.a._soguk = False
            self.assertLessEqual(self.a._kalan(), 120)

    def test_gradle_onbellek_hazir(self):
        self.sicak_onbellek(True)
        self.assertTrue(atolye.gradle_onbellek_hazir())
        self.assertEqual(atolye.wrapper_dagitimi(), ("gradle-9.6.0-bin", "9.6.0"))

    def test_sicak_onbellekte_normal_sure(self):
        self.sicak_onbellek(True)
        self.baslat([self.plan_cevabi(), [u("tamam")]])
        self.calistir()
        self.assertFalse(any("İlk derleme" in o["metin"] for o in self.bul("atolye_gunluk")))

    def test_plan_adi_uygulama_adi_olur(self):
        self.baslat([self.plan_cevabi(dict(self.PLAN, ad="Sayaç & Co: Pro Max Ultra Uygulamasının Adı.")),
                     [u("tamam")]])
        ad, proje = self.calistir(tarif="basit bir sayaç uygulaması: artı ve eksi")
        s = (proje / "app/src/main/res/values/strings.xml").read_text(encoding="utf-8")
        self.assertIn('<string name="app_name">Sayaç &amp; Co: Pro Max Ultra Uygu</string>', s)
        self.assertEqual(atolye._kisa_ad("Basit bir sayaç uygulaması: artı"), "Basit Bir Sayaç Uygulaması")

    def test_uygulama_adi_ajan_degistirdiyse_korunur(self):
        p = atolye.sablon_kopyala(atolye.projeler_dizini(self.tmp), "Z", "Eski Ad")
        f = p / "app/src/main/res/values/strings.xml"
        self.assertTrue(atolye.uygulama_adi_guncelle(p, "Eski Ad", "Yeni: Ad!"))
        self.assertIn(">Yeni: Ad</string>", f.read_text(encoding="utf-8"))
        f.write_text(f.read_text(encoding="utf-8").replace("Yeni: Ad", "Ajanin Adi"), encoding="utf-8")
        self.assertFalse(atolye.uygulama_adi_guncelle(p, "Yeni: Ad", "Baska"))
        self.assertIn(">Ajanin Adi</string>", f.read_text(encoding="utf-8"))
        self.assertTrue(atolye.uygulama_adi_guncelle(p, "Ajanin Adi", "@ref"))
        self.assertIn(">\\@ref</string>", f.read_text(encoding="utf-8"))

    def test_son_derleme_suresi_uygulama_geneli(self):
        self.sicak_onbellek(True)
        self.baslat([self.plan_cevabi(), [u("tamam")]])
        self.calistir()
        dosya = self.tmp / "Projeler" / ".atolye_son_derleme.json"
        sn = json.loads(dosya.read_text(encoding="utf-8"))["sn"]
        self.assertIsInstance(sn, (int, float))
        a2 = atolye.Atolye(self.y, lambda o: None)
        p = atolye.sablon_kopyala(atolye.projeler_dizini(self.tmp), "Diger", "Diger")
        with mock.patch.object(threading.Thread, "start"):
            a2._basla(p, "x", "x", False, False)
        self.assertEqual(a2._son_derleme_sn, sn)
        self.assertNotIn(".atolye_son_derleme.json", [x["ad"] for x in self.a.projeler(self.tmp)])

    def test_ajan_kapatilinca_anlasilir_hata(self):
        def kapali(sid, metin, *a, **k):
            raise KeyError(sid)
        self.y.atolye_istem = kapali
        self.baslat([self.plan_cevabi()])
        self.calistir()
        d = self.a.durum()
        self.assertEqual(d["asama"], "hata")
        self.assertTrue(d["hata"].startswith("Ajan kapatıldı"), d["hata"])
        self.assertNotIn("Beklenmeyen", d["hata"])

    def test_takili_atolye_turu_ipucu(self):
        self.baslat([])
        with mock.patch.object(self.y, "tur_suruyor", return_value=True), \
                mock.patch.object(self.y, "atolye_turu_takili", return_value=True, create=True):
            with self.assertRaisesRegex(RuntimeError, "yeniden başlatın"):
                self.a.yeni(self.tmp, "sayaç", False)
        self.assertFalse(self.a.calisiyor())

    def test_sablon_hazirla(self):
        self.sicak_onbellek(False)
        self.a.hazirla(self.tmp)
        self.assertTrue(self.a.hazirlik_suruyor())
        with self.assertRaisesRegex(RuntimeError, "hazırlanıyor"):
            self.a.hazirla(self.tmp)
        self.assertTrue(self.bekle(lambda: not self.a.hazirlik_suruyor()))
        son = [o for o in self.bul("atolye_hazirlik") if o["durum"] in ("bitti", "hata", "durdu")]
        self.assertEqual([o["durum"] for o in son], ["bitti"], self.bul("atolye_hazirlik"))
        self.assertTrue(self.bul("atolye_hazirlik")[0]["soguk"])
        self.assertTrue(any("BUILD SUCCESSFUL" in (o.get("metin") or "") for o in self.bul("atolye_hazirlik")))
        self.assertFalse((self.tmp / "Projeler" / ".hazirlik").exists())
        self.assertEqual(self.a.projeler(self.tmp), [])
        self.assertEqual(self.a.hazirlik_durumu()["son"]["durum"], "bitti")
        self.assertEqual(self.istemler, [])

    def test_sablon_hazirla_atolye_ile_cakismaz(self):
        self.gradlew("ping -n 20 -l 1317 127.0.0.1 >nul", *BASARI)
        self.a.hazirla(self.tmp)
        self.baslat([self.plan_cevabi()])
        with self.assertRaisesRegex(RuntimeError, "hazırlanıyor"):
            self.a.yeni(self.tmp, "sayaç", False)
        self.a.durdur()
        self.assertTrue(self.bekle(lambda: not self.a.hazirlik_suruyor(), 20))
        self.assertEqual(self.a.hazirlik_durumu()["son"]["durum"], "durdu")
        self.assertFalse((self.tmp / "Projeler" / ".hazirlik").exists())
        self.baslat([[{"iptal_bekle": True}]])
        self.a.yeni(self.tmp, "sayaç", False)
        with self.assertRaisesRegex(RuntimeError, "Atölye çalışıyor"):
            self.a.hazirla(self.tmp)

    def test_sablon_hazirla_altyapi_hatasi(self):
        self.gradlew("echo java.net.UnknownHostException: services.gradle.org", "exit /b 1")
        self.a.hazirla(self.tmp)
        self.assertTrue(self.bekle(lambda: not self.a.hazirlik_suruyor()))
        son = self.a.hazirlik_durumu()["son"]
        self.assertEqual(son["durum"], "hata")
        self.assertIn("internet", son["hata"])

    # ---- gerçek koşu düzeltmeleri (t7) ----
    def test_istemler_sablon_gerceklerini_ve_mainactivity_icerir(self):
        self.baslat([self.plan_cevabi(), [u("adim tamam")]])
        _, proje = self.calistir()
        self.assertEqual(self.a.durum()["asama"], "bitti")
        plan, kod1, kod2 = self.istemler[:3]
        for ist in (plan, kod1, kod2):
            self.assertLessEqual(len(ist), atolye.Atolye.ISTEM_SINIRI)
            for ifade in ("AGP 9.5.3", "Kotlin 2.4.21", "org.jetbrains.kotlin.plugin.compose", "compileSdk 36",
                          "minSdk 26", "Compose BOM 2026.06.01", "NEVER rewrite or edit build.gradle",
                          "settings.gradle", "gradle.properties", "libs.versions.toml", "kotlinOptions",
                          "composeOptions", "kotlinCompilerExtensionVersion",
                          "MaterialTheme(colorScheme = darkColorScheme(", "themes.xml",
                          "Theme.Material3.", "Theme.MaterialComponents.", "colorPrimaryVariant",
                          "@android:style/Theme.Material.Light.NoActionBar",
                          "androidx.compose.material3.Typography"):
                self.assertIn(ifade, ist)
            # şablonun MainActivity.kt'si (paket yoluyla) bağlamda
            self.assertIn("--- app/src/main/java/com/heretic/sayac/MainActivity.kt ---", ist)
            self.assertIn("fun Ekran()", ist)
        self.assertNotIn("at most", plan)   # tek sınır ifadesi
        for ifade in ("1-3 steps for simple apps, never more than 8", "single step", "MainActivity.kt",
                      "project configuration", "icons", "string resources", "tests", "verification", "real"):
            self.assertIn(ifade, plan)
        self.assertIn("--- app/src/main/res/values/strings.xml ---", kod2)   # adımın kendi dosyası da
        self.assertIn("instead of rewriting", kod1)

    def test_duzeltici_kaynak_hatasinda_values_ve_kaynak_dosyalari(self):
        sayac = self.tmp / "sayac.txt"
        self.gradlew(f'if exist "{sayac}" goto ok', f'echo 1> "{sayac}"',
                     r"if not exist app\src\main\res\values-night mkdir app\src\main\res\values-night",
                     r"echo ^<resources^>KOYU_TEMA_ICERIGI^</resources^>> app\src\main\res\values-night\themes.xml",
                     "echo e: file:///%CD:\\=/%/app/src/main/java/com/heretic/sayac/MainActivity.kt:3:1 Hata",
                     "echo > Task :app:processDebugResources FAILED",
                     "echo com.heretic.sayac.app-mergeDebugResources-35:/values-night-v8/values-night-v8.xml:20: "
                     "error: resource attr/colorPrimaryVariant (aka com.heretic.sayac:attr/colorPrimaryVariant) "
                     "not found.",
                     "echo FAILURE: Build failed with an exception.",
                     "exit /b 1", ":ok", *BASARI)
        self.baslat([self.plan_cevabi(), [u("tamam")]])
        self.calistir()
        self.assertEqual(self.a.durum()["asama"], "bitti")
        duz = self.istemler[3]
        self.assertLessEqual(len(duz), atolye.Atolye.ISTEM_SINIRI)
        k = duz.index("--- app/src/main/java/com/heretic/sayac/MainActivity.kt ---")
        for dosya in ("app/src/main/res/values-night/themes.xml", "app/src/main/res/values/strings.xml",
                      "app/src/main/AndroidManifest.xml"):
            self.assertGreater(duz.index(f"--- {dosya} ---"), k)   # hatadaki Kotlin dosyası önce
        self.assertIn("KOYU_TEMA_ICERIGI", duz)
        self.assertIn('android:label="@string/app_name"', duz)   # manifestin tam içeriği
        for ifade in ("off-limits", "Fix the source", "@android:style/Theme.Material.Light.NoActionBar",
                      "remove the XML Material3 theme", "NEVER rewrite or edit build.gradle",
                      "Do not create XML themes", "the fixer may remove the broken entries"):
            self.assertIn(ifade, duz)
        # paylaşılan kurallar düzeltme kurallarıyla çelişmez (mutlak "değiştirme" yasağı yok)
        self.assertNotIn("Do not create or modify", duz)
        self.assertNotRegex(duz, r"(?i)do not (create or )?(modify|edit|touch)[^.\n]*themes\.xml")

    def test_duzeltici_hata_kirpma_sonu_korur(self):
        hata = "BAS_SATIRI\n" + "x" * 6000 + "\nvalues-night-v8.xml:20: error: SON_SATIR"
        k = atolye._hata_kirp(hata)
        self.assertLessEqual(len(k), 3100)
        self.assertTrue(k.startswith("BAS_SATIRI"))
        self.assertTrue(k.endswith("SON_SATIR"))
        self.assertIn("[...]", k)
        self.assertEqual(atolye._hata_kirp("kisa"), "kisa")

    def test_duzeltici_kotlin_hatasinda_values_eklenmez(self):
        sayac = self.tmp / "sayac.txt"
        self.gradlew(f'if exist "{sayac}" goto ok', f'echo 1> "{sayac}"',
                     "echo e: file:///%CD:\\=/%/app/src/main/java/com/heretic/sayac/MainActivity.kt:3:1 Hata",
                     "exit /b 1", ":ok", *BASARI)
        self.baslat([self.plan_cevabi(), [u("tamam")]])
        self.calistir()
        duz = self.istemler[3]
        self.assertIn("--- app/src/main/java/com/heretic/sayac/MainActivity.kt ---", duz)
        self.assertNotIn("--- app/src/main/res/values/strings.xml ---", duz)

    def test_izin_bekleniyor_durumu_ve_kart_zaman_asimi(self):
        self.y.ATOLYE_KART_ZAMAN_ASIMI = 1.5
        girdi = {"bilgi": "x"}
        kart = [{"bildirim": {"update": {"sessionUpdate": "tool_call", "toolCallId": "t1", "title": "memory",
                                         "rawInput": girdi,
                                         "_meta": {"goose": {"toolCall": {"toolName": "memory__remember"}}}}}},
                {"izin": {"toolCall": {"toolCallId": "t1", "title": "memory", "rawInput": girdi},
                          "options": [{"optionId": "allow_once", "kind": "allow_once", "name": "Allow"},
                                      {"optionId": "reject_once", "kind": "reject_once", "name": "Reject"}]}}]
        self.baslat([kart + self.plan_cevabi(), [u("adim tamam")]])
        self.a.yeni(self.tmp, "Sayac", False)
        # kart açılınca durum hemen yayınlanır (arayüz ETA yerine "Onay bekleniyor" gösterir); yayınlanan
        # olaylar kalıcı olduğundan anlık yoklamaya (kartın 1.5 sn'lik ömrüne) bağlı değil
        bekleyen = lambda: [o["durum"] for o in self.bul("atolye_durum") if o["durum"].get("bekleyen_izin")]
        self.assertTrue(self.bekle(bekleyen, 60), self.a.durum())
        d = bekleyen()[0]
        self.assertEqual(d["asama"], "plan")
        self.assertEqual(d["asama_detay"], "izin bekleniyor")
        self.assertTrue(self.bekle(lambda: not self.a.calisiyor(), 120), self.a.durum())
        d = self.a.durum()
        self.assertEqual(d["asama"], "bitti", d)
        self.assertFalse(d["bekleyen_izin"])
        self.assertEqual(d["asama_detay"], "")
        gunluk = "".join(o["metin"] for o in self.bul("atolye_gunluk") if o["kaynak"] == "ajan")
        self.assertIn("otomatik_ret", gunluk)
        self.assertIn("yanıtlanmadı", gunluk)
        self.assertIn("onay bekleniyor", gunluk)

    def test_durum_alanlari(self):
        d = self.a.durum()
        for k in ("proje", "asama", "adim", "adim_sayisi", "deneme", "yuzde", "gecen_sn", "kalan_sn",
                  "asamalar", "apk", "hata"):
            self.assertIn(k, d)
        self.assertFalse(self.a.calisiyor())
        self.a.durdur()   # boştayken zararsız



if __name__ == "__main__":
    unittest.main()
