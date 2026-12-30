#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TOMBOLA DEL BAR
Il Mac fa il tabellone, i telefoni sullo stesso Wi-Fi hanno le cartelle.
Avvio:   python3 tombola.py        Chiusura: Ctrl + C
Non serve installare altro e non serve Internet.

ONLINE (per esempio su Render): si attiva da solo se esiste la variabile TOMBOLA_PASSWORD.
Il tabellone e' su /tabellone e chiede quella password; i giocatori non hanno bisogno di account.
"""
import hashlib, hmac, json, os, random, re, secrets, signal, socket, subprocess, sys, threading, time, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

FILE = os.environ.get("TOMBOLA_FILE") or os.path.join(os.path.expanduser("~"), ".tombola-bar.json")
RND = random.SystemRandom()
PASSWORD = os.environ.get("TOMBOLA_PASSWORD", "")
WEB = bool(PASSWORD or os.environ.get("RENDER"))      # True = online, False = sul Mac
if WEB and len(PASSWORD) < 8:
    sys.exit("Imposta TOMBOLA_PASSWORD con almeno 8 caratteri.")
KEY = (hashlib.pbkdf2_hmac("sha256", PASSWORD.encode(), b"tombola-del-bar", 200000).hex() if WEB
       else secrets.token_urlsafe(18))   # chiave dei comandi
FAILS = []                               # tentativi di accesso sbagliati, per frenarli
CV = threading.Condition(threading.RLock())
VERSION = 0
ONLINE = {}                              # id giocatore -> collegamenti aperti
PORT = 8080
MAX_PLAYERS, MAX_CARDS = 300, 24
PRIZES = ["Ambo", "Terna", "Quaterna", "Cinquina", "Tombola", "Tombolino"]


# ---------- cartelle ----------
def make_card(cols):
    """cols: 9 liste di 1-3 numeri, 15 in tutto. Restituisce 3 righe da 9 (0 = vuota), 5 numeri per riga."""
    free, grid = [5, 5, 5], [[0] * 9 for _ in range(3)]
    order = list(range(9))
    RND.shuffle(order)
    order.sort(key=lambda c: -len(cols[c]))
    for c in order:
        rows = sorted(range(3), key=lambda r: (-free[r], RND.random()))[:len(cols[c])]
        for r, n in zip(sorted(rows), sorted(cols[c])):
            grid[r][c] = n
            free[r] -= 1
    return grid


def make_strip():
    """Una serie di 6 cartelle che contiene una volta sola tutti i numeri da 1 a 90."""
    while True:
        size = [[1] * 9 for _ in range(6)]
        need = [6] * 6
        ok = True
        for c, extra in sorted(enumerate([3, 4, 4, 4, 4, 4, 4, 4, 5]), key=lambda x: -x[1]):
            for _ in range(extra):
                can = [i for i in range(6) if need[i] and size[i][c] < 3]
                if not can:
                    ok = False
                    break
                i = RND.choices(can, [need[j] ** 2 for j in can])[0]
                size[i][c] += 1
                need[i] -= 1
        if ok and not any(need):
            break
    cards = [[None] * 9 for _ in range(6)]
    for c in range(9):
        nums = list(range(max(1, c * 10), 91 if c == 8 else c * 10 + 10))
        RND.shuffle(nums)
        for i in range(6):
            cards[i][c] = [nums.pop() for _ in range(size[i][c])]
    return [make_card(c) for c in cards]


# ---------- stato ----------
def blank():
    return {"game": secrets.token_hex(4), "num": 1, "players": {}, "cards": {}, "cat": [],
            "drawn": [], "stage": 0, "wins": [], "alert": False,
            "cfg": {"max": 6, "ssid": "", "wifi": "", "prizes": [""] * 6, "tombolino": False, "smorfia": True, "assign": True, "banco": False}}


def load():
    try:
        with open(FILE, encoding="utf-8") as f:
            s = json.load(f)
        s.setdefault("cat", [])
        s["cfg"].setdefault("banco", False)
        if set(blank()) <= set(s) and set(blank()["cfg"]) <= set(s["cfg"]):
            return s
    except (OSError, ValueError, TypeError):
        pass
    return blank()


S = load()
FRESH = WEB and not S["players"]        # appena avviato online: aspetta il tabellone prima di accettare giocatori


def changed(save=True):
    global VERSION
    VERSION += 1
    if save:
        tmp = FILE + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(S, f)
            os.chmod(tmp, 0o600)
            os.replace(tmp, FILE)
        except OSError as e:
            print("Attenzione, partita non salvata:", e)
    CV.notify_all()


TOTAL = 600                              # catalogo fisso: la cartella n. 12 ha sempre gli stessi numeri


def catalog():
    if len(S["cat"]) != TOTAL:
        cat = []
        while len(cat) < TOTAL:
            cat += make_strip()
        for i, g in S["cards"].items():
            if 1 <= int(i) <= TOTAL:
                cat[int(i) - 1] = g
        S["cat"] = cat
    return S["cat"]


def give(p, i):
    S["cards"][str(i)] = catalog()[int(i) - 1]
    p["cards"].append(str(i))


def drop(p, i):
    p["cards"].remove(str(i))
    S["cards"].pop(str(i), None)


def free():
    return [i for i in range(1, TOTAL + 1) if str(i) not in S["cards"]]


def set_cards(p, n):
    """Porta il giocatore a n cartelle: aggiunge le prime libere o toglie le ultime date."""
    while len(p["cards"]) > n:
        drop(p, p["cards"][-1])
    if len(p["cards"]) < n:
        for i in free()[:n - len(p["cards"])]:
            give(p, i)


def wanted(v):
    """'7, 12 33' -> ([7, 12, 33], ''); il secondo valore e' l'errore."""
    nums = list(dict.fromkeys(int(x) for x in re.findall(r"[0-9]{1,6}", str(v or ""))))[:30]
    for n in nums:
        if not 1 <= n <= TOTAL:
            return [], "La cartella %d non esiste: scegli da 1 a %d." % (n, TOTAL)
        for p in S["players"].values():
            if str(n) in p["cards"]:
                return [], "La cartella %d è già di %s." % (n, p["name"])
    return nums, ""


def stages():
    return 6 if S["cfg"]["tombolino"] else 5


# I 6 riquadri del tabellone (3 righe da 5 numeri), che giocano se l'opzione "banco" e' attiva.
BOARD = [[[s + r + c for c in range(1, 6)] for r in (0, 10, 20)] for s in (0, 5, 30, 35, 60, 65)]


def draw():
    left = [n for n in range(1, 91) if n not in S["drawn"]]
    if not left or S["stage"] >= stages():     # si gioca anche con sole cartelle di carta
        return
    n = RND.choice(left)
    S["drawn"].append(n)
    S["alert"] = False
    out, st = set(S["drawn"]), S["stage"]
    already = {w["card"] for win in S["wins"] if win["stage"] >= 4 for w in win["who"]}
    who = []
    playing = [(pid, p["name"], cid, S["cards"][cid]) for pid, p in S["players"].items() for cid in p["cards"]]
    if S["cfg"]["banco"]:
        playing += [("", "Il tabellone", "T%d" % (i + 1), g) for i, g in enumerate(BOARD)]
    for pid, name, cid, g in playing:
        hits = [sum(1 for x in row if x in out) for row in g]
        if st < 4:
            rows = [r for r in range(3) if hits[r] >= st + 2]
            won = bool(rows)
        else:
            rows, won = [0, 1, 2], sum(hits) == 15 and cid not in already
        if won:
            who.append({"pid": pid, "name": name, "card": cid, "rows": rows, "grid": g})
    if who:
        S["wins"].append({"stage": st, "prize": S["cfg"]["prizes"][st], "n": n, "who": who})
        S["stage"] += 1
        S["alert"] = True


def paper():
    """Premio vinto da una cartella di carta: lo segna chi tiene il tabellone. "C" = carta."""
    if S["drawn"] and not S["alert"] and S["stage"] < stages():
        S["wins"].append({"stage": S["stage"], "prize": S["cfg"]["prizes"][S["stage"]], "n": S["drawn"][-1],
                          "who": [{"pid": "", "name": "Cartella di carta", "card": "C", "rows": [], "grid": []}]})
        S["stage"] += 1
        S["alert"] = True


def unpaper():
    if S["alert"] and S["wins"] and S["wins"][-1]["who"][0]["card"] == "C":
        S["wins"].pop()
        S["stage"] -= 1
        S["alert"] = False


def new_game():
    S.update(game=secrets.token_hex(4), num=S["num"] + 1, drawn=[], stage=0, wins=[], alert=False)
    for p in S["players"].values():
        set_cards(p, p["want"])          # ognuno tiene i suoi numeri


def common():
    c = S["cfg"]
    return {"game": S["game"], "num": S["num"], "drawn": S["drawn"], "stage": S["stage"], "alert": S["alert"],
            "prizes": [{"name": PRIZES[i], "what": c["prizes"][i]} for i in range(stages())],
            "smorfia": c["smorfia"], "max": c["max"], "assign": c["assign"], "banco": c["banco"]}


def view_player(pid):
    p = S["players"].get(pid)
    if not p:
        return {"wait": True} if FRESH else {"gone": True}
    d = common()
    d["wins"] = [{"stage": w["stage"], "n": w["n"], "what": w["prize"],
                  "who": [{"name": x["name"], "card": x["card"], "me": x["pid"] == pid} for x in w["who"]]}
                 for w in S["wins"]]
    d.update(name=p["name"], want=p["want"], cards=[{"id": c, "g": S["cards"][c]} for c in p["cards"]])
    return d


_ip = [0, ""]


def my_ip():
    if time.time() - _ip[0] < 10:
        return _ip[1]
    ip = ""
    if sys.platform == "darwin":
        for dev in ("en0", "en1", "en2", "en3", "en4", "en5"):
            try:
                ip = subprocess.run(["ipconfig", "getifaddr", dev], capture_output=True, text=True, timeout=2).stdout.strip()
            except (OSError, subprocess.SubprocessError):
                ip = ""
            if ip and not ip.startswith("169.254."):
                break
            ip = ""
    if not ip:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("192.0.2.1", 9))
            ip = s.getsockname()[0]
        except OSError:
            ip = ""
        finally:
            s.close()
    _ip[:] = [time.time(), ip]
    return ip


def view_host():
    d = common()
    d["wins"] = S["wins"]
    d["cfg"] = S["cfg"]
    if WEB:
        d["url"] = os.environ.get("PUBLIC_URL") or os.environ.get("RENDER_EXTERNAL_URL") or ""
    else:
        ip = my_ip()
        d["url"] = "http://%s:%d" % (ip, PORT) if ip else ""
    d["fresh"] = FRESH
    d["players"] = [{"id": i, "name": p["name"], "n": len(p["cards"]), "cards": p["cards"], "want": p["want"], "on": ONLINE.get(i, 0) > 0}
                    for i, p in S["players"].items()]
    return d


# ---------- comandi ----------
def as_int(v, lo, hi):
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError, OverflowError):
        return lo


def text(v, n):
    return re.sub(r"[\x00-\x1f\x7f]+", " ", str(v or "")).strip()[:n]


def free_name(name):
    used, base, i = {p["name"].lower() for p in S["players"].values()}, name, 2
    while name.lower() in used:
        name, i = "%s %d" % (base, i), i + 1
    return name


def do_player(path, b):
    if FRESH:
        return 409, {"error": "Il tabellone non è ancora aperto. Riprova tra poco."}
    if path == "/api/join":
        name = text(b.get("name"), 18)
        if not name:
            return 400, {"error": "Scrivi il tuo nome."}
        if len(S["players"]) >= MAX_PLAYERS:
            return 409, {"error": "Siamo al completo."}
        name = free_name(name)
        pid = secrets.token_urlsafe(12)
        p = {"name": name, "want": 0 if S["cfg"]["assign"] else as_int(b.get("n"), 1, S["cfg"]["max"]), "cards": []}
        S["players"][pid] = p
        if not S["drawn"]:
            set_cards(p, p["want"])
        changed()
        return 200, {"pid": pid}
    p = S["players"].get(str(b.get("pid")))
    if not p:
        return 404, {"error": "Giocatore non trovato."}
    if path == "/api/cards":
        if S["cfg"]["assign"]:
            return 403, {"error": "Le cartelle le assegna il banco."}
        p["want"] = as_int(b.get("n"), 1, S["cfg"]["max"])
        if not S["drawn"]:
            set_cards(p, p["want"])
    elif path == "/api/reroll":
        if S["drawn"]:
            return 409, {"error": "La partita è già iniziata."}
        if S["cfg"]["assign"]:
            return 403, {"error": "Le cartelle le assegna il banco."}
        ids = RND.sample(free(), len(p["cards"]))
        set_cards(p, 0)
        for i in ids:
            give(p, i)
    else:
        return 404, {"error": "?"}
    changed()
    return 200, {"ok": True}


def do_host(b):
    global S, FRESH
    if b.get("op") == "restore":         # dopo un riavvio del server il tabellone riporta la partita
        x = b.get("s")
        if FRESH:
            if isinstance(x, dict) and set(blank()) <= set(x) and set(blank()["cfg"]) <= set(x["cfg"]):
                S = x
            FRESH = False
            changed()
        return 200, {"ok": True}
    op, p = b.get("op"), S["players"].get(str(b.get("id")))
    if op == "draw":
        # "seen" evita la doppia estrazione se si preme due volte
        if b.get("seen") == len(S["drawn"]):
            draw()
    elif op == "ok":
        S["alert"] = False
    elif op == "paper":
        if b.get("stage") == S["stage"]:   # evita di segnarne due
            paper()
    elif op == "unpaper":
        unpaper()
    elif op == "new":
        new_game()
    elif op == "add":
        name = text(b.get("name"), 18)
        if not name or len(S["players"]) >= MAX_PLAYERS:
            return 400, {"error": "Nome mancante o tavolo al completo."}
        nums, err = wanted(b.get("nums"))
        if not err and len(nums) > MAX_CARDS:
            err = "Al massimo %d cartelle a testa." % MAX_CARDS
        if not err and nums and S["drawn"]:
            err = "Le cartelle si scelgono prima di iniziare la partita."
        if err:
            return 409, {"error": err}
        pid = secrets.token_urlsafe(12)
        p = S["players"][pid] = {"name": free_name(name), "want": len(nums) or as_int(b.get("n"), 0, MAX_CARDS), "cards": []}
        for i in nums:
            give(p, i)
        if not S["drawn"]:
            set_cards(p, p["want"])
        changed()
        return 200, {"id": pid}
    elif op == "see":
        n = as_int(b.get("card"), 0, TOTAL)
        if not n:
            return 400, {"error": "Scegli da 1 a %d." % TOTAL}
        own = [q["name"] for q in S["players"].values() if str(n) in q["cards"]]
        return 200, {"card": n, "grid": catalog()[n - 1], "owner": own[0] if own else ""}
    elif op == "give" and p:
        nums, err = wanted(b.get("nums"))
        if S["drawn"]:
            err = "Le cartelle si scelgono prima di iniziare la partita."
        elif not err and not nums:
            err = "Scrivi il numero della cartella."
        elif not err and len(p["cards"]) + len(nums) > MAX_CARDS:
            err = "Al massimo %d cartelle a testa." % MAX_CARDS
        if err:
            return 409, {"error": err}
        for i in nums:
            give(p, i)
        p["want"] = len(p["cards"])
    elif op == "take" and p:
        if not S["drawn"] and str(b.get("card")) in p["cards"]:
            drop(p, str(b.get("card")))
            p["want"] = len(p["cards"])
    elif op == "shuffle":
        if not S["drawn"]:
            ids = RND.sample(range(1, TOTAL + 1), TOTAL)
            S["cards"] = {}
            for q in S["players"].values():
                n, q["cards"] = len(q["cards"]), []
                for _ in range(n):
                    give(q, ids.pop())
    elif op == "zero":
        for p in S["players"].values():
            p["want"] = 0
            if not S["drawn"]:
                set_cards(p, 0)
    elif op == "cards" and p:
        p["want"] = as_int(b.get("n"), 0, MAX_CARDS)
        if not S["drawn"]:
            set_cards(p, p["want"])
    elif op == "kick" and p:
        set_cards(p, 0)
        del S["players"][str(b.get("id"))]
    elif op == "kickoff":
        for i in [i for i in S["players"] if not ONLINE.get(i)]:
            set_cards(S["players"][i], 0)
            del S["players"][i]
    elif op == "cfg":
        c = S["cfg"]
        c["max"] = as_int(b.get("max"), 1, MAX_CARDS)
        c["ssid"], c["wifi"] = text(b.get("ssid"), 32), text(b.get("wifi"), 63)
        pr = b.get("prizes") if isinstance(b.get("prizes"), list) else []
        c["prizes"] = [text(x, 40) for x in (pr + [""] * 6)[:6]]
        c["smorfia"], c["assign"] = bool(b.get("smorfia")), bool(b.get("assign"))
        if not S["drawn"]:
            c["tombolino"], c["banco"] = bool(b.get("tombolino")), bool(b.get("banco"))
    else:
        return 400, {"error": "?"}
    changed()
    return 200, {"ok": True}


# ---------- server ----------
class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 40

    def log_message(self, *a):
        pass

    def send(self, code, body, kind="application/json", cookie=None):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(body)

    def is_mac(self):
        """Chi comanda: sul Mac solo il Mac stesso, online solo chi ha messo la password."""
        if WEB:
            m = re.search(r"(?:^|;\s*)tombola=([0-9a-f]+)", self.headers.get("Cookie") or "")
            return bool(m) and hmac.compare_digest(m.group(1), KEY)
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
        return self.client_address[0] == "127.0.0.1" and host in ("localhost", "127.0.0.1")

    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def login(self, b):
        now = time.time()
        with CV:
            FAILS[:] = [t for t in FAILS if now - t < 60]
            if len(FAILS) >= 10:
                return self.send(429, {"error": "Troppi tentativi. Aspetta un minuto."})
            ok = WEB and hmac.compare_digest(str(b.get("password", "")).encode(), PASSWORD.encode())
            if not ok:
                FAILS.append(now)
        if not ok:
            return self.send(403, {"error": "Password sbagliata."})
        self.send(200, {"ok": True}, cookie="tombola=%s; Path=/; Max-Age=2592000; HttpOnly; SameSite=Strict%s"
                  % (KEY, "" if os.environ.get("TOMBOLA_HTTP") else "; Secure"))

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/":
            self.send(200, PHONE.replace("%%ASSIGN%%", "1" if S["cfg"]["assign"] else "").encode(), "text/html")
        elif u.path == "/tabellone":
            if self.is_mac():
                self.send(200, HOST.replace("%%KEY%%", KEY).replace("%%WEB%%", "1" if WEB else "").encode(), "text/html")
            elif WEB:
                self.send(200, LOGIN.encode(), "text/html")
            else:
                self.send(403, "Il tabellone si apre solo dal Mac.".encode(), "text/plain")
        elif re.fullmatch(r"/voci/[a-z]+\.bin", u.path):   # voci registrate, se c'e' la cartella "voci" accanto al programma
            try:
                with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "voci", u.path[6:]), "rb") as f:
                    body = f.read()
            except OSError:
                return self.send(404, {"error": "?"})
            self.send(200, body, "application/octet-stream")
        elif u.path == "/ping":
            self.send(200, {"ok": self.is_mac() and q.get("k") == KEY})
        elif u.path == "/backup" and self.is_mac() and q.get("k") == KEY:
            with CV:
                body = json.dumps(S).encode()
            self.send(200, body)
        elif u.path == "/events":
            self.stream(q.get("pid", ""))
        elif u.path == "/host-events" and self.is_mac() and q.get("k") == KEY:
            self.stream(None)
        else:
            self.send(404, {"error": "?"})

    def do_POST(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if not 0 <= n <= (3000000 if self.path == "/api/host" and self.is_mac() else 4096):
            self.close_connection = True
            return self.send(413, {"error": "?"})
        try:
            b = json.loads(self.rfile.read(n))
            assert isinstance(b, dict)
        except (ValueError, AssertionError):
            return self.send(400, {"error": "?"})
        if self.path == "/api/login":
            return self.login(b)
        with CV:
            if self.path == "/api/host":
                r = do_host(b) if self.is_mac() and b.get("k") == KEY else (403, {"error": "Solo dal Mac."})
            else:
                r = do_player(self.path, b)
        self.send(*r)

    def stream(self, pid):
        self.close_connection = True
        if threading.active_count() > 900:
            return self.send(503, {"error": "Troppi collegamenti."})
        self.send_response(200)
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        player, known = pid is not None, False
        if player:
            with CV:
                known = pid in S["players"]
                if known:
                    ONLINE[pid] = ONLINE.get(pid, 0) + 1
                    changed(False)
        last = -1
        try:
            while True:
                with CV:
                    if VERSION == last:
                        CV.wait(12)
                    last = VERSION
                    d = view_player(pid) if player else view_host()
                    msg = json.dumps(d)
                self.wfile.write(("data: %s\n\n" % msg).encode())
                self.wfile.flush()
                if d.get("gone"):
                    break
        except OSError:
            pass
        finally:
            if player and known:
                with CV:
                    ONLINE[pid] -= 1
                    if ONLINE[pid] <= 0:
                        ONLINE.pop(pid)
                    changed(False)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128
    allow_reuse_address = True

    def server_bind(self):               # evita la ricerca del nome, lenta su alcuni Mac
        import socketserver
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = "tombola", self.server_address[1]

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], OSError):
            super().handle_error(request, client_address)


def main():
    global PORT
    try:
        import resource
        hard = resource.getrlimit(resource.RLIMIT_NOFILE)[1]
        resource.setrlimit(resource.RLIMIT_NOFILE, (2048 if hard < 0 else min(2048, hard), hard))
    except (ImportError, ValueError, OSError):
        pass
    start = int(os.environ.get("PORT") or 8080)
    for PORT in range(start, start + (1 if WEB else 20)):
        try:
            srv = Server(("0.0.0.0", PORT), H)
            break
        except OSError:
            continue
    else:
        sys.exit("Nessuna porta libera.")
    if sys.platform == "darwin":         # il Mac non va in stop mentre si gioca
        try:
            subprocess.Popen(["caffeinate", "-dis", "-w", str(os.getpid())])
        except OSError:
            pass
    if WEB:
        print("Tombola online sulla porta", PORT, flush=True)
        signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))
        return srv.serve_forever()
    page = "http://localhost:%d/tabellone" % PORT
    print("\n  TOMBOLA DEL BAR\n\n  Tabellone (su questo Mac):  %s\n  Telefoni (stesso Wi-Fi):    http://%s:%d\n\n"
          "  Lascia aperta questa finestra. Per chiudere: Ctrl + C\n" % (page, my_ip() or "?", PORT), flush=True)
    if not os.environ.get("NO_BROWSER"):
        threading.Timer(0.6, webbrowser.open, [page]).start()
    signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n  Ciao! La partita è salvata.")


PHONE = r'''<!DOCTYPE html><html lang="it"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Il Tombolaio Matto</title><link rel="icon" href="data:image/svg+xml,%3Csvg%20xmlns%3D%22http%3A//www.w3.org/2000/svg%22%20viewBox%3D%220%200%20120%20124%22%20aria-hidden%3D%22true%22%3E%3Cg%20stroke%3D%22%232a0a0c%22%20stroke-width%3D%223.5%22%20stroke-linejoin%3D%22round%22%20stroke-linecap%3D%22round%22%3E%3Cpath%20d%3D%22M29%2056C27%2034%2017%2027%207%2039C6%2018%2034%206%2050%2042Z%22%20fill%3D%22%23168a55%22/%3E%3Cpath%20d%3D%22M91%2056C93%2034%20103%2027%20113%2039C114%2018%2086%206%2070%2042Z%22%20fill%3D%22%23e5303a%22/%3E%3Cpath%20d%3D%22M36%2050C40%2032%2048%2020%2062%209C66%2024%2078%2034%2084%2050Z%22%20fill%3D%22%23fff%22/%3E%3Ccircle%20cx%3D%227%22%20cy%3D%2242%22%20r%3D%226%22%20fill%3D%22%23ffc82e%22/%3E%3Ccircle%20cx%3D%22113%22%20cy%3D%2242%22%20r%3D%226%22%20fill%3D%22%23ffc82e%22/%3E%3Ccircle%20cx%3D%2262%22%20cy%3D%229%22%20r%3D%226%22%20fill%3D%22%23ffc82e%22/%3E%3Ccircle%20cx%3D%2260%22%20cy%3D%2280%22%20r%3D%2240%22%20fill%3D%22%23ffc82e%22/%3E%3Cpath%20d%3D%22M25%2060Q60%2038%2095%2060L91%2051Q60%2031%2029%2051Z%22%20fill%3D%22%23fff%22/%3E%3Ccircle%20cx%3D%2244%22%20cy%3D%2274%22%20r%3D%2215%22%20fill%3D%22%23fff%22/%3E%3Ccircle%20cx%3D%2277%22%20cy%3D%2272%22%20r%3D%2212%22%20fill%3D%22%23fff%22/%3E%3Cpath%20d%3D%22M34%2093Q60%20104%2088%2088Q84%20113%2060%20113Q40%20113%2034%2093Z%22%20fill%3D%22%237d0b14%22/%3E%3Cpath%20d%3D%22M58%20112C56%20102%2074%2098%2077%20107C79%20113%2076%20120%2069%20120C62%20120%2059%20117%2058%20112Z%22%20fill%3D%22%23ff7d8a%22/%3E%3C/g%3E%3Cg%20fill%3D%22%232a0a0c%22%20font-family%3D%22Futura%2CAvenir%20Next%2Csystem-ui%2Csans-serif%22%20font-weight%3D%22700%22%20text-anchor%3D%22middle%22%3E%3Ctext%20x%3D%2244%22%20y%3D%2282%22%20font-size%3D%2223%22%20transform%3D%22rotate%28-14%2044%2074%29%22%3E2%3C/text%3E%3Ctext%20x%3D%2277%22%20y%3D%2278.5%22%20font-size%3D%2218%22%20transform%3D%22rotate%2816%2077%2072%29%22%3E2%3C/text%3E%3C/g%3E%3C/svg%3E">
<style>
:root{--red:#b5121b;--dark:#5e070d;--sun:#ffc82e;--ink:#2a0a0c;color-scheme:light}
*{box-sizing:border-box;min-width:0}[hidden]{display:none!important}
body{margin:0;background:var(--red);color:#fff;font:17px/1.4 "Avenir Next",Avenir,system-ui,Roboto,sans-serif;min-height:100vh;-webkit-tap-highlight-color:transparent}
h1,.big,.c td,.num{font-family:Futura,"Avenir Next",system-ui,Roboto,sans-serif;font-weight:700}
button,input{font:inherit;color:inherit}button{cursor:pointer;min-height:48px;border:0;border-radius:12px;padding:0 18px;font-weight:700;background:var(--dark);color:#fff}
button:disabled{opacity:.4}button.go{background:var(--sun);color:var(--ink)}:focus-visible{outline:3px solid #fff;outline-offset:2px}
main{max-width:560px;margin:auto;padding:16px 10px 60px}
#join{padding:9vh 12px 0;display:grid;gap:20px}h1{font-size:52px;line-height:1;margin:0}
#join p{margin:0}label{display:grid;gap:6px;font-weight:600}
#name{background:#fff;color:var(--ink);border:0;border-radius:12px;padding:0 16px;height:54px;font-size:20px;width:100%}
.step{display:flex;align-items:center;gap:14px}.step button{width:54px;font-size:26px;padding:0}.step b{font-size:30px;min-width:1.4em;text-align:center}
.err{background:#fff;color:var(--red);font-weight:700;border-radius:10px;padding:10px 14px}
header{position:sticky;top:0;z-index:2;background:var(--dark);padding:10px 14px}
header>div{max-width:540px;margin:auto;display:flex;gap:14px;align-items:center}
.big{background:var(--sun);color:var(--ink);border-radius:50%;width:78px;height:78px;flex:none;display:grid;place-items:center;font-size:40px}
.info{flex:1}.info b{display:block;font-size:18px;line-height:1.2}.info small{font-size:14px;display:block}
.last{display:flex;gap:6px;margin-top:5px}.last span{background:var(--red);border-radius:20px;min-width:32px;text-align:center;font-weight:700;font-size:15px;padding:2px 5px}
.msg{border-radius:14px;padding:14px 16px;margin:0 0 14px;background:var(--dark)}.msg.win{background:var(--sun);color:var(--ink);text-align:center;font-size:19px}.msg.win strong{display:block;font:700 44px/1.1 Futura,"Avenir Next",sans-serif}
.c{background:#fff;color:var(--ink);border-radius:12px;padding:8px;margin-bottom:14px}.c.won{box-shadow:0 0 0 5px var(--sun)}
.c p{margin:0 4px 6px;display:flex;justify-content:space-between;font-size:14px;font-weight:600}
.c table{width:100%;border-collapse:collapse;table-layout:fixed}.c td{border:1.5px solid var(--red);height:50px;padding:0;text-align:center;font-size:21px}
.c td.e{background:#f6d3d0}.c td button{all:unset;box-sizing:border-box;width:100%;height:100%;display:grid;place-items:center;cursor:pointer}
.c td button:focus-visible{outline:3px solid var(--ink);outline-offset:-3px}
.c td.on button{background:radial-gradient(circle closest-side,var(--sun) 88%,transparent 92%)}
.c td.no button{animation:no .3s}@keyframes no{25%{transform:translateX(-4px)}75%{transform:translateX(4px)}}
.brand{display:flex;align-items:center;gap:.35em;font-size:16px;line-height:1}.brand svg{width:3em;height:3.1em;flex:none}.bn{font-family:Futura,"Avenir Next",system-ui,sans-serif;font-weight:700;font-size:1.25em;white-space:nowrap}.bm span{display:inline-block}.by{font-size:.8em;font-weight:600;margin-top:.35em;white-space:nowrap}.brand.big1{font-size:clamp(17px,2.5vw,40px)}.brand.big1 svg{width:4.4em;height:4.5em}.brand.big1 .bt{display:block;font-size:1.05em}.brand.big1 .bm{display:block;font-size:2em;color:var(--sun)}.brand.big1 .by{margin-top:.5em}
.brand.big1{font-size:19px}.c .brand{font-size:clamp(12.5px,3.8vw,16px);margin:0 4px 6px}.c .bm{color:var(--red)}.row{display:flex;flex-wrap:wrap;gap:12px;align-items:center;justify-content:space-between;margin-bottom:16px}
.sw{display:flex;align-items:center;gap:10px;min-height:44px}.sw input{width:24px;height:24px;accent-color:var(--sun)}
#off{position:fixed;inset:auto 0 0;background:#fff;color:var(--red);font-weight:700;text-align:center;padding:12px}
@media(prefers-reduced-motion:reduce){*{animation:none!important}}
</style></head><body>
<main id="join" hidden><div data-brand="big1"></div><p id="jt">Scrivi il tuo nome, scegli quante cartelle vuoi e sei in gioco.</p>
<form id="f" style="display:grid;gap:20px"><label>Il tuo nome<input id="name" maxlength="18" autocomplete="given-name" required></label>
<div id="jc"><b>Cartelle</b><div class="step"><button type="button" id="jm" aria-label="Una in meno">−</button><b id="jn">1</b><button type="button" id="jp" aria-label="Una in più">+</button></div></div>
<div class="err" id="je" role="alert" hidden></div><button class="go" id="jb">Dammi le cartelle</button></form></main>
<div id="play" hidden><header><div><div class="big" id="n">–</div><div class="info"><b id="t"></b><small id="s"></small><div class="last" id="l"></div></div></div></header>
<main><div id="msg" aria-live="polite"></div>
<div class="row" id="pre"><div class="step"><button id="cm" aria-label="Una cartella in meno">−</button><b id="cn"></b><button id="cp" aria-label="Una cartella in più">+</button></div><button id="re">Cambia cartelle</button></div>
<div class="row" id="opt"><label class="sw"><input type="checkbox" id="auto">Segna i numeri da solo</label></div><div id="cards"></div></main></div>
<div id="off" role="status" hidden>Collegamento perso. Controlla la connessione, riprovo da solo…</div>
<script>
const SM=`L'Italia|L'Italia;'A piccerella|La bambina;'A gatta|La gatta;'O puorco|Il maiale;'A mano|La mano;Chella ca guarda 'nterra|Quella che guarda a terra;'O vasetto|Il vasetto;'A Maronna|La Madonna;'A figliata|La figliata;'E fasule|I fagioli;'E surice|I topolini;'O surdato|Il soldato;Sant'Antonio|Sant'Antonio;'O mbriaco|L'ubriaco;'O guaglione|Il ragazzo;'O culo|Il sedere;'A disgrazia|La disgrazia;'O sanghe|Il sangue;'A resata|La risata;'A festa|La festa;'A femmena annura|La donna nuda;'O pazzo|Il pazzo;'O scemo|Lo sciocco;'E gguardie|Le guardie;Natale|Natale;Nanninella|Annina;'O cantero|Il vaso da notte;'E zizze|Il seno;'O pate d''e criature|Il padre dei bambini;'E palle d''o tenente|Le palle del tenente;'O padrone 'e casa|Il padrone di casa;'O capitone|Il capitone;L'anne 'e Cristo|Gli anni di Cristo;'A capa|La testa;L'aucelluzzo|L'uccellino;'E castagnelle|Le nacchere;'O monaco|Il monaco;'E mmazzate|Le botte;'A funa 'nganna|La corda al collo;'A paposcia|L'ernia;'O curtiello|Il coltello;'O ccafè|Il caffè;'Onna pereta fore 'o barcone|Donna Pereta al balcone;'E ccancelle|Le carceri;'O vino bbuono|Il vino buono;'E denare|I denari;'O muorto|Il morto;'O muorto che parla|Il morto che parla;'O piezzo 'e carne|Il pezzo di carne;'O ppane|Il pane;'O ciardino|Il giardino;'A mamma|La mamma;'O viecchio|Il vecchio;'O cappiello|Il cappello;'A museca|La musica;'A caruta|La caduta;'O scartellato|Il gobbo;'O paccotto|Il pacco;'E pile|I peli;'O lamento|Il lamento;'O cacciatore|Il cacciatore;'O muorto acciso|Il morto ammazzato;'A sposa|La sposa;'A sciammeria|La marsina;'O chianto|Il pianto;'E ddoie zetelle|Le due zitelle;'O totaro int''a chitarra|Il totano nella chitarra;'A zuppa cotta|La zuppa cotta;Sott'e 'ncoppa|Sottosopra;'O palazzo|Il palazzo;L'ommo 'e niente|L'uomo da niente;'A meraviglia|La meraviglia;'O spitale|L'ospedale;'A rotta|La grotta;Pulecenella|Pulcinella;'A funtana|La fontana;'E riavulille|I diavoletti;'A bella figliola|La bella ragazza;'O mariuolo|Il ladro;'A vocca|La bocca;'E sciure|I fiori;'A tavula 'mbandita|La tavola imbandita;'O maletiempo|Il maltempo;'A chiesa|La chiesa;Ll'aneme 'o priatorio|Le anime del purgatorio;'A puteca|La bottega;'E perucchie|I pidocchi;'E casecavalle|I caciocavalli;'A vecchia|La vecchia;'A paura|La paura`.split(';').map(x=>x.replace(/'/g,'’').split('|'));
const $=i=>document.getElementById(i);
function el(tag,cls,txt){const e=document.createElement(tag);if(cls)e.className=cls;if(txt!=null)e.textContent=txt;return e}
async function post(u,b){const r=await fetch(u,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b)});const d=await r.json();if(!r.ok)throw Error(d.error||'Errore');return d}
// Marchio del format: la pallina matta con gli occhi "2 2", perche' nella smorfia il 22 e' 'O pazzo
const LOGO=`<svg viewBox="0 0 120 124" aria-hidden="true"><g stroke="#2a0a0c" stroke-width="3.5" stroke-linejoin="round" stroke-linecap="round"><path d="M29 56C27 34 17 27 7 39C6 18 34 6 50 42Z" fill="#168a55"/><path d="M91 56C93 34 103 27 113 39C114 18 86 6 70 42Z" fill="#e5303a"/><path d="M36 50C40 32 48 20 62 9C66 24 78 34 84 50Z" fill="#fff"/><circle cx="7" cy="42" r="6" fill="#ffc82e"/><circle cx="113" cy="42" r="6" fill="#ffc82e"/><circle cx="62" cy="9" r="6" fill="#ffc82e"/><circle cx="60" cy="80" r="40" fill="#ffc82e"/><path d="M25 60Q60 38 95 60L91 51Q60 31 29 51Z" fill="#fff"/><circle cx="44" cy="74" r="15" fill="#fff"/><circle cx="77" cy="72" r="12" fill="#fff"/><path d="M34 93Q60 104 88 88Q84 113 60 113Q40 113 34 93Z" fill="#7d0b14"/><path d="M58 112C56 102 74 98 77 107C79 113 76 120 69 120C62 120 59 117 58 112Z" fill="#ff7d8a"/></g><g fill="#2a0a0c" font-family="Futura,Avenir Next,system-ui,sans-serif" font-weight="700" text-anchor="middle"><text x="44" y="82" font-size="23" transform="rotate(-14 44 74)">2</text><text x="77" y="78.5" font-size="18" transform="rotate(16 77 72)">2</text></g></svg>`;
function brand(cls){const b=el('div','brand '+(cls||'')),w=el('div'),n=el('div','bn'),m=el('span','bm');b.innerHTML=LOGO;[...'Matto'].forEach((x,i)=>{const s=el('span','',x);s.style.transform='rotate('+[-9,7,-6,9,-8][i]+'deg) translateY('+[0,-6,4,-5,3][i]+'%)';m.append(s)});m.setAttribute('aria-hidden','true');n.setAttribute('role','img');n.setAttribute('aria-label','Il Tombolaio Matto');n.append(el('span','bt','Il Tombolaio '),m);w.append(n,el('div','by','di FrancescoB e Rinox'));b.append(w);return b}
document.querySelectorAll('[data-brand]').forEach(x=>x.replaceWith(brand(x.dataset.brand)));

const store={get(k){try{return localStorage.getItem('tombola-'+k)}catch(e){return null}},set(k,v){try{v==null?localStorage.removeItem('tombola-'+k):localStorage.setItem('tombola-'+k,v)}catch(e){}}};
if('%%ASSIGN%%'){$('jc').hidden=true;$('jt').textContent='Scrivi il tuo nome: le cartelle te le assegna il banco.';$('jb').textContent='Entra'}
const mineQr=/^#g=([\w-]{10,40})$/.exec(location.hash);if(mineQr){store.set('pid',mineQr[1]);history.replaceState(null,'','/')}
let pid=store.get('pid'),es,D,heard=0,marks=new Set,mg='',jn=1,seenWin=null,built='';
$('auto').checked=store.get('auto')==='1';
function showJoin(){D=null;built='';$('play').hidden=true;$('join').hidden=false;$('off').hidden=true;$('name').value=store.get('name')||''}
function open_(){if(es)es.close();if(!pid)return showJoin();heard=Date.now();es=new EventSource('/events?pid='+encodeURIComponent(pid));
 es.onmessage=e=>{heard=Date.now();$('off').hidden=true;const d=JSON.parse(e.data);if(d.wait){$('off').textContent='Aspetto il tabellone…';$('off').hidden=false;return}$('off').textContent='Collegamento perso. Controlla la connessione, riprovo da solo…';if(d.gone){es.close();pid=null;store.set('pid',null);return showJoin()}D=d;draw()};
 es.onerror=()=>{if(D||pid)$('off').hidden=false}}
setInterval(()=>{if(pid&&Date.now()-heard>28000)open_()},4000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden&&pid)open_()});
function step(d){jn=Math.max(1,Math.min(12,jn+d));$('jn').textContent=jn}
$('jm').onclick=()=>step(-1);$('jp').onclick=()=>step(1);
$('f').onsubmit=async e=>{e.preventDefault();$('je').hidden=true;try{const name=$('name').value;const r=await post('/api/join',{name,n:jn});pid=r.pid;store.set('pid',pid);store.set('name',name);open_()}catch(x){$('je').textContent=x instanceof TypeError?'Non raggiungo il tabellone. Controlla la connessione.':x.message;$('je').hidden=false}};
const act=(u,b)=>post(u,{pid,...b}).catch(()=>{});
$('cm').onclick=()=>act('/api/cards',{n:D.want-1});$('cp').onclick=()=>act('/api/cards',{n:D.want+1});$('re').onclick=()=>act('/api/reroll');
$('auto').onchange=()=>{store.set('auto',$('auto').checked?'1':'0');draw()};
function saveMarks(){store.set('marks',mg+':'+[...marks].join(','))}
function draw(){
 $('join').hidden=true;$('play').hidden=false;
 if(mg!==D.game){mg=D.game;seenWin=null;const m=(store.get('marks')||'').split(':');marks=new Set(m[0]===mg&&m[1]?m[1].split(',').map(Number):[])}
 const out=new Set(D.drawn),last=D.drawn.at?D.drawn[D.drawn.length-1]:D.drawn[D.drawn.length-1],on=!!last,done=D.stage>=D.prizes.length,p=D.prizes[D.stage];
 if($('auto').checked){D.drawn.forEach(n=>marks.add(n));saveMarks()}
 $('n').textContent=last||'–';
 $('t').textContent=done?'Partita finita':on?'Si gioca per: '+p.name:'Ciao '+D.name+'!';
 $('s').textContent=done?'Aspetta la prossima partita':on?(p.what?'In palio: '+p.what:D.smorfia?SM[last-1][0]:''):(D.banco?'Gioca anche il tabellone. ':'')+'Aspettiamo che inizi la partita';
 $('l').replaceChildren(...D.drawn.slice(-6,-1).reverse().map(n=>el('span','',n)));
 $('pre').hidden=on||(D.assign&&!D.cards.length);$('cm').parentNode.hidden=$('re').hidden=D.assign;$('cn').textContent=D.cards.length;$('cm').disabled=D.want<2;$('cp').disabled=D.want>=D.max;$('opt').hidden=!D.cards.length;
 const box=$('msg');box.replaceChildren();const w=D.wins[D.wins.length-1];
 if(!D.cards.length)box.append(el('div','msg',!on?'Sei dentro! Chiedi al banco le tue cartelle: appariranno qui da sole.':'La partita è già iniziata: '+(D.want>1?'avrai le tue '+D.want+' cartelle alla prossima.':D.want?'avrai la tua cartella alla prossima.':'chiedi al banco le cartelle per la prossima.')));
 if(w&&(D.alert||done)){const me=w.who.filter(x=>x.me),nm=D.prizes[w.stage].name;
  if(me.length){const m=el('div','msg win');m.append(el('strong','',nm+'!'),el('span','','Hai vinto con la cartella n. '+me.map(x=>x.card).join(', ')+(w.what?'. Premio: '+w.what:'')+'. Fatti sentire!'+(w.who.length>me.length?' Il premio è diviso con altri.':'')));box.append(m)}
  else box.append(el('div','msg',nm+' per '+[...new Set(w.who.map(x=>x.card==='C'?'una cartella di carta':x.card[0]==='T'?'il tabellone':x.name))].join(', ')+'.'));
  const k=D.wins.length;if(seenWin!==null&&seenWin!==k){scrollTo({top:0,behavior:'smooth'});if(me.length&&navigator.vibrate)navigator.vibrate([200,100,200,100,400])}}
 seenWin=D.wins.length;
 const key=D.game+D.cards.map(c=>c.id+c.g).join();
 if(key!==built){built=key;$('cards').replaceChildren(...D.cards.map(c=>{const d=el('section','c');d.dataset.id=c.id;const h=el('p');h.append(el('span','','Cartella n. '+c.id),el('span','k'));const t=el('table');c.g.forEach(r=>{const tr=t.insertRow();r.forEach(n=>{const td=tr.insertCell();if(!n){td.className='e';return}td.dataset.n=n;const b=el('button','',n);b.onclick=()=>tap(n,td);td.append(b)})});d.append(brand(),h,t);return d}))}
 const mine=new Set(D.wins.flatMap(x=>x.who.filter(y=>y.me).map(y=>y.card)));
 document.querySelectorAll('.c').forEach(c=>{c.classList.toggle('won',mine.has(c.dataset.id));let k=0;c.querySelectorAll('td[data-n]').forEach(td=>{const m=marks.has(+td.dataset.n)&&out.has(+td.dataset.n);td.classList.toggle('on',m);td.firstChild.setAttribute('aria-pressed',m);k+=m});c.querySelector('.k').textContent=k+' su 15'})
}
function tap(n,td){if(!D.drawn.includes(n)){td.classList.remove('no');void td.offsetWidth;td.classList.add('no');return}if($('auto').checked)return;marks.has(n)?marks.delete(n):marks.add(n);saveMarks();draw()}
const awake=()=>{if(!document.hidden&&navigator.wakeLock)navigator.wakeLock.request('screen').catch(()=>{})};document.addEventListener('visibilitychange',awake);document.addEventListener('click',awake,{once:true});awake();
open_();
</script></body></html>
'''

LOGIN = r'''<!DOCTYPE html><html lang="it"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Tabellone della tombola</title><style>body{margin:0;min-height:100vh;display:grid;place-content:center;background:#b5121b;color:#fff;font:18px/1.4 "Avenir Next",system-ui,sans-serif}form{display:grid;gap:14px;width:min(86vw,360px)}h1{margin:0;font:700 40px/1 Futura,"Avenir Next",sans-serif}label{display:grid;gap:6px;font-weight:600}input,button{font:inherit;height:52px;border:0;border-radius:12px;padding:0 14px}button{background:#ffc82e;color:#2a0a0c;font-weight:700}#e{font-weight:700}</style></head><body><form id="f"><h1>Tabellone</h1><label>Password del tabellone<input id="p" type="password" autocomplete="current-password" required></label><button>Entra</button><div id="e" role="alert"></div></form><script>
document.getElementById('f').onsubmit=async e=>{e.preventDefault();const o=document.getElementById('e');try{const r=await fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password:document.getElementById('p').value})});if(r.ok)location.reload();else o.textContent=(await r.json()).error}catch(x){o.textContent='Connessione assente. Riprova.'}}
</script></body></html>'''

HOST = r'''<!DOCTYPE html><html lang="it"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Il Tombolaio Matto – Tabellone</title><link rel="icon" href="data:image/svg+xml,%3Csvg%20xmlns%3D%22http%3A//www.w3.org/2000/svg%22%20viewBox%3D%220%200%20120%20124%22%20aria-hidden%3D%22true%22%3E%3Cg%20stroke%3D%22%232a0a0c%22%20stroke-width%3D%223.5%22%20stroke-linejoin%3D%22round%22%20stroke-linecap%3D%22round%22%3E%3Cpath%20d%3D%22M29%2056C27%2034%2017%2027%207%2039C6%2018%2034%206%2050%2042Z%22%20fill%3D%22%23168a55%22/%3E%3Cpath%20d%3D%22M91%2056C93%2034%20103%2027%20113%2039C114%2018%2086%206%2070%2042Z%22%20fill%3D%22%23e5303a%22/%3E%3Cpath%20d%3D%22M36%2050C40%2032%2048%2020%2062%209C66%2024%2078%2034%2084%2050Z%22%20fill%3D%22%23fff%22/%3E%3Ccircle%20cx%3D%227%22%20cy%3D%2242%22%20r%3D%226%22%20fill%3D%22%23ffc82e%22/%3E%3Ccircle%20cx%3D%22113%22%20cy%3D%2242%22%20r%3D%226%22%20fill%3D%22%23ffc82e%22/%3E%3Ccircle%20cx%3D%2262%22%20cy%3D%229%22%20r%3D%226%22%20fill%3D%22%23ffc82e%22/%3E%3Ccircle%20cx%3D%2260%22%20cy%3D%2280%22%20r%3D%2240%22%20fill%3D%22%23ffc82e%22/%3E%3Cpath%20d%3D%22M25%2060Q60%2038%2095%2060L91%2051Q60%2031%2029%2051Z%22%20fill%3D%22%23fff%22/%3E%3Ccircle%20cx%3D%2244%22%20cy%3D%2274%22%20r%3D%2215%22%20fill%3D%22%23fff%22/%3E%3Ccircle%20cx%3D%2277%22%20cy%3D%2272%22%20r%3D%2212%22%20fill%3D%22%23fff%22/%3E%3Cpath%20d%3D%22M34%2093Q60%20104%2088%2088Q84%20113%2060%20113Q40%20113%2034%2093Z%22%20fill%3D%22%237d0b14%22/%3E%3Cpath%20d%3D%22M58%20112C56%20102%2074%2098%2077%20107C79%20113%2076%20120%2069%20120C62%20120%2059%20117%2058%20112Z%22%20fill%3D%22%23ff7d8a%22/%3E%3C/g%3E%3Cg%20fill%3D%22%232a0a0c%22%20font-family%3D%22Futura%2CAvenir%20Next%2Csystem-ui%2Csans-serif%22%20font-weight%3D%22700%22%20text-anchor%3D%22middle%22%3E%3Ctext%20x%3D%2244%22%20y%3D%2282%22%20font-size%3D%2223%22%20transform%3D%22rotate%28-14%2044%2074%29%22%3E2%3C/text%3E%3Ctext%20x%3D%2277%22%20y%3D%2278.5%22%20font-size%3D%2218%22%20transform%3D%22rotate%2816%2077%2072%29%22%3E2%3C/text%3E%3C/g%3E%3C/svg%3E">
<style>
:root{--red:#b5121b;--dark:#5e070d;--sun:#ffc82e;--ink:#2a0a0c;color-scheme:light}
*{box-sizing:border-box;min-width:0}[hidden]{display:none!important}
body{margin:0;height:100vh;background:var(--red);color:#fff;font:17px/1.4 "Avenir Next",Avenir,system-ui,sans-serif;overflow:hidden}
h1,h2,.f{font-family:Futura,"Avenir Next",system-ui,sans-serif;font-weight:700;margin:0;line-height:1.05}
button,input{font:inherit}button{cursor:pointer;min-height:44px;border:0;border-radius:10px;padding:0 16px;font-weight:700;background:var(--red);color:#fff}
button.go{background:var(--sun);color:var(--ink)}button:disabled{opacity:.4;cursor:default}:focus-visible{outline:3px solid #fff;outline-offset:2px}
input:not([type=checkbox]){height:42px;border:0;border-radius:8px;padding:0 12px;width:100%;color:var(--ink);background:#fff}input[type=checkbox]{width:20px;height:20px;accent-color:var(--sun)}
#app{display:grid;grid-template-columns:minmax(0,1fr) 370px;height:100%}
#left{padding:2.4vh 2vw;height:100vh;overflow:auto}
aside{background:var(--dark);padding:18px;display:flex;flex-direction:column;gap:14px;height:100vh;overflow:auto}
#board{height:86vh;display:grid;grid-template-columns:repeat(5,1fr) 14px repeat(5,1fr);grid-template-rows:repeat(3,1fr) 10px repeat(3,1fr) 10px repeat(3,1fr);gap:6px}
#board div{display:grid;place-items:center;border-radius:10px;background:#cf2a33;color:#f9b9b5;font:700 min(4.9vh,3.6vw)/1 Futura,"Avenir Next",sans-serif}
#board .on{background:#fff;color:var(--ink)}#board .last{background:var(--sun);color:var(--ink)}
#lobby h1{font-size:clamp(40px,5vw,72px)}#lobby>p{font-size:22px;margin:.4em 0 1em;max-width:34em}
.brand{display:flex;align-items:center;gap:.35em;font-size:16px;line-height:1}.brand svg{width:3em;height:3.1em;flex:none}.bn{font-family:Futura,"Avenir Next",system-ui,sans-serif;font-weight:700;font-size:1.25em;white-space:nowrap}.bm span{display:inline-block}.by{font-size:.8em;font-weight:600;margin-top:.35em;white-space:nowrap}.brand.big1{font-size:clamp(17px,min(3.3vw,5.2vh),54px)}.brand.big1 svg{width:4.4em;height:4.5em}.brand.big1 .bt{display:block;font-size:1.05em}.brand.big1 .bm{display:block;font-size:2em;color:var(--sun)}.brand.big1 .by{margin-top:.5em}
.brand.strip{height:9vh;margin-top:-1.2vh;font-size:min(2.8vh,2.4vw)}.qrs{display:flex;gap:28px;flex-wrap:wrap}.q{width:min(430px,31vw,48vh)}.q h2{font-size:24px;margin-bottom:10px}.q .b{background:#fff;border-radius:14px;padding:8px;line-height:0}.q svg{width:100%;height:auto}.q p{margin:8px 0 0;font-weight:600;overflow-wrap:anywhere}
#last{text-align:center}#num{font-size:150px;background:var(--sun);color:var(--ink);border-radius:50%;width:220px;height:220px;display:grid;place-items:center;margin:0 auto 8px;letter-spacing:-.03em}
#sm{font-size:22px;font-weight:700;line-height:1.2}#it{opacity:.9}#prev{display:flex;gap:8px;justify-content:center;margin-top:8px}#prev span{background:var(--red);border-radius:20px;min-width:42px;font-weight:700;font-size:19px;padding:3px 8px}
#draw{min-height:72px;font-size:24px;flex:none}.r{display:flex;gap:10px;align-items:center;flex-wrap:wrap}.r>button{flex:1}
.pz{list-style:none;margin:0;padding:0}.pz li{display:flex;gap:10px;padding:5px 10px;border-radius:8px}.pz .now{background:var(--sun);color:var(--ink);font-weight:700}.pz .done{opacity:.75}.pz span:first-child{flex:none}.pz span:last-child{margin-left:auto;text-align:right}
details{border-top:1px solid #8d2a30;padding-top:10px}summary{cursor:pointer;font-weight:700;min-height:32px}form{display:grid;gap:10px;margin-top:8px}label{display:grid;gap:3px;font-size:15px}#vb{display:grid;gap:12px;margin-top:8px}select{font:inherit;font-size:16px;height:44px;border:0;border-radius:8px;padding:0 10px;width:100%;color:var(--ink);background:#fff}input[type=range]{padding:0!important;background:none!important;accent-color:var(--sun)}label.k{display:flex;gap:10px;align-items:center}
#pl{list-style:none;margin:8px 0;padding:0}#pl li{display:flex;align-items:center;gap:6px;padding:3px 0}#pl .nm{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}#pl .x{opacity:.6}#pl button{min-height:34px;padding:0 11px}#pl b{min-width:1.4em;text-align:center}
#win{position:fixed;inset:0;background:var(--sun);color:var(--ink);display:grid;place-content:center;justify-items:center;gap:18px;text-align:center;padding:4vh 4vw;overflow:auto;z-index:5}
#win h1{font-size:min(20vh,15vw)}#wn{font-size:32px;font-weight:700}#wc{display:flex;gap:18px;flex-wrap:wrap;justify-content:center}
#wc table{border-collapse:collapse;background:#fff}#wc caption{font-weight:700;padding:8px;background:#fff}#wc caption .brand{justify-content:center;margin-bottom:6px;font-size:14px}#wc td{border:2px solid var(--red);width:46px;height:46px;font:700 21px Futura,sans-serif}#wc td.e{background:#f6d3d0}#wc td.on{background:var(--ink);color:#fff}
#win button{background:var(--red);color:#fff;font-size:22px;min-height:60px;padding:0 36px}
.er{background:#fff;color:var(--red);font-weight:700;border-radius:8px;padding:8px 12px;width:100%;text-align:left}#ko,#kz,#km{margin:4px 6px 4px 0}#pl .nm small{display:block;font-weight:400;font-size:13px;overflow:hidden;text-overflow:ellipsis}
#ad{display:grid;grid-template-columns:minmax(0,1fr) auto}#an,#az{grid-column:1}#ad #ac,#ad button{width:112px!important}#ad .er{grid-column:1/-1}#pl .nm{line-height:1.25}#pa{width:min(420px,88vw);display:grid;gap:12px;align-content:start}#pf input{flex:1}#pf button{flex:none}#pc{display:flex;flex-wrap:wrap;gap:8px;justify-content:center}#pc button{min-height:40px;padding:0 12px}#pc button.sure{background:#fff;color:var(--red)}#pv table{width:100%;table-layout:fixed;border-collapse:collapse;background:#fff;color:var(--ink)}#pv td{border:1.5px solid var(--red);height:34px;font-weight:700}#pv td.e{background:#f6d3d0}#pv p{margin:0 0 6px;font-weight:600}
@media(min-width:901px){#pq:not([hidden]){grid-template-columns:auto auto;column-gap:48px}#pq h2,#pq>button{grid-column:1/-1}}
#pq{position:fixed;inset:0;z-index:6;background:var(--dark);display:grid;place-content:center;justify-items:center;gap:18px;text-align:center;padding:16px;overflow:auto}#pq .q{width:min(420px,84vw)}#pl .nm{background:none;text-align:left;padding:0 4px!important;font-weight:600;text-decoration:none}#pl .z b{color:var(--sun)}#pl .z .nm{color:var(--sun)}
#off{position:fixed;inset:0 0 auto;background:#fff;color:var(--red);font-weight:700;text-align:center;padding:12px;z-index:9}
@media(max-width:900px){body{overflow:auto;height:auto}#app{display:flex;flex-direction:column;height:auto;gap:12px;padding:12px;background:var(--dark);min-height:100vh}.brand.strip{height:auto;font-size:15px;margin-bottom:12px}.brand.big1{font-size:20px}#wc .brand{font-size:12px}#left{height:auto;overflow:visible;padding:16px 12px;background:var(--red);margin:0 -12px;order:-1}#app.on #left{order:3}aside{display:contents}#last{order:0;display:grid;grid-template-columns:auto 1fr;column-gap:14px;text-align:left;align-items:center}#num{grid-row:1/4;width:96px!important;height:96px!important;font-size:52px!important;margin:0}#prev{justify-content:start;margin-top:4px}#draw{order:1}#draw+.r{order:2}#cc{order:2}#spd,#pz,details,#new,aside>.r:last-child{order:4}#board{height:auto;grid-template-columns:repeat(5,1fr) 6px repeat(5,1fr);grid-template-rows:none;gap:4px}#board div{aspect-ratio:1;border-radius:7px;font-size:17px}#lobby h1{font-size:40px}#lobby>p{font-size:18px}.q{width:100%;max-width:420px}#win h1{font-size:19vw}#wn{font-size:24px}#wc td{width:9vw;height:9vw;max-width:46px;max-height:46px;font-size:16px}#last[hidden]{display:none}#cfg input:not([type=checkbox]),#sec{font-size:16px}}
@media(min-width:901px) and (max-height:820px){#num{width:150px;height:150px;font-size:100px}}
</style></head><body><div id="app"><div id="left">
<section id="lobby" hidden><div data-brand="big1"></div><p>Inquadra il codice con la fotocamera: le cartelle arrivano sul telefono.</p>
<div class="qrs"><div class="q" id="qw" hidden><h2>1. Entra nel Wi‑Fi</h2><div class="b"></div><p></p></div><div class="q" id="qg"><h2></h2><div class="b"></div><p></p></div></div></section>
<div id="gb" hidden><div data-brand="strip"></div></div><div id="board" hidden></div></div>
<aside><div id="last" hidden><div id="num" class="f"></div><div id="sm"></div><div id="it"></div><div id="prev"></div></div>
<button class="go" id="draw"></button>
<div class="r"><button id="auto"></button><button id="voice"></button></div>
<button id="cc" hidden></button>
<label class="k" id="spd">Un numero ogni<input id="sec" type="number" min="3" max="60" value="8" style="width:76px">secondi</label>
<ul class="pz" id="pz"></ul>
<details id="dp" open><summary id="ps"></summary><form id="ad" class="r"><input id="an" maxlength="18" placeholder="Nome giocatore" aria-label="Nome giocatore" autocomplete="off" required style="flex:1"><input id="ac" type="number" min="0" max="24" value="1" aria-label="Quante cartelle" style="width:70px"><input id="az" inputmode="numeric" autocomplete="off" maxlength="80" placeholder="Numeri, es. 7, 12" aria-label="Numeri delle cartelle scelte, facoltativo" style="flex:1"><button class="go" style="flex:none">Aggiungi</button><div id="ae" class="er" role="alert" hidden></div></form><ul id="pl"></ul><button id="ko" hidden>Togli chi non è collegato</button><button id="kz" hidden>Azzera le cartelle di tutti</button><button id="km" hidden>Mischia le cartelle di tutti</button></details>
<details><summary>Voce</summary><div id="vb"><label>Personaggio<select id="vc"></select></label><label>Voce di base<select id="vs"></select></label><label>Velocità<input id="vr" type="range" min="0.6" max="1.3" step="0.05"></label><label class="k"><input id="vm" type="checkbox">Leggi anche la smorfia</label><label class="k"><input id="vj" type="checkbox">Battute ogni tanto</label><button id="vt" class="go">Prova la voce</button></div></details>
<details><summary>Premi e impostazioni</summary><form id="cfg"></form></details>
<div class="r"><button id="new">Nuova partita</button><button id="full">Schermo intero</button></div></aside></div>
<div id="win" hidden><h1></h1><div id="wn"></div><div id="wc"></div><div class="r"><button id="ok">Continua</button><button id="uc" hidden>Annulla</button></div></div>
<div id="pq" role="dialog" aria-modal="true" aria-labelledby="pn" hidden><h2 id="pn"></h2><section id="pa"><div id="pc"></div><form id="pf" class="r"><input id="px" inputmode="numeric" autocomplete="off" maxlength="80" placeholder="Numero cartella, es. 12" aria-label="Numero della cartella da assegnare"><button class="go">Assegna</button></form><div id="pe" class="er" role="alert" hidden></div><div id="pv"></div></section><div class="q"><div class="b"></div><p>Codice personale: apre le cartelle di questo giocatore.</p></div><button id="pk">Chiudi</button></div>
<div id="off" role="alert" hidden>Collegamento con il programma perso. Riprovo da solo: la partita riprende da qui.</div>
<script>
//---------------------------------------------------------------------
//
// QR Code Generator for JavaScript
//
// Copyright (c) 2009 Kazuhiko Arase
//
// URL: http://www.d-project.com/
//
// Licensed under the MIT license:
//  http://www.opensource.org/licenses/mit-license.php
//
// The word 'QR Code' is registered trademark of
// DENSO WAVE INCORPORATED
//  http://www.denso-wave.com/qrcode/faqpatent-e.html
//
//---------------------------------------------------------------------

var qrcode = function() {

  //---------------------------------------------------------------------
  // qrcode
  //---------------------------------------------------------------------

  /**
   * qrcode
   * @param typeNumber 1 to 40
   * @param errorCorrectionLevel 'L','M','Q','H'
   */
  var qrcode = function(typeNumber, errorCorrectionLevel) {

    var PAD0 = 0xEC;
    var PAD1 = 0x11;

    var _typeNumber = typeNumber;
    var _errorCorrectionLevel = QRErrorCorrectionLevel[errorCorrectionLevel];
    var _modules = null;
    var _moduleCount = 0;
    var _dataCache = null;
    var _dataList = [];

    var _this = {};

    var makeImpl = function(test, maskPattern) {

      _moduleCount = _typeNumber * 4 + 17;
      _modules = function(moduleCount) {
        var modules = new Array(moduleCount);
        for (var row = 0; row < moduleCount; row += 1) {
          modules[row] = new Array(moduleCount);
          for (var col = 0; col < moduleCount; col += 1) {
            modules[row][col] = null;
          }
        }
        return modules;
      }(_moduleCount);

      setupPositionProbePattern(0, 0);
      setupPositionProbePattern(_moduleCount - 7, 0);
      setupPositionProbePattern(0, _moduleCount - 7);
      setupPositionAdjustPattern();
      setupTimingPattern();
      setupTypeInfo(test, maskPattern);

      if (_typeNumber >= 7) {
        setupTypeNumber(test);
      }

      if (_dataCache == null) {
        _dataCache = createData(_typeNumber, _errorCorrectionLevel, _dataList);
      }

      mapData(_dataCache, maskPattern);
    };

    var setupPositionProbePattern = function(row, col) {

      for (var r = -1; r <= 7; r += 1) {

        if (row + r <= -1 || _moduleCount <= row + r) continue;

        for (var c = -1; c <= 7; c += 1) {

          if (col + c <= -1 || _moduleCount <= col + c) continue;

          if ( (0 <= r && r <= 6 && (c == 0 || c == 6) )
              || (0 <= c && c <= 6 && (r == 0 || r == 6) )
              || (2 <= r && r <= 4 && 2 <= c && c <= 4) ) {
            _modules[row + r][col + c] = true;
          } else {
            _modules[row + r][col + c] = false;
          }
        }
      }
    };

    var getBestMaskPattern = function() {

      var minLostPoint = 0;
      var pattern = 0;

      for (var i = 0; i < 8; i += 1) {

        makeImpl(true, i);

        var lostPoint = QRUtil.getLostPoint(_this);

        if (i == 0 || minLostPoint > lostPoint) {
          minLostPoint = lostPoint;
          pattern = i;
        }
      }

      return pattern;
    };

    var setupTimingPattern = function() {

      for (var r = 8; r < _moduleCount - 8; r += 1) {
        if (_modules[r][6] != null) {
          continue;
        }
        _modules[r][6] = (r % 2 == 0);
      }

      for (var c = 8; c < _moduleCount - 8; c += 1) {
        if (_modules[6][c] != null) {
          continue;
        }
        _modules[6][c] = (c % 2 == 0);
      }
    };

    var setupPositionAdjustPattern = function() {

      var pos = QRUtil.getPatternPosition(_typeNumber);

      for (var i = 0; i < pos.length; i += 1) {

        for (var j = 0; j < pos.length; j += 1) {

          var row = pos[i];
          var col = pos[j];

          if (_modules[row][col] != null) {
            continue;
          }

          for (var r = -2; r <= 2; r += 1) {

            for (var c = -2; c <= 2; c += 1) {

              if (r == -2 || r == 2 || c == -2 || c == 2
                  || (r == 0 && c == 0) ) {
                _modules[row + r][col + c] = true;
              } else {
                _modules[row + r][col + c] = false;
              }
            }
          }
        }
      }
    };

    var setupTypeNumber = function(test) {

      var bits = QRUtil.getBCHTypeNumber(_typeNumber);

      for (var i = 0; i < 18; i += 1) {
        var mod = (!test && ( (bits >> i) & 1) == 1);
        _modules[Math.floor(i / 3)][i % 3 + _moduleCount - 8 - 3] = mod;
      }

      for (var i = 0; i < 18; i += 1) {
        var mod = (!test && ( (bits >> i) & 1) == 1);
        _modules[i % 3 + _moduleCount - 8 - 3][Math.floor(i / 3)] = mod;
      }
    };

    var setupTypeInfo = function(test, maskPattern) {

      var data = (_errorCorrectionLevel << 3) | maskPattern;
      var bits = QRUtil.getBCHTypeInfo(data);

      // vertical
      for (var i = 0; i < 15; i += 1) {

        var mod = (!test && ( (bits >> i) & 1) == 1);

        if (i < 6) {
          _modules[i][8] = mod;
        } else if (i < 8) {
          _modules[i + 1][8] = mod;
        } else {
          _modules[_moduleCount - 15 + i][8] = mod;
        }
      }

      // horizontal
      for (var i = 0; i < 15; i += 1) {

        var mod = (!test && ( (bits >> i) & 1) == 1);

        if (i < 8) {
          _modules[8][_moduleCount - i - 1] = mod;
        } else if (i < 9) {
          _modules[8][15 - i - 1 + 1] = mod;
        } else {
          _modules[8][15 - i - 1] = mod;
        }
      }

      // fixed module
      _modules[_moduleCount - 8][8] = (!test);
    };

    var mapData = function(data, maskPattern) {

      var inc = -1;
      var row = _moduleCount - 1;
      var bitIndex = 7;
      var byteIndex = 0;
      var maskFunc = QRUtil.getMaskFunction(maskPattern);

      for (var col = _moduleCount - 1; col > 0; col -= 2) {

        if (col == 6) col -= 1;

        while (true) {

          for (var c = 0; c < 2; c += 1) {

            if (_modules[row][col - c] == null) {

              var dark = false;

              if (byteIndex < data.length) {
                dark = ( ( (data[byteIndex] >>> bitIndex) & 1) == 1);
              }

              var mask = maskFunc(row, col - c);

              if (mask) {
                dark = !dark;
              }

              _modules[row][col - c] = dark;
              bitIndex -= 1;

              if (bitIndex == -1) {
                byteIndex += 1;
                bitIndex = 7;
              }
            }
          }

          row += inc;

          if (row < 0 || _moduleCount <= row) {
            row -= inc;
            inc = -inc;
            break;
          }
        }
      }
    };

    var createBytes = function(buffer, rsBlocks) {

      var offset = 0;

      var maxDcCount = 0;
      var maxEcCount = 0;

      var dcdata = new Array(rsBlocks.length);
      var ecdata = new Array(rsBlocks.length);

      for (var r = 0; r < rsBlocks.length; r += 1) {

        var dcCount = rsBlocks[r].dataCount;
        var ecCount = rsBlocks[r].totalCount - dcCount;

        maxDcCount = Math.max(maxDcCount, dcCount);
        maxEcCount = Math.max(maxEcCount, ecCount);

        dcdata[r] = new Array(dcCount);

        for (var i = 0; i < dcdata[r].length; i += 1) {
          dcdata[r][i] = 0xff & buffer.getBuffer()[i + offset];
        }
        offset += dcCount;

        var rsPoly = QRUtil.getErrorCorrectPolynomial(ecCount);
        var rawPoly = qrPolynomial(dcdata[r], rsPoly.getLength() - 1);

        var modPoly = rawPoly.mod(rsPoly);
        ecdata[r] = new Array(rsPoly.getLength() - 1);
        for (var i = 0; i < ecdata[r].length; i += 1) {
          var modIndex = i + modPoly.getLength() - ecdata[r].length;
          ecdata[r][i] = (modIndex >= 0)? modPoly.getAt(modIndex) : 0;
        }
      }

      var totalCodeCount = 0;
      for (var i = 0; i < rsBlocks.length; i += 1) {
        totalCodeCount += rsBlocks[i].totalCount;
      }

      var data = new Array(totalCodeCount);
      var index = 0;

      for (var i = 0; i < maxDcCount; i += 1) {
        for (var r = 0; r < rsBlocks.length; r += 1) {
          if (i < dcdata[r].length) {
            data[index] = dcdata[r][i];
            index += 1;
          }
        }
      }

      for (var i = 0; i < maxEcCount; i += 1) {
        for (var r = 0; r < rsBlocks.length; r += 1) {
          if (i < ecdata[r].length) {
            data[index] = ecdata[r][i];
            index += 1;
          }
        }
      }

      return data;
    };

    var createData = function(typeNumber, errorCorrectionLevel, dataList) {

      var rsBlocks = QRRSBlock.getRSBlocks(typeNumber, errorCorrectionLevel);

      var buffer = qrBitBuffer();

      for (var i = 0; i < dataList.length; i += 1) {
        var data = dataList[i];
        buffer.put(data.getMode(), 4);
        buffer.put(data.getLength(), QRUtil.getLengthInBits(data.getMode(), typeNumber) );
        data.write(buffer);
      }

      // calc num max data.
      var totalDataCount = 0;
      for (var i = 0; i < rsBlocks.length; i += 1) {
        totalDataCount += rsBlocks[i].dataCount;
      }

      if (buffer.getLengthInBits() > totalDataCount * 8) {
        throw 'code length overflow. ('
          + buffer.getLengthInBits()
          + '>'
          + totalDataCount * 8
          + ')';
      }

      // end code
      if (buffer.getLengthInBits() + 4 <= totalDataCount * 8) {
        buffer.put(0, 4);
      }

      // padding
      while (buffer.getLengthInBits() % 8 != 0) {
        buffer.putBit(false);
      }

      // padding
      while (true) {

        if (buffer.getLengthInBits() >= totalDataCount * 8) {
          break;
        }
        buffer.put(PAD0, 8);

        if (buffer.getLengthInBits() >= totalDataCount * 8) {
          break;
        }
        buffer.put(PAD1, 8);
      }

      return createBytes(buffer, rsBlocks);
    };

    _this.addData = function(data, mode) {

      mode = mode || 'Byte';

      var newData = null;

      switch(mode) {
      case 'Numeric' :
        newData = qrNumber(data);
        break;
      case 'Alphanumeric' :
        newData = qrAlphaNum(data);
        break;
      case 'Byte' :
        newData = qr8BitByte(data);
        break;
      case 'Kanji' :
        newData = qrKanji(data);
        break;
      default :
        throw 'mode:' + mode;
      }

      _dataList.push(newData);
      _dataCache = null;
    };

    _this.isDark = function(row, col) {
      if (row < 0 || _moduleCount <= row || col < 0 || _moduleCount <= col) {
        throw row + ',' + col;
      }
      return _modules[row][col];
    };

    _this.getModuleCount = function() {
      return _moduleCount;
    };

    _this.make = function() {
      if (_typeNumber < 1) {
        var typeNumber = 1;

        for (; typeNumber < 40; typeNumber++) {
          var rsBlocks = QRRSBlock.getRSBlocks(typeNumber, _errorCorrectionLevel);
          var buffer = qrBitBuffer();

          for (var i = 0; i < _dataList.length; i++) {
            var data = _dataList[i];
            buffer.put(data.getMode(), 4);
            buffer.put(data.getLength(), QRUtil.getLengthInBits(data.getMode(), typeNumber) );
            data.write(buffer);
          }

          var totalDataCount = 0;
          for (var i = 0; i < rsBlocks.length; i++) {
            totalDataCount += rsBlocks[i].dataCount;
          }

          if (buffer.getLengthInBits() <= totalDataCount * 8) {
            break;
          }
        }

        _typeNumber = typeNumber;
      }

      makeImpl(false, getBestMaskPattern() );
    };

    _this.createTableTag = function(cellSize, margin) {

      cellSize = cellSize || 2;
      margin = (typeof margin == 'undefined')? cellSize * 4 : margin;

      var qrHtml = '';

      qrHtml += '<table style="';
      qrHtml += ' border-width: 0px; border-style: none;';
      qrHtml += ' border-collapse: collapse;';
      qrHtml += ' padding: 0px; margin: ' + margin + 'px;';
      qrHtml += '">';
      qrHtml += '<tbody>';

      for (var r = 0; r < _this.getModuleCount(); r += 1) {

        qrHtml += '<tr>';

        for (var c = 0; c < _this.getModuleCount(); c += 1) {
          qrHtml += '<td style="';
          qrHtml += ' border-width: 0px; border-style: none;';
          qrHtml += ' border-collapse: collapse;';
          qrHtml += ' padding: 0px; margin: 0px;';
          qrHtml += ' width: ' + cellSize + 'px;';
          qrHtml += ' height: ' + cellSize + 'px;';
          qrHtml += ' background-color: ';
          qrHtml += _this.isDark(r, c)? '#000000' : '#ffffff';
          qrHtml += ';';
          qrHtml += '"/>';
        }

        qrHtml += '</tr>';
      }

      qrHtml += '</tbody>';
      qrHtml += '</table>';

      return qrHtml;
    };

    _this.createSvgTag = function(cellSize, margin, alt, title) {

      var opts = {};
      if (typeof arguments[0] == 'object') {
        // Called by options.
        opts = arguments[0];
        // overwrite cellSize and margin.
        cellSize = opts.cellSize;
        margin = opts.margin;
        alt = opts.alt;
        title = opts.title;
      }

      cellSize = cellSize || 2;
      margin = (typeof margin == 'undefined')? cellSize * 4 : margin;

      // Compose alt property surrogate
      alt = (typeof alt === 'string') ? {text: alt} : alt || {};
      alt.text = alt.text || null;
      alt.id = (alt.text) ? alt.id || 'qrcode-description' : null;

      // Compose title property surrogate
      title = (typeof title === 'string') ? {text: title} : title || {};
      title.text = title.text || null;
      title.id = (title.text) ? title.id || 'qrcode-title' : null;

      var size = _this.getModuleCount() * cellSize + margin * 2;
      var c, mc, r, mr, qrSvg='', rect;

      rect = 'l' + cellSize + ',0 0,' + cellSize +
        ' -' + cellSize + ',0 0,-' + cellSize + 'z ';

      qrSvg += '<svg version="1.1" xmlns="http://www.w3.org/2000/svg"';
      qrSvg += !opts.scalable ? ' width="' + size + 'px" height="' + size + 'px"' : '';
      qrSvg += ' viewBox="0 0 ' + size + ' ' + size + '" ';
      qrSvg += ' preserveAspectRatio="xMinYMin meet"';
      qrSvg += (title.text || alt.text) ? ' role="img" aria-labelledby="' +
          escapeXml([title.id, alt.id].join(' ').trim() ) + '"' : '';
      qrSvg += '>';
      qrSvg += (title.text) ? '<title id="' + escapeXml(title.id) + '">' +
          escapeXml(title.text) + '</title>' : '';
      qrSvg += (alt.text) ? '<description id="' + escapeXml(alt.id) + '">' +
          escapeXml(alt.text) + '</description>' : '';
      qrSvg += '<rect width="100%" height="100%" fill="white" cx="0" cy="0"/>';
      qrSvg += '<path d="';

      for (r = 0; r < _this.getModuleCount(); r += 1) {
        mr = r * cellSize + margin;
        for (c = 0; c < _this.getModuleCount(); c += 1) {
          if (_this.isDark(r, c) ) {
            mc = c*cellSize+margin;
            qrSvg += 'M' + mc + ',' + mr + rect;
          }
        }
      }

      qrSvg += '" stroke="transparent" fill="black"/>';
      qrSvg += '</svg>';

      return qrSvg;
    };

    _this.createDataURL = function(cellSize, margin) {

      cellSize = cellSize || 2;
      margin = (typeof margin == 'undefined')? cellSize * 4 : margin;

      var size = _this.getModuleCount() * cellSize + margin * 2;
      var min = margin;
      var max = size - margin;

      return createDataURL(size, size, function(x, y) {
        if (min <= x && x < max && min <= y && y < max) {
          var c = Math.floor( (x - min) / cellSize);
          var r = Math.floor( (y - min) / cellSize);
          return _this.isDark(r, c)? 0 : 1;
        } else {
          return 1;
        }
      } );
    };

    _this.createImgTag = function(cellSize, margin, alt) {

      cellSize = cellSize || 2;
      margin = (typeof margin == 'undefined')? cellSize * 4 : margin;

      var size = _this.getModuleCount() * cellSize + margin * 2;

      var img = '';
      img += '<img';
      img += '\u0020src="';
      img += _this.createDataURL(cellSize, margin);
      img += '"';
      img += '\u0020width="';
      img += size;
      img += '"';
      img += '\u0020height="';
      img += size;
      img += '"';
      if (alt) {
        img += '\u0020alt="';
        img += escapeXml(alt);
        img += '"';
      }
      img += '/>';

      return img;
    };

    var escapeXml = function(s) {
      var escaped = '';
      for (var i = 0; i < s.length; i += 1) {
        var c = s.charAt(i);
        switch(c) {
        case '<': escaped += '&lt;'; break;
        case '>': escaped += '&gt;'; break;
        case '&': escaped += '&amp;'; break;
        case '"': escaped += '&quot;'; break;
        default : escaped += c; break;
        }
      }
      return escaped;
    };

    var _createHalfASCII = function(margin) {
      var cellSize = 1;
      margin = (typeof margin == 'undefined')? cellSize * 2 : margin;

      var size = _this.getModuleCount() * cellSize + margin * 2;
      var min = margin;
      var max = size - margin;

      var y, x, r1, r2, p;

      var blocks = {
        '██': '█',
        '█ ': '▀',
        ' █': '▄',
        '  ': ' '
      };

      var blocksLastLineNoMargin = {
        '██': '▀',
        '█ ': '▀',
        ' █': ' ',
        '  ': ' '
      };

      var ascii = '';
      for (y = 0; y < size; y += 2) {
        r1 = Math.floor((y - min) / cellSize);
        r2 = Math.floor((y + 1 - min) / cellSize);
        for (x = 0; x < size; x += 1) {
          p = '█';

          if (min <= x && x < max && min <= y && y < max && _this.isDark(r1, Math.floor((x - min) / cellSize))) {
            p = ' ';
          }

          if (min <= x && x < max && min <= y+1 && y+1 < max && _this.isDark(r2, Math.floor((x - min) / cellSize))) {
            p += ' ';
          }
          else {
            p += '█';
          }

          // Output 2 characters per pixel, to create full square. 1 character per pixels gives only half width of square.
          ascii += (margin < 1 && y+1 >= max) ? blocksLastLineNoMargin[p] : blocks[p];
        }

        ascii += '\n';
      }

      if (size % 2 && margin > 0) {
        return ascii.substring(0, ascii.length - size - 1) + Array(size+1).join('▀');
      }

      return ascii.substring(0, ascii.length-1);
    };

    _this.createASCII = function(cellSize, margin) {
      cellSize = cellSize || 1;

      if (cellSize < 2) {
        return _createHalfASCII(margin);
      }

      cellSize -= 1;
      margin = (typeof margin == 'undefined')? cellSize * 2 : margin;

      var size = _this.getModuleCount() * cellSize + margin * 2;
      var min = margin;
      var max = size - margin;

      var y, x, r, p;

      var white = Array(cellSize+1).join('██');
      var black = Array(cellSize+1).join('  ');

      var ascii = '';
      var line = '';
      for (y = 0; y < size; y += 1) {
        r = Math.floor( (y - min) / cellSize);
        line = '';
        for (x = 0; x < size; x += 1) {
          p = 1;

          if (min <= x && x < max && min <= y && y < max && _this.isDark(r, Math.floor((x - min) / cellSize))) {
            p = 0;
          }

          // Output 2 characters per pixel, to create full square. 1 character per pixels gives only half width of square.
          line += p ? white : black;
        }

        for (r = 0; r < cellSize; r += 1) {
          ascii += line + '\n';
        }
      }

      return ascii.substring(0, ascii.length-1);
    };

    _this.renderTo2dContext = function(context, cellSize) {
      cellSize = cellSize || 2;
      var length = _this.getModuleCount();
      for (var row = 0; row < length; row++) {
        for (var col = 0; col < length; col++) {
          context.fillStyle = _this.isDark(row, col) ? 'black' : 'white';
          context.fillRect(row * cellSize, col * cellSize, cellSize, cellSize);
        }
      }
    }

    return _this;
  };

  //---------------------------------------------------------------------
  // qrcode.stringToBytes
  //---------------------------------------------------------------------

  qrcode.stringToBytesFuncs = {
    'default' : function(s) {
      var bytes = [];
      for (var i = 0; i < s.length; i += 1) {
        var c = s.charCodeAt(i);
        bytes.push(c & 0xff);
      }
      return bytes;
    }
  };

  qrcode.stringToBytes = qrcode.stringToBytesFuncs['default'];

  //---------------------------------------------------------------------
  // qrcode.createStringToBytes
  //---------------------------------------------------------------------

  /**
   * @param unicodeData base64 string of byte array.
   * [16bit Unicode],[16bit Bytes], ...
   * @param numChars
   */
  qrcode.createStringToBytes = function(unicodeData, numChars) {

    // create conversion map.

    var unicodeMap = function() {

      var bin = base64DecodeInputStream(unicodeData);
      var read = function() {
        var b = bin.read();
        if (b == -1) throw 'eof';
        return b;
      };

      var count = 0;
      var unicodeMap = {};
      while (true) {
        var b0 = bin.read();
        if (b0 == -1) break;
        var b1 = read();
        var b2 = read();
        var b3 = read();
        var k = String.fromCharCode( (b0 << 8) | b1);
        var v = (b2 << 8) | b3;
        unicodeMap[k] = v;
        count += 1;
      }
      if (count != numChars) {
        throw count + ' != ' + numChars;
      }

      return unicodeMap;
    }();

    var unknownChar = '?'.charCodeAt(0);

    return function(s) {
      var bytes = [];
      for (var i = 0; i < s.length; i += 1) {
        var c = s.charCodeAt(i);
        if (c < 128) {
          bytes.push(c);
        } else {
          var b = unicodeMap[s.charAt(i)];
          if (typeof b == 'number') {
            if ( (b & 0xff) == b) {
              // 1byte
              bytes.push(b);
            } else {
              // 2bytes
              bytes.push(b >>> 8);
              bytes.push(b & 0xff);
            }
          } else {
            bytes.push(unknownChar);
          }
        }
      }
      return bytes;
    };
  };

  //---------------------------------------------------------------------
  // QRMode
  //---------------------------------------------------------------------

  var QRMode = {
    MODE_NUMBER :    1 << 0,
    MODE_ALPHA_NUM : 1 << 1,
    MODE_8BIT_BYTE : 1 << 2,
    MODE_KANJI :     1 << 3
  };

  //---------------------------------------------------------------------
  // QRErrorCorrectionLevel
  //---------------------------------------------------------------------

  var QRErrorCorrectionLevel = {
    L : 1,
    M : 0,
    Q : 3,
    H : 2
  };

  //---------------------------------------------------------------------
  // QRMaskPattern
  //---------------------------------------------------------------------

  var QRMaskPattern = {
    PATTERN000 : 0,
    PATTERN001 : 1,
    PATTERN010 : 2,
    PATTERN011 : 3,
    PATTERN100 : 4,
    PATTERN101 : 5,
    PATTERN110 : 6,
    PATTERN111 : 7
  };

  //---------------------------------------------------------------------
  // QRUtil
  //---------------------------------------------------------------------

  var QRUtil = function() {

    var PATTERN_POSITION_TABLE = [
      [],
      [6, 18],
      [6, 22],
      [6, 26],
      [6, 30],
      [6, 34],
      [6, 22, 38],
      [6, 24, 42],
      [6, 26, 46],
      [6, 28, 50],
      [6, 30, 54],
      [6, 32, 58],
      [6, 34, 62],
      [6, 26, 46, 66],
      [6, 26, 48, 70],
      [6, 26, 50, 74],
      [6, 30, 54, 78],
      [6, 30, 56, 82],
      [6, 30, 58, 86],
      [6, 34, 62, 90],
      [6, 28, 50, 72, 94],
      [6, 26, 50, 74, 98],
      [6, 30, 54, 78, 102],
      [6, 28, 54, 80, 106],
      [6, 32, 58, 84, 110],
      [6, 30, 58, 86, 114],
      [6, 34, 62, 90, 118],
      [6, 26, 50, 74, 98, 122],
      [6, 30, 54, 78, 102, 126],
      [6, 26, 52, 78, 104, 130],
      [6, 30, 56, 82, 108, 134],
      [6, 34, 60, 86, 112, 138],
      [6, 30, 58, 86, 114, 142],
      [6, 34, 62, 90, 118, 146],
      [6, 30, 54, 78, 102, 126, 150],
      [6, 24, 50, 76, 102, 128, 154],
      [6, 28, 54, 80, 106, 132, 158],
      [6, 32, 58, 84, 110, 136, 162],
      [6, 26, 54, 82, 110, 138, 166],
      [6, 30, 58, 86, 114, 142, 170]
    ];
    var G15 = (1 << 10) | (1 << 8) | (1 << 5) | (1 << 4) | (1 << 2) | (1 << 1) | (1 << 0);
    var G18 = (1 << 12) | (1 << 11) | (1 << 10) | (1 << 9) | (1 << 8) | (1 << 5) | (1 << 2) | (1 << 0);
    var G15_MASK = (1 << 14) | (1 << 12) | (1 << 10) | (1 << 4) | (1 << 1);

    var _this = {};

    var getBCHDigit = function(data) {
      var digit = 0;
      while (data != 0) {
        digit += 1;
        data >>>= 1;
      }
      return digit;
    };

    _this.getBCHTypeInfo = function(data) {
      var d = data << 10;
      while (getBCHDigit(d) - getBCHDigit(G15) >= 0) {
        d ^= (G15 << (getBCHDigit(d) - getBCHDigit(G15) ) );
      }
      return ( (data << 10) | d) ^ G15_MASK;
    };

    _this.getBCHTypeNumber = function(data) {
      var d = data << 12;
      while (getBCHDigit(d) - getBCHDigit(G18) >= 0) {
        d ^= (G18 << (getBCHDigit(d) - getBCHDigit(G18) ) );
      }
      return (data << 12) | d;
    };

    _this.getPatternPosition = function(typeNumber) {
      return PATTERN_POSITION_TABLE[typeNumber - 1];
    };

    _this.getMaskFunction = function(maskPattern) {

      switch (maskPattern) {

      case QRMaskPattern.PATTERN000 :
        return function(i, j) { return (i + j) % 2 == 0; };
      case QRMaskPattern.PATTERN001 :
        return function(i, j) { return i % 2 == 0; };
      case QRMaskPattern.PATTERN010 :
        return function(i, j) { return j % 3 == 0; };
      case QRMaskPattern.PATTERN011 :
        return function(i, j) { return (i + j) % 3 == 0; };
      case QRMaskPattern.PATTERN100 :
        return function(i, j) { return (Math.floor(i / 2) + Math.floor(j / 3) ) % 2 == 0; };
      case QRMaskPattern.PATTERN101 :
        return function(i, j) { return (i * j) % 2 + (i * j) % 3 == 0; };
      case QRMaskPattern.PATTERN110 :
        return function(i, j) { return ( (i * j) % 2 + (i * j) % 3) % 2 == 0; };
      case QRMaskPattern.PATTERN111 :
        return function(i, j) { return ( (i * j) % 3 + (i + j) % 2) % 2 == 0; };

      default :
        throw 'bad maskPattern:' + maskPattern;
      }
    };

    _this.getErrorCorrectPolynomial = function(errorCorrectLength) {
      var a = qrPolynomial([1], 0);
      for (var i = 0; i < errorCorrectLength; i += 1) {
        a = a.multiply(qrPolynomial([1, QRMath.gexp(i)], 0) );
      }
      return a;
    };

    _this.getLengthInBits = function(mode, type) {

      if (1 <= type && type < 10) {

        // 1 - 9

        switch(mode) {
        case QRMode.MODE_NUMBER    : return 10;
        case QRMode.MODE_ALPHA_NUM : return 9;
        case QRMode.MODE_8BIT_BYTE : return 8;
        case QRMode.MODE_KANJI     : return 8;
        default :
          throw 'mode:' + mode;
        }

      } else if (type < 27) {

        // 10 - 26

        switch(mode) {
        case QRMode.MODE_NUMBER    : return 12;
        case QRMode.MODE_ALPHA_NUM : return 11;
        case QRMode.MODE_8BIT_BYTE : return 16;
        case QRMode.MODE_KANJI     : return 10;
        default :
          throw 'mode:' + mode;
        }

      } else if (type < 41) {

        // 27 - 40

        switch(mode) {
        case QRMode.MODE_NUMBER    : return 14;
        case QRMode.MODE_ALPHA_NUM : return 13;
        case QRMode.MODE_8BIT_BYTE : return 16;
        case QRMode.MODE_KANJI     : return 12;
        default :
          throw 'mode:' + mode;
        }

      } else {
        throw 'type:' + type;
      }
    };

    _this.getLostPoint = function(qrcode) {

      var moduleCount = qrcode.getModuleCount();

      var lostPoint = 0;

      // LEVEL1

      for (var row = 0; row < moduleCount; row += 1) {
        for (var col = 0; col < moduleCount; col += 1) {

          var sameCount = 0;
          var dark = qrcode.isDark(row, col);

          for (var r = -1; r <= 1; r += 1) {

            if (row + r < 0 || moduleCount <= row + r) {
              continue;
            }

            for (var c = -1; c <= 1; c += 1) {

              if (col + c < 0 || moduleCount <= col + c) {
                continue;
              }

              if (r == 0 && c == 0) {
                continue;
              }

              if (dark == qrcode.isDark(row + r, col + c) ) {
                sameCount += 1;
              }
            }
          }

          if (sameCount > 5) {
            lostPoint += (3 + sameCount - 5);
          }
        }
      };

      // LEVEL2

      for (var row = 0; row < moduleCount - 1; row += 1) {
        for (var col = 0; col < moduleCount - 1; col += 1) {
          var count = 0;
          if (qrcode.isDark(row, col) ) count += 1;
          if (qrcode.isDark(row + 1, col) ) count += 1;
          if (qrcode.isDark(row, col + 1) ) count += 1;
          if (qrcode.isDark(row + 1, col + 1) ) count += 1;
          if (count == 0 || count == 4) {
            lostPoint += 3;
          }
        }
      }

      // LEVEL3

      for (var row = 0; row < moduleCount; row += 1) {
        for (var col = 0; col < moduleCount - 6; col += 1) {
          if (qrcode.isDark(row, col)
              && !qrcode.isDark(row, col + 1)
              &&  qrcode.isDark(row, col + 2)
              &&  qrcode.isDark(row, col + 3)
              &&  qrcode.isDark(row, col + 4)
              && !qrcode.isDark(row, col + 5)
              &&  qrcode.isDark(row, col + 6) ) {
            lostPoint += 40;
          }
        }
      }

      for (var col = 0; col < moduleCount; col += 1) {
        for (var row = 0; row < moduleCount - 6; row += 1) {
          if (qrcode.isDark(row, col)
              && !qrcode.isDark(row + 1, col)
              &&  qrcode.isDark(row + 2, col)
              &&  qrcode.isDark(row + 3, col)
              &&  qrcode.isDark(row + 4, col)
              && !qrcode.isDark(row + 5, col)
              &&  qrcode.isDark(row + 6, col) ) {
            lostPoint += 40;
          }
        }
      }

      // LEVEL4

      var darkCount = 0;

      for (var col = 0; col < moduleCount; col += 1) {
        for (var row = 0; row < moduleCount; row += 1) {
          if (qrcode.isDark(row, col) ) {
            darkCount += 1;
          }
        }
      }

      var ratio = Math.abs(100 * darkCount / moduleCount / moduleCount - 50) / 5;
      lostPoint += ratio * 10;

      return lostPoint;
    };

    return _this;
  }();

  //---------------------------------------------------------------------
  // QRMath
  //---------------------------------------------------------------------

  var QRMath = function() {

    var EXP_TABLE = new Array(256);
    var LOG_TABLE = new Array(256);

    // initialize tables
    for (var i = 0; i < 8; i += 1) {
      EXP_TABLE[i] = 1 << i;
    }
    for (var i = 8; i < 256; i += 1) {
      EXP_TABLE[i] = EXP_TABLE[i - 4]
        ^ EXP_TABLE[i - 5]
        ^ EXP_TABLE[i - 6]
        ^ EXP_TABLE[i - 8];
    }
    for (var i = 0; i < 255; i += 1) {
      LOG_TABLE[EXP_TABLE[i] ] = i;
    }

    var _this = {};

    _this.glog = function(n) {

      if (n < 1) {
        throw 'glog(' + n + ')';
      }

      return LOG_TABLE[n];
    };

    _this.gexp = function(n) {

      while (n < 0) {
        n += 255;
      }

      while (n >= 256) {
        n -= 255;
      }

      return EXP_TABLE[n];
    };

    return _this;
  }();

  //---------------------------------------------------------------------
  // qrPolynomial
  //---------------------------------------------------------------------

  function qrPolynomial(num, shift) {

    if (typeof num.length == 'undefined') {
      throw num.length + '/' + shift;
    }

    var _num = function() {
      var offset = 0;
      while (offset < num.length && num[offset] == 0) {
        offset += 1;
      }
      var _num = new Array(num.length - offset + shift);
      for (var i = 0; i < num.length - offset; i += 1) {
        _num[i] = num[i + offset];
      }
      return _num;
    }();

    var _this = {};

    _this.getAt = function(index) {
      return _num[index];
    };

    _this.getLength = function() {
      return _num.length;
    };

    _this.multiply = function(e) {

      var num = new Array(_this.getLength() + e.getLength() - 1);

      for (var i = 0; i < _this.getLength(); i += 1) {
        for (var j = 0; j < e.getLength(); j += 1) {
          num[i + j] ^= QRMath.gexp(QRMath.glog(_this.getAt(i) ) + QRMath.glog(e.getAt(j) ) );
        }
      }

      return qrPolynomial(num, 0);
    };

    _this.mod = function(e) {

      if (_this.getLength() - e.getLength() < 0) {
        return _this;
      }

      var ratio = QRMath.glog(_this.getAt(0) ) - QRMath.glog(e.getAt(0) );

      var num = new Array(_this.getLength() );
      for (var i = 0; i < _this.getLength(); i += 1) {
        num[i] = _this.getAt(i);
      }

      for (var i = 0; i < e.getLength(); i += 1) {
        num[i] ^= QRMath.gexp(QRMath.glog(e.getAt(i) ) + ratio);
      }

      // recursive call
      return qrPolynomial(num, 0).mod(e);
    };

    return _this;
  };

  //---------------------------------------------------------------------
  // QRRSBlock
  //---------------------------------------------------------------------

  var QRRSBlock = function() {

    var RS_BLOCK_TABLE = [

      // L
      // M
      // Q
      // H

      // 1
      [1, 26, 19],
      [1, 26, 16],
      [1, 26, 13],
      [1, 26, 9],

      // 2
      [1, 44, 34],
      [1, 44, 28],
      [1, 44, 22],
      [1, 44, 16],

      // 3
      [1, 70, 55],
      [1, 70, 44],
      [2, 35, 17],
      [2, 35, 13],

      // 4
      [1, 100, 80],
      [2, 50, 32],
      [2, 50, 24],
      [4, 25, 9],

      // 5
      [1, 134, 108],
      [2, 67, 43],
      [2, 33, 15, 2, 34, 16],
      [2, 33, 11, 2, 34, 12],

      // 6
      [2, 86, 68],
      [4, 43, 27],
      [4, 43, 19],
      [4, 43, 15],

      // 7
      [2, 98, 78],
      [4, 49, 31],
      [2, 32, 14, 4, 33, 15],
      [4, 39, 13, 1, 40, 14],

      // 8
      [2, 121, 97],
      [2, 60, 38, 2, 61, 39],
      [4, 40, 18, 2, 41, 19],
      [4, 40, 14, 2, 41, 15],

      // 9
      [2, 146, 116],
      [3, 58, 36, 2, 59, 37],
      [4, 36, 16, 4, 37, 17],
      [4, 36, 12, 4, 37, 13],

      // 10
      [2, 86, 68, 2, 87, 69],
      [4, 69, 43, 1, 70, 44],
      [6, 43, 19, 2, 44, 20],
      [6, 43, 15, 2, 44, 16],

      // 11
      [4, 101, 81],
      [1, 80, 50, 4, 81, 51],
      [4, 50, 22, 4, 51, 23],
      [3, 36, 12, 8, 37, 13],

      // 12
      [2, 116, 92, 2, 117, 93],
      [6, 58, 36, 2, 59, 37],
      [4, 46, 20, 6, 47, 21],
      [7, 42, 14, 4, 43, 15],

      // 13
      [4, 133, 107],
      [8, 59, 37, 1, 60, 38],
      [8, 44, 20, 4, 45, 21],
      [12, 33, 11, 4, 34, 12],

      // 14
      [3, 145, 115, 1, 146, 116],
      [4, 64, 40, 5, 65, 41],
      [11, 36, 16, 5, 37, 17],
      [11, 36, 12, 5, 37, 13],

      // 15
      [5, 109, 87, 1, 110, 88],
      [5, 65, 41, 5, 66, 42],
      [5, 54, 24, 7, 55, 25],
      [11, 36, 12, 7, 37, 13],

      // 16
      [5, 122, 98, 1, 123, 99],
      [7, 73, 45, 3, 74, 46],
      [15, 43, 19, 2, 44, 20],
      [3, 45, 15, 13, 46, 16],

      // 17
      [1, 135, 107, 5, 136, 108],
      [10, 74, 46, 1, 75, 47],
      [1, 50, 22, 15, 51, 23],
      [2, 42, 14, 17, 43, 15],

      // 18
      [5, 150, 120, 1, 151, 121],
      [9, 69, 43, 4, 70, 44],
      [17, 50, 22, 1, 51, 23],
      [2, 42, 14, 19, 43, 15],

      // 19
      [3, 141, 113, 4, 142, 114],
      [3, 70, 44, 11, 71, 45],
      [17, 47, 21, 4, 48, 22],
      [9, 39, 13, 16, 40, 14],

      // 20
      [3, 135, 107, 5, 136, 108],
      [3, 67, 41, 13, 68, 42],
      [15, 54, 24, 5, 55, 25],
      [15, 43, 15, 10, 44, 16],

      // 21
      [4, 144, 116, 4, 145, 117],
      [17, 68, 42],
      [17, 50, 22, 6, 51, 23],
      [19, 46, 16, 6, 47, 17],

      // 22
      [2, 139, 111, 7, 140, 112],
      [17, 74, 46],
      [7, 54, 24, 16, 55, 25],
      [34, 37, 13],

      // 23
      [4, 151, 121, 5, 152, 122],
      [4, 75, 47, 14, 76, 48],
      [11, 54, 24, 14, 55, 25],
      [16, 45, 15, 14, 46, 16],

      // 24
      [6, 147, 117, 4, 148, 118],
      [6, 73, 45, 14, 74, 46],
      [11, 54, 24, 16, 55, 25],
      [30, 46, 16, 2, 47, 17],

      // 25
      [8, 132, 106, 4, 133, 107],
      [8, 75, 47, 13, 76, 48],
      [7, 54, 24, 22, 55, 25],
      [22, 45, 15, 13, 46, 16],

      // 26
      [10, 142, 114, 2, 143, 115],
      [19, 74, 46, 4, 75, 47],
      [28, 50, 22, 6, 51, 23],
      [33, 46, 16, 4, 47, 17],

      // 27
      [8, 152, 122, 4, 153, 123],
      [22, 73, 45, 3, 74, 46],
      [8, 53, 23, 26, 54, 24],
      [12, 45, 15, 28, 46, 16],

      // 28
      [3, 147, 117, 10, 148, 118],
      [3, 73, 45, 23, 74, 46],
      [4, 54, 24, 31, 55, 25],
      [11, 45, 15, 31, 46, 16],

      // 29
      [7, 146, 116, 7, 147, 117],
      [21, 73, 45, 7, 74, 46],
      [1, 53, 23, 37, 54, 24],
      [19, 45, 15, 26, 46, 16],

      // 30
      [5, 145, 115, 10, 146, 116],
      [19, 75, 47, 10, 76, 48],
      [15, 54, 24, 25, 55, 25],
      [23, 45, 15, 25, 46, 16],

      // 31
      [13, 145, 115, 3, 146, 116],
      [2, 74, 46, 29, 75, 47],
      [42, 54, 24, 1, 55, 25],
      [23, 45, 15, 28, 46, 16],

      // 32
      [17, 145, 115],
      [10, 74, 46, 23, 75, 47],
      [10, 54, 24, 35, 55, 25],
      [19, 45, 15, 35, 46, 16],

      // 33
      [17, 145, 115, 1, 146, 116],
      [14, 74, 46, 21, 75, 47],
      [29, 54, 24, 19, 55, 25],
      [11, 45, 15, 46, 46, 16],

      // 34
      [13, 145, 115, 6, 146, 116],
      [14, 74, 46, 23, 75, 47],
      [44, 54, 24, 7, 55, 25],
      [59, 46, 16, 1, 47, 17],

      // 35
      [12, 151, 121, 7, 152, 122],
      [12, 75, 47, 26, 76, 48],
      [39, 54, 24, 14, 55, 25],
      [22, 45, 15, 41, 46, 16],

      // 36
      [6, 151, 121, 14, 152, 122],
      [6, 75, 47, 34, 76, 48],
      [46, 54, 24, 10, 55, 25],
      [2, 45, 15, 64, 46, 16],

      // 37
      [17, 152, 122, 4, 153, 123],
      [29, 74, 46, 14, 75, 47],
      [49, 54, 24, 10, 55, 25],
      [24, 45, 15, 46, 46, 16],

      // 38
      [4, 152, 122, 18, 153, 123],
      [13, 74, 46, 32, 75, 47],
      [48, 54, 24, 14, 55, 25],
      [42, 45, 15, 32, 46, 16],

      // 39
      [20, 147, 117, 4, 148, 118],
      [40, 75, 47, 7, 76, 48],
      [43, 54, 24, 22, 55, 25],
      [10, 45, 15, 67, 46, 16],

      // 40
      [19, 148, 118, 6, 149, 119],
      [18, 75, 47, 31, 76, 48],
      [34, 54, 24, 34, 55, 25],
      [20, 45, 15, 61, 46, 16]
    ];

    var qrRSBlock = function(totalCount, dataCount) {
      var _this = {};
      _this.totalCount = totalCount;
      _this.dataCount = dataCount;
      return _this;
    };

    var _this = {};

    var getRsBlockTable = function(typeNumber, errorCorrectionLevel) {

      switch(errorCorrectionLevel) {
      case QRErrorCorrectionLevel.L :
        return RS_BLOCK_TABLE[(typeNumber - 1) * 4 + 0];
      case QRErrorCorrectionLevel.M :
        return RS_BLOCK_TABLE[(typeNumber - 1) * 4 + 1];
      case QRErrorCorrectionLevel.Q :
        return RS_BLOCK_TABLE[(typeNumber - 1) * 4 + 2];
      case QRErrorCorrectionLevel.H :
        return RS_BLOCK_TABLE[(typeNumber - 1) * 4 + 3];
      default :
        return undefined;
      }
    };

    _this.getRSBlocks = function(typeNumber, errorCorrectionLevel) {

      var rsBlock = getRsBlockTable(typeNumber, errorCorrectionLevel);

      if (typeof rsBlock == 'undefined') {
        throw 'bad rs block @ typeNumber:' + typeNumber +
            '/errorCorrectionLevel:' + errorCorrectionLevel;
      }

      var length = rsBlock.length / 3;

      var list = [];

      for (var i = 0; i < length; i += 1) {

        var count = rsBlock[i * 3 + 0];
        var totalCount = rsBlock[i * 3 + 1];
        var dataCount = rsBlock[i * 3 + 2];

        for (var j = 0; j < count; j += 1) {
          list.push(qrRSBlock(totalCount, dataCount) );
        }
      }

      return list;
    };

    return _this;
  }();

  //---------------------------------------------------------------------
  // qrBitBuffer
  //---------------------------------------------------------------------

  var qrBitBuffer = function() {

    var _buffer = [];
    var _length = 0;

    var _this = {};

    _this.getBuffer = function() {
      return _buffer;
    };

    _this.getAt = function(index) {
      var bufIndex = Math.floor(index / 8);
      return ( (_buffer[bufIndex] >>> (7 - index % 8) ) & 1) == 1;
    };

    _this.put = function(num, length) {
      for (var i = 0; i < length; i += 1) {
        _this.putBit( ( (num >>> (length - i - 1) ) & 1) == 1);
      }
    };

    _this.getLengthInBits = function() {
      return _length;
    };

    _this.putBit = function(bit) {

      var bufIndex = Math.floor(_length / 8);
      if (_buffer.length <= bufIndex) {
        _buffer.push(0);
      }

      if (bit) {
        _buffer[bufIndex] |= (0x80 >>> (_length % 8) );
      }

      _length += 1;
    };

    return _this;
  };

  //---------------------------------------------------------------------
  // qrNumber
  //---------------------------------------------------------------------

  var qrNumber = function(data) {

    var _mode = QRMode.MODE_NUMBER;
    var _data = data;

    var _this = {};

    _this.getMode = function() {
      return _mode;
    };

    _this.getLength = function(buffer) {
      return _data.length;
    };

    _this.write = function(buffer) {

      var data = _data;

      var i = 0;

      while (i + 2 < data.length) {
        buffer.put(strToNum(data.substring(i, i + 3) ), 10);
        i += 3;
      }

      if (i < data.length) {
        if (data.length - i == 1) {
          buffer.put(strToNum(data.substring(i, i + 1) ), 4);
        } else if (data.length - i == 2) {
          buffer.put(strToNum(data.substring(i, i + 2) ), 7);
        }
      }
    };

    var strToNum = function(s) {
      var num = 0;
      for (var i = 0; i < s.length; i += 1) {
        num = num * 10 + chatToNum(s.charAt(i) );
      }
      return num;
    };

    var chatToNum = function(c) {
      if ('0' <= c && c <= '9') {
        return c.charCodeAt(0) - '0'.charCodeAt(0);
      }
      throw 'illegal char :' + c;
    };

    return _this;
  };

  //---------------------------------------------------------------------
  // qrAlphaNum
  //---------------------------------------------------------------------

  var qrAlphaNum = function(data) {

    var _mode = QRMode.MODE_ALPHA_NUM;
    var _data = data;

    var _this = {};

    _this.getMode = function() {
      return _mode;
    };

    _this.getLength = function(buffer) {
      return _data.length;
    };

    _this.write = function(buffer) {

      var s = _data;

      var i = 0;

      while (i + 1 < s.length) {
        buffer.put(
          getCode(s.charAt(i) ) * 45 +
          getCode(s.charAt(i + 1) ), 11);
        i += 2;
      }

      if (i < s.length) {
        buffer.put(getCode(s.charAt(i) ), 6);
      }
    };

    var getCode = function(c) {

      if ('0' <= c && c <= '9') {
        return c.charCodeAt(0) - '0'.charCodeAt(0);
      } else if ('A' <= c && c <= 'Z') {
        return c.charCodeAt(0) - 'A'.charCodeAt(0) + 10;
      } else {
        switch (c) {
        case ' ' : return 36;
        case '$' : return 37;
        case '%' : return 38;
        case '*' : return 39;
        case '+' : return 40;
        case '-' : return 41;
        case '.' : return 42;
        case '/' : return 43;
        case ':' : return 44;
        default :
          throw 'illegal char :' + c;
        }
      }
    };

    return _this;
  };

  //---------------------------------------------------------------------
  // qr8BitByte
  //---------------------------------------------------------------------

  var qr8BitByte = function(data) {

    var _mode = QRMode.MODE_8BIT_BYTE;
    var _data = data;
    var _bytes = qrcode.stringToBytes(data);

    var _this = {};

    _this.getMode = function() {
      return _mode;
    };

    _this.getLength = function(buffer) {
      return _bytes.length;
    };

    _this.write = function(buffer) {
      for (var i = 0; i < _bytes.length; i += 1) {
        buffer.put(_bytes[i], 8);
      }
    };

    return _this;
  };

  //---------------------------------------------------------------------
  // qrKanji
  //---------------------------------------------------------------------

  var qrKanji = function(data) {

    var _mode = QRMode.MODE_KANJI;
    var _data = data;

    var stringToBytes = qrcode.stringToBytesFuncs['SJIS'];
    if (!stringToBytes) {
      throw 'sjis not supported.';
    }
    !function(c, code) {
      // self test for sjis support.
      var test = stringToBytes(c);
      if (test.length != 2 || ( (test[0] << 8) | test[1]) != code) {
        throw 'sjis not supported.';
      }
    }('\u53cb', 0x9746);

    var _bytes = stringToBytes(data);

    var _this = {};

    _this.getMode = function() {
      return _mode;
    };

    _this.getLength = function(buffer) {
      return ~~(_bytes.length / 2);
    };

    _this.write = function(buffer) {

      var data = _bytes;

      var i = 0;

      while (i + 1 < data.length) {

        var c = ( (0xff & data[i]) << 8) | (0xff & data[i + 1]);

        if (0x8140 <= c && c <= 0x9FFC) {
          c -= 0x8140;
        } else if (0xE040 <= c && c <= 0xEBBF) {
          c -= 0xC140;
        } else {
          throw 'illegal char at ' + (i + 1) + '/' + c;
        }

        c = ( (c >>> 8) & 0xff) * 0xC0 + (c & 0xff);

        buffer.put(c, 13);

        i += 2;
      }

      if (i < data.length) {
        throw 'illegal char at ' + (i + 1);
      }
    };

    return _this;
  };

  //=====================================================================
  // GIF Support etc.
  //

  //---------------------------------------------------------------------
  // byteArrayOutputStream
  //---------------------------------------------------------------------

  var byteArrayOutputStream = function() {

    var _bytes = [];

    var _this = {};

    _this.writeByte = function(b) {
      _bytes.push(b & 0xff);
    };

    _this.writeShort = function(i) {
      _this.writeByte(i);
      _this.writeByte(i >>> 8);
    };

    _this.writeBytes = function(b, off, len) {
      off = off || 0;
      len = len || b.length;
      for (var i = 0; i < len; i += 1) {
        _this.writeByte(b[i + off]);
      }
    };

    _this.writeString = function(s) {
      for (var i = 0; i < s.length; i += 1) {
        _this.writeByte(s.charCodeAt(i) );
      }
    };

    _this.toByteArray = function() {
      return _bytes;
    };

    _this.toString = function() {
      var s = '';
      s += '[';
      for (var i = 0; i < _bytes.length; i += 1) {
        if (i > 0) {
          s += ',';
        }
        s += _bytes[i];
      }
      s += ']';
      return s;
    };

    return _this;
  };

  //---------------------------------------------------------------------
  // base64EncodeOutputStream
  //---------------------------------------------------------------------

  var base64EncodeOutputStream = function() {

    var _buffer = 0;
    var _buflen = 0;
    var _length = 0;
    var _base64 = '';

    var _this = {};

    var writeEncoded = function(b) {
      _base64 += String.fromCharCode(encode(b & 0x3f) );
    };

    var encode = function(n) {
      if (n < 0) {
        // error.
      } else if (n < 26) {
        return 0x41 + n;
      } else if (n < 52) {
        return 0x61 + (n - 26);
      } else if (n < 62) {
        return 0x30 + (n - 52);
      } else if (n == 62) {
        return 0x2b;
      } else if (n == 63) {
        return 0x2f;
      }
      throw 'n:' + n;
    };

    _this.writeByte = function(n) {

      _buffer = (_buffer << 8) | (n & 0xff);
      _buflen += 8;
      _length += 1;

      while (_buflen >= 6) {
        writeEncoded(_buffer >>> (_buflen - 6) );
        _buflen -= 6;
      }
    };

    _this.flush = function() {

      if (_buflen > 0) {
        writeEncoded(_buffer << (6 - _buflen) );
        _buffer = 0;
        _buflen = 0;
      }

      if (_length % 3 != 0) {
        // padding
        var padlen = 3 - _length % 3;
        for (var i = 0; i < padlen; i += 1) {
          _base64 += '=';
        }
      }
    };

    _this.toString = function() {
      return _base64;
    };

    return _this;
  };

  //---------------------------------------------------------------------
  // base64DecodeInputStream
  //---------------------------------------------------------------------

  var base64DecodeInputStream = function(str) {

    var _str = str;
    var _pos = 0;
    var _buffer = 0;
    var _buflen = 0;

    var _this = {};

    _this.read = function() {

      while (_buflen < 8) {

        if (_pos >= _str.length) {
          if (_buflen == 0) {
            return -1;
          }
          throw 'unexpected end of file./' + _buflen;
        }

        var c = _str.charAt(_pos);
        _pos += 1;

        if (c == '=') {
          _buflen = 0;
          return -1;
        } else if (c.match(/^\s$/) ) {
          // ignore if whitespace.
          continue;
        }

        _buffer = (_buffer << 6) | decode(c.charCodeAt(0) );
        _buflen += 6;
      }

      var n = (_buffer >>> (_buflen - 8) ) & 0xff;
      _buflen -= 8;
      return n;
    };

    var decode = function(c) {
      if (0x41 <= c && c <= 0x5a) {
        return c - 0x41;
      } else if (0x61 <= c && c <= 0x7a) {
        return c - 0x61 + 26;
      } else if (0x30 <= c && c <= 0x39) {
        return c - 0x30 + 52;
      } else if (c == 0x2b) {
        return 62;
      } else if (c == 0x2f) {
        return 63;
      } else {
        throw 'c:' + c;
      }
    };

    return _this;
  };

  //---------------------------------------------------------------------
  // gifImage (B/W)
  //---------------------------------------------------------------------

  var gifImage = function(width, height) {

    var _width = width;
    var _height = height;
    var _data = new Array(width * height);

    var _this = {};

    _this.setPixel = function(x, y, pixel) {
      _data[y * _width + x] = pixel;
    };

    _this.write = function(out) {

      //---------------------------------
      // GIF Signature

      out.writeString('GIF87a');

      //---------------------------------
      // Screen Descriptor

      out.writeShort(_width);
      out.writeShort(_height);

      out.writeByte(0x80); // 2bit
      out.writeByte(0);
      out.writeByte(0);

      //---------------------------------
      // Global Color Map

      // black
      out.writeByte(0x00);
      out.writeByte(0x00);
      out.writeByte(0x00);

      // white
      out.writeByte(0xff);
      out.writeByte(0xff);
      out.writeByte(0xff);

      //---------------------------------
      // Image Descriptor

      out.writeString(',');
      out.writeShort(0);
      out.writeShort(0);
      out.writeShort(_width);
      out.writeShort(_height);
      out.writeByte(0);

      //---------------------------------
      // Local Color Map

      //---------------------------------
      // Raster Data

      var lzwMinCodeSize = 2;
      var raster = getLZWRaster(lzwMinCodeSize);

      out.writeByte(lzwMinCodeSize);

      var offset = 0;

      while (raster.length - offset > 255) {
        out.writeByte(255);
        out.writeBytes(raster, offset, 255);
        offset += 255;
      }

      out.writeByte(raster.length - offset);
      out.writeBytes(raster, offset, raster.length - offset);
      out.writeByte(0x00);

      //---------------------------------
      // GIF Terminator
      out.writeString(';');
    };

    var bitOutputStream = function(out) {

      var _out = out;
      var _bitLength = 0;
      var _bitBuffer = 0;

      var _this = {};

      _this.write = function(data, length) {

        if ( (data >>> length) != 0) {
          throw 'length over';
        }

        while (_bitLength + length >= 8) {
          _out.writeByte(0xff & ( (data << _bitLength) | _bitBuffer) );
          length -= (8 - _bitLength);
          data >>>= (8 - _bitLength);
          _bitBuffer = 0;
          _bitLength = 0;
        }

        _bitBuffer = (data << _bitLength) | _bitBuffer;
        _bitLength = _bitLength + length;
      };

      _this.flush = function() {
        if (_bitLength > 0) {
          _out.writeByte(_bitBuffer);
        }
      };

      return _this;
    };

    var getLZWRaster = function(lzwMinCodeSize) {

      var clearCode = 1 << lzwMinCodeSize;
      var endCode = (1 << lzwMinCodeSize) + 1;
      var bitLength = lzwMinCodeSize + 1;

      // Setup LZWTable
      var table = lzwTable();

      for (var i = 0; i < clearCode; i += 1) {
        table.add(String.fromCharCode(i) );
      }
      table.add(String.fromCharCode(clearCode) );
      table.add(String.fromCharCode(endCode) );

      var byteOut = byteArrayOutputStream();
      var bitOut = bitOutputStream(byteOut);

      // clear code
      bitOut.write(clearCode, bitLength);

      var dataIndex = 0;

      var s = String.fromCharCode(_data[dataIndex]);
      dataIndex += 1;

      while (dataIndex < _data.length) {

        var c = String.fromCharCode(_data[dataIndex]);
        dataIndex += 1;

        if (table.contains(s + c) ) {

          s = s + c;

        } else {

          bitOut.write(table.indexOf(s), bitLength);

          if (table.size() < 0xfff) {

            if (table.size() == (1 << bitLength) ) {
              bitLength += 1;
            }

            table.add(s + c);
          }

          s = c;
        }
      }

      bitOut.write(table.indexOf(s), bitLength);

      // end code
      bitOut.write(endCode, bitLength);

      bitOut.flush();

      return byteOut.toByteArray();
    };

    var lzwTable = function() {

      var _map = {};
      var _size = 0;

      var _this = {};

      _this.add = function(key) {
        if (_this.contains(key) ) {
          throw 'dup key:' + key;
        }
        _map[key] = _size;
        _size += 1;
      };

      _this.size = function() {
        return _size;
      };

      _this.indexOf = function(key) {
        return _map[key];
      };

      _this.contains = function(key) {
        return typeof _map[key] != 'undefined';
      };

      return _this;
    };

    return _this;
  };

  var createDataURL = function(width, height, getPixel) {
    var gif = gifImage(width, height);
    for (var y = 0; y < height; y += 1) {
      for (var x = 0; x < width; x += 1) {
        gif.setPixel(x, y, getPixel(x, y) );
      }
    }

    var b = byteArrayOutputStream();
    gif.write(b);

    var base64 = base64EncodeOutputStream();
    var bytes = b.toByteArray();
    for (var i = 0; i < bytes.length; i += 1) {
      base64.writeByte(bytes[i]);
    }
    base64.flush();

    return 'data:image/gif;base64,' + base64;
  };

  //---------------------------------------------------------------------
  // returns qrcode function.

  return qrcode;
}();

// multibyte support
!function() {

  qrcode.stringToBytesFuncs['UTF-8'] = function(s) {
    // http://stackoverflow.com/questions/18729405/how-to-convert-utf8-string-to-byte-array
    function toUTF8Array(str) {
      var utf8 = [];
      for (var i=0; i < str.length; i++) {
        var charcode = str.charCodeAt(i);
        if (charcode < 0x80) utf8.push(charcode);
        else if (charcode < 0x800) {
          utf8.push(0xc0 | (charcode >> 6),
              0x80 | (charcode & 0x3f));
        }
        else if (charcode < 0xd800 || charcode >= 0xe000) {
          utf8.push(0xe0 | (charcode >> 12),
              0x80 | ((charcode>>6) & 0x3f),
              0x80 | (charcode & 0x3f));
        }
        // surrogate pair
        else {
          i++;
          // UTF-16 encodes 0x10000-0x10FFFF by
          // subtracting 0x10000 and splitting the
          // 20 bits of 0x0-0xFFFFF into two halves
          charcode = 0x10000 + (((charcode & 0x3ff)<<10)
            | (str.charCodeAt(i) & 0x3ff));
          utf8.push(0xf0 | (charcode >>18),
              0x80 | ((charcode>>12) & 0x3f),
              0x80 | ((charcode>>6) & 0x3f),
              0x80 | (charcode & 0x3f));
        }
      }
      return utf8;
    }
    return toUTF8Array(s);
  };

}();

(function (factory) {
  if (typeof define === 'function' && define.amd) {
      define([], factory);
  } else if (typeof exports === 'object') {
      module.exports = factory();
  }
}(function () {
    return qrcode;
}));

</script><script>
const SM=`L'Italia|L'Italia;'A piccerella|La bambina;'A gatta|La gatta;'O puorco|Il maiale;'A mano|La mano;Chella ca guarda 'nterra|Quella che guarda a terra;'O vasetto|Il vasetto;'A Maronna|La Madonna;'A figliata|La figliata;'E fasule|I fagioli;'E surice|I topolini;'O surdato|Il soldato;Sant'Antonio|Sant'Antonio;'O mbriaco|L'ubriaco;'O guaglione|Il ragazzo;'O culo|Il sedere;'A disgrazia|La disgrazia;'O sanghe|Il sangue;'A resata|La risata;'A festa|La festa;'A femmena annura|La donna nuda;'O pazzo|Il pazzo;'O scemo|Lo sciocco;'E gguardie|Le guardie;Natale|Natale;Nanninella|Annina;'O cantero|Il vaso da notte;'E zizze|Il seno;'O pate d''e criature|Il padre dei bambini;'E palle d''o tenente|Le palle del tenente;'O padrone 'e casa|Il padrone di casa;'O capitone|Il capitone;L'anne 'e Cristo|Gli anni di Cristo;'A capa|La testa;L'aucelluzzo|L'uccellino;'E castagnelle|Le nacchere;'O monaco|Il monaco;'E mmazzate|Le botte;'A funa 'nganna|La corda al collo;'A paposcia|L'ernia;'O curtiello|Il coltello;'O ccafè|Il caffè;'Onna pereta fore 'o barcone|Donna Pereta al balcone;'E ccancelle|Le carceri;'O vino bbuono|Il vino buono;'E denare|I denari;'O muorto|Il morto;'O muorto che parla|Il morto che parla;'O piezzo 'e carne|Il pezzo di carne;'O ppane|Il pane;'O ciardino|Il giardino;'A mamma|La mamma;'O viecchio|Il vecchio;'O cappiello|Il cappello;'A museca|La musica;'A caruta|La caduta;'O scartellato|Il gobbo;'O paccotto|Il pacco;'E pile|I peli;'O lamento|Il lamento;'O cacciatore|Il cacciatore;'O muorto acciso|Il morto ammazzato;'A sposa|La sposa;'A sciammeria|La marsina;'O chianto|Il pianto;'E ddoie zetelle|Le due zitelle;'O totaro int''a chitarra|Il totano nella chitarra;'A zuppa cotta|La zuppa cotta;Sott'e 'ncoppa|Sottosopra;'O palazzo|Il palazzo;L'ommo 'e niente|L'uomo da niente;'A meraviglia|La meraviglia;'O spitale|L'ospedale;'A rotta|La grotta;Pulecenella|Pulcinella;'A funtana|La fontana;'E riavulille|I diavoletti;'A bella figliola|La bella ragazza;'O mariuolo|Il ladro;'A vocca|La bocca;'E sciure|I fiori;'A tavula 'mbandita|La tavola imbandita;'O maletiempo|Il maltempo;'A chiesa|La chiesa;Ll'aneme 'o priatorio|Le anime del purgatorio;'A puteca|La bottega;'E perucchie|I pidocchi;'E casecavalle|I caciocavalli;'A vecchia|La vecchia;'A paura|La paura`.split(';').map(x=>x.replace(/'/g,'’').split('|'));
const $=i=>document.getElementById(i);
function el(tag,cls,txt){const e=document.createElement(tag);if(cls)e.className=cls;if(txt!=null)e.textContent=txt;return e}
async function post(u,b){const r=await fetch(u,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b)});const d=await r.json();if(!r.ok)throw Error(d.error||'Errore');return d}
// Marchio del format: la pallina matta con gli occhi "2 2", perche' nella smorfia il 22 e' 'O pazzo
const LOGO=`<svg viewBox="0 0 120 124" aria-hidden="true"><g stroke="#2a0a0c" stroke-width="3.5" stroke-linejoin="round" stroke-linecap="round"><path d="M29 56C27 34 17 27 7 39C6 18 34 6 50 42Z" fill="#168a55"/><path d="M91 56C93 34 103 27 113 39C114 18 86 6 70 42Z" fill="#e5303a"/><path d="M36 50C40 32 48 20 62 9C66 24 78 34 84 50Z" fill="#fff"/><circle cx="7" cy="42" r="6" fill="#ffc82e"/><circle cx="113" cy="42" r="6" fill="#ffc82e"/><circle cx="62" cy="9" r="6" fill="#ffc82e"/><circle cx="60" cy="80" r="40" fill="#ffc82e"/><path d="M25 60Q60 38 95 60L91 51Q60 31 29 51Z" fill="#fff"/><circle cx="44" cy="74" r="15" fill="#fff"/><circle cx="77" cy="72" r="12" fill="#fff"/><path d="M34 93Q60 104 88 88Q84 113 60 113Q40 113 34 93Z" fill="#7d0b14"/><path d="M58 112C56 102 74 98 77 107C79 113 76 120 69 120C62 120 59 117 58 112Z" fill="#ff7d8a"/></g><g fill="#2a0a0c" font-family="Futura,Avenir Next,system-ui,sans-serif" font-weight="700" text-anchor="middle"><text x="44" y="82" font-size="23" transform="rotate(-14 44 74)">2</text><text x="77" y="78.5" font-size="18" transform="rotate(16 77 72)">2</text></g></svg>`;
function brand(cls){const b=el('div','brand '+(cls||'')),w=el('div'),n=el('div','bn'),m=el('span','bm');b.innerHTML=LOGO;[...'Matto'].forEach((x,i)=>{const s=el('span','',x);s.style.transform='rotate('+[-9,7,-6,9,-8][i]+'deg) translateY('+[0,-6,4,-5,3][i]+'%)';m.append(s)});m.setAttribute('aria-hidden','true');n.setAttribute('role','img');n.setAttribute('aria-label','Il Tombolaio Matto');n.append(el('span','bt','Il Tombolaio '),m);w.append(n,el('div','by','di FrancescoB e Rinox'));b.append(w);return b}
document.querySelectorAll('[data-brand]').forEach(x=>x.replaceWith(brand(x.dataset.brand)));

const K='%%KEY%%';const WEB=!!'%%WEB%%';let D,auto=false,timer,voice=true,spoken=null,busy=false,ready=false;
const op=(o,b)=>post('/api/host',{k:K,op:o,...b}).catch(()=>{$('off').hidden=false});
const board=$('board'),cell={};
for(let n=1;n<=90;n++){const c=el('div','',n),r=Math.floor((n-1)/10),k=(n-1)%10;c.style.gridRow=r+1+Math.floor(r/3);c.style.gridColumn=k+1+(k>4?1:0);board.append(c);cell[n]=c}
function qr(box,t){if(box.dataset.t===t)return;box.dataset.t=t;const q=qrcode(0,'M');q.addData(unescape(encodeURIComponent(t)));q.make();box.querySelector('.b').innerHTML=q.createSvgTag({cellSize:8,margin:24,scalable:true})}
// Voce: scelta e ricordata su questo dispositivo
const VS={name:'',rate:.9,sm:true,chi:'matto',batt:true};try{Object.assign(VS,JSON.parse(localStorage.getItem('tombola-voce'))||{})}catch(e){}
const rank=v=>/premium|enhanced|ottimizzat|avanzat|natural|neural|siri/i.test(v.name+v.voiceURI)?0:/google/i.test(v.name)?1:/federica|emma|paola|luca|alice|elsa|isabella|diego|cosimo/i.test(v.name)?2:/eddy|flo|grandma|grandpa|nonn|reed|rocko|sandy|shelley/i.test(v.name)?4:3;
const voices=()=>window.speechSynthesis?speechSynthesis.getVoices().filter(v=>/^it\b/i.test(v.lang)).sort((a,b)=>rank(a)-rank(b)):[];
const ACC=[[/totano/gi,'tòtano'],[/nacchere/gi,'nàcchere'],[/\bbotte\b/gi,'bòtte'],[/\bcollo\b/gi,'còllo']];
const pick=a=>a[Math.floor(Math.random()*a.length)];
// Personaggi registrati: un file per ciascuno, scaricato una volta e tenuto in memoria
const VOCI=[["matto", "Il Tombolaio Matto (cambia sempre voce)"], ["nicola", "Nicola"], ["sara", "Sara"], ["nonna", "Nonna Concetta"], ["ubriaco", "’O mbriaco"], ["lord", "Il lord inglese"], ["america", "Lo zio d’America"], ["madame", "Madame da Parigi"], ["torero", "Il torero"], ["orco", "L’orco"], ["scoiattolo", "Lo scoiattolo"], ["robot", "Il robottino"]];
const BATT=['Chi ce l’ha? Chi ce l’ha?','Mamma mia, che numero!','Scuotete il panariello!','Piano, piano, non spingete!','E qualcuno già suda!','Occhio alla cartella!','Questo lo aspettavano in tanti!','Zitti tutti, che qua si vince!'];
const FATTE=['E chi lo ferma più!','Che fortuna sfacciata!','Fate un applauso!','E gli altri, muti!','Offre da bere a tutti! Scherzo.'];
const AU=new Audio(),packs={};let coda=[],turno=0;
function pack(id){return packs[id]||(packs[id]=fetch('/voci/'+id+'.bin').then(r=>{if(!r.ok)throw 0;return r.arrayBuffer()}).then(b=>{const n=new DataView(b).getUint32(0,true),ix=JSON.parse(new TextDecoder().decode(new Uint8Array(b,4,n))),o={};for(const k in ix)o[k]=URL.createObjectURL(new Blob([new Uint8Array(b,4+n+ix[k][0],ix[k][1])],{type:'audio/mpeg'}));return o}).catch(e=>{delete packs[id];throw e}))}
function zitto(){turno++;coda=[];AU.pause();if(window.speechSynthesis)speechSynthesis.cancel()}
function avanti(){const u=coda.shift();if(!u)return;AU.src=u;AU.playbackRate=Math.max(.6,Math.min(1.5,VS.rate/.9));AU.play().catch(()=>{})}
AU.onended=avanti;AU.onerror=avanti;
// parts: [codice della registrazione, testo per la voce del dispositivo]
async function say(parts,force){if(!voice&&!force)return;zitto();const t=turno;if(VS.chi!=='sistema')try{const o=await pack(VS.chi);if(t!==turno)return;coda=parts.map(p=>o[p[0]]).filter(Boolean);avanti();return}catch(e){}
 if(t!==turno||!window.speechSynthesis)return;const l=voices(),v=l.find(v=>v.voiceURI===VS.name)||l[0];for(let[,s]of parts){for(const[a,b]of ACC)s=s.replace(a,b);const u=new SpeechSynthesisUtterance(s);u.lang='it-IT';u.rate=VS.rate;if(v)u.voice=v;speechSynthesis.speak(u)}}
function vinto(stage,who){const i=Math.floor(Math.random()*FATTE.length),a=[['a'+stage,['Ambo','Terna','Quaterna','Cinquina','Tombola','Tombolino'][stage]+' per '+who+'!']];if(VS.batt)a.push(['f'+i,FATTE[i]]);return a}
function phrase(n,stage,who,sm){const a=[['n'+n,n+(n>10?', '+String(n).split('').join(' '):'')+'.']];if(sm&&VS.sm)a.push(['s'+n,SM[n-1][1]+'.']);
 if(stage>=0)a.push(...vinto(stage,who));
 else if(VS.batt){if(n===22)a.push(['m22','È uscito il matto! Eccomi qua!']);else if(Math.random()<.3){const i=Math.floor(Math.random()*BATT.length);a.push(['b'+i,BATT[i]])}}return a}
function voiceList(){const l=voices(),s=$('vs');s.replaceChildren(...l.map(v=>{const o=el('option','',v.name);o.value=v.voiceURI;return o}));if(!l.length)s.append(el('option','','Nessuna voce italiana trovata'));s.disabled=!l.length;s.value=(l.find(v=>v.voiceURI===VS.name)||l[0]||{}).voiceURI||s.value}
function voiceSet(){$('vr').value=VS.rate;$('vm').checked=VS.sm;$('vj').checked=VS.batt;const L=[...VOCI,['sistema','Voce del dispositivo']];if(!L.some(x=>x[0]===VS.chi))VS.chi='matto';$('vc').replaceChildren(...L.map(([k,c])=>{const o=el('option','',c);o.value=k;return o}));$('vc').value=VS.chi;const base=()=>{$('vs').parentNode.hidden=VS.chi!=='sistema'};base();if(VS.chi!=='sistema')pack(VS.chi).catch(()=>{});const keep=()=>{try{localStorage.setItem('tombola-voce',JSON.stringify(VS))}catch(e){}},test=()=>say(phrase(pick([22,38,48,57,67,71,90]),-1,'',true),true);
 $('vc').onchange=()=>{VS.chi=$('vc').value;keep();base();sblocca();test()};$('vj').onchange=()=>{VS.batt=$('vj').checked;keep()};
 $('vs').onchange=()=>{VS.name=$('vs').value;keep();test()};$('vr').onchange=()=>{VS.rate=+$('vr').value;keep();test()};$('vm').onchange=()=>{VS.sm=$('vm').checked;keep()};$('vt').onclick=()=>{sblocca();test()};voiceList();if(window.speechSynthesis)speechSynthesis.onvoiceschanged=voiceList}
// iPhone e Mac fanno partire l'audio solo dopo un tocco: lo si sblocca una volta con un silenzio
let sbl=0;function sblocca(){if(sbl)return;sbl=1;try{if(navigator.audioSession)navigator.audioSession.type='playback'}catch(e){}AU.src='data:audio/wav;base64,UklGRiYAAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YQIAAACAgA==';AU.play().catch(()=>{sbl=0})}
addEventListener('keydown',()=>sblocca(),{once:true});
voiceSet();
const over=()=>D.stage>=D.prizes.length||D.drawn.length>=90;
async function next(){if(busy||!D||over())return;if(!$('pq').hidden)return;if(D.alert){await op('ok');return}busy=true;await op('draw',{seen:D.drawn.length});busy=false}
function plan(){clearTimeout(timer);if(auto&&D&&!D.alert&&!over())timer=setTimeout(next,Math.max(3,+$('sec').value||8)*1000)}
function setAuto(v){auto=v;$('auto').textContent=v?'Ferma':'Automatico';$('auto').className=v?'go':'';plan()}
let primed=0;const prime=()=>{if(!primed&&window.speechSynthesis){primed=1;speechSynthesis.speak(new SpeechSynthesisUtterance(' '))}sblocca()};if(!document.documentElement.requestFullscreen)$('full').hidden=true;
$('draw').onclick=()=>{prime();next()};$('auto').onclick=()=>{prime();setAuto(!auto);if(auto)next()};$('sec').onchange=plan;
$('voice').onclick=()=>{voice=!voice;voice?sblocca():zitto();lab()};function lab(){$('voice').textContent=voice?'Voce accesa':'Voce spenta'}lab();
$('ok').onclick=()=>op('ok');$('cc').onclick=()=>{prime();op('paper',{stage:D.stage})};$('uc').onclick=()=>op('unpaper');$('ko').onclick=()=>op('kickoff');
let zs=0;$('kz').onclick=()=>{const b=$('kz');if(zs){clearTimeout(zs);zs=0;b.textContent='Azzera le cartelle di tutti';return op('zero')}b.textContent='Sicuro? Premi ancora';zs=setTimeout(()=>{zs=0;b.textContent='Azzera le cartelle di tutti'},4000)};
let km=0;$('km').onclick=()=>{const b=$('km');if(km){clearTimeout(km);km=0;b.textContent='Mischia le cartelle di tutti';return op('shuffle')}b.textContent='Cambio i numeri a tutti: premi ancora';km=setTimeout(()=>{km=0;b.textContent='Mischia le cartelle di tutti'},4000)};
// come op, ma restituisce l'errore da mostrare
const chiedi=(o,b)=>post('/api/host',{k:K,op:o,...b}),err=(i,t)=>{$(i).textContent=t||'';$(i).hidden=!t},guasto=x=>x instanceof TypeError?'Connessione assente. Riprova.':x.message;
let PQ=null,pvT=0,pvN=0;
function personal(p){PQ=p.id;$('px').value='';err('pe');$('pv').replaceChildren();if(D.url)qr($('pq'),D.url+'/#g='+p.id);$('pq').hidden=false;scheda();$('pk').focus()}
function scheda(){if($('pq').hidden)return;const p=D.players.find(p=>p.id===PQ),on=D.drawn.length>0;if(!p){$('pq').hidden=true;return}$('pn').textContent=p.name;$('pf').hidden=on;if(on)$('pv').replaceChildren();
 const key=p.id+p.cards+on;if($('pc').dataset.k===key)return;$('pc').dataset.k=key;$('pc').replaceChildren(...(p.cards.length?p.cards.map(c=>{if(on)return el('b','','n. '+c);const b=el('button','','n. '+c+' ×');b.setAttribute('aria-label','Togli la cartella '+c);b.onclick=()=>{if(b.className)return op('take',{id:p.id,card:c});b.className='sure';b.textContent='Togli la '+c+'?'};return b}):[el('span','','Nessuna cartella')]))}
$('pk').onclick=()=>{$('pq').hidden=true;PQ=null};
$('pf').onsubmit=async e=>{e.preventDefault();err('pe');try{await chiedi('give',{id:PQ,nums:$('px').value});$('px').value='';pvN++;$('pv').replaceChildren()}catch(x){err('pe',guasto(x))}$('px').focus()};
$('px').oninput=()=>{err('pe');clearTimeout(pvT);const n=($('px').value.match(/\d+/g)||[]).pop(),t=++pvN;if(!n){$('pv').replaceChildren();return}pvT=setTimeout(async()=>{try{const d=await chiedi('see',{card:Math.min(+n,9999)});if(t!==pvN)return;if(d.card!==+n){$('pv').replaceChildren(el('p','','Le cartelle vanno da 1 a '+d.card+'.'));return}const b=el('table');d.grid.forEach(r=>{const tr=b.insertRow();r.forEach(v=>{const c=tr.insertCell();c.textContent=v||'';if(!v)c.className='e'})});$('pv').replaceChildren(el('p','','Cartella n. '+d.card+(d.owner?': è già di '+d.owner:': libera')),b)}catch(x){}},250)};
$('ad').onsubmit=async e=>{e.preventDefault();const name=$('an').value.trim();if(!name)return;err('ae');try{await chiedi('add',{name,n:$('ac').value,nums:$('az').value});$('an').value=$('az').value='';$('ac').value=1;$('an').focus()}catch(x){err('ae',guasto(x))}};
$('az').oninput=()=>{err('ae');const n=new Set($('az').value.match(/\d+/g)||[]).size;if(n)$('ac').value=n};
$('full').onclick=()=>document.fullscreenElement?document.exitFullscreen():document.documentElement.requestFullscreen&&document.documentElement.requestFullscreen();
let sure;$('new').onclick=()=>{const b=$('new');if(D.drawn.length&&!over()&&!sure){b.textContent='Sicuro? Premi ancora';sure=setTimeout(()=>{sure=0;b.textContent='Nuova partita'},4000);return}clearTimeout(sure);sure=0;b.textContent='Nuova partita';setAuto(false);op('new')};
document.addEventListener('keydown',e=>{if(e.code==='Space'&&!e.repeat&&!/INPUT|BUTTON|SUMMARY/.test(e.target.tagName)){e.preventDefault();next()}});
function form(){const c=D.cfg,f=$('cfg'),inp=(id,t,v,type)=>{const l=el('label',type==='checkbox'?'k':''),i=el('input');i.id=id;i.type=type||'text';if(type==='checkbox'){i.checked=v;l.append(i,t)}else{i.value=v;l.append(t,i)}f.append(l);return i};
 ['ambo','terna','quaterna','cinquina','tombola','tombolino'].forEach((n,i)=>inp('p'+i,'Premio per '+n,c.prizes[i]).maxLength=40);
 inp('tb','Gioca anche il tombolino (seconda tombola)',c.tombolino,'checkbox');inp('bn','Gioca anche il tabellone: può vincere i premi con i suoi 6 riquadri',c.banco,'checkbox');inp('so','Mostra la smorfia',c.smorfia,'checkbox');
 inp('as','Le cartelle le assegno io (il cliente mette solo il nome)',c.assign,'checkbox');const m=inp('mx','Se le sceglie il cliente: massimo per telefono',c.max,'number');m.min=1;m.max=24;inp('ss','Nome del Wi‑Fi (per il codice di accesso)',c.ssid).maxLength=32;inp('wp','Password del Wi‑Fi dei clienti',c.wifi).maxLength=63;
 f.onsubmit=e=>e.preventDefault();f.onchange=()=>op('cfg',{max:$('mx').value,ssid:$('ss').value,wifi:$('wp').value,prizes:[0,1,2,3,4,5].map(i=>$('p'+i).value),tombolino:$('tb').checked,banco:$('bn').checked,smorfia:$('so').checked,assign:$('as').checked})}
function draw(){
 const on=D.drawn.length>0,last=D.drawn[D.drawn.length-1],end=over();
 $('app').className=on?'on':'';$('lobby').hidden=on;board.hidden=$('gb').hidden=!on;$('last').hidden=!on;
 if(!on){const w=D.cfg.ssid,e=s=>s.replace(/([\\;,:"])/g,'\\$1');$('qw').hidden=!w;if(w){qr($('qw'),'WIFI:T:'+(D.cfg.wifi?'WPA':'nopass')+';S:'+e(w)+';'+(D.cfg.wifi?'P:'+e(D.cfg.wifi)+';':'')+';');$('qw').querySelector('p').textContent='Rete: '+w}
  $('qg').querySelector('h2').textContent=w?'2. Prendi le cartelle':'Prendi le cartelle';if(D.url)qr($('qg'),D.url);$('qg').querySelector('p').textContent=D.url||'Collega il Mac al Wi‑Fi del bar: il codice appare qui.'}
 else{const s=new Set(D.drawn);for(let n=1;n<=90;n++)cell[n].className=n===last?'last':s.has(n)?'on':'';$('num').textContent=last;$('sm').textContent=D.smorfia?SM[last-1][0]:'';$('it').textContent=D.smorfia?SM[last-1][1]:'';$('prev').replaceChildren(...D.drawn.slice(-6,-1).reverse().map(n=>el('span','',n)))}
 const no=D.players.filter(p=>!p.want).length,cards=D.players.reduce((a,p)=>a+p.n,0);
 $('draw').textContent=end?'Partita finita':on?'Estrai (barra spazio)':cards?'Inizia la partita':'Inizia solo tabellone';$('draw').disabled=$('auto').disabled=end;$('cc').hidden=!on||end||D.alert;if(!end)$('cc').textContent=D.prizes[D.stage].name+' su cartella di carta';
 for(const[i,k]of[['tb','tombolino'],['bn','banco']])if($(i)){$(i).disabled=on;if(on)$(i).checked=!!D.cfg[k]}
 $('pz').replaceChildren(...D.prizes.map((p,i)=>{const l=el('li',i===D.stage?'now':i<D.stage?'done':'');const w=D.wins.find(w=>w.stage===i);l.append(el('span','',p.name),el('span','',w?[...new Set(w.who.map(x=>x.name))].join(', '):p.what));return l}));
 $('ps').textContent=D.players.length+(D.players.length===1?' giocatore, ':' giocatori, ')+cards+(cards===1?' cartella':' cartelle')+(D.banco?' + tabellone':'')+(no?' – '+no+' senza':'');$('kz').hidden=$('km').hidden=on||!cards;scheda();
 $('pl').replaceChildren(...D.players.map(p=>{const l=el('li',p.want?'':'z'),n=el('button','nm'+(p.on?'':' x'),p.name+(p.on?'':' (non collegato)'));if(p.cards.length)n.append(el('small','','n. '+p.cards.join(', ')));n.title='Scegli i numeri delle cartelle e mostra il QR';n.onclick=()=>personal(p);l.append(n);
  const b=(t,a,f)=>{const x=el('button','',t);x.setAttribute('aria-label',a+' '+p.name);x.onclick=f;return x};
  if(on)l.append(el('b','',p.n));else{const m=b('−','Una cartella in meno a',()=>op('cards',{id:p.id,n:p.want-1}));m.disabled=p.want<1;const a=b('+','Una cartella in più a',()=>op('cards',{id:p.id,n:p.want+1}));a.disabled=p.want>=24;const x=b('×','Togli',()=>{if(x.dataset.s)return op('kick',{id:p.id});x.dataset.s=1;x.textContent='Togli?'});l.append(m,el('b','',p.n),a,x)}return l}));
 $('ko').hidden=on||D.players.every(p=>p.on);
 $('win').hidden=!D.alert;const w=D.wins[D.wins.length-1];
 if(D.alert&&w){$('win').querySelector('h1').textContent=D.prizes[w.stage].name+'!';const nm=[...new Set(w.who.map(x=>x.name))];$('wn').textContent=nm.join(', ')+(w.prize?' – '+w.prize:'');const s=new Set(D.drawn);
  $('uc').hidden=w.who[0].card!=='C';$('wc').replaceChildren(...w.who.filter(x=>x.card!=='C').slice(0,4).map(x=>{const t=el('table'),cp=el('caption');cp.append(brand(),el('div','',x.card[0]==='T'?'Riquadro '+x.card.slice(1)+' del tabellone':'Cartella n. '+x.card+' di '+x.name));t.append(cp);x.grid.forEach(r=>{const tr=t.insertRow();r.forEach(n=>{const c=tr.insertCell();c.textContent=n||'';c.className=n?s.has(n)?'on':'':'e'})});return t}))}
 const tag=D.game+D.drawn.length,wk=D.game+D.wins.length;if(draw.w&&draw.w!==wk&&spoken===tag&&D.alert&&w)say(vinto(w.stage,'una cartella di carta'));draw.w=wk;if(spoken!==null&&spoken!==tag&&on)say(phrase(last,D.alert&&w?w.stage:-1,w?[...new Set(w.who.map(x=>x.name))].join(' e '):'',D.smorfia));
 const go=spoken!==tag||draw.al!==D.alert;spoken=tag;draw.al=D.alert;if(go)plan();
}
let es,heard=0,shown='',lost=0,bk=0;
const bget=()=>{try{const b=JSON.parse(localStorage.getItem('tombola-backup'));return b&&Date.now()-b.t<432e5?b.s:null}catch(e){return null}};
function backup(){if(!WEB)return;clearTimeout(bk);bk=setTimeout(()=>fetch('/backup?k='+K).then(r=>r.ok?r.json():null).then(s=>{if(s)localStorage.setItem('tombola-backup',JSON.stringify({t:Date.now(),s}))}).catch(()=>{}),800)}
function connect(){lost=0;if(es)es.close();heard=Date.now();es=new EventSource('/host-events?k='+encodeURIComponent(K));
 es.onmessage=e=>{heard=Date.now();const d=JSON.parse(e.data);if(d.fresh){op('restore',{s:bget()});return}$('off').hidden=true;D=d;if(!ready){ready=true;form()}if(e.data!==shown){shown=e.data;draw();backup()}};
 es.onerror=again}
function again(){if(lost)return;es.close();lost=setTimeout(async function re(){$('off').hidden=false;try{const r=await(await fetch('/ping?k='+encodeURIComponent(K))).json();r.ok?connect():location.reload()}catch(e){lost=setTimeout(re,2000)}},1200)}
setInterval(()=>{if(!lost&&Date.now()-heard>28000)again()},4000);
if(WEB)setInterval(()=>fetch('/ping').catch(()=>{}),240000);
const awake=()=>{if(!document.hidden&&navigator.wakeLock)navigator.wakeLock.request('screen').catch(()=>{})};document.addEventListener('visibilitychange',awake);awake();
connect();
setAuto(false);
</script></body></html>
'''

if __name__ == "__main__":
    main()
