"""Diagnóstico das fontes de notícia (só imprime; não grava, não manda Telegram)."""
import sys
import robo
from bs4 import BeautifulSoup

if sys.argv[1:] and sys.argv[1].endswith("jp"):
    for u in ["https://www.naruto-cardgame.com/jp/", "https://www.naruto-cardgame.com/jp/news/article-list.php"]:
        r = robo.baixar(u)
        r.encoding = r.apparent_encoding if r.encoding in (None, "ISO-8859-1") else r.encoding
        print("\n=====", u, r.status_code, r.url, r.encoding)
        s = BeautifulSoup(r.text, "html.parser")
        for a in s.find_all("a", href=True):
            if "news" in a["href"]:
                print("  ", a["href"], "|", " ".join(a.get_text(" ", strip=True).split())[:120])
    sys.exit()

cfg = robo.carregar_config()
est = robo.carregar_estado()
avisos = []
por_jogo = robo.coletar_noticias(cfg, est, avisos, marcar=False)
for jogo, itens in por_jogo.items():
    print("==", jogo)
    for i in itens:
        print("  ", i["fonte"], "|", i["titulo"], "|", i["link"])
print("avisos:", avisos)
