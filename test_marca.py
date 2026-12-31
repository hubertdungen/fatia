"""Regressão: o dono com sessão vai buscar o logótipo mesmo fora de casa. python3 test_marca.py"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    PORTA = s.getsockname()[1]
FORA = {"X-Fatia-Public": "1"}   # o que o Caddy junta aos pedidos do domínio público


def pede(path, data=None, headers=None):
    req = urllib.request.Request(f"http://127.0.0.1:{PORTA}/api/{path}",
                                 data=None if data is None else json.dumps(data).encode(),
                                 headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.load(r), r.headers.get("Set-Cookie", "")
    except urllib.error.HTTPError as e:
        return e.code, {}, ""


with tempfile.TemporaryDirectory() as d:
    nada = "http://127.0.0.1:1"   # sem Authelia, Bobina nem Giro verdadeiros
    env = {**os.environ, "PAVILION_AUTHELIA_URL": nada, "FATIA_BOBINA_URL": nada, "FATIA_GIRO_URL": nada,
           "PAVILION_SSO_TOKEN_FILE": d + "/sem", "FATIA_PLATAFORMA_TOKEN": d + "/plat", "FATIA_ALLOW_SIGNUP": "1"}
    srv = subprocess.Popen([sys.executable, "server.py", "--host", "127.0.0.1", "--port", str(PORTA), "--data-dir", d],
                           env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           cwd=os.path.dirname(os.path.abspath(__file__)))
    try:
        for _ in range(100):
            try:
                pede("health")
                break
            except OSError:
                time.sleep(0.1)
        cookie = {}
        for nome in ("hubert", "outro"):
            st, _, c = pede("auth/register", {"username": nome, "password": "segredo-de-teste-123"})
            assert st == 201, (nome, st)
            cookie[nome] = {"Cookie": c.split(";")[0]}
        marca = {"logo": "data:image/png;base64,AAAA"}
        assert pede("marca", {"marca": marca})[0] == 200                              # em casa, sem conta
        assert pede("marca", headers=FORA)[0] == 403                                  # fora, anónimo
        assert pede("marca", {"marca": {}}, FORA)[0] == 403
        assert pede("marca", headers={**FORA, **cookie["outro"]})[0] == 403           # fora, outra conta
        assert pede("marca", {"marca": {}}, {**FORA, **cookie["outro"]})[0] == 403
        st, r, _ = pede("marca", headers={**FORA, **cookie["hubert"]})                # fora, o dono
        assert st == 200 and r["marca"] == marca, (st, r)
        assert pede("marca", {"marca": {}}, {**FORA, **cookie["hubert"]})[0] == 403    # fora, nem o dono escreve
        assert pede("marca")[1]["marca"] == marca
    finally:
        srv.terminate()
        srv.wait()
print("ok")
