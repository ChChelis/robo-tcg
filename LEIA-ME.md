# Robô de TCG

Todo dia às 7h ele manda no seu Telegram as notícias de Magic, Lorcana e Naruto, as lives agendadas, as datas que você marcar e as cartas que subiram ou caíram. De hora em hora, das 8h às 23h, avisa 1 hora antes de cada live ou evento com hora. Roda de graça nos servidores do GitHub, sem o Claude e sem o seu PC.

## De onde vem cada coisa
| No resumo | Fonte |
|---|---|
| Notícias de Magic, banimentos | magic.wizards.com/en/news |
| Pro Tour, Regionais, RCQs | magic.gg/news |
| Lorcana | disneylorcana.com/en-US/news |
| Naruto Card Game | naruto-cardgame.com |
| Lives agendadas | canais do YouTube da lista `youtube` |
| Agenda e lembretes | lista `eventos` do config.yml + lives agendadas |
| Cartas subindo e caindo | MTGGoldfish (dólar, papel, de um dia para o outro) |
| Suas cartas | Scryfall (Magic) e Lorcast (Lorcana), em dólar |
| Teste da Liga | uma tentativa por dia de abrir a LigaMagic |

O ⚠️ aparece quando o título tem uma das palavras de `destaque`.

## Mudar alguma coisa
Abra o `config.yml` no app do GitHub, toque no lápis, edite e salve (Commit). Vale na próxima rodada.

## Rodar agora
Aba **Actions** › **Robô de TCG** › **Run workflow**. Modo `teste` manda o resumo sem marcar nada como lido; `resumo` é o normal.

## Agenda
O arquivo `docs/calendario.ics` fica em `https://SEU-USUARIO.github.io/robo-tcg/calendario.ics`. No Google Agenda pelo navegador: Outras agendas › + › Do URL › cole o endereço. O Google atualiza essas agendas sozinho, mas pode levar algumas horas.

## Alexa (opcional)
`docs/alexa.json` é um feed no formato do Resumo de Notícias da Alexa. Dá para usar numa skill particular criada no console de desenvolvedor da Amazon.

## Se algo falhar
O fim do resumo lista o que não abriu. O registro completo fica na aba Actions.
