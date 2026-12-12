.. _frontend:

Front-end e CSP
======================================================================

O site envia uma Content Security Policy (CSP) sem ``'unsafe-inline'``. O
navegador só executa JavaScript e só aplica CSS que venham de arquivos das
origens permitidas. Código inline nos templates é bloqueado em silêncio: um
botão para de funcionar ou um estilo some, e o erro só aparece no console do
navegador.

Por isso, JS e CSS do projeto ficam **sempre em arquivos separados**.

Regras
----------------------------------------------------------------------

==========================================  ==============================================
Não faça                                    Faça
==========================================  ==============================================
``<script>`` com código no template         ``omiva/static/<app>/js/<pagina>.js`` com ``defer``
``onclick=``, ``onsubmit=`` etc.            ``addEventListener`` no arquivo ``.js``
``style="..."`` ou ``<style>``              classe em ``omiva/static/<app>/css/<pagina>.css``
valor do servidor interpolado no JS         ``{{ valor|json_script:"id" }}`` ou ``data-*``
==========================================  ==============================================

Como adicionar JS ou CSS a uma página
----------------------------------------------------------------------

.. code-block:: django

    {% extends "base/base.html" %}

    {% load static %}

    {% block css %}
      <link rel="stylesheet" href="{% static 'vendas/css/minha_pagina.css' %}" />
    {% endblock css %}
    {% block javascript %}
      {{ block.super }}
      <script defer src="{% static 'vendas/js/minha_pagina.js' %}"></script>
    {% endblock javascript %}
    {% block content %}
      {{ config|json_script:"minha-config" }}
      ...
    {% endblock content %}

No ``.js``, leia os dados com
``JSON.parse(document.getElementById('minha-config').textContent)``.

Comportamentos genéricos ficam no ``base/js/base.js`` e são ligados por
atributo:

- ``<form data-confirmar-remocao="mensagem">``: pede confirmação antes de
  enviar quando há um checkbox ``*_remover`` marcado.
- ``<form data-desabilitar-ao-enviar>``: desabilita o botão de envio no submit.

A caixa de busca do catálogo (home e ``/catalogo/``) é o include
``paginas/_busca.html``: o formulário faz GET para o catálogo e o
``paginas/js/busca.js`` acrescenta as sugestões, lendo a URL do endpoint em
``data-busca-sugestoes``. Em outra página, inclua o template e carregue
``paginas/css/busca.css`` e ``paginas/js/busca.js``.

Alterar estilo via JavaScript (``elemento.style.setProperty(...)``) é permitido:
a CSP bloqueia o atributo ``style`` no HTML, não a API CSSOM.

Gráficos
----------------------------------------------------------------------

Os painéis (#11) e os recebimentos (#32) desenham os gráficos com o Chart.js 4.6.3, servido em
``omiva/static/financeiro/vendor/chart.js-4.6.3/`` (com o ``.map`` e a licença
MIT). O Chart.js não injeta ``<style>`` e só mexe no estilo pela API CSSOM, então
funciona com a CSP. Para pôr um gráfico numa página:

.. code-block:: django

    {% block javascript %}
      {{ block.super }}
      {% include "financeiro/_grafico_js.html" %}
    {% endblock javascript %}
    {% block content %}
      {% include "financeiro/_grafico.html" with titulo="Vendas por dia" %}
    {% endblock content %}

A view põe ``grafico`` no contexto com
``financeiro.views_paineis.dados_do_grafico`` (rótulos dos dias e as séries,
cada uma com o tipo, o eixo, se é dinheiro e, opcional, a cor; com
``empilhado=True`` as barras de um dia se empilham, as negativas abaixo de
zero). O ``financeiro/js/grafico.js`` desenha cada ``canvas[data-grafico]``
com os dados do ``json_script`` que o atributo aponta. Para mais de um
gráfico na página, passe a cada um o seu ``id`` e os seus dados:

.. code-block:: django

    {% include "financeiro/_grafico.html" with grafico=grafico_agenda id="grafico-agenda" titulo=titulo %}

O contêiner tem altura fixa em ``financeiro/css/paineis.css``.

Exceções
----------------------------------------------------------------------

- **E-mails** (``templates/**/email/``): clientes de e-mail não carregam CSS
  externo, então o estilo é inline. A CSP do site não se aplica a eles.
- **JSON embutido** (``<script type="application/json">``, gerado pelo
  ``json_script``): não é executado, então não é bloqueado.
- **Cor do painel** em ``base/base.html``: é um ``<style {% csp_nonce_attr %}>``.
  O valor vem do banco e não cabe num arquivo estático, então o bloco carrega o
  nonce da CSP. Use esse recurso só para valor dinâmico de CSS.

A política
----------------------------------------------------------------------

Fica em ``CSP_POLITICA`` (``config/settings/base.py``) e é aplicada pelo
middleware de CSP nativo do Django. Para liberar uma origem nova (um CDN, um
provedor de pagamento), acrescente-a na diretiva certa ali, com um comentário
dizendo o motivo.

O modo vem da variável de ambiente ``DJANGO_CSP_MODO``:

- ``report-only`` (padrão): envia ``Content-Security-Policy-Report-Only``. Nada
  é bloqueado; o navegador só relata as violações.
- ``enforce``: envia ``Content-Security-Policy`` e o navegador bloqueia.
- ``off``: não envia header.

As violações chegam em ``/csp-relatorio/`` e são registradas no log como
``Violação de CSP: diretiva=... bloqueado=... página=...``. Em desenvolvimento
elas também aparecem no console do navegador.

Rollout
~~~~~~~

1. Subir em ``report-only`` e exercitar os fluxos principais por alguns dias:
   login (com 2FA), catálogo, checkout com cartão e com 3D Secure, player de
   aula, área do aluno, forms de conteúdo e de cupom, e o admin.
2. Corrigir cada violação legítima que aparecer no log.
3. Com o log limpo, trocar para ``DJANGO_CSP_MODO=enforce``, primeiro em
   homologação e depois em produção.

Verificação
----------------------------------------------------------------------

``omiva/core/tests/test_templates_sem_inline.py`` varre os templates e falha
se encontrar alguma violação. ``omiva/core/tests/test_csp.py`` cobre a
política, os modos e a view de relatório.
