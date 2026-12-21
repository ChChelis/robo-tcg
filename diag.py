"""Diagnóstico das fontes de notícia (só imprime; não grava nada, não manda Telegram)."""
import re
import robo
from bs4 import BeautifulSoup

def ctx(txt, pat, n=6, w=500):
    for m in list(re.finditer(pat, txt))[:n]:
        print("   ...", re.sub(r"\s+", " ", txt[max(0, m.start()-w):m.end()+150]))

for u in ["https://magic.wizards.com/en/news", "https://magic.gg/news"]:
    t = robo.baixar(u).text
    print("\n=====", u)
    ctx(t, r"2026-12-1[789]")
    slugs = re.findall(r'(?:\\u002F|/)news(?:\\u002F|/)[a-z0-9\-]+(?:(?:\\u002F|/)[a-z0-9\-]+)?', t)
    print("slugs no html:", len(set(slugs)), list(dict.fromkeys(slugs))[:40])

sm = robo.baixar("https://magic.wizards.com/en/sitemap.xml").text
locs = re.findall(r"<loc>([^<]+)</loc>\s*<lastmod>([^<]+)</lastmod>", sm)
news = sorted([l for l in locs if "/en/news/" in l[0]], key=lambda x: x[1], reverse=True)
print("\nsitemap wizards news:", len(news)); [print("  ", d, u) for u, d in news[:15]]
print("tags no sitemap:", sorted(set(re.findall(r"<(news:[a-z_]+)", sm)))[:10])

print("\n===== Lorcana feed")
t = robo.baixar("https://disneylorcana.com/en/feed/").text
print(t[:300].replace("\n", " "))
for it in robo.itens_rss("https://disneylorcana.com/en/feed/")[:8]:
    print("  ", it)
print(re.findall(r"<pubDate>([^<]+)", t)[:8])

print("\n===== Naruto article-list")
t = robo.baixar("https://www.naruto-cardgame.com/en/news/article-list.php").text
soup = BeautifulSoup(t, "html.parser")
for a in soup.find_all("a", href=True):
    if "/news/" in a["href"] or "news" in a["href"]:
        print("  ", a["href"], "|", " ".join(a.get_text(" ", strip=True).split())[:160])
t2 = robo.baixar("https://www.naruto-cardgame.com/en/").text
s2 = BeautifulSoup(t2, "html.parser")
for a in s2.find_all("a", href=True):
    if "jumpfesta" in a["href"]:
        print("HOME:", a["href"], "|", " ".join(a.get_text(" ", strip=True).split()))
        print("   pai:", str(a.parent)[:600])
