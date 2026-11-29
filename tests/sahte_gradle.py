"""Sahte Gradle (test amaçlı): ATOLYE_SAHTE_GRADLE=1 iken `gradlew.bat assembleDebug` yerine çalışır.

Birkaç derleme satırı yazar, çalışma klasöründe (proje kökü)
app/build/outputs/apk/debug/app-debug.apk dosyasını oluşturur ve 0 koduyla çıkar.

İsteğe bağlı ortam değişkenleri (yalnız bu test betiğini etkiler; betik yalnız kanca açıkken,
donmuş/exe olmayan sürümde çalıştırılır):
  SAHTE_GRADLE_HATA=N   — bu projedeki ilk N derleme Kotlin hatasıyla başarısız olur
                          (sayaç: <proje>/.atolye/sahte_gradle_sayac). "1" → yalnız ilk derleme.
  SAHTE_GRADLE_BEKLE=sn — satırlar arasında bekleme (ilerlemeyi tarayıcıda izlemek için).
  SAHTE_GRADLE_METIN=s  — derleme çıktısına eklenecek ek satır (XSS/kaçış denemeleri için).
"""
import os
import sys
import time
from pathlib import Path


def _sayi(ad, varsayilan=0.0):
    try:
        return float(os.environ.get(ad) or varsayilan)
    except ValueError:
        return varsayilan


def main():
    bekle = max(0.0, min(_sayi("SAHTE_GRADLE_BEKLE"), 30.0))
    hata_sayisi = int(_sayi("SAHTE_GRADLE_HATA"))
    sayac_yolu = Path.cwd() / ".atolye" / "sahte_gradle_sayac"
    try:
        calisma = int(sayac_yolu.read_text(encoding="ascii").strip() or 0)
    except (OSError, ValueError):
        calisma = 0
    calisma += 1
    try:
        sayac_yolu.parent.mkdir(parents=True, exist_ok=True)
        sayac_yolu.write_text(str(calisma), encoding="ascii")
    except OSError:
        pass

    def yaz(satir):
        print(satir, flush=True)
        if bekle:
            time.sleep(bekle)

    yaz("> Task :app:preBuild UP-TO-DATE")
    yaz("> Task :app:compileDebugKotlin")
    ek = os.environ.get("SAHTE_GRADLE_METIN")
    if ek:
        yaz(ek)
    if calisma <= hata_sayisi:
        kt = (Path.cwd() / "app" / "src" / "main" / "java" / "MainActivity.kt").as_uri()
        yaz(f"e: {kt}:12:5 Unresolved reference: foo")
        yaz("> Task :app:compileDebugKotlin FAILED")
        yaz("")
        yaz("FAILURE: Build failed with an exception.")
        yaz("BUILD FAILED in 1s")
        return 1
    yaz("> Task :app:assembleDebug")
    yaz("")
    yaz("BUILD SUCCESSFUL in 1s")
    hedef = Path.cwd() / "app" / "build" / "outputs" / "apk" / "debug"
    hedef.mkdir(parents=True, exist_ok=True)
    (hedef / "app-debug.apk").write_bytes(b"PK\x03\x04sahte-apk")
    return 0


if __name__ == "__main__":
    sys.exit(main())
