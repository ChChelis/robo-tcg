"""Robô de TCG: resumo diário e lembretes pelo Telegram.

Uso:
  python robo.py resumo      # resumo da manhã
  python robo.py lembretes   # roda de hora em hora e avisa eventos próximos
  python robo.py teste       # resumo sem marcar nada como lido
"""
import datetime as dt
import html
import json
import os
import re
import sys
import time
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import quote, urljoin, urlparse
from zoneinfo import ZoneInfo

import requests
import yaml
from bs4 import BeautifulSoup

RAIZ = Path(__file__).parent
ESTADO = RAIZ / "estado.json"
DOCS = RAIZ / "docs"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"
S = requests.Session()
S.headers.update({"User-Agent": UA, "Accept-Language": "en-US,en;q=0.8,pt-BR;q=0.6"})

# ---------------------------------------------------------------- utilidades

def carregar_config():
    with open(RAIZ / "config.yml", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def carregar_estado():
    if ESTADO.exists():
        return json.loads(ESTADO.read_text(encoding="utf-8"))
    return {"vistos": {}, "precos": {}, "eventos_auto": {}, "avisados": [], "chat_id": None}


def salvar_estado(est):
    est.pop("_salvar_lorcana", None)
    ESTADO.write_text(json.dumps(est, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")


def baixar(url, **kw):
    r = S.get(url, timeout=25, **kw)
    r.raise_for_status()
    return r


def e(txt):
    return html.escape(str(txt), quote=False)


def tem_destaque(texto, palavras):
    t = texto.lower()
    return any(p.lower() in t for p in palavras or [])

# ---------------------------------------------------------------- notícias

DIAG = []  # linhas extras mostradas só no modo teste

MESES = r"(January|February|March|April|May|June|July|August|September|October|November|December)"


def limpar_titulo(t):
    t = re.sub(rf"^\s*{MESES}\s+\d{{1,2}},\s+\d{{4}}\s*", "", t)
    t = re.sub(r"^\s*\d{1,2}/\d{1,2}/\d{2,4}\s*", "", t)
    t = re.sub(rf"\s+(EVENTS?|NEWS|PRODUCTS?|INFORMATION)?\s*{MESES}\s+\d{{1,2}},\s+\d{{4}}\s*$", "", t, flags=re.I)
    t = re.sub(r"\s*[–—-]\s*$", "", t)
    return t if len(t) <= 110 else t[:107].rsplit(" ", 1)[0] + "…"


ESTADOS = {
    "banned": ("🚫", "banida"), "unbanned": ("🔓", "desbanida"),
    "restricted": ("⚠️", "restrita"), "unrestricted": ("🔓", "liberada da restrição"),
    "suspended": ("⏸", "suspensa"), "unsuspended": ("▶️", "volta a ser legal"),
}


def mudancas_de_lista(corpo):
    """Acha frases do tipo "Griselbrand is unbanned." (anúncios de banimento) e devolve
    linhas prontas: "🔓 Griselbrand: desbanida (Commander)". Também pega a data de validade."""
    linhas, vistas = [], set()
    padrao = re.compile(r"([A-Z][^.;:!?]{1,120}?)\s+(?:is|are)\s+(?:now\s+)?(un)?(banned|restricted|suspended)\b", re.I)
    for el in corpo.find_all(["li", "p"]):
        txt = " ".join(el.get_text(" ", strip=True).split())
        if len(txt) > 400:
            continue
        for m in padrao.finditer(txt):
            nomes = re.split(r",\s*(?:and\s+)?|\s+and\s+", m.group(1).strip())
            if any(len(n) > 60 or n.lower().startswith(("we ", "this ", "it ", "that ", "there ")) for n in nomes):
                continue
            chave = ((m.group(2) or "") + m.group(3)).lower()
            emoji, palavra = ESTADOS.get(chave, ("•", chave))
            fmt = ""
            ant = el.find_previous(["strong", "b", "h2", "h3"])
            if ant:
                at = " ".join(ant.get_text(" ", strip=True).split())
                if 2 < len(at) < 40 and not padrao.search(at):
                    fmt = re.sub(r"^(Banned|Unbanned|Restricted)\s*:\s*", "", at)
            for n in nomes:
                linha = f"{emoji} {n.strip()}: {palavra}" + (f" ({fmt})" if fmt and fmt.lower() != n.strip().lower() else "")
                if linha not in vistas:
                    vistas.add(linha)
                    linhas.append(linha)
    data = re.search(r"Effective date[:\s]+([A-Z][a-z]+ \d{1,2}, \d{4})", corpo.get_text(" ", strip=True))
    if linhas and data:
        try:
            d = dt.datetime.strptime(data.group(1), "%B %d, %Y")
            meses = "janeiro fevereiro março abril maio junho julho agosto setembro outubro novembro dezembro".split()
            linhas.append(f"📅 Vale a partir de {d.day} de {meses[d.month - 1]} de {d.year}")
        except ValueError:
            linhas.append("📅 Vale a partir de " + data.group(1))
    return linhas[:12]


def resumo_do_artigo(url):
    """Título e 1 ou 2 frases do próprio artigo (descrição da página ou 1º parágrafo)."""
    soup = BeautifulSoup(baixar(url).text, "html.parser")

    def meta(*nomes):
        for n in nomes:
            m = soup.find("meta", attrs={"property": n}) or soup.find("meta", attrs={"name": n})
            if m and m.get("content", "").strip():
                v = " ".join(html.unescape(html.unescape(m["content"])).split())
                if "official website" not in v.lower():
                    return v
        return ""
    titulo = meta("og:title", "twitter:title")
    titulo = re.sub(r"\s*[|–-]\s*(Disney Lorcana|Magic: The Gathering|MAGIC\.GG|NARUTO CARD GAME.*)$", "", titulo, flags=re.I)
    texto = meta("og:description", "description", "twitter:description")
    if len(texto) < 80:
        corpo = soup.find("article") or soup.find("main") or soup
        for p in corpo.find_all("p"):
            t = " ".join(p.get_text(" ", strip=True).split())
            if len(t) >= 80 and "cookie" not in t.lower():
                texto = t
                break
    soup_corpo = soup.find("article") or soup.find("main") or soup
    pontos = mudancas_de_lista(soup_corpo)
    if len(texto) > 320:
        corte = texto[:320]
        fim = max(corte.rfind(". "), corte.rfind("! "), corte.rfind("? "))
        texto = corte[:fim + 1] if fim > 120 else corte.rsplit(" ", 1)[0] + "…"
    return titulo, texto, pontos


GLOSSARIO = {}


def glossario(t):
    """Desfaz traduções erradas de termos de jogo (lista no config.yml)."""
    for errado, certo in GLOSSARIO.items():
        t = re.sub(rf"\b{re.escape(errado)}\b", certo, t)
    return t


def traduzir(texto, alvo="pt"):
    """Tradução grátis, sem chave: Google Tradutor (endereço público) e, se falhar, MyMemory.
    Se as duas falharem, devolve o texto original."""
    if not texto or not alvo:
        return texto
    erros = []
    for tentativa in range(3):
        try:
            r = S.get("https://translate.googleapis.com/translate_a/single",
                      params={"client": "gtx", "sl": "auto", "tl": alvo, "dt": "t", "q": texto}, timeout=20)
            r.raise_for_status()
            dados = r.json()
            if dados and dados[0]:
                if isinstance(dados[2], str) and dados[2].startswith(alvo):
                    return texto
                return glossario("".join(seg[0] for seg in dados[0] if seg and seg[0]))
        except Exception as ex:  # noqa: BLE001
            erros.append("Google " + resumo_erro(ex))
            time.sleep(2 * (tentativa + 1))
    try:
        r = S.get("https://api.mymemory.translated.net/get",
                  params={"q": texto[:480], "langpair": f"en|{alvo}"}, timeout=20)
        t = (r.json().get("responseData") or {}).get("translatedText")
        if t and "MYMEMORY WARNING" not in t:
            return glossario(html.unescape(t))
        erros.append("MyMemory " + r.text[:120])
    except Exception as ex:  # noqa: BLE001
        erros.append("MyMemory " + resumo_erro(ex))
    if not any(d.startswith("Tradução falhou") for d in DIAG):
        DIAG.append("Tradução falhou: " + " / ".join(erros))
    return texto


def links_da_pagina(url, padrao, min_partes=0):
    soup = BeautifulSoup(baixar(url).text, "html.parser")
    itens, vistos, todos = [], set(), []
    for a in soup.find_all("a", href=True):
        href = urljoin(url, a["href"].strip()).split("#")[0]
        todos.append(href)
        if padrao and padrao not in href:
            continue
        if href.rstrip("/") == url.rstrip("/"):
            continue
        if min_partes and len([x for x in urlparse(href).path.split("/") if x]) < min_partes:
            continue
        titulo = " ".join(a.get_text(" ", strip=True).split())
        if not titulo:
            titulo = (a.get("aria-label") or a.get("title") or "").strip()
        if len(titulo) < 12 or href in vistos:
            continue
        vistos.add(href)
        itens.append({"titulo": limpar_titulo(titulo), "link": href, "bruto": titulo})
    if not itens:
        amostra = list(dict.fromkeys(h for h in todos if urlparse(h).netloc == urlparse(url).netloc))[:15]
        DIAG.append(f"{url} tem {len(todos)} links; exemplos: " + " | ".join(amostra))
    return itens


def itens_rss(url):
    raiz = ET.fromstring(baixar(url).content)
    itens = []
    for it in raiz.iter():
        tag = it.tag.split("}")[-1]
        if tag not in ("item", "entry"):
            continue
        titulo, link = "", ""
        for c in it:
            ct = c.tag.split("}")[-1]
            if ct == "title":
                titulo = (c.text or "").strip()
            elif ct == "link":
                link = (c.get("href") or c.text or "").strip()
        if titulo and link:
            itens.append({"titulo": titulo[:160], "link": link})
    return itens


def coletar_noticias(cfg, est, avisos, marcar):
    por_jogo = {}
    maxn = cfg.get("resumo", {}).get("max_por_fonte", 5)
    for f in cfg.get("fontes") or []:
        nome = f.get("nome", f.get("url"))
        try:
            itens = itens_rss(f["url"]) if f.get("tipo") == "rss" else links_da_pagina(f["url"], f.get("padrao", ""), f.get("min_partes", 0))
        except Exception as ex:  # noqa: BLE001
            avisos.append(f"{nome}: não abriu ({resumo_erro(ex)})")
            continue
        fora = [x.lower() for x in f.get("excluir") or []]
        if fora:
            itens = [i for i in itens if not any(x in (i.get("bruto", "") + " " + i["link"]).lower() for x in fora)]
        if not itens:
            avisos.append(f"{nome}: abriu, mas não achei notícias (confira o padrao)")
            continue
        vistos = est["vistos"].setdefault(nome, [])
        primeira = not vistos
        novos = [i for i in itens if i["link"] not in vistos]
        if marcar:
            est["vistos"][nome] = (vistos + [i["link"] for i in novos])[-300:]
        if primeira:
            novos = novos[:3]
        for i in novos[:maxn]:
            i["fonte"] = nome
            try:
                t, texto, i["pontos"] = resumo_do_artigo(i["link"])
                if t and len(t) >= 8:
                    i["titulo"] = limpar_titulo(re.sub(r"\s*[|–-]\s*(Magic: The Gathering|Disney Lorcana.*|NARUTO.*|MAGIC\.GG)$", "", t, flags=re.I))
                i["texto"] = texto
            except Exception:  # noqa: BLE001
                i["texto"] = ""
            por_jogo.setdefault(f.get("jogo", "Outros"), []).append(i)
    return por_jogo

# ---------------------------------------------------------------- YouTube

def id_do_canal(canal):
    if canal.startswith("UC"):
        return canal
    url = "https://www.youtube.com/" + (canal if canal.startswith("@") else "@" + canal)
    txt = baixar(url, cookies={"CONSENT": "YES+1"}).text
    m = re.search(r'"(?:channelId|externalId)":"(UC[\w-]{22})"', txt) or re.search(r"channel/(UC[\w-]{22})", txt)
    if not m:
        raise ValueError("canal não encontrado")
    return m.group(1)


def inicio_live(video_id):
    txt = baixar(f"https://www.youtube.com/watch?v={video_id}", cookies={"CONSENT": "YES+1"}).text
    m = re.search(r'"scheduledStartTime":"(\d+)"', txt)
    if m:
        return dt.datetime.fromtimestamp(int(m.group(1)), dt.timezone.utc)
    return None


def coletar_youtube(cfg, est, avisos, marcar, agora):
    novos_videos = {}
    cache = est.setdefault("canais", {})
    for c in cfg.get("youtube") or []:
        nome = c.get("nome", c.get("canal"))
        try:
            cid = cache.get(c["canal"]) or id_do_canal(c["canal"])
            cache[c["canal"]] = cid
            raiz = ET.fromstring(baixar(f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}").content)
        except Exception as ex:  # noqa: BLE001
            avisos.append(f"YouTube {nome}: não abriu ({resumo_erro(ex)})")
            continue
        ns = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}
        chave = "yt:" + nome
        vistos = est["vistos"].setdefault(chave, [])
        primeira = not vistos
        for ent in raiz.findall("a:entry", ns)[:8]:
            vid = ent.findtext("yt:videoId", namespaces=ns)
            titulo = ent.findtext("a:title", namespaces=ns) or ""
            link = f"https://www.youtube.com/watch?v={vid}"
            if link in vistos:
                continue
            if marcar:
                vistos.append(link)
            try:
                ini = inicio_live(vid)
            except Exception:  # noqa: BLE001
                ini = None
            if ini and ini > agora:
                est["eventos_auto"][vid] = {
                    "nome": f"Live: {titulo}", "inicio": ini.isoformat(),
                    "jogo": c.get("jogo", ""), "link": link,
                }
            elif not primeira:
                novos_videos.setdefault(c.get("jogo", "Outros"), []).append(
                    {"titulo": titulo, "link": link, "fonte": nome})
        est["vistos"][chave] = vistos[-200:]
        n = len(raiz.findall("a:entry", ns))
        lives = sum(1 for v in est["eventos_auto"].values() if v.get("link", "").split("=")[-1] in
                    [x.findtext("yt:videoId", namespaces=ns) for x in raiz.findall("a:entry", ns)])
        DIAG.append(f"YouTube {nome}: canal {cid}, {n} vídeos no feed, {lives} live(s) futura(s)")
    return novos_videos

# ---------------------------------------------------------------- eventos

def todos_eventos(cfg, est, fuso):
    evs = []
    for i, ev in enumerate(cfg.get("eventos") or []):
        try:
            d = dt.date.fromisoformat(str(ev["data"]))
        except Exception:  # noqa: BLE001
            continue
        hora = ev.get("hora")
        if hora:
            h, m = map(int, str(hora).split(":"))
            ini = dt.datetime(d.year, d.month, d.day, h, m, tzinfo=fuso)
        else:
            ini = None
        evs.append({"id": f"cfg-{i}-{d}-{ev.get('nome','')}", "nome": ev.get("nome", "Evento"), "data": d,
                    "inicio": ini, "jogo": ev.get("jogo", ""), "local": ev.get("local", ""), "link": ev.get("link", "")})
    for vid, ev in est.get("eventos_auto", {}).items():
        ini = dt.datetime.fromisoformat(ev["inicio"]).astimezone(fuso)
        evs.append({"id": "yt-" + vid, "nome": ev["nome"], "data": ini.date(), "inicio": ini,
                    "jogo": ev.get("jogo", ""), "local": "YouTube", "link": ev.get("link", "")})
    return sorted(evs, key=lambda x: (x["data"], x["inicio"] or dt.datetime.min.replace(tzinfo=fuso)))


def gerar_ics(evs):
    linhas = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//robo-tcg//PT", "CALSCALE:GREGORIAN",
              "X-WR-CALNAME:TCG", "X-WR-TIMEZONE:America/Sao_Paulo"]
    carimbo = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    for ev in evs:
        uid = str(uuid.uuid5(uuid.NAMESPACE_URL, ev["id"])) + "@robo-tcg"
        linhas += ["BEGIN:VEVENT", f"UID:{uid}", f"DTSTAMP:{carimbo}"]
        if ev["inicio"]:
            ini = ev["inicio"].astimezone(dt.timezone.utc)
            fim = ini + dt.timedelta(hours=2)
            linhas += [f"DTSTART:{ini:%Y%m%dT%H%M%SZ}", f"DTEND:{fim:%Y%m%dT%H%M%SZ}"]
        else:
            linhas += [f"DTSTART;VALUE=DATE:{ev['data']:%Y%m%d}",
                       f"DTEND;VALUE=DATE:{ev['data'] + dt.timedelta(days=1):%Y%m%d}"]
        resumo = f"[{ev['jogo']}] {ev['nome']}" if ev["jogo"] else ev["nome"]
        linhas.append("SUMMARY:" + ics_txt(resumo))
        if ev["local"]:
            linhas.append("LOCATION:" + ics_txt(ev["local"]))
        if ev["link"]:
            linhas.append("URL:" + ev["link"])
        linhas.append("END:VEVENT")
    linhas.append("END:VCALENDAR")
    return "\r\n".join(linhas) + "\r\n"


def ics_txt(t):
    return str(t).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")

# ---------------------------------------------------------------- preços

def goldfish(cfg, avisos):
    """Lista de blocos: {"fmt", "sobe": [(nome, pct, preco)], "cai": [...]}"""
    g = (cfg.get("precos") or {}).get("goldfish") or {}
    saida = []
    for fmt in g.get("formatos") or []:
        bloco = {"fmt": fmt, "sobe": [], "cai": []}
        for lado, chave in (("winners", "sobe"), ("losers", "cai")):
            url = f"https://www.mtggoldfish.com/movers-details/paper/{fmt}/{lado}/dod"
            try:
                soup = BeautifulSoup(baixar(url).text, "html.parser")
            except Exception as ex:  # noqa: BLE001
                avisos.append(f"MTGGoldfish {fmt}: não abriu ({resumo_erro(ex)})")
                break
            for tr in soup.select("table tr"):
                cel = [" ".join(td.get_text(" ", strip=True).split()) for td in tr.find_all("td")]
                if len(cel) < 3:
                    continue
                pct = next((c for c in cel if re.fullmatch(r"[+-]?\d+(\.\d+)?%", c)), "")
                nome = max(cel, key=lambda c: len(re.sub(r"[\d.,+$%-]", "", c)))
                nome = re.sub(r"^.*?Create Price Alert\s*", "", nome)
                nome = re.sub(r"\s*#\S+", "", nome).strip()
                precos = [c for c in cel if re.fullmatch(r"\$?\s?\d[\d,]*\.\d{2}", c)]
                preco = precos[-1].replace("$", "").strip() if precos else ""
                if any(x[0] == nome for x in bloco[chave]):
                    continue
                bloco[chave].append((nome, pct, preco))
                if len(bloco[chave]) >= g.get("quantos", 3):
                    break
        if bloco["sobe"] or bloco["cai"]:
            saida.append(bloco)
    return saida


def preco_scryfall(nome):
    r = baixar("https://api.scryfall.com/cards/named?exact=" + quote(nome),
               headers={"Accept": "application/json", "User-Agent": "robo-tcg/1.0"})
    time.sleep(0.15)
    p = r.json().get("prices") or {}
    return float(p["usd"]) if p.get("usd") else None


def preco_lorcast(nome):
    r = baixar("https://api.lorcast.com/v0/cards/search?q=" + quote(nome.split(" - ")[0]),
               headers={"Accept": "application/json"})
    time.sleep(0.15)
    res = r.json().get("results") or []
    alvo = nome.lower()
    melhor = next((c for c in res if f"{c.get('name','')} - {c.get('version','')}".lower() == alvo), None)
    melhor = melhor or (res[0] if res else None)
    if not melhor:
        return None
    p = melhor.get("prices") or {}
    return float(p["usd"]) if p.get("usd") else None


def lorcana_tcgplayer(cfg, est, avisos, marcar):
    """Altas e baixas do dia na Lorcana pelo preço de mercado do TCGplayer (que a Lorcast repassa).
    Compara com o preço guardado ontem. Devolve {"sobe": [...], "cai": [...]} com (nome, pct, preco)."""
    cf = (cfg.get("precos") or {}).get("lorcana_tcgplayer") or {}
    if not cf.get("ligado", True):
        return None
    minimo = float(cf.get("min_preco", 1))
    quantos = int(cf.get("quantos", 5))
    try:
        sets = baixar("https://api.lorcast.com/v0/sets", headers={"Accept": "application/json"}).json()
        sets = sets.get("results", sets) if isinstance(sets, dict) else sets
    except Exception as ex:  # noqa: BLE001
        avisos.append(f"Lorcana (TCGplayer): não abriu ({resumo_erro(ex)})")
        return None
    atuais = {}
    for st in sets:
        try:
            cartas = baixar(f"https://api.lorcast.com/v0/sets/{st['id']}/cards",
                            headers={"Accept": "application/json"}).json()
        except Exception:  # noqa: BLE001
            continue
        time.sleep(0.12)
        cartas = cartas.get("results", cartas) if isinstance(cartas, dict) else cartas
        for c in cartas or []:
            nome = c.get("name", "") + (f" - {c['version']}" if c.get("version") else "")
            p = c.get("prices") or {}
            for campo, sufixo in (("usd", ""), ("usd_foil", " (foil)")):
                if p.get(campo):
                    atuais[f"{c.get('id')}{sufixo}"] = (nome + sufixo, float(p[campo]))
    antes = est.get("lorcana_precos") or {}
    DIAG.append(f"Lorcana (TCGplayer): {len(sets)} coleções, {len(atuais)} preços lidos, {len(antes)} guardados de antes")
    mov = []
    for k, (nome, preco) in atuais.items():
        velho = antes.get(k)
        if velho and max(velho, preco) >= minimo and velho > 0:
            mov.append((nome, (preco - velho) / velho * 100, preco))
    if marcar or not antes:
        est["lorcana_precos"] = {k: v[1] for k, v in atuais.items()}
        est["_salvar_lorcana"] = True
    sobe = sorted([m for m in mov if m[1] >= 1], key=lambda m: -m[1])[:quantos]
    cai = sorted([m for m in mov if m[1] <= -1], key=lambda m: m[1])[:quantos]
    fmt = lambda m: (m[0], f"{m[1]:+.0f}%", f"{m[2]:.2f}")  # noqa: E731
    return {"sobe": [fmt(m) for m in sobe], "cai": [fmt(m) for m in cai], "primeiro": not antes}


def minhas_cartas(cfg, est, avisos, marcar):
    pc = cfg.get("precos") or {}
    limite = float(pc.get("limite_percentual", 10))
    saida = {"Magic": [], "Lorcana": []}
    for jogo, lista, func in (("Magic", pc.get("cartas_magic"), preco_scryfall),
                              ("Lorcana", pc.get("cartas_lorcana"), preco_lorcast)):
        for nome in lista or []:
            try:
                atual = func(nome)
            except Exception as ex:  # noqa: BLE001
                avisos.append(f"Preço de {nome}: não achei ({resumo_erro(ex)})")
                continue
            if atual is None:
                continue
            chave = f"{jogo}:{nome}"
            antes = est["precos"].get(chave)
            if antes:
                var = (atual - antes) / antes * 100
                if abs(var) >= limite:
                    seta = "📈" if var > 0 else "📉"
                    saida[jogo].append(f"{seta} <b>{e(nome)}</b> {var:+.0f}% · US$ {antes:.2f} → {atual:.2f}")
            if marcar:
                est["precos"][chave] = atual
    return saida


def teste_liga(cfg, avisos):
    if not (cfg.get("precos") or {}).get("liga_teste"):
        return None
    try:
        r = S.get("https://www.ligamagic.com.br/?view=cards/card&card=Counterspell", timeout=25)
        ok = r.status_code == 200 and "cards_editions" in r.text
        return "a Liga abriu para o robô" if ok else f"a Liga bloqueou o robô (código {r.status_code})"
    except Exception as ex:  # noqa: BLE001
        return f"a Liga não abriu ({resumo_erro(ex)})"

# ---------------------------------------------------------------- Telegram

def chat_id(est):
    cid = os.environ.get("TELEGRAM_CHAT_ID") or est.get("chat_id")
    if cid:
        return cid
    tok = os.environ["TELEGRAM_TOKEN"].strip()
    eu = S.get(f"https://api.telegram.org/bot{tok}/getMe", timeout=25).json()
    if not eu.get("ok"):
        raise SystemExit(f"O Telegram recusou o token ({eu.get('description', 'sem detalhe')}). "
                         "Confira o segredo TELEGRAM_TOKEN.")
    r = S.get(f"https://api.telegram.org/bot{tok}/getUpdates", timeout=25).json()
    print(f"Bot @{eu['result'].get('username')}: {len(r.get('result', []))} mensagem(ns) recebida(s). "
          f"{'' if r.get('ok') else r.get('description', '')}")
    for u in reversed(r.get("result", [])):
        msg = u.get("message") or {}
        if (msg.get("chat") or {}).get("type") == "private":
            est["chat_id"] = msg["chat"]["id"]
            return est["chat_id"]
    raise SystemExit("Mande um 'oi' para o seu bot no Telegram e rode de novo.")


def enviar(est, texto):
    tok = (os.environ.get("TELEGRAM_TOKEN") or "").strip()
    if not tok:
        print(texto)
        return
    cid = chat_id(est)
    blocos, atual = [], ""
    for linha in texto.split("\n"):
        if len(atual) + len(linha) > 3800:
            blocos.append(atual)
            atual = ""
        atual += linha + "\n"
    blocos.append(atual)
    for b in blocos:
        for tentativa in range(4):
            try:
                r = S.post(f"https://api.telegram.org/bot{tok}/sendMessage", timeout=25, data={
                    "chat_id": cid, "text": b, "parse_mode": "HTML", "disable_web_page_preview": "true"})
                break
            except requests.exceptions.ConnectionError:
                if tentativa == 3:
                    raise
                time.sleep(5 * (tentativa + 1))
        if not r.ok:
            raise SystemExit(f"Telegram recusou: {r.text[:200]}")


def resumo_erro(ex):
    if isinstance(ex, requests.HTTPError) and ex.response is not None:
        return f"código {ex.response.status_code}"
    return type(ex).__name__

# ---------------------------------------------------------------- modos

def fmt_ev(ev):
    hora = ev["inicio"].strftime("%H:%M") if ev["inicio"] else "dia todo"
    jogo = f"[{ev['jogo']}] " if ev["jogo"] else ""
    nome = f'<a href="{e(ev["link"])}">{e(ev["nome"])}</a>' if ev["link"] else e(ev["nome"])
    return f"• {hora} {e(jogo)}{nome}"


def modo_resumo(marcar=True):
    cfg = carregar_config()
    est = carregar_estado()
    fuso = ZoneInfo(cfg.get("fuso", "America/Sao_Paulo"))
    agora = dt.datetime.now(fuso)
    avisos = []
    noticias = coletar_noticias(cfg, est, avisos, marcar)
    videos = coletar_youtube(cfg, est, avisos, marcar, agora)
    # limpa lives que já passaram há mais de 2 dias
    est["eventos_auto"] = {k: v for k, v in est.get("eventos_auto", {}).items()
                           if dt.datetime.fromisoformat(v["inicio"]) > agora - dt.timedelta(days=2)}
    alvo = (cfg.get("resumo") or {}).get("traduzir", "pt")
    GLOSSARIO.update((cfg.get("resumo") or {}).get("glossario") or {})
    for lista in list(noticias.values()) + list(videos.values()):
        for i in lista:
            i["orig"] = i["titulo"] + " " + i.get("texto", "")
            i["titulo"] = traduzir(i["titulo"], alvo)
            if i.get("texto"):
                i["texto"] = traduzir(i["texto"], alvo)
    evs = todos_eventos(cfg, est, fuso)
    gold = goldfish(cfg, avisos)
    minhas = minhas_cartas(cfg, est, avisos, marcar)
    lorc = lorcana_tcgplayer(cfg, est, avisos, marcar)
    liga = teste_liga(cfg, avisos)
    palavras = (cfg.get("resumo") or {}).get("destaque")

    hoje, amanha = agora.date(), agora.date() + dt.timedelta(days=1)
    msgs = []
    ev_hoje = [x for x in evs if x["data"] == hoje]
    ev_amanha = [x for x in evs if x["data"] == amanha]
    prox = [x for x in evs if amanha < x["data"] <= hoje + dt.timedelta(days=14)]
    if ev_hoje or ev_amanha or prox:
        out = [f"<b>📅 AGENDA TCG · {agora:%d/%m}</b>"]
        if ev_hoje:
            out += ["", "<b>Hoje</b>"] + [fmt_ev(x) for x in ev_hoje]
        if ev_amanha:
            out += ["", "<b>⏰ Amanhã, não esquece</b>"] + [fmt_ev(x) for x in ev_amanha]
        if prox:
            out += ["", "<b>Próximos 14 dias</b>"] + [f"• {x['data']:%d/%m} " + fmt_ev(x)[2:] for x in prox[:8]]
        msgs.append(out)

    for jogo in sorted(set(noticias) | set(videos)):
        out = [f"<b>📰 {e(jogo).upper()} · {agora:%d/%m}</b>"]
        for i in noticias.get(jogo, []):
            marca = "⚠️ " if tem_destaque(i.get("orig", "") + " " + i["titulo"] + " " + i.get("texto", ""), palavras) else ""
            out += ["", f'{marca}<b><a href="{e(i["link"])}">{e(i["titulo"])}</a></b>']
            if i.get("texto") and not i.get("pontos"):
                out.append(e(i["texto"]))
            if i.get("pontos"):
                out += [e(x) for x in i["pontos"]]
        vids = videos.get(jogo, [])
        if vids:
            out += ["", "🎬 <b>Vídeos novos</b>"] + [
                f'• <a href="{e(v["link"])}">{e(v["titulo"])}</a>' for v in vids]
        msgs.append(out)

    def linhas_mov(sobe, cai):
        return ([f"📈 <b>{e(n)}</b> {e(p)}" + (f" · US$ {e(v)}" if v else "") for n, p, v in sobe] +
                [f"📉 <b>{e(n)}</b> {e(p)}" + (f" · US$ {e(v)}" if v else "") for n, p, v in cai])

    if gold or minhas["Magic"]:
        out = [f"<b>💲 PREÇOS MAGIC · {agora:%d/%m}</b> <i>(dólar)</i>"]
        if minhas["Magic"]:
            out += ["", "<b>Suas cartas</b>"] + minhas["Magic"]
        for bl in gold:
            out += ["", f"<b>{e(bl['fmt'].capitalize())}</b> <i>(MTGGoldfish)</i>"] + linhas_mov(bl["sobe"], bl["cai"])
        msgs.append(out)

    if lorc or minhas["Lorcana"]:
        out = [f"<b>💲 PREÇOS LORCANA · {agora:%d/%m}</b> <i>(dólar)</i>"]
        if minhas["Lorcana"]:
            out += ["", "<b>Suas cartas</b>"] + minhas["Lorcana"]
        if lorc:
            out += ["", "<b>Altas e baixas do dia</b> <i>(TCGplayer)</i>"]
            mov = linhas_mov(lorc["sobe"], lorc["cai"])
            if mov:
                out += mov
            elif lorc["primeiro"]:
                out.append("Guardei os preços de hoje; as altas e baixas começam amanhã.")
            else:
                out.append("Nenhuma carta mudou mais de 1% desde ontem.")
        msgs.append(out)

    rodape = []
    if liga:
        rodape += [f"🔎 Teste da Liga: {e(liga)}"]
    if avisos:
        rodape += ["<i>Não consegui ler:</i>"] + [f"<i>• {e(a)}</i>" for a in avisos]
    if not marcar and DIAG:
        rodape += ["<i>Diagnóstico (só no teste):</i>"] + [f"<i>• {e(d)}</i>" for d in DIAG]
    if not msgs:
        msgs.append([f"<b>Resumo TCG · {agora:%d/%m}</b>", "", "Nada novo hoje."])
    if rodape:
        msgs.append(rodape)

    textos = ["\n".join(m) for m in msgs]
    texto = "\n\n".join(textos)
    for t in textos:
        if not marcar:
            print(t + "\n-----")
        enviar(est, t)
        time.sleep(1)
    DOCS.mkdir(exist_ok=True)
    (DOCS / "calendario.ics").write_text(gerar_ics(evs), encoding="utf-8")
    alexa = [{
        "uid": f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, str(hoje))}",
        "updateDate": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.0Z"),
        "titleText": f"Resumo TCG {agora:%d/%m}",
        "mainText": re.sub(r"[^\u0000-\uFFFF]|[\u2300-\u23FF\u2600-\u27BF\uFE0F]", "", re.sub(r"<[^>]+>", "", texto)).replace("•", ".")[:4000],
        "redirectionUrl": "https://github.com",
    }]
    (DOCS / "alexa.json").write_text(json.dumps(alexa, ensure_ascii=False), encoding="utf-8")
    if marcar:
        salvar_estado(est)
    else:  # no teste, guarda só o chat do Telegram e a primeira foto de preços
        novo = carregar_estado()
        mudou = False
        if est.get("chat_id") and novo.get("chat_id") != est["chat_id"]:
            novo["chat_id"] = est["chat_id"]
            mudou = True
        if est.get("_salvar_lorcana") and not novo.get("lorcana_precos"):
            novo["lorcana_precos"] = est["lorcana_precos"]
            mudou = True
        if mudou:
            salvar_estado(novo)


def modo_lembretes():
    cfg = carregar_config()
    est = carregar_estado()
    fuso = ZoneInfo(cfg.get("fuso", "America/Sao_Paulo"))
    agora = dt.datetime.now(fuso)
    antes = dt.timedelta(minutes=int(cfg.get("lembrete_minutos", 60)))
    avisados = set(est.get("avisados", []))
    msgs = []
    for ev in todos_eventos(cfg, est, fuso):
        if not ev["inicio"] or ev["id"] in avisados:
            continue
        if agora <= ev["inicio"] <= agora + antes:
            falta = int((ev["inicio"] - agora).total_seconds() // 60)
            msgs.append(f"⏰ <b>Daqui a {falta} min</b>\n" + fmt_ev(ev))
            avisados.add(ev["id"])
    if msgs:
        enviar(est, "\n\n".join(msgs))
    est["avisados"] = sorted(avisados)[-300:]
    salvar_estado(est)


if __name__ == "__main__":
    modo = sys.argv[1] if len(sys.argv) > 1 else "resumo"
    if modo == "lembretes":
        modo_lembretes()
    else:
        modo_resumo(marcar=(modo != "teste"))
