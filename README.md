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

- **Pedido recebido**, ao fechar o pedido (checkout, ou pedido criado pela equipe sem "pular pagamento"): itens,
  total, prazo para pagar e o botão "Pagar agora". Templates em `templates/vendas/email/pedido_criado_*`.
- **Pagamento confirmado**, quando um pagamento passa de pendente (ou de cancelado, na reabertura) para aprovado em
  `pagamentos.services.aplicar_status`, seja qual for a origem (webhook, "Pagar agora", página do pedido ou de
  retorno, reconciliação, "pular pagamento" no pedido criado pela equipe). Webhook reentregue ou aprovação repetida
  não reenviam; a disputa ganha também não. Templates em `templates/pagamentos/email/pagamento_confirmado_*`.

Os dois saem pelo `AccountAdapter`, com o mesmo remetente, prefixo de assunto e layout dos e-mails da conta, em
tasks Celery enfileiradas depois do commit (`omiva/core/emails.py`). Falha de SMTP tenta de novo 5 vezes, com
espera crescente, e depois fica no log; nunca derruba o webhook. Os links usam `URL_BASE`: `http://localhost:8000`
fora de produção e, em produção, `https://` + o `DOMINIO` do `.env` da stack, que o `docker-compose.production.yml`
repassa ao container como `DJANGO_DOMINIO`. O `Site` não serve para isso: ele tem um domínio só, e produção e
homologação rodam com domínios diferentes.

### Pagamentos (Stripe)

O app `pagamentos` usa a Stripe (Checkout Sessions, `ui_mode="elements"`). Variáveis de ambiente:

| Variável                      | Obrigatória em produção | Descrição                                                                                   |
| ------------------------------ | ----------------------- | ------------------------------------------------------------------------------------------- |
| `PAGAMENTOS_GATEWAY_PADRAO`    | não (padrão `stripe`)   | Provedor usado para novas cobranças (chave de `omiva.pagamentos.gateways.GATEWAYS`).      |
| `STRIPE_API_KEY`               | **sim**                 | Chave secreta (`sk_live_...`; `sk_test_...` só em desenvolvimento/sandbox).                 |
| `STRIPE_PUBLIC_KEY`            | **sim**                 | Chave publicável (`pk_live_...`), usada pelo front-end do checkout.                          |
| `STRIPE_WEBHOOK_SECRET`        | **sim**                 | Segredo de assinatura do endpoint de webhook (`whsec_...`), gerado no Dashboard da Stripe.  |
| `STRIPE_IDEMPOTENCY_PREFIX`    | **sim** (padrão `omiva` fora de produção) | Prefixo somado ao pk do Pagamento nas idempotency keys enviadas à Stripe — evita que dois ambientes usando chaves do mesmo modo (test/live) colidam no mesmo pk (ex.: `producao`, `homologacao`). |

Em desenvolvimento/testes as três primeiras podem ficar vazias (o app sobe, mas nenhuma cobrança funciona). Em
produção (`config/settings/production.py`) todas as quatro são lidas **sem default**: se faltarem, o boot falha
com `ImproperlyConfigured`. Além disso o system check `pagamentos.E001` (`manage.py check`) falha se uma das três
primeiras estiver vazia com `DEBUG=False`, `pagamentos.W002` avisa se a chave de API for de teste fora de `DEBUG`,
e `pagamentos.W003` avisa se `STRIPE_IDEMPOTENCY_PREFIX` ainda estiver no valor default (`omiva`) fora de
`DEBUG` — cada ambiente real precisa do seu próprio valor, senão dois ambientes esquecidos colidem entre si.

Exemplo para `.envs/.production/.django`:

    PAGAMENTOS_GATEWAY_PADRAO=stripe
    STRIPE_API_KEY=sk_live_...
    STRIPE_PUBLIC_KEY=pk_live_...
    STRIPE_WEBHOOK_SECRET=whsec_...
    STRIPE_IDEMPOTENCY_PREFIX=producao

O endpoint de webhook (`/pagamentos/webhook/stripe/`) precisa estar habilitado no Dashboard da Stripe (produção e
sandbox) para os eventos: `checkout.session.completed`, `checkout.session.async_payment_succeeded`,
`checkout.session.async_payment_failed`, `checkout.session.expired`, `refund.created`, `refund.updated`,
`refund.failed`, `charge.dispute.created` e `charge.dispute.closed`.

#### Estorno total pelo admin

Um estorno total pode ser disparado pelo admin (`Pagamentos › Pagamentos`, action "Estornar totalmente os
pagamentos selecionados"), com página de confirmação. Só aparece para usuários com a permissão
`pagamentos | pagamento | Pode estornar pagamento` (`pagamentos.estornar_pagamento`) — conceda-a a poucos
operadores; superusuários já a têm. A action apenas solicita o estorno à Stripe (idempotente por pagamento) e
grava um `PagamentoEvento` `app.estorno_solicitado`; o status do pagamento (e a revogação do acesso) continua
vindo dos webhooks `refund.*`.

Só pagamentos **aprovados** com `id_transacao_externo` (o PaymentIntent `pi_...`) preenchido podem ser
estornados. O campo é preenchido pelo webhook `checkout.session.completed` e pela reconciliação; para os
pagamentos aprovados antes de o campo existir, rode uma vez após migrar (idempotente, repita até
"Verificados: 0"):

    just manage preencher_id_transacao_externo

#### Preços no carrinho e no checkout

O cliente paga sempre o preço **atual** do produto; o carrinho não garante o preço de quando o item foi
adicionado. Ao abrir a página do carrinho e ao finalizar a compra, `Carrinho.reprecificar()` atualiza o preço de
cada item, refaz os descontos pela promoção vigente (a mesma que a vitrine mostra) e recalcula o valor do cupom.
Se o total mudou no checkout, o pedido não é criado: o usuário volta ao carrinho com um aviso e confirma de novo.

Um pedido já criado mantém os valores do momento do checkout, mas só pelo **prazo de pagamento** definido no admin
(Configurações de vendas → "Prazo para pagar o pedido", padrão 24 horas, contado a partir do checkout):

- a cobrança na Stripe nasce expirando no fim do prazo. A Stripe exige de 30 minutos a 24 horas de validade: faltando
  menos de 30 minutos, a sessão dura 30 minutos; com prazo acima de 24 horas, o cliente gera outra sessão depois;
- "Pagar agora" recusa pedido vencido e orienta o cliente a refazer a compra pelo carrinho, com os preços atuais;
- a task `pagamentos-cancelar-pedidos-vencidos` (a cada 10 minutos) cancela o pedido vencido sem pagamento
  (`Pedido.cancelado_em` e "cancelado" no histórico), o que libera na hora o uso do cupom. Um pedido com cobrança
  ainda em andamento no provedor (sessão aberta, boleto/pix aguardando) espera ela se resolver. Se um pagamento for
  aprovado mesmo assim, o pagamento vale: o pedido volta a ser pago e o caso fica registrado em log ERROR.

### Celery (worker + beat)

Tarefas assíncronas e periódicas rodam no Celery, com o Redis da stack como broker (`CELERY_BROKER_URL`, padrão
`REDIS_URL`). A configuração está em `config/celery_app.py` e no bloco `# Celery` de `config/settings/base.py`;
cada app define suas tasks em `tasks.py`. A agenda das periódicas fica no banco (`django-celery-beat`): cada entrada é
criada por data migration (ex.: `pagamentos/migrations/0006_agendar_reconciliacoes.py`) e os intervalos são ajustados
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

## Deployment

The following details how to deploy this application.

### Docker

See detailed [cookiecutter-django Docker documentation](https://cookiecutter-django.readthedocs.io/en/latest/3-deployment/deployment-with-docker.html).
