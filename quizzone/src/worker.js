// Il Quizzone Matto - versione online per Cloudflare Workers (piano gratuito).
// Tutta la serata vive in un solo Durable Object, che la salva e la trasmette in diretta ai telefoni.
import { DurableObject } from "cloudflare:workers";
import PHONE from "./phone.html";
import HOST from "./host.html";
import LOGIN from "./login.html";
import { Regola, partita, vuota } from "./gioco.js";

const MAX_STREAMS = 400;
const enc = new TextEncoder();
const hex = (n) => [...crypto.getRandomValues(new Uint8Array(n))].map((x) => x.toString(16).padStart(2, "0")).join("");

export default {
  fetch(req, env) {
    return env.QUIZ.get(env.QUIZ.idFromName("bar")).fetch(req);
  },
};

async function digest(password, salt) {
  const k = await crypto.subtle.importKey("raw", enc.encode(password), "PBKDF2", false, ["deriveBits"]);
  const b = await crypto.subtle.deriveBits({ name: "PBKDF2", hash: "SHA-256", salt: enc.encode(salt), iterations: 100000 }, k, 256);
  return [...new Uint8Array(b)].map((x) => x.toString(16).padStart(2, "0")).join("");
}
function same(a, b) {
  if (typeof a !== "string" || typeof b !== "string" || a.length !== b.length) return false;
  let d = 0;
  for (let i = 0; i < a.length; i++) d |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return d === 0;
}

const HEAD = { "Cache-Control": "no-store, no-transform", "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer" };
const json = (d, status = 200, extra = {}) => new Response(JSON.stringify(d), { status, headers: { ...HEAD, "Content-Type": "application/json; charset=utf-8", ...extra } });
const html = (t) => new Response(t, { headers: { ...HEAD, "Content-Type": "text/html; charset=utf-8" } });

export class Quiz extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    this.streams = new Set();
    this.fails = [];
    this.beat = this.alarmT = this.lateT = null;
    ctx.blockConcurrencyWhile(async () => {
      const s = await ctx.storage.get("state");
      this.S = s ? JSON.parse(s) : vuota();
      this.S.mine = JSON.parse((await ctx.storage.get("mine")) || "[]");
      this.nMine = this.S.mine.length;
      this.G = partita(this.S, (pid) => [...this.streams].some((c) => c.pid === pid));
      this.auth = (await ctx.storage.get("auth")) || null;   // { salt, hash, key }
      this.arm();
    });
  }

  changed() {
    this.ctx.storage.put("state", JSON.stringify({ ...this.S, mine: undefined }));
    if (this.S.mine.length !== this.nMine) { this.nMine = this.S.mine.length; this.ctx.storage.put("mine", JSON.stringify(this.S.mine)); }
    this.arm();
    this.push();
  }
  // Un solo timer: fine del tempo, fine dell'immagine o passo automatico.
  arm() {
    clearTimeout(this.alarmT);
    const t = this.G.scade();
    if (t) this.alarmT = setTimeout(() => { if (this.G.tick()) this.changed(); else this.arm(); }, Math.max(20, t * 1000 - Date.now()));
  }

  // ---- diretta ----
  view(c) {
    return c.pid === null ? { ...this.G.vHost(), url: c.origin } : this.G.vPlayer(c.pid);
  }
  push() {
    let host = null;
    for (const c of [...this.streams]) {
      try {
        if (c.ctrl.desiredSize < -200) throw 0;              // telefono che non legge piu'
        const d = c.pid === null ? { ...(host ??= this.G.vHost()), url: c.origin } : this.G.vPlayer(c.pid);
        c.ctrl.enqueue(enc.encode(`data: ${JSON.stringify(d)}\n\n`));
        if (d.gone) this.drop(c, true);
      } catch { this.drop(c, true); }
    }
  }
  drop(c, close) {
    if (!this.streams.delete(c)) return;
    if (close) try { c.ctrl.close(); } catch {}
    if (!this.streams.size) { clearInterval(this.beat); this.beat = null; } else if (c.pid !== null) this.later();
  }
  later() {                                                   // aggiorna chi e' collegato, senza raffiche
    this.lateT ??= setTimeout(() => { this.lateT = null; this.push(); }, 200);
  }
  stream(pid, origin, signal) {
    if (this.streams.size >= MAX_STREAMS) return json({ error: "Troppi collegamenti." }, 503);
    const c = { pid, origin, ctrl: null };
    const body = new ReadableStream({ start: (ctrl) => { c.ctrl = ctrl; }, cancel: () => this.drop(c, false) });
    this.streams.add(c);
    signal?.addEventListener("abort", () => this.drop(c, true));
    this.beat ??= setInterval(() => this.push(), 12000);
    const d = this.view(c);
    c.ctrl.enqueue(enc.encode(`data: ${JSON.stringify(d)}\n\n`));
    if (d.gone) this.drop(c, true); else if (pid !== null) this.later();
    return new Response(body, { headers: { ...HEAD, "Content-Type": "text/event-stream; charset=utf-8" } });
  }

  // ---- accesso ----
  isHost(req) {
    const m = /(?:^|;\s*)quizzone=([0-9a-f]+)/.exec(req.headers.get("Cookie") || "");
    return !!m && !!this.auth && same(m[1], this.auth.key);
  }
  // La prima persona che apre /tabellone sceglie la password; dopo serve quella.
  async login(b, https) {
    const pw = typeof b.password === "string" ? b.password.slice(0, 200) : "", now = Date.now();
    this.fails = this.fails.filter((t) => now - t < 60000);
    if (this.fails.length >= 10) return json({ error: "Troppi tentativi. Aspetta un minuto." }, 429);
    if (!this.auth) {
      if (pw.length < 8) return json({ error: "Servono almeno 8 caratteri." }, 400);
      const salt = hex(16), hash = await digest(pw, salt);
      if (this.auth) return json({ error: "La password è già stata scelta." }, 409);
      this.auth = { salt, hash, key: hex(32) };
      await this.ctx.storage.put("auth", this.auth);
    } else {
      this.fails.push(now);
      if (!same(await digest(pw, this.auth.salt), this.auth.hash)) return json({ error: "Password sbagliata." }, 403);
      this.fails.pop();
    }
    return json({ ok: true }, 200, { "Set-Cookie": `quizzone=${this.auth.key}; Path=/; Max-Age=2592000; HttpOnly; SameSite=Strict${https ? "; Secure" : ""}` });
  }

  async fetch(req) {
    const u = new URL(req.url), path = u.pathname, q = u.searchParams;
    if (req.method === "GET" || req.method === "HEAD") {
      if (path === "/") return html(PHONE);
      if (path === "/tabellone" || path === "/regia")
        return html(this.isHost(req) ? HOST.replaceAll("%%KEY%%", this.auth.key).replaceAll("%%WEB%%", "").replaceAll("%%MODE%%", path.slice(1)) : LOGIN.replace("%%NEW%%", this.auth ? "" : "1"));
      if (path === "/events") return this.stream(q.get("pid") || "", u.origin, req.signal);
      const ok = this.isHost(req) && same(q.get("k"), this.auth.key);
      if (path === "/ping") return json({ ok });
      if (path === "/host-events" && ok) return this.stream(null, u.origin, req.signal);
      return json({ error: "?" }, 404);
    }
    if (req.method !== "POST") return json({ error: "?" }, 405);
    const boss = path === "/api/host" && this.isHost(req), max = boss ? 1000000 : 4096;
    if (Number(req.headers.get("Content-Length") || 0) > max) return json({ error: "?" }, 413);
    let b;
    try { const t = await req.text(); if (t.length > max) throw 0; b = JSON.parse(t); } catch { return json({ error: "?" }, 400); }
    if (!b || typeof b !== "object") return json({ error: "?" }, 400);
    if (path === "/api/login") return this.login(b, u.protocol === "https:");
    if (path === "/api/host" && !(boss && same(b.k, this.auth.key))) return json({ error: "Solo dalla regia." }, 403);
    if (path !== "/api/host" && !this.auth) return json({ error: "Lo schermo del quiz non è ancora aperto. Riprova tra poco." }, 409);
    try {
      const r = boss ? this.G.host(b) : this.G.player(path, b);
      if (!["line", "mine", "find"].includes(b.op) || !boss) this.changed();
      return json(r);
    } catch (e) {
      if (e instanceof Regola) return json({ error: e.message }, 409);
      throw e;
    }
  }
}
