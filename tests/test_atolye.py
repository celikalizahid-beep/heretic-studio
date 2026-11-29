import os
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import atolye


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


if __name__ == "__main__":
    unittest.main()
