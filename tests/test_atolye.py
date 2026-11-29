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


if __name__ == "__main__":
    unittest.main()
