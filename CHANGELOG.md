# Changelog

Mudanças relevantes de cada versão do Omiva. O formato segue o
[Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/) e as versões
seguem o [Versionamento Semântico](https://semver.org/lang/pt-BR/).

## [Não lançado]

O projeto passa a se chamar **Omiva** e deixa de ser o LMS de um cliente só. O
deploy exige ação: o pacote Python mudou de `gnp_lms` para `omiva`, os volumes
do compose de produção montam em `/app/omiva/midia` e os nomes padrão de
banco, containers e prefixos citam o nome novo. As migrations foram zeradas
(um banco existente precisa ser recriado), as variáveis `STRIPE_*` saíram,
`STRIPE_IDEMPOTENCY_PREFIX` virou `PAGAMENTOS_IDEMPOTENCY_PREFIX` e
`DJANGO_ALLOWED_HOSTS` passou a ser obrigatória em produção. Até o adaptador
de pagamento (#8), a compra pelo site só funciona com o gateway falso, no
ambiente local. O
produto genérico (#4) reescreveu as migrations iniciais de `conteudos` e
`vendas`: um banco que já rodou as anteriores precisa ser recriado. A área do
produtor (#5) traz migrations novas em `core`, `conteudos` e `vendas`; a
`vendas/0002` apaga os cupons sem produtor (os globais da equipe) e os
descontos de pedido que os usavam. A camada financeira (#6) traz o app
`financeiro` e migrations novas em `core`, `pagamentos` e `financeiro`; o
gateway passa a ser escolhido no painel (aba Pagamentos) e, sem ele, nada
fica à venda. O checkout por produto (#7) traz migrations novas em `core`,
`conteudos`, `usuarios` e `vendas`, só com campos novos. A garantia e o
reembolso (#9) trazem migrations em `conteudos`, `vendas`, `pagamentos`,
`financeiro` e `core`; a de `core` apaga o campo de garantia do painel, que
passou a ser do produto (7 dias nos produtos e pedidos que já existem). A
afiliação (#10) traz o app `afiliados` (com a `0001`) e migrations em
`conteudos` e `vendas`, só com campos novos (os produtos que já existem ficam
com a afiliação fechada); os recebimentos mudam de `/produtor/recebimentos/`
para `/recebimentos/`, e o endereço antigo redireciona. O painel da equipe
(#11) traz migrations em `usuarios`, `conteudos` e `financeiro`, só com
campos, modelo e permissões novos; quem já é da equipe precisa receber as
permissões novas (`suspender_*`, `conferir_divergencia`, `sincronizar_conta`)
no admin, por usuário ou grupo. O nome completo único (#30) traz a
`usuarios/0005`, só de esquema: `Usuario.nome` vira `nome_completo` (o valor
fica) e o `DadosCadastrais.nome_completo` é apagado. O nome que estava só
nos dados cadastrais se perde, e é pedido de novo quando a pessoa editar
"Quero vender" ou "Dados de recebimento".

### Adicionado

- Papel de produtor na mesma conta (#3): "Quero vender", no menu do perfil
  (`/meu-perfil/vender/`), ativa o papel sem aprovação junto com os dados
  cadastrais que o gateway pede ao recebedor, de pessoa física (CPF,
  nascimento, renda, ocupação) ou jurídica (CNPJ, razão social, faturamento e
  sócio-administrador), com telefone e endereço. Depois da ativação, o item
  vira "Dados de produtor" e edita os mesmos dados. CPF, CNPJ, CEP e
  telefone têm máscara (`data-mascara`, no `base.js`). Exige e-mail verificado e
  18 anos completos; CPF e CNPJ têm o dígito verificador conferido (inclusive
  o CNPJ alfanumérico) e não se repetem entre contas. O endereço é preenchido
  pelo CEP com o ViaCEP, liberado no `connect-src` da CSP. Os dados ficam em
  `DadosCadastrais`, que o afiliado (#10) vai reaproveitar.
- Produto genérico com dono (#4): `Produto` de um produtor, do tipo curso
  (módulos e aulas, com ordem) ou e-book (arquivos), com página pública em
  `/produtos/<id>/`. O produto nasce rascunho, a publicação vale na hora e o
  slug é gerado do nome. A staff cadastra pelo Django admin, marca "Em alta"
  e suspende com motivo (ação "Suspender"; "Reativar" desfaz): o produto
  suspenso sai da vitrine e não é mais vendido, mas quem comprou mantém o
  acesso. O dono vê o próprio produto, aulas e arquivos mesmo fora de venda.
- Área do produtor (#5), em `/produtor/`, com link no menu para quem é
  produtor (quem não é vai para "Quero vender"). O produtor cadastra, edita,
  publica, despublica e exclui os próprios produtos; organiza módulos e aulas
  (setas para reordenar, aula pode ir para outro módulo do mesmo curso) e
  envia vídeos e arquivos. O produto de outro produtor dá 404. Publicar exige
  preço mínimo, descrição, capa e ao menos uma aula (curso) ou um arquivo
  (e-book); produto vendido não é excluído, só despublicado. O produto
  suspenso mostra o motivo e a data, e o conteúdo continua editável.
- Upload em partes (#5): vídeos e arquivos vão do navegador em partes de
  10 MB, com barra de progresso, e o form recebe só o envio completo
  (`conteudos/envios.py`, `envio_em_partes.js`). Evita que um vídeo de GB
  estoure o timeout do gunicorn. Envios parados há mais de 24 horas são
  apagados pela tarefa "Apagar envios abandonados" (aba Tarefas do painel).
- Limites no painel de configurações (#5): preço mínimo de um produto
  (R$ 5,00) na aba Vendas; tamanho máximo e extensões de vídeo (4 GB; mp4,
  mov, mkv, webm) e de arquivo (500 MB; pdf, epub, zip, mp3, docx, xlsx,
  pptx) e tamanho da capa (5 MB; JPG, PNG ou WebP) na aba Conteúdos.
- Status do vídeo na área do produtor (#5): pendente, processando, pronto ou
  erro, com "Processar de novo" no erro. A falha ao gerar o HLS manda e-mail
  à equipe (`ADMINS`).
- Camada financeira independente de gateway (#6). A interface
  `PagamentoGateway` ganha capacidades (split entre vários recebedores e
  repasse controlado são obrigatórios), meios (Pix e cartão parcelado em até
  12x), conta de recebimento, saldo, repasse, prazos de liquidação e estorno
  parcial. Detalhes e o guia do adaptador em `docs/gateways.rst`.
- Aba "Pagamentos" no painel de configurações (#6): gateway das cobranças
  novas (com quantos produtores já têm conta em cada um e confirmação ao
  trocar), taxa da plataforma (9,90% + R$ 1,99) e juros do parcelamento
  (2,99% a.m., Tabela Price). Ao trocar de gateway, as contas que faltam são
  criadas em segundo plano. A garantia, que nasceu nesta aba, passou a ser do
  produto na #9.
- Rateio de cada venda (#6): a plataforma fica com a taxa e, no parcelado,
  com os juros; o produtor com o resto, menos a comissão do afiliado. No
  parcelado "sem juros", o produtor paga os juros. Os valores são gravados
  em centavos junto com o pagamento, com as taxas da época.
- Livro-razão (#6): um lançamento por parte e por parcela em cada venda,
  liberado depois da garantia e da liquidação pelo gateway, e débitos no
  estorno (total ou parcial, na proporção de cada parte), no chargeback e no
  repasse. Uma tarefa diária ("Conferir saldos com o gateway") compara o
  saldo do livro com o do gateway e avisa a equipe se divergir.
- Conta de recebimento do produtor (#6): criada no gateway quando ele ativa o
  "Quero vender". Em `/produtor/recebimentos/` (menu "Recebimentos") ele vê a
  situação da conta, faz a verificação de identidade e acompanha o saldo
  disponível e a liberar, como produtor e como afiliado.
- Pagamento com Pix (QR Code e copia e cola, com a confirmação automática na
  página) e com cartão, com a escolha das parcelas (#6). Os dados do cartão
  são tokenizados no navegador pelo JS do gateway e não passam pelo
  servidor; as origens do gateway entram na CSP só na página de pagamento.
- Gateway falso para o ambiente local e os testes (#6), com simulação de
  Pix, cartão aprovado ou recusado, verificação de identidade e webhook, e a
  suíte de contrato que todo adaptador precisa passar
  (`omiva/pagamentos/tests/contrato.py`).
- Checkout por produto, sem carrinho e sem exigir conta (#7), em
  `/checkout/<slug>/` (botão "Comprar agora" da página do produto). Numa página
  só, o comprador informa nome, e-mail, CPF e celular, aplica o cupom do
  produtor (o preço e as parcelas mudam na hora), escolhe Pix ou cartão e paga.
  Quem compra sem conta acompanha o pedido no mesmo navegador ou pelo link do
  e-mail "pedido recebido". A conta é criada (ou a do e-mail é usada) só na
  aprovação do pagamento, e o e-mail de confirmação leva o link para definir a
  senha, que também verifica o e-mail. Quem está logado não digita de novo os
  dados da conta. O mesmo envio e o pedido em aberto da mesma pessoa não viram
  dois pedidos. Rate limit no checkout, no cupom e nas telas de pagamento.
- Parcelas sem juros oferecidas pelo produtor (#7): no formulário do produto,
  até quantas parcelas o comprador paga sem juros, com a tabela de quanto o
  produtor recebe em cada uma (os juros saem da parte dele).
- Configurações novas no painel (#7): valor mínimo da parcela no cartão
  (Pagamentos, padrão R$ 5,00) e validade do link de primeiro acesso (Vendas,
  padrão 7 dias).
- Garantia por produto (#9): o produtor escolhe 7, 15 ou 30 dias no cadastro
  do produto. A garantia aparece na página do produto e no checkout, fica
  congelada no pedido e define quando o valor da venda é liberado para saque.
- Reembolso pelo comprador dentro da garantia (#9): a conta dona do pedido
  pede pela página do pedido ou por "Meus pedidos", com motivo opcional, e o
  estorno é disparado na hora no gateway. Quando o gateway confirma, o acesso
  é revogado e a venda sai do saldo do produtor. Sem login, em disputa ou fora
  do prazo não dá para pedir.
- Saque pelo produtor (#9) em "Recebimentos", do saldo disponível, com a lista
  dos últimos saques. A taxa por saque (paga pelo produtor) e o saque mínimo
  ficam no painel (Pagamentos, padrão R$ 0,00 e R$ 10,00). Saldo negativo
  aparece na tela e bloqueia o saque.
- E-mails da garantia (#9): reembolso solicitado e concluído ao comprador;
  venda reembolsada (com o motivo), contestação aberta e perdida e saque
  solicitado, concluído ou não concluído ao produtor.
- Estorno parcial pelo admin (#9): a staff informa o valor, que é rateado
  entre as partes; o pagamento continua aprovado.
- Afiliação por produto (#10). Na aba "Afiliados" do produto, o produtor
  escolhe a afiliação (fechada, com aprovação ou aberta), a comissão (de 1% a
  80% do valor pago à vista, depois da taxa da plataforma), o prazo do cookie
  (de 1 a 180 dias, padrão 60) e, se quiser, uma página de vendas externa
  (https). Ele aprova ou recusa os pedidos e revoga afiliados, e vê os
  cliques e as vendas de cada um. Fechar a afiliação só barra pedidos novos.
- Vitrine de afiliação e "Minhas afiliações" (#10), em `/afiliados/` e no
  menu do perfil: produtos de outros produtores que aceitam afiliados, com a
  comissão em % e a estimativa em reais, e as afiliações da pessoa com o
  status, o link para copiar e os cliques. Só se afilia quem tem dados de
  recebimento e conta no gateway (mesmo em verificação).
- Link de afiliado `/a/<código>/` (#10): conta o clique (sem IP nem
  navegador; acima de 30 por minuto do mesmo IP, só deixa de contar), grava
  um cookie assinado por produto com o prazo do produto e leva à página de
  vendas externa ou à do produto. Vale o último link clicado, e visita direta
  não apaga o cookie.
- Comissão do afiliado na venda (#10): no checkout, a afiliação do cookie
  fica congelada no pedido com a comissão do produto, e a venda entra no
  rateio com a parte do afiliado. Autoafiliação e compra do próprio afiliado
  (mesma conta, e-mail ou CPF) não geram comissão. A revogação depois do
  checkout não tira a venda do afiliado. Se, na cobrança, a conta dele não
  puder receber, a venda segue sem afiliado e a comissão fica com o
  produtor. Com cupom, a comissão sai do preço com desconto.
- "Dados de recebimento" no perfil (`/meu-perfil/recebimento/`, #10): o
  afiliado informa os dados cadastrais e ganha a conta no gateway sem virar
  produtor.
- E-mails da afiliação (#10): pedido de afiliação ao produtor; aprovação ou
  recusa e "você ganhou uma comissão" ao afiliado.
- Painel do produtor (#11), a nova página inicial de `/produtor/`: vendas,
  faturamento, a parte do produtor, reembolsos e contestações, vendas com
  afiliado e cliques, por produto e no total, para os últimos 7, 30 ou 90
  dias ou datas livres (até 366 dias), com um gráfico de vendas por dia e a
  lista das vendas com nome e e-mail do comprador. A venda conta no dia em
  que o pagamento foi aprovado. As vendas do período saem em CSV
  (`/produtor/vendas.csv`), que abre direto no Excel.
- Painel do afiliado (#11), na aba "Painel" de Afiliados
  (`/afiliados/painel/`): cliques e vendas por dia e por produto, comissões
  do período, estornos e o saldo de afiliado. Sem dados do comprador.
- Extrato e agenda de recebíveis (#11) em `/recebimentos/`, nas abas
  "Extrato" e "Agenda de recebíveis". O extrato traz uma linha por lançamento
  do livro-razão (venda, estorno, contestação, saque e taxa), com período,
  paginação e CSV. A agenda mostra o que ainda vai ser liberado, por dia e
  por parcela, já descontados os estornos, e cada dia tem "Contestar", que
  manda um e-mail ao contato da plataforma. Os contratos sobre os recebíveis
  (cessões e gravames) ficam para o adaptador do gateway (#8).
- Painel da equipe em `/equipe/` (#11), sem passar pelo Django admin:
  vendas, faturamento, receita da plataforma, reembolsos e contestações e
  cadastros novos de hoje e do mês, saques em processamento, e as listas de
  usuários, produtores, produtos, divergências de saldo e contas recusadas
  no gateway. Cada seção aparece para quem tem a permissão de ver o modelo
  dela; o painel exige `is_staff`.
- Suspensão e reativação pela equipe (#11), com motivo obrigatório na
  suspensão, registro de auditoria (`Suspensao`, só leitura no admin) e
  e-mail com o motivo a quem foi atingido. O usuário suspenso não entra (a
  sessão aberta cai), os produtos dele saem da venda e os links de afiliado
  param de atribuir vendas; as vendas fechadas continuam no saldo. O
  produtor suspenso continua entrando, comprando e sacando, mas os produtos
  saem da venda e ele não publica (cria e edita rascunhos), com um aviso na
  área do produtor. Ninguém suspende a si mesmo nem um superusuário, e só um
  superusuário suspende alguém da equipe. Cada alvo tem a sua permissão
  (`suspender_usuario`, `suspender_produtor`, `suspender_produto`).
- Conferência das divergências de saldo (#11): a equipe marca cada uma
  como conferida, com uma nota, e a conferência é definitiva. As contas
  recusadas têm "Consultar o gateway de novo".

### Alterado

- Página de recebimentos (#32), em `/recebimentos/`, com layout próprio
  (sem o menu do perfil) e links de volta à área de cada papel da pessoa.
  Abas, cada uma com o seu endereço:
  - **Resumo:** cards por papel (o que entrou no período, com os reembolsos
    e contestações, e o que falta liberar) e no total (disponível para saque
    e a liberar), um gráfico por dia com a parte de cada venda acima de zero
    e os reembolsos e contestações abaixo, e o da agenda dos próximos 30
    dias, com o total que vem depois. O período é o dos painéis e passa
    para o Extrato.
  - **Saque** (`/recebimentos/saque/`) e **Conta de recebimento**
    (`/recebimentos/conta/`, onde ficam a situação no gateway e a
    verificação de identidade). Depois da verificação no gateway falso, a
    pessoa volta para a aba Conta.
  - **Extrato** e **Agenda de recebíveis**, como antes.
- O card "Saldo como produtor/afiliado" dos painéis (#11) virou "A liberar
  como produtor/afiliado" (#32): o saque sai do saldo todo, sem papel, e o
  disponível de um papel não o descontava.
- Navegação por papel (#31):
  - **Menu do topo:** "Área do afiliado", que leva à vitrine, aparece para
    todo usuário logado. "Quero vender" aparece para quem ainda não é produtor
    nem afiliado. "Meus pedidos" sai do topo e fica no perfil. O link da área
    atual fica destacado.
  - **Área do afiliado:** tem layout e menu lateral próprios (Painel, Vitrine,
    Minhas afiliações, Dados de recebimento e Recebimentos, este só para quem
    já recebe). As abas das telas de afiliados saíram.
  - **"Dados de recebimento":** foram para `/afiliados/recebimento/`, e
    `/meu-perfil/recebimento/` redireciona para lá, mantendo o `?next=`.
  - **"Dados de produtor":** foram para a área do produtor
    (`/produtor/dados/`). Para o produtor, `/meu-perfil/vender/` redireciona
    para lá.
  - **Menu do perfil:** saíram "Afiliados" e "Dados de recebimento". "Quero
    vender" fica só para quem não é produtor.
- A conta tem um nome só, o nome completo (#30), que substitui o "nome do
  usuário" do perfil e o nome completo dos dados cadastrais. Ele precisa de
  nome e sobrenome e é exigido em "Quero vender" e em "Dados de recebimento"
  (também na pessoa jurídica) e no checkout. O cadastro no site continua só
  com e-mail e senha. O checkout atualiza o nome da conta logada, menos o de
  quem já é produtor ou afiliado: para essa pessoa, o campo vem bloqueado e a
  troca é pelo perfil. Na compra sem login, uma conta que já existe com
  aquele e-mail não tem o nome trocado. O "Por" da página do produto e do
  checkout mostra o nome fantasia na pessoa jurídica e o nome completo na
  física, e some quando o produtor não tem nome, em vez de aparecer vazio.
- O menu "Cadastros" virou "Equipe" (#11), com as seções do painel que a
  permissão de cada um abre. A lista e o perfil de usuários da equipe
  mudaram de `/usuarios/listar/` e `/usuarios/<id>/` para
  `/equipe/usuarios/`, e os endereços antigos redirecionam.
- `a_venda()` passa a exigir também o produtor não suspenso (#11).
- As ações "Suspender" e "Reativar" de produto no Django admin passam pelo
  mesmo registro e e-mail do painel da equipe, e o `is_active` do usuário
  fica só para leitura no admin (#11): toda suspensão tem motivo e
  registro.

- A interface do gateway passa os dados do comprador na cobrança
  (`criar_cobranca(..., comprador=Comprador(...))`), e o gateway falso recusa a
  cobrança sem eles (#7).
- As páginas do pedido, de pagamento, de retorno e de status valem também
  para o pedido guardado na sessão ou aberto pelo link do e-mail, não só para
  a conta logada (#7). Sem acesso, a página do pedido manda para o login e as
  de pagamento respondem 404.
- O gateway padrão é escolhido no painel, não mais pela variável
  `PAGAMENTOS_GATEWAY_PADRAO`, que saiu junto com o check `pagamentos.E001`
  (#6). Entram os checks `pagamentos.E002` (gateway registrado sem as
  capacidades obrigatórias) e `pagamentos.E003` (gateway falso fora de
  `DEBUG`).
- Um produto só fica à venda com um gateway escolhido e com a conta de
  recebimento do produtor nesse gateway, pendente de verificação ou ativa
  (#6). A página do pedido oferece "Pagar com Pix" e "Pagar com cartão" no
  lugar de "Pagar agora".
- A action de estorno do admin registra o valor estornado no evento (#6).
- Cupom do produtor (#5): cada cupom tem dono e vale só para os produtos
  dele, todos ou os escolhidos (`Cupom.vale_para`,
  `Cupom.objects.aplicaveis_a`). O código fica em maiúsculas e é único por
  produtor, não mais no sistema todo. O comprador o aplica no checkout (#7).
- O tipo do produto (curso ou e-book) não muda depois de criado (#5), nem
  pelo admin.

- Posse única por usuário e produto (#4): `ProdutoUsuario` substitui
  `ModuloUsuario`, `ArquivoUsuario` e `AulaUsuario`, e a aula criada depois
  da compra já entra sem signal. `a_venda()` passa a exigir produto
  publicado, não suspenso, preço maior que zero e dono ativo. O pedido tem um
  produto por item. Catálogo, busca, home, "Meus conteúdos", a tela da aula e
  o perfil trabalham por produto (cursos e e-books). A aula pode trocar de
  módulo dentro do mesmo curso.
- Mídia protegida (#4): só `conteudos/storage.py` sabe que ela fica em disco
  (caminho do ffmpeg, remoção do diretório do vídeo e X-Accel-Redirect).
  Apagar ou trocar um arquivo ou vídeo remove a mídia antiga do disco, e o
  vídeo trocado gera o HLS de novo.

- Projeto renomeado de `gnp_lms` para Omiva (#1): pasta e pacote Python
  (`omiva/`), app Celery, nome do pacote no `pyproject.toml`/`uv.lock`,
  containers e imagens do compose local, banco do CI, defaults de
  `POSTGRES_DB`/`POSTGRES_USER` e `DJANGO_EMAIL_SUBJECT_PREFIX`, documentação
  e convenções dos agentes. O nome padrão do sistema no painel passa a ser
  "Omiva".
- Migrations zeradas (#2): um `0001_initial` por app e a `pagamentos/0002`,
  que agenda as tarefas periódicas no beat. O `contrib/sites` mantém as
  migrations do cookiecutter (o allauth depende delas), com o domínio
  `omiva.com.br`.
- `STRIPE_IDEMPOTENCY_PREFIX` renomeada para `PAGAMENTOS_IDEMPOTENCY_PREFIX`
  (#2), e `DJANGO_ALLOWED_HOSTS` não tem mais o default `gnpsistemas.com.br`
  em produção.
- `Pagamento.provedor` deixa de ter uma lista fixa de opções e é validado
  pelo registro `GATEWAYS` (#2).
- Recebimentos em `/recebimentos/` (#10), no menu do perfil, para produtor e
  afiliado; `/produtor/recebimentos/` redireciona para lá. A conta de
  recebimento é criada ao salvar os dados cadastrais, e a troca do gateway
  padrão cria também as contas dos afiliados aprovados.
- E-mail de contato padrão do rodapé: `contato@omiva.com.br` (#2).
- Só pt-BR: `LANGUAGES` fixado em `pt-br` (#2).

### Removido

- Stripe (#2): adaptador, checkout embutido e o JS dele, check de
  configuração, variáveis `STRIPE_*`, origens da Stripe na CSP, pacote
  `stripe`, testes contra a sandbox e secrets do CI. A interface
  `PagamentoGateway` e o registro `GATEWAYS` continuam, vazios até o
  adaptador Pagar.me (#6, #8).
- Reconciliação de eventos não entregues (task, agendamento e comando) e o
  comando `preencher_id_transacao_externo` (#2): o primeiro dependia da API
  de eventos da Stripe e o segundo preenchia dados antigos.
- Pacotes (#2): models, cadastro, página pública, card, seção da home e
  filtro do catálogo.
- Promoções globais e preço promocional na vitrine (#2). O cupom continua; na
  #5 ele passa a ser do produtor.
- Carrinho, checkout pelo carrinho e criação de pedido pela equipe (#2), com
  os descontos e acréscimos por item que só eles criavam. O checkout por
  produto chega na #7.
- Valor mínimo do pedido no painel (#2): volta como capacidade do gateway
  (#6).
- Traduções `en_US` e `fr_FR` (#2).
- `compose/production/traefik/`, que não era usado (o Traefik é externo), e
  as entradas órfãs do dependabot (#2).
- Telas de cadastro da equipe para módulos, aulas e arquivos (#4): o
  cadastro passa pelo Django admin até a área do produtor (#5). Saem também
  as páginas de módulo e de arquivo avulso (viraram a página do produto), o
  arquivo vendido avulso e os redirecionamentos de rotas antigas do LMS.
- Telas de cupons da equipe e o item "Cadastros › Cupons" (#5): os cupons
  são dos produtores, e a equipe os consulta pelo Django admin.

### Corrigido

- O histórico do pedido (tela do pedido e admin) aparece em ordem
  cronológica. Antes, vinha na ordem física das linhas no banco, que muda
  depois de uma atualização (#25).

## [1.2.0] - 2026-10-14

Catálogo público com busca, páginas de arquivo e de pacote, e-mails ao
comprador e telas de pagamento que se atualizam sozinhas. Tem migrations: a
0019 cria a extensão `unaccent` do PostgreSQL (o usuário do banco precisa
poder criar extensões) e a 0020 acrescenta a descrição do arquivo. O deploy
exige o `DOMINIO` no `.env` da stack (ver "Alterado").

### Adicionado

- Catálogo público em `/catalogo/` (#246), com busca (`?q=`) que ignora
  acentos e maiúsculas e filtro por tipo (`?tipo=modulo|arquivo|pacote`). A
  caixa de busca da home mostra sugestões enquanto o usuário digita
  (`/catalogo/sugestoes/`, com rate limit por IP). Só aparece o que está à
  venda.
- Páginas públicas de detalhe de arquivo e de pacote (#248). A do arquivo
  mostra descrição (campo novo, também usado na busca), extensão, tamanho,
  preço e os módulos e pacotes que o incluem, com "Baixar" para quem já o
  possui. A do pacote lista os itens, marca os que o usuário já tem e esconde
  a compra de quem já tem tudo. Os cards da home e do catálogo levam a essas
  páginas em vez de comprar direto.
- As telas de "pagamento em processamento" (página do pedido e retorno do
  pagamento) se atualizam sozinhas quando o pagamento é confirmado ou
  recusado, sem recarregar, e oferecem o botão "Ver meus conteúdos" (#210). O
  JS consulta o novo endpoint `pagamentos/pedidos/<pk>/status/`, que só lê o
  banco, com espera crescente e limite de 15 minutos. A página de retorno
  passa a avisar que boleto e Pix podem levar até 1 dia útil.
- E-mails ao comprador (#245). "Pedido recebido" ao fechar o pedido, com os
  itens, o total, o prazo para pagar e o botão "Pagar agora". "Pagamento
  confirmado" quando o pagamento é aprovado, seja qual for a origem (webhook,
  "Pagar agora", página do pedido ou de retorno, reconciliação), com o link
  para "Meus conteúdos". Sai uma vez só: webhook reentregue, aprovação
  repetida e disputa ganha não reenviam. O envio roda no Celery, depois do
  commit, com novas tentativas em falha de SMTP, e não derruba o webhook.

### Alterado

- A aba "Módulos" virou "Catálogo", e `/conteudos/modulos/` redireciona para
  `/catalogo/?tipo=modulo` (#246).
- Módulo, arquivo e pacote seguem a mesma regra de visibilidade: à venda,
  qualquer visitante vê a página; fora de venda (inativo, preço 0, arquivo
  não vendido avulso), só a equipe e quem já tem o produto. Antes, um módulo
  ativo com preço 0 abria para qualquer visitante (#250).
- O pedido criado pela equipe com "pular pagamento" passa a ser aprovado por
  `aplicar_status`, como os outros: ganha um evento de origem "Ação
  administrativa" no histórico do pagamento e envia o e-mail de pagamento
  confirmado ao cliente.
- O `docker-compose.production.yml` repassa o `DOMINIO` do `.env` da stack ao
  Django como `DJANGO_DOMINIO`, de onde saem os links dos e-mails. Confira se o
  `DOMINIO` de cada stack (produção e homologação) está certo antes do deploy:
  sem ele o Django, os workers e o `migrate` não sobem.

### Corrigido

- As vitrines da home navegam (#247). Cada seção é uma faixa com rolagem
  (1 card no celular, 2 no tablet, 3 no desktop), até 12 itens e "Ver todos"
  para o catálogo filtrado; antes, todos os cards ficavam num slide só e as
  setas não faziam nada.

## [1.1.0] - 2026-10-13

Progresso do aluno por aula e por módulo, e no máximo um vídeo por aula.
Tem migrations: a de #234 apaga os vídeos extras (e os arquivos deles) das
aulas com mais de um vídeo.

### Adicionado

- Progresso do aluno por aula e por módulo (#223). Numa aula com vídeo, o
  progresso é o ponto mais avançado assistido sobre a duração do vídeo, e a
  aula conclui ao atingir o limiar configurável na nova aba "Conteúdos" do
  painel de configurações (padrão 90%). Reabrir a aula retoma de onde o aluno
  parou. Aula sem vídeo é marcada como concluída pelo botão "Marcar como
  concluída". O % do módulo é aulas concluídas sobre aulas liberadas.
- Indicadores de progresso na página de estudo, em "Meus conteúdos", no
  detalhe do módulo e no perfil (card de % real, % em "Continuar estudando" e
  progresso por módulo).
- A duração do vídeo é lida pelo `ffprobe` na geração do HLS. Vídeos
  processados antes disso passam a ter duração ao usar "Gerar o HLS de novo"
  no admin; até lá, as aulas deles são concluídas pelo botão.

### Alterado

- Cada aula tem no máximo um vídeo. Enviar um vídeo na edição da aula
  substitui o atual, em vez de adicionar outro que o aluno não via. Na
  migração, aulas com mais de um vídeo ficam com o mais recente, e os
  arquivos dos outros são apagados (#234).

### Corrigido

- O ícone de vídeo nas aulas da página do módulo nunca aparecia (#234).

## [1.0.2] - 2026-10-13

Só testes; nenhuma mudança no sistema em execução. Leva a correção para a
`main`, de onde saem os hotfixes.

### Corrigido

- Testes de rate limit intermitentes: as requisições de um teste podiam
  cruzar a virada da janela fixa do `django-ratelimit`, e o contador zerava
  no meio. Uma fixture compartilhada congela o relógio do `django-ratelimit`
  durante esses testes (#230).

## [1.0.1] - 2026-10-13

### Corrigido

- O `collectstatic` de produção falhava porque o `hls.light.min.js`
  vendorizado referencia `hls.light.min.js.map`, que não tinha sido copiado.
  O container do Django não subia. Adicionado o `.map` original do
  `hls.js@1.7.3` e um teste que roda o `collectstatic` com o storage de
  produção.

## [1.0.0] - 2026-10-13

Primeira versão estável. Reúne tudo o que foi para a `main` desde a v0.2.0.

### Adicionado

- Página "Meus conteúdos" com os módulos, aulas e arquivos do usuário (#207).
- Meu perfil redesenhado, com subrotas para editar perfil, e-mail, senha e
  verificação em duas etapas (#184, #191).
- Telas de login e de verificação em duas etapas redesenhadas.
- Painel centralizado de configurações do sistema, com cor principal e textos
  da home, do login e do rodapé editáveis (#188).
- Painel para a equipe consultar perfis de usuários (#185).
- Mensagens do sistema exibidas como toasts (#178).
- Cadastro de promoções com produtos em inline formset (#177).
- Pagamentos com a Stripe: reconciliação periódica de pagamentos pendentes,
  estornos e disputas, estorno total pelo admin, status próprio `CHARGEBACK`
  para disputa perdida, prazo de pagamento com cancelamento automático e
  reprecificação do carrinho ao abrir e no checkout.
- Celery (worker e beat) na stack, com a agenda do beat no banco.
- Marca d'água dinâmica com o e-mail do usuário nos vídeos (#196).
- Content Security Policy nativa do Django em modo Report-Only, com relatório
  de violações (#157).

### Alterado

- Vídeos pagos entregues por HLS em URLs assinadas e arquivos pagos servidos
  pelo nginx via `X-Accel-Redirect`, fora da pasta de mídia pública (#195).
- Mídia de produção em bind mount configurável por `MIDIAS_DIR` e caminhos
  padronizados em português (`midia/`, `midia_protegida/`).
- `docker-compose.production.yml` parametrizado por `STACK` e `DOMINIO`, para
  produção e homologação rodarem no mesmo servidor.
- Configuração de e-mail migrada para `MAILERS` (#171).
- JS e CSS inline movidos para arquivos estáticos; novo padrão sem inline,
  verificado por teste (#157).
- Acesso a conteúdo comprado é vitalício: removido o campo `valido_ate` (#203).
- Nome do usuário fica só em `Usuario.nome`; `first_name` e `last_name` foram
  removidos (#180).

### Segurança

- Admin passa pelo login do allauth e a verificação em duas etapas é
  obrigatória para a equipe (#199).
- Troca de e-mail exige reautenticação e avisa o dono da conta (#200).
- Estorno e disputa só são aplicados quando o `payment_intent` é do próprio
  pagamento (#201).
- O módulo de uma aula não pode ser trocado depois de criada (#202).
- O carrinho só aceita produtos à venda (#198).
- "Pagar agora" não cancela uma cobrança já concluída na Stripe (#197).
- Pagamento só é aprovado depois de conferir valor, moeda e metadata;
  HSTS de 1 ano; rate limiting nos endpoints de pagamento e cupom.

### Corrigido

- Webhooks da Stripe voltam a funcionar com `Event` que não é mais `dict`.
- Conversão para centavos arredonda em vez de truncar.
- Preço promocional aplicado ao adicionar item no carrinho.
- Cupom único por carrinho, com lock no uso máximo.
- Navbar e barra de rolagem estáveis entre páginas curtas e longas (#184).

## [0.2.0] - 2026-09-07

Vendas com integração de pagamentos. Notas em
<https://github.com/GNP-Sistemas/omiva/releases/tag/v0.2.0>.

## [0.1.0] - 2026-08-12

Controle de permissões, configurações de banco e dependências.

[Não lançado]: https://github.com/GNP-Sistemas/omiva/compare/v1.2.0...develop
[1.2.0]: https://github.com/GNP-Sistemas/omiva/compare/v1.1.0...v1.2.0
[1.1.0]: https://github.com/GNP-Sistemas/omiva/compare/v1.0.2...v1.1.0
[1.0.2]: https://github.com/GNP-Sistemas/omiva/compare/v1.0.1...v1.0.2
[1.0.1]: https://github.com/GNP-Sistemas/omiva/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/GNP-Sistemas/omiva/compare/v0.2.0...v1.0.0
[0.2.0]: https://github.com/GNP-Sistemas/omiva/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/GNP-Sistemas/omiva/releases/tag/v0.1.0
