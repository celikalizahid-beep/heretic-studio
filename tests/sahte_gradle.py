"""Sahte Gradle (test amaçlı): ATOLYE_SAHTE_GRADLE=1 iken `gradlew.bat assembleDebug` yerine çalışır.

Birkaç derleme satırı yazar, çalışma klasöründe (proje kökü)
app/build/outputs/apk/debug/app-debug.apk dosyasını oluşturur ve 0 koduyla çıkar.
"""
import sys
from pathlib import Path


def main():
    for satir in ("> Task :app:preBuild UP-TO-DATE", "> Task :app:compileDebugKotlin",
                  "> Task :app:assembleDebug", "", "BUILD SUCCESSFUL in 1s"):
        print(satir, flush=True)
    hedef = Path.cwd() / "app" / "build" / "outputs" / "apk" / "debug"
    hedef.mkdir(parents=True, exist_ok=True)
    (hedef / "app-debug.apk").write_bytes(b"PK\x03\x04sahte-apk")
    return 0


if __name__ == "__main__":
    sys.exit(main())
