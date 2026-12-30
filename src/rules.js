// Cartelle, estrazione e controllo delle vincite.
// ---------- cartelle ----------
export const rnd = (n) => { const a = new Uint32Array(1), lim = 2 ** 32 - (2 ** 32 % n); do crypto.getRandomValues(a); while (a[0] >= lim); return a[0] % n; };
export const mix = (a) => { for (let i = a.length - 1; i > 0; i--) { const j = rnd(i + 1); [a[i], a[j]] = [a[j], a[i]]; } return a; };
export const hex = (n) => [...crypto.getRandomValues(new Uint8Array(n))].map((b) => b.toString(16).padStart(2, "0")).join("");

// cols: 9 liste di 1-3 numeri, 15 in tutto. Restituisce 3 righe da 9 (0 = vuota), 5 numeri per riga.
function makeCard(cols) {
  const free = [5, 5, 5], g = [0, 1, 2].map(() => Array(9).fill(0));
  mix([...Array(9).keys()]).sort((a, b) => cols[b].length - cols[a].length).forEach((c) => {
    const ns = [...cols[c]].sort((a, b) => a - b);
    mix([0, 1, 2]).sort((a, b) => free[b] - free[a]).slice(0, ns.length).sort((a, b) => a - b)
      .forEach((r, i) => { g[r][c] = ns[i]; free[r]--; });
  });
  return g;
}

// Una serie di 6 cartelle che contiene una volta sola tutti i numeri da 1 a 90.
export function makeStrip() {
  for (;;) {
    const size = Array.from({ length: 6 }, () => Array(9).fill(1)), need = Array(6).fill(6);
    let ok = true;
    for (const [c, extra] of [[8, 5], [1, 4], [2, 4], [3, 4], [4, 4], [5, 4], [6, 4], [7, 4], [0, 3]])
      for (let k = 0; k < extra && ok; k++) {
        const bag = [];
        for (let i = 0; i < 6; i++) if (need[i] && size[i][c] < 3) for (let w = 0; w < need[i] ** 2; w++) bag.push(i);
        if (!bag.length) { ok = false; break; }
        const i = bag[rnd(bag.length)];
        size[i][c]++; need[i]--;
      }
    if (!ok || need.some(Boolean)) continue;
    const cards = Array.from({ length: 6 }, () => []);
    for (let c = 0; c < 9; c++) {
      const lo = c ? c * 10 : 1, hi = c === 8 ? 90 : c * 10 + 9;
      const nums = mix(Array.from({ length: hi - lo + 1 }, (_, i) => lo + i));
      for (let i = 0; i < 6; i++) cards[i].push(nums.splice(0, size[i][c]));
    }
    return cards.map(makeCard);
  }
}

// ---------- regole ----------
export const blank = () => ({
  game: hex(4), num: 1, players: {}, cards: {}, drawn: [], stage: 0, wins: [], alert: false,
  cfg: { max: 6, ssid: "", wifi: "", prizes: Array(6).fill(""), tombolino: false, smorfia: true, assign: true, banco: false },
});
export const stages = (S) => (S.cfg.tombolino ? 6 : 5);
export const clamp = (v, lo, hi) => { const n = Math.trunc(Number(v)); return Number.isFinite(n) ? Math.max(lo, Math.min(hi, n)) : lo; };
export const text = (v, n) => String(v ?? "").replace(/[\x00-\x1f\x7f]+/g, " ").trim().slice(0, n);
export const own = (o, k) => (typeof k === "string" && Object.hasOwn(o, k) ? o[k] : null);

// Catalogo fisso: la cartella n. 12 ha sempre gli stessi numeri, in tutte le partite.
export const TOTAL = 600;
export function catalog(S) {
  if (Array.isArray(S.cat) && S.cat.length === TOTAL) return S.cat;
  const cat = [];
  while (cat.length < TOTAL) cat.push(...makeStrip());
  for (const [id, g] of Object.entries(S.cards)) if (+id >= 1 && +id <= TOTAL) cat[id - 1] = g;   // partite gia' iniziate
  S.cat = cat;
  return cat;
}
export function give(S, p, id) {
  S.cards[id] = catalog(S)[id - 1];
  p.cards.push(String(id));
}
export function drop(S, p, id) {
  p.cards = p.cards.filter((c) => c !== String(id));
  delete S.cards[id];
}
export const free = (S) => { const a = []; for (let i = 1; i <= TOTAL; i++) if (!Object.hasOwn(S.cards, i)) a.push(i); return a; };

// Porta il giocatore a n cartelle: aggiunge le prime libere o toglie le ultime date.
export function setCards(S, p, n) {
  while (p.cards.length > n) drop(S, p, p.cards.at(-1));
  for (const id of free(S)) { if (p.cards.length >= n) break; give(S, p, id); }
}

// "7, 12 33" -> [7, 12, 33]; restituisce { error } se qualcuna non si puo' dare.
export function wanted(S, v) {
  const nums = [...new Set((String(v ?? "").match(/\d+/g) || []).map(Number))].slice(0, 30);
  for (const n of nums) {
    if (n < 1 || n > TOTAL) return { error: `La cartella ${n} non esiste: scegli da 1 a ${TOTAL}.` };
    const o = Object.values(S.players).find((p) => p.cards.includes(String(n)));
    if (o) return { error: `La cartella ${n} è già di ${o.name}.` };
  }
  return { nums };
}

// I 6 riquadri del tabellone (3 righe da 5 numeri), che giocano se l'opzione "banco" e' attiva.
export const BOARD = [0, 5, 30, 35, 60, 65].map((s) => [0, 10, 20].map((r) => [1, 2, 3, 4, 5].map((c) => s + r + c)));

export function draw(S) {
  const left = [];
  for (let n = 1; n <= 90; n++) if (!S.drawn.includes(n)) left.push(n);
  if (!left.length || S.stage >= stages(S)) return;   // si gioca anche con sole cartelle di carta
  const n = left[rnd(left.length)], st = S.stage, who = [];
  S.drawn.push(n);
  S.alert = false;
  const out = new Set(S.drawn);
  const already = new Set(S.wins.filter((w) => w.stage >= 4).flatMap((w) => w.who.map((x) => x.card)));
  const check = (pid, name, card, grid) => {
    const hits = grid.map((r) => r.filter((x) => out.has(x)).length);
    const rows = st < 4 ? [0, 1, 2].filter((r) => hits[r] >= st + 2) : [0, 1, 2];
    if (st < 4 ? rows.length : hits[0] + hits[1] + hits[2] === 15 && !already.has(card))
      who.push({ pid, name, card, rows, grid });
  };
  for (const [pid, p] of Object.entries(S.players)) for (const card of p.cards) check(pid, p.name, card, S.cards[card]);
  if (S.cfg.banco) BOARD.forEach((g, i) => check("", "Il tabellone", `T${i + 1}`, g));
  if (who.length) {
    S.wins.push({ stage: st, prize: S.cfg.prizes[st], n, who });
    S.stage++;
    S.alert = true;
  }
}


// Premio vinto da una cartella di carta: lo segna chi tiene il tabellone. "C" = carta.
export function paper(S) {
  if (!S.drawn.length || S.alert || S.stage >= stages(S)) return;
  S.wins.push({ stage: S.stage, prize: S.cfg.prizes[S.stage], n: S.drawn.at(-1), who: [{ pid: "", name: "Cartella di carta", card: "C", rows: [], grid: [] }] });
  S.stage++;
  S.alert = true;
}
export function unpaper(S) {
  if (!S.alert || S.wins.at(-1)?.who[0].card !== "C") return;
  S.wins.pop();
  S.stage--;
  S.alert = false;
}
