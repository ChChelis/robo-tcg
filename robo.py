"""Robô de TCG: resumo diário e lembretes pelo Telegram.

Uso:
  python robo.py resumo      # notícias + preços (10h e 17h)
  python robo.py precos      # só preços que mudaram US$ 1 ou mais (rodadas do meio)
  python robo.py noticias    # de 2 em 2 horas: só notícias novas (sem novidade, não manda nada)
  python robo.py lembretes   # roda de hora em hora e avisa eventos próximos
  python robo.py teste       # resumo sem marcar nada como lido
"""
import datetime as dt
import hashlib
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


def itens_sitemap(url, padrao, dias=7):
    """Lê o sitemap do site (lista de todas as páginas com a data da última mudança).
    Devolve as páginas de notícia mudadas nos últimos `dias`, mais novas primeiro."""
    txt = baixar(url).text
    limite = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=dias)
    todos, recentes = [], []
    for loc, mod in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>\s*(?:<lastmod>\s*([^<\s]+)\s*</lastmod>)?", txt):
        if padrao and padrao not in loc:
            continue
        todos.append(loc)
        try:
            quando = dt.datetime.fromisoformat(mod.replace("Z", "+00:00")) if mod else None
        except ValueError:
            quando = None
        if quando and quando >= limite:
            slug = urlparse(loc).path.rstrip("/").split("/")[-1]
            recentes.append((quando, {"titulo": slug.replace("-", " ").capitalize(), "link": loc, "bruto": slug}))
    recentes.sort(key=lambda x: x[0], reverse=True)
    return [i for _, i in recentes], todos


def _h(link):
    return hashlib.sha1(link.encode()).hexdigest()[:10]


def coletar_noticias(cfg, est, avisos, marcar):
    por_jogo = {}
    maxn = cfg.get("resumo", {}).get("max_por_fonte", 5)
    for f in cfg.get("fontes") or []:
        nome = f.get("nome", f.get("url"))
        todos = None
        try:
            if f.get("tipo") == "rss":
                itens = itens_rss(f["url"])
            elif f.get("tipo") == "sitemap":
                itens, todos = itens_sitemap(f["url"], f.get("padrao", ""), f.get("dias", 7))
            else:
                itens = links_da_pagina(f["url"], f.get("padrao", ""), f.get("min_partes", 0))
        except Exception as ex:  # noqa: BLE001
            avisos.append(f"{nome}: não abriu ({resumo_erro(ex)})")
            continue
        if todos is not None:
            # sitemap: só é novidade a página que nunca esteve no sitemap antes
            # (evita reenviar notícia antiga que o site só editou)
            conhecidos = est.setdefault("conhecidos", {})
            base = conhecidos.get(nome)
            if base is None:
                base = set(_h(x) for x in todos) - set(_h(i["link"]) for i in itens)
            else:
                base = set(base)
            itens = [i for i in itens if _h(i["link"]) not in base]
            if marcar:
                conhecidos[nome] = sorted(base | set(_h(x) for x in todos))
            if not itens:
                continue
        fora = [x.lower() for x in f.get("excluir") or []]
        if fora:
            itens = [i for i in itens if not any(x in (i.get("bruto", "") + " " + i["link"]).lower() for x in fora)]
        if not itens:
            if todos is None:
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

def variacao_minima(cfg):
    return float((cfg.get("precos") or {}).get("variacao_minima", 1))


def mudou_o_bastante(preco, ultimo, minimo):
    """Só conta se o preço andou pelo menos `minimo` dólares desde a última vez que a carta apareceu.
    Carta que nunca apareceu conta como se valesse 0."""
    return abs(preco - (ultimo or 0)) >= minimo


def _num(txt):
    try:
        return float(str(txt).replace(",", "").replace("$", "").strip())
    except ValueError:
        return None


def goldfish(cfg, avisos, est=None, marcar=False):
    """Lista de blocos: {"fmt", "sobe": [(nome, pct, preco)], "cai": [...]}"""
    g = (cfg.get("precos") or {}).get("goldfish") or {}
    minimo = variacao_minima(cfg)
    vistos = est.setdefault("goldfish_ultimo", {}) if est is not None else {}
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
                v = _num(preco)
                if v is None or not mudou_o_bastante(v, vistos.get(nome), minimo):
                    continue
                if marcar:
                    vistos[nome] = v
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


LORC_INDICE = {}  # preenchido por lorcana_tcgplayer; usado para casar sua coleção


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
    LORC_INDICE.clear()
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
            info = {"id": c.get("id"), "nome": nome, "set": (c.get("set") or {}).get("code") or st.get("code"),
                    "num": str(c.get("collector_number") or ""), "tcg": c.get("tcgplayer_id"),
                    "usd": float(p["usd"]) if p.get("usd") else None,
                    "usd_foil": float(p["usd_foil"]) if p.get("usd_foil") else None}
            LORC_INDICE[("num", str(info["set"]).lower(), info["num"].lstrip("0").lower())] = info
            LORC_INDICE.setdefault(("nome", nome.lower()), info)
            for campo, sufixo in (("usd", ""), ("usd_foil", " (foil)")):
                if p.get(campo):
                    atuais[f"{c.get('id')}{sufixo}"] = (nome + sufixo, float(p[campo]))
    # "lorcana_precos" guarda o preço de cada carta na última vez que ela apareceu na mensagem
    antes = est.get("lorcana_precos") or {}
    DIAG.append(f"Lorcana (TCGplayer): {len(sets)} coleções, {len(atuais)} preços lidos, {len(antes)} guardados de antes")
    if not antes:  # primeira vez: só guarda
        est["lorcana_precos"] = {k: v[1] for k, v in atuais.items()}
        est["_salvar_lorcana"] = True
        return {"sobe": [], "cai": [], "novas": [], "primeiro": True}
    vmin = variacao_minima(cfg)
    mov = []
    for k, (nome, preco) in atuais.items():
        velho = antes.get(k) or 0
        if max(velho, preco) >= minimo and mudou_o_bastante(preco, velho, vmin):
            mov.append((k, nome, velho, preco))
    pct = lambda m: (m[3] - m[2]) / m[2] * 100 if m[2] else 0  # noqa: E731
    novas = sorted([m for m in mov if not m[2]], key=lambda m: -m[3])[:quantos]
    sobe = sorted([m for m in mov if m[2] and m[3] > m[2]], key=lambda m: -pct(m))[:quantos]
    cai = sorted([m for m in mov if m[2] and m[3] < m[2]], key=pct)[:quantos]
    if marcar:  # só quem apareceu ganha preço novo de referência
        for m in novas + sobe + cai:
            antes[m[0]] = m[3]
        est["lorcana_precos"] = antes
    fmt = lambda m: (m[1], f"{m[3] - m[2]:+.2f} ({pct(m):+.0f}%)", f"{m[2]:.2f} → {m[3]:.2f}")  # noqa: E731
    return {"sobe": [fmt(m) for m in sobe], "cai": [fmt(m) for m in cai],
            "novas": [(m[1], "nova", f"{m[3]:.2f}") for m in novas], "primeiro": False}


def minhas_cartas(cfg, est, avisos, marcar):
    pc = cfg.get("precos") or {}
    vmin = variacao_minima(cfg)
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
            antes = est["precos"].get(chave) or 0
            if mudou_o_bastante(atual, antes, vmin):
                seta = "📈" if atual > antes else "📉"
                var = f" {(atual - antes) / antes * 100:+.0f}%" if antes else " (nova)"
                saida[jogo].append(f"{seta} <b>{e(nome)}</b>{var} · US$ {antes:.2f} → {atual:.2f}")
                if marcar:
                    est["precos"][chave] = atual
    return saida


# ---------------------------------------------------------------- sua coleção (repositório privado)
# A lista e os preços ficam num repositório PRIVADO. Nada da coleção vai para o
# log do Actions, para o estado.json ou para docs/ (esses são públicos).

def _gh(cf, metodo, caminho, **kw):
    tok = (os.environ.get("COLECAO_TOKEN") or "").strip()
    r = requests.request(metodo, f"https://api.github.com/repos/{cf['repositorio']}/contents/{caminho}",
                         headers={"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json",
                                  "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "robo-tcg"},
                         timeout=30, **kw)
    return r


def _ler_arquivo(cf, caminho):
    import base64
    r = _gh(cf, "GET", caminho)
    if r.status_code == 404:
        return None, None
    r.raise_for_status()
    j = r.json()
    return base64.b64decode(j["content"]).decode("utf-8-sig"), j["sha"]


def _gravar_arquivo(cf, caminho, texto, sha, msg):
    import base64
    corpo = {"message": msg, "content": base64.b64encode(texto.encode("utf-8")).decode()}
    if sha:
        corpo["sha"] = sha
    _gh(cf, "PUT", caminho, json=corpo).raise_for_status()


def _csvs(cf, pasta):
    r = _gh(cf, "GET", pasta)
    if r.status_code == 404:
        return []
    r.raise_for_status()
    saida = []
    for it in r.json():
        if it.get("type") == "file" and it["name"].lower().endswith(".csv"):
            txt, _ = _ler_arquivo(cf, it["path"])
            if txt:
                saida.append(txt)
    return saida


def _col(linha, *nomes):
    baixo = {k.strip().lower(): v for k, v in linha.items() if k}
    for n in nomes:
        if baixo.get(n) not in (None, ""):
            return baixo[n].strip()
    return ""


def _qtd(txt):
    try:
        return max(1, int(float(txt)))
    except ValueError:
        return 1


def _magic_da_colecao(textos):
    import csv, io
    cartas = {}
    for t in textos:
        for l in csv.DictReader(io.StringIO(t)):
            sid = _col(l, "scryfall id", "scryfall_id")
            if not sid:
                continue
            acab = _col(l, "foil", "finish").lower()
            acab = "etched" if "etched" in acab else ("foil" if acab in ("foil", "true", "yes", "1") else "normal")
            k = f"{sid}:{acab}"
            cartas.setdefault(k, {"id": sid, "acab": acab, "qtd": 0})["qtd"] += _qtd(_col(l, "quantity", "qty", "count") or "1")
    return cartas


def _precos_magic(cartas):
    ids = sorted({c["id"] for c in cartas.values()})
    achadas = {}
    for i in range(0, len(ids), 75):
        r = requests.post("https://api.scryfall.com/cards/collection",
                          json={"identifiers": [{"id": x} for x in ids[i:i + 75]]},
                          headers={"User-Agent": "robo-tcg/1.0", "Accept": "application/json"}, timeout=40)
        r.raise_for_status()
        for c in r.json().get("data", []):
            achadas[c["id"]] = c
        time.sleep(0.15)
    saida = {}
    for k, c in cartas.items():
        sc = achadas.get(c["id"])
        if not sc:
            continue
        p = sc.get("prices") or {}
        campo = {"normal": "usd", "foil": "usd_foil", "etched": "usd_etched"}[c["acab"]]
        if not p.get(campo):
            continue
        extra = "" if c["acab"] == "normal" else f", {c['acab']}"
        saida[f"m:{k}"] = {"nome": sc.get("name", "?"), "onde": f"{sc.get('set', '').upper()} #{sc.get('collector_number', '')}{extra}",
                           "preco": float(p[campo]), "qtd": c["qtd"], "link": sc.get("scryfall_uri", ""),
                           "jogo": "magic", "sid": c["id"], "set": sc.get("set", ""), "foil": c["acab"] != "normal"}
    return saida


def _precos_lorcana(textos):
    import csv, io
    saida, sem_par = {}, 0
    for t in textos:
        for l in csv.DictReader(io.StringIO(t)):
            nome = _col(l, "name", "card name", "card", "nome")
            ver = _col(l, "version", "subtitle", "versão")
            if nome and ver and " - " not in nome:
                nome = f"{nome} - {ver}"
            st = re.sub(r"^lor", "", _col(l, "set", "set code", "set number", "set id", "edição").lower())  # LigaLorcana usa LOR13
            num = _col(l, "number", "card number", "collector number", "collector_number", "número").lstrip("0").lower()
            foil = any(x in _col(l, "foil", "variant", "finish", "printing").lower() for x in ("foil", "true", "yes"))
            info = LORC_INDICE.get(("num", st, num)) if st and num else None
            info = info or (LORC_INDICE.get(("nome", nome.lower())) if nome else None)
            if not info:
                sem_par += 1
                continue
            preco = info["usd_foil"] if foil else info["usd"]
            if not preco:
                continue
            k = f"l:{info['id']}:{'foil' if foil else 'normal'}"
            item = saida.setdefault(k, {"nome": info["nome"], "onde": f"{str(info['set']).upper()} #{info['num']}{', foil' if foil else ''}",
                                        "preco": preco, "qtd": 0, "link": "", "jogo": "lorcana",
                                        "tcg": info.get("tcg"), "nome_base": info["nome"], "foil": foil})
            item["qtd"] += _qtd(_col(l, "quantity", "qty", "count", "quantidade") or "1")
    return saida, sem_par


# ---------------------------------------------------------------- CardTrader (preço de quem vende lá)
CT = "https://api.cardtrader.com/api/v2"


def _ct(caminho, **params):
    tok = (os.environ.get("CARDTRADER_TOKEN") or "").strip()
    r = requests.get(f"{CT}{caminho}", params=params, timeout=90,
                     headers={"Authorization": f"Bearer {tok}", "Accept": "application/json", "User-Agent": "robo-tcg"})
    r.raise_for_status()
    return r.json()


def _ct_lista(j):
    return j.get("array", j) if isinstance(j, dict) else j


def _ct_foil(props):
    return any(v is True for k, v in (props or {}).items() if "foil" in k.lower())


def _ct_preco(produtos, foil):
    """Média dos 3 anúncios mais baratos em Near Mint (ou melhor), sem graduadas, no acabamento certo."""
    bons = []
    for p in produtos or []:
        pr = p.get("properties_hash") or {}
        if p.get("graded") or _ct_foil(pr) != foil:
            continue
        if pr.get("condition") not in (None, "Near Mint", "Mint"):
            continue
        preco = (p.get("price") or {})
        if preco.get("cents"):
            bons.append((preco["cents"] / 100, preco.get("currency") or "EUR"))
    bons.sort()
    if not bons:
        return None
    tres = bons[:3]
    return sum(x[0] for x in tres) / len(tres), tres[0][1]


def precos_cardtrader(itens):
    """Para cada carta da coleção, o preço no CardTrader. Devolve ({chave: item}, sem_par)."""
    jogos = {g.get("name", "").lower(): g["id"] for g in _ct_lista(_ct("/games"))}
    jogos.update({g.get("display_name", "").lower(): g["id"] for g in _ct_lista(_ct("/games"))})
    id_jogo = {"magic": next((v for k, v in jogos.items() if "magic" in k), None),
               "lorcana": next((v for k, v in jogos.items() if "lorcana" in k), None)}
    exps = _ct_lista(_ct("/expansions"))
    precisa = {j for j in ("magic", "lorcana") if any(i.get("jogo") == j for i in itens.values())}
    alvo = []  # expansões cujas cartas vamos casar
    for ex in exps:
        if ex.get("game_id") == id_jogo["lorcana"] and "lorcana" in precisa:
            alvo.append(ex)
        elif ex.get("game_id") == id_jogo["magic"] and "magic" in precisa:
            sets = {i.get("set", "").lower() for i in itens.values() if i.get("jogo") == "magic"}
            if str(ex.get("code", "")).lower() in sets:
                alvo.append(ex)
    por_tcg, por_sid, por_nome = {}, {}, {}
    for ex in alvo:
        try:
            bps = _ct("/blueprints/export", expansion_id=ex["id"])
        except Exception:  # noqa: BLE001
            continue
        for b in _ct_lista(bps) or []:
            ref = (b["id"], ex["id"])
            if b.get("tcg_player_id"):
                por_tcg[str(b["tcg_player_id"])] = ref
            if b.get("scryfall_id"):
                por_sid[b["scryfall_id"]] = ref
            por_nome.setdefault((b.get("game_id"), str(b.get("name", "")).lower()), []).append(ref)
        time.sleep(0.06)
    casados, sem_par = {}, 0
    for k, i in itens.items():
        ref = None
        if i.get("jogo") == "magic":
            ref = por_sid.get(i.get("sid"))
        else:
            ref = por_tcg.get(str(i.get("tcg"))) if i.get("tcg") else None
            if not ref:
                cands = por_nome.get((id_jogo["lorcana"], str(i.get("nome_base", "")).lower()), [])
                ref = cands[0] if len(cands) == 1 else None
        if ref:
            casados[k] = ref
        else:
            sem_par += 1
    produtos = {}
    for exp_id in sorted({r[1] for r in casados.values()}):
        try:
            produtos.update({str(b): ps for b, ps in (_ct("/marketplace/products", expansion_id=exp_id) or {}).items()})
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.15)
    saida = {}
    for k, (bp, _) in casados.items():
        i = itens[k]
        r = _ct_preco(produtos.get(str(bp)), i.get("foil", False))
        if not r:
            continue
        preco, moeda = r
        saida[f"ct:{k}"] = {"nome": i["nome"], "onde": f"{i['onde']} · CardTrader", "preco": round(preco, 2),
                            "qtd": i["qtd"], "link": f"https://www.cardtrader.com/cards/{bp}", "moeda": moeda}
    return saida, sem_par


def _moeda(c):
    return {"USD": "US$", "EUR": "€", "BRL": "R$"}.get(c.get("moeda", "USD"), c.get("moeda", "US$"))


def colecao(cfg, marcar, agora):
    """Devolve (texto da mensagem ou None, aviso curto sem nomes de cartas)."""
    cf = cfg.get("colecao") or {}
    if not cf.get("ligado"):
        return None, None
    if not (os.environ.get("COLECAO_TOKEN") or "").strip():
        return None, "Coleção: falta o segredo COLECAO_TOKEN"
    alta_dia = float(cf.get("alta_dia", 15))
    alta_semana = float(cf.get("alta_semana", 30))
    minimo = float(cf.get("min_preco", 5))
    vmin = variacao_minima(cfg)
    try:
        magic = _precos_magic(_magic_da_colecao(_csvs(cf, "magic")))
        lorc, sem_par = _precos_lorcana(_csvs(cf, "lorcana")) if LORC_INDICE else ({}, 0)
        hist_txt, sha = _ler_arquivo(cf, "precos.json")
    except Exception as ex:  # noqa: BLE001
        return None, f"Coleção: não consegui ler o repositório privado ({resumo_erro(ex)})"
    hist = json.loads(hist_txt) if hist_txt else {"dias": {}, "avisado": {}}
    dias, avisado = hist.setdefault("dias", {}), hist.setdefault("avisado", {})
    hoje = agora.date().isoformat()
    tudo = {**magic, **lorc}
    ct, ct_sem, ct_aviso = {}, 0, None
    if cf.get("cardtrader", True):
        if (os.environ.get("CARDTRADER_TOKEN") or "").strip():
            try:
                ct, ct_sem = precos_cardtrader(tudo)
            except Exception as ex:  # noqa: BLE001
                ct_aviso = f"CardTrader: não abriu ({resumo_erro(ex)})"
        else:
            ct_aviso = "CardTrader: falta o segredo CARDTRADER_TOKEN"
    tudo.update(ct)
    primeiro = not dias
    alertas = []
    for k, c in tudo.items():
        serie = [x for x in dias.get(k, []) if x[0] != hoje]
        p = c["preco"]
        if serie and p >= minimo:
            ontem = serie[-1][1]
            semana = min(v for d, v in serie[-7:])
            sd = (p - ontem) / ontem * 100 if ontem else 0
            ss = (p - semana) / semana * 100 if semana else 0
            ja = avisado.get(k)
            base, pct = (ontem, sd) if sd >= alta_dia else (semana, ss)
            if ((sd >= alta_dia or ss >= alta_semana) and p - base >= vmin
                    and not (ja and (p < ja[1] * (1 + alta_dia / 100) or p - ja[1] < vmin))):
                quando = "desde ontem" if sd >= alta_dia else "na semana"
                alertas.append((pct, k, c, base, quando))
        if marcar or primeiro:
            dias[k] = (serie + [[hoje, p]])[-30:]
    alertas.sort(key=lambda a: -a[0])
    if not marcar:  # só contagens no log público, nunca nomes
        print(f"Coleção: {len(magic)} itens de Magic e {len(lorc)} de Lorcana com preço, {sem_par} de Lorcana sem par, "
              f"{len(ct)} com preço no CardTrader ({ct_sem} sem par), {len(alertas)} alerta(s)")
    out = [f"<b>🚨 SUA COLEÇÃO · {agora:%d/%m}</b>"]
    if alertas:
        out.append("")
        for pct, k, c, base, quando in alertas[:15]:
            nome = f'<a href="{e(c["link"])}">{e(c["nome"])}</a>' if c["link"] else e(c["nome"])
            out.append(f"🚨 <b>{nome}</b> ({e(c['onde'])}) +{pct:.0f}% {quando} · {_moeda(c)} {base:.2f} → {c['preco']:.2f} · você tem {c['qtd']}")
            if marcar:
                avisado[k] = [hoje, c["preco"]]
    valor = sum(c["preco"] * c["qtd"] for k, c in tudo.items() if not k.startswith("ct:"))
    rodape = f"<i>{len(magic)} cartas de Magic e {len(lorc)} de Lorcana com preço · valor total US$ {valor:,.2f} (TCGplayer)</i>"
    if ct:
        moedas = {c.get("moeda") for c in ct.values()}
        v_ct = sum(c["preco"] * c["qtd"] for c in ct.values())
        rodape += f"\n<i>{len(ct)} com preço no CardTrader"
        rodape += f" · {_moeda(next(iter(ct.values())))} {v_ct:,.2f}</i>" if len(moedas) == 1 else "</i>"
    if sem_par:
        rodape += f"\n<i>{sem_par} linha(s) de Lorcana sem par na Lorcast</i>"
    if primeiro:
        out += ["", "Guardei os preços de hoje; os alertas começam amanhã.", rodape]
    elif alertas:
        out += ["", rodape]
    else:
        out = None  # sem alta forte, sem mensagem
    if marcar or primeiro:
        try:
            _gravar_arquivo(cf, "precos.json", json.dumps(hist, ensure_ascii=False, separators=(",", ":")),
                            sha, "robô: preços da coleção")
        except Exception as ex:  # noqa: BLE001
            return ("\n".join(out) if out else None), f"Coleção: não consegui guardar os preços ({resumo_erro(ex)})"
    return ("\n".join(out) if out else None), ct_aviso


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


def enviar(est, texto, privado=False):
    tok = (os.environ.get("TELEGRAM_TOKEN") or "").strip()
    if not tok:
        if not privado:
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


def traduzir_itens(cfg, noticias, videos):
    alvo = (cfg.get("resumo") or {}).get("traduzir", "pt")
    GLOSSARIO.update((cfg.get("resumo") or {}).get("glossario") or {})
    for lista in list(noticias.values()) + list(videos.values()):
        for i in lista:
            i["orig"] = i["titulo"] + " " + i.get("texto", "")
            i["titulo"] = traduzir(i["titulo"], alvo)
            if i.get("texto"):
                i["texto"] = traduzir(i["texto"], alvo)


def msgs_de_noticias(noticias, videos, agora, palavras):
    msgs = []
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
    return msgs


def modo_noticias(marcar=True):
    """Olhada rápida entre os resumos: só notícias e vídeos novos.
    Sem novidade, não manda nada. Site que não abrir fica para o resumo das 10h/17h avisar."""
    cfg = carregar_config()
    est = carregar_estado()
    agora = dt.datetime.now(ZoneInfo(cfg.get("fuso", "America/Sao_Paulo")))
    avisos = []
    noticias = coletar_noticias(cfg, est, avisos, marcar)
    videos = coletar_youtube(cfg, est, avisos, marcar, agora)
    traduzir_itens(cfg, noticias, videos)
    palavras = (cfg.get("resumo") or {}).get("destaque")
    for m in msgs_de_noticias(noticias, videos, agora, palavras):
        t = "\n".join(m)
        if not marcar:
            print(t + "\n-----")
        enviar(est, t)
        time.sleep(1)
    if not marcar:
        print("avisos:", avisos)
    else:
        salvar_estado(est)


def modo_resumo(marcar=True, com_noticias=True):
    cfg = carregar_config()
    est = carregar_estado()
    fuso = ZoneInfo(cfg.get("fuso", "America/Sao_Paulo"))
    agora = dt.datetime.now(fuso)
    avisos = []
    noticias = coletar_noticias(cfg, est, avisos, marcar) if com_noticias else {}
    videos = coletar_youtube(cfg, est, avisos, marcar, agora) if com_noticias else {}
    # limpa lives que já passaram há mais de 2 dias
    est["eventos_auto"] = {k: v for k, v in est.get("eventos_auto", {}).items()
                           if dt.datetime.fromisoformat(v["inicio"]) > agora - dt.timedelta(days=2)}
    traduzir_itens(cfg, noticias, videos)
    evs = todos_eventos(cfg, est, fuso)
    gold = goldfish(cfg, avisos, est, marcar)
    minhas = minhas_cartas(cfg, est, avisos, marcar)
    lorc = lorcana_tcgplayer(cfg, est, avisos, marcar)
    liga = teste_liga(cfg, avisos)
    msg_colecao, aviso_col = colecao(cfg, marcar, agora)
    if aviso_col:
        avisos.append(aviso_col)
    palavras = (cfg.get("resumo") or {}).get("destaque")

    hoje, amanha = agora.date(), agora.date() + dt.timedelta(days=1)
    msgs = []
    ev_hoje = [x for x in evs if x["data"] == hoje]
    ev_amanha = [x for x in evs if x["data"] == amanha]
    prox = [x for x in evs if amanha < x["data"] <= hoje + dt.timedelta(days=14)]
    if com_noticias and (ev_hoje or ev_amanha or prox):
        out = [f"<b>📅 AGENDA TCG · {agora:%d/%m}</b>"]
        if ev_hoje:
            out += ["", "<b>Hoje</b>"] + [fmt_ev(x) for x in ev_hoje]
        if ev_amanha:
            out += ["", "<b>⏰ Amanhã, não esquece</b>"] + [fmt_ev(x) for x in ev_amanha]
        if prox:
            out += ["", "<b>Próximos 14 dias</b>"] + [f"• {x['data']:%d/%m} " + fmt_ev(x)[2:] for x in prox[:8]]
        msgs.append(out)

    msgs += msgs_de_noticias(noticias, videos, agora, palavras)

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

    if (lorc and (lorc["primeiro"] or lorc["sobe"] or lorc["cai"] or lorc["novas"])) or minhas["Lorcana"]:
        out = [f"<b>💲 PREÇOS LORCANA · {agora:%d/%m}</b> <i>(dólar)</i>"]
        if minhas["Lorcana"]:
            out += ["", "<b>Suas cartas</b>"] + minhas["Lorcana"]
        if lorc and lorc["primeiro"]:
            out += ["", "Guardei os preços de hoje; as mudanças começam no próximo aviso."]
        elif lorc:
            mov = linhas_mov(lorc["sobe"], lorc["cai"]) + [f"🆕 <b>{e(n)}</b> · US$ {e(v)}" for n, _, v in lorc["novas"]]
            if mov:
                out += ["", "<b>Mudou US$ 1 ou mais desde o último aviso</b> <i>(TCGplayer)</i>"] + mov
        if len(out) > 1:
            msgs.append(out)

    rodape = []
    if liga:
        rodape += [f"🔎 Teste da Liga: {e(liga)}"]
    if avisos:
        rodape += ["<i>Não consegui ler:</i>"] + [f"<i>• {e(a)}</i>" for a in avisos]
    if not marcar and DIAG:
        rodape += ["<i>Diagnóstico (só no teste):</i>"] + [f"<i>• {e(d)}</i>" for d in DIAG]
    if not msgs and com_noticias:
        msgs.append([f"<b>Resumo TCG · {agora:%d/%m}</b>", "", "Nada novo hoje."])
    if rodape and (msgs or not marcar):  # nas rodadas só de preço, sem variação não manda nada
        msgs.append(rodape)

    textos = ["\n".join(m) for m in msgs]
    texto = "\n\n".join(textos)
    if msg_colecao:  # vai só para o Telegram: nunca para o log, o estado ou docs/
        try:
            enviar(est, msg_colecao, privado=True)
        except (Exception, SystemExit):  # noqa: BLE001
            avisos.append("Coleção: o Telegram não aceitou o alerta")
        time.sleep(1)
        if not marcar:
            print("[mensagem da coleção enviada só no Telegram]\n-----")
    for t in textos:
        if not marcar:
            print(t + "\n-----")
        enviar(est, t)
        time.sleep(1)
    if not com_noticias:
        if marcar:
            salvar_estado(est)
        return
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
    if modo.startswith("diag"):
        import diag  # noqa: F401  (só imprime o diagnóstico das fontes)
    elif modo == "lembretes":
        modo_lembretes()
    elif modo in ("noticias", "teste-noticias"):
        modo_noticias(marcar=(modo == "noticias"))
    elif modo in ("precos", "teste-precos"):
        modo_resumo(marcar=(modo == "precos"), com_noticias=False)
    else:
        modo_resumo(marcar=(modo != "teste"))
