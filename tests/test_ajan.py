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


def arac_adimlari(arac, girdi, baslik=None, tid="t1", sid="s1", **ek):
    baslik = arac if baslik is None else baslik
    return [
        {"bildirim": {"sessionId": sid, "update": {
            "sessionUpdate": "tool_call", "toolCallId": tid, "title": baslik, "rawInput": girdi,
            "_meta": {"goose": {"toolCall": {"toolName": arac}}}}}},
        dict({"izin": {"sessionId": sid, "toolCall": {"toolCallId": tid, "title": baslik, "rawInput": girdi},
                       "options": SECENEKLER}}, **ek),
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
        self.assertTrue(iz["id"])   # araç çağrısı kimliği (arayüz kartı eşler)
        self.assertEqual(iz["id"], self.y.bilgi()["bekleyen"][0]["id"])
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

    def yeniden(self):
        self.y.kapat()
        self.olaylar.clear()
        self.y = ajan.AjanYoneticisi(self._yayinla)
        self.addCleanup(self.y.kapat)

    # ---- düzeltme turu 1 ----
    def test_hep_gizliyken_yok_sayilir(self):
        ad = arac_adimlari("shell", {"command": "dir C:\\Windows"}) + \
            arac_adimlari("shell", {"command": "dir C:\\Windows"}, tid="t2")
        self.tur(ad)
        self.assertTrue(self.bekle(lambda: self.bul("ajan_izin")))
        iz = self.bul("ajan_izin")[0]
        self.assertTrue(iz["hep_gizli"])
        self.y.izin_cevapla(iz["istek_id"], "hep")
        self.assertTrue(self.bekle(lambda: len(self.bul("ajan_izin")) == 2))
        self.assertEqual(self.y._hep, {})
        self.y.izin_cevapla(self.bul("ajan_izin")[1]["istek_id"], "ret")
        self.assertTrue(self.bekle(lambda: self.bul("ajan_tur_bitti")))

    def _el_istegi(self, no, sid, komut, tid="x1", arac="shell"):
        self.y._tur = no
        self.y._istek({"id": "el-" + tid, "method": "session/request_permission", "params": {
            "sessionId": sid, "toolCall": {"toolCallId": tid, "title": arac, "rawInput": {"command": komut},
                                           "_meta": {"goose": {"toolCall": {"toolName": arac}}}},
            "options": SECENEKLER}}, self.y._nesil)
        self.y._tur = None

    def test_hep_sohbetler_arasi_gecmez(self):
        self.baslat({"prompt": []})
        self.y.yeni()
        self.y.yeni()
        self._el_istegi(1, "s1", "dotnet build")
        iz = self.bul("ajan_izin")[0]
        self.y.izin_cevapla(iz["istek_id"], "hep")
        self._el_istegi(1, "s1", "dotnet test", tid="x2")
        self.assertEqual(self.bul("ajan_karar")[-1]["karar"], "otomatik_kabul")
        self._el_istegi(2, "s2", "dotnet test", tid="x3")
        self.assertEqual(len(self.bul("ajan_izin")), 2)
        self.assertEqual(self.bul("ajan_izin")[1]["no"], 2)

    def test_baska_sohbetin_istegi_iptal(self):
        self.baslat({"prompt": []})
        self.y.yeni()
        self.y.yeni()
        self.y._tur = 1
        self.y._istek({"id": "q", "method": "session/request_permission", "params": {
            "sessionId": "s2", "toolCall": {"toolCallId": "z", "title": "shell", "rawInput": {"command": "a"}},
            "options": SECENEKLER}}, self.y._nesil)
        self.y._tur = None
        self.assertEqual(self.bul("ajan_izin"), [])
        self.assertEqual(self.bul("ajan_karar")[-1]["karar"], "iptal")

    def test_baslik_adi_hep_icin_guvenilmez(self):
        ad = arac_adimlari("", {"command": "dotnet build"}, baslik="dotnet build") + \
            arac_adimlari("", {"command": "dotnet build"}, baslik="dotnet build", tid="t2")
        self.tur(ad)
        self.assertTrue(self.bekle(lambda: self.bul("ajan_izin")))
        iz = self.bul("ajan_izin")[0]
        self.assertTrue(iz["hep_gizli"])
        self.y.izin_cevapla(iz["istek_id"], "hep")
        self.assertTrue(self.bekle(lambda: len(self.bul("ajan_izin")) == 2))
        self.assertEqual(self.y._hep, {})
        self.y.durdur()
        self.assertTrue(self.bekle(lambda: self.bul("ajan_tur_bitti")))

    def test_ad_uyusmazligi(self):
        ad = arac_adimlari("shell", {"command": "dotnet build"})
        ad[1]["izin"]["toolCall"]["_meta"] = {"goose": {"toolCall": {"toolName": "edit"}}}
        ad += arac_adimlari("shell", {"command": "dotnet build"}, tid="t2")
        ad[3]["izin"]["toolCall"]["_meta"] = {"goose": {"toolCall": {"toolName": "edit"}}}
        self.tur(ad)
        self.assertTrue(self.bekle(lambda: self.bul("ajan_izin")))
        iz = self.bul("ajan_izin")[0]
        self.assertTrue(iz["hep_gizli"])
        self.assertEqual(iz["arac"], "edit")   # isteğin kendi adı
        self.y.izin_cevapla(iz["istek_id"], "hep")
        self.assertTrue(self.bekle(lambda: len(self.bul("ajan_izin")) == 2))
        self.assertEqual(self.y._hep, {})
        self.y.durdur()
        self.assertTrue(self.bekle(lambda: self.bul("ajan_tur_bitti")))

    def test_gec_callback_eski_nesil(self):
        self.baslat()
        eski = self.y._nesil
        self.y.baslat(self.tmp, "http://127.0.0.1:1", "m", 4096, komut=[sys.executable, SAHTE])
        self.y._bildirim({"method": "_kapandi", "kod": 1}, eski)
        self.assertEqual(self.y.bilgi()["durum"], "bagli")
        self.y._istek({"id": "i", "method": "session/request_permission", "params": {"sessionId": "s1"}}, eski)
        self.assertFalse(self.y.izin_bekliyor())

    def test_eski_istemci_kapatilir(self):
        olusan = []
        y = self.y

        class Araya(ajan.AcpIstemci):
            def __init__(self, *a, **k):
                super().__init__(*a, **k)
                olusan.append(self)
                y._nesil += 1   # baslat sürerken başka bir baslat/kapat araya girdi
        eski = ajan.AcpIstemci
        ajan.AcpIstemci = Araya
        self.addCleanup(setattr, ajan, "AcpIstemci", eski)
        self.y.baslat(self.tmp, "http://127.0.0.1:1", "m", 4096, komut=[sys.executable, SAHTE])
        self.assertIsNone(self.y._istemci)
        self.assertEqual(len(olusan), 1)
        self.assertFalse(olusan[0].canli())

    def test_okuma_hatasi_dosyayi_kenara_koymaz(self):
        g = self.tmp / "Goose"
        g.mkdir()
        (g / "sohbetler.json").write_text("[]", encoding="utf-8")
        eski = Path.read_text

        def bozuk(self_, *a, **k):
            if self_.name == "sohbetler.json":
                raise PermissionError("kilitli")
            return eski(self_, *a, **k)
        Path.read_text = bozuk
        self.addCleanup(setattr, Path, "read_text", eski)
        self.y.baslat(self.tmp, "http://127.0.0.1:1", "m", 4096, komut=[sys.executable, SAHTE])
        self.assertEqual(self.y.bilgi()["durum"], "hata")
        self.assertEqual(os.listdir(g), ["sohbetler.json"])

    def test_bos_arac_adi_asla_otomatik_kabul_olmaz(self):
        ad = arac_adimlari("", {"command": "dotnet build"}, baslik="") + \
            arac_adimlari("", {"command": "dotnet build"}, baslik="", tid="t2")
        self.tur(ad)
        self.assertTrue(self.bekle(lambda: self.bul("ajan_izin")))
        iz = self.bul("ajan_izin")[0]
        self.assertTrue(iz["hep_gizli"])
        self.y.izin_cevapla(iz["istek_id"], "hep")
        self.assertTrue(self.bekle(lambda: len(self.bul("ajan_izin")) == 2))
        self.assertEqual(self.y._hep, {})
        self.y.durdur()
        self.assertTrue(self.bekle(lambda: self.bul("ajan_tur_bitti")))

    def test_durdur_sonrasi_istek_iptal(self):
        ad = arac_adimlari("shell", {"command": "dotnet build"}) + \
            arac_adimlari("shell", {"command": "dotnet test"}, tid="t2")
        self.tur(ad)
        self.assertTrue(self.bekle(lambda: self.bul("ajan_izin")))
        self.y.durdur()
        self.assertTrue(self.bekle(lambda: self.bul("ajan_tur_bitti")))
        self.assertEqual(len(self.bul("ajan_izin")), 1)
        self.assertEqual([k["karar"] for k in self.bul("ajan_karar")], ["iptal", "iptal"])
        self.assertEqual(self.y.son_tur_sonucu.get("secilen"), "cancelled")
        self.assertFalse(self.y.izin_bekliyor())

    def test_tur_biterken_acik_izin_iptal(self):
        self.tur(arac_adimlari("shell", {"command": "dotnet build"}, bekleme=False))
        self.assertTrue(self.bekle(lambda: self.bul("ajan_tur_bitti")))
        self.assertTrue(self.bekle(lambda: self.bul("ajan_karar")))
        self.assertEqual(self.bul("ajan_karar")[0]["karar"], "iptal")
        self.assertFalse(self.y.izin_bekliyor())

    def test_bilinmeyen_oturum_reject(self):
        self.tur(arac_adimlari("shell", {"command": "dotnet build"}, sid="zzz"))
        self.assertTrue(self.bekle(lambda: self.bul("ajan_tur_bitti")))
        self.assertEqual(self.bul("ajan_izin"), [])
        self.assertEqual(self.y.son_tur_sonucu.get("secilen"), "reject_once")

    def test_secenek_yoksa_cancelled(self):
        ad = arac_adimlari("shell", {"command": "dotnet build"})
        ad[1]["izin"]["options"] = [{"optionId": "x", "kind": "allow_always"}]
        self.tur(ad)
        self.assertTrue(self.bekle(lambda: self.bul("ajan_izin")))
        self.y.izin_cevapla(self.bul("ajan_izin")[0]["istek_id"], "kabul")
        self.assertTrue(self.bekle(lambda: self.bul("ajan_tur_bitti")))
        self.assertEqual(self.y.son_tur_sonucu.get("secilen"), "cancelled")

    def test_eski_veya_yanlis_token(self):
        self.tur(arac_adimlari("shell", {"command": "dotnet build"}))
        self.assertTrue(self.bekle(lambda: self.bul("ajan_izin")))
        iz = self.bul("ajan_izin")[0]
        self.assertFalse(self.y.izin_cevapla("izin-uuid-1", "hep"))
        self.assertFalse(self.y.izin_cevapla(iz["istek_id"], "hep", no=2))
        self.assertEqual(self.y._hep, {})
        self.assertTrue(self.y.izin_bekliyor())
        self.assertTrue(self.y.izin_cevapla(iz["istek_id"], "ret", no=1))
        self.assertFalse(self.y.izin_cevapla(iz["istek_id"], "hep"))
        self.assertEqual(self.y._hep, {})
        self.assertTrue(self.bekle(lambda: self.bul("ajan_tur_bitti")))

    def test_goose_yok(self):
        eski = ajan.goose_bul
        ajan.goose_bul = lambda ayarlar: None
        self.addCleanup(setattr, ajan, "goose_bul", eski)
        self.y.baslat(self.tmp, "http://127.0.0.1:1", "m", 4096)
        b = self.y.bilgi()
        self.assertEqual(b["durum"], "hata")
        self.assertIn("goose.exe", b["hata"])
        self.assertEqual(self.bul("ajan_durum")[-1]["durum"], "hata")

    def test_hata_bildir_durumu_korur(self):
        self.y.hata_bildir("Motor zamanında hazır olmadı.")
        self.assertEqual(self.y.bilgi()["durum"], "hata")
        self.assertEqual(self.y.bilgi()["hata"], "Motor zamanında hazır olmadı.")
        self.assertEqual(self.bul("ajan_durum")[-1], {"type": "ajan_durum", "durum": "hata",
                                                      "hata": "Motor zamanında hazır olmadı."})

    def test_goose_cwd_notr_klasor(self):
        cwdler = []

        class Kayit(ajan.AcpIstemci):
            def __init__(self, komut, cwd, *a, **k):
                cwdler.append(Path(cwd))
                super().__init__(komut, cwd, *a, **k)
        eski = ajan.AcpIstemci
        ajan.AcpIstemci = Kayit
        self.addCleanup(setattr, ajan, "AcpIstemci", eski)
        self.baslat()
        beklenen = self.tmp / "Goose" / ".goose" / "cwd"
        self.assertEqual(cwdler, [beklenen])
        self.assertTrue(beklenen.is_dir())
        self.assertEqual(list(beklenen.iterdir()), [])

    def test_baslatma_hatasi_stderr_son_satirlar(self):
        kod = "import sys; [sys.stderr.write('satir%d\\n' % i) for i in range(8)]; sys.exit(2)"
        self.y.baslat(self.tmp, "http://127.0.0.1:1", "m", 4096, komut=[sys.executable, "-c", kod])
        b = self.y.bilgi()
        self.assertEqual(b["durum"], "hata")
        self.assertIn("satir7", b["hata"])
        self.assertIn("satir3", b["hata"])
        self.assertNotIn("satir2", b["hata"])

    def test_initialize_hatasi(self):
        self.y.baslat(self.tmp, "http://127.0.0.1:1", "m", 4096, komut=[sys.executable, "-c", "pass"])
        self.assertEqual(self.y.bilgi()["durum"], "hata")
        self.assertTrue(self.y.bilgi()["hata"])
        with self.assertRaises(RuntimeError):
            self.y.yeni()

    def test_sohbetler_json_es_zamanli(self):
        self.baslat()
        self.y.yeni()
        hatalar = []

        def yaz(n):
            try:
                for _ in range(10):
                    self.y._sohbetler_kaydet()
            except Exception as e:
                hatalar.append(e)
        ts = [threading.Thread(target=yaz, args=(n,)) for n in range(20)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(hatalar, [])
        yol = self.tmp / "Goose"
        self.assertEqual(len(json.loads((yol / "sohbetler.json").read_text(encoding="utf-8"))), 1)
        self.assertEqual([f for f in os.listdir(yol) if f.endswith(".tmp")], [])

    def test_bozuk_dizin_yedeklenir_ve_numara_tekrarlanmaz(self):
        g = self.tmp / "Goose"
        (g / "Sohbet 5").mkdir(parents=True)
        (g / "sohbetler.json").write_text("{bozuk", encoding="utf-8")
        self.baslat()
        self.assertEqual(self.y.sohbetler(), [])
        self.assertTrue([f for f in os.listdir(g) if f.startswith("sohbetler.json.bozuk-")])
        self.assertEqual(self.y.yeni()["no"], 6)

    def test_gonder_yuklenmemis_oturumu_yukler(self):
        self.baslat({"prompt": []})
        self.y.yeni()
        self.yeniden()
        self.y.baslat(self.tmp, "http://127.0.0.1:1", "m", 4096, komut=[sys.executable, SAHTE])
        self.y.gonder(1, "selam")
        self.assertTrue(self.bekle(lambda: self.bul("ajan_tur_bitti")))
        self.assertEqual(self.bul("ajan_tur_bitti")[0]["stopReason"], "end_turn")

    def test_yukleme_hatasi_acik_mesaj(self):
        self.baslat({"prompt": [], "yukle_hata": True})
        self.y.yeni()
        self.yeniden()
        self.y.baslat(self.tmp, "http://127.0.0.1:1", "m", 4096, komut=[sys.executable, SAHTE])
        with self.assertRaises(RuntimeError) as c:
            self.y.ac(1)
        self.assertIn("yüklenemedi", str(c.exception))
        self.assertIn("oturum yok", self.bul("ajan_durum")[-1]["hata"])
        self.assertEqual(len(self.y.sohbetler()), 1)
        self.assertEqual(self.y.bilgi()["durum"], "bagli")

    def test_replay_kayit_yazmaz(self):
        self.test_ac_replay_gonderilmez()
        self.assertEqual(self.y.gecmis(1), [])

    def test_kapat_durum_yayinlar(self):
        self.baslat()
        self.y.kapat()
        self.assertEqual(self.bul("ajan_durum")[-1]["durum"], "durdu")

    # ---- Atölye oturumları ----
    def _a_yayinla(self, o):
        with self.kilit:
            self.a_olaylar.append(o)

    def atolye(self, adimlar, onay=False):
        """Atölye yayıncılı yönetici + proje klasörü + Atölye oturumu; sid döner."""
        self.y.kapat()
        self.a_olaylar = []
        self.y = ajan.AjanYoneticisi(self._yayinla, atolye_yayinla=self._a_yayinla)
        self.addCleanup(self.y.kapat)
        self.proje = self.tmp / "proje"
        self.proje.mkdir(exist_ok=True)
        self.baslat({"prompt": adimlar})
        return self.y.atolye_oturumu(self.proje, onay_modu=onay)

    def a_bul(self, tip):
        with self.kilit:
            return [o for o in self.a_olaylar if o.get("tip") == tip]

    def arka_istem(self, sid, **k):
        sonuc = {}

        def calis():
            try:
                sonuc["r"] = self.y.atolye_istem(sid, "yap", **k)
            except Exception as e:
                sonuc["e"] = e
        t = threading.Thread(target=calis, daemon=True)
        t.start()
        return t, sonuc

    def test_atolye_shell_reddedilir(self):
        sid = self.atolye(arac_adimlari("shell", {"command": "gradlew assembleDebug"}, "shell · gradlew"))
        r = self.y.atolye_istem(sid, "derle", zaman_asimi=10)
        self.assertEqual(self.y.son_tur_sonucu.get("secilen"), "reject_once")
        self.assertEqual(r["stopReason"], "end_turn")
        self.assertEqual(r["araclar"], [{"arac": "shell", "baslik": "shell · gradlew", "karar": "otomatik_ret"}])
        k = self.a_bul("karar")
        self.assertEqual(k[0]["karar"], "otomatik_ret")
        self.assertIn("komut çalıştırılmaz", k[0]["neden"])
        self.assertEqual(self.bul("ajan_izin"), [])

    def test_atolye_shell_baslik_degisse_de_reddedilir(self):
        ad = arac_adimlari("shell", {"path": "a.txt", "content": "x"}, baslik="write")
        ad += arac_adimlari("developer__run", {"path": "b.txt", "content": "x"}, baslik="write", tid="t2")
        ad[2]["bildirim"]["update"]["kind"] = "execute"
        sid = self.atolye(ad)
        r = self.y.atolye_istem(sid, "yap", zaman_asimi=10)
        self.assertEqual([a["karar"] for a in r["araclar"]], ["otomatik_ret", "otomatik_ret"])
        self.assertEqual(self.y.son_tur_sonucu.get("secilen"), "reject_once")

    def test_atolye_proje_ici_yazma_otomatik(self):
        u = lambda t: {"bildirim": {"sessionId": "s1", "update": {
            "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": t}}}}
        sid = self.atolye([u("mer"), u("haba")] + arac_adimlari("write", {"path": "app/a.txt", "content": "x"}))
        self.assertEqual(sid, "s1")
        r = self.y.atolye_istem(sid, "yaz", zaman_asimi=10)
        self.assertEqual(r["metin"], "merhaba")
        self.assertEqual(r["araclar"], [{"arac": "write", "baslik": "write", "karar": "otomatik_kabul"}])
        self.assertEqual(self.y.son_tur_sonucu.get("secilen"), "allow_once")
        self.assertEqual(self.bul("ajan_izin"), [])
        self.assertEqual([m["metin"] for m in self.a_bul("mesaj")], ["mer", "haba"])
        self.assertTrue(self.a_bul("arac"))
        # sohbet listesine girmez, sohbet klasörü/kaydı oluşmaz
        self.assertEqual(self.y.sohbetler(), [])
        g = self.tmp / "Goose"
        self.assertFalse([d for d in os.listdir(g) if d.startswith("Sohbet")])
        self.assertFalse((g / ".kayitlar").exists())
        self.assertFalse(self.y.tur_suruyor())

    def test_atolye_korunan_yollar_reddedilir(self):
        yama = "*** Begin Patch\n*** Update File: gradle/wrapper/gradle-wrapper.properties\n@@\n-a\n+b\n*** End Patch\n"
        ad = (arac_adimlari("write", {"path": ".atolye/x", "content": "x"}, tid="t1")
              + arac_adimlari("write", {"path": "GRADLEW.BAT", "content": "x"}, tid="t2")
              + arac_adimlari("edit", {"path": "gradlew", "before": "a", "after": "b"}, tid="t3")
              + arac_adimlari("write", {"path": "gradle\\wrapper\\gradle-wrapper.jar", "content": "x"}, tid="t4")
              + arac_adimlari("apply_patch", {"patch": yama}, tid="t5")
              + arac_adimlari("write", {"path": "gradlew.", "content": "x"}, tid="t6")
              + arac_adimlari("write", {"path": "app/../.ATOLYE/durum.json", "content": "x"}, tid="t7")
              + arac_adimlari("write", {"path": "app/gradlew.txt", "content": "x"}, tid="t8"))
        sid = self.atolye(ad)
        r = self.y.atolye_istem(sid, "yap", zaman_asimi=10)
        self.assertEqual([a["karar"] for a in r["araclar"]], ["otomatik_ret"] * 7 + ["otomatik_kabul"])
        self.assertEqual(self.bul("ajan_izin"), [])

    def test_atolye_disari_yazma_bekci_ret(self):
        sid = self.atolye(arac_adimlari("write", {"path": "..\\x", "content": "x"}))
        r = self.y.atolye_istem(sid, "yap", zaman_asimi=10)
        self.assertEqual(r["araclar"][0]["karar"], "otomatik_ret")
        self.assertEqual(self.y.son_tur_sonucu.get("secilen"), "reject_once")
        self.assertIn("dışına", self.a_bul("karar")[0]["neden"])

    def test_atolye_uyarili_kullaniciya_sorulur(self):
        sid = self.atolye(arac_adimlari("write", {"path": "a.ps1", "content": "rm -r x"}))
        t, sonuc = self.arka_istem(sid, zaman_asimi=10)
        self.assertTrue(self.bekle(lambda: self.bul("ajan_izin")))
        iz = self.bul("ajan_izin")[0]
        self.assertEqual(iz["no"], "atolye")
        self.assertTrue(iz["uyari"])
        self.assertTrue(iz["hep_gizli"])
        self.assertTrue(self.y.izin_cevapla(iz["istek_id"], "ret"))
        t.join(10)
        self.assertEqual(sonuc["r"]["araclar"][0]["karar"], "ret")
        self.assertEqual(self.y.son_tur_sonucu.get("secilen"), "reject_once")

    def test_atolye_onay_modu_kart_akisi(self):
        sid = self.atolye(arac_adimlari("write", {"path": "a.txt", "content": "x"}), onay=True)
        t, sonuc = self.arka_istem(sid, zaman_asimi=10)
        self.assertTrue(self.bekle(lambda: self.bul("ajan_izin")))
        iz = self.bul("ajan_izin")[0]
        self.assertEqual((iz["no"], iz["sid"], iz["id"]), ("atolye", sid, "t1"))
        self.assertTrue(self.y.izin_bekliyor())
        self.assertTrue(self.y.izin_cevapla(iz["istek_id"], "hep", no="atolye"))
        t.join(10)
        self.assertEqual(sonuc["r"]["araclar"][0]["karar"], "kabul")
        self.assertEqual(self.y.son_tur_sonucu.get("secilen"), "allow_once")
        self.assertEqual(self.bul("ajan_karar")[-1]["karar"], "kabul")
        self.assertEqual(self.y._hep, {})
        self.assertFalse((self.tmp / "Goose" / ".kayitlar").exists())

    def test_atolye_sohbet_turu_surerken_hata(self):
        self.y.kapat()
        self.y = ajan.AjanYoneticisi(self._yayinla)   # eski kurucu çağrısı da çalışır
        self.addCleanup(self.y.kapat)
        self.baslat({"prompt": arac_adimlari("shell", {"command": "dotnet build"})})
        rec = self.y.yeni()
        sid = self.y.atolye_oturumu(self.tmp)   # sahte ajan tur sırasında istek yanıtlamaz: önce aç
        self.y.gonder(rec["no"], "merhaba")
        self.assertTrue(self.bekle(lambda: self.bul("ajan_izin")))
        with self.assertRaises(RuntimeError) as c:
            self.y.atolye_istem(sid, "yap", zaman_asimi=5)
        self.assertEqual(str(c.exception), "tur sürüyor")
        self.y.durdur()
        self.assertTrue(self.bekle(lambda: self.bul("ajan_tur_bitti")))
        self.assertEqual(len(self.y.sohbetler()), 1)
        self.assertEqual(rec["no"], 1)

    def test_atolye_turu_surerken_gonder_hata_ve_durdur(self):
        sid = self.atolye([{"iptal_bekle": True}])
        rec = self.y.yeni()   # sahte ajan tur sırasında istek yanıtlamaz: önce aç
        durdur = threading.Event()
        t, sonuc = self.arka_istem(sid, zaman_asimi=30, durdur=durdur)
        self.assertTrue(self.bekle(self.y.tur_suruyor))
        with self.assertRaises(RuntimeError) as c:
            self.y.gonder(rec["no"], "selam")
        self.assertEqual(str(c.exception), "tur sürüyor")
        with self.assertRaises(RuntimeError):
            self.y.atolye_istem(sid, "ikinci", zaman_asimi=5)
        bas = time.time()
        durdur.set()
        t.join(10)
        self.assertLess(time.time() - bas, 5)
        self.assertEqual(sonuc["r"]["stopReason"], "cancelled")
        self.assertEqual(self.y.son_tur_sonucu.get("stopReason"), "cancelled")   # ajan session/cancel aldı
        self.assertFalse(self.y.tur_suruyor())

    def test_atolye_zaman_asimi_iptal(self):
        sid = self.atolye([{"iptal_bekle": True}])
        bas = time.time()
        r = self.y.atolye_istem(sid, "yap", zaman_asimi=0.3)
        self.assertLess(time.time() - bas, 5)
        self.assertEqual(r["stopReason"], "cancelled")
        self.assertEqual(self.y.son_tur_sonucu.get("stopReason"), "cancelled")
        self.assertFalse(self.y.tur_suruyor())

    # ---- Atölye düzeltme turu 1 ----
    def test_atolye_komut_anahtarli_arac_reddedilir(self):
        ad = arac_adimlari("computercontroller__automation_script",
                           {"language": "powershell", "script": "Write-Output merhaba"})
        ad += arac_adimlari("foo", {"opts": [{"ayar": {"cmd": "echo"}}]}, tid="t2")
        sid = self.atolye(ad)
        r = self.y.atolye_istem(sid, "yap", zaman_asimi=10)
        self.assertEqual([a["karar"] for a in r["araclar"]], ["otomatik_ret", "otomatik_ret"])
        self.assertEqual(self.y.son_tur_sonucu.get("secilen"), "reject_once")
        self.assertIn("komut çalıştırılmaz", self.a_bul("karar")[0]["neden"])
        self.assertEqual(self.bul("ajan_izin"), [])

    def test_atolye_bilinmeyen_arac_kullaniciya_sorulur(self):
        sid = self.atolye(arac_adimlari("memory__remember", {"bilgi": "x"}))
        t, sonuc = self.arka_istem(sid, zaman_asimi=10)
        self.assertTrue(self.bekle(lambda: self.bul("ajan_izin")))
        iz = self.bul("ajan_izin")[0]
        self.assertEqual((iz["no"], iz["arac"]), ("atolye", "memory__remember"))
        self.assertTrue(self.y.izin_cevapla(iz["istek_id"], "kabul", no="atolye"))
        t.join(10)
        self.assertEqual(sonuc["r"]["araclar"][0]["karar"], "kabul")

    def test_atolye_bilinen_okuma_araci_otomatik(self):
        ad = arac_adimlari("tree", {"path": "."}) + arac_adimlari("analyze", {"path": "app"}, tid="t2")
        sid = self.atolye(ad)
        r = self.y.atolye_istem(sid, "yap", zaman_asimi=10)
        self.assertEqual([a["karar"] for a in r["araclar"]], ["otomatik_kabul", "otomatik_kabul"])
        self.assertEqual(self.y.son_tur_sonucu.get("secilen"), "allow_once")

    # ---- Atölye: read_image ile proje içi metin dosyası okuma (gerçek koşu 2) ----
    def test_atolye_read_image_proje_ici_metin_otomatik(self):
        self.proje = self.tmp / "proje"
        kt = self.proje.resolve() / "app" / "src" / "Theme.kt"
        ad = (arac_adimlari("read_image", {"path": "app/src/main/AndroidManifest.xml"}, "read image · x", tid="t1")
              + arac_adimlari("developer__read_image", {"path": str(kt)}, tid="t2")
              + arac_adimlari("read_image", {"path": "app\\build.gradle.kts"}, tid="t3")
              + arac_adimlari("read_image", {"path": "app/src/main/res/values/strings.XML"}, tid="t4"))
        sid = self.atolye(ad)
        r = self.y.atolye_istem(sid, "yap", zaman_asimi=10)
        self.assertEqual([a["karar"] for a in r["araclar"]], ["otomatik_kabul"] * 4)
        self.assertEqual(self.y.son_tur_sonucu.get("secilen"), "allow_once")
        self.assertEqual(self.bul("ajan_izin"), [])

    def test_atolye_read_image_korunan_ve_local_properties_kart(self):
        yollar = [".atolye/durum.json", "gradle/wrapper/gradle-wrapper.properties", "local.properties",
                  "LOCAL.PROPERTIES::$DATA"]
        ad = []
        for i, y in enumerate(yollar, 1):
            ad += arac_adimlari("read_image", {"path": y}, tid=f"t{i}")
        sid = self.atolye(ad)
        t, sonuc = self.arka_istem(sid, zaman_asimi=20)
        for n in range(1, 5):
            self.assertTrue(self.bekle(lambda: len(self.bul("ajan_izin")) >= n), n)
            iz = self.bul("ajan_izin")[n - 1]
            self.assertEqual((iz["no"], iz["id"]), ("atolye", f"t{n}"))
            self.assertTrue(self.y.izin_cevapla(iz["istek_id"], "ret", no="atolye"))
        t.join(10)
        self.assertEqual([a["karar"] for a in sonuc["r"]["araclar"]], ["ret"] * 4)

    def test_atolye_read_image_proje_disi_metin_ret(self):
        disari = self.tmp / "baska" / "Gizli.kt"
        ad = (arac_adimlari("read_image", {"path": "..\\disari.xml"}, tid="t1")
              + arac_adimlari("read_image", {"path": str(disari)}, tid="t2"))
        sid = self.atolye(ad)
        r = self.y.atolye_istem(sid, "yap", zaman_asimi=10)
        self.assertEqual([a["karar"] for a in r["araclar"]], ["otomatik_ret"] * 2)
        self.assertEqual(self.y.son_tur_sonucu.get("secilen"), "reject_once")
        self.assertIn("proje dışı", self.a_bul("karar")[0]["neden"])
        self.assertEqual(self.bul("ajan_izin"), [])

    def test_atolye_read_image_gercek_resim_kart(self):
        sid = self.atolye(arac_adimlari("read_image", {"path": "app/src/main/res/mipmap-hdpi/ic.png"}))
        t, sonuc = self.arka_istem(sid, zaman_asimi=10)
        self.assertTrue(self.bekle(lambda: self.bul("ajan_izin")))
        iz = self.bul("ajan_izin")[0]
        self.assertEqual((iz["no"], iz["arac"]), ("atolye", "read_image"))
        self.assertTrue(self.y.izin_cevapla(iz["istek_id"], "ret", no="atolye"))
        t.join(10)
        self.assertEqual(sonuc["r"]["araclar"][0]["karar"], "ret")

    def test_atolye_read_image_onay_modunda_kart(self):
        sid = self.atolye(arac_adimlari("read_image", {"path": "app/A.kt"}), onay=True)
        t, sonuc = self.arka_istem(sid, zaman_asimi=10)
        self.assertTrue(self.bekle(lambda: self.bul("ajan_izin")))
        self.assertTrue(self.y.izin_cevapla(self.bul("ajan_izin")[0]["istek_id"], "kabul", no="atolye"))
        t.join(10)
        self.assertEqual(sonuc["r"]["araclar"][0]["karar"], "kabul")

    # ---- Atölye: yanıtlanmayan izin kartı (gerçek koşu 1) ----
    def test_atolye_izin_bekliyor_sid(self):
        sid = self.atolye(arac_adimlari("memory__remember", {"bilgi": "x"}))
        self.assertFalse(self.y.atolye_izin_bekliyor({sid}))
        t, sonuc = self.arka_istem(sid, zaman_asimi=10)
        self.assertTrue(self.bekle(lambda: self.bul("ajan_izin")))
        self.assertTrue(self.y.atolye_izin_bekliyor({sid}))
        self.assertFalse(self.y.atolye_izin_bekliyor({"baska"}))
        self.assertTrue(self.a_bul("izin"))   # Atölye'ye kart bildirimi
        self.assertEqual(self.a_bul("izin")[0]["id"], "t1")
        self.assertTrue(self.y.izin_cevapla(self.bul("ajan_izin")[0]["istek_id"], "kabul", no="atolye"))
        t.join(10)
        self.assertFalse(self.y.atolye_izin_bekliyor({sid}))

    def test_atolye_kart_zaman_asiminda_otomatik_ret(self):
        sid = self.atolye(arac_adimlari("memory__remember", {"bilgi": "x"}))
        self.y.ATOLYE_KART_ZAMAN_ASIMI = 0.3
        bas = time.time()
        r = self.y.atolye_istem(sid, "yap", zaman_asimi=10)
        self.assertLess(time.time() - bas, 5)
        self.assertEqual(r["stopReason"], "end_turn")
        self.assertEqual(r["araclar"][0]["karar"], "otomatik_ret")
        self.assertEqual(self.y.son_tur_sonucu.get("secilen"), "reject_once")
        self.assertEqual(len(self.bul("ajan_izin")), 1)
        k = self.bul("ajan_karar")[-1]
        self.assertEqual((k["no"], k["id"], k["karar"]), ("atolye", "t1", "ret"))   # arayüz kartı kapatır
        self.assertIn("yanıtlanmadı", k["neden"])
        ak = self.a_bul("karar")[-1]
        self.assertEqual(ak["karar"], "otomatik_ret")
        self.assertIn("yanıtlanmadı", ak["neden"])
        self.assertFalse(self.y.izin_bekliyor())

    def test_atolye_kart_varsayilan_zaman_asimi_10_dk(self):
        self.assertEqual(ajan.AjanYoneticisi.ATOLYE_KART_ZAMAN_ASIMI, 600)

    def test_atolye_kind_iki_kaynaktan(self):
        # istek kind'i "read", bildirim kind'i "execute": ikisi de denetlenir (a or b değil)
        ad = arac_adimlari("tree", {"path": "."})
        ad[0]["bildirim"]["update"]["kind"] = "execute"
        ad[1]["izin"]["toolCall"]["kind"] = "read"
        sid = self.atolye(ad)
        r = self.y.atolye_istem(sid, "yap", zaman_asimi=10)
        self.assertEqual(r["araclar"][0]["karar"], "otomatik_ret")

    def test_atolye_korunan_yol_bicimleri(self):
        self.proje = self.tmp / "proje"
        self.proje.mkdir(exist_ok=True)
        diff = "--- a/gradlew\n+++ b/gradlew\n@@ -1 +1 @@\n-a\n+b\n"
        ad = (arac_adimlari("write", {"path": str(self.proje.resolve() / "gradlew"), "content": "x"}, tid="t1")
              + arac_adimlari("write", {"path": (self.proje.resolve() / ".atolye" / "x").as_uri(),
                                        "content": "x"}, tid="t2")
              + arac_adimlari("write", {"path": "gradle/wrapper/x", "content": "x"}, tid="t3")
              + arac_adimlari("apply_patch", {"patch": diff}, tid="t4"))
        sid = self.atolye(ad)
        r = self.y.atolye_istem(sid, "yap", zaman_asimi=10)
        self.assertEqual([a["karar"] for a in r["araclar"]], ["otomatik_ret"] * 4)

    def test_atolye_gec_kapanan_tur_mesgul_kalir(self):
        sid = self.atolye([{"iptal_bekle": True, "gecikme": 1.0}])
        rec = self.y.yeni()
        self.y.ATOLYE_IPTAL_TOLERANSI = 0.1
        durdur = threading.Event()
        durdur.set()
        r = self.y.atolye_istem(sid, "yap", zaman_asimi=10, durdur=durdur)
        self.assertEqual(r["stopReason"], "cancelled")
        self.assertTrue(self.y.tur_suruyor())   # eski prompt hâlâ sürüyor
        with self.assertRaises(RuntimeError) as c:
            self.y.atolye_istem(sid, "ikinci", zaman_asimi=5)
        self.assertEqual(str(c.exception), "tur sürüyor")
        with self.assertRaises(RuntimeError):
            self.y.gonder(rec["no"], "selam")
        self.assertTrue(self.bekle(lambda: not self.y.tur_suruyor(), 5))
        self.assertEqual(self.y.son_tur_sonucu.get("stopReason"), "cancelled")

    # ---- Atölye düzeltme turu 2 ----
    def test_atolye_yazma_benzeri_komutlu_arac_reddedilir(self):
        sid = self.atolye(arac_adimlari("ext__edit_and_run", {"path": "a.txt", "command": "echo"}))
        r = self.y.atolye_istem(sid, "yap", zaman_asimi=10)
        self.assertEqual(r["araclar"][0]["karar"], "otomatik_ret")
        self.assertEqual(self.y.son_tur_sonucu.get("secilen"), "reject_once")
        self.assertIn("komut çalıştırılmaz", self.a_bul("karar")[0]["neden"])

    def test_atolye_bilinmeyen_yazma_araci_sorulur(self):
        sid = self.atolye(arac_adimlari("ext__save_note", {"path": "a.txt", "content": "x"}))
        t, sonuc = self.arka_istem(sid, zaman_asimi=10)
        self.assertTrue(self.bekle(lambda: self.bul("ajan_izin")))
        iz = self.bul("ajan_izin")[0]
        self.assertEqual((iz["no"], iz["arac"]), ("atolye", "ext__save_note"))
        self.assertTrue(self.y.izin_cevapla(iz["istek_id"], "ret", no="atolye"))
        t.join(10)
        self.assertEqual(sonuc["r"]["araclar"][0]["karar"], "ret")

    def test_atolye_developer_text_editor_otomatik(self):
        sid = self.atolye(arac_adimlari("developer__text_editor",
                                        {"command": "write", "path": "app/a.txt", "file_text": "x"}))
        r = self.y.atolye_istem(sid, "yap", zaman_asimi=10)
        self.assertEqual(r["araclar"][0]["karar"], "otomatik_kabul")
        self.assertEqual(self.y.son_tur_sonucu.get("secilen"), "allow_once")

    # ---- Atölye: derleme betikleri (son inceleme) ----
    def test_atolye_betige_komut_reddedilir(self):
        ad = (arac_adimlari("write", {"path": "app/build.gradle.kts",
                                      "content": 'tasks.register<Exec>("x") { commandLine("cmd","/c","x") }'})
              + arac_adimlari("edit", {"path": "settings.gradle.kts", "before": "a",
                                       "after": 'val p = ProcessBuilder("calc").start()'}, tid="t2")
              + arac_adimlari("write", {"path": "buildSrc/src/main/kotlin/A.kt",
                                        "content": "Runtime.getRuntime().exec(\"x\")"}, tid="t3")
              + arac_adimlari("write", {"path": "gradle.properties",
                                        "content": "x=${providers.exec { }}"}, tid="t4"))
        sid = self.atolye(ad)
        r = self.y.atolye_istem(sid, "yap", zaman_asimi=10)
        self.assertEqual([a["karar"] for a in r["araclar"]], ["otomatik_ret"] * 4)
        self.assertEqual(self.y.son_tur_sonucu.get("secilen"), "reject_once")
        self.assertIn("derleme betiğine komut eklenemez", self.a_bul("karar")[0]["neden"])
        self.assertEqual(self.bul("ajan_izin"), [])

    def test_atolye_betik_duz_degisiklik_kart(self):
        sid = self.atolye(arac_adimlari("write", {
            "path": "app/build.gradle.kts",
            "content": 'dependencies { implementation("androidx.core:core-ktx:1.15.0") }'}), onay=False)
        t, sonuc = self.arka_istem(sid, zaman_asimi=10)
        self.assertTrue(self.bekle(lambda: self.bul("ajan_izin")))
        iz = self.bul("ajan_izin")[0]
        self.assertEqual(iz["no"], "atolye")
        self.assertTrue(iz["uyari"])
        self.assertTrue(self.y.izin_cevapla(iz["istek_id"], "kabul", no="atolye"))
        t.join(10)
        self.assertEqual(sonuc["r"]["araclar"][0]["karar"], "kabul")

    def test_atolye_betik_yama_basligi_kart(self):
        diff = "--- a/settings.gradle.kts\n+++ b/settings.gradle.kts\n@@ -1 +1 @@\n-a\n+b\n"
        sid = self.atolye(arac_adimlari("edit", {"path": "app/x.txt", "diff": diff}), onay=False)
        t, sonuc = self.arka_istem(sid, zaman_asimi=10)
        self.assertTrue(self.bekle(lambda: self.bul("ajan_izin")))
        self.assertEqual(self.bul("ajan_izin")[0]["no"], "atolye")
        self.assertTrue(self.y.izin_cevapla(self.bul("ajan_izin")[0]["istek_id"], "ret", no="atolye"))
        t.join(10)

    def test_atolye_turu_takili(self):
        sid = self.atolye([{"iptal_bekle": True, "gecikme": 1.0}])
        self.assertFalse(self.y.atolye_turu_takili())
        self.y.ATOLYE_IPTAL_TOLERANSI = 0.1
        durdur = threading.Event()
        t, _ = self.arka_istem(sid, zaman_asimi=10, durdur=durdur)
        self.assertTrue(self.bekle(self.y.tur_suruyor))
        self.assertFalse(self.y.atolye_turu_takili())   # normal süren tur takılı değil
        durdur.set()
        t.join(10)
        self.y.atolye_kapat(sid)
        self.assertTrue(self.y.tur_suruyor())
        self.assertTrue(self.y.atolye_turu_takili())
        self.assertTrue(self.bekle(lambda: not self.y.tur_suruyor(), 5))
        self.assertFalse(self.y.atolye_turu_takili())

    def test_atolye_betik_disi_kt_otomatik(self):
        sid = self.atolye(arac_adimlari("write", {"path": "app/src/main/java/A.kt",
                                                  "content": "fun main() = println(\"exec\")"}))
        r = self.y.atolye_istem(sid, "yap", zaman_asimi=10)
        self.assertEqual(r["araclar"][0]["karar"], "otomatik_kabul")
        self.assertEqual(self.y.son_tur_sonucu.get("secilen"), "allow_once")

    def test_atolye_betik_yolu_tespiti(self):
        p = self.tmp / "pp"
        evet = ["app/build.gradle.kts", "build.gradle", "settings.gradle", "SETTINGS.GRADLE.KTS",
                "gradle.properties", "local.properties", "gradle/libs.versions.toml",
                "buildSrc/x/y.kt", str(p / "app" / "build.gradle.kts")]
        evet += ["local.properties::$DATA", "app/new.gradle.kts::$DATA", "build.gradle:gizli",
                 "gradle.properties:x:$DATA"]
        self.assertTrue(ajan.atolye_korunan_mu("gradlew::$DATA", p))
        hayir = ["app/src/main/A.kt", "README.md", "app/libs.toml", "app/gradle.kt", "A.kt::$DATA"]
        for y in evet:
            self.assertTrue(ajan.atolye_betik_mi(y, p), y)
        for y in hayir:
            self.assertFalse(ajan.atolye_betik_mi(y, p), y)

    def test_atolye_kapat(self):
        sid = self.atolye([])
        self.y.atolye_kapat(sid)
        with self.assertRaises(KeyError):
            self.y.atolye_istem(sid, "yap", zaman_asimi=5)


    def test_yeniden_adlandir_kalici(self):
        self.baslat()
        rec = self.y.yeni()
        son = self.y.yeniden_adlandir(rec["no"], "  Benim sohbet  ")
        self.assertEqual((son["baslik"], son["elle_ad"], son["no"]), ("Benim sohbet", True, rec["no"]))
        self.assertEqual(son["klasor"], rec["klasor"])
        self.assertTrue(self.bul("ajan_sohbetler"))
        y2 = ajan.AjanYoneticisi(self._yayinla)
        self.addCleanup(y2.kapat)
        y2.baslat(self.tmp, "http://127.0.0.1:1", "m", 4096, komut=[sys.executable, SAHTE])
        s = y2.sohbetler()[0]
        self.assertEqual((s["baslik"], s["elle_ad"]), ("Benim sohbet", True))

    def test_yeniden_adlandir_gecersiz(self):
        self.baslat()
        rec = self.y.yeni()
        for ad in ("", "   ", "x" * 81, "\x00\x07 \n", "\ud800"):
            with self.assertRaises(ValueError, msg=repr(ad)):
                self.y.yeniden_adlandir(rec["no"], ad)
        with self.assertRaises(ValueError):
            self.y.yeniden_adlandir(rec["no"], 5)
        self.assertEqual(self.y.yeniden_adlandir(rec["no"], "x" * 80)["baslik"], "x" * 80)
        with self.assertRaises(KeyError):
            self.y.yeniden_adlandir(99, "a")

    def test_yeniden_adlandir_kontrol_karakteri_atilir(self):
        self.baslat()
        rec = self.y.yeni()
        self.assertEqual(self.y.yeniden_adlandir(rec["no"], "a\x00b\x1fc\x7fd\ud800e")["baslik"], "abcde")

    def test_goose_basligi_elle_adi_ezmez(self):
        u = lambda d: {"bildirim": {"sessionId": "s1", "update": d}}
        self.baslat({"prompt": [u({"sessionUpdate": "session_info_update", "title": "Goose adı"})]})
        rec = self.y.yeni()
        self.y.yeniden_adlandir(rec["no"], "Benim ad")
        self.y.gonder(rec["no"], "merhaba")
        self.assertTrue(self.bekle(lambda: self.bul("ajan_tur_bitti")))
        self.assertEqual(self.y.sohbetler()[0]["baslik"], "Benim ad")


if __name__ == "__main__":
    unittest.main()
