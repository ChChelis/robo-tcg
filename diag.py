"""Diagnóstico das fontes de notícia: mostra o que o próximo resumo mandaria.
Só imprime; não grava nada, não manda Telegram, não toca na coleção."""
import robo

cfg = robo.carregar_config()
est = robo.carregar_estado()
avisos = []
por_jogo = robo.coletar_noticias(cfg, est, avisos, marcar=False)
for jogo, itens in por_jogo.items():
    print("==", jogo)
    for i in itens:
        print("  ", i["fonte"], "|", i["titulo"], "|", i["link"])
print("avisos:", avisos)
print("conhecidos:", {k: len(v) for k, v in est.get("conhecidos", {}).items()})
