# Heretic Studio - Heretic köprüsü
#
# Heretic'i normal şekilde çalıştırır, ama klavye menülerini (questionary)
# uygulamaya gönderilen JSON mesajlarıyla değiştirir. Böylece tüm seçimler
# arayüzdeki butonlardan yapılabilir.
#
# Protokol:
#   stdout:  "\n\x1e{json}\n"  -> uygulamaya mesaj (soru, sohbet kelimesi...)
#            diğer her şey    -> normal günlük (log) yazısı
#   cevaplar: uygulamanın açtığı yerel bağlantı (127.0.0.1, HS_KOPRU_PORT) üzerinden
#            her satır bir JSON (Windows'ta stdin okuması kilitlenme yaptığı için):
#            {"id": 3, "index": 1}        -> seçim cevabı
#            {"id": 3, "text": "..."}     -> yazı cevabı
#            {"id": 3, "indices": [0,2]}  -> çoklu seçim cevabı
#            {"id": 3, "cancel": true}    -> vazgeç
#            {"cmd": "interrupt"}         -> Ctrl+C gibi durdur

import _thread
import json
import os
import queue
import re
import sys
import threading
from pathlib import Path

PROTO = "\x1e"
_out = sys.stdout
_out_lock = threading.Lock()
_answers: "queue.Queue[dict]" = queue.Queue()
_counter = 0
_auto_rules = json.loads(os.environ.get("HS_AUTO", "[]") or "[]")
_default_save = os.environ.get("HS_DEFAULT_SAVE", "")
_last_trial = None


def send(obj):
    with _out_lock:
        _out.write("\n" + PROTO + json.dumps(obj, ensure_ascii=False) + "\n")
        _out.flush()


def _connect():
    import socket
    import time

    port = int(os.environ["HS_KOPRU_PORT"])
    for _ in range(50):
        try:
            sock = socket.create_connection(("127.0.0.1", port), timeout=5)
            sock.settimeout(None)
            sock.sendall((os.environ.get("HS_KOPRU_ANAHTAR", "") + "\n").encode("utf-8"))
            return sock
        except OSError:
            time.sleep(0.2)
    raise RuntimeError("Heretic Studio'ya bağlanılamadı.")


def _answer_reader(sock):
    reader = sock.makefile("r", encoding="utf-8", newline="\n")
    for line in reader:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if msg.get("cmd") == "interrupt":
            _thread.interrupt_main()
        else:
            _answers.put(msg)
    # bağlantı kapandı: uygulama gitti, bekleyen soruları iptal et
    _answers.put({"id": -1, "closed": True})


def _wait_answer(pid):
    while True:
        try:
            # Zaman aşımlı bekleme, Ctrl+C (interrupt_main) çalışabilsin diye.
            msg = _answers.get(timeout=0.25)
        except queue.Empty:
            continue
        if msg.get("closed"):
            return {"cancel": True}
        if msg.get("id") == pid:
            return msg


def _title_of(choice):
    from questionary import Choice

    if isinstance(choice, Choice):
        title, value = choice.title, choice.value
    else:
        title, value = choice, choice
    if isinstance(title, list):  # biçimlendirilmiş metin
        title = "".join(part[1] for part in title)
    key = value if isinstance(value, (str, int, float)) or value is None else None
    return str(title), key, value


def _match_auto(kind, message):
    if not _auto_rules:
        return None
    rule = _auto_rules[0]
    if rule.get("match", "") in message:
        _auto_rules.pop(0)
        return rule
    return None


def _ask(kind, message, **extra):
    global _counter
    _counter += 1
    pid = _counter
    send({"type": "prompt", "id": pid, "kind": kind, "message": message, **extra})
    answer = _wait_answer(pid)
    send({"type": "prompt_done", "id": pid})
    return answer


def prompt_select(message, choices):
    global _last_trial
    infos = [_title_of(c) for c in choices]

    rule = _match_auto("select", message)
    if rule is not None:
        for title, key, value in infos:
            if key == rule.get("value") or (
                rule.get("title") and rule["title"] in title
            ):
                send({"type": "auto", "message": message, "answer": title})
                return value

    answer = _ask(
        "select",
        message,
        choices=[
            {"i": i, "title": title, "value": key if isinstance(key, str) else None}
            for i, (title, key, _) in enumerate(infos)
        ],
    )
    if answer.get("cancel"):
        return None
    index = answer.get("index")
    if not isinstance(index, int) or not (0 <= index < len(infos)):
        return None
    title, _, value = infos[index]
    m = re.match(r"\[Trial\s+(\d+)\]", title)
    if m:
        _last_trial = m.group(1)
    return value


def prompt_text(message, default="", qmark="?", unsafe=False):
    kind = "chat" if message.strip() == "User:" else "text"
    rule = _match_auto(kind, message)
    if rule is not None and "text" in rule:
        send({"type": "auto", "message": message, "answer": rule["text"]})
        return rule["text"]
    answer = _ask(kind, message, default=default or "")
    if answer.get("cancel"):
        return None
    return answer.get("text", "")


def prompt_path(message):
    default = _default_save
    if default and _last_trial:
        default = f"{default}-trial{_last_trial}"
    answer = _ask("path", message, default=default)
    if answer.get("cancel"):
        return None
    return answer.get("text", "")


def prompt_password(message):
    answer = _ask("password", message)
    if answer.get("cancel"):
        return None
    return answer.get("text", "")


class _Checkbox:
    def __init__(self, message, choices, **kwargs):
        self.message = message
        self.choices = choices

    def ask(self):
        infos = [_title_of(c) for c in self.choices]
        answer = _ask(
            "multi",
            self.message,
            choices=[{"i": i, "title": t} for i, (t, _, _) in enumerate(infos)],
        )
        if answer.get("cancel"):
            return None
        return [
            infos[i][2]
            for i in answer.get("indices", [])
            if isinstance(i, int) and 0 <= i < len(infos)
        ]


def _patch():
    import questionary
    import heretic.main as hmain
    import heretic.model as hmodel
    import heretic.utils as hutils
    from transformers import TextStreamer

    for module in (hmain, hutils):
        module.prompt_select = prompt_select
        module.prompt_text = prompt_text
        module.prompt_path = prompt_path
        module.prompt_password = prompt_password
    for name in ("reproduce",):
        try:
            mod = __import__(f"heretic.{name}", fromlist=["x"])
            for fn in ("prompt_select", "prompt_text", "prompt_path", "prompt_password"):
                if hasattr(mod, fn):
                    setattr(mod, fn, globals()[fn])
        except Exception:
            pass

    questionary.checkbox = _Checkbox

    class UIStreamer(TextStreamer):
        def on_finalized_text(self, text, stream_end=False):
            send({"type": "token", "text": text, "end": stream_end})

    hmodel.TextStreamer = UIStreamer
    return hmain


def main():
    sock = _connect()
    threading.Thread(target=_answer_reader, args=(sock,), daemon=True).start()
    sys.argv = ["heretic"] + sys.argv[1:]
    send({"type": "started", "cwd": str(Path.cwd()), "args": sys.argv[1:]})
    hmain = _patch()
    code = 0
    try:
        hmain.main()
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else 0
    except BaseException as e:  # noqa: BLE001
        import traceback

        traceback.print_exc()
        send({"type": "error", "text": f"{type(e).__name__}: {e}"})
        code = 1
    send({"type": "finished", "code": code})
    sys.stdout.flush()
    os._exit(code)


if __name__ == "__main__":
    main()
