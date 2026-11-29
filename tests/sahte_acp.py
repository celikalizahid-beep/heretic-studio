"""Sahte ACP ajanı (test amaçlı). stdin/stdout'ta satır satır JSON-RPC 2.0.

SAHTE_SENARYO (JSON, isteğe bağlı) ile davranış eklenebilir:
  {"prompt": [adım, ...]}  adım: {"bildirim": {...params}} | {"izin": {...params}}
                           | {"bekle": saniye} | {"cik": kod}
                           | {"iptal_bekle": true}  (session/cancel gelene dek bekler, sonra
                             stopReason "cancelled" ile turu bitirir; "gecikme": sn ile
                             iptalden sonra bir süre yanıt vermez)
"promptlar": [[adım, ...], ...]  n. session/prompt n. listeyi çalıştırır (sonuncusu tekrar
                           eder); verilirse "prompt"un yerine geçer. "bildirim"/"izin" params'ında
                           sessionId yoksa o anki prompt'un sessionId'si kullanılır.
Varsayılan prompt senaryosu: bir session/update + bir session/request_permission.
"yukle": session/load sırasında yanıttan önce gönderilen session/update params listesi.
Prompt yanıtında "secilen" = seçilen optionId (iptalde "cancelled"); sonuncu izin cevabı.
Özel yöntemler: "exit" (süreci hemen sonlandırır), "bekle" (yanıt vermez).
"""
import json
import os
import sys
import time

VARSAYILAN = {"prompt": [
    {"bildirim": {"sessionId": "s1", "update": {"sessionUpdate": "agent_message_chunk",
                                                 "content": {"type": "text", "text": "merhaba"}}}},
    {"izin": {"sessionId": "s1", "toolCall": {"toolCallId": "t1", "title": "write",
                                              "rawInput": {"path": "a.txt", "content": "x"}},
              "options": [{"optionId": "allow_once", "kind": "allow_once", "name": "Allow"},
                          {"optionId": "reject_once", "kind": "reject_once", "name": "Reject"}]}},
]}
SENARYO = json.loads(os.environ.get("SAHTE_SENARYO") or "null") or VARSAYILAN


OTURUM = [0]
PROMPT_NO = [0]


def yaz(o):
    sys.stdout.write(json.dumps(o) + "\n")
    sys.stdout.flush()


def oku():
    satir = sys.stdin.readline()
    return json.loads(satir) if satir else None


def _adimlar():
    liste = SENARYO.get("promptlar")
    if not liste:
        return SENARYO.get("prompt", [])
    n = PROMPT_NO[0]
    PROMPT_NO[0] += 1
    return liste[min(n, len(liste) - 1)]


def _sid_doldur(params, sid):
    if "sessionId" not in params:
        params = dict(params, sessionId=sid)
    return params


def prompt_calistir(istek_id, sid=None):
    secilen = None
    for adim in _adimlar():
        if "bildirim" in adim:
            yaz({"jsonrpc": "2.0", "method": "session/update", "params": _sid_doldur(adim["bildirim"], sid)})
        elif "izin" in adim:
            yaz({"jsonrpc": "2.0", "id": "izin-uuid-1", "method": "session/request_permission",
                 "params": _sid_doldur(adim["izin"], sid)})
            if adim.get("bekleme") is False:
                continue
            while True:
                m = oku()
                if m is None:
                    return
                if m.get("id") == "izin-uuid-1" and "method" not in m:
                    sonuc = (m.get("result") or {}).get("outcome") or {}
                    secilen = sonuc.get("optionId") or (
                        "cancelled" if sonuc.get("outcome") == "cancelled" else None)
                    break
        elif "iptal_bekle" in adim:
            while True:
                m = oku()
                if m is None:
                    return
                if m.get("method") == "session/cancel":
                    time.sleep(adim.get("gecikme", 0))
                    yaz({"jsonrpc": "2.0", "id": istek_id,
                         "result": {"stopReason": "cancelled", "secilen": secilen}})
                    return
        elif "bekle" in adim:
            time.sleep(adim["bekle"])
        elif "cik" in adim:
            sys.exit(adim["cik"])
    yaz({"jsonrpc": "2.0", "id": istek_id, "result": {"stopReason": "end_turn", "secilen": secilen}})


def main():
    while True:
        m = oku()
        if m is None:
            return
        yontem, i = m.get("method"), m.get("id")
        if yontem == "initialize":
            yaz({"jsonrpc": "2.0", "id": i, "result": {"protocolVersion": 1,
                 "agentCapabilities": {"loadSession": True}}})
        elif yontem == "session/new":
            OTURUM[0] += 1
            yaz({"jsonrpc": "2.0", "id": i, "result": {"sessionId": "s%d" % OTURUM[0]}})
        elif yontem == "session/load" and SENARYO.get("yukle_hata"):
            yaz({"jsonrpc": "2.0", "id": i, "error": {"code": -32000, "message": "oturum yok"}})
        elif yontem == "session/load":
            for p in SENARYO.get("yukle", []):
                yaz({"jsonrpc": "2.0", "method": "session/update", "params": p})
            yaz({"jsonrpc": "2.0", "id": i, "result": {}})
        elif yontem == "session/prompt":
            prompt_calistir(i, (m.get("params") or {}).get("sessionId"))
        elif yontem == "exit":
            sys.stderr.write("sahte ajan cikiyor\n")
            sys.stderr.flush()
            sys.exit(3)
        elif yontem == "bekle":
            pass
        elif yontem == "torunlu_cik":
            # stdout'u miras alan bir torun bırakıp çıkar (boru açık kalır)
            import subprocess
            c = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], stdout=sys.stdout)
            sys.stderr.write("TORUN %d\n" % c.pid)
            sys.stderr.flush()
            sys.exit(4)
        elif yontem == "izin_iste":
            yaz({"jsonrpc": "2.0", "id": "izin-uuid-2", "method": "session/request_permission",
                 "params": {"sessionId": "s1", "toolCall": {}, "options": []}})
            m2 = oku()
            yaz({"jsonrpc": "2.0", "id": i, "result": {"cevap": m2}})
        elif i is not None:
            yaz({"jsonrpc": "2.0", "id": i, "error": {"code": -32601, "message": "yok: " + str(yontem)}})


main()
