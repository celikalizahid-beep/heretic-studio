# Heretic Studio - kurulum
# Seçilen klasöre sanal ortam (venv) kurar, ekran kartı destekli PyTorch'u
# ve Heretic'i yükler.
# Kullanım: python kurulum.py <klasör> [cu128|cu130|cpu]

import subprocess
import sys
from pathlib import Path


def run(cmd):
    print("> " + " ".join(str(c) for c in cmd), flush=True)
    result = subprocess.run(cmd)
    if result.returncode != 0:
        print(f"HATA: komut {result.returncode} koduyla bitti.", flush=True)
        sys.exit(result.returncode)


def main():
    folder = Path(sys.argv[1])
    cuda = sys.argv[2] if len(sys.argv) > 2 else "cu128"
    folder.mkdir(parents=True, exist_ok=True)
    venv_python = folder / "venv" / "Scripts" / "python.exe"

    if not venv_python.exists():
        print("1/3 Sanal ortam (venv) oluşturuluyor...", flush=True)
        run([sys.executable, "-m", "venv", str(folder / "venv")])
    else:
        print("1/3 Sanal ortam zaten var.", flush=True)

    run([str(venv_python), "-m", "pip", "install", "--upgrade", "pip"])

    print("2/3 PyTorch kuruluyor (" + cuda + ")...", flush=True)
    if cuda == "cpu":
        run([str(venv_python), "-m", "pip", "install", "torch"])
    else:
        run(
            [
                str(venv_python), "-m", "pip", "install", "torch",
                "--index-url", f"https://download.pytorch.org/whl/{cuda}",
            ]
        )

    print("3/3 Heretic kuruluyor...", flush=True)
    run([str(venv_python), "-m", "pip", "install", "--upgrade", "heretic-llm"])

    print("Kontrol ediliyor...", flush=True)
    run(
        [
            str(venv_python), "-c",
            "import torch; print('PyTorch', torch.__version__, '| Ekran kartı:', "
            "torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'YOK (CPU)')",
        ]
    )
    print("Kurulum tamamlandı.", flush=True)


if __name__ == "__main__":
    main()
