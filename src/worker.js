// Tombola del bar - versione online per Cloudflare Workers (piano gratuito).
// Tutta la partita vive in un solo Durable Object, che la salva e la trasmette in diretta ai telefoni.
import { DurableObject } from "cloudflare:workers";
import PHONE from "./phone.html";
import HOST from "./host.html";
import LOGIN from "./login.html";
import { TOTAL, blank, catalog, clamp, draw, drop, free, give, hex, mix, own, paper, setCards, stages, text, unpaper, wanted } from "./rules.js";

const PRIZES = ["Ambo", "Terna", "Quaterna", "Cinquina", "Tombola", "Tombolino"];
const MAX_PLAYERS = 300, MAX_CARDS = 24, MAX_STREAMS = 800;
const enc = new TextEncoder();

export default {
  fetch(req, env) {
    return env.TOMBOLA.get(env.TOMBOLA.idFromName("bar")).fetch(req);
  },
};

function freeName(S, base) {
  const used = new Set(Object.values(S.players).map((p) => p.name.toLowerCase()));
  let name = base;
  for (let i = 2; used.has(name.toLowerCase()); i++) name = `${base} ${i}`;
  return name;
}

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

// ---------- partita ----------
export class Tombola extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    this.streams = new Set();
    this.fails = [];
    this.beat = null;
    ctx.blockConcurrencyWhile(async () => {
      const s = await ctx.storage.get("state");
      this.S = s ? JSON.parse(s) : blank();
      this.S.cat = JSON.parse((await ctx.storage.get("cat")) || "null");
      if (!this.S.cat) { catalog(this.S); await ctx.storage.put("cat", JSON.stringify(this.S.cat)); }
      this.auth = (await ctx.storage.get("auth")) || null;   // { salt, hash, key }
    });
  }

  changed(save = true) {
    if (save) this.ctx.storage.put("state", JSON.stringify({ ...this.S, cat: undefined }));
    this.push();
  }

  // ---- diretta ----
  push() {
    let host = null;
    for (const c of [...this.streams]) {
      try {
        if (c.ctrl.desiredSize < -200) throw 0;              // telefono che non legge piu'
        const d = c.pid === null ? (host ??= this.viewHost()) : this.viewPlayer(c.pid);
        c.ctrl.enqueue(enc.encode(`data: ${JSON.stringify({ ...d, ...(c.pid === null ? { url: c.origin } : {}) })}\n\n`));
        if (d.gone) this.drop(c, true);
      } catch { this.drop(c, true); }
    }
  }
  drop(c, close) {
    if (!this.streams.delete(c)) return;
    if (close) try { c.ctrl.close(); } catch {}
    if (!this.streams.size) { clearInterval(this.beat); this.beat = null; }
    else if (c.pid !== null) this.later();
  }
  later() {                                                   // aggiorna chi e' collegato, senza raffiche
    if (this.timer) return;
    this.timer = setTimeout(() => { this.timer = null; this.push(); }, 150);
  }
  stream(pid, origin, signal) {
    if (this.streams.size >= MAX_STREAMS) return json({ error: "Troppi collegamenti." }, 503);
    const c = { pid, origin, ctrl: null };
    const body = new ReadableStream({ start: (ctrl) => { c.ctrl = ctrl; }, cancel: () => this.drop(c, false) });
    this.streams.add(c);
    signal?.addEventListener("abort", () => this.drop(c, true));
    this.beat ??= setInterval(() => this.push(), 12000);
    const d = pid === null ? { ...this.viewHost(), url: origin } : this.viewPlayer(pid);
    c.ctrl.enqueue(enc.encode(`data: ${JSON.stringify(d)}\n\n`));
    if (d.gone) this.drop(c, true); else if (pid !== null) this.later();
    return new Response(body, { headers: { ...HEAD, "Content-Type": "text/event-stream; charset=utf-8" } });
  }

  // ---- viste ----
  common() {
    const S = this.S, c = S.cfg;
    return { game: S.game, num: S.num, drawn: S.drawn, stage: S.stage, alert: S.alert, smorfia: c.smorfia, max: c.max, assign: c.assign, banco: !!c.banco,
      prizes: PRIZES.slice(0, stages(S)).map((name, i) => ({ name, what: c.prizes[i] })) };
  }
  viewPlayer(pid) {
    const S = this.S, p = own(S.players, pid);
    if (!p) return { gone: true };
    return { ...this.common(), name: p.name, want: p.want, cards: p.cards.map((id) => ({ id, g: S.cards[id] })),
      wins: S.wins.map((w) => ({ stage: w.stage, n: w.n, what: w.prize, who: w.who.map((x) => ({ name: x.name, card: x.card, me: x.pid === pid })) })) };
  }
  viewHost() {
    const on = new Set([...this.streams].map((c) => c.pid));
    return { ...this.common(), wins: this.S.wins, cfg: this.S.cfg,
      players: Object.entries(this.S.players).map(([id, p]) => ({ id, name: p.name, n: p.cards.length, cards: p.cards, want: p.want, on: on.has(id) })) };
  }

  // ---- comandi ----
  player(path, b) {
    const S = this.S;
    if (path === "/api/join") {
      if (!this.auth) return json({ error: "Il tabellone non è ancora aperto. Riprova tra poco." }, 409);
      const name = text(b.name, 18);
      if (!name) return json({ error: "Scrivi il tuo nome." }, 400);
      if (Object.keys(S.players).length >= MAX_PLAYERS) return json({ error: "Siamo al completo." }, 409);
      const pid = hex(12), p = { name: freeName(S, name), want: S.cfg.assign ? 0 : clamp(b.n, 1, S.cfg.max), cards: [] };
      S.players[pid] = p;
      if (!S.drawn.length) setCards(S, p, p.want);
      this.changed();
      return json({ pid });
    }
    const p = own(S.players, b.pid);
    if (!p) return json({ error: "Giocatore non trovato." }, 404);
    if (path === "/api/cards") {
      if (S.cfg.assign) return json({ error: "Le cartelle le assegna il banco." }, 403);
      p.want = clamp(b.n, 1, S.cfg.max);
      if (!S.drawn.length) setCards(S, p, p.want);
    } else if (path === "/api/reroll") {
      if (S.drawn.length) return json({ error: "La partita è già iniziata." }, 409);
      if (S.cfg.assign) return json({ error: "Le cartelle le assegna il banco." }, 403);
      const n = p.cards.length, ids = mix(free(S)).slice(0, n);
      setCards(S, p, 0); ids.forEach((id) => give(S, p, id));
    } else return json({ error: "?" }, 404);
    this.changed();
    return json({ ok: true });
  }

  host(b) {
    const S = this.S, p = own(S.players, b.id), idle = !S.drawn.length;
    let r = { ok: true };
    if (b.op === "draw") { if (b.seen === S.drawn.length) draw(S); }   // evita la doppia estrazione
    else if (b.op === "ok") S.alert = false;
    else if (b.op === "paper") { if (b.stage === S.stage) paper(S); }   // "stage" evita di segnarne due
    else if (b.op === "unpaper") unpaper(S);
    else if (b.op === "new") {
      Object.assign(S, { game: hex(4), num: S.num + 1, drawn: [], stage: 0, wins: [], alert: false });
      for (const q of Object.values(S.players)) setCards(S, q, q.want);   // ognuno tiene i suoi numeri
    } else if (b.op === "add") {
      const name = text(b.name, 18);
      if (!name || Object.keys(S.players).length >= MAX_PLAYERS) return json({ error: "Nome mancante o tavolo al completo." }, 400);
      const w = wanted(S, b.nums);
      if (w.error) return json(w, 409);
      if (w.nums.length > MAX_CARDS) return json({ error: `Al massimo ${MAX_CARDS} cartelle a testa.` }, 409);
      if (w.nums.length && !idle) return json({ error: "Le cartelle si scelgono prima di iniziare la partita." }, 409);
      const id = hex(12), q = (S.players[id] = { name: freeName(S, name), want: w.nums.length || clamp(b.n, 0, MAX_CARDS), cards: [] });
      w.nums.forEach((n) => give(S, q, n));
      if (idle) setCards(S, q, q.want);
      r = { id };
    } else if (b.op === "see") {                                     // anteprima di una cartella
      const n = clamp(b.card, 0, TOTAL), o = Object.values(S.players).find((q) => q.cards.includes(String(n)));
      return n ? json({ card: n, grid: S.cat[n - 1], owner: o ? o.name : "" }) : json({ error: `Scegli da 1 a ${TOTAL}.` }, 400);
    } else if (b.op === "give" && p) {
      const w = wanted(S, b.nums);
      if (!idle) return json({ error: "Le cartelle si scelgono prima di iniziare la partita." }, 409);
      if (w.error || !w.nums.length) return json({ error: w.error || "Scrivi il numero della cartella." }, 409);
      if (p.cards.length + w.nums.length > MAX_CARDS) return json({ error: `Al massimo ${MAX_CARDS} cartelle a testa.` }, 409);
      w.nums.forEach((n) => give(S, p, n));
      p.want = p.cards.length;
    } else if (b.op === "take" && p) {
      if (idle && p.cards.includes(String(b.card))) { drop(S, p, String(b.card)); p.want = p.cards.length; }
    } else if (b.op === "shuffle") {
      if (idle) {
        const ids = mix(Array.from({ length: TOTAL }, (_, i) => i + 1));
        S.cards = {};
        for (const q of Object.values(S.players)) { const n = q.cards.length; q.cards = []; for (let i = 0; i < n; i++) give(S, q, ids.pop()); }
      }
    } else if (b.op === "zero") for (const q of Object.values(S.players)) { q.want = 0; if (idle) setCards(S, q, 0); }
    else if (b.op === "cards" && p) { p.want = clamp(b.n, 0, MAX_CARDS); if (idle) setCards(S, p, p.want); }
    else if (b.op === "kick" && p) { setCards(S, p, 0); delete S.players[b.id]; }
    else if (b.op === "kickoff") {
      for (const q of this.viewHost().players) if (!q.on) { setCards(S, S.players[q.id], 0); delete S.players[q.id]; }
    } else if (b.op === "cfg") {
      const c = S.cfg, pr = Array.isArray(b.prizes) ? b.prizes : [];
      c.max = clamp(b.max, 1, MAX_CARDS); c.ssid = text(b.ssid, 32); c.wifi = text(b.wifi, 63);
      c.prizes = Array.from({ length: 6 }, (_, i) => text(pr[i], 40));
      c.smorfia = !!b.smorfia; c.assign = !!b.assign;
      if (idle) { c.tombolino = !!b.tombolino; c.banco = !!b.banco; }
    } else return json({ error: "?" }, 400);
    this.changed();
    return json(r);
  }

  isHost(req) {
    const m = /(?:^|;\s*)tombola=([0-9a-f]+)/.exec(req.headers.get("Cookie") || "");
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
    return json({ ok: true }, 200, { "Set-Cookie": `tombola=${this.auth.key}; Path=/; Max-Age=2592000; HttpOnly; SameSite=Strict${https ? "; Secure" : ""}` });
  }

  async fetch(req) {
    const u = new URL(req.url), path = u.pathname, q = u.searchParams;
    if (req.method === "GET" || req.method === "HEAD") {
      if (path === "/") return html(PHONE.replace("%%ASSIGN%%", this.S.cfg.assign ? "1" : ""));
      if (path === "/tabellone") return html(this.isHost(req) ? HOST.replace("%%KEY%%", this.auth.key).replace("%%WEB%%", "") : LOGIN.replace("%%NEW%%", this.auth ? "" : "1"));
      if (path === "/events") return this.stream(q.get("pid") || "", u.origin, req.signal);
      const ok = this.isHost(req) && same(q.get("k"), this.auth.key);
      if (path === "/ping") return json({ ok });
      if (path === "/host-events" && ok) return this.stream(null, u.origin, req.signal);
      return json({ error: "?" }, 404);
    }
    if (req.method !== "POST") return json({ error: "?" }, 405);
    if (Number(req.headers.get("Content-Length") || 0) > 4096) return json({ error: "?" }, 413);
    let b;
    try { const t = await req.text(); if (t.length > 4096) throw 0; b = JSON.parse(t); } catch { return json({ error: "?" }, 400); }
    if (!b || typeof b !== "object") return json({ error: "?" }, 400);
    if (path === "/api/login") return this.login(b, u.protocol === "https:");
    if (path === "/api/host") return this.isHost(req) && same(b.k, this.auth.key) ? this.host(b) : json({ error: "Non autorizzato." }, 403);
    return this.player(path, b);
  }
}
