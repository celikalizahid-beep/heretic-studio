import os
import re
import shutil
import subprocess
import sys
import time
import tempfile
import threading
import unittest
from pathlib import Path

import ajan

SAHTE = str(Path(__file__).with_name("sahte_acp.py"))


class AcpTestleri(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="acp_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.bildirimler = []
        self.istekler = []
        self.ist = None

    def baslat(self, istek_cb=None, env=None):
        self.ist = ajan.AcpIstemci([sys.executable, SAHTE], self.tmp, env or {},
                                   self.bildirimler.append, istek_cb or self.istekler.append)
        self.addCleanup(self.ist.kapat)
        return self.ist

    def test_istek_yanit(self):
        ist = self.baslat()
        r = ist.istek_gonder("initialize", {"protocolVersion": 1}, 10)
        self.assertTrue(r["agentCapabilities"]["loadSession"])
        self.assertEqual(ist.istek_gonder("session/new", {"cwd": str(self.tmp)}, 10)["sessionId"], "s1")
        with self.assertRaises(ajan.AcpHata):
            ist.istek_gonder("olmayan", {}, 10)
        self.assertTrue(ist.canli())

    def test_bildirim_ve_izin(self):
        def istek(m):
            self.istekler.append(m)
            ist.yanitla(m["id"], {"outcome": {"outcome": "selected", "optionId": "reject_once"}})
        ist = self.baslat(istek)
        ist.istek_gonder("initialize", {}, 10)
        r = ist.istek_gonder("session/prompt", {"sessionId": "s1", "prompt": []}, 10)
        self.assertEqual(r["stopReason"], "end_turn")
        self.assertEqual(r["secilen"], "reject_once")
        self.assertEqual(self.istekler[0]["method"], "session/request_permission")
        self.assertEqual(self.istekler[0]["id"], "izin-uuid-1")
        self.assertEqual(self.bildirimler[0]["method"], "session/update")

    def test_cokme(self):
        ist = self.baslat()
        ist.istek_gonder("initialize", {}, 10)
        sonuc = []

        def bekle():
            try:
                ist.istek_gonder("bekle", {}, 10)
            except ajan.AcpHata as e:
                sonuc.append(str(e))
        t = threading.Thread(target=bekle)
        t.start()
        ist.bildir("exit", {})
        t.join(10)
        self.assertEqual(sonuc, ["goose kapandı"])
        with self.assertRaises(ajan.AcpHata):
            ist.istek_gonder("initialize", {}, 5)
        self.assertFalse(ist.canli())
        self.assertTrue(any(b["method"] == "_kapandi" for b in self.bildirimler))
        self.assertIn("sahte ajan cikiyor", "\n".join(ist.stderr_son))

    def test_zaman_asimi(self):
        ist = self.baslat()
        with self.assertRaises(ajan.AcpHata):
            ist.istek_gonder("bekle", {}, 0.5)

    def test_kok_hazirla(self):
        kok = self.tmp / "kok"
        ajan.goose_kok_hazirla(kok, "m")
        cfg = (kok / "config" / "config.yaml").read_text(encoding="utf-8")
        self.assertIn("GOOSE_PROVIDER: openai", cfg)
        self.assertIn('GOOSE_MODEL: "m"', cfg)
        blok = cfg.split("extensions:")[1]
        self.assertRegex(blok, r"summon:\s*\n(?:\s+\S.*\n)*?\s+enabled: false")
        self.assertRegex(blok, r"developer:\s*\n(?:\s+\S.*\n)*?\s+enabled: true")
        self.assertRegex(blok, r"analyze:\s*\n(?:\s+\S.*\n)*?\s+enabled: true")
        perm = kok / "config" / "permission.yaml"
        self.assertIn("always_allow: []", perm.read_text(encoding="utf-8"))
        perm.write_text("user:\n  always_allow:\n  - shell\n", encoding="utf-8")
        for ad in ("tom", "summarize", "code_execution", "autovisualiser", "tutorial", "extensionmanager"):
            self.assertRegex(blok, ad + r":\s*\n\s+enabled: false")
        self.assertEqual(blok.count("enabled: true"), 2)
        cfg_yol = kok / "config" / "config.yaml"
        # Goose config'i bozmuş: summon açık, başka anahtarlar var, extensions ortada
        cfg_yol.write_text("GOOSE_MODE: x\nextensions:\n  summon:\n    enabled: true\n"
                           "  yeni:\n    enabled: true\nproviders:\n  a: 1\n", encoding="utf-8")
        ajan.goose_kok_hazirla(kok, "m")
        self.assertNotIn("shell", perm.read_text(encoding="utf-8"))
        yeni = cfg_yol.read_text(encoding="utf-8")
        self.assertIn("GOOSE_MODE: x", yeni)
        self.assertIn("providers:\n  a: 1", yeni)
        self.assertNotIn("yeni:", yeni)
        self.assertEqual(yeni.split("extensions:")[1].split("providers:")[0].count("enabled: true"), 2)
        self.assertRegex(yeni, r"summon:\s*\n\s+enabled: false")
        self.assertEqual(yeni.count("extensions:"), 1)

    def test_ortam_sizinti_yok(self):
        eski = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(eski)))
        os.environ.update({"GOOSE_MODE": "auto", "GOOSE_ALLOWLIST": "x", "OPENAI_BASE_PATH": "y",
                           "openai_organization": "o", "HTTPS_PROXY": "http://p:1", "GOOSE_PROVIDER": "kotu"})
        e = ajan.goose_ortam(self.tmp, "http://127.0.0.1:8766", "mm", 4096)
        for k in ("GOOSE_ALLOWLIST", "OPENAI_BASE_PATH", "openai_organization", "HTTPS_PROXY"):
            self.assertNotIn(k, e)
        self.assertEqual(e["GOOSE_MODE"], "approve")
        self.assertEqual(e["GOOSE_PROVIDER"], "openai")
        self.assertEqual(e["GOOSE_MODEL"], "mm")
        self.assertEqual(e["OPENAI_API_KEY"], "yerel")
        self.assertEqual(e["OPENAI_HOST"], "http://127.0.0.1:8766")
        self.assertEqual(e["NO_PROXY"], "127.0.0.1,localhost")
        self.assertEqual(e["no_proxy"], "127.0.0.1,localhost")

    def test_istek_callback_hatasi(self):
        def kotu(m):
            raise RuntimeError("patladi")
        ist = self.baslat(kotu)
        ist.istek_gonder("initialize", {}, 10)
        # sahte ajan hata yanıtını sonuçta "cevap" olarak döndürür
        r = ist.istek_gonder("izin_iste", {}, 10)
        self.assertEqual(r["cevap"]["id"], "izin-uuid-2")
        self.assertIn("error", r["cevap"])
        self.assertNotIn("result", r["cevap"])
        self.assertTrue(ist.canli())
        self.assertEqual(ist.istek_gonder("session/new", {}, 10)["sessionId"], "s1")

    def test_bloklayan_callback_okuyucuyu_tikamaz(self):
        serbest = threading.Event()
        iplikler = []

        def bekle(m):
            iplikler.append(threading.current_thread())
            serbest.wait(10)
            ist.yanitla(m["id"], {"outcome": {"outcome": "cancelled"}})
        ist = self.baslat(bekle)
        self.addCleanup(serbest.set)
        sonuc = []
        t = threading.Thread(target=lambda: sonuc.append(ist.istek_gonder("izin_iste", {}, 10)))
        t.start()
        time.sleep(0.5)
        self.assertEqual(len(iplikler), 1)
        self.assertIsNot(iplikler[0], ist._okuyucu)  # callback okuyucuda değil, takılı
        self.assertTrue(ist._okuyucu.is_alive())
        serbest.set()
        t.join(10)
        self.assertEqual(sonuc[0]["cevap"]["result"]["outcome"]["outcome"], "cancelled")

    def test_torun_boruyu_tutarken_olum(self):
        ist = self.baslat()
        ist.istek_gonder("initialize", {}, 10)
        sonuc = []

        def bekle():
            t0 = time.time()
            try:
                ist.istek_gonder("torunlu_cik", {}, 20)
            except ajan.AcpHata as e:
                sonuc.append((str(e), time.time() - t0))
        t = threading.Thread(target=bekle)
        t.start()
        t.join(15)
        try:
            self.assertEqual(len(sonuc), 1)
            self.assertEqual(sonuc[0][0], "goose kapandı")
            self.assertLess(sonuc[0][1], 5)
            kapandi = [b for b in self.bildirimler if b["method"] == "_kapandi"]
            self.assertEqual(len(kapandi), 1)
            self.assertEqual(kapandi[0]["kod"], 4)
            self.assertFalse(ist.canli())
        finally:
            for satir in ist.stderr_son:
                m = re.match(r"TORUN (\d+)", satir)
                if m:
                    subprocess.run(["taskkill", "/PID", m.group(1), "/F"], capture_output=True)

    def test_kapat_oldurur(self):
        ist = self.baslat()
        ist.istek_gonder("initialize", {}, 10)
        t0 = time.time()
        ist.kapat()
        self.assertLess(time.time() - t0, 6)
        self.assertFalse(ist._proc.poll() is None)
        self.assertFalse(ist.canli())
        ist.kapat()  # ikinci çağrı zararsız

    def test_kok_iki_kez_ayni(self):
        kok = self.tmp / "kok2"
        ajan.goose_kok_hazirla(kok, "m")
        a = [(kok / "config" / n).read_bytes() for n in ("config.yaml", "permission.yaml")]
        ajan.goose_kok_hazirla(kok, "m")
        b = [(kok / "config" / n).read_bytes() for n in ("config.yaml", "permission.yaml")]
        self.assertEqual(a, b)

    def test_ortam_ve_bul(self):
        e = ajan.goose_ortam(self.tmp, "http://127.0.0.1:8766", "m", 32768)
        self.assertEqual(e["GOOSE_PATH_ROOT"], str(self.tmp))
        self.assertEqual(e["GOOSE_MODE"], "approve")
        self.assertEqual(e["GOOSE_CONTEXT_LIMIT"], "32768")
        self.assertEqual(e["OPENAI_HOST"], "http://127.0.0.1:8766")
        yol = self.tmp / "g.exe"
        yol.write_text("x")
        self.assertEqual(ajan.goose_bul({"goose_yolu": str(yol)}), yol)


if __name__ == "__main__":
    unittest.main()
