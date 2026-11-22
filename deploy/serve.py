import hashlib
import hmac
import json
import os
import random
import re
import secrets
import threading
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

TOKEN = re.compile(r"[0-9a-f]{24}\.[0-9a-f]{32}")
FLAG_PATTERN = re.compile(r"vka\{[A-Za-z0-9_]{40,128}\}")
KEY_PATTERN = re.compile(r"[0-9a-f]{64}")
MAX_BODY = 4096
PUBLIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/ui.css": ("ui.css", "text/css; charset=utf-8"),
    "/theme.css": ("theme.css", "text/css; charset=utf-8"),
    "/ui.js": ("ui.js", "text/javascript; charset=utf-8"),
    "/panel.js": ("panel.js", "text/javascript; charset=utf-8"),
}
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; "
    "img-src 'self'; media-src 'self'; connect-src 'self'; "
    "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
)


@dataclass(frozen=True)
class Response:
    status: int
    body: bytes
    headers: dict = field(default_factory=dict)


def reply(payload=b"", status=200, content_type="text/plain; charset=utf-8", **headers):
    if isinstance(payload, str):
        payload = payload.encode("utf-8")
    return Response(status, payload, {"Content-Type": content_type, **headers})


def json_reply(payload, status=200):
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return reply(body, status, "application/json; charset=utf-8")


def error(message, status=400):
    return json_reply({"error": message}, status)


def unique_object(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError("Duplicate JSON member")
    return obj


class CaseRandom(random.Random):

    def __init__(self, entropy, purpose):
        self.stream = hashlib.shake_256(b"vka-case-v2\x00" + entropy + b"\x00" + purpose)
        self.buffer = b""
        self.offset = 0

    def randbytes(self, size):
        end = self.offset + size
        if end > len(self.buffer):
            self.buffer = self.stream.digest(max(256, len(self.buffer) * 2, end))
        result = self.buffer[self.offset:end]
        self.offset = end
        return result

    def getrandbits(self, bits):
        size = (bits + 7) // 8
        return int.from_bytes(self.randbytes(size), "big") >> (size * 8 - bits)

    def random(self):
        return self.getrandbits(53) / (1 << 53)


@dataclass(frozen=True)
class Case:
    token: str
    entropy: bytes

    def rng(self, purpose=b"data"):
        return CaseRandom(self.entropy, purpose)


class GameServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128

    def __init__(self, address, game, flag, key, root):
        self.slots = threading.BoundedSemaphore(48)
        self.game = game
        self.flag = flag
        self.key = hmac.digest(key, game.NAME.encode("ascii"), "sha256")
        self.assets = {
            url: reply((root / filename).read_bytes(), content_type=kind)
            for url, (filename, kind) in PUBLIC.items()
        }
        super().__init__(address, Handler)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            try:
                request.sendall(
                    b"HTTP/1.1 503 Service Unavailable\r\n"
                    b"Connection: close\r\nContent-Length: 0\r\n\r\n"
                )
            except OSError:
                pass
            finally:
                self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def digest(self, message):
        return hmac.digest(self.key, message.encode("ascii"), "sha256")

    def parse_case(self, token):
        if not isinstance(token, str) or TOKEN.fullmatch(token) is None:
            return None
        nonce, signature = token.split(".")
        if not hmac.compare_digest(signature, self.digest("ticket:" + nonce)[:16].hex()):
            return None
        return Case(token, self.digest("case:" + nonce))

    def new_case(self):
        nonce = secrets.token_hex(12)
        token = nonce + "." + self.digest("ticket:" + nonce)[:16].hex()
        return json_reply({"case": token, **self.game.describe(self.parse_case(token))})

    def submit(self, body):
        try:
            record = json.loads(body.decode("utf-8"), object_pairs_hook=unique_object)
        except (ValueError, RecursionError):
            return error("Ожидается объект JSON.")
        if not isinstance(record, dict) or record.keys() != {"case", "answer"}:
            return error("Ожидаются поля case и answer.")
        case = self.parse_case(record["case"])
        answer = record["answer"]
        if case is None or not isinstance(answer, str) or not answer.isascii() or len(answer) > 128:
            return error("Проверьте номер дела и формат отчёта.")
        if not self.game.accept(case, answer):
            return error("Отчёт отклонён.", 422)
        return json_reply({"flag": self.flag})


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "VKA"
    sys_version = ""

    def setup(self):
        self.request.settimeout(10)
        super().setup()

    def do_GET(self):
        self.dispatch()

    def do_HEAD(self):
        self.dispatch()

    def do_POST(self):
        self.dispatch()

    def log_message(self, _format, *_args):
        pass

    def route(self):
        if not self.path.startswith("/"):
            return error("Некорректный адрес.")
        path = self.path.partition("?")[0]
        if self.command == "POST":
            if path not in ("/api/case", "/api/submit"):
                return error("Маршрут отсутствует.", 404)
            lengths = self.headers.get_all("Content-Length", [])
            if self.headers.get("Transfer-Encoding") or len(lengths) > 1:
                return error("Поддерживаются запросы с Content-Length.")
            if lengths and re.fullmatch(r"[0-9]{1,6}", lengths[0]) is None:
                return error("Некорректная длина запроса.")
            length = int(lengths[0]) if lengths else 0
            if length > MAX_BODY:
                return error("Запрос слишком большой.", 413)
            if path == "/api/case":
                return self.server.new_case()
            if self.headers.get_content_type() != "application/json":
                return error("Ожидается application/json.", 415)
            body = self.rfile.read(length)
            if len(body) != length:
                return error("Запрос оборван.")
            return self.server.submit(body)

        if path == "/healthz":
            return json_reply({"status": "ok"})
        if path in self.server.assets:
            return self.server.assets[path]

        resource, _, rest = path[1:].partition("/")
        token, separator, name = rest.partition("/")
        if separator and self.server.game.RESOURCE == resource:
            case = self.server.parse_case(token)
            if case is not None and name and "/" not in name:
                return self.server.game.read(case, name, self.headers, self.command)
        return error("Запись не найдена.", 404)

    def dispatch(self):
        self.close_connection = True
        try:
            response = self.route()
            self.send_response(response.status)
            headers = {
                "Cache-Control": "no-store, no-transform",
                "Connection": "close",
                "Content-Security-Policy": CSP,
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
                **response.headers,
            }
            if response.status not in (204, 304):
                headers["Content-Length"] = str(len(response.body))
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            if self.command != "HEAD" and response.body:
                self.wfile.write(response.body)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass


def run(game):
    flag = os.environ.get("FLAG", "")
    if FLAG_PATTERN.fullmatch(flag) is None:
        raise SystemExit("Set FLAG to vka{...} with 40–128 ASCII letters, digits or underscores.")
    key = os.environ.get("INSTANCE_KEY", "")
    if KEY_PATTERN.fullmatch(key) is None:
        raise SystemExit("Set INSTANCE_KEY to a separate random 32-byte key in lowercase hex.")
    address = (os.environ.get("BIND", "0.0.0.0"), int(os.environ.get("PORT", "8000")))
    root = Path(__file__).resolve().parent
    with GameServer(address, game, flag, bytes.fromhex(key), root) as server:
        print(f"{game.NAME} on {address[0]}:{server.server_port}", flush=True)
        server.serve_forever()
