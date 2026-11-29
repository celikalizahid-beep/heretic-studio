# Heretic Studio - uygulama sunucusu
# Sadece Python'un kendi kütüphanelerini kullanır (ek kurulum gerekmez).
# Arayüz: http://127.0.0.1:8765

import codecs
import json
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import atolye
from ajan import AjanYoneticisi, goose_bul
from atolye import Atolye, AtolyeAracEksik
from motor import (
    MOTOR_VARSAYILAN_TUR, NO_WINDOW, VARSAYILAN_BAGLAM, YerelMotor, gguf_ayar,
    llama_server_yolu, motor_kur, motor_surumu, paket_sec, surec_agacini_kapat,
)

DONMUS = getattr(sys, "frozen", False)  # exe olarak mı çalışıyor?
APP_DIR = Path(sys.executable).resolve().parent if DONMUS else Path(__file__).resolve().parent

# Pencere olmadan (exe) çalışırken çıktıları dosyaya yaz.
if sys.stdout is None or sys.stderr is None:
    try:
        _log = open(APP_DIR / "sunucu.log", "a", encoding="utf-8", buffering=1)
    except OSError:
        _log = open(os.devnull, "w")
    sys.stdout = sys.stdout or _log
    sys.stderr = sys.stderr or _log
ARACLAR = APP_DIR / "araclar"
ARAYUZ = APP_DIR / "arayuz"
AYAR_DOSYASI = APP_DIR / "ayarlar.json"
PORT = int(os.environ.get("HS_PORT", "8765"))
URL = f"http://127.0.0.1:{PORT}"
PROTO = "\x1e"


# ---------------------------------------------------------------- ayarlar

_ayar_lock = threading.Lock()


def ayarlari_oku():
    try:
        return json.loads(AYAR_DOSYASI.read_text(encoding="utf-8"))
    except Exception:
        return {}


def ayarlari_yaz(data):
    with _ayar_lock:
        AYAR_DOSYASI.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )


AYARLAR = ayarlari_oku()


def aktif_klasor():
    k = AYARLAR.get("klasor")
    return Path(k) if k else None


def venv_python(folder: Path) -> Path:
    return folder / "venv" / "Scripts" / "python.exe"


def proje_dosyasi(folder: Path) -> Path:
    return folder / "heretic-studio.json"


def proje_oku(folder: Path):
    try:
        return json.loads(proje_dosyasi(folder).read_text(encoding="utf-8"))
    except Exception:
        return {}


def proje_yaz(folder: Path, data):
    proje_dosyasi(folder).write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def sistem_python():
    """Kurulum (venv oluşturma) için gerçek bir Python komutu bulur."""
    if not DONMUS:
        return [sys.executable]
    py = shutil.which("py")
    if py:
        return [py, "-3"]
    bilinen = Path(os.path.expandvars(r"%LocalAppData%\Python\pythoncore-3.14-64\python.exe"))
    if bilinen.exists():
        return [str(bilinen)]
    for ad in ("python", "python3"):
        yol = shutil.which(ad)
        if yol and "WindowsApps" not in yol:
            return [yol]
    return None


def checkpoint_dosyasi(folder: Path, ckpt_dir: str, model: str) -> Path:
    # Heretic'in kullandığı dosya adı kuralının aynısı.
    name = "".join(c if (c.isalnum() or c in "_-") else "--" for c in model)
    return folder / ckpt_dir / (name + ".jsonl")


def guvenli_ad(text: str) -> str:
    text = text.rstrip("/\\").replace("\\", "/").split("/")[-1]
    return re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-") or "model"


# ---------------------------------------------------------------- olay yayını


class Bus:
    def __init__(self):
        self.clients = []
        self.lock = threading.Lock()

    def subscribe(self):
        q = queue.Queue(maxsize=20000)
        with self.lock:
            self.clients.append(q)
        return q

    def unsubscribe(self, q):
        with self.lock:
            if q in self.clients:
                self.clients.remove(q)

    def publish(self, evt):
        with self.lock:
            clients = list(self.clients)
        for q in clients:
            try:
                q.put_nowait(evt)
            except queue.Full:
                pass


def sse_veri(evt) -> bytes:
    """Olayı SSE satırına çevirir. Eşsiz UTF-16 vekil karakterleri (ör. bozuk dosya adı) UTF-8'e
    kodlanamaz; o zaman \\uXXXX kaçışlı ASCII JSON'a düşülür (tarayıcı aynı metni çözer)."""
    try:
        return ("data: " + json.dumps(evt, ensure_ascii=False, default=str) + "\n\n").encode("utf-8")
    except UnicodeEncodeError:
        return ("data: " + json.dumps(evt, ensure_ascii=True, default=str) + "\n\n").encode("ascii")


BUS = Bus()
MOTOR = YerelMotor(BUS.publish)
AJAN = AjanYoneticisi(BUS.publish)
ATOLYE = Atolye(AJAN, BUS.publish)      # kendini AJAN.atolye_dinleyici ile bağlar
KURULUM_KILIDI = threading.Lock()       # motor kurulumu sürerken tutulur
AJAN_BASLAT_KILIDI = threading.Lock()   # AJAN.baslat çağrıları tek tek
ATOLYE_BASLAT_KILIDI = threading.Lock()  # Atölye için ajan başlatılıp Atölye çağrılana dek tutulur
ATOLYE_IPTAL = threading.Event()        # başlatma sürerken gelen /api/atolye/durdur
KAPANIYOR = threading.Event()           # uygulama kapanırken arka plan başlatmaları vazgeçer
MOTOR_KURULUYOR_MESAJI = "Motor kuruluyor. Kurulum bitince tekrar deneyin."
MOTOR_ACIK_MESAJI = "Yerel motor ekran kartını kullanıyor. Önce Ajan sekmesinden motoru kapatın."
GOOSE_YOK_MESAJI = ("Goose bulunamadı. Goose masaüstü uygulamasını kurun "
                    "(github.com/aaif-goose/goose/releases) ve Heretic Studio'yu yeniden açın.")


class Kanal:
    """Alt sürece cevap göndermek için yerel bağlantı.

    Windows'ta alt süreç stdin'i bir iş parçacığında okurken başka kodlar
    stdin'e dokunursa (ör. isatty) süreç kilitlenebiliyor. Bu yüzden cevaplar
    stdin yerine 127.0.0.1 üzerinden, rastgele bir anahtarla gönderilir.
    """

    def __init__(self):
        import secrets

        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(4)
        self.port = self.srv.getsockname()[1]
        self.key = secrets.token_hex(16)
        self.conn = None
        self.pending = []
        self.lock = threading.Lock()
        threading.Thread(target=self._accept, daemon=True).start()

    def env(self):
        return {"HS_KOPRU_PORT": str(self.port), "HS_KOPRU_ANAHTAR": self.key}

    def _accept(self):
        while True:
            try:
                c, _ = self.srv.accept()
            except OSError:
                return
            try:
                c.settimeout(10)
                line = b""
                while not line.endswith(b"\n") and len(line) < 200:
                    ch = c.recv(1)
                    if not ch:
                        break
                    line += ch
                c.settimeout(None)
            except OSError:
                c.close()
                continue
            if line.decode("utf-8", "replace").strip() == self.key:
                with self.lock:
                    self.conn = c
                    for data in self.pending:
                        try:
                            c.sendall(data)
                        except OSError:
                            pass
                    self.pending = []
                try:
                    self.srv.close()
                except OSError:
                    pass
                return
            c.close()

    def send(self, obj):
        data = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
        with self.lock:
            if self.conn:
                try:
                    self.conn.sendall(data)
                except OSError:
                    pass
            else:
                self.pending.append(data)

    def close(self):
        for s in (self.conn, self.srv):
            try:
                if s:
                    s.close()
            except OSError:
                pass


# ---------------------------------------------------------------- Heretic işi

RE_TRIAL = re.compile(r"Running trial (\d+) of (\d+)")
RE_KALAN = re.compile(r"Estimated remaining time: ([^\n]+)")
RE_GECEN = re.compile(r"Elapsed time: ([^\n]+)")
RE_BATCH = re.compile(r"Chosen batch size: (\d+)")
RE_HIZ = re.compile(r"Ok \((\d+) tokens/s\)")


class Job:
    MAX_LOG = 2_000_000

    def __init__(self, kind, title, cmd, cwd, env, proto=True, model=None):
        self.id = int(time.time() * 1000)
        self.kind = kind
        self.title = title
        self.model = model
        self.proto = proto
        self.started = time.time()
        self.ended = None
        self.state = "calisiyor"
        self.exit_code = None
        self.stopping = False
        self.log = ""
        self.tail = ""
        self.prompt = None
        self.chat = []
        self.progress = {}
        self.lock = threading.Lock()
        self.kanal = Kanal() if proto else None
        if self.kanal:
            env = dict(env, **self.kanal.env())
        self.proc = subprocess.Popen(
            cmd,
            cwd=str(cwd),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            creationflags=NO_WINDOW,
        )
        threading.Thread(target=self._read, daemon=True).start()

    def info(self, full=False):
        d = {
            "id": self.id,
            "kind": self.kind,
            "title": self.title,
            "model": self.model,
            "state": self.state,
            "started": self.started,
            "ended": self.ended,
            "exit_code": self.exit_code,
            "prompt": self.prompt,
            "progress": self.progress,
        }
        if full:
            d["log"] = self.log
            d["chat"] = self.chat
        return d

    # --- çıktı okuma
    def _emit_log(self, text):
        if not text:
            return
        with self.lock:
            self.log += text
            if len(self.log) > self.MAX_LOG:
                self.log = self.log[-self.MAX_LOG // 2 :]
            self.tail = (self.tail + text)[-4000:]
        BUS.publish({"type": "log", "job": self.id, "text": text})
        self._parse_progress()

    def _parse_progress(self):
        t = self.tail
        p = dict(self.progress)
        for m in RE_TRIAL.finditer(t):
            p["trial"], p["trials"] = int(m.group(1)), int(m.group(2))
        for m in RE_KALAN.finditer(t):
            p["kalan"] = m.group(1).strip()
        for m in RE_GECEN.finditer(t):
            p["gecen"] = m.group(1).strip()
        for m in RE_BATCH.finditer(t):
            p["batch"] = int(m.group(1))
        for m in RE_HIZ.finditer(t):
            p["hiz"] = int(m.group(1))
        if p != self.progress:
            self.progress = p
            BUS.publish({"type": "progress", "job": self.id, "progress": p})

    def _read(self):
        dec = codecs.getincrementaldecoder("utf-8")("replace")
        buf = ""
        stream = self.proc.stdout
        while True:
            try:
                data = stream.read1(65536)
            except Exception:
                data = b""
            if not data:
                break
            buf += dec.decode(data)
            buf = self._consume(buf)
        buf += dec.decode(b"", final=True)
        if buf:
            self._emit_log(buf.replace(PROTO, ""))
        code = self.proc.wait()
        if self.kanal:
            self.kanal.close()
        self.exit_code = code
        self.ended = time.time()
        if self.stopping:
            self.state = "durduruldu"
        else:
            self.state = "bitti" if code == 0 else "hata"
        self.prompt = None
        BUS.publish({"type": "job", "job": self.info()})

    def _consume(self, buf):
        if not self.proto:
            self._emit_log(buf)
            return ""
        while True:
            i = buf.find(PROTO)
            if i == -1:
                self._emit_log(buf)
                return ""
            text = buf[:i]
            if text.endswith("\n"):
                text = text[:-1]
            self._emit_log(text)
            j = buf.find("\n", i)
            if j == -1:
                return buf[i:]
            raw = buf[i + 1 : j]
            buf = buf[j + 1 :]
            try:
                msg = json.loads(raw)
            except ValueError:
                self._emit_log(raw + "\n")
                continue
            self._handle(msg)

    def _handle(self, msg):
        t = msg.get("type")
        if t == "prompt":
            self.prompt = msg
            BUS.publish({"type": "prompt", "job": self.id, "prompt": msg})
        elif t == "prompt_done":
            if self.prompt and self.prompt.get("id") == msg.get("id"):
                self.prompt = None
            BUS.publish({"type": "prompt_done", "job": self.id, "id": msg.get("id")})
        elif t == "token":
            with self.lock:
                if not self.chat or self.chat[-1]["role"] != "assistant":
                    self.chat.append({"role": "assistant", "content": ""})
                self.chat[-1]["content"] += msg.get("text", "")
            BUS.publish({"type": "token", "job": self.id, "text": msg.get("text", ""), "end": msg.get("end")})
        elif t == "auto":
            self._emit_log(f"\n[Heretic Studio] Otomatik seçildi: {msg.get('message')} → {msg.get('answer')}\n")
        elif t == "error":
            self._emit_log(f"\n[Heretic Studio] HATA: {msg.get('text')}\n")
        elif t == "started":
            self._emit_log(f"[Heretic Studio] Başlatıldı: heretic {' '.join(msg.get('args', []))}\n")

    # --- kontrol
    def answer(self, resp):
        p = self.prompt
        if not p or resp.get("id") != p.get("id"):
            return False
        if p.get("kind") == "chat" and resp.get("text"):
            with self.lock:
                self.chat.append({"role": "user", "content": resp["text"]})
                self.chat.append({"role": "assistant", "content": ""})
        if p.get("kind") == "chat" and resp.get("cancel"):
            with self.lock:
                self.chat = []
        self._write(resp)
        self.prompt = None
        return True

    def _write(self, obj):
        if self.kanal:
            self.kanal.send(obj)

    def interrupt(self):
        self.stopping = True
        self._write({"cmd": "interrupt"})

    def kill(self):
        self.stopping = True
        surec_agacini_kapat(self.proc)

    def running(self):
        return self.proc.poll() is None


JOB = None
JOB_LOCK = threading.Lock()


# ---------------------------------------------------------------- sohbet motoru


class ChatEngine:
    def __init__(self):
        self.proc = None
        self.kanal = None
        self.state = "yok"
        self.model = None
        self.path = None
        self.details = {}
        self.error = None
        self.stderr_tail = []

    def info(self):
        return {
            "state": self.state,
            "model": self.model,
            "path": self.path,
            "details": self.details,
            "error": self.error,
        }

    def _set(self, state, **kw):
        self.state = state
        for k, v in kw.items():
            setattr(self, k, v)
        BUS.publish({"type": "sohbet_durum", "sohbet": self.info()})

    def start(self, folder: Path, model_path: str, four_bit: bool):
        self.close()
        cmd = [str(venv_python(folder)), "-u", str(ARACLAR / "sohbet_motoru.py"), model_path]
        if four_bit:
            cmd.append("--4bit")
        self.kanal = Kanal()
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1", **self.kanal.env())
        self.stderr_tail = []
        self.proc = subprocess.Popen(
            cmd,
            cwd=str(folder),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=NO_WINDOW,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        self._set("yukleniyor", model=Path(model_path).name, path=model_path, details={}, error=None)
        proc = self.proc
        threading.Thread(target=self._read, args=(proc,), daemon=True).start()
        threading.Thread(target=self._read_err, args=(proc,), daemon=True).start()

    def _read_err(self, proc):
        for line in proc.stderr:
            line = line.rstrip()
            if line:
                self.stderr_tail = (self.stderr_tail + [line])[-30:]

    def _read(self, proc):
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            t = msg.get("type")
            if t == "ready":
                self._set("hazir", details=msg)
            elif t == "token":
                BUS.publish({"type": "sohbet_token", "text": msg.get("text", "")})
            elif t == "done":
                self._set("hazir")
                BUS.publish({"type": "sohbet_bitti", "stats": msg})
            elif t == "error":
                if msg.get("fatal"):
                    self._set("hata", error=msg.get("text"))
                else:
                    self._set("hazir")
                    BUS.publish({"type": "sohbet_hata", "text": msg.get("text")})
            elif t == "log":
                BUS.publish({"type": "sohbet_log", "text": msg.get("text")})
        proc.wait()
        if proc is self.proc and self.state not in ("yok", "hata"):
            detail = "\n".join(self.stderr_tail[-8:])
            self._set("hata", error=f"Sohbet motoru kapandı (kod {proc.returncode}).\n{detail}")

    def send(self, obj):
        if not self.proc or self.proc.poll() is not None or not self.kanal:
            return False
        self.kanal.send(obj)
        return True

    def chat(self, messages, params):
        if self.state != "hazir":
            return False
        ok = self.send({"cmd": "chat", "messages": messages, **params})
        if ok:
            self._set("uretiyor")
        return ok

    def stop(self):
        self.send({"cmd": "stop"})

    def close(self):
        proc, kanal = self.proc, self.kanal
        self.proc, self.kanal = None, None
        if proc and proc.poll() is None:
            try:
                if kanal:
                    kanal.send({"cmd": "quit"})
                proc.wait(timeout=5)
            except Exception:
                surec_agacini_kapat(proc)
        if kanal:
            kanal.close()
        if self.state != "yok":
            self._set("yok", model=None, path=None, details={}, error=None)

    def active(self):
        return self.proc is not None and self.proc.poll() is None


CHAT = ChatEngine()


# ---------------------------------------------------------------- bilgi toplama

_gpu_cache = {"t": 0, "v": None}


def gpu_bilgi():
    if time.time() - _gpu_cache["t"] < 2:
        return _gpu_cache["v"]
    v = None
    try:
        out = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.used,memory.total,utilization.gpu,temperature.gpu,power.draw",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=4,
            creationflags=NO_WINDOW,
        )
        if out.returncode == 0 and out.stdout.strip():
            p = [x.strip() for x in out.stdout.strip().splitlines()[0].split(",")]

            def num(x):
                try:
                    return float(x)
                except ValueError:
                    return None

            v = {
                "name": p[0],
                "mem_used": num(p[1]),
                "mem_total": num(p[2]),
                "util": num(p[3]),
                "temp": num(p[4]),
                "power": num(p[5]) if len(p) > 5 else None,
            }
    except Exception:
        v = None
    _gpu_cache.update(t=time.time(), v=v)
    return v


def klasor_boyutu(path: Path):
    total = 0
    for f in path.glob("*"):
        if f.is_file():
            total += f.stat().st_size
    return total


def model_bilgi(d: Path, kayitli=False):
    tip = "lora" if (d / "adapter_config.json").exists() else "tam"
    kaynak = None
    try:
        if tip == "lora":
            kaynak = json.loads((d / "adapter_config.json").read_text(encoding="utf-8")).get(
                "base_model_name_or_path"
            )
        else:
            cfg = json.loads((d / "config.json").read_text(encoding="utf-8"))
            kaynak = cfg.get("_name_or_path") or (cfg.get("architectures") or [None])[0]
    except Exception:
        pass
    return {
        "ad": d.name,
        "yol": str(d),
        "tip": tip,
        "boyut_gb": round(klasor_boyutu(d) / 1024**3, 2),
        "degisim": d.stat().st_mtime,
        "kayitli": kayitli,
        "kaynak": kaynak,
    }


def model_mi(d: Path):
    return (d / "config.json").exists() or (d / "adapter_config.json").exists()


def gguf_mi(p: Path):
    return p.suffix.lower() == ".gguf" and p.is_file()


def gguf_bilgi(p: Path, proje, kayitli=False):
    st = p.stat()
    return {
        "ad": p.name,
        "yol": str(p),
        "tip": "gguf",
        "tur": "gguf",
        "boyut_gb": round(st.st_size / 1024**3, 2),
        "degisim": st.st_mtime,
        "kayitli": kayitli,
        "kaynak": None,
        "ayar": gguf_ayar(proje, str(p)),
    }


def modelleri_tara(folder: Path):
    result, seen = [], set()
    if folder and folder.exists():
        proje = proje_oku(folder)
        for g in sorted(folder.glob("*")):
            if gguf_mi(g) and str(g.resolve()).lower() not in seen:
                seen.add(str(g.resolve()).lower())
                result.append(gguf_bilgi(g, proje))
        for d in sorted(folder.iterdir()):
            if not d.is_dir() or d.name.lower() in ("venv", "__pycache__") or d.name.startswith("."):
                continue
            if d.name.lower().startswith("checkpoints"):
                continue
            for g in sorted(d.glob("*")):
                if gguf_mi(g) and str(g.resolve()).lower() not in seen:
                    seen.add(str(g.resolve()).lower())
                    result.append(gguf_bilgi(g, proje))
            candidates = [d] if model_mi(d) else [c for c in d.iterdir() if c.is_dir() and model_mi(c)]
            for c in candidates:
                key = str(c.resolve()).lower()
                if key not in seen:
                    seen.add(key)
                    result.append(model_bilgi(c))
        for p in proje.get("modeller", []):
            c = Path(p)
            key = str(c.resolve()).lower() if c.exists() else p.lower()
            if key in seen:
                continue
            seen.add(key)
            if c.suffix.lower() == ".gguf":
                if gguf_mi(c):
                    result.append(gguf_bilgi(c, proje, kayitli=True))
                else:
                    result.append({"ad": c.name, "yol": p, "tip": "gguf", "tur": "gguf",
                                   "kayitli": True, "eksik": True})
            elif c.exists() and model_mi(c):
                result.append(model_bilgi(c, kayitli=True))
            else:
                result.append({"ad": c.name, "yol": p, "tip": "?", "kayitli": True, "eksik": True})
    return result


def klasor_durumu(folder: Path):
    if not folder:
        return None
    vp = venv_python(folder)
    site = folder / "venv" / "Lib" / "site-packages"
    heretic_ver = None
    torch_ver = None
    if site.exists():
        for d in site.glob("heretic_llm-*.dist-info"):
            heretic_ver = d.name[: -len(".dist-info")].split("-")[1]
        for d in site.glob("torch-*.dist-info"):
            torch_ver = d.name[len("torch-") : -len(".dist-info")]
    ckpts = []
    if folder.exists():
        for d in folder.iterdir():
            if d.is_dir() and d.name.lower().startswith("checkpoints"):
                ckpts += [str(f) for f in d.glob("*.jsonl")]
    return {
        "yol": str(folder),
        "var": folder.exists(),
        "venv": vp.exists(),
        "heretic": heretic_ver,
        "torch": torch_ver,
        "torch_cuda": bool(torch_ver and "+cu" in torch_ver),
        "calisma_sayisi": len(ckpts),
    }


_study_cache = {"key": None, "v": None}
_study_lock = threading.Lock()


def calismalari_oku(folder: Path, zorla=False):
    files = []
    for d in folder.iterdir():
        if d.is_dir() and d.name.lower().startswith("checkpoints"):
            for f in d.glob("*.jsonl"):
                s = f.stat()
                files.append((str(f), s.st_mtime, s.st_size))
    key = (str(folder), tuple(sorted(files)))
    with _study_lock:
        if not zorla and _study_cache["key"] == key:
            return _study_cache["v"]
        if not files:
            v = {"studies": []}
        else:
            vp = venv_python(folder)
            if not vp.exists():
                return {"studies": [], "error": "Bu klasörde venv bulunamadı."}
            out = subprocess.run(
                [str(vp), "-I", str(ARACLAR / "calismalar.py"), str(folder)],
                capture_output=True,
                timeout=180,
                creationflags=NO_WINDOW,
                env=dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1"),
            )
            text = out.stdout.decode("utf-8", "replace").strip()
            try:
                v = json.loads(text.splitlines()[-1] if text else "{}")
            except ValueError:
                v = {"studies": [], "error": (out.stderr.decode("utf-8", "replace") or text)[-1500:]}
        _study_cache.update(key=key, v=v)
        return v


def _ps_diyalog(script, degerler):
    """Diyalog betiğini çalıştırır. İstekten gelen metinler betiğe ASLA gömülmez (PowerShell ’ ‘ gibi
    Unicode tırnakları da tırnak sayar): ortam değişkeni olarak geçer, betik $env:HS_... ile okur."""
    env = dict(os.environ)
    env.update({k: str(v).replace("\0", "") for k, v in degerler.items()})
    out = subprocess.run(
        ["powershell", "-NoProfile", "-STA", "-Command", script],
        capture_output=True,
        timeout=600,
        creationflags=NO_WINDOW,
        env=env,
    )
    yol = out.stdout.decode("utf-8", "replace").strip()
    return yol or None


def klasor_sec_dialog(baslik="Klasör seçin", baslangic=""):
    script = (
        "Add-Type -AssemblyName System.Windows.Forms;"
        "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
        "$f=New-Object System.Windows.Forms.FolderBrowserDialog;"
        "$f.Description=$env:HS_DIYALOG_BASLIK;"
        "$f.UseDescriptionForTitle=$true;$f.ShowNewFolderButton=$true;"
        "if($env:HS_DIYALOG_BASLANGIC){$f.SelectedPath=$env:HS_DIYALOG_BASLANGIC};"
        "$o=New-Object System.Windows.Forms.Form -Property @{TopMost=$true};"
        "if($f.ShowDialog($o) -eq 'OK'){Write-Output $f.SelectedPath}"
    )
    return _ps_diyalog(script, {"HS_DIYALOG_BASLIK": baslik or "", "HS_DIYALOG_BASLANGIC": baslangic or ""})


GGUF_FILTRESI = "GGUF modelleri (*.gguf)|*.gguf"


def dosya_sec_dialog(baslik="Dosya seçin"):
    """Süzgeç her zaman sabit GGUF_FILTRESI'dir (istemciden alınmaz)."""
    script = (
        "Add-Type -AssemblyName System.Windows.Forms;"
        "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
        "$f=New-Object System.Windows.Forms.OpenFileDialog;"
        "$f.Title=$env:HS_DIYALOG_BASLIK;"
        f"$f.Filter='{GGUF_FILTRESI}';"
        "$f.Multiselect=$false;$f.CheckFileExists=$true;"
        "$o=New-Object System.Windows.Forms.Form -Property @{TopMost=$true};"
        "if($f.ShowDialog($o) -eq 'OK'){Write-Output $f.FileName}"
    )
    return _ps_diyalog(script, {"HS_DIYALOG_BASLIK": baslik or ""})


# ---------------------------------------------------------------- iş başlatma


def heretic_env(folder: Path, model: str):
    env = dict(os.environ)
    env.update(
        PYTHONIOENCODING="utf-8",
        PYTHONUTF8="1",
        PYTHONUNBUFFERED="1",
        COLUMNS="160",
        TERM="dumb",
        HS_DEFAULT_SAVE=str(folder / (guvenli_ad(model) + "-heretic")),
    )
    return env


def gpu_cakismasi():
    """JOB_LOCK altında çağrılmalı. Ekran kartını Heretic işi ya da transformers sohbeti tutuyorsa Türkçe mesaj döner."""
    if JOB and JOB.running() and getattr(JOB, "kind", None) != "kurulum":
        return "Heretic şu an ekran kartını kullanıyor. Önce işlemi bitirin ya da durdurun."
    if CHAT.active():
        return "Sohbet motoru ekran kartını kullanıyor. Önce sohbet modelini kapatın."
    return None


def bekci_mesgul():
    return bool(AJAN.tur_suruyor() or AJAN.izin_bekliyor() or KURULUM_KILIDI.locked()
                or AJAN_BASLAT_KILIDI.locked() or MOTOR.bilgi().get("durum") == "yukleniyor"
                or atolye_mesgul())


def tam_sayi(body, anahtar, alt, ust):
    """body[anahtar] yoksa None; geçersizse ValueError."""
    d = body.get(anahtar)
    if d is None or d == "":
        return None
    try:
        n = int(d)
    except (TypeError, ValueError):
        raise ValueError(f"'{anahtar}' bir sayı olmalı.")
    if not alt <= n <= ust:
        raise ValueError(f"'{anahtar}' {alt} ile {ust} arasında olmalı.")
    return n


def motor_kur_is(tur):
    def ilerleme(o):
        BUS.publish(dict(o, type="motor_indirme"))

    try:
        motor_kur(tur, ilerleme)
    except Exception as e:  # noqa: BLE001
        BUS.publish({"type": "motor_indirme", "asama": "hata", "dosya": "", "indirilen": 0,
                     "toplam": 0, "hata": f"Motor kurulamadı: {e}"})
    finally:
        KURULUM_KILIDI.release()


def varsayilan_gguf(folder):
    """Ajan için kullanılacak GGUF: çalışan motor > son kullanılan > klasördeki ilk .gguf."""
    b = MOTOR.bilgi()
    if MOTOR.aktif() and b.get("yol"):
        return b["yol"]
    son = proje_oku(folder).get("son_gguf")
    if son and Path(son).is_file():
        return son
    for m in modelleri_tara(folder):
        if m.get("tur") == "gguf" and not m.get("eksik"):
            return m["yol"]
    return None


def _ajan_hata(mesaj):
    # AJAN durumu da "hata" olsun; yoksa arayüzün /api/durum yoklaması "durdu" ile hatayı siler.
    bildir = getattr(AJAN, "hata_bildir", None)
    if bildir:
        bildir(mesaj)
    else:
        BUS.publish({"type": "ajan_durum", "durum": "hata", "hata": mesaj})


def ajan_baslat_is(folder, yol, sahte):
    try:
        if sahte:
            if KAPANIYOR.is_set():
                return
            AJAN.baslat(folder, "http://127.0.0.1:1", "sahte", VARSAYILAN_BAGLAM,
                        komut=[sys.executable, str(APP_DIR / "tests" / "sahte_acp.py")],
                        ayarlar=AYARLAR)
            if KAPANIYOR.is_set():
                AJAN.kapat()
            return
        if KAPANIYOR.is_set():
            return
        if not MOTOR.aktif():
            ayar = gguf_ayar(proje_oku(folder), yol)
            with JOB_LOCK:  # kontrol + başlatma tek adımda; MOTOR.baslat durumu "yukleniyor" yapar
                hata = gpu_cakismasi()
                if not hata and KURULUM_KILIDI.locked():
                    hata = MOTOR_KURULUYOR_MESAJI
                if hata:
                    return _ajan_hata(hata)
                if KAPANIYOR.is_set():
                    return
                MOTOR.baslat(yol, ayar["baglam"], ayar["cpu_moe"])
        bitis = time.time() + 330
        while True:
            if KAPANIYOR.is_set():
                MOTOR.kapat()
                return
            b = MOTOR.bilgi()
            if b["durum"] == "hazir":
                break
            if b["durum"] != "yukleniyor":
                return _ajan_hata(b.get("hata") or "Motor kapatıldı ya da başlatılamadı.")
            if time.time() > bitis:
                return _ajan_hata("Motor zamanında hazır olmadı.")
            time.sleep(0.5)
        if KAPANIYOR.is_set():
            return
        AJAN.baslat(folder, MOTOR.url, b["model"], b["baglam"], ayarlar=AYARLAR)
        if KAPANIYOR.is_set():  # temizle() AJAN.baslat sürerken çalıştıysa
            AJAN.kapat()
            MOTOR.kapat()
    except Exception as e:  # noqa: BLE001
        _ajan_hata(f"Ajan başlatılamadı: {e}")
    finally:
        AJAN_BASLAT_KILIDI.release()


def ajan_baslat_denetle(folder, yol_istek=""):
    """/api/ajan/baslat ön denetimleri (GPU kilidi kuralları dahil).

    Başarılıysa AJAN_BASLAT_KILIDI ALINMIŞ olarak (None, (yol, sahte)) döner; çağıran ajan_baslat_is'i
    başlatmalı (kilidi o bırakır) ya da kilidi kendisi bırakmalı. Başarısızsa ((kod, gövde), None)."""
    with JOB_LOCK:
        hata = gpu_cakismasi()
    if hata:
        return (409, {"hata": hata}), None
    sahte = os.environ.get("HS_SAHTE_ACP") == "1" and not DONMUS
    yol = None
    if not sahte:
        if goose_bul(AYARLAR) is None:
            return (400, {"hata": GOOSE_YOK_MESAJI, "goose_yok": True}), None
        if KURULUM_KILIDI.locked():
            return (409, {"hata": MOTOR_KURULUYOR_MESAJI}), None
        if llama_server_yolu() is None:
            return (400, {"hata": "Motor kurulu değil. Önce motoru kurun."}), None
        yol = (yol_istek or "").strip().strip('"') or varsayilan_gguf(folder)
        if not yol or not gguf_mi(Path(yol)):
            return (400, {"hata": "GGUF modeli bulunamadı. Önce bir .gguf dosyası ekleyin."}), None
    if not AJAN_BASLAT_KILIDI.acquire(blocking=False):
        return (409, {"hata": "Ajan zaten başlatılıyor."}), None
    if not sahte and KURULUM_KILIDI.locked():  # kur: önce kilit, sonra bu kilidi denetler (simetrik)
        AJAN_BASLAT_KILIDI.release()
        return (409, {"hata": MOTOR_KURULUYOR_MESAJI}), None
    return None, (yol, sahte)


# ---------------------------------------------------------------- Atölye

ATOLYE_CALISIYOR_MESAJI = "Atölye çalışıyor. Bitmesini bekleyin ya da Atölye'yi durdurun."
ATOLYE_AJAN_TURU_MESAJI = "Ajan sekmesinde bir sohbet turu sürüyor. Bitmesini bekleyin."
ATOLYE_PROJE_ADI = re.compile(r"[A-Za-z0-9_]{1,40}")
ATOLYE_DOSYA_SINIRI = 500
ATOLYE_ATLA_DIZIN = {"build", ".gradle", ".atolye", ".idea", ".git"}
ATOLYE_TARIF_SINIRI = 8000
ATOLYE_YONERGE = (
    "Android araçlarını Android Studio ile kurun:\n"
    "1) Android Studio'yu açın (kurulu değilse developer.android.com/studio adresinden indirin).\n"
    "2) More Actions (ya da Tools) → SDK Manager'ı açın.\n"
    "3) SDK Platforms sekmesinde Android 36 (API 36) platformunu işaretleyin.\n"
    "4) SDK Tools sekmesinde Android SDK Build-Tools ve Android SDK Platform-Tools'u işaretleyin.\n"
    "5) Apply / OK ile kurun; çıkan lisans sözleşmelerini okuyup kendiniz kabul edin.\n"
    "JDK için Android Studio ile gelen JBR yeterlidir. Kurulum bitince araç durumunu yenileyin."
)
TELEFON_YOK_MESAJI = ("Bağlı telefon bulunamadı. Telefonu USB kablosuyla bağlayın, Geliştirici seçeneklerinden "
                      "USB hata ayıklamayı açın ve telefonda çıkan izni onaylayın.")


ATOLYE_HAZIRLIK_MESAJI = "Şablon hazırlanıyor (Gradle önbelleği). Bitmesini bekleyin ya da Atölye'yi durdurun."
ATOLYE_DOSYA_HATASI = ("Proje klasörü hazırlanamadı (şablon kopyalanamadı). Atölye şablonunun (sablonlar klasörü) "
                       "exe'nin yanında olduğunu ve Heretic klasörüne yazılabildiğini denetleyin.")


def atolye_mesgul():
    return bool(ATOLYE.calisiyor() or ATOLYE_BASLAT_KILIDI.locked())


def atolye_hazirlik_suruyor():
    try:
        return bool(ATOLYE.hazirlik_suruyor())
    except AttributeError:
        return False


def ajan_tur_mesaji(varsayilan):
    """Ajan meşgulken: takılı (iptal edilmiş) Atölye turuysa yeniden başlatma ipucu verir."""
    try:
        takili = bool(AJAN.atolye_turu_takili())
    except Exception:  # noqa: BLE001 - eski/sahte ajan
        takili = False
    return atolye.ATOLYE_TAKILI_TUR_MESAJI if takili else varsayilan


def atolye_proje_yolu(folder, ad):
    """Geçerli ad ve <klasör>/Projeler altında var olan klasörse yolu, değilse None döner."""
    if not folder or not isinstance(ad, str) or not ATOLYE_PROJE_ADI.fullmatch(ad):
        return None
    kok = Path(folder) / "Projeler"
    yol = kok / ad
    try:
        if yol.is_dir() and yol.resolve().parent == kok.resolve():
            return yol
    except OSError:
        pass
    return None


def atolye_apk(proje: Path):
    d = proje / "app" / "build" / "outputs" / "apk" / "debug"
    try:
        apkler = sorted((f for f in d.glob("*.apk") if f.is_file()), key=lambda f: f.stat().st_mtime, reverse=True)
    except OSError:
        return None
    return apkler[0] if apkler else None


def atolye_dosyalari(proje: Path, sinir=ATOLYE_DOSYA_SINIRI):
    """Proje dosyaları (göreli, posix); build/.gradle/.atolye hariç. (liste, kesildi_mi) döner."""
    sonuc = []
    for kok, dizinler, dosyalar in os.walk(proje):
        dizinler[:] = sorted(d for d in dizinler if d not in ATOLYE_ATLA_DIZIN)
        rel = Path(kok).relative_to(proje)
        for f in sorted(dosyalar):
            sonuc.append((rel / f).as_posix())
            if len(sonuc) >= sinir:
                return sonuc, True
    return sonuc, False


def atolye_proje_bilgisi(yol: Path):
    durum = None
    if ATOLYE.calisiyor():
        canli = ATOLYE.durum()
        if canli.get("proje") == yol.name:
            durum = canli
    if durum is None:
        try:
            durum = json.loads((yol / ".atolye" / "durum.json").read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            durum = None
        if not isinstance(durum, dict):
            durum = {"proje": yol.name, "asama": "bilinmiyor"}
    dosyalar, kesik = atolye_dosyalari(yol)
    apk = atolye_apk(yol)
    boyut = None
    if apk:
        try:
            boyut = apk.stat().st_size
        except OSError:
            apk = None
    return {"ad": yol.name, "yol": str(yol), "durum": durum, "dosyalar": dosyalar, "dosyalar_kesik": kesik,
            "apk": str(apk) if apk else None, "boyut": boyut}


def atolye_arac_bilgisi():
    d = atolye.android_arac_durumu()
    d["cihazlar"] = atolye.adb_cihazlar(d) if d.get("adb") else []
    d["gradle_hazir"] = bool(atolye.gradle_onbellek_hazir())   # sıcak önbellek: "Şablonu hazırla" gerekmez
    try:
        d["hazirlik"] = ATOLYE.hazirlik_durumu()
    except AttributeError:
        d["hazirlik"] = {"suruyor": False, "son": None}
    return d


def _atolye_arac_eksik(e):
    return {"hata": str(e), "eksikler": list(e.eksikler), "arac_eksik": True}


def atolye_baslat_is(folder, yol, sahte, islem, proje):
    """ATOLYE_BASLAT_KILIDI ve AJAN_BASLAT_KILIDI alınmış olarak çağrılır: önce ajanı (gerekirse motoru)
    başlatır, sonra islem()'i (ATOLYE.yeni/istek) çağırır. Hata olursa atolye_sonuc ok=false yayınlar."""
    hata = None
    try:
        ajan_baslat_is(folder, yol, sahte)  # AJAN_BASLAT_KILIDI'ni bırakır
        if KAPANIYOR.is_set():
            return
        bilgi = AJAN.bilgi()
        if ATOLYE_IPTAL.is_set():
            hata = "Durduruldu"
        elif bilgi.get("durum") != "bagli":
            hata = bilgi.get("hata") or "Ajan başlatılamadı."
        else:
            ad = islem()
            proje = proje or ad
    except AtolyeAracEksik as e:
        hata = str(e)
    except OSError as e:   # şablon kopyalama: İngilizce Windows hatası yerine Türkçe mesaj
        hata = f"{ATOLYE_DOSYA_HATASI} ({e})"
    except Exception as e:  # noqa: BLE001 - ValueError/RuntimeError Türkçe mesaj taşır
        hata = str(e) or "Atölye başlatılamadı."
    finally:
        ATOLYE_BASLAT_KILIDI.release()
        if hata:
            BUS.publish({"type": "atolye_sonuc", "proje": proje, "ok": False, "apk": None, "boyut": None,
                         "hata": hata})


def atolye_calistir(folder, islem, proje=None):
    """/api/atolye/yeni ve /istek ortak akışı; (kod, gövde) döner. Ajan bağlıysa islem() hemen çağrılır;
    değilse ajan_baslat_is arka planda çalışır ve islem() ondan sonra çağrılır (baslatiliyor=True)."""
    if atolye_mesgul():
        return 409, {"hata": ATOLYE_CALISIYOR_MESAJI}
    if atolye_hazirlik_suruyor():
        return 409, {"hata": ATOLYE_HAZIRLIK_MESAJI}
    if AJAN.tur_suruyor():
        return 409, {"hata": ajan_tur_mesaji(ATOLYE_AJAN_TURU_MESAJI)}
    arac = atolye.android_arac_durumu()
    if not arac.get("hazir"):
        return 409, _atolye_arac_eksik(AtolyeAracEksik(arac.get("eksikler")))
    if AJAN.bilgi().get("durum") == "bagli":
        try:
            ad = islem()
        except AtolyeAracEksik as e:
            return 409, _atolye_arac_eksik(e)
        except OSError as e:
            return 500, {"hata": f"{ATOLYE_DOSYA_HATASI} ({e})"}
        except ValueError as e:
            return 400, {"hata": str(e) or "Geçersiz istek."}
        except RuntimeError as e:
            m = str(e)
            return 409, {"hata": ATOLYE_CALISIYOR_MESAJI if m == "Atölye çalışıyor" else (m or ATOLYE_CALISIYOR_MESAJI)}
        return 200, {"ok": True, "proje": proje or ad, "baslatiliyor": False}
    if not ATOLYE_BASLAT_KILIDI.acquire(blocking=False):
        return 409, {"hata": ATOLYE_CALISIYOR_MESAJI}
    try:
        hata, hazir = ajan_baslat_denetle(folder)
        if hata:
            ATOLYE_BASLAT_KILIDI.release()
            return hata
        yol, sahte = hazir
        ATOLYE_IPTAL.clear()
        BUS.publish({"type": "atolye_baslatma", "durum": "ajan_baslatiliyor", "proje": proje})
        try:
            threading.Thread(target=atolye_baslat_is, args=(folder, yol, sahte, islem, proje),
                             daemon=True).start()
        except BaseException:
            AJAN_BASLAT_KILIDI.release()
            raise
    except BaseException:
        if ATOLYE_BASLAT_KILIDI.locked():
            ATOLYE_BASLAT_KILIDI.release()
        raise
    return 200, {"ok": True, "proje": proje, "baslatiliyor": True}


def is_baslat(body):
    global JOB
    folder = aktif_klasor()
    if not folder or not folder.exists():
        return 400, {"hata": "Önce bir Heretic klasörü seçin."}
    tur = body.get("tur")
    with JOB_LOCK:
        if JOB and JOB.running():
            return 409, {"hata": "Zaten çalışan bir işlem var. Önce onu durdurun."}

        if tur != "kurulum" and MOTOR.aktif():
            return 409, {"hata": MOTOR_ACIK_MESAJI}

        if tur == "kurulum":
            pyc = sistem_python()
            if not pyc:
                return 400, {"hata": "Bilgisayarda Python bulunamadı. Önce python.org'dan Python kurun."}
            cmd = pyc + ["-u", str(ARACLAR / "kurulum.py"), str(folder), body.get("cuda", "cu128")]
            env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1", PYTHONUNBUFFERED="1")
            JOB = Job("kurulum", "Heretic kurulumu", cmd, folder, env, proto=False)
            BUS.publish({"type": "job", "job": JOB.info()})
            return 200, {"ok": True, "job": JOB.info()}

        if not venv_python(folder).exists():
            return 400, {"hata": "Bu klasörde Heretic kurulu değil (venv yok). Ana sayfadan kurulum yapabilirsiniz."}
        if CHAT.active():
            return 409, {"hata": "Sohbet motoru ekran kartını kullanıyor. Önce sohbet modelini kapatın.", "sohbet_acik": True}

        model = (body.get("model") or "").strip()
        if not model:
            return 400, {"hata": "Model adı ya da klasörü girin."}
        ckpt = (body.get("checkpoint_dir") or "checkpoints").strip() or "checkpoints"
        args = ["--model", model, "--study-checkpoint-dir", ckpt]
        auto = []
        proceed = "How would you like to proceed?"

        if tur == "yeni":
            mevcut = checkpoint_dosyasi(folder, ckpt, model).exists()
            secim = body.get("mevcut")
            if mevcut and secim not in ("devam", "sifirla"):
                return 409, {"mevcut": True, "hata": "Bu model için önceki bir çalışma var."}
            if mevcut and secim == "sifirla":
                auto.append({"match": proceed, "value": "restart"})
            elif mevcut:
                auto.append({"match": proceed, "value": "continue"})

            def add(flag, key, cast=str):
                v = body.get(key)
                if v not in (None, ""):
                    args.extend([flag, str(cast(v))])

            add("--n-trials", "n_trials", int)
            add("--n-startup-trials", "n_startup_trials", int)
            add("--max-batch-size", "max_batch_size", int)
            add("--kl-divergence-scale", "kl_scale", float)
            add("--seed", "seed", int)
            add("--max-response-length", "max_response_length", int)
            if body.get("dort_bit"):
                args += ["--quantization", "bnb_4bit"]
            if body.get("cevaplari_yaz"):
                args += ["--print-responses"]
            if body.get("sistem_mesaji"):
                args += ["--system-prompt", body["sistem_mesaji"]]
            extra = (body.get("ek_ayarlar") or "").strip()
            if extra:
                import shlex

                args += shlex.split(extra, posix=True)
            title = f"Yeni model: {model}"
        elif tur == "devam":
            auto.append({"match": proceed, "value": "continue"})
            title = f"Sonuçlar: {model}"
        elif tur == "ek":
            adet = int(body.get("adet") or 100)
            auto += [
                {"match": proceed, "value": "continue"},
                {"match": "Which trial do you want to use?", "value": "continue"},
                {"match": "How many additional trials", "text": str(adet)},
            ]
            title = f"Ek deneme (+{adet}): {model}"
        else:
            return 400, {"hata": "Bilinmeyen işlem türü."}

        env = heretic_env(folder, model)
        env["HS_AUTO"] = json.dumps(auto)
        cmd = [str(venv_python(folder)), "-u", str(ARACLAR / "heretic_kopru.py")] + args
        JOB = Job(tur, title, cmd, folder, env, proto=True, model=model)
        BUS.publish({"type": "job", "job": JOB.info()})
        return 200, {"ok": True, "job": JOB.info()}


# ---------------------------------------------------------------- HTTP


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _json(self, code, obj):
        try:
            data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        except UnicodeEncodeError:  # eşsiz vekil karakter (ör. bozuk dosya adı): kaçışlı ASCII JSON
            data = json.dumps(obj, ensure_ascii=True).encode("ascii")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except ValueError:
            return {}

    def _local_only(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost")

    def do_GET(self):
        if not self._local_only():
            return self._json(403, {"hata": "yasak"})
        path = urlparse(self.path).path
        try:
            if path in ("/", "/index.html"):
                data = (ARAYUZ / "index.html").read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)
            elif path == "/api/durum":
                folder = aktif_klasor()
                self._json(
                    200,
                    {
                        "klasor": str(folder) if folder else None,
                        "son_klasorler": AYARLAR.get("son_klasorler", []),
                        "klasor_durum": klasor_durumu(folder),
                        "gpu": gpu_bilgi(),
                        "is": JOB.info() if JOB else None,
                        "sohbet": CHAT.info(),
                        "motor": MOTOR.bilgi(),
                        "ajan": AJAN.bilgi(),
                        "motor_surum": motor_surumu(),
                        "motor_kurulu": llama_server_yolu() is not None,
                        "motor_kuruluyor": KURULUM_KILIDI.locked(),
                        "goose": str(goose_bul(AYARLAR) or "") or None,
                        "atolye": ATOLYE.durum(),
                        "atolye_baslatiliyor": ATOLYE_BASLAT_KILIDI.locked(),
                    },
                )
            elif path == "/api/modeller":
                folder = aktif_klasor()
                self._json(200, {"modeller": modelleri_tara(folder) if folder else []})
            elif path == "/api/calismalar":
                folder = aktif_klasor()
                if not folder or not folder.exists():
                    return self._json(200, {"studies": []})
                zorla = "yenile=1" in (urlparse(self.path).query or "")
                self._json(200, calismalari_oku(folder, zorla))
            elif path == "/api/ajan/sohbetler":
                self._json(200, {"sohbetler": AJAN.sohbetler()})
            elif path == "/api/ajan/gecmis":
                try:
                    no = int((parse_qs(urlparse(self.path).query).get("no") or [""])[0])
                except ValueError:
                    return self._json(400, {"hata": "Sohbet numarası geçersiz."})
                baslamadi = AJAN.bilgi().get("durum") == "durdu" and not AJAN.sohbetler()
                self._json(200, {"gecmis": [] if baslamadi else AJAN.gecmis(no)})
            elif path == "/api/atolye/arac-durumu":
                self._json(200, atolye_arac_bilgisi())
            elif path == "/api/atolye/projeler":
                folder = aktif_klasor()
                self._json(200, {"projeler": ATOLYE.projeler(folder) if folder else []})
            elif path == "/api/atolye/proje":
                ad = (parse_qs(urlparse(self.path).query).get("ad") or [""])[0]
                yol = atolye_proje_yolu(aktif_klasor(), ad)
                if yol is None:
                    return self._json(400, {"hata": "Proje adı geçersiz ya da proje bulunamadı."})
                self._json(200, atolye_proje_bilgisi(yol))
            elif path == "/api/olaylar":
                self._sse()
            else:
                self._json(404, {"hata": "bulunamadı"})
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as e:  # noqa: BLE001
            try:
                self._json(500, {"hata": f"{type(e).__name__}: {e}"})
            except Exception:
                pass

    def _sse(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        q = BUS.subscribe()
        try:
            snap = {
                "type": "snapshot",
                "is": JOB.info(full=True) if JOB else None,
                "sohbet": CHAT.info(),
                "motor": MOTOR.bilgi(),
                "ajan": AJAN.bilgi(),
                "atolye": ATOLYE.durum(),
            }
            self.wfile.write(sse_veri(snap))
            self.wfile.flush()
            while True:
                try:
                    evt = q.get(timeout=15)
                    batch = [evt]
                    # Birikmiş olayları tek seferde gönder.
                    while len(batch) < 500:
                        try:
                            batch.append(q.get_nowait())
                        except queue.Empty:
                            break
                    self.wfile.write(b"".join(sse_veri(e) for e in batch))
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                self.wfile.flush()
        except Exception:
            pass
        finally:
            BUS.unsubscribe(q)
            self.close_connection = True

    def do_POST(self):
        global JOB
        if not self._local_only():
            return self._json(403, {"hata": "yasak"})
        path = urlparse(self.path).path
        if self.headers.get("Sec-Fetch-Site", "").lower() == "cross-site":
            return self._json(403, {"hata": "yasak"})
        origin = self.headers.get("Origin")
        if origin is not None:
            port = self.server.server_address[1]
            if origin not in (f"http://127.0.0.1:{port}", f"http://localhost:{port}"):
                return self._json(403, {"hata": "yasak"})
        if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
            return self._json(415, {"hata": "İçerik türü application/json olmalı."})
        body = self._body()
        if not isinstance(body, dict):
            return self._json(400, {"hata": "İstek gövdesi bir JSON nesnesi olmalı."})
        try:
            if path == "/api/klasor":
                yol = (body.get("yol") or "").strip().strip('"')
                if not yol:
                    return self._json(400, {"hata": "Klasör yolu boş."})
                p = Path(yol)
                if not p.exists():
                    if body.get("olustur"):
                        p.mkdir(parents=True, exist_ok=True)
                    else:
                        return self._json(404, {"hata": "Klasör bulunamadı.", "yok": True})
                p = p.resolve()
                if JOB and JOB.running():
                    return self._json(409, {"hata": "Çalışan işlem varken klasör değiştirilemez."})
                if atolye_mesgul():
                    return self._json(409, {"hata": "Atölye çalışırken klasör değiştirilemez."})
                CHAT.close()
                AJAN.kapat()
                AYARLAR["klasor"] = str(p)
                son = [str(p)] + [x for x in AYARLAR.get("son_klasorler", []) if x.lower() != str(p).lower()]
                AYARLAR["son_klasorler"] = son[:8]
                ayarlari_yaz(AYARLAR)
                self._json(200, {"ok": True, "klasor_durum": klasor_durumu(p)})
            elif path == "/api/klasor-sec":
                yol = klasor_sec_dialog(str(body.get("baslik") or "Klasör seçin"), str(body.get("baslangic") or ""))
                self._json(200, {"yol": yol})
            elif path == "/api/dosya-sec":
                yol = dosya_sec_dialog(str(body.get("baslik") or "Dosya seçin"))  # filtre yok sayılır
                self._json(200, {"yol": yol})
            elif path == "/api/model-ekle":
                folder = aktif_klasor()
                p = Path((body.get("yol") or "").strip().strip('"'))
                if not folder:
                    return self._json(400, {"hata": "Önce Heretic klasörü seçin."})
                if p.suffix.lower() == ".gguf":
                    if not p.is_absolute():
                        return self._json(400, {"hata": "GGUF yolu tam (mutlak) olmalı."})
                    if not p.is_file():
                        return self._json(400, {"hata": "GGUF dosyası bulunamadı."})
                    p = p.resolve()
                elif not p.exists() or not model_mi(p):
                    return self._json(400, {"hata": "Bu klasörde model bulunamadı (config.json ya da adapter_config.json yok)."})
                data = proje_oku(folder)
                lst = data.get("modeller", [])
                if str(p) not in lst:
                    lst.append(str(p))
                data["modeller"] = lst
                proje_yaz(folder, data)
                self._json(200, {"ok": True})
            elif path == "/api/model-cikar":
                folder = aktif_klasor()
                data = proje_oku(folder)
                data["modeller"] = [x for x in data.get("modeller", []) if x != body.get("yol")]
                proje_yaz(folder, data)
                self._json(200, {"ok": True})
            elif path == "/api/klasorde-goster":
                yol = body.get("yol") or ""
                if yol and Path(yol).exists():
                    subprocess.Popen(["explorer", "/select,", str(Path(yol))])
                self._json(200, {"ok": True})
            elif path == "/api/is/baslat":
                code, obj = is_baslat(body)
                self._json(code, obj)
            elif path == "/api/is/cevap":
                if not JOB or not JOB.running():
                    return self._json(409, {"hata": "Çalışan işlem yok."})
                ok = JOB.answer(body)
                self._json(200 if ok else 409, {"ok": ok})
            elif path == "/api/is/durdur":
                if JOB and JOB.running():
                    if body.get("zorla"):
                        JOB.kill()
                    else:
                        JOB.interrupt()
                self._json(200, {"ok": True})
            elif path == "/api/is/temizle":
                with JOB_LOCK:
                    if JOB and not JOB.running():
                        JOB = None
                BUS.publish({"type": "job", "job": None})
                self._json(200, {"ok": True})
            elif path == "/api/sohbet/yukle":
                if str(body.get("yol") or "").strip().strip('"').lower().endswith(".gguf"):
                    return self._json(400, {"hata": "GGUF modelleri Ajan sekmesindeki yerel motorla çalışır."})
                with JOB_LOCK:  # kontrol + başlatma tek adımda (motor/iş başlatmalarıyla yarışmasın)
                    if MOTOR.aktif():
                        return self._json(409, {"hata": MOTOR_ACIK_MESAJI})
                    folder = aktif_klasor()
                    if not folder or not venv_python(folder).exists():
                        return self._json(400, {"hata": "Heretic klasöründe venv bulunamadı."})
                    if JOB and JOB.running() and JOB.kind != "kurulum":
                        return self._json(409, {"hata": "Heretic şu an ekran kartını kullanıyor. Önce işlemi bitirin ya da durdurun."})
                    yol = body.get("yol") or ""
                    if not Path(yol).exists():
                        return self._json(400, {"hata": "Model klasörü bulunamadı."})
                    CHAT.start(folder, yol, bool(body.get("dort_bit")))
                self._json(200, {"ok": True})
            elif path == "/api/sohbet/gonder":
                params = {
                    "max_new_tokens": int(body.get("max_tokens") or 1024),
                    "temperature": float(body.get("sicaklik") if body.get("sicaklik") is not None else 0.7),
                    "top_p": float(body.get("top_p") or 0.9),
                }
                ok = CHAT.chat(body.get("mesajlar") or [], params)
                self._json(200 if ok else 409, {"ok": ok, "hata": None if ok else "Model hazır değil."})
            elif path == "/api/sohbet/durdur":
                CHAT.stop()
                self._json(200, {"ok": True})
            elif path == "/api/sohbet/kapat":
                CHAT.close()
                self._json(200, {"ok": True})
            elif path.startswith(("/api/motor/", "/api/ajan/")):
                self._ajan_motor_post(path, body)
            elif path.startswith("/api/atolye/"):
                self._atolye_post(path, body)
            elif path == "/api/kapat":
                self._json(200, {"ok": True})
                threading.Thread(target=kapat, daemon=True).start()
            else:
                self._json(404, {"hata": "bulunamadı"})
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as e:  # noqa: BLE001
            try:
                self._json(500, {"hata": f"{type(e).__name__}: {e}"})
            except Exception:
                pass


    def _ajan_motor_post(self, path, body):
        if path == "/api/motor/kur":
            tur = body.get("tur") or MOTOR_VARSAYILAN_TUR
            if not isinstance(tur, str):
                return self._json(400, {"hata": "Motor türü metin olmalı."})
            try:
                paket_sec([], tur)
            except ValueError as e:
                return self._json(400, {"hata": str(e)})
            with JOB_LOCK:  # motor/ajan başlatmalarıyla aynı kilit: önce kilidi al, sonra durumu denetle
                if not KURULUM_KILIDI.acquire(blocking=False):
                    return self._json(409, {"hata": "Motor kurulumu zaten sürüyor."})
                if MOTOR.aktif() or AJAN_BASLAT_KILIDI.locked():
                    KURULUM_KILIDI.release()
                    return self._json(409, {"hata": "Motor çalışırken ya da ajan başlatılırken yeniden kurulamaz. Önce motoru kapatın."})
            try:
                threading.Thread(target=motor_kur_is, args=(tur,), daemon=True).start()
            except BaseException:
                KURULUM_KILIDI.release()
                raise
            return self._json(200, {"ok": True})
        if path == "/api/motor/baslat":
            folder = aktif_klasor()
            if not folder or not folder.exists():
                return self._json(400, {"hata": "Önce bir Heretic klasörü seçin."})
            if atolye_mesgul():
                return self._json(409, {"hata": ATOLYE_CALISIYOR_MESAJI})
            if KURULUM_KILIDI.locked():
                return self._json(409, {"hata": MOTOR_KURULUYOR_MESAJI})
            yol = (body.get("yol") or "").strip().strip('"')
            if not yol or not gguf_mi(Path(yol)):
                return self._json(400, {"hata": "GGUF dosyası bulunamadı."})
            if llama_server_yolu() is None:
                return self._json(400, {"hata": "Motor kurulu değil. Önce motoru kurun."})
            proje = proje_oku(folder)
            ayar = gguf_ayar(proje, yol)
            try:
                baglam = tam_sayi(body, "baglam", 1024, 1048576) or ayar["baglam"]
                cpu_moe = tam_sayi(body, "cpu_moe", 0, 512)
            except ValueError as e:
                return self._json(400, {"hata": str(e)})
            with JOB_LOCK:
                hata = gpu_cakismasi()
                if not hata and KURULUM_KILIDI.locked():
                    hata = MOTOR_KURULUYOR_MESAJI
                if not hata and AJAN_BASLAT_KILIDI.locked():
                    hata = "Ajan başlatılıyor. Bitmesini bekleyin."
                if hata:
                    return self._json(409, {"hata": hata})
                AJAN.kapat()
                MOTOR.baslat(yol, baglam, ayar["cpu_moe"] if cpu_moe is None else cpu_moe)
            proje["son_gguf"] = yol
            proje_yaz(folder, proje)
            return self._json(200, {"ok": True})
        if path == "/api/motor/kapat":
            AJAN.kapat()
            MOTOR.kapat()
            return self._json(200, {"ok": True})
        if path == "/api/motor/ayar":
            folder = aktif_klasor()
            if not folder or not folder.exists():
                return self._json(400, {"hata": "Önce bir Heretic klasörü seçin."})
            yol = (body.get("yol") or "").strip().strip('"')
            if not yol:
                return self._json(400, {"hata": "Model yolu boş."})
            try:
                baglam = tam_sayi(body, "baglam", 1024, 1048576)
                cpu_moe = tam_sayi(body, "cpu_moe", 0, 512)
            except ValueError as e:
                return self._json(400, {"hata": str(e)})
            proje = proje_oku(folder)
            ayar = gguf_ayar(proje, yol)
            if baglam is not None:
                ayar["baglam"] = baglam
            if cpu_moe is not None:
                ayar["cpu_moe"] = cpu_moe
            proje.setdefault("gguf_ayar", {})[yol] = ayar
            proje_yaz(folder, proje)
            return self._json(200, {"ok": True, "ayar": ayar})
        if path == "/api/ajan/baslat":
            folder = aktif_klasor()
            if not folder or not folder.exists():
                return self._json(400, {"hata": "Önce bir Heretic klasörü seçin."})
            if atolye_mesgul():
                return self._json(409, {"hata": ATOLYE_CALISIYOR_MESAJI})
            hata, hazir = ajan_baslat_denetle(folder, body.get("yol"))
            if hata:
                return self._json(*hata)
            yol, sahte = hazir
            try:
                threading.Thread(target=ajan_baslat_is, args=(folder, yol, sahte), daemon=True).start()
            except BaseException:
                AJAN_BASLAT_KILIDI.release()
                raise
            return self._json(200, {"ok": True})
        if path == "/api/ajan/yeni":
            try:
                return self._json(200, {"ok": True, "sohbet": AJAN.yeni()})
            except RuntimeError as e:  # ajan.py Türkçe mesajlar üretir
                return self._json(409, {"hata": str(e) or "Sohbet açılamadı."})
            except Exception:  # noqa: BLE001
                import traceback
                traceback.print_exc()
                return self._json(409, {"hata": "Sohbet açılamadı."})
        if path in ("/api/ajan/ac", "/api/ajan/gonder"):
            if path == "/api/ajan/gonder" and atolye_mesgul():  # Atölye adımları arasında da tur açılmasın
                return self._json(409, {"hata": "Atölye çalışıyor; Ajan sohbeti Atölye bitince kullanılabilir."})
            try:
                no = int(body.get("no"))
            except (TypeError, ValueError):
                return self._json(400, {"hata": "Sohbet numarası geçersiz."})
            try:
                if path == "/api/ajan/ac":
                    return self._json(200, {"ok": True, "sohbet": AJAN.ac(no)})
                metin = (body.get("metin") or "").strip()
                if not metin:
                    return self._json(400, {"hata": "Mesaj boş."})
                AJAN.gonder(no, metin)
                return self._json(200, {"ok": True})
            except KeyError:
                return self._json(404, {"hata": "Sohbet bulunamadı."})
            except RuntimeError as e:
                m = str(e)
                return self._json(409, {"hata": ajan_tur_mesaji("Önceki tur sürüyor, bitmesini bekleyin.")
                                        if m == "tur sürüyor" else m})
        if path == "/api/ajan/adlandir":
            try:
                no = int(body.get("no"))
            except (TypeError, ValueError):
                return self._json(400, {"hata": "Sohbet numarası geçersiz."})
            if not isinstance(body.get("ad"), str):
                return self._json(400, {"hata": "Ad 1-80 karakter olmalı"})
            try:
                return self._json(200, {"ok": True, "sohbet": AJAN.yeniden_adlandir(no, body.get("ad"))})
            except KeyError:
                return self._json(404, {"hata": "Sohbet bulunamadı."})
            except ValueError as e:
                return self._json(400, {"hata": str(e) or "Ad 1-80 karakter olmalı"})
            except RuntimeError as e:
                return self._json(409, {"hata": str(e) or "Ad kaydedilemedi."})
        if path == "/api/ajan/izin":
            karar = body.get("karar")
            if karar not in ("kabul", "hep", "ret"):
                return self._json(400, {"hata": "Karar kabul, hep ya da ret olmalı."})
            no = body.get("no")
            istek_id = str(body.get("istek_id") or "")
            if no != "atolye":   # "atolye": Atölye izin kartı; diğerleri sohbet numarası
                try:
                    no = None if no is None else int(no)
                except (TypeError, ValueError):
                    return self._json(400, {"hata": "Sohbet numarası geçersiz."})
            if no is None:  # numarasız cevap Atölye kartını cevaplamaz (kart no="atolye" taşır)
                kart = next((b for b in (AJAN.bilgi().get("bekleyen") or [])
                             if isinstance(b, dict) and b.get("istek_id") == istek_id), None)
                if kart is not None and kart.get("no") == "atolye":
                    return self._json(409, {"hata": "Bu izin isteği Atölye'ye ait; Atölye sekmesinden cevaplayın."})
            if AJAN.izin_cevapla(istek_id, karar, no):
                return self._json(200, {"ok": True})
            return self._json(409, {"hata": "İzin isteği bulunamadı ya da süresi doldu."})
        if path == "/api/ajan/durdur":
            AJAN.durdur()
            return self._json(200, {"ok": True})
        if path == "/api/ajan/kapat":
            AJAN.kapat()
            return self._json(200, {"ok": True})
        self._json(404, {"hata": "bulunamadı"})

    def _atolye_post(self, path, body):
        if path == "/api/atolye/arac-durumu":
            return self._json(200, atolye_arac_bilgisi())
        if path == "/api/atolye/arac-kur":  # bu sürümde indirme yok: eksikler + yönerge
            d = atolye.android_arac_durumu()
            return self._json(200, {"hazir": bool(d.get("hazir")), "eksikler": d.get("eksikler") or [],
                                    "yonerge": ATOLYE_YONERGE})
        if path == "/api/atolye/durdur":
            ATOLYE_IPTAL.set()
            threading.Thread(target=ATOLYE.durdur, daemon=True).start()  # gradlew --stop ~20 sn sürebilir
            return self._json(200, {"ok": True})
        folder = aktif_klasor()
        if not folder or not folder.exists():
            return self._json(400, {"hata": "Önce bir Heretic klasörü seçin."})
        if path == "/api/atolye/sablon-hazirla":   # tasarım §7.6: Gradle önbelleğini ısıtır (arka planda)
            if atolye_mesgul() or not ATOLYE_BASLAT_KILIDI.acquire(blocking=False):
                return self._json(409, {"hata": ATOLYE_CALISIYOR_MESAJI})
            try:   # başlatma kilidi: Atölye başlatmasıyla aynı anda rezerve edilmesin
                ATOLYE.hazirla(folder)
            except AtolyeAracEksik as e:
                return self._json(409, _atolye_arac_eksik(e))
            except RuntimeError as e:
                m = str(e)
                return self._json(409, {"hata": ATOLYE_CALISIYOR_MESAJI if m == "Atölye çalışıyor"
                                        else (ATOLYE_HAZIRLIK_MESAJI if "hazırlanıyor" in m else m)})
            finally:
                ATOLYE_BASLAT_KILIDI.release()
            return self._json(200, {"ok": True})
        onay = bool(body.get("onay_modu"))
        if path == "/api/atolye/yeni":
            tarif = body.get("tarif")
            if not isinstance(tarif, str) or not tarif.strip():
                return self._json(400, {"hata": "Uygulama tarifi boş."})
            if len(tarif) > ATOLYE_TARIF_SINIRI:
                return self._json(400, {"hata": f"Tarif en çok {ATOLYE_TARIF_SINIRI} karakter olabilir."})
            return self._json(*atolye_calistir(folder, lambda: ATOLYE.yeni(folder, tarif, onay)))
        ad = body.get("proje")
        yol = atolye_proje_yolu(folder, ad)
        if yol is None:
            return self._json(400, {"hata": "Proje adı geçersiz ya da proje bulunamadı."})
        if path == "/api/atolye/istek":
            metin = body.get("metin")
            if not isinstance(metin, str) or not metin.strip():
                return self._json(400, {"hata": "İstek metni boş."})
            if len(metin) > ATOLYE_TARIF_SINIRI:
                return self._json(400, {"hata": f"İstek en çok {ATOLYE_TARIF_SINIRI} karakter olabilir."})
            return self._json(*atolye_calistir(folder, lambda: ATOLYE.istek(folder, ad, metin, onay), proje=ad))
        if path == "/api/atolye/yukle":
            apk = atolye_apk(yol)
            if apk is None:
                return self._json(409, {"hata": "Önce derleyin: bu projede APK yok."})
            arac = atolye.android_arac_durumu()
            if not arac.get("adb"):
                return self._json(409, {"hata": "adb bulunamadı. Android Studio → SDK Manager'dan "
                                                "Android SDK Platform-Tools'u kurun."})
            cihazlar = atolye.adb_cihazlar(arac)
            if not cihazlar:
                return self._json(409, {"hata": TELEFON_YOK_MESAJI})
            if len(cihazlar) > 1:
                return self._json(409, {"hata": "Birden fazla cihaz bağlı. Yalnızca yükleme yapılacak telefonu "
                                                "bağlı bırakın.", "cihazlar": cihazlar})
            r = atolye.adb_yukle(arac, str(apk))  # en çok 120 sn; genel kilit tutulmaz
            if r.get("ok"):
                return self._json(200, {"ok": True, "apk": str(apk), "cihaz": cihazlar[0], "cikti": r.get("cikti", "")})
            return self._json(502, {"ok": False, "hata": "Telefona yüklenemedi.", "cikti": r.get("cikti", "")})
        if path == "/api/atolye/klasorde-goster":
            apk = atolye_apk(yol)
            if apk is not None:
                subprocess.Popen(["explorer", "/select,", str(apk)])
            else:
                subprocess.Popen(["explorer", str(yol)])
            return self._json(200, {"ok": True})
        self._json(404, {"hata": "bulunamadı"})


SERVER = None


def temizle():
    KAPANIYOR.set()
    ATOLYE_IPTAL.set()
    try:
        ATOLYE.durdur()  # derleme sürüyorsa Gradle'ı da durdurur (en çok ~20 sn)
    except Exception:
        pass
    try:
        CHAT.close()
    except Exception:
        pass
    def _kapat_hepsi():
        for k in (AJAN.kapat, MOTOR.kapat):
            try:
                k()
            except Exception:
                pass

    _kapat_hepsi()
    # ajan_baslat_is sürüyorsa KAPANIYOR'u görüp çıkmasını bekle (en çok 5 sn); bu arada
    # bir şey başlatmış olabilir, o yüzden ikinci kez kapat.
    if AJAN_BASLAT_KILIDI.acquire(timeout=5):
        AJAN_BASLAT_KILIDI.release()
    _kapat_hepsi()
    if JOB and JOB.running():
        JOB.kill()


def kapat():
    time.sleep(0.3)
    temizle()
    if SERVER:
        SERVER.shutdown()


def bekci():
    """Pencere kapatıldıysa (bağlı ekran kalmadıysa) ve çalışan Heretic işi
    yoksa uygulamayı kendiliğinden kapatır. Heretic çalışırken pencere
    kapatılsa bile iş devam eder; exe tekrar açılınca kaldığı yerden görünür."""
    time.sleep(90)
    bos = None
    while True:
        time.sleep(5)
        with BUS.lock:
            n = len(BUS.clients)
        if n or (JOB and JOB.running()) or bekci_mesgul():
            bos = None
            continue
        bos = bos or time.time()
        if time.time() - bos > 45:
            print("Pencere kapalı ve çalışan iş yok; uygulama kapanıyor.")
            kapat()
            return


def pencere_ac():
    adaylar = [
        os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe"),
    ]
    for exe in adaylar:
        if os.path.exists(exe):
            try:
                subprocess.Popen([exe, f"--app={URL}", "--window-size=1400,920"])
                return
            except Exception:
                pass
    webbrowser.open(URL)


def port_dolu():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", PORT)) == 0


def main():
    global SERVER
    if port_dolu():
        print("Heretic Studio zaten açık, pencere açılıyor...")
        if "--pencere-yok" not in sys.argv:
            pencere_ac()
        return
    SERVER = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    SERVER.daemon_threads = True
    print(f"Heretic Studio çalışıyor: {URL}")
    print("Bu pencereyi kapatırsanız uygulama da kapanır.")
    if "--pencere-yok" not in sys.argv:
        threading.Timer(0.6, pencere_ac).start()
    if "--kalici" not in sys.argv:
        threading.Thread(target=bekci, daemon=True).start()
    try:
        SERVER.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        temizle()
        print("Heretic Studio kapandı.")


if __name__ == "__main__":
    main()
