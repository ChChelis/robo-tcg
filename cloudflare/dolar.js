// Worker do Cloudflare que responde "dolar hoje" no bot do Telegram.
// Segredo no Worker: TELEGRAM_TOKEN (o mesmo token do @tcgRSS_bot).
// Depois de publicar, abra https://SEU-WORKER.workers.dev/registrar uma vez.
// Cotação: AwesomeAPI (dólar comercial); se falhar, open.er-api.com.
const CHAT_ID = 9062933836; // só responde para você

async function hash(t) {
  const b = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(t || ""));
  return [...new Uint8Array(b)].map(x => x.toString(16).padStart(2, "0")).join("").slice(0, 48);
}

async function cotacao() {
  try {
    const r = await fetch("https://economia.awesomeapi.com.br/json/last/USD-BRL", { cf: { cacheTtl: 60 } });
    const j = (await r.json()).USDBRL;
    if (j && j.bid) return { valor: parseFloat(j.bid), quando: (j.create_date || "").slice(11, 16), fonte: "AwesomeAPI, dólar comercial" };
  } catch (e) {}
  const r = await fetch("https://open.er-api.com/v6/latest/USD");
  const j = await r.json();
  return { valor: j.rates.BRL, quando: "", fonte: "ExchangeRate-API" };
}

function numero(txt) {
  if (!txt) return null;
  let t = txt.replace(/\s/g, "");
  if (t.includes(",")) t = t.replace(/\./g, "").replace(",", ".");
  const n = parseFloat(t);
  return isFinite(n) ? n : null;
}

const brl = n => n.toLocaleString("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

async function responder(env, chat, texto) {
  await fetch(`https://api.telegram.org/bot${env.TELEGRAM_TOKEN}/sendMessage`, {
    method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify({ chat_id: chat, text: texto, parse_mode: "HTML" }),
  });
}

export default {
  async fetch(req, env) {
    const url = new URL(req.url);
    const segredo = await hash(env.TELEGRAM_TOKEN);
    const txt = h => new Response(h, { headers: { "content-type": "text/plain; charset=utf-8" } });
    if (url.pathname === "/registrar") {
      if (!env.TELEGRAM_TOKEN) return txt("Falta o segredo TELEGRAM_TOKEN no Worker.");
      const r = await fetch(`https://api.telegram.org/bot${env.TELEGRAM_TOKEN}/setWebhook`, {
        method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ url: url.origin + "/telegram", secret_token: segredo, allowed_updates: ["message"] }),
      });
      const j = await r.json();
      return txt(j.ok ? "Pronto: o bot agora responde 'dolar hoje'." : "O Telegram recusou: " + j.description);
    }
    if (url.pathname !== "/telegram" || req.method !== "POST" ||
        req.headers.get("X-Telegram-Bot-Api-Secret-Token") !== segredo) return txt("ok");
    const msg = (await req.json()).message || {};
    if (!msg.chat || msg.chat.id !== CHAT_ID) return txt("ok");
    const t = (msg.text || "").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").trim();
    const m = t.match(/^\/?dolar(?:@\w+)?(?:\s+hoje)?\s*(?:us\$|\$)?\s*([\d.,\s]*)$/);
    if (!m) {
      await responder(env, msg.chat.id, "Mande <b>dolar hoje</b> para ver a cotação, ou <b>dolar hoje 25</b> para converter US$ 25 em reais.");
      return txt("ok");
    }
    try {
      const c = await cotacao();
      const n = numero(m[1]);
      let out = `💵 <b>Dólar hoje:</b> R$ ${brl(c.valor)}` + (c.quando ? ` (às ${c.quando})` : "");
      if (n !== null) out += `\nUS$ ${brl(n)} = <b>R$ ${brl(n * c.valor)}</b>`;
      out += `\n<i>${c.fonte}</i>`;
      await responder(env, msg.chat.id, out);
    } catch (e) {
      await responder(env, msg.chat.id, "Não consegui pegar a cotação agora. Tente de novo em um minuto.");
    }
    return txt("ok");
  },
};
