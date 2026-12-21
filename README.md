# Site de notícias automático (grátis)

Um robô no GitHub puxa os feeds RSS a cada 30 minutos, monta uma página estática em `docs/` e publica sozinho.
Só aparecem **título + resumo curto (até 180 caracteres) + link com o nome da fonte**.

```
config.json                 <- TUDO que você edita: domínio, nome, tema (feeds), limites
build.py                    <- gerador (Python, só precisa do feedparser)
.github/workflows/atualizar.yml  <- a rotina agendada
docs/                       <- o site pronto (gerado, não edite à mão)
data/items.json             <- histórico dos últimos 10 dias
data/status.json            <- quais feeds funcionaram na última rodada
```

## Publicar (cerca de 15 minutos)

1. **Crie um repositório público** no GitHub (ex.: `noticias`) e suba esta pasta inteira.
2. **Edite o `config.json`**: `dominio` (sem https://), `contato_email`, `nome`, `slogan`, `descricao`.
3. No repositório: **Settings → Actions → General → Workflow permissions → Read and write permissions** → Save.
4. **Settings → Pages → Build and deployment**: *Deploy from a branch* → branch `main`, pasta **`/docs`** → Save.
   Em *Custom domain*, digite seu domínio e marque **Enforce HTTPS** quando liberar.
5. Aba **Actions → Atualizar notícias → Run workflow** para a primeira rodada. Depois disso roda sozinho.
6. **DNS no registrador do domínio** (confira os valores atuais em docs.github.com, "Managing a custom domain for your GitHub Pages site"):
   - Domínio raiz: registros `A` para `185.199.108.153`, `185.199.109.153`, `185.199.110.153` e `185.199.111.153`
   - `www`: registro `CNAME` para `SEU-USUARIO.github.io`

O arquivo `docs/CNAME` é criado pelo `build.py` a partir do campo `dominio`.

## Mudar o tema

Só trocar a lista `feeds` no `config.json` (esporte, política, Manaus...). Cada feed:
`{"nome": "...", "url": "...", "site": "...", "enabled": true}`.
Para descobrir o feed de um site: tente `/feed/` (WordPress) ou procure o ícone RSS.
Tirar ou desligar uma fonte remove os itens dela do site na rodada seguinte.

- `termos` (opcional, por feed): mantém só itens cujo título ou resumo contenham alguma dessas palavras
  (sem diferenciar acento ou maiúscula). Já está ligado no Amazonas Atual para pegar só política.
- Pedido de remoção de um veículo: `"enabled": false` ou coloque um pedaço do link em `links_bloqueados`.
- `nota_editor`: texto curto no topo da página (veja "Visibilidade no Google" abaixo).
- Tema atual: política do Amazonas e política nacional. Feeds confirmados: Amazonas Atual, Agência Brasil (Política) e Agência Senado.
- Os feeds da **Agência Amazonas** e da **Assembleia Legislativa (ALEAM)** não pude confirmar; se falharem, o log mostra e o resto segue.
- A **Agência Câmara** veio sem itens na minha checagem e a **g1 Amazonas** é veículo comercial grande: ambas vêm desligadas.

## Por que GitHub Pages e não Netlify / Cloudflare Pages

Cada atualização com notícia nova vira um deploy. No Netlify grátis, um deploy de produção custa 15 créditos e o plano
tem 300 por mês (cerca de 20 deploys). No Cloudflare Pages grátis o limite é de 500 builds por mês. O GitHub Pages
não tem cota de builds para esse uso. Se preferir o Cloudflare Pages: conecte o repositório, deixe o *build command*
vazio, *output directory* `docs`, e troque o cron do workflow para `0 */3 * * *` (8 deploys por dia, cerca de 240 por mês).

## Cuidados

- **Agendamento do GitHub**: o horário pode atrasar alguns minutos. Em repositório público, o GitHub pode desativar
  workflows agendados após 60 dias sem atividade. Se o site parar de atualizar, abra a aba Actions e reative.
- **Falha total**: se nenhum feed responder, o site fica como estava e a rodada aparece com ❌ em Actions
  (o GitHub avisa por e-mail).
- **Teste local**: `pip install feedparser && python build.py --out /tmp/site --data /tmp/dados` e abra `/tmp/site/index.html`.

## Visibilidade no Google (domínio antigo)

Antes de apontar o DNS: veja no Wayback Machine (web.archive.org) o que o domínio já foi, pesquise `site:seudominio`
no Google e confirme que ele não tinha histórico de spam. Depois de publicar, cadastre-o no Google Search Console
(propriedade de domínio, verificação por TXT no DNS) e envie `sitemap.xml`. O relatório de links no Search Console
mostra se ainda há backlinks.

Um site que só agrega títulos tende a ter pouca visibilidade, e programas como Google News e AdSense costumam exigir
conteúdo original. O campo `nota_editor` e matérias próprias (por exemplo, no Blogger, como você já considerou) ajudam.
