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

    # --- güvenlik turu 1: atlatmalar (hep_kabul={arac} iken asla "kabul" olmamalı) ---
    def guvenli(self, arac, girdi, ret_beklenen=None):
        r = ajan.degerlendir(arac, girdi, self.T, self.K, {arac})
        self.assertNotEqual(r.tur, "kabul", (arac, girdi))
        if ret_beklenen is True:
            self.assertEqual(r.tur, "ret", (arac, girdi))
        elif ret_beklenen is False:
            self.assertEqual(r.tur, "sor", (arac, girdi))
            self.assertTrue(r.uyari, (arac, girdi))
            self.assertIs(r.hep_gizli, True)
        return r

    def test_bozuk_girdi_asla_kabul_olmaz(self):
        self.guvenli("shell", {"command": ["rm", "-rf", "x"]}, True)
        self.guvenli("shell", "rm -rf x", True)
        self.guvenli("shell", {"cmd": "rm -rf x"}, True)
        self.guvenli("automation_script", {"script": "Remove-Item -Recurse x"}, True)
        self.guvenli("shell", {"command": {"a": ["del", "x"]}}, True)
        self.guvenli("shell", None, False)
        self.guvenli("shell", "dotnet build", False)
        self.guvenli("shell", {"command": None}, False)
        self.guvenli("shell", {"command": 123}, False)
        self.guvenli("shell", {}, False)
        # liste biçimli zararsız komut normal işlenir
        r = ajan.degerlendir("shell", {"command": ["dotnet", "build"]}, self.T, self.K, {"shell"})
        self.assertEqual(r.tur, "kabul")

    def test_kabuk_kacislari(self):
        for komut in ["^d^e^l a.txt", "d^el a.txt", "`r`m x", "Re`move-Item x", 'R""m x',
                      "R''m x", 'd"e"l a', "powershell -enc UgBlAA==", "powershell -EncodedCommand UgBl",
                      "pwsh -ec UgBl"]:
            with self.subTest(komut=komut):
                self.guvenli("shell", {"command": komut}, True)

    def test_yeni_kara_liste_desenleri(self):
        for komut in ["git push -f origin main", "git push origin +main", "git push origin main --force",
                      "git -C . clean -fdx", "git reset --hard",
                      "python -c \"import os;os.removedirs('a')\"",
                      "python -c \"from pathlib import Path;Path('a').rmdir()\"",
                      "[IO.File]::Delete('a')", "[IO.Directory]::Delete('d',$true)",
                      "Get-ChildItem | % { $_.Delete() }", "robocopy empty . /MIR",
                      "robocopy a b /PURGE", "Restart-Computer", "Stop-Computer", "Clear-Content a.cs"]:
            with self.subTest(komut=komut):
                self.guvenli("shell", {"command": komut}, True)

    def test_mutlak_yol_kacaklari_uyari(self):
        T = str(self.T)
        for komut in ["echo x > \\Windows\\x.txt", "copy a \\Users\\Public\\", "cd \\ && echo x > a.txt",
                      "cd \\", "copy a.txt D:", "cd /d D: && echo x > a.txt", "cd.. & echo x > a.txt",
                      "cd ..", "echo x > $HOME\\x.txt", "echo x > ${env:USERPROFILE}\\x.txt",
                      "Move-Item x $env:TEMP", "Set-ItemProperty HKCU:\\Software\\x -Name a -Value 1",
                      "dir HKLM:\\", "dir Env:", "^d^i^r C:\\Users",
                      'echo x > "%s - Kopya\\a.txt"' % T, 'echo x > "%s.bak\\a.txt"' % T,
                      'echo x > "%sx\\a.txt"' % T]:
            with self.subTest(komut=komut):
                self.guvenli("shell", {"command": komut}, False)

    def test_kardes_klasor_ve_ici_yollar(self):
        T = str(self.T)
        self.assertTrue(ajan.komutta_disari_yol('type "%s - Kopya\\a.txt"' % T, self.T))
        self.assertTrue(ajan.komutta_disari_yol('type "%s.bak\\a.txt"' % T, self.T))
        self.assertFalse(ajan.komutta_disari_yol('type "%s\\a.txt"' % T, self.T))
        self.assertFalse(ajan.komutta_disari_yol('cd "%s"' % T, self.T))
        self.assertFalse(ajan.komutta_disari_yol('type "%s\\sub\\..\\a.txt"' % T, self.T))
        self.assertTrue(ajan.komutta_disari_yol('type "%s\\..\\a.txt"' % T, self.T))

    def test_yazma_araci_yol_belirsiz_asla_kabul_olmaz(self):
        for girdi in [{"filename": "..\\x"}, {"file": "..\\x"}, {"path": ["..\\x"]}]:
            with self.subTest(girdi=girdi):
                self.guvenli("write", girdi, True)
        for girdi in [{"path": None}, {"content": "x"}, {}]:
            with self.subTest(girdi=girdi):
                self.guvenli("write", girdi, False)
        for arac in ["create_file", "save", "apply_patch", "developer__text_editor", "str_replace"]:
            with self.subTest(arac=arac):
                self.guvenli(arac, {"path": "..\\x"}, True)
        self.assertEqual(self.yaz({"path": "D:x.txt"}).tur, "ret")
        self.assertEqual(self.yaz({"path": "a.txt:..\\..\\x"}).tur, "ret")

    def test_gecersiz_regex_kaydedilir_varsayilanlar_kalir(self):
        yol = self.tmp / "g.json"
        yol.write_text(json.dumps({"kara_liste": ["(acik", "zarar"]}), encoding="utf-8")
        k = ajan.kurallari_oku(yol)
        self.assertEqual(k["gecersiz_desenler"], ["(acik"])
        self.assertIn("zarar", k["kara_liste"])
        for d in ajan.VARSAYILAN_KURALLAR["kara_liste"]:
            self.assertIn(d, k["kara_liste"])
        # doğrudan verilen geçersiz desen varsayılanları devre dışı bırakmaz
        k2 = {"kara_liste": ["(acik"], "hep_kabul_yasak_araclar": []}
        self.assertEqual(ajan.degerlendir("shell", {"command": "del a"}, self.T, k2, set()).tur, "ret")

    def test_yanlis_pozitif_yeni_kurallarla_da_yok(self):
        for komut in ["dotnet format", "npm run format", "dotnet build", "git status", "type readme.md",
                      "echo model > a.txt", "dotnet new console -n Sayac", "cd Sayac && dotnet run",
                      "git commit -m \"confirm order\"", "dotnet build -p:Configuration=Release",
                      "dotnet add package Microsoft.Extensions.Logging", "git push origin main",
                      "dotnet test --no-build", 'cd "%s"' % self.T]:
            with self.subTest(komut=komut):
                r = self.shell(komut)
                self.assertEqual((r.tur, r.uyari), ("sor", None))

    # --- güvenlik turu 2 ---
    def hep_temiz(self, arac, girdi):
        r = ajan.degerlendir(arac, girdi, self.T, self.K, {arac})
        self.assertEqual((r.tur, r.uyari, r.hep_gizli), ("kabul", None, False), (arac, girdi))

    def test_powershell_parametre_onekleri(self):
        for komut in ["powershell -e UgBlAG0A", "powershell -en UgBl", "powershell -enco UgBl",
                      "powershell -encodedc UgBl", "powershell –enc UgBl", "powershell —e UgBl",
                      "powershell /enc UgBl", "powershell -EnC UgBl", "pwsh.exe -NoProfile -e UgBl"]:
            with self.subTest(komut=komut):
                self.guvenli("shell", {"command": komut}, True)
        r = self.shell("powershell -NoProfile -Command Get-Date")
        self.assertEqual((r.tur, r.uyari), ("sor", None))

    def test_system_io_delete_ve_yeni_desenler(self):
        for komut in ["[System.IO.File]::Delete('a')", "[System.IO.Directory]::Delete('d',$true)",
                      "Get-ChildItem | % Delete", "clc a.cs", "git -c x=y clean -fdx",
                      "git reset -q --hard", "python -c \"__import__('os').remove('a')\"",
                      "git push origin --delete dal", "git push origin :dal", "git push -d origin dal",
                      "git branch -D dal", "iex $x", "Invoke-Expression $x"]:
            with self.subTest(komut=komut):
                self.guvenli("shell", {"command": komut}, True)
        self.guvenli("shell", {"command": "&('r'+'m') x"}, False)

    def test_cd_bitisik_ve_cikis(self):
        B = "\\"
        for komut in ["cd" + B, "cd" + B + "Windows && echo x > a.txt", "chdir" + B, "cd.." + B + "..",
                      "cd.." + B + "x", "cd -", "popd", "pushd" + B + "x"]:
            with self.subTest(komut=komut):
                self.guvenli("shell", {"command": komut}, False)

    def test_cwd_tirnakli_yanlis_uyari_yok(self):
        T = str(self.T)
        for komut in ['cd "%s" && dotnet build' % T, 'dir "%s" /b' % T,
                      'dotnet run --project "%s"' % T]:
            with self.subTest(komut=komut):
                self.hep_temiz("shell", {"command": komut})
        self.guvenli("shell", {"command": 'dir "%s - Kopya" /b' % T}, False)

    def test_kullanilabilirlik_yanlis_pozitifleri(self):
        for komut in ["dotnet build /p:Configuration=Release", "dotnet build /nologo",
                      "msbuild /t:Rebuild", "git log --format=%h:%s", 'echo "A: 1"',
                      'git commit -m "env: add config"', 'echo -e "\\n"', 'git grep "\\bfoo"',
                      "dotnet build -p:Configuration=Release", "dotnet run --urls http://localhost:5000",
                      "git push -u origin main", "dotnet format", "npm run format",
                      "cd Sayac && dotnet run", "dotnet test && (echo ok)"]:
            with self.subTest(komut=komut):
                self.hep_temiz("shell", {"command": komut})
        # gerçek sürücü belirteçleri yine uyarır
        self.guvenli("shell", {"command": "cd /d D:"}, False)
        self.guvenli("shell", {"command": 'cd /d "D:"'}, False)
        self.guvenli("shell", {"command": "dir Env:"}, False)

    def test_komut_olmayan_alanlarda_kara_liste_sadece_uyari(self):
        for arac, girdi in [("read_file", {"path": "src/rd/x.cs"}), ("search", {"pattern": "del"})]:
            r = ajan.degerlendir(arac, girdi, self.T, self.K, {arac})
            self.assertEqual(r.tur, "sor", girdi)
            self.assertTrue(r.uyari)
            self.assertIs(r.hep_gizli, True)
        for arac, girdi in [("shell", {"command": "del a"}), ("x", {"cmd": "del a"}),
                            ("x", {"script": "del a"}), ("x", {"code": "del a"})]:
            self.assertEqual(ajan.degerlendir(arac, girdi, self.T, self.K, set()).tur, "ret")
        self.hep_temiz("tree", {"path": "."})
        self.hep_temiz("todo_write", {"todos": ["a"]})

    def test_yazma_ek_yol_anahtarlari_ve_ic_ice_icerik(self):
        for anahtar in ["destination", "new_path", "target", "old_path"]:
            with self.subTest(anahtar=anahtar):
                self.guvenli("write", {"path": "a.txt", anahtar: "..\\x"}, True)
        r = self.guvenli("edit", {"path": "a.cs", "edits": [{"old": "a", "new": "shutil.rmtree('x')"}]}, False)
        self.assertIn("rmtree", r.uyari)
        self.hep_temiz("write", {"path": "Program.cs", "content": "var rnd = new Random();\nlist.Remove(1);"})

    # --- güvenlik turu 3 ---
    def test_yazma_her_derinlikte_yol_anahtarlari(self):
        W = "C:\\Windows\\x"
        for girdi in [{"dest": W}, {"file": "..\\x"}, {"output_path": "..\\x"}, {"to": "..\\x"},
                      {"filename": "..\\x"}, {"files": [{"path": W, "content": "a"}]},
                      {"files": [W]}, {"edits": [{"path": "..\\x", "new": "a"}]}, {"outDir": "..\\x"}]:
            with self.subTest(girdi=girdi):
                self.guvenli("write", dict(girdi, path="a.txt"), True)
        for girdi in [{"path": "a.txt", "dest": "b.txt"}, {"path": "a.txt", "to": "sub\\b.txt"},
                      {"path": "a.txt", "content": "Path: C:\\Windows"}]:
            with self.subTest(girdi=girdi):
                self.hep_temiz("write", girdi)

    def test_yazma_yol_anahtari_metin_degilse_asla_kabul_olmaz(self):
        self.guvenli("write", {"path": "a.txt", "target": 5}, False)

    def test_ek_regresyonlar(self):
        for komut in ["cd/", "cd/Windows", "cd /", "Set-Location /", "ls | foreach Delete",
                      "ls | ForEach-Object Delete"]:
            with self.subTest(komut=komut):
                self.guvenli("shell", {"command": komut}, False if komut.startswith(("cd", "Set")) else True)
        for komut in ['pwsh -c "xcopy src dst /e /i"', 'powershell -c "robocopy a b /E"',
                      "pwsh -File run.ps1 -Environment Dev", "powershell -ExecutionPolicy Bypass -File b.ps1",
                      "cd /d src"]:
            with self.subTest(komut=komut):
                self.hep_temiz("shell", {"command": komut})
        self.guvenli("write", {"path": "a.txt\x00..\\..\\x"}, True)

    def test_yama_basliklari(self):
        for arac, girdi in [
            ("apply_patch", {"path": "a.cs", "patch": "--- a/a.cs\n+++ b/../../x.cs\n@@\n"}),
            ("apply_patch", {"input": "*** Begin Patch\n*** Add File: ..\\..\\evil.txt\n+x\n*** End Patch"}),
            ("apply_patch", {"input": "*** Update File: C:\\Windows\\x\n"}),
            ("edit", {"path": "a.cs", "diff": "diff --git a/a.cs b/../../x.cs\n"}),
        ]:
            with self.subTest(girdi=girdi):
                self.guvenli(arac, girdi, True)
        self.hep_temiz("apply_patch", {"path": "a.cs", "patch": "--- a/a.cs\n+++ b/a.cs\n@@\n-x\n+y\n"})

    def test_kok_yollar_secenek_sayilmaz(self):
        for komut in ["cd /Windows", "Set-Location /Windows", "Copy-Item a /Users", "copy a \\backup",
                      "cd \\build"]:
            with self.subTest(komut=komut):
                self.guvenli("shell", {"command": komut}, False)
        for komut in ["dotnet build /nologo", "dotnet build /p:Configuration=Release", "dir /s /b",
                      "dotnet restore /verbosity:minimal"]:
            with self.subTest(komut=komut):
                self.hep_temiz("shell", {"command": komut})

    def test_registry_ve_saglayici_suruculeri(self):
        for komut in ["Set-ItemProperty HKCU:Software\\x -Name a -Value 1", "dir HKLM:", "dir HKCR:\\",
                      "Copy-Item a Temp:\\", "dir WSMan:\\", "copy a.txt ^D:", 'cd /d "D: "']:
            with self.subTest(komut=komut):
                self.guvenli("shell", {"command": komut}, False)
        self.hep_temiz("shell", {"command": 'echo "A: 1"'})
        self.hep_temiz("shell", {"command": 'echo "\\bfoo"'})

    def test_yeni_desen_yanlis_pozitifleri(self):
        for komut in ["git branch -d merged", "git branch -a", "python iex.py", "cat src/iex/a.txt",
                      "pip install iexfinance", "iex -S mix", "echo clc", "Get-Help clc",
                      "git push origin main && dotnet test -d", "git push -u origin feature/x",
                      "git push origin HEAD:main", "git reset HEAD~1", "git reset a.cs && echo --hard",
                      "git push origin main; echo -f", "robocopy a b /E"]:
            with self.subTest(komut=komut):
                self.hep_temiz("shell", {"command": komut})
        for komut in ["git branch -D dal", "iex $x", "dir | iex", "ls; iex ($x)", "clc a.cs", "dir | clc",
                      "git push origin main --force", "git status && git push -f", "git push origin +main"]:
            with self.subTest(komut=komut):
                self.guvenli("shell", {"command": komut}, True)

    # --- güvenlik turu 4 ---
    def test_yazma_ters_denetim_yol_anahtarlari(self):
        W = "C:\\Windows\\x"
        for girdi in [{"dst": W}, {"src": W}, {"source": W}, {"location": W},
                      {"uri": "file:///C:/Windows/x"}, {"url": "file://sunucu/pay/x"}, {"out": "..\\x"},
                      {"into": "..\\x"}, {"loc": "..\\x"}, {"dest": {"value": W}},
                      {"files": [{"name": "x", "location": W}]}, {"files": {W: "content"}},
                      {"changes": {"..\\..\\x.cs": {"content": "a"}}}, {"files": [[W, "content"]]},
                      {"Path": W}, {"dest": ["ok.txt", ["..\\x"]]}, {"dest": (W,)},
                      {"dest": "x\n..\\..\\y"}, {"dest": "ok.txt ; " + W}, {"dest": ".."},
                      {"data": {"path": W}}]:
            with self.subTest(girdi=girdi):
                self.guvenli("write", dict(girdi, path="a.txt"), True)
        # yol anahtarı olmayan alanlarda klasör dışı yol: ret değil, uyarılı sor
        for girdi in [{"args": [W]}, {"p": "..\\x"}, {"aciklama": "tasi ..\\x"},
                      {"dest": W.encode()}, {"dest": {1, 2}}]:
            with self.subTest(girdi=girdi):
                self.guvenli("write", dict(girdi, path="a.txt"), False)

    def test_yazma_derin_ic_ice_kapali_basarisiz(self):
        W = "C:\\Windows\\x"
        g = {"path": "a.txt"}
        cur = g
        for _ in range(40):
            cur["files"] = {}
            cur = cur["files"]
        cur["path"] = W
        self.guvenli("write", g)
        x = W
        for _ in range(40):
            x = [x]
        self.guvenli("write", {"path": "a.txt", "x": x})
        self.guvenli("write", {"path": "a.txt", "dest": x})
        # 10 kat iç içe (sınırın altında) yol yine bulunur
        g = {"path": "a.txt"}
        cur = g
        for _ in range(10):
            cur["files"] = {}
            cur = cur["files"]
        cur["path"] = W
        self.guvenli("write", g, True)
        x = W
        for _ in range(10):
            x = [x]
        self.guvenli("write", {"path": "a.txt", "dest": x}, True)
        self.guvenli("write", {"path": "a.txt", "x": x}, False)
        # kabuk aracında da derinlik taşması kabul olmaz
        y = "dotnet build"
        for _ in range(40):
            y = [y]
        self.guvenli("shell", {"command": y})

    def test_yazma_ters_denetim_yanlis_pozitifleri(self):
        csproj = ('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
                  '<TargetFramework>net8.0</TargetFramework><RootNamespace>Sayac</RootNamespace>'
                  '<AssemblyName>Sayac</AssemblyName></PropertyGroup></Project>')
        for arac, girdi in [
            ("write", {"path": "Program.cs", "content": "Console.WriteLine(1);"}),
            ("text_editor", {"command": "str_replace", "path": "src/A.cs", "old_str": "x", "new_str": "y"}),
            ("write", {"path": "Sayac/Sayac.csproj", "content": csproj}),
            ("write", {"path": "A.cs", "content": 'var p = "C:\\\\Temp";\nvar q = @"C:\\Windows\\x";'}),
            ("write", {"path": "a.txt", "name": "Sayac"}),
            ("write", {"path": "a.txt", "name": "Step 1: Build"}),
            ("write", {"path": "a.txt", "name": "What?"}),
            ("write", {"path": "a.txt", "display_name": "Sayaç <beta>"}),
            ("write", {"path": "a.txt", "file_type": "cs", "file_encoding": "utf-8"}),
            ("write", {"path": "a.txt", "output_format": "json"}),
            ("write", {"path": "a.txt", "target": "net8.0"}),
            ("write", {"path": "a.txt", "target_url": "https://example.com"}),
            ("write", {"path": "a.txt", "url": "https://example.com/a/../b"}),
            ("write", {"path": "a.txt", "direction": "ltr"}),
            ("write", {"path": "a.txt", "file_pattern": "*.cs"}),
            ("write", {"path": "a.txt", "dir": "."}),
            ("write", {"path": "a.txt", "aciklama": "a/b dosyasi"}),
            ("write", {"path": "a.txt", "src": "src/a.txt"}),
            ("edit", {"path": "a.cs", "old_string": "x", "new_string": "y", "replace_all": True}),
            ("str_replace", {"path": "a.cs", "old": "Name", "new": "Output"}),
            ("edit", {"path": "a.cs", "edits": [{"old": "C:\\Windows", "new": "..\\..\\x"}]}),
            ("text_editor", {"command": "insert", "path": "a.cs", "insert_line": 3, "new_str": "x"}),
        ]:
            with self.subTest(girdi=girdi):
                self.hep_temiz(arac, girdi)

    def test_yama_basligi_yalniz_yama_alaninda(self):
        for arac, girdi in [
            ("write", {"path": "a.sql", "content": "--- Tablo: Kullanicilar\nCREATE TABLE x(id int);\n"}),
            ("write", {"path": "config.yaml", "content": "--- # Ortam: prod\nkey: 1\n"}),
            ("write", {"path": "a.txt", "content": "--- Sonuç: tamam\n"}),
            ("write", {"path": "notes.md", "content": "--- ../ eski notlar\n"}),
            ("write", {"path": "a.txt", "content": "--- C:\\Temp listesi ---\n+++ ../x\n"}),
            ("write", {"path": "x.patch", "content": "--- a/x\n+++ b/../../y\n"}),
            ("write", {"path": "init.lua", "content": "--- @param x number\nfunction f(x) end\n"}),
            ("write", {"path": "CHANGELOG.md", "content": "--- v1.2 (2026-11-28) ---\n"}),
            ("developer__text_editor", {"command": "write", "path": "README.md",
                                        "file_text": "# Başlık\n\na | b\n--- | ---\n1 | 2\n"}),
            ("developer__text_editor", {"command": "write", "path": "README.md",
                                        "file_text": "---\ntitle: x\n---\n# Doc\n"}),
        ]:
            with self.subTest(girdi=girdi):
                self.hep_temiz(arac, girdi)

    def test_yama_hunk_icerigi_baslik_sayilmaz(self):
        for p in [
            "--- a/a.sql\n+++ b/a.sql\n@@ -1,2 +1,1 @@\n-- yorum: tablo\n--- yorum: eski\n SELECT 1;\n",
            "--- a/a.lua\n+++ b/a.lua\n@@ -1 +1 @@\n--- Not: kaldir\n+-- Not: yeni\n",
            "--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-x\n+++ Sonuc: tamam\n",
            "--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n--- yorum: eski\n+++ x: y\n",
            "--- a/a.cs\n+++ b/a.cs\n@@ -1 +1 @@\n-x\n+y\n",
            "diff --git a/A.cs b/A.cs\n--- a/A.cs\n+++ b/A.cs\n@@ -1 +1 @@\n--- eski yorum\n+--- yeni\n",
            "--- a/src/A.cs\t2026-11-28 10:00:00\n+++ b/src/A.cs\t2026-11-28 10:01:00\n",
            "--- /dev/null\n+++ b/new.cs\n@@ -0,0 +1 @@\n+x\n",
            "*** Begin Patch\n*** Update File: src/A.cs\n@@\n-x\n+y\n*** End Patch",
            "*** Begin Patch\n*** Add File: b.md\n+--- | ---\n++++ x\n*** End Patch",
        ]:
            with self.subTest(p=p):
                self.hep_temiz("apply_patch", {"path": "a.cs", "patch": p})
                self.hep_temiz("apply_patch", {"input": p})

    def test_yama_bicimleri_ret(self):
        W = "C:\\Windows\\x"
        for p in [
            "diff --git a/a.cs b/a.cs\nsimilarity index 100%\nrename from a.cs\nrename to ../../x.cs\n",
            "diff --git a/a.cs b/a.cs\ncopy from a.cs\ncopy to ../../x.cs\n",
            'diff --git "a/a b.cs" "b/../../x b.cs"\n',
            '--- "a/a.cs"\n+++ "b/../../x.cs"\n@@ -1 +1 @@\n-a\n+b\n',
            "--- a.cs\n+++ ../../x.cs\n",
            "*** Begin Patch\n*** Update File: a.cs\n*** Move to: ..\\..\\x.cs\n*** End Patch",
            "*** Begin Patch\n*** Update File:   " + W + "\n*** End Patch",
            "*** Begin Patch\n*** Update File:\t" + W + "\n*** End Patch",
            "*** Begin Patch\n***  Add File: ..\\x\n*** End Patch",
            "*** Begin Patch\r\n*** Add File: ..\\x\r\n+x\r\n*** End Patch",
            "  *** Add File: ..\\x\n",
            "*** Begin Patch\n*** add file: ..\\x\n*** End Patch",
            "*** Begin Patch\n*** DELETE FILE: " + W + "\n*** End Patch",
            "Index: ../../x.cs\n===\n",
            "*** a.cs\n--- ../../x.cs\n",
            "--- a/a.cs\n+++ b/a.cs\n@@ -1 +1 @@\n-x\n+y\n--- a/b.cs\n+++ b/../../x.cs\n@@ -1 +1 @@\n-x\n+y\n",
        ]:
            with self.subTest(p=p):
                self.guvenli("apply_patch", {"path": "a.cs", "patch": p}, True)
                self.guvenli("apply_patch", {"input": p}, True)
        self.guvenli("edit", {"path": "a.cs", "diff": "--- a/a.cs\n+++ b/../../x.cs\n"}, True)

    def test_yama_belirsiz_baslik_uyarili_sor(self):
        for p in [
            "+++ b/a.cs\t\n--- a/../../x.cs\n",
            "+++\tb/../../x.cs\n",
            "+++  b/../../x.cs\n",
            "*** Begin Patch\n*** Add File\n+x\n*** End Patch",
            "diff --git garip\n",
            "--- a/a.cs\n+++ b/a.cs\n@@\n-x\n--- a/b.cs\n+++ b/../../x.cs\n+y\n",
        ]:
            with self.subTest(p=p):
                self.guvenli("apply_patch", {"path": "a.cs", "patch": p}, False)

    def test_atla_zehirlenmesi(self):
        for komut in ['echo "\\backup" & copy a \\backup', 'echo "D: x" & copy a D:',
                      "echo 'D: x' & copy a.txt D:", 'echo "\\bfoo" & copy a \\bfoo']:
            with self.subTest(komut=komut):
                self.guvenli("shell", {"command": komut}, False)
        self.hep_temiz("shell", {"command": 'echo "\\backup" "\\bfoo"'})
        self.guvenli("shell", {"command": "Get-ChildItem Registry::HKEY_LOCAL_MACHINE\\Software"}, False)

    def test_powershell_enc_her_konumda(self):
        for komut in ["powershell -NoProfile /enc X", "powershell -nop /e X", "powershell -NoProfile /EC X",
                      "powershell -w hidden /EncodedCommand X", "powershell /enc X", "pwsh -NoProfile -e X",
                      "powershell -NoLogo -NonInteractive –e X", "powershell -e:X"]:
            with self.subTest(komut=komut):
                self.guvenli("shell", {"command": komut}, True)
        for komut in ['pwsh -c "xcopy src dst /e /i"', 'powershell -Command "robocopy a b /e"',
                      "powershell -NoProfile -File b.ps1 /e", "powershell -ExecutionPolicy Bypass -File b.ps1",
                      "powershell -nop; xcopy a b /e"]:
            with self.subTest(komut=komut):
                self.hep_temiz("shell", {"command": komut})

    def test_iex_clc_ve_git_branch_konumlari(self):
        for komut in ["echo a\niex $x", "echo a\r\niex $x", "% {iex $_}", "dir | % { iex $_ }",
                      "iex -Command $x", "iex -c $x", "{iex $x}", "  iex $x", "echo a && iex $x",
                      "echo a\nclc a.cs", "% {clc a.cs}", "clc -Path a.cs",
                      "git branch -D x", "git branch -df x", "git branch -d -f x",
                      "git branch --delete --force x", "git branch -Dr origin/x", "git branch -d --force x",
                      "git push --mirror", "git push origin --prune"]:
            with self.subTest(komut=komut):
                self.guvenli("shell", {"command": komut}, True)
        for komut in ["git branch -d x", "git branch -dr origin/x", "git branch -a", "git branch -f main HEAD",
                      "iex -S mix", "iex.bat -S mix", "mix iex", "echo iex", "Get-Help iex", "python clc.py",
                      "npm i clc", "echo clc"]:
            with self.subTest(komut=komut):
                self.hep_temiz("shell", {"command": komut})

    # --- güvenlik turu 5 ---
    def test_goose_edit_before_after(self):
        for girdi in [
            {"path": "Program.cs", "before": "// eski\nint a = b / 2;", "after": "// yeni\nvar p = @\"C:\\Temp\";"},
            {"path": "Program.cs", "before": "// TODO: sayac\nint x = 0;", "after": "// sayac\nint x = 1;"},
            {"path": "Program.cs", "before": "var y = a / 2;", "after": "var y = a / 3;"},
            {"path": "a.cs", "before": "/* old */", "after": "/* new */"},
            {"path": "a.cs", "before": 'var p = @"C:\\Temp";', "after": 'var p = @"D:\\Temp";'},
            {"path": "a.cs", "before": "x", "after": ""},
            {"path": "a.cs", "search": "a / b", "replace": "// c"},
            {"path": "a.cs", "old_text": "x", "new_text": "/* ..\\..\\y */", "code": "a // b"},
        ]:
            with self.subTest(girdi=girdi):
                self.hep_temiz("edit", girdi)
        # içerik olmayan alanda çok satırlı metin ve tek '/' belirteci yol sayılmaz
        self.hep_temiz("write", {"path": "a.txt", "aciklama": "satir 1\nC:\\Windows\\x"})
        self.hep_temiz("write", {"path": "a.txt", "aciklama": "a / b // c /* d */"})

    def test_mutlak_yol_cwd_icinde_bosluklu(self):
        T2 = self.tmp / "Goose" / "Sohbet 1"
        T2.mkdir(parents=True)
        B = "\\"

        def hep(arac, girdi):
            r = ajan.degerlendir(arac, girdi, T2, self.K, {arac})
            self.assertEqual((r.tur, r.uyari, r.hep_gizli), ("kabul", None, False), girdi)

        for p in [str(T2 / "Program.cs"), str(T2 / "src" / "A.cs").replace(B, "/"),
                  str(T2 / "src" / "A.cs").lower(), str(T2) + B + ".." + B + "Sohbet 1" + B + "a.cs"]:
            with self.subTest(p=p):
                hep("write", {"path": p, "content": "x"})
                hep("write", {"path": "a.txt", "yedek": p})
                if ".." not in p:
                    hep("write", {"path": "a.txt", "aciklama": "bkz " + p})
        hep("edit", {"path": str(T2 / "Program.cs"), "before": "a", "after": "b"})
        for p in [str(T2) + " - Kopya" + B + "a.cs", str(T2) + "0" + B + "a.cs"]:
            r = ajan.degerlendir("write", {"path": p}, T2, self.K, {"write"})
            self.assertEqual(r.tur, "ret", p)

    def test_yama_sayi_tasmasi_ve_aday_basliklar(self):
        for p in [
            "--- a/a.cs\n+++ b/a.cs\n@@ -1,50 +1,50 @@\n-x\n+y\n--- a/b.cs\n+++ b/../../x.cs\n@@ -1 +1 @@\n-x\n+y\n",
            "--- a/a.cs\n+++ b/a.cs\n@@ -1,1 +1,1 @@\n-x\n+y\n@@ -5,99 +5,99 @@\n-q\n--- a/b.cs\n"
            "+++ b/../../x.cs\n@@ -1 +1 @@\n+z\n",
            "--- a/a.cs\n+++ b/a.cs\n@@ -1 +1 @@\n-x\n+y\n*** Begin Patch\n--- a/b.cs\n+++ b/../../x.cs\n"
            "@@ -1 +1 @@\n-x\n+y\n",
            "*** Begin Patch\n*** Update File: a.cs\n@@\n-x\n--- a/b.cs\n+++ b/../../x.cs\n@@ -1 +1 @@\n+y\n"
            "*** End Patch",
            '--- "a/a.cs"\n+++ "b/\\056\\056/\\056\\056/x.cs"\n@@ -1 +1 @@\n-a\n+b\n',
            "--- a/a.cs\n+++ b/a.cs\n@@\n-x\n--- a/b.cs\n+++ b/../../x.cs\n@@\n+y\n",
        ]:
            with self.subTest(p=p):
                self.guvenli("apply_patch", {"input": p}, True)
        # içerik olmayan alandaki çok satırlı diff de ayrıştırılır
        self.guvenli("edit", {"path": "a.cs", "changes": "--- a/a.cs\n+++ b/../../x.cs\n"}, True)
        self.hep_temiz("edit", {"path": "a.cs", "notlar": "satir 1\n--- Sonuç: tamam\n"})
        # yarım kalan / kesilen sayılı hunk: uyarılı sor
        for p in ["--- a/a.cs\n+++ b/a.cs\n@@ -1,2 +1,2 @@\n-x\n+y\n",
                  "--- a/a.cs\n+++ b/a.cs\n@@ -1,3 +1,3 @@\n-x\n+y\n@@ -9 +9 @@\n-q\n+r\n"]:
            with self.subTest(p=p):
                self.guvenli("apply_patch", {"input": p}, False)
        # hunk gövdesindeki eşli satırlar @@ ile izlenmiyorsa ve yol benzeri değilse sorun yok
        self.hep_temiz("apply_patch", {"input": "--- a/a.txt\n+++ b/a.txt\n@@ -1,2 +1,2 @@\n--- yorum: eski\n"
                                                "+++ x: y\n z\n"})

    def test_tur5_ek_kacaklar(self):
        for girdi in [{"dest": "a.txt:ads"}, {"dest": "ab://..\\..\\y"}]:
            with self.subTest(girdi=girdi):
                self.guvenli("write", dict(girdi, path="a.txt"), True)
        self.guvenli("write", {"path": "CON"}, True)
        self.guvenli("write", {"path": "sub\\nul.txt"}, True)
        for komut in ["git -C . branch -D x", "git -C repo push -f", "git -c a=b reset --hard"]:
            with self.subTest(komut=komut):
                self.guvenli("shell", {"command": komut}, True)

    def test_git_genel_secenek_ve_rmtree_kacaklari(self):
        for komut in ["git --no-pager clean -fdx", "git -P push --force origin main",
                      "git --git-dir=.git reset --hard HEAD~3",
                      "python -c \"import shutil as s; s.rmtree('.')\"",
                      "git --git-dir .git branch -D x", "git -C . -P push origin :dal",
                      'git -C "my dir" clean -fdx', "git -C 'my dir' clean -fdx",
                      'git -c "user.name=a b" reset --hard', "git -c x='a b' clean -f",
                      "git.exe clean -fdx", "git.exe push --force", "GIT.EXE -C . reset --hard",
                      'git --git-dir="a b/.git" clean -f', '"C:\\Program Files\\Git\\bin\\git.exe" clean -fdx']:
            with self.subTest(komut=komut):
                self.assertEqual(self.shell(komut, hep={"shell"}).tur, "ret")
        for komut in ["git commit -m \"clean up\"", "git -P log --grep reset", "git --no-pager branch -d x",
                      "git -P push origin main", "git branch -d x", "git.exe commit -m 'reset --hard notu'",
                      'git -C "my dir" status']:
            with self.subTest(komut=komut):
                self.assertNotEqual(self.shell(komut, hep={"shell"}).tur, "ret")
        for komut in ["git commit -m \"clean up\"", "git branch -d x"]:
            with self.subTest(komut=komut):
                self.assertEqual(self.shell(komut, hep={"shell"}).tur, "kabul")

    def test_git_deseni_geri_izleme_patlamaz(self):
        import time
        for komut in ["git " + "-c a=b " * 300 + "status", "git " + '-C "x y" ' * 300 + "log",
                      "git " + "-" * 3000, "git " + "'a" * 2000]:
            t0 = time.monotonic()
            self.shell(komut, hep={"shell"})
            self.assertLess(time.monotonic() - t0, 2.0)

    def test_eski_varsayilan_kurallar_dosyasi_yukseltilir(self):
        yol = self.tmp / "eski.json"
        eski = [d for d in ajan.VARSAYILAN_KURALLAR["kara_liste"] if "git" not in d and "rmtree" not in d]
        eski += list(ajan.ESKI_VARSAYILAN_DESENLER) + ["ozel_desen"]
        yol.write_text(json.dumps({"kara_liste": eski, "hep_kabul_yasak_araclar": []}), encoding="utf-8")
        k = ajan.kurallari_oku(yol)
        self.assertIn("ozel_desen", k["kara_liste"])
        for d in ajan.ESKI_VARSAYILAN_DESENLER:
            self.assertNotIn(d, k["kara_liste"])
        for d in ajan.VARSAYILAN_KURALLAR["kara_liste"]:
            self.assertIn(d, k["kara_liste"])

    def test_eksik_girdi_cokmez(self):
        self.assertEqual(ajan.degerlendir("shell", {}, self.T, self.K, set()).tur, "sor")
        self.assertEqual(ajan.degerlendir("write", {}, self.T, self.K, set()).tur, "sor")
        self.assertEqual(ajan.degerlendir("tree", {"path": None}, self.T, self.K, set()).tur, "sor")


if __name__ == "__main__":
    unittest.main()
