import json
import shutil
import tempfile
import unittest
from pathlib import Path

import ajan


class BekciTestleri(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bekci_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.T = self.tmp / "Sohbet 1"
        self.T.mkdir()
        self.K = ajan.kurallari_oku(self.tmp / "ajan-kurallar.json")

    def shell(self, komut, hep=None):
        return ajan.degerlendir("shell", {"command": komut}, self.T, self.K, hep or set())

    def yaz(self, girdi, arac="write", hep=None):
        return ajan.degerlendir(arac, girdi, self.T, self.K, hep or set())

    # --- kurallar dosyası ---
    def test_kurallar_dosyasi_yoksa_yazilir(self):
        yol = self.tmp / "yeni" / "ajan-kurallar.json"
        k = ajan.kurallari_oku(yol)
        self.assertTrue(yol.exists())
        self.assertEqual(k["hep_kabul_yasak_araclar"], [])
        self.assertEqual(k["kara_liste"], ajan.VARSAYILAN_KURALLAR["kara_liste"])
        self.assertEqual(json.loads(yol.read_text(encoding="utf-8")), k)
        self.assertNotIn(b"\r\n", yol.read_bytes())

    def test_kurallar_dosyasi_varsa_okunur(self):
        yol = self.tmp / "k.json"
        yol.write_text(json.dumps({"kara_liste": ["zarar"], "hep_kabul_yasak_araclar": ["shell"]}),
                       encoding="utf-8")
        k = ajan.kurallari_oku(yol)
        self.assertEqual(k["kara_liste"], ["zarar"])
        self.assertEqual(self.shell("zarar ver").tur, "sor")  # varsayılan K, özel değil
        r = ajan.degerlendir("shell", {"command": "zarar ver"}, self.T, k, set())
        self.assertEqual(r.tur, "ret")

    def test_bozuk_kural_dosyasi_varsayilana_doner(self):
        yol = self.tmp / "k.json"
        yol.write_text("{bozuk", encoding="utf-8")
        k = ajan.kurallari_oku(yol)
        self.assertEqual(k["kara_liste"], ajan.VARSAYILAN_KURALLAR["kara_liste"])

    # --- kara liste ---
    def test_kara_liste_ret(self):
        for komut in [
            "del *.cs",
            "Remove-Item -Recurse x",
            "rmdir /s /q build",
            "rd x",
            "python -c \"import shutil; shutil.rmtree('a')\"",
            "format C:",
            "cmd /c \"dir & del a.txt\"",
            "Get-ChildItem | ri",
            "rm -rf x",
            "git clean -fdx",
            "git push origin main --force",
            "echo x && erase a",
            "python -c \"import os; os.remove('a')\"",
            "python -c \"from pathlib import Path; Path('a').unlink()\"",
        ]:
            with self.subTest(komut=komut):
                r = self.shell(komut)
                self.assertEqual(r.tur, "ret")
                self.assertTrue(r.neden)

    def test_yanlis_pozitif_yok(self):
        for komut in [
            "dotnet format",
            "npm run format",
            "echo model > a.txt",
            "dotnet build",
            "git status",
            "type readme.md",
        ]:
            with self.subTest(komut=komut):
                r = self.shell(komut)
                self.assertEqual(r.tur, "sor")
                self.assertIsNone(r.uyari)

    def test_tirnak_ici_metin_de_taranir(self):
        # Bilinçli katılık: tırnak içindeki 'rm' de eşleşir (yanlış pozitif, yanlış negatife yeğ).
        self.assertEqual(self.shell("python -c \"print('rm')\"").tur, "ret")

    # --- yazma araçları: klasör sınırı ---
    def test_yazma_yol_siniri(self):
        self.assertEqual(self.yaz({"path": "a\\b.txt", "content": "x"}).tur, "sor")
        self.assertEqual(self.yaz({"path": "..\\x.txt"}).tur, "ret")
        self.assertEqual(self.yaz({"path": "C:\\Windows\\x"}).tur, "ret")
        self.assertEqual(self.yaz({"path": "%USERPROFILE%\\x"}).tur, "ret")
        self.assertEqual(self.yaz({"path": "~\\x"}).tur, "ret")
        self.assertEqual(self.yaz({"path": "C:/Users/../Windows/x"}).tur, "ret")
        self.assertEqual(self.yaz({"path": str(self.T).upper() + "\\ok.txt"}).tur, "sor")
        self.assertEqual(self.yaz({"path": "sub\\..\\ok.txt"}).tur, "sor")

    def test_yazma_turu_araclar(self):
        for arac in ["write", "edit", "str_replace", "text_editor", "file_write", "multi_edit"]:
            with self.subTest(arac=arac):
                self.assertEqual(self.yaz({"path": "..\\x"}, arac=arac).tur, "ret")
        # yazma türü olmayan araç yol sınırına tabi değil
        self.assertEqual(self.yaz({"path": "..\\x"}, arac="tree").tur, "sor")

    def test_yazma_icerik_taramasi(self):
        r = self.yaz({"path": "t.py", "content": "import shutil\nshutil.rmtree('.')"})
        self.assertEqual(r.tur, "sor")
        self.assertTrue(r.uyari)
        self.assertIs(r.hep_gizli, True)
        # içerik taraması yalnızca yazma türünde; temiz içerik uyarısız
        r2 = self.yaz({"path": "t.txt", "content": "merhaba model"})
        self.assertIsNone(r2.uyari)
        self.assertIs(r2.hep_gizli, False)

    # --- shell: klasör dışı ---
    def test_shell_klasor_disi_uyari(self):
        r = self.shell("dir C:\\Users")
        self.assertEqual(r.tur, "sor")
        self.assertTrue(r.uyari)
        self.assertIs(r.hep_gizli, True)
        r = self.shell("\"C:\\Program Files\\dotnet\\dotnet.exe\" build")
        self.assertEqual(r.tur, "sor")
        self.assertTrue(r.uyari)

    def test_komutta_disari_yol(self):
        f = ajan.komutta_disari_yol
        T = self.T
        self.assertTrue(f("dir C:\\Users", T))
        self.assertTrue(f("type C:/Windows/win.ini", T))
        self.assertTrue(f("copy a \\\\sunucu\\paylasim", T))
        self.assertTrue(f("cd ..\\x", T))
        self.assertTrue(f("cat ../x", T))
        self.assertTrue(f("dir ~", T))
        self.assertTrue(f("dir ~\\x", T))
        self.assertTrue(f("dir %USERPROFILE%", T))
        self.assertTrue(f("\"C:\\Program Files\\dotnet\\dotnet.exe\" build", T))
        self.assertFalse(f("dotnet build", T))
        self.assertFalse(f("type a\\b.txt", T))
        self.assertFalse(f("type sub\\..\\b.txt", T))
        self.assertFalse(f("dir \"%s\\a.txt\"" % T, T))  # boşluklu cwd, içeride
        self.assertFalse(f("dir %s" % str(T).upper(), T))
        self.assertFalse(f("dotnet --version", T))

    def test_yol_icinde_mi(self):
        T = self.T
        self.assertTrue(ajan.yol_icinde_mi("a\\b.txt", T))
        self.assertTrue(ajan.yol_icinde_mi(str(T), T))
        self.assertTrue(ajan.yol_icinde_mi(str(T).lower() + "\\x", T))
        self.assertFalse(ajan.yol_icinde_mi("..\\x", T))
        self.assertFalse(ajan.yol_icinde_mi(str(T) + "2\\x", T))  # önek tuzağı
        self.assertFalse(ajan.yol_icinde_mi("%BU_DEGISKEN_YOK_123%\\x", T))

    # --- hep kabul ---
    def test_hep_kabul(self):
        hep = {"shell"}
        self.assertEqual(self.shell("dotnet build", hep).tur, "kabul")
        self.assertEqual(self.shell("del a", hep).tur, "ret")
        r = self.shell("dir C:\\Users", hep)
        self.assertEqual(r.tur, "sor")
        self.assertIs(r.hep_gizli, True)
        self.assertEqual(self.shell("dotnet build").tur, "sor")
        self.assertEqual(self.shell("dotnet build", {"write"}).tur, "sor")

    def test_hep_kabul_yasak_arac(self):
        k = {"kara_liste": self.K["kara_liste"], "hep_kabul_yasak_araclar": ["shell"]}
        r = ajan.degerlendir("shell", {"command": "dotnet build"}, self.T, k, {"shell"})
        self.assertEqual(r.tur, "sor")
        self.assertIs(r.hep_gizli, True)

    def test_hep_kabul_yazmada_klasor_siniri_calisir(self):
        self.assertEqual(self.yaz({"path": "..\\x"}, hep={"write"}).tur, "ret")
        self.assertEqual(self.yaz({"path": "a.txt"}, hep={"write"}).tur, "kabul")

    def test_eksik_girdi_cokmez(self):
        self.assertEqual(ajan.degerlendir("shell", {}, self.T, self.K, set()).tur, "sor")
        self.assertEqual(ajan.degerlendir("write", {}, self.T, self.K, set()).tur, "sor")
        self.assertEqual(ajan.degerlendir("tree", {"path": None}, self.T, self.K, set()).tur, "sor")


if __name__ == "__main__":
    unittest.main()
