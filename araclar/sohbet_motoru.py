# Heretic Studio - sohbet motoru
# Kaydedilmiş bir modeli (tam model ya da LoRA eki) ekran kartına yükler
# ve stdin/stdout üzerinden JSON satırlarıyla sohbet eder.
#
# Kullanım: python sohbet_motoru.py <model klasörü> [--4bit]
# Komutlar uygulamanın açtığı yerel bağlantıdan (HS_KOPRU_PORT) gelir:
#         {"cmd":"chat","messages":[...],"max_new_tokens":1024,"temperature":0.7,"top_p":0.9}
#         {"cmd":"stop"}   -> üretimi durdur
#         {"cmd":"quit"}   -> çık
# stdout: {"type":"ready"|"token"|"done"|"error"|"log", ...}

import json
import os
import sys
import threading
import time
import warnings
from pathlib import Path

_lock = threading.Lock()


def send(obj):
    with _lock:
        sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
        sys.stdout.flush()


def main():
    warnings.filterwarnings("ignore")
    path = Path(sys.argv[1])
    four_bit = "--4bit" in sys.argv

    send({"type": "log", "text": "Kütüphaneler yükleniyor..."})
    import torch
    import transformers
    from transformers import (
        AutoModelForCausalLM,
        AutoTokenizer,
        StoppingCriteria,
        StoppingCriteriaList,
        TextIteratorStreamer,
    )

    transformers.logging.set_verbosity_error()
    torch.set_grad_enabled(False)

    kwargs = {"device_map": "auto"}
    if four_bit:
        from transformers import BitsAndBytesConfig

        kwargs["quantization_config"] = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_compute_dtype=torch.bfloat16,
            bnb_4bit_quant_type="nf4",
        )
    else:
        kwargs["dtype"] = torch.bfloat16 if torch.cuda.is_available() else torch.float32

    adapter_cfg = path / "adapter_config.json"
    if adapter_cfg.exists():
        from peft import PeftModel

        base = json.loads(adapter_cfg.read_text(encoding="utf-8")).get(
            "base_model_name_or_path"
        )
        send({"type": "log", "text": f"LoRA eki bulundu, temel model yükleniyor: {base}"})
        tokenizer = AutoTokenizer.from_pretrained(base)
        model = AutoModelForCausalLM.from_pretrained(base, **kwargs)
        model = PeftModel.from_pretrained(model, str(path))
    else:
        send({"type": "log", "text": f"Model yükleniyor: {path.name}"})
        tokenizer = AutoTokenizer.from_pretrained(str(path))
        model = AutoModelForCausalLM.from_pretrained(str(path), **kwargs)
    model.eval()

    device = next(model.parameters()).device
    vram = None
    if torch.cuda.is_available():
        vram = round(torch.cuda.memory_allocated() / 1024**3, 2)
    send(
        {
            "type": "ready",
            "model": path.name,
            "device": str(device),
            "gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None,
            "vram_gb": vram,
            "four_bit": four_bit,
        }
    )

    stop_event = threading.Event()
    commands = []
    cond = threading.Condition()

    import socket

    port = int(os.environ["HS_KOPRU_PORT"])
    sock = socket.create_connection(("127.0.0.1", port), timeout=10)
    sock.settimeout(None)
    sock.sendall((os.environ.get("HS_KOPRU_ANAHTAR", "") + "\n").encode("utf-8"))

    def reader():
        for line in sock.makefile("r", encoding="utf-8", newline="\n"):
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if msg.get("cmd") == "stop":
                stop_event.set()
                continue
            with cond:
                commands.append(msg)
                cond.notify()
        with cond:
            commands.append({"cmd": "quit"})
            cond.notify()

    threading.Thread(target=reader, daemon=True).start()

    class StopOnEvent(StoppingCriteria):
        def __call__(self, input_ids, scores, **kw):
            return stop_event.is_set()

    while True:
        with cond:
            while not commands:
                cond.wait()
            msg = commands.pop(0)
        if msg.get("cmd") == "quit":
            break
        if msg.get("cmd") != "chat":
            continue
        stop_event.clear()
        try:
            messages = msg.get("messages") or []
            inputs = tokenizer.apply_chat_template(
                messages,
                add_generation_prompt=True,
                return_tensors="pt",
                return_dict=True,
            ).to(device)
            streamer = TextIteratorStreamer(
                tokenizer, skip_prompt=True, skip_special_tokens=True
            )
            temperature = float(msg.get("temperature", 0.7))
            gen = dict(
                **inputs,
                streamer=streamer,
                max_new_tokens=int(msg.get("max_new_tokens", 1024)),
                stopping_criteria=StoppingCriteriaList([StopOnEvent()]),
                pad_token_id=tokenizer.pad_token_id or tokenizer.eos_token_id,
            )
            if temperature > 0:
                gen.update(
                    do_sample=True,
                    temperature=temperature,
                    top_p=float(msg.get("top_p", 0.9)),
                )
            else:
                gen.update(do_sample=False, temperature=None, top_p=None, top_k=None)

            error = {}

            def run():
                try:
                    model.generate(**gen)
                except Exception as e:  # noqa: BLE001
                    error["e"] = e
                    streamer.end()

            t0 = time.perf_counter()
            thread = threading.Thread(target=run, daemon=True)
            thread.start()
            n_chars = 0
            for text in streamer:
                if text:
                    n_chars += len(text)
                    send({"type": "token", "text": text})
            thread.join()
            if "e" in error:
                raise error["e"]
            elapsed = time.perf_counter() - t0
            send(
                {
                    "type": "done",
                    "stopped": stop_event.is_set(),
                    "seconds": round(elapsed, 2),
                }
            )
        except Exception as e:  # noqa: BLE001
            send({"type": "error", "text": f"{type(e).__name__}: {e}"})

    os._exit(0)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        send({"type": "error", "text": f"{type(e).__name__}: {e}", "fatal": True})
        sys.exit(1)
