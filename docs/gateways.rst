.. _gateways:

Gateways de pagamento
======================================================================

O Omiva não depende de um gateway específico. O domínio (pedido, pagamento,
rateio, livro-razão e acesso) fala com o provedor só pela interface
``PagamentoGateway`` (``omiva/pagamentos/gateways/base.py``). Cada provedor é
um adaptador registrado em ``GATEWAYS`` (``omiva/pagamentos/gateways/__init__.py``).
Trocar de gateway é escrever um adaptador novo e escolhê-lo no painel, sem
mexer no domínio.

Escolha do gateway
----------------------------------------------------------------------

O gateway das cobranças novas é escolhido pela equipe no painel de
configurações, na aba **Pagamentos** (``ConfiguracaoPagamentos.gateway_padrao``),
e não por variável de ambiente. A lista mostra só os gateways disponíveis
(``gateways_disponiveis()``): registrados, com as capacidades obrigatórias e
sem configuração pendente. Cada um aparece com quantos produtores já têm
conta de recebimento nele.

Trocar um gateway já escolhido pede confirmação. Depois de salvar, a task
``criar_contas_do_gateway`` cria a conta de cada produtor que ainda não tem
uma no gateway novo. Pagamentos antigos continuam no gateway em que foram
feitos (``Pagamento.provedor``), e o webhook de cada provedor continua
chegando em ``/pagamentos/webhook/<provedor>/``.

Sem gateway escolhido, nada fica à venda: ``Produto.objects.a_venda()``
volta vazio. O produto também só fica à venda se o produtor tiver conta de
recebimento no gateway padrão que não foi recusada (``ContaRecebimento``,
situação pendente ou ativa). A conta pendente de verificação vende; só o
repasse espera a conta ativa.

Também ficam no painel as taxas da plataforma (percentual e fixa), os juros
mensais do parcelamento (Tabela Price), a taxa por saque e o saque mínimo. A
garantia é do produto (7, 15 ou 30 dias, escolhida pelo produtor) e fica
congelada no pedido.

Escrevendo um adaptador
----------------------------------------------------------------------

1. Crie ``omiva/pagamentos/gateways/<provedor>.py`` com uma subclasse de
   ``PagamentoGateway``. Declare ``provedor`` (igual à chave do registro),
   ``nome`` (o que aparece no painel) e ``capacidades``.
2. Registre a classe em ``GATEWAYS`` com o caminho de import
   (``"<provedor>": "omiva.pagamentos.gateways.<provedor>.GatewayX"``).
3. Segredos (chave da API, segredo do webhook) vêm do ``.envs``, lidos nos
   settings. Se faltar algum, ``configuracao_pendente()`` devolve o nome das
   variáveis ausentes e o gateway não aparece no painel.
4. Escreva o teste de contrato (ver abaixo) e os testes do que for próprio do
   provedor.

O system check ``pagamentos.E002`` derruba o boot se um gateway registrado não
tiver as capacidades obrigatórias ou se a chave do registro não for igual ao
``provedor`` da classe.

Capacidades
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

``Capacidades`` diz o que o gateway sabe fazer:

``split_n_recebedores`` (obrigatória)
  Divide uma cobrança entre vários recebedores (plataforma, produtor e
  afiliado).
``repasse_controlado`` (obrigatória)
  A plataforma decide quando o saldo de cada recebedor é transferido para a
  conta bancária dele.
``meios``
  Meios aceitos (``Meio``: pix, cartão, boleto). O checkout oferece Pix e
  cartão (``MEIOS_DO_CHECKOUT``).
``parcelas_max``
  Máximo de parcelas no cartão.
``estorno_parcial``
  Aceita estornar só parte do valor.
``valor_minimo_centavos``
  Menor cobrança aceita. Um pedido abaixo dela é recusado antes de chamar o
  gateway.

Métodos
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Todos recebem e devolvem os tipos normalizados de ``base.py``. Nenhum
objeto do SDK do provedor sai do adaptador. Valores vão em centavos
(``int``).

``config_checkout(meio)``
  Como a página de pagamento funciona para o meio (``ConfigCheckout``, ver
  abaixo).
``criar_cobranca(pagamento, return_url, *, expira_em, rateio, comprador, token_cartao="")``
  Cria a cobrança com o split já dividido (``rateio``: lista de
  ``ParteRateio``, que soma o valor do pagamento e tem exatamente uma parte
  com ``paga_taxas``, a da plataforma). ``comprador`` (``Comprador``: nome,
  e-mail, CPF e celular, só dígitos) traz os dados que o checkout gravou no
  pedido; o adaptador os traduz para o cliente do provedor. A compra pode
  ser de quem ainda não tem conta: nunca leia o comprador de
  ``pagamento.pedido.usuario``. Devolve ``CobrancaCriada``. Para Pix,
  preencha ``pix_copia_e_cola`` (e ``pix_qr_code``, se houver). Para
  redirecionamento, preencha ``url_pagamento``. Falha levanta
  ``CobrancaFalhou``.
``recuperar_cobranca(pagamento)``
  Retoma uma cobrança pendente (o comprador voltou à página do pedido).
  Levanta ``CobrancaConcluida`` se ela não está mais aberta.
``consultar_status(pagamento)`` e ``consultar_id_transacao(pagamento)``
  Usados na volta do comprador e na reconciliação. ``SituacaoCobranca``
  traz o status já traduzido para ``Pagamento.Status`` e o valor cobrado,
  que o domínio confere antes de aprovar.
``prazos_liquidacao(meio, parcelas, aprovado_em)``
  Quando o gateway libera cada parcela: uma data por parcela, em ordem. O
  livro-razão libera o crédito no que vier depois, a liquidação ou o fim da
  garantia do pedido (``Pagamento.garantia_ate``).
``estornar(pagamento, *, centavos, rateio, chave)``
  Estorno total ou parcial, com a parte de cada recebedor
  (``financeiro.partes_do_estorno``). A ``chave`` é de idempotência: a mesma
  chave devolve o mesmo estorno. Quem chama é a staff, no admin, ou o
  comprador, no reembolso dentro da garantia; nos dois casos o webhook de
  estorno é que confirma.
``criar_recebedor(usuario, *, chave)``, ``consultar_recebedor(id)`` e ``link_verificacao(id)``
  Conta de recebimento do produtor ou do afiliado, com os dados de
  ``DadosCadastrais``. O nome da pessoa física é o da conta
  (``Usuario.nome_completo``), não um campo dos dados cadastrais. A
  verificação de identidade é feita no site do gateway, pelo link.
``consultar_saldo(id)``
  Saldo do recebedor no gateway (``Saldo``), comparado todo dia com o
  livro-razão (``conferir_saldos``).
``criar_repasse(id, centavos, *, chave)``
  Transferência do saldo para a conta bancária do recebedor (o saque pedido
  por ele), idempotente pela chave. ``centavos`` já vem sem a taxa por saque
  do painel: o domínio supõe que o gateway cobra a taxa do saldo do
  recebedor, e o livro-razão debita as duas coisas.
``processar_webhook(request)``
  Confere a assinatura (``WebhookInvalido`` se não bater) e devolve um
  ``EventoWebhook``. O ``assunto`` diz se o evento é de cobrança, recebedor
  ou repasse. Quem aplica o evento é ``pagamentos.services.processar_evento``,
  não o adaptador.

Checkout e tokenização do cartão
----------------------------------------------------------------------

``config_checkout`` devolve um ``ConfigCheckout``:

``tipo``
  ``redirecionamento`` (o comprador vai para ``url_pagamento``), ``pix``
  (página do Omiva com QR Code e copia e cola, que acompanha o status por
  polling) ou ``cartao`` (formulário do Omiva com a tokenização do gateway).
``scripts``
  JS que a página de pagamento carrega: URL ``https://`` do provedor ou
  caminho de arquivo estático.
``origens_csp``
  Origens que o gateway precisa na CSP, por diretiva (por exemplo
  ``{"script-src": ("https://js.gateway.com",), "connect-src": (...)}``).
  Elas são somadas à política **só na resposta da página de pagamento**
  (``com_csp_do_checkout``), no modo em vigor (``enforce`` ou
  ``report-only``). O resto do site não muda.
``chave_publica``
  Chave pública do gateway, entregue ao JS em ``data-chave-publica``.

O cartão aparece em dois formulários genéricos: o do checkout por produto
(``vendas/checkout.html``, com os dados do comprador, o cupom e o Pix na
mesma página) e o da página do pedido
(``pagamentos/pagamento_checkout_cartao.html``). O JS do adaptador segue
este contrato nos dois:

- O formulário tem ``data-checkout-cartao`` e ``data-chave-publica``.
- No checkout por produto, o formulário tem ``data-meio`` com o meio
  escolhido. Com ``data-meio`` diferente de ``cartao`` (o comprador escolheu
  Pix), o JS não faz nada no ``submit``.
- Os campos do cartão têm ``data-cartao="numero"``, ``"nome"``,
  ``"validade"`` e ``"cvv"`` e **não têm** ``name``: nunca chegam ao servidor
  do Omiva.
- No ``submit``, o JS lê esses campos, gera o token com a biblioteca do
  gateway e grava o token no campo oculto ``token_cartao`` antes do envio.
  Se não conseguir, chama ``preventDefault()``, mostra
  ``[data-cartao-erro]`` e reabilita o botão.
- O formulário também manda ``meio=cartao`` e ``parcelas``. A view recalcula
  os juros e o rateio; o valor nunca vem do navegador.

``omiva/static/pagamentos/js/tokenizacao_falsa.js`` é a implementação de
referência, usada pelo gateway falso.

Rateio e livro-razão
----------------------------------------------------------------------

O app ``financeiro`` guarda o dinheiro em centavos:

- ``financeiro.rateio.calcular`` divide cada venda: a plataforma fica com a
  taxa (percentual + fixa) e, no parcelado, com os juros da Tabela Price; o
  afiliado, com o percentual dele sobre o preço à vista menos a taxa (#10);
  o produtor, com o resto. No "sem juros", o produtor paga os juros. O
  ``Rateio`` é gravado junto com o ``Pagamento``, com as taxas da época. O
  afiliado só entra se tiver conta que recebe no gateway da cobrança
  (``afiliados.services.afiliado_da_cobranca``); sem ela, a parte dele fica
  com o produtor e o split não fica sem recebedor.
- ``Lancamento`` é o livro-razão: um crédito por parte e por parcela quando
  o pagamento é aprovado, liberado depois da garantia e da liquidação, e
  débitos no estorno, no chargeback e no saque (o repasse e a taxa dele). Tudo é idempotente por
  ``chave``. Os lançamentos de venda, estorno e chargeback só nascem pelos
  efeitos de ``pagamentos.services.aplicar_status`` e de
  ``registrar_estorno``.
- ``financeiro.services.saldo`` calcula o disponível e o a liberar a partir
  do livro-razão. A tarefa diária "Conferir saldos com o gateway" compara
  esse saldo com o do gateway e avisa a equipe (``ADMINS``) se houver
  divergência.

Suíte de contrato
----------------------------------------------------------------------

``omiva/pagamentos/tests/contrato.py`` tem os testes que todo adaptador
precisa passar: capacidades, ``config_checkout`` de cada meio, cobrança Pix
e cartão parcelado, prazos de liquidação, estorno e repasse idempotentes,
recebedor e saldo, e webhook com assinatura inválida. Para usar, herde a
classe e forneça a fixture ``gateway``:

.. code-block:: python

    from omiva.pagamentos.tests.contrato import ContratoGateway


    class TestContratoGatewayX(ContratoGateway):
        @pytest.fixture
        def gateway(self):
            return GatewayX()

        def token_cartao_aprovado(self):
            return "token de teste do sandbox"

Adaptador que fala com a rede usa dublês das respostas do provedor nos
testes do CI. Os testes contra o sandbox do provedor ficam à parte.

Gateway falso
----------------------------------------------------------------------

``GatewayFalso`` (``omiva/pagamentos/gateways/falso.py``) implementa a
interface inteira sem rede, para o ambiente local e os testes. Ele só é
registrado com ``PAGAMENTOS_GATEWAY_FALSO = True`` (``config/settings/local.py``
e ``test.py``), e o check ``pagamentos.E003`` derruba o boot se ele estiver
registrado fora de ``DEBUG``.

- Pix: a página do pagamento mostra "Simular o pagamento", que leva a
  ``/pagamentos/gateway-falso/cobrancas/<pk>/`` para aprovar ou recusar.
- Cartão: qualquer número com 13 dígitos ou mais é aprovado. Um número
  terminado em ``0002`` é recusado.
- Verificação de identidade: "Verificar identidade", em Recebimentos, leva a
  ``/pagamentos/gateway-falso/recebedores/<id>/`` para aprovar ou recusar a
  conta.
- Webhook: assinado com HMAC da ``SECRET_KEY`` no cabeçalho
  ``X-Gateway-Falso-Assinatura``. ``falso.payload_de_cobranca`` monta o
  payload nos testes.

Ele não guarda estado em memória: o status da cobrança fica no próprio
``id_externo``, e situação do recebedor e saldo vêm do banco. Isso funciona
com o web e o Celery em processos separados.
