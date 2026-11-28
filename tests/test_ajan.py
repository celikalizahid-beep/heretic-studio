import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

import ajan

SAHTE = str(Path(__file__).with_name("sahte_acp.py"))
SECENEKLER = [{"optionId": "allow_once", "kind": "allow_once", "name": "Allow"},
              {"optionId": "reject_once", "kind": "reject_once", "name": "Reject"}]


def arac_adimlari(arac, girdi, baslik=None, tid="t1"):
    baslik = baslik or arac
    return [
        {"bildirim": {"sessionId": "s1", "update": {
            "sessionUpdate": "tool_call", "toolCallId": tid, "title": baslik, "rawInput": girdi,
            "_meta": {"goose": {"toolCall": {"toolName": arac}}}}}},
        {"izin": {"sessionId": "s1", "toolCall": {"toolCallId": tid, "title": baslik, "rawInput": girdi},
                  "options": SECENEKLER}},
    ]


class AjanTestleri(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ajanyon_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.olaylar = []
        self.kilit = threading.Lock()
        self.eski_kural = ajan.AjanYoneticisi.KURALLAR_YOLU
        ajan.AjanYoneticisi.KURALLAR_YOLU = self.tmp / "ajan-kurallar.json"
        self.addCleanup(setattr, ajan.AjanYoneticisi, "KURALLAR_YOLU", self.eski_kural)
        self.eski_env = os.environ.get("SAHTE_SENARYO")
        self.addCleanup(self._env_geri)
        self.y = ajan.AjanYoneticisi(self._yayinla)
        self.addCleanup(self.y.kapat)

    def _env_geri(self):
        if self.eski_env is None:
            os.environ.pop("SAHTE_SENARYO", None)
        else:
            os.environ["SAHTE_SENARYO"] = self.eski_env

    def _yayinla(self, o):
        with self.kilit:
            self.olaylar.append(o)

    def bul(self, tur):
        with self.kilit:
            return [o for o in self.olaylar if o.get("type") == tur]

    def bekle(self, kosul, sn=10):
        son = time.time() + sn
        while time.time() < son:
            if kosul():
                return True
            time.sleep(0.02)
        return False

    def baslat(self, senaryo=None):
        if senaryo is not None:
            os.environ["SAHTE_SENARYO"] = json.dumps(senaryo)
        else:
            os.environ.pop("SAHTE_SENARYO", None)
        self.y.baslat(self.tmp, "http://127.0.0.1:1", "m", 4096, komut=[sys.executable, SAHTE])
        return self.y

    def tur(self, adimlar, metin="merhaba"):
        self.baslat({"prompt": adimlar})
        rec = self.y.yeni()
        self.y.gonder(rec["no"], metin)
        return rec

    def kayit(self, no=1):
        yol = self.tmp / "Goose" / ".kayitlar" / f"Sohbet {no}.jsonl"
        return [json.loads(s) for s in yol.read_text(encoding="utf-8").splitlines() if s.strip()]

    def test_yeni_sohbet_klasoru(self):
        self.baslat()
        self.assertEqual(self.y.bilgi()["durum"], "bagli")
        a, b = self.y.yeni(), self.y.yeni()
        self.assertEqual((a["no"], b["no"]), (1, 2))
        self.assertEqual(a["ad"], "Sohbet 1")
        self.assertTrue((self.tmp / "Goose" / "Sohbet 1").is_dir())
        self.assertTrue((self.tmp / "Goose" / "Sohbet 2").is_dir())
        kayitlar = json.loads((self.tmp / "Goose" / "sohbetler.json").read_text(encoding="utf-8"))
        self.assertEqual(len(kayitlar), 2)
        self.assertEqual(kayitlar[1]["session_id"], "s2")
        self.assertEqual(len(self.y.sohbetler()), 2)
        durumlar = [o["durum"] for o in self.bul("ajan_durum")]
        self.assertEqual(durumlar[0], "baglaniyor")
        self.assertEqual(durumlar[-1], "bagli")

    def test_otomatik_ret(self):
        self.tur(arac_adimlari("shell", {"command": "del a"}, "shell · del a"))
        self.assertTrue(self.bekle(lambda: self.bul("ajan_tur_bitti")))
        self.assertEqual(self.bul("ajan_izin"), [])
        k = self.bul("ajan_karar")
        self.assertEqual(k[0]["karar"], "otomatik_ret")
        self.assertTrue(k[0]["neden"])
        # sahte ajan seçilen optionId'yi prompt sonucuna koyar; ajan_tur_bitti'de yok -> kayıttan değil, doğrudan
        self.assertEqual(self.y.son_tur_sonucu.get("secilen"), "reject_once")

    def test_kullanici_kabul(self):
        self.tur(arac_adimlari("shell", {"command": "dotnet build"}, "shell · dotnet build"))
        self.assertTrue(self.bekle(lambda: self.bul("ajan_izin")))
        iz = self.bul("ajan_izin")[0]
        self.assertEqual((iz["arac"], iz["girdi"]["command"], iz["no"]), ("shell", "dotnet build", 1))
        self.assertTrue(self.y.izin_bekliyor())
        self.assertEqual(len(self.y.bilgi()["bekleyen"]), 1)
        self.assertTrue(self.y.izin_cevapla(iz["istek_id"], "kabul"))
        self.assertFalse(self.y.izin_cevapla(iz["istek_id"], "kabul"))
        self.assertTrue(self.bekle(lambda: self.bul("ajan_tur_bitti")))
        self.assertEqual(self.y.son_tur_sonucu.get("secilen"), "allow_once")
        self.assertEqual(self.bul("ajan_karar")[0]["karar"], "kabul")
        self.assertFalse(self.y.izin_bekliyor())

    def test_hep_kabul_kara_listeyi_gecmez(self):
        senaryo = {"prompt": arac_adimlari("shell", {"command": "dotnet build"})
                   + arac_adimlari("shell", {"command": "dotnet test"}, tid="t2")
                   + arac_adimlari("shell", {"command": "rm x"}, tid="t3")
                   + arac_adimlari("shell", {"command": "dir C:\\Windows"}, tid="t4")}
        self.tur(senaryo["prompt"])
        self.assertTrue(self.bekle(lambda: self.bul("ajan_izin")))
        self.y.izin_cevapla(self.bul("ajan_izin")[0]["istek_id"], "hep")
        self.assertTrue(self.bekle(lambda: len(self.bul("ajan_izin")) == 2))
        iz = self.bul("ajan_izin")[1]
        # t2 otomatik kabul edildi (ajan_izin gelmedi), t3 kara liste -> ret, t4 klasör dışı uyarı -> sorulur
        self.assertEqual(iz["girdi"]["command"], "dir C:\\Windows")
        self.assertTrue(iz["hep_gizli"])
        self.assertTrue(iz["uyari"])
        kararlar = [k["karar"] for k in self.bul("ajan_karar")]
        self.assertEqual(kararlar[:3], ["kabul", "otomatik_kabul", "otomatik_ret"])
        self.y.izin_cevapla(iz["istek_id"], "ret")
        self.assertTrue(self.bekle(lambda: self.bul("ajan_tur_bitti")))

    def test_tur_suruyor_hatasi(self):
        rec = self.tur(arac_adimlari("shell", {"command": "dotnet build"}))
        self.assertTrue(self.bekle(lambda: self.bul("ajan_izin")))
        self.assertTrue(self.y.tur_suruyor())
        with self.assertRaises(RuntimeError) as ctx:
            self.y.gonder(rec["no"], "ikinci")
        self.assertEqual(str(ctx.exception), "tur sürüyor")
        self.y.durdur()
        self.assertTrue(self.bekle(lambda: self.bul("ajan_tur_bitti")))
        self.assertFalse(self.y.tur_suruyor())

    def test_durdur_bekleyen_izni_iptal_eder(self):
        self.tur(arac_adimlari("shell", {"command": "dotnet build"}))
        self.assertTrue(self.bekle(lambda: self.bul("ajan_izin")))
        self.y.durdur()
        self.assertTrue(self.bekle(lambda: self.bul("ajan_tur_bitti")))
        self.assertEqual(self.y.son_tur_sonucu.get("secilen"), "cancelled")
        self.assertFalse(self.y.izin_bekliyor())
        self.assertEqual(self.y.bilgi()["bekleyen"], [])

    def test_goose_olunce_hata(self):
        self.tur(arac_adimlari("shell", {"command": "dotnet build"}) + [{"cik": 3}])
        self.assertTrue(self.bekle(lambda: self.bul("ajan_izin")))
        self.y.izin_cevapla(self.bul("ajan_izin")[0]["istek_id"], "kabul")
        self.assertTrue(self.bekle(lambda: self.y.bilgi()["durum"] == "hata"))
        self.assertTrue(self.bekle(lambda: self.bul("ajan_tur_bitti")))
        self.assertFalse(self.y.tur_suruyor())
        self.assertTrue(self.y.bilgi()["hata"])
        self.assertEqual(self.bul("ajan_durum")[-1]["durum"], "hata")

    def test_goose_olunce_bekleyen_izin_duser(self):
        self.tur(arac_adimlari("shell", {"command": "dotnet build"}))
        self.assertTrue(self.bekle(lambda: self.bul("ajan_izin")))
        self.y._istemci._proc.kill()
        self.assertTrue(self.bekle(lambda: self.y.bilgi()["durum"] == "hata"))
        self.assertFalse(self.y.izin_bekliyor())
        self.assertFalse(self.y.izin_cevapla(self.bul("ajan_izin")[0]["istek_id"], "kabul"))

    def test_kayit_dosyasi(self):
        adimlar = [{"bildirim": {"sessionId": "s1", "update": {
            "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "mer"}}}},
            {"bildirim": {"sessionId": "s1", "update": {
                "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "haba"}}}}
        ] + arac_adimlari("shell", {"command": "dotnet build"})
        self.tur(adimlar, "selam")
        self.assertTrue(self.bekle(lambda: self.bul("ajan_izin")))
        self.y.izin_cevapla(self.bul("ajan_izin")[0]["istek_id"], "kabul")
        self.assertTrue(self.bekle(lambda: self.bul("ajan_tur_bitti")))
        k = self.kayit()
        tipler = [r["tip"] for r in k]
        self.assertEqual(tipler[0], "kullanici")
        self.assertEqual(k[0]["metin"], "selam")
        self.assertIn("ajan_karar", tipler)
        self.assertIn("ajan_arac", tipler)
        mesajlar = [r for r in k if r["tip"] == "ajan_mesaj"]
        self.assertEqual([m["metin"] for m in mesajlar], ["merhaba"])
        self.assertEqual(tipler[-1], "ajan_tur_bitti")
        self.assertFalse((self.tmp / "Goose" / "Sohbet 1" / ".kayitlar").exists())
        self.assertEqual(os.listdir(self.tmp / "Goose" / "Sohbet 1"), [])
        self.assertEqual(self.y.gecmis(1), k)

    def test_arac_cikti_ve_kullanim(self):
        u = lambda d: {"bildirim": {"sessionId": "s1", "update": d}}
        adimlar = [
            u({"sessionUpdate": "tool_call", "toolCallId": "t9", "title": "shell · echo", "rawInput": {"command": "echo"},
               "_meta": {"goose": {"toolCall": {"toolName": "shell"}}}}),
            u({"sessionUpdate": "tool_call_update", "toolCallId": "t9", "status": "in_progress",
               "_meta": {"toolNotification": {"params": {"chunks": [{"stream": "stdout", "output": "a"}]}}}}),
            u({"sessionUpdate": "tool_call_update", "toolCallId": "t9", "status": "in_progress",
               "_meta": {"toolNotification": {"params": {"chunks": [{"stream": "stdout", "output": "b"}]}}}}),
            u({"sessionUpdate": "tool_call_update", "toolCallId": "t9", "status": "completed",
               "content": [{"type": "content", "content": {"type": "text", "text": "ab\n"}}]}),
            u({"sessionUpdate": "usage_update", "used": 10, "size": 100}),
            u({"sessionUpdate": "session_info_update", "title": "Güzel ad"}),
        ]
        self.tur(adimlar)
        self.assertTrue(self.bekle(lambda: self.bul("ajan_tur_bitti")))
        ar = self.bul("ajan_arac")
        self.assertEqual(ar[0]["durum"], "pending")
        self.assertEqual(ar[0]["arac"], "shell")
        self.assertEqual([a.get("cikti") for a in ar[1:]], ["a", "ab", "ab\n"])
        self.assertEqual(ar[-1]["durum"], "completed")
        self.assertEqual(self.y.bilgi()["kullanim"], {"used": 10, "size": 100})
        self.assertEqual(self.bul("ajan_kullanim")[0]["used"], 10)
        self.assertEqual(self.y.sohbetler()[0]["baslik"], "Güzel ad")

    def test_ac_replay_gonderilmez(self):
        self.baslat({"prompt": [], "yukle": [{"sessionId": "s1", "update": {
            "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "eski"}}}]})
        self.y.yeni()
        self.y.kapat()
        self.olaylar.clear()
        self.y = ajan.AjanYoneticisi(self._yayinla)
        self.addCleanup(self.y.kapat)
        self.y.baslat(self.tmp, "http://127.0.0.1:1", "m", 4096, komut=[sys.executable, SAHTE])
        self.assertEqual(len(self.y.sohbetler()), 1)
        rec = self.y.ac(1)
        self.assertEqual(rec["no"], 1)
        self.assertEqual(self.y.bilgi()["aktif_no"], 1)
        time.sleep(0.2)
        self.assertEqual(self.bul("ajan_mesaj"), [])


if __name__ == "__main__":
    unittest.main()
