# Omiva

Plataforma de venda de infoprodutos (cursos online e e-books), com área do aluno e programa de afiliados.

[![Built with Cookiecutter Django](https://img.shields.io/badge/built%20with-Cookiecutter%20Django-ff69b4.svg?logo=cookiecutter)](https://github.com/cookiecutter/cookiecutter-django/)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)

## Settings

Moved to [settings](https://cookiecutter-django.readthedocs.io/en/latest/1-getting-started/settings.html).

## Basic Commands

### Setting Up Your Users

- To create a **normal user account**, just go to Sign Up and fill out the form. Once you submit it, you'll see a "Verify Your E-mail Address" page. Go to your console to see a simulated email verification message. Copy the link into your browser. Now the user's email should be verified and ready to go.

- To create a **superuser account**, use this command:

      uv run python manage.py createsuperuser

For convenience, you can keep your normal user logged in on Chrome and your superuser logged in on Firefox (or similar), so that you can see how the site behaves for both kinds of users.

### Type checks

Running type checks with mypy:

    uv run mypy omiva

### Test coverage

To run the tests, check your test coverage, and generate an HTML coverage report:

    uv run coverage run -m pytest
    uv run coverage html
    uv run open htmlcov/index.html

#### Running tests with pytest

    uv run pytest

### Live reloading and Sass CSS compilation

Moved to [Live reloading and SASS compilation](https://cookiecutter-django.readthedocs.io/en/latest/2-local-development/developing-locally.html#using-webpack-or-gulp).

### Email Server

In development, it is often nice to be able to see emails that are being sent from your application. For that reason local SMTP server [Mailpit](https://github.com/axllent/mailpit) with a web interface is available as docker container.

Container mailpit will start automatically when you will run all docker containers.
Please check [cookiecutter-django Docker documentation](https://cookiecutter-django.readthedocs.io/en/latest/2-local-development/developing-locally-docker.html) for more details how to start all containers.

With Mailpit running, to view messages that are sent by your application, open your browser and go to `http://127.0.0.1:8025`

#### E-mails ao comprador

Além dos e-mails da conta (allauth), o comprador recebe dois e-mails (issue #245):

- **Pedido recebido**, ao fechar o pedido no checkout: itens, total, prazo para pagar e o botão "Ver o pedido e
  pagar", um link assinado que abre o pedido sem login e vale pelo prazo de pagamento (`vendas.acesso`). Não sai se o
  pedido já estiver pago quando a task rodar (cartão aprovado na hora). Templates em
  `templates/vendas/email/pedido_criado_*`.
- **Pagamento confirmado**, quando um pagamento passa de pendente (ou de cancelado, na reabertura) para aprovado em
  `pagamentos.services.aplicar_status`, seja qual for a origem (webhook, "Pagar agora", página do pedido ou de
  retorno, reconciliação). Webhook reentregue ou aprovação repetida
  não reenviam; a disputa ganha também não. Para a conta criada pela compra sem login, o e-mail leva o link de
  primeiro acesso (definir a senha). Templates em `templates/pagamentos/email/pagamento_confirmado_*`.

Os dois saem pelo `AccountAdapter`, com o mesmo remetente, prefixo de assunto e layout dos e-mails da conta, em
tasks Celery enfileiradas depois do commit (`omiva/core/emails.py`). Falha de SMTP tenta de novo 5 vezes, com
espera crescente, e depois fica no log; nunca derruba o webhook. Os links usam `URL_BASE`: `http://localhost:8000`
fora de produção e, em produção, `https://` + o `DOMINIO` do `.env` da stack, que o `docker-compose.production.yml`
repassa ao container como `DJANGO_DOMINIO`. O `Site` não serve para isso: ele tem um domínio só, e produção e
homologação rodam com domínios diferentes.

### Pagamentos

O app `pagamentos` fala com o gateway só pela interface `PagamentoGateway` (`omiva/pagamentos/gateways/base.py`);
cada provedor é um adaptador registrado em `omiva.pagamentos.gateways.GATEWAYS`. O primeiro adaptador de verdade
(Pagar.me) chega na #8. No ambiente local e nos testes há o `GatewayFalso`, que simula Pix, cartão, verificação de
identidade e webhook sem rede. Como escrever um adaptador, o contrato da tokenização do cartão e a suíte de contrato
estão em [docs/gateways.rst](docs/gateways.rst).

**O gateway é escolhido no painel**, não no `.env`: aba **Pagamentos** do painel de configurações (só superusuário),
que lista os gateways disponíveis com quantos produtores já têm conta de recebimento em cada um. Trocar de gateway
pede confirmação e cria em segundo plano as contas que faltam no novo. Sem gateway escolhido, nada fica à venda. Na
mesma aba ficam a taxa da plataforma (9,90% + R$ 1,99), os juros do parcelamento (2,99% a.m., Tabela Price), o valor
mínimo da parcela, a taxa por saque (R$ 0,00 até o contrato com o gateway definir) e o saque mínimo (R$ 10,00), que
valem para os pagamentos e saques seguintes.

Um produto só fica à venda se o produtor tiver conta de recebimento no gateway escolhido. A conta é criada quando ele
ativa o "Quero vender" (ou, para o afiliado, quando salva os "Dados de recebimento"). Os recebimentos (`/recebimentos/`,
#32) têm layout próprio e abas: Resumo (cards por papel e no total e os gráficos do período e da agenda), Saque, Conta
de recebimento (situação e verificação de identidade), Extrato e Agenda, tudo calculado pelo livro-razão do app
`financeiro`.

#### Garantia, reembolso e saque (#9)

- **Garantia por produto:** o produtor escolhe no cadastro do produto 7, 15 ou 30 dias (`Produto.garantia_dias`; o
  mínimo é o direito de arrependimento do CDC). A garantia aparece na página do produto e no checkout e fica congelada
  no pedido (`Pedido.garantia_dias`). Na aprovação, o pagamento grava `aprovado_em` e `garantia_ate`, e cada crédito
  da venda no livro-razão só é liberado depois de `garantia_ate` (e da liquidação da parcela).
- **Reembolso pelo comprador:** dentro da garantia, a conta dona do pedido pede o reembolso na página do pedido ou em
  "Meus pedidos" (`/pagamentos/pedidos/<id>/reembolso/`), com motivo opcional. É automático: o estorno do que falta é
  disparado na hora (`pagamentos.services.solicitar_reembolso`) e o webhook do gateway confirma, revoga o acesso e
  debita as partes. A sessão do navegador e o link do e-mail não bastam para pedir: só a conta logada. Em disputa,
  depois do prazo ou com o reembolso já pedido, o botão some e a view recusa. Nada fica bloqueado durante a garantia;
  quem quiser liberar o conteúdo aos poucos usa a liberação por dias (#18).
- **Saque:** o produtor ou o afiliado saca o saldo disponível em `/recebimentos/saque/`, com o valor que escolher (o padrão é
  todo o disponível), a partir do saque mínimo do painel. A taxa por saque é dele: sai do valor sacado e vira um
  lançamento próprio no livro-razão. Só com a conta de recebimento ativa; o dinheiro vai para a conta bancária
  verificada no gateway. Saldo negativo (reembolso ou contestação depois de um saque) bloqueia o saque até as
  próximas vendas cobrirem.
- **E-mails:** o comprador recebe "reembolso solicitado" e "reembolso concluído"; o produtor, "venda reembolsada"
  (com o motivo), "venda contestada" e "contestação aceita pelo banco", e "saque solicitado/concluído/não concluído".
- **Ambiente local:** com o `GatewayFalso`, o pedido com reembolso pedido mostra "Simular a confirmação".

#### Afiliação (#10)

- **Configuração por produto:** na aba "Afiliados" do produto (`/produtor/afiliados/produtos/<id>/`), o produtor
  escolhe a afiliação (fechada, com aprovação ou aberta), a comissão (1% a 80%), o prazo do cookie (1 a 180 dias) e
  uma página de vendas externa opcional (https). Ali ele aprova, recusa e revoga afiliados.
- **Quem se afilia:** qualquer conta com "Dados de recebimento" (`/afiliados/recebimento/`; o produtor usa os
  "Dados de produtor", em `/produtor/dados/`) e conta no gateway padrão, mesmo em verificação, pela vitrine em
  `/afiliados/`. O produtor não se afilia ao próprio produto.
- **Área do afiliado:** "Área do afiliado", no menu do topo para quem está logado, tem menu lateral próprio com
  Painel, Vitrine, Minhas afiliações, Dados de recebimento e Recebimentos (este só para quem já recebe).
- **Link e cookie:** `/a/<código>/` conta o clique, grava o cookie assinado `omiva_afiliado_<id do produto>` pelo
  prazo do produto e redireciona. Vale o último link clicado. As regras ficam em `omiva/afiliados/services.py`.
- **Comissão:** percentual do valor pago à vista menos a taxa da plataforma, arredondado para baixo
  (`financeiro.rateio.calcular`); os juros e o custo do "sem juros" ficam fora. A afiliação e a comissão ficam
  congeladas no pedido no checkout. Compra do próprio afiliado (conta, e-mail ou CPF) não tem comissão. Se, na
  cobrança, a conta do afiliado não recebe, a venda segue sem ele (`afiliados.services.afiliado_da_cobranca`).
- **E-mails:** pedido de afiliação ao produtor; aprovação, recusa e comissão ao afiliado.

#### Painéis (#11)

- **Produtor:** `/produtor/` abre no painel (a lista de produtos fica em `/produtor/produtos/`), com vendas,
  faturamento, a parte dele, reembolsos e contestações, vendas com afiliado e cliques por produto, um gráfico por dia
  e a lista das vendas com o comprador. O período é de 7, 30 ou 90 dias ou de datas livres (até 366 dias), e a venda
  conta no dia da aprovação do pagamento (`Pagamento.aprovado_em`). `/produtor/vendas.csv` exporta as vendas do
  período (UTF-8 com BOM, `;` e vírgula decimal, para o Excel em pt-BR).
- **Afiliado:** aba "Painel" em `/afiliados/painel/`, com cliques, vendas e comissões, sem dados do comprador.
- **Extrato e agenda:** em `/recebimentos/extrato/` (e `extrato.csv`) e `/recebimentos/agenda/`, a partir do
  livro-razão. "Contestar" num dia da agenda manda um e-mail ao "E-mail de contato" do painel de configurações.
- As consultas ficam em `omiva/financeiro/paineis.py` e filtram sempre pelo usuário logado. O gráfico usa o
  Chart.js 4.6.3 servido em `omiva/static/financeiro/vendor/` e o `financeiro/js/grafico.js`.

| Variável                        | Obrigatória em produção                   | Descrição                                                                                   |
| ------------------------------- | ----------------------------------------- | ------------------------------------------------------------------------------------------- |
| `PAGAMENTOS_IDEMPOTENCY_PREFIX` | **sim** (padrão `omiva` fora de produção) | Prefixo somado ao pk do Pagamento nas chaves de idempotência enviadas ao gateway: evita que dois ambientes na mesma conta do gateway colidam no mesmo pk (ex.: `producao`). |

Em produção (`config/settings/production.py`) `PAGAMENTOS_IDEMPOTENCY_PREFIX` é lida **sem default**: se faltar,
o boot falha com `ImproperlyConfigured`. Os system checks (`manage.py check`) falham se um gateway registrado não tiver
as capacidades obrigatórias (`pagamentos.E002`) ou se o gateway falso estiver registrado fora de `DEBUG`
(`pagamentos.E003`), e `pagamentos.W003` avisa se o prefixo ainda estiver no valor default (`omiva`) fora de `DEBUG`.
Os segredos de cada gateway entram no `.envs` com o adaptador dele.

O webhook de cada provedor chega em `/pagamentos/webhook/<provedor>/`.

Variáveis que saíram na #2, junto com a Stripe: `STRIPE_API_KEY`, `STRIPE_PUBLIC_KEY` e `STRIPE_WEBHOOK_SECRET`
(apagar do `.envs`) e `STRIPE_IDEMPOTENCY_PREFIX` (renomeada para `PAGAMENTOS_IDEMPOTENCY_PREFIX`, mesmo valor).
`DJANGO_ALLOWED_HOSTS` passou a ser obrigatória em produção (não tem mais o default `gnpsistemas.com.br`).

#### Estorno pelo admin

Um estorno total pode ser disparado pelo admin (`Pagamentos › Pagamentos`, action "Estornar totalmente os
pagamentos selecionados"), com página de confirmação. A action "Estornar parte do valor do pagamento selecionado"
pede o valor e estorna só ele, rateado entre as partes; o pagamento continua aprovado e o acesso continua. É também
o caminho da staff depois do fim da garantia. As duas ações só aparecem para usuários com a permissão
`pagamentos | pagamento | Pode estornar pagamento` (`pagamentos.estornar_pagamento`) — conceda-a a poucos
operadores; superusuários já a têm. A action apenas solicita o estorno ao provedor (idempotente por pagamento) e
grava um `PagamentoEvento` `app.estorno_solicitado`; o status do pagamento (e a revogação do acesso) continua
vindo dos webhooks de estorno do provedor.

Só pagamentos **aprovados** com `id_transacao_externo` preenchido (pelo webhook ou pela reconciliação) podem ser
estornados. Se a aprovação chegou sem ele e a consulta ao provedor falhou, rode (idempotente, repita até
"Verificados: 0"):

    just manage preencher_id_transacao_externo

#### Checkout por produto e compra sem conta

Cada produto à venda tem o checkout em `/checkout/<slug>/` (botão "Comprar agora" da página do produto), sem
carrinho: uma página com nome, e-mail, CPF e celular, cupom do produtor, Pix ou cartão com as parcelas. O POST fecha
o pedido (`vendas/checkout.py`) e já inicia o pagamento.

- **Sem conta**: os dados ficam no `Pedido` (`comprador_*`). A conta só nasce na aprovação do pagamento
  (`vendas.compradores.vincular_conta`, chamada por `aplicar_status`); se o e-mail já é de uma conta, a compra vai para
  ela, sem login e sem a tela revelar que a conta existe. A conta nova recebe no e-mail de confirmação o link de
  primeiro acesso (`/usuarios/primeiro-acesso/...`): definir a senha verifica o e-mail e já faz o login. O link vale
  pelos dias do painel (Configurações de vendas → "Validade do link de primeiro acesso", padrão 7) e uma vez só.
- **Acesso ao pedido sem login**: pela sessão do navegador que fechou o checkout ou pelo link do e-mail "pedido
  recebido" (`vendas.acesso`). Nunca pelo e-mail digitado.
- **Logado**: o e-mail é o da conta; nome, CPF e celular vêm da conta e, se faltarem, são gravados nela na compra.
- **Parcelas**: até o máximo do gateway, sem as de valor abaixo do mínimo do painel (Configurações de pagamentos →
  "Valor mínimo da parcela", padrão R$ 5,00). O produtor escolhe no produto até quantas são sem juros; os juros
  delas saem da parte dele, e o formulário do produto mostra quanto ele recebe em cada uma.
- **Duplicidade**: o mesmo envio do formulário (duplo clique, refresh) devolve o mesmo pedido, e o pedido em aberto
  do mesmo e-mail e produto que o navegador ou a conta já tem é reaproveitado.
- **Rate limit**: checkout 10/min e cupom 20/min por IP; pagar, status e retorno por usuário ou IP.

#### Prazo de pagamento do pedido

Um pedido mantém os valores do momento em que foi fechado, mas só pelo **prazo de pagamento** definido no painel
(Configurações de vendas → "Prazo para pagar o pedido", padrão 24 horas):

- a cobrança no provedor nasce expirando no fim do prazo (cada adaptador ajusta aos limites de validade do provedor);
- "Pagar agora" recusa pedido vencido e orienta o cliente a fazer uma nova compra, com os preços atuais;
- a task `pagamentos-cancelar-pedidos-vencidos` (a cada 10 minutos) cancela o pedido vencido sem pagamento
  (`Pedido.cancelado_em` e "cancelado" no histórico), o que libera na hora o uso do cupom. Um pedido com cobrança
  ainda em andamento no provedor (boleto/pix aguardando) espera ela se resolver. Se um pagamento for aprovado mesmo
  assim, o pagamento vale: o pedido volta a ser pago e o caso fica registrado em log ERROR.

### Celery (worker + beat)

Tarefas assíncronas e periódicas rodam no Celery, com o Redis da stack como broker (`CELERY_BROKER_URL`, padrão
`REDIS_URL`). A configuração está em `config/celery_app.py` e no bloco `# Celery` de `config/settings/base.py`;
cada app define suas tasks em `tasks.py`. A agenda das periódicas fica no banco (`django-celery-beat`): cada entrada é
criada por data migration (ex.: `pagamentos/migrations/0002_agendar_tarefas.py`) e os intervalos são ajustados
pelo admin em "Periodic tasks", sem reiniciar o beat.

Os serviços `celeryworker` e `celerybeat` sobem junto com a stack (`just up`) tanto em
`docker-compose.local.yml` quanto em `docker-compose.production.yml`. **Não escale o `celerybeat`**: uma única
instância por stack, senão cada task periódica é agendada em dobro.

Comandos úteis:

    just celery-logs                      # logs do worker e do beat
    just celery inspect ping              # o worker está vivo?
    just celery inspect scheduled         # tasks agendadas
    just manage shell -c "from config.celery_app import debug_task; debug_task.delay()"   # smoke test: aparece no log do worker

Sem Docker, com o `.venv` ativo e as variáveis de ambiente carregadas:

    celery -A config.celery_app worker -l INFO
    celery -A config.celery_app beat -l INFO -s /tmp/celerybeat-schedule

Nos testes (`config/settings/test.py`) as tasks rodam de forma síncrona (`CELERY_TASK_ALWAYS_EAGER`), sem broker.

### Área do produtor e upload em partes

A área do produtor (`/produtor/`) cadastra produtos, módulos, aulas, vídeos, arquivos e cupons. Vídeos e arquivos
não vão no POST do formulário: o navegador os envia antes, em partes de 10 MB (`omiva/conteudos/envios.py` e
`omiva/static/conteudos/js/envio_em_partes.js`), e o formulário recebe só o id do envio completo. Assim nenhuma
requisição passa do timeout do gunicorn, mesmo com vídeos de vários GB.

Os limites (tamanho máximo e extensões de vídeo e de arquivo, tamanho da capa) e o preço mínimo de um produto ficam
no painel de configurações. Envios parados há mais de 24 horas são apagados pela tarefa periódica
`conteudos-limpar-envios-abandonados` (agendada em `conteudos/migrations/0003_agendar_limpeza_de_envios.py`). Se a
geração do HLS falhar, o produtor vê o erro e pode processar de novo, e a equipe (`ADMINS`) recebe um e-mail.

## Deployment

The following details how to deploy this application.

### Docker

See detailed [cookiecutter-django Docker documentation](https://cookiecutter-django.readthedocs.io/en/latest/3-deployment/deployment-with-docker.html).
