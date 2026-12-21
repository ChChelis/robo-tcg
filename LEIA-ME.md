# Robô de TCG

Às 10h e às 17h ele manda no seu Telegram as notícias de Magic, Lorcana e Naruto, as lives agendadas e as datas que você marcar. Os preços chegam 6 vezes por dia entre 10h e 17h (10h, 11h24, 12h48, 14h12, 15h36 e 17h), só com as cartas que mudaram US$ 1 ou mais desde a última vez que apareceram; carta nova conta como se antes valesse 0. Se nada mudou o bastante, a rodada não manda nada. O GitHub às vezes atrasa alguns minutos. De 2 em 2 horas (8h, 12h, 14h, 16h, 18h, 20h e 22h) ele também olha os sites e manda notícia nova na hora; se não tiver nada novo, não manda nada. De onde vêm: Magic pelo sitemap do site da Wizards (lista de todas as páginas com data) e pela página de notícias do magic.gg; Lorcana pelo feed oficial do site; Naruto pela página inicial do site em inglês; vídeos pelos canais do YouTube. De hora em hora, das 8h às 23h, avisa 1 hora antes de cada live ou evento com hora. Roda de graça nos servidores do GitHub, sem o Claude e sem o seu PC.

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
| 🚨 Sua coleção | lista no repositório privado robo-tcg-colecao; preços do Scryfall (Magic) e do TCGplayer via Lorcast (Lorcana); CardTrader pela média dos 3 anúncios mais baratos em Near Mint (segredo CARDTRADER_TOKEN) |
| Teste da Liga | uma tentativa por dia de abrir a LigaMagic |

O 🚨 chega numa mensagem separada quando uma carta sua sobe `alta_dia`% desde ontem ou `alta_semana`% sobre o menor preço da semana, e vale pelo menos `min_preco` dólares (bloco `colecao` do config.yml). A lista da coleção nunca aparece aqui no repositório público nem nos registros do Actions.

O ⚠️ aparece quando o título tem uma das palavras de `destaque`.

## Mudar alguma coisa
Abra o `config.yml` no app do GitHub, toque no lápis, edite e salve (Commit). Vale na próxima rodada.

## Rodar agora
Aba **Actions** › **Robô de TCG** › **Run workflow**. Modo `teste` manda o resumo sem marcar nada como lido; `resumo` é o normal.

## Agenda
O arquivo `docs/calendario.ics` fica em `https://chchelis.github.io/robo-tcg/calendario.ics`. No Google Agenda pelo navegador: Outras agendas › + › Do URL › cole o endereço. O Google atualiza essas agendas sozinho, mas pode levar algumas horas.

## Alexa (opcional)
`docs/alexa.json` é um feed no formato do Resumo de Notícias da Alexa. Dá para usar numa skill particular criada no console de desenvolvedor da Amazon.

## Se algo falhar
O fim do resumo lista o que não abriu. O registro completo fica na aba Actions.

## 💵 Comando "dolar hoje"
Mande **dolar hoje** para o bot no Telegram para ver a cotação, ou **dolar hoje 25** para converter US$ 25 em reais. Quem responde é um Worker grátis no seu Cloudflare (robo-tcg-dolar), na hora, sem depender do GitHub. A cotação vem da AwesomeAPI (dólar comercial) e, se ela falhar, da ExchangeRate-API. O código está em `cloudflare/dolar.js`; se trocar o token do bot, atualize o segredo TELEGRAM_TOKEN no Worker e abra https://robo-tcg-dolar.chris-c-chelis.workers.dev/registrar uma vez.
