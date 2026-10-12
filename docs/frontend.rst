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
``<script>`` com código no template         ``gnp_lms/static/<app>/js/<pagina>.js`` com ``defer``
``onclick=``, ``onsubmit=`` etc.            ``addEventListener`` no arquivo ``.js``
``style="..."`` ou ``<style>``              classe em ``gnp_lms/static/<app>/css/<pagina>.css``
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

Alterar estilo via JavaScript (``elemento.style.setProperty(...)``) é permitido:
a CSP bloqueia o atributo ``style`` no HTML, não a API CSSOM.

Exceções
----------------------------------------------------------------------

- **E-mails** (``templates/**/email/``): clientes de e-mail não carregam CSS
  externo, então o estilo é inline. A CSP do site não se aplica a eles.
- **JSON embutido** (``<script type="application/json">``, gerado pelo
  ``json_script``): não é executado, então não é bloqueado.
- **Cor do painel** em ``base/base.html``: é um ``<style {% csp_nonce_attr %}>``.
  O valor vem do banco e não cabe num arquivo estático, então o bloco carrega o
  nonce da CSP. Use esse recurso só para valor dinâmico de CSS.

Verificação
----------------------------------------------------------------------

``gnp_lms/core/tests/test_templates_sem_inline.py`` varre os templates e falha
se encontrar alguma violação.
