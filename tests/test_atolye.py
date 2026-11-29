import os
import tempfile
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


if __name__ == "__main__":
    unittest.main()
