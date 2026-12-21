"""Diagnóstico das fontes de notícia (só imprime; não grava nada, não manda Telegram).
Não toca na coleção privada."""
import re, json
import robo

def cab(r):
    h = r.headers
    return {k: h.get(k) for k in ("content-type", "age", "cache-control", "cf-cache-status", "x-cache", "x-vercel-cache", "last-modified", "date", "server") if h.get(k)}

def main():
    cfg = robo.carregar_config(); est = robo.carregar_estado()
    for f in cfg.get("fontes") or []:
        nome = f["nome"]; url = f["url"]
        print("\n=====", nome, url)
        try:
            r = robo.baixar(url)
        except Exception as ex:
            print("ERRO", ex); continue
        print("status", r.status_code, "final", r.url, "bytes", len(r.text), cab(r))
        print("hist", [(x.status_code, x.headers.get("location")) for x in r.history])
        print("next_data", "__NEXT_DATA__" in r.text, "nuxt", "__NUXT__" in r.text)
        for m in re.findall(r'<link[^>]+(?:rss|atom)[^>]*>', r.text, re.I)[:5]:
            print("feed-tag", m)
        itens = robo.links_da_pagina(url, f.get("padrao", ""), f.get("min_partes", 0))
        v = est["vistos"].get(nome, [])
        print(len(itens), "itens;", sum(i["link"] not in v for i in itens), "fora dos vistos")
        for i in itens[:25]:
            print(" ", "NOVO" if i["link"] not in v else "    ", i["link"], "|", i["bruto"][:70])
        datas = re.findall(r"20\d\d-\d\d-\d\dT?[\d:]*", r.text)
        print("datas no html (10 maiores):", sorted(set(datas))[-10:])
    for u in ["https://magic.wizards.com/en/rss/rss.xml", "https://magic.wizards.com/en/news/rss",
              "https://magic.wizards.com/sitemap.xml", "https://magic.gg/rss", "https://magic.gg/sitemap.xml",
              "https://www.disneylorcana.com/sitemap.xml", "https://www.disneylorcana.com/en-US/news/",
              "https://www.naruto-cardgame.com/en/news/", "https://www.naruto-cardgame.com/sitemap.xml",
              "https://www.naruto-cardgame.com/en/news/index.php"]:
        try:
            r = robo.S.get(u, timeout=25)
            print("\n--", u, r.status_code, r.url, len(r.text), cab(r))
            print("   ", re.sub(r"\s+", " ", r.text[:300]))
            locs = re.findall(r"<loc>([^<]+)</loc>(?:\s*<lastmod>([^<]+))?", r.text)
            if locs:
                print("    locs", len(locs), "ex:", [l for l in locs if "news" in l[0]][-8:])
        except Exception as ex:
            print("\n--", u, "ERRO", ex)
    print("\nYouTube:")
    import xml.etree.ElementTree as ET
    for c in cfg.get("youtube") or []:
        cid = est.get("canais", {}).get(c["canal"])
        try:
            raiz = ET.fromstring(robo.baixar(f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}").content)
            ns = {"a": "http://www.w3.org/2005/Atom"}
            print(c["nome"], cid, [ (e.findtext("a:published", namespaces=ns) or "")[:10] for e in raiz.findall("a:entry", ns)][:10])
        except Exception as ex:
            print(c["nome"], "ERRO", ex)

main()
