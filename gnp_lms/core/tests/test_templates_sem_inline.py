"""Issue #157: JS e CSS ficam em arquivos de static/, nunca inline nos templates.

A CSP do site não libera 'unsafe-inline': um <script> com código, um handler
on*= ou um style= num template seria bloqueado em silêncio no navegador. Ver
"Front-end e CSP" em docs/frontend.rst.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from django.conf import settings

TEMPLATES_DIR = Path(settings.APPS_DIR) / "templates"

# E-mails não passam pela CSP e cliente de e-mail não carrega CSS externo, então
# o estilo inline é obrigatório ali (ver account/email/base_message.html).
PASTAS_DE_EMAIL = {"email"}

COMENTARIO = re.compile(
    r"{%\s*comment\s*%}.*?{%\s*endcomment\s*%}|{#.*?#}|<!--.*?-->",
    re.DOTALL,
)
SCRIPT = re.compile(r"<script\b([^>]*)>", re.IGNORECASE)
STYLE = re.compile(r"<style\b([^>]*)>", re.IGNORECASE)
TAG = re.compile(r"<[a-zA-Z][^>]*>")
HANDLER = re.compile(r"\son[a-z]+\s*=", re.IGNORECASE)
ATRIBUTO_STYLE = re.compile(r"\sstyle\s*=", re.IGNORECASE)


def _templates():
    for caminho in sorted(TEMPLATES_DIR.rglob("*.html")):
        relativo = caminho.relative_to(TEMPLATES_DIR)
        if PASTAS_DE_EMAIL.isdisjoint(relativo.parts):
            yield relativo, COMENTARIO.sub("", caminho.read_text())


def _scripts_com_codigo(conteudo):
    return [
        m.group(0)
        for m in SCRIPT.finditer(conteudo)
        if "src=" not in m.group(1) and 'type="application/json"' not in m.group(1)
    ]


def _tags_com_handler(conteudo):
    return [m.group(0) for m in TAG.finditer(conteudo) if HANDLER.search(m.group(0))]


def _tags_com_style(conteudo):
    return [
        m.group(0) for m in TAG.finditer(conteudo) if ATRIBUTO_STYLE.search(m.group(0))
    ]


def _styles_sem_nonce(conteudo):
    return [
        m.group(0)
        for m in STYLE.finditer(conteudo)
        if "csp_nonce_attr" not in m.group(1)
    ]


def test_ha_templates_para_varrer():
    assert any(_templates())


@pytest.mark.parametrize(
    ("regra", "como_corrigir"),
    [
        (_scripts_com_codigo, "use src= e defer; dados via json_script"),
        (_tags_com_handler, "use addEventListener no .js"),
        (_tags_com_style, "use uma classe no .css"),
        (_styles_sem_nonce, "use um .css; nonce só para valor dinâmico"),
    ],
)
def test_templates_sem_js_ou_css_inline(regra, como_corrigir):
    violacoes = [
        f"{relativo}: {trecho}"
        for relativo, conteudo in _templates()
        for trecho in regra(conteudo)
    ]
    assert violacoes == [], como_corrigir
