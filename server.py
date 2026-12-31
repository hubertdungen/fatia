#!/usr/bin/env python3
"""Small Fatia server: static PWA + per-user SQLite memory."""
from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import ipaddress
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from http import cookies
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import sso  # login único: o dono entra com a password do Authelia (ver ~/scripts/pavilion-sso)


ROOT = Path(__file__).resolve().parent
SESSION_COOKIE = "fatia_session"
SESSION_DAYS = int(os.environ.get("FATIA_SESSION_DAYS", "30"))
MAX_BODY = int(os.environ.get("FATIA_MAX_BODY", str(8 * 1024 * 1024)))
PBKDF2_ROUNDS = int(os.environ.get("FATIA_PBKDF2_ROUNDS", "260000"))
ALLOW_SIGNUP = os.environ.get("FATIA_ALLOW_SIGNUP", "").lower() in {"1", "true", "yes", "on"}
ALLOW_PUBLIC_BOOTSTRAP = os.environ.get("FATIA_ALLOW_PUBLIC_BOOTSTRAP", "").lower() in {
    "1",
    "true",
    "yes",
    "on",
}
COOKIE_SECURE = os.environ.get("FATIA_COOKIE_SECURE", "").lower() in {"1", "true", "yes", "on"}

SPOT_URL = "https://api.energy-charts.info/price?bzn={zone}"
SPOT_TTL = int(os.environ.get("FATIA_SPOT_TTL", "900"))
_spot_cache: dict[str, tuple[float, dict[str, Any]]] = {}


def now() -> int:
    return int(time.time())


PLATAFORMA_TOKEN_FILE = Path(os.environ.get("FATIA_PLATAFORMA_TOKEN", str(Path.home() / ".local/share/fatia/platform.token")))


def plataforma_token() -> str:
    """Segredo da ponte com a DungenLabs Plataforma; criado à primeira vez, só legível pelo dono."""
    if not PLATAFORMA_TOKEN_FILE.exists():
        PLATAFORMA_TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
        PLATAFORMA_TOKEN_FILE.write_text(secrets.token_urlsafe(24))
        PLATAFORMA_TOKEN_FILE.chmod(0o600)
    return PLATAFORMA_TOKEN_FILE.read_text().strip()


# ------------------------------------------------------------------ Bobina --
# O inventário de filamento vive no Bobina (porta 8100). O pedido é feito daqui,
# do lado do servidor, e não pelo browser: entre portas diferentes o browser
# batia em CORS e o cookie de sessão não passava. As duas apps correm na mesma
# máquina e com o mesmo utilizador, por isso o segredo é lido do ficheiro que o
# Bobina escreve -- não há nada para o Hubert configurar.
BOBINA_URL = os.environ.get("FATIA_BOBINA_URL", "http://127.0.0.1:8100")
BOBINA_TOKEN_FILE = Path(
    os.environ.get("FATIA_BOBINA_TOKEN",
                   str(Path.home() / ".local/share/bobina/bridge.token")))


# A app pergunta de 45 em 45 segundos, e há mais do que um separador aberto e
# mais do que um aparelho em casa: uma cache curta chega para isso não passar de
# uma leitura por vez. Curta de propósito -- mexer no Bobina e saltar para o
# Fatia tem de mostrar o número novo.
BOBINA_TTL = int(os.environ.get("FATIA_BOBINA_TTL", "10"))
_bobina_cache: tuple[float, dict[str, Any]] | None = None


def bobina_filaments() -> tuple[int, dict[str, Any]]:
    """O inventário do Bobina, tal como ele o dá.

    Vai tudo para o browser -- preço, stock, locais, cor já em hex -- porque é
    o Fatia que escolhe o que mostrar, e a ponte não deve ter de mudar de cada
    vez que o seletor de lá passa a dizer mais uma coisa.
    """
    global _bobina_cache
    if _bobina_cache and time.time() - _bobina_cache[0] < BOBINA_TTL:
        return 200, _bobina_cache[1]
    if not BOBINA_TOKEN_FILE.exists():
        return 503, {"ok": False, "error": "O Bobina ainda não arrancou nesta máquina."}
    token = BOBINA_TOKEN_FILE.read_text().strip()
    if not token:
        return 503, {"ok": False, "error": "O Bobina ainda não gerou o segredo da ligação."}
    url = f"{BOBINA_URL}/api/fatia/filamentos?token={urllib.parse.quote(token)}"
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            data = json.loads(r.read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        return 502, {"ok": False, "error": f"Sem resposta do Bobina: {exc}"}
    fils = data.get("filamentos", [])
    payload = {
        "ok": True,
        "filamentos": fils,
        "resumo": data.get("resumo") or {
            "filamentos": len(fils),
            "com_stock": len([f for f in fils if f.get("bobines")]),
            "bobines": sum(int(f.get("bobines") or 0) for f in fils),
            "total_g": round(sum(float(f.get("restante_g") or 0) for f in fils), 1),
        },
        # a data em que o Bobina viu os preços pela última vez: é ela que
        # preenche o "Preços revistos em", que ninguém se lembrava de mexer
        "precos_em": data.get("precos_em", ""),
        "em": data.get("em") or now(),
        "bobina": data.get("versao", ""),
    }
    _bobina_cache = (time.time(), payload)
    return 200, payload


_lexico_cache: tuple[float, dict[str, Any]] | None = None


def bobina_lexico() -> tuple[int, dict[str, Any]]:
    """O léxico do Bobina (sinónimos de cor, marca, material em várias línguas).

    É o que faz "amarelo" encontrar "Rapid Yellow": a pesquisa do seletor usa a
    mesma tabela que a do Bobina, em vez de uma cópia que ia ficar para trás.
    """
    global _lexico_cache
    if _lexico_cache and time.time() - _lexico_cache[0] < 3600:
        return 200, _lexico_cache[1]
    try:
        with urllib.request.urlopen(f"{BOBINA_URL}/api/lexicon", timeout=10) as r:
            data = json.loads(r.read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        return 502, {"ok": False, "error": f"Sem resposta do Bobina: {exc}"}
    payload = {"ok": True, "grupos": data.get("grupos", {}), "index": data.get("index", {})}
    _lexico_cache = (time.time(), payload)
    return 200, payload


def bobina_escreve(caminho: str, corpo: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Um pedido de escrita ao Bobina, com o segredo da ponte metido aqui.

    O token nunca chega ao browser: a página pede ao Fatia, o Fatia é que fala
    com o Bobina -- o mesmo caminho da leitura, pelas mesmas razões (CORS e
    cookies não passam entre as duas portas).

    A cache da leitura é deitada fora a seguir a uma escrita. Sem isso, dar
    baixa e ver o stock logo a seguir mostrava o número de antes durante 10
    segundos, e parecia que a baixa não tinha entrado."""
    global _bobina_cache
    if not BOBINA_TOKEN_FILE.exists():
        return 503, {"ok": False, "error": "O Bobina ainda não arrancou nesta máquina."}
    token = BOBINA_TOKEN_FILE.read_text().strip()
    if not token:
        return 503, {"ok": False, "error": "O Bobina ainda não gerou o segredo da ligação."}
    dados = json.dumps({**corpo, "token": token}).encode("utf-8")
    pedido = urllib.request.Request(
        f"{BOBINA_URL}{caminho}", data=dados, method="POST",
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(pedido, timeout=15) as r:
            resposta = json.loads(r.read().decode("utf-8") or "{}")
            codigo = r.status
    except urllib.error.HTTPError as exc:
        try:
            resposta = json.loads(exc.read().decode("utf-8") or "{}")
        except Exception:  # noqa: BLE001
            resposta = {"error": f"O Bobina recusou: {exc}"}
        codigo = exc.code
    except Exception as exc:  # noqa: BLE001
        return 502, {"ok": False, "error": f"Sem resposta do Bobina: {exc}"}
    _bobina_cache = None
    return codigo, resposta


# -------------------------------------------------------------------- Giro --
# As dívidas vivem no Giro (porta 8101). Mesma ponte do Bobina, pelas mesmas
# razões: o pedido é feito daqui, do lado do servidor, com o segredo que o Giro
# escreve no ficheiro dele. O Fatia mostra-as para se poder orientar uma fatia
# do lucro de um trabalho aos credores -- nunca no orçamento do cliente.
GIRO_URL = os.environ.get("FATIA_GIRO_URL", "http://127.0.0.1:8101")
GIRO_TOKEN_FILE = Path(
    os.environ.get("FATIA_GIRO_TOKEN",
                   str(Path.home() / ".local/share/giro/bridge.token")))
GIRO_TTL = int(os.environ.get("FATIA_GIRO_TTL", "10"))
_giro_cache: tuple[float, dict[str, Any]] | None = None


def _giro_token() -> tuple[str, dict[str, Any] | None]:
    if not GIRO_TOKEN_FILE.exists():
        return "", {"ok": False, "error": "O Giro ainda não arrancou nesta máquina."}
    token = GIRO_TOKEN_FILE.read_text().strip()
    if not token:
        return "", {"ok": False, "error": "O Giro ainda não gerou o segredo da ligação."}
    return token, None


def giro_dividas() -> tuple[int, dict[str, Any]]:
    """As dívidas abertas do Giro, tal como ele as dá."""
    global _giro_cache
    if _giro_cache and time.time() - _giro_cache[0] < GIRO_TTL:
        return 200, _giro_cache[1]
    token, erro = _giro_token()
    if erro:
        return 503, erro
    url = f"{GIRO_URL}/api/fatia/dividas?token={urllib.parse.quote(token)}"
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            data = json.loads(r.read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        return 502, {"ok": False, "error": f"Sem resposta do Giro: {exc}"}
    _giro_cache = (time.time(), data)
    return 200, data


def giro_pagamento(corpo: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Lançar um pagamento no Giro. A cache é deitada fora a seguir, senão
    abater dívida e ver o saldo logo a seguir mostrava o número de antes."""
    global _giro_cache
    token, erro = _giro_token()
    if erro:
        return 503, erro
    dados = json.dumps({**corpo, "token": token}).encode("utf-8")
    pedido = urllib.request.Request(
        f"{GIRO_URL}/api/fatia/pagamento", data=dados, method="POST",
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(pedido, timeout=15) as r:
            resposta = json.loads(r.read().decode("utf-8") or "{}")
            codigo = r.status
    except urllib.error.HTTPError as exc:
        try:
            resposta = json.loads(exc.read().decode("utf-8") or "{}")
        except Exception:  # noqa: BLE001
            resposta = {"ok": False, "error": f"O Giro recusou: {exc}"}
        codigo = exc.code
    except Exception as exc:  # noqa: BLE001
        return 502, {"ok": False, "error": f"Sem resposta do Giro: {exc}"}
    _giro_cache = None
    return codigo, resposta


def spot_price(zone: str = "PT") -> tuple[int, dict[str, Any]]:
    """Preço de mercado da eletricidade, pedido daqui em vez do browser.

    A energy-charts responde com Access-Control-Allow-Origin fixo no domínio dela,
    por isso um fetch feito pela página leva sempre com CORS, esteja a ligação boa
    ou não. Do lado do servidor não há CORS. A resposta fica em cache uns minutos
    para não bater na API a cada arranque da app.
    """
    zone = re.sub(r"[^A-Za-z0-9-]", "", zone)[:8].upper() or "PT"
    cached = _spot_cache.get(zone)
    if cached and time.time() - cached[0] < SPOT_TTL:
        return 200, cached[1]
    try:
        req = urllib.request.Request(
            SPOT_URL.format(zone=zone), headers={"User-Agent": "Fatia/1.x (+servidor local)"}
        )
        with urllib.request.urlopen(req, timeout=12) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:  # rede, timeout, JSON partido — o cliente só precisa de saber que falhou
        return 502, {"ok": False, "error": f"sem resposta do mercado ({exc.__class__.__name__})"}
    precos = [p for p in (data.get("price") or []) if isinstance(p, (int, float))]
    if not precos:
        return 502, {"ok": False, "error": "o mercado não devolveu preços"}
    payload = {
        "ok": True,
        "zone": zone,
        "unit": data.get("unit", "EUR/MWh"),
        "media_mwh": sum(precos) / len(precos),
        "n": len(precos),
        "obtido_em": now(),
    }
    _spot_cache[zone] = (time.time(), payload)
    return 200, payload


# ---- custo das sessões do Claude Code (custo de ferramentas da modelação) ----
CLAUDE_PROJECTS = Path(os.environ.get("FATIA_CLAUDE_PROJECTS", str(Path.home() / ".claude" / "projects")))
SESSAO_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
# $ por milhão de tokens: input, output, leitura de cache. A escrita de cache é
# 1,25× o input (5 min) ou 2× (1 h, a que o Claude Code usa). Ganha o prefixo
# mais comprido: claude-opus-5-5 antes de claude-opus-5.
CLAUDE_PRECOS: dict[str, tuple[float, float, float]] = {
    "claude-fable-5-1": (10, 50, 0.25), "claude-mythos-5-1": (10, 50, 0.25),
    "claude-fable-5": (10, 50, 1.0), "claude-mythos-5": (10, 50, 1.0),
    "claude-opus-5-5": (4, 20, 0.20), "claude-opus-5": (5, 25, 0.50),
    "claude-opus-4": (5, 25, 0.50), "claude-opus-4-1": (15, 75, 1.50), "claude-opus-4-2025": (15, 75, 1.50),
    "claude-sonnet-5-5": (2, 10, 0.20), "claude-sonnet-5": (2, 10, 0.20), "claude-sonnet-4": (3, 15, 0.30),
    "claude-haiku-5-5": (0.10, 0.50, 0.01), "claude-haiku-4-5": (1, 5, 0.10),
}


def preco_modelo(modelo: str) -> tuple[float, float, float] | None:
    chaves = [k for k in CLAUDE_PRECOS if modelo.startswith(k)]
    return CLAUDE_PRECOS[max(chaves, key=len)] if chaves else None


def custo_usage(modelo: str, u: dict[str, Any]) -> float | None:
    """Dólares de uma mensagem do assistente; None se o modelo não tem preço."""
    pr = preco_modelo(modelo)
    if not pr:
        return None
    pin, pout, pread = pr
    cc = u.get("cache_creation") or {}
    w5 = int(cc.get("ephemeral_5m_input_tokens") or 0)
    w1 = int(cc.get("ephemeral_1h_input_tokens") or 0)
    wtot = int(u.get("cache_creation_input_tokens") or 0)
    w1 += max(0, wtot - w5 - w1)          # sem o detalhe, conta como 1 h (o caso do Claude Code)
    tin, tread = int(u.get("input_tokens") or 0), int(u.get("cache_read_input_tokens") or 0)
    f = 1.0
    if modelo.startswith("claude-haiku-5-5") and tin + tread + w5 + w1 > 100_000:
        f = 5.0                            # o Haiku 5.5 cobra 5× acima de 100K de prompt
    if u.get("speed") == "fast":
        f *= 2.0                           # ponytail: modo rápido = 2× (Opus 5/5.5); outros modelos podem diferir
    usd = (tin * pin + int(u.get("output_tokens") or 0) * pout + tread * pread
           + w5 * pin * 1.25 + w1 * pin * 2.0) / 1e6
    return usd * f


def ficheiros_sessao(sessao: str) -> list[Path]:
    """O .jsonl da sessão e os dos sub-agentes dela, em qualquer projeto."""
    fs: list[Path] = []
    for principal in CLAUDE_PROJECTS.glob(f"*/{sessao}.jsonl"):
        fs.append(principal)
        fs.extend(sorted((principal.parent / sessao / "subagents").glob("*.jsonl")))
    return fs


def custo_claude(sessao: str) -> tuple[int, dict[str, Any]]:
    if not SESSAO_RE.match(sessao):
        return 400, {"ok": False, "error": "Id de sessão inválido"}
    fs = ficheiros_sessao(sessao)
    if not fs:
        return 404, {"ok": False, "error": "Sessão não encontrada"}
    vistos: set[str] = set()
    usd, tokens, sem_preco = 0.0, 0, set()
    por_modelo: dict[str, float] = {}
    for f in fs:
        with f.open(encoding="utf-8", errors="replace") as fh:
            for linha in fh:
                if '"assistant"' not in linha:
                    continue
                try:
                    d = json.loads(linha)
                except ValueError:
                    continue
                m = d.get("message") if d.get("type") == "assistant" else None
                if not isinstance(m, dict) or not isinstance(m.get("usage"), dict):
                    continue
                mid = m.get("id") or ""
                if mid in vistos:
                    continue
                vistos.add(mid)
                modelo, u = str(m.get("model") or ""), m["usage"]
                if modelo == "<synthetic>":
                    continue
                n = sum(int(u.get(k) or 0) for k in ("input_tokens", "output_tokens",
                        "cache_read_input_tokens", "cache_creation_input_tokens"))
                c = custo_usage(modelo, u)
                if c is None:
                    if n:
                        sem_preco.add(modelo or "?")
                    continue
                usd += c
                tokens += n
                por_modelo[modelo] = por_modelo.get(modelo, 0.0) + c
    return 200, {"ok": True, "sessao": sessao, "usd": round(usd, 4), "tokens": tokens,
                 "mensagens": len(vistos), "por_modelo": por_modelo, "sem_preco": sorted(sem_preco)}


def titulo_sessao(f: Path) -> str:
    """O título que o Claude Code mostra: o dado à mão ganha ao gerado."""
    custom = ai = primeiro = ""
    with f.open(encoding="utf-8", errors="replace") as fh:
        for linha in fh:
            if '"custom-title"' in linha or '"ai-title"' in linha:
                try:
                    d = json.loads(linha)
                except ValueError:
                    continue
                custom = d.get("customTitle") or custom
                ai = d.get("aiTitle") or ai
            elif not primeiro and '"type":"user"' in linha:
                try:
                    c = json.loads(linha).get("message", {}).get("content")
                except ValueError:
                    continue
                if isinstance(c, list):
                    c = next((b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text"), "")
                if isinstance(c, str) and not c.startswith("<"):
                    primeiro = " ".join(c.split())[:80]
    return custom or ai or primeiro


def projeto_legivel(nome: str) -> str:
    """-home-x-Fatia--claude-worktrees-y → ~/Fatia/.claude/worktrees/y (os - dos nomes viram / também)."""
    casa = str(Path.home()).replace("/", "-")
    if nome.startswith(casa):
        nome = "~" + nome[len(casa):]
    return nome.replace("--", "/.").replace("-", "/")


def sessoes_recentes(n: int = 10) -> list[dict[str, Any]]:
    fs = [f for f in CLAUDE_PROJECTS.glob("*/*.jsonl") if SESSAO_RE.match(f.stem)]
    fs.sort(key=lambda f: f.stat().st_mtime, reverse=True)
    return [{"id": f.stem, "titulo": titulo_sessao(f), "mtime": int(f.stat().st_mtime),
             "projeto": projeto_legivel(f.parent.name)}
            for f in fs[:n]]


def init_db(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              username TEXT NOT NULL UNIQUE,
              password_hash TEXT NOT NULL,
              created_at INTEGER NOT NULL
            )
            """
        )
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS sessions (
              token_hash TEXT PRIMARY KEY,
              user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
              created_at INTEGER NOT NULL,
              expires_at INTEGER NOT NULL
            )
            """
        )
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS marca (id INTEGER PRIMARY KEY CHECK (id = 1), json TEXT NOT NULL)
            """
        )
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS user_state (
              user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
              state_json TEXT NOT NULL,
              updated_at INTEGER NOT NULL
            )
            """
        )
        # ---- registo de trabalhos impressos e os clientes ----
        # Um registo guarda o trabalho e as Definições tal como estavam quando se
        # marcou como impresso: reabrir daqui a um ano dá o mesmo orçamento, e
        # não o que os preços de hoje dariam. O nome do cliente vai copiado para
        # o registo -- apagar o cliente não apaga o histórico.
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS clientes (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              nome TEXT NOT NULL UNIQUE COLLATE NOCASE,
              contacto TEXT NOT NULL DEFAULT '',
              nif TEXT NOT NULL DEFAULT '',
              notas TEXT NOT NULL DEFAULT '',
              criado INTEGER NOT NULL
            )
            """
        )
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS registos (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              cliente_id INTEGER REFERENCES clientes(id) ON DELETE SET NULL,
              cliente_nome TEXT NOT NULL DEFAULT '',
              projeto TEXT NOT NULL DEFAULT '',
              estado TEXT NOT NULL DEFAULT 'impresso',
              total REAL NOT NULL DEFAULT 0,
              custo REAL NOT NULL DEFAULT 0,
              lucro REAL NOT NULL DEFAULT 0,
              pecas INTEGER NOT NULL DEFAULT 0,
              resumo TEXT NOT NULL DEFAULT '',
              snapshot_json TEXT NOT NULL,
              orcamento_html TEXT NOT NULL DEFAULT '',
              criado INTEGER NOT NULL
            )
            """
        )
        db.execute("CREATE INDEX IF NOT EXISTS registos_cliente ON registos(cliente_id, criado)")
        if "folha" not in {r[1] for r in db.execute("PRAGMA table_info(registos)")}:
            db.execute("ALTER TABLE registos ADD COLUMN folha TEXT NOT NULL DEFAULT ''")
        # as folhas de obra contam-se por dia; o UNIQUE é o que impede dois
        # aparelhos a imprimir ao mesmo tempo de levarem o mesmo número
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS folhas (
              dia TEXT NOT NULL,
              seq INTEGER NOT NULL,
              cliente TEXT NOT NULL DEFAULT '',
              criado INTEGER NOT NULL,
              PRIMARY KEY (dia, seq)
            )
            """
        )


REG_COLS = "id, cliente_id, cliente_nome, projeto, estado, total, custo, lucro, pecas, resumo, folha, criado"


def cliente_id_por_nome(db: sqlite3.Connection, nome: str) -> int | None:
    """O cliente com este nome, criado na hora se ainda não existir."""
    nome = nome.strip()[:120]
    if not nome:
        return None
    row = db.execute("SELECT id FROM clientes WHERE nome = ?", (nome,)).fetchone()
    if row:
        return row[0]
    return db.execute("INSERT INTO clientes(nome, criado) VALUES (?, ?)", (nome, now())).lastrowid


def texto(d: dict[str, Any], k: str, n: int = 500) -> str:
    return str(d.get(k) or "").strip()[:n]


def numero(d: dict[str, Any], k: str) -> float:
    try:
        v = float(d.get(k) or 0)
    except (TypeError, ValueError):
        return 0.0
    return v if v == v and abs(v) < 1e9 else 0.0


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ROUNDS)
    return "pbkdf2_sha256${}${}${}".format(
        PBKDF2_ROUNDS,
        base64.b64encode(salt).decode("ascii"),
        base64.b64encode(digest).decode("ascii"),
    )


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, rounds, salt_b64, digest_b64 = stored.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        salt = base64.b64decode(salt_b64.encode("ascii"))
        expected = base64.b64decode(digest_b64.encode("ascii"))
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, int(rounds))
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def valid_username(username: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9_.@-]{2,40}", username))


def is_lan_or_mesh(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    mesh = ipaddress.ip_network("100.64.0.0/10")
    return ip.is_loopback or ip.is_private or ip in mesh


def first_forwarded_for(headers: Any, fallback: str) -> str:
    cf_ip = headers.get("CF-Connecting-IP", "")
    if cf_ip:
        return cf_ip.strip()
    xff = headers.get("X-Forwarded-For", "")
    if xff:
        return xff.split(",", 1)[0].strip()
    return fallback


def marked_public(headers: Any) -> bool:
    return headers.get("X-Fatia-Public", "").strip() == "1"


class FatiaHandler(SimpleHTTPRequestHandler):
    server_version = "FatiaServer/1.0"

    def __init__(self, *args: Any, directory: str | None = None, **kwargs: Any) -> None:
        super().__init__(*args, directory=str(ROOT), **kwargs)

    @property
    def db_path(self) -> Path:
        return self.server.db_path  # type: ignore[attr-defined]

    def db(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def end_headers(self) -> None:
        if urllib.parse.urlparse(self.path).path.startswith("/api/"):
            self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def list_directory(self, path: str):  # type: ignore[override]
        self.send_error(404)
        return None

    def send_head(self):  # type: ignore[override]
        parsed = urllib.parse.urlparse(self.path)
        parts = [p for p in urllib.parse.unquote(parsed.path).split("/") if p]
        if any(part.startswith(".") for part in parts):
            self.send_error(404)
            return None
        if parts and parts[-1] in {"server.py"}:
            self.send_error(404)
            return None
        return super().send_head()

    def read_json(self) -> Any:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        if length > MAX_BODY:
            raise ValueError("Pedido demasiado grande")
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def write_json(self, status: int, payload: Any, extra_headers: dict[str, str] | None = None) -> None:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if extra_headers:
            for key, value in extra_headers.items():
                self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def error_json(self, status: int, message: str) -> None:
        self.write_json(status, {"ok": False, "error": message})

    def cookie_token(self) -> str | None:
        jar = cookies.SimpleCookie(self.headers.get("Cookie", ""))
        morsel = jar.get(SESSION_COOKIE)
        return morsel.value if morsel else None

    def session_cookie(self, token: str, max_age: int | None = None) -> str:
        age = SESSION_DAYS * 86400 if max_age is None else max_age
        parts = [
            f"{SESSION_COOKIE}={token}",
            "Path=/",
            "HttpOnly",
            "SameSite=Lax",
            f"Max-Age={age}",
        ]
        if COOKIE_SECURE:
            parts.append("Secure")
        return "; ".join(parts)

    def current_user(self) -> sqlite3.Row | None:
        ident = sso.proxy_identity(self.headers)  # atrás do Caddy+Authelia: entra sem formulário
        if ident:
            with self.db() as db:
                row = db.execute("SELECT id, username FROM users WHERE username = ?",
                                 (sso.alias_username(ident["username"]),)).fetchone()
            if row:
                return row
        token = self.cookie_token()
        if not token:
            return None
        with self.db() as db:
            db.execute("DELETE FROM sessions WHERE expires_at < ?", (now(),))
            return db.execute(
                """
                SELECT users.id, users.username
                FROM sessions
                JOIN users ON users.id = sessions.user_id
                WHERE sessions.token_hash = ? AND sessions.expires_at >= ?
                """,
                (token_hash(token), now()),
            ).fetchone()

    def create_session(self, user_id: int) -> str:
        token = secrets.token_urlsafe(32)
        with self.db() as db:
            db.execute(
                "INSERT INTO sessions(token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
                (token_hash(token), user_id, now(), now() + SESSION_DAYS * 86400),
            )
        return token

    def do_GET(self) -> None:  # noqa: N802
        path = urllib.parse.urlparse(self.path).path
        if path == "/api/bobina/filamentos":
            status, payload = bobina_filaments()
            self.write_json(status, payload)
            return
        if path == "/api/bobina/lexico":
            status, payload = bobina_lexico()
            self.write_json(status, payload)
            return
        if path == "/api/giro/dividas":
            status, payload = giro_dividas()
            self.write_json(status, payload)
            return
        if path == "/api/health":
            self.write_json(200, {"ok": True, "name": "Fatia", "memory": True})
            return
        if path == "/api/plataforma/registos":
            # ponte para a DungenLabs Plataforma (gestão de projetos): token em ficheiro, só leitura
            tok = (urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("token") or [""])[0]
            if not hmac.compare_digest(tok, plataforma_token()):
                self.error_json(403, "token inválido")
                return
            inicio = time.mktime(time.strptime(time.strftime("%Y-%m-01"), "%Y-%m-%d"))
            with self.db() as db:
                rs = db.execute("select id, coalesce(cliente_nome,''), coalesce(projeto,''), estado, total, lucro, coalesce(resumo,''), criado "
                                "from registos order by criado desc limit 40").fetchall()
                n, tot, luc = db.execute("select count(*), coalesce(sum(total),0), coalesce(sum(lucro),0) from registos "
                                         "where estado='impresso' and criado >= ?", (inicio,)).fetchone()
            self.write_json(200, {"registos": [{"id": r[0], "cliente": r[1], "projeto": r[2], "estado": r[3], "total": r[4],
                                                "lucro": r[5], "resumo": r[6][:80], "criado": r[7]} for r in rs],
                                  "mes": {"impressos": n, "total": tot, "lucro": luc}})
            return
        if path == "/api/spot":
            zona = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("bzn", ["PT"])[0]
            status, payload = spot_price(zona)
            self.write_json(status, payload)
            return
        if path == "/api/custo-claude":
            if not self.de_casa():
                self.error_json(403, "O custo das sessões só se consulta da rede de casa")
                return
            sessao = (urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("sessao") or [""])[0].strip()
            if not sessao:
                self.write_json(200, {"ok": True, "sessoes": sessoes_recentes()})
                return
            status, payload = custo_claude(sessao)
            self.write_json(status, payload)
            return
        if path == "/api/marca":
            if not self.pode_marca():
                self.error_json(403, "A marca só se consulta da rede de casa ou com a tua sessão")
                return
            with self.db() as db:
                row = db.execute("SELECT json FROM marca WHERE id = 1").fetchone()
            self.write_json(200, {"ok": True, "marca": json.loads(row["json"]) if row else None})
            return
        if path in ("/api/clientes", "/api/registos") or path.startswith("/api/registos/"):
            if not self.de_casa():
                self.error_json(403, "O registo só se consulta da rede de casa")
                return
            with self.db() as db:
                if path == "/api/clientes":
                    rows = db.execute(
                        """
                        SELECT c.*, COUNT(r.id) AS n, COALESCE(SUM(r.total), 0) AS faturado
                        FROM clientes c LEFT JOIN registos r ON r.cliente_id = c.id
                        GROUP BY c.id ORDER BY c.nome
                        """
                    ).fetchall()
                    self.write_json(200, {"ok": True, "clientes": [dict(r) for r in rows]})
                elif path == "/api/registos":
                    q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                    cli = (q.get("cliente") or [""])[0]
                    if cli.isdigit():
                        rows = db.execute(f"SELECT {REG_COLS} FROM registos WHERE cliente_id = ? ORDER BY criado DESC",
                                          (int(cli),)).fetchall()
                    else:
                        rows = db.execute(f"SELECT {REG_COLS} FROM registos ORDER BY criado DESC LIMIT 1000").fetchall()
                    self.write_json(200, {"ok": True, "registos": [dict(r) for r in rows]})
                else:
                    rid = path.rsplit("/", 1)[-1]
                    row = db.execute("SELECT * FROM registos WHERE id = ?",
                                     (int(rid) if rid.isdigit() else -1,)).fetchone()
                    if not row:
                        self.error_json(404, "Registo não encontrado")
                        return
                    reg = dict(row)
                    reg["snapshot"] = json.loads(reg.pop("snapshot_json"))
                    self.write_json(200, {"ok": True, "registo": reg})
            return
        if path == "/api/auth/me":
            user = self.current_user()
            with self.db() as db:
                count = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            client_ip = first_forwarded_for(self.headers, self.client_address[0])
            can_bootstrap = count == 0 and (
                ALLOW_PUBLIC_BOOTSTRAP
                or (is_lan_or_mesh(client_ip) and not marked_public(self.headers))
            )
            self.write_json(
                200,
                {
                    "ok": True,
                    "user": {"username": user["username"]} if user else None,
                    "can_register": can_bootstrap or (count > 0 and ALLOW_SIGNUP),
                },
            )
            return
        if path == "/api/state":
            user = self.current_user()
            if not user:
                self.error_json(401, "Precisas de entrar para usar memória remota")
                return
            with self.db() as db:
                row = db.execute(
                    "SELECT state_json, updated_at FROM user_state WHERE user_id = ?", (user["id"],)
                ).fetchone()
            self.write_json(
                200,
                {
                    "ok": True,
                    "user": {"username": user["username"]},
                    "state": json.loads(row["state_json"]) if row else None,
                    "updated_at": row["updated_at"] if row else None,
                },
            )
            return
        return super().do_GET()

    def do_HEAD(self) -> None:  # noqa: N802
        path = urllib.parse.urlparse(self.path).path
        if path == "/api/health":
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        return super().do_HEAD()

    def do_POST(self) -> None:  # noqa: N802
        self.route_write()

    def do_PUT(self) -> None:  # noqa: N802
        self.route_write()

    def route_write(self) -> None:
        path = urllib.parse.urlparse(self.path).path
        try:
            data = self.read_json()
        except Exception as exc:
            self.error_json(400, str(exc) or "JSON inválido")
            return

        if path == "/api/auth/register":
            self.handle_register(data)
            return
        if path == "/api/auth/login":
            self.handle_login(data)
            return
        if path == "/api/auth/logout":
            token = self.cookie_token()
            if token:
                with self.db() as db:
                    db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(token),))
            self.write_json(200, {"ok": True}, {"Set-Cookie": self.session_cookie("", 0)})
            return
        if path == "/api/state":
            self.handle_state_save(data)
            return
        # dar baixa no Bobina do filamento que o trabalho gastou (e desfazer).
        # Não exige sessão -- a app inteira funciona sem conta, e a leitura do
        # inventário também não exige -- mas exige vir de casa: um pedido da
        # Internet não mexe nas bobines de ninguém.
        if path in ("/api/bobina/gastar", "/api/bobina/gastar/anular", "/api/bobina/impressora"):
            cliente = first_forwarded_for(self.headers, self.client_address[0])
            if not is_lan_or_mesh(cliente):
                self.error_json(403, "As escritas no Bobina só se fazem da rede de casa")
                return
            if path == "/api/bobina/impressora":
                caminho = "/api/fatia/impressora"
            else:
                caminho = ("/api/fatia/gastar/anular" if path.endswith("/anular")
                           else "/api/fatia/gastar")
            status, payload = bobina_escreve(caminho, data if isinstance(data, dict) else {})
            self.write_json(status, payload)
            return
        # abater dívida no Giro com o lucro de um trabalho. A mesma trava das
        # escritas no Bobina: só da rede de casa.
        if path == "/api/giro/pagamento":
            cliente = first_forwarded_for(self.headers, self.client_address[0])
            if not is_lan_or_mesh(cliente):
                self.error_json(403, "As escritas no Giro só se fazem da rede de casa")
                return
            status, payload = giro_pagamento(data if isinstance(data, dict) else {})
            self.write_json(status, payload)
            return
        if path == "/api/marca":
            if not self.de_casa():
                self.error_json(403, "A marca só se escreve da rede de casa")
                return
            marca = data.get("marca") if isinstance(data, dict) else None
            if not isinstance(marca, dict):
                self.error_json(400, "Marca inválida")
                return
            with self.db() as db:
                db.execute("INSERT OR REPLACE INTO marca(id, json) VALUES (1, ?)",
                           (json.dumps(marca, ensure_ascii=False),))
            self.write_json(200, {"ok": True})
            return
        if path.startswith(("/api/clientes", "/api/registos", "/api/folhas")):
            if not self.de_casa():
                self.error_json(403, "O registo só se escreve da rede de casa")
                return
            self.handle_registo(path, data if isinstance(data, dict) else {})
            return
        self.error_json(404, "API desconhecida")

    # Como as escritas no Bobina e no Giro: a app funciona sem conta, mas a
    # lista de clientes e o que se faturou não saem para a Internet.
    def de_casa(self) -> bool:
        return is_lan_or_mesh(first_forwarded_for(self.headers, self.client_address[0])) \
            and not marked_public(self.headers)

    def pode_marca(self) -> bool:
        """A marca (logótipo e contactos) lê-se da rede de casa e, de fora, só o dono com sessão.
        Escrever continua só de casa: um aparelho de fora com uma marca antiga não a reescreve."""
        if self.de_casa():
            return True
        user = self.current_user()
        return bool(user) and user["username"] == sso.OWNER["username"]

    def handle_registo(self, path: str, d: dict[str, Any]) -> None:
        with self.db() as db:
            if path == "/api/clientes":
                nome = texto(d, "nome", 120)
                if not nome:
                    self.error_json(400, "O cliente precisa de um nome")
                    return
                campos = (nome, texto(d, "contacto"), texto(d, "nif", 40), texto(d, "notas", 2000))
                try:
                    if str(d.get("id") or "").isdigit():
                        cid = int(d["id"])
                        db.execute("UPDATE clientes SET nome=?, contacto=?, nif=?, notas=? WHERE id=?", (*campos, cid))
                        # o nome copiado para os registos segue a correção
                        db.execute("UPDATE registos SET cliente_nome=? WHERE cliente_id=?", (nome, cid))
                    else:
                        cid = db.execute("INSERT INTO clientes(nome, contacto, nif, notas, criado) VALUES (?,?,?,?,?)",
                                         (*campos, now())).lastrowid
                except sqlite3.IntegrityError:
                    self.error_json(409, f"Já existe um cliente chamado «{nome}»")
                    return
                self.write_json(200, {"ok": True, "id": cid})
            elif path == "/api/clientes/apagar":
                db.execute("DELETE FROM clientes WHERE id = ?", (int(numero(d, "id")),))
                self.write_json(200, {"ok": True})
            elif path == "/api/registos":
                snap = d.get("snapshot")
                if not isinstance(snap, dict):
                    self.error_json(400, "Falta o estado do trabalho")
                    return
                nome = texto(d, "cliente", 120)
                cid = cliente_id_por_nome(db, nome)
                estado = "mandado" if d.get("estado") == "mandado" else "impresso"
                rid = db.execute(
                    """
                    INSERT INTO registos(cliente_id, cliente_nome, projeto, estado, total, custo, lucro,
                                         pecas, resumo, snapshot_json, orcamento_html, folha, criado)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (cid, nome, texto(d, "projeto", 200), estado, numero(d, "total"), numero(d, "custo"),
                     numero(d, "lucro"), int(numero(d, "pecas")), texto(d, "resumo", 1000),
                     json.dumps(snap, ensure_ascii=False, separators=(",", ":")),
                     str(d.get("orcamento_html") or "")[:2_000_000], texto(d, "folha", 120), now()),
                ).lastrowid
                self.write_json(200, {"ok": True, "id": rid, "cliente_id": cid})
            elif path == "/api/folhas":
                dia = texto(d, "dia", 8)
                if not re.fullmatch(r"\d{8}", dia):
                    self.error_json(400, "Dia inválido")
                    return
                # o INSERT…SELECT é uma instrução só: o MAX e a escrita não se separam
                rid = db.execute(
                    "INSERT INTO folhas(dia, seq, cliente, criado) "
                    "SELECT ?, COALESCE(MAX(seq), 0) + 1, ?, ? FROM folhas WHERE dia = ?",
                    (dia, texto(d, "cliente", 120), now(), dia),
                ).lastrowid
                seq = db.execute("SELECT seq FROM folhas WHERE rowid = ?", (rid,)).fetchone()[0]
                self.write_json(200, {"ok": True, "seq": seq})
            elif path == "/api/registos/estado":
                estado = "mandado" if d.get("estado") == "mandado" else "impresso"
                db.execute("UPDATE registos SET estado = ? WHERE id = ?", (estado, int(numero(d, "id"))))
                self.write_json(200, {"ok": True})
            elif path == "/api/registos/apagar":
                db.execute("DELETE FROM registos WHERE id = ?", (int(numero(d, "id")),))
                self.write_json(200, {"ok": True})
            else:
                self.error_json(404, "API desconhecida")

    def handle_register(self, data: Any) -> None:
        username = str(data.get("username", "")).strip()
        password = str(data.get("password", ""))
        if not valid_username(username):
            self.error_json(400, "Usa 2-40 caracteres: letras, números, _, ., @ ou -")
            return
        if len(password) < 8:
            self.error_json(400, "A password precisa de pelo menos 8 caracteres")
            return

        client_ip = first_forwarded_for(self.headers, self.client_address[0])
        with self.db() as db:
            count = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            if count == 0 and not (
                ALLOW_PUBLIC_BOOTSTRAP
                or (is_lan_or_mesh(client_ip) and not marked_public(self.headers))
            ):
                self.error_json(403, "Cria o primeiro utilizador pela LAN ou Meshnet")
                return
            if count > 0 and not ALLOW_SIGNUP:
                self.error_json(403, "Registo fechado neste servidor")
                return
            try:
                cur = db.execute(
                    "INSERT INTO users(username, password_hash, created_at) VALUES (?, ?, ?)",
                    (username, hash_password(password), now()),
                )
            except sqlite3.IntegrityError:
                self.error_json(409, "Esse utilizador já existe")
                return
            user_id = cur.lastrowid

        token = self.create_session(int(user_id))
        self.write_json(
            201,
            {"ok": True, "user": {"username": username}},
            {"Set-Cookie": self.session_cookie(token)},
        )

    def handle_login(self, data: Any) -> None:
        username = str(data.get("username", "")).strip()
        password = str(data.get("password", ""))
        # Dono = password do Authelia (utilizador ou email); Authelia em baixo = a local antiga.
        # Outros utilizadores registados continuam com a password própria.
        dono = sso.alias_username(username) == sso.OWNER["username"]
        estado, ident = sso.check_login(username, password, first_forwarded_for(self.headers, self.client_address[0])) if dono else ("local", None)
        with self.db() as db:
            row = db.execute(
                "SELECT id, username, password_hash FROM users WHERE username = ?",
                (sso.alias_username(ident["username"] if ident else username),),
            ).fetchone()
        if estado == "ok":
            good = bool(row)
        else:
            good = estado in ("down", "local") and bool(row) and verify_password(password, row["password_hash"])
        if not good:
            self.error_json(401, "Utilizador ou password inválidos")
            return
        token = self.create_session(int(row["id"]))
        self.write_json(
            200,
            {"ok": True, "user": {"username": row["username"]}},
            {"Set-Cookie": self.session_cookie(token)},
        )

    def handle_state_save(self, data: Any) -> None:
        user = self.current_user()
        if not user:
            self.error_json(401, "Precisas de entrar para guardar memória remota")
            return
        payload = data.get("state", data)
        encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        stamp = now()
        with self.db() as db:
            db.execute(
                """
                INSERT INTO user_state(user_id, state_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                  state_json = excluded.state_json,
                  updated_at = excluded.updated_at
                """,
                (user["id"], encoded, stamp),
            )
        self.write_json(200, {"ok": True, "updated_at": stamp})


def main() -> None:
    mimetypes.add_type("application/manifest+json", ".webmanifest")
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default=os.environ.get("FATIA_HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("FATIA_PORT", "8098")))
    parser.add_argument(
        "--data-dir",
        default=os.environ.get("FATIA_DATA_DIR", str(Path.home() / ".local/share/fatia")),
    )
    args = parser.parse_args()

    data_dir = Path(args.data_dir).expanduser().resolve()
    db_path = data_dir / "fatia.db"
    init_db(db_path)

    server = ThreadingHTTPServer((args.host, args.port), FatiaHandler)
    server.db_path = db_path  # type: ignore[attr-defined]
    print(f"Fatia a ouvir em http://{args.host}:{args.port} · dados em {db_path}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
