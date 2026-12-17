"""Yarko Market bot — veb-xizmat rejimi (Render kabi hostinglar uchun, webhook).
Muhit o'zgaruvchilari: TELEGRAM_TOKEN (majburiy), YARKO_SITE (ixtiyoriy), RENDER_EXTERNAL_URL (Render o'zi beradi), TELEGRAM_ADMIN (ixtiyoriy chat ID)."""
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bot_remote as B  # noqa: E402
import tgbot  # noqa: E402

B.init()
if not tgbot._token():
    sys.exit("TELEGRAM_TOKEN berilmagan")
SECRET = tgbot.secret()
PUBLIC = os.environ.get("RENDER_EXTERNAL_URL") or os.environ.get("PUBLIC_URL", "")
if os.environ.get("TELEGRAM_ADMIN"):
    open(os.path.join(B.DATA, "telegram_admin.txt"), "w").write(os.environ["TELEGRAM_ADMIN"].strip())
lock = threading.Lock()


class H(BaseHTTPRequestHandler):
    def _ok(self, body=b"ok", code=200):
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._ok()

    def do_HEAD(self):
        self._ok(b"")

    def do_POST(self):
        if self.path != f"/tg/{SECRET}":
            return self._ok(b"no", 404)
        n = int(self.headers.get("Content-Length") or 0)
        try:
            upd = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return self._ok(b"bad", 400)
        self._ok()
        with lock:
            try:
                db = tgbot._db()
                if "message" in upd:
                    tgbot.on_message(db, upd["message"])
                elif "callback_query" in upd:
                    tgbot.on_callback(db, upd["callback_query"])
                db.close()
            except Exception as e:
                print("xato:", repr(e)[:300], flush=True)

    def log_message(self, *a):
        pass


def background():
    last_sync = time.time()
    while True:
        time.sleep(60)
        try:
            if time.time() - last_sync > 300:
                B.sync_catalog(); last_sync = time.time()
            B.poll_statuses()
        except Exception as e:
            print("fon xatosi:", repr(e)[:150], flush=True)


if __name__ == "__main__":
    B.sync_catalog()
    if PUBLIC:
        r = tgbot.api("setWebhook", url=f"{PUBLIC.rstrip('/')}/tg/{SECRET}", allowed_updates=["message", "callback_query"])
        print("webhook:", r, flush=True)
    tgbot.api("setMyCommands", commands=[{"command": "start", "description": "Menyu"}, {"command": "myid", "description": "Chat ID"}])
    tgbot.api("setChatMenuButton", menu_button={"type": "web_app", "text": "🛍 Do'kon", "web_app": {"url": B.SITE}})
    threading.Thread(target=background, daemon=True).start()
    port = int(os.environ.get("PORT", "10000"))
    print("bot_web port", port, flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), H).serve_forever()
