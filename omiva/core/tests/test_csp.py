"""Issue #157: Content Security Policy do site e relatório de violações."""

from __future__ import annotations

import importlib
import json
import logging
import re

import pytest
from django.conf import settings
from django.test import Client
from django.test import override_settings
from django.urls import reverse
from django.utils.csp import CSP

import config.settings.base
from omiva.core.views import TAMANHO_MAXIMO_RELATORIO_CSP
from omiva.usuarios.tests.factories import UsuarioFactory

pytestmark = pytest.mark.django_db

RELATORIO_ANTIGO = {
    "csp-report": {
        "document-uri": "https://exemplo.test/pagamentos/1/",
        "violated-directive": "script-src-elem",
        "effective-directive": "script-src-elem",
        "blocked-uri": "inline",
    }
}
RELATORIO_REPORTING_API = [
    {
        "type": "csp-violation",
        "body": {
            "documentURL": "https://exemplo.test/conteudos/",
            "effectiveDirective": "style-src-attr",
            "blockedURL": "inline",
        },
    },
    {"type": "deprecation", "body": {"id": "ignorado"}},
]


@pytest.fixture
def modo_csp(monkeypatch):
    """Recarrega config.settings.base com DJANGO_CSP_MODO definido e devolve o
    módulo. Ao final, recarrega de novo com o ambiente original."""

    def recarregar(modo):
        monkeypatch.setenv("DJANGO_CSP_MODO", modo)
        return importlib.reload(config.settings.base)

    yield recarregar
    monkeypatch.undo()
    importlib.reload(config.settings.base)


class TestModo:
    def test_report_only_preenche_so_o_header_de_relatorio(self, modo_csp):
        base = modo_csp("report-only")

        assert base.SECURE_CSP == {}
        assert base.SECURE_CSP_REPORT_ONLY == base.CSP_POLITICA

    def test_enforce_preenche_so_o_header_que_bloqueia(self, modo_csp):
        base = modo_csp("enforce")

        assert base.SECURE_CSP == base.CSP_POLITICA
        assert base.SECURE_CSP_REPORT_ONLY == {}

    def test_off_nao_envia_header(self, modo_csp):
        base = modo_csp("off")

        assert base.SECURE_CSP == {}
        assert base.SECURE_CSP_REPORT_ONLY == {}


class TestPolitica:
    def test_scripts_nao_liberam_inline_nem_eval(self):
        script_src = settings.CSP_POLITICA["script-src"]

        assert CSP.UNSAFE_INLINE not in script_src
        assert CSP.UNSAFE_EVAL not in script_src
        assert CSP.NONCE not in script_src

    def test_connect_src_libera_so_o_proprio_site_e_o_viacep(self):
        """#3: o formulário "Quero vender" busca o endereço pelo CEP."""
        assert settings.CSP_POLITICA["connect-src"] == [
            CSP.SELF,
            "https://viacep.com.br",
        ]

    def test_relatorio_aponta_para_a_view(self):
        assert settings.CSP_POLITICA["report-uri"] == [reverse("csp_relatorio")]

    def test_pagina_envia_header_com_o_nonce_do_style_da_marca(self, client):
        resposta = client.get(reverse("paginas:home"))

        header = resposta.headers[CSP.HEADER_REPORT_ONLY]
        nonce = re.search(r'<style nonce="([^"]+)">', resposta.text).group(1)
        assert f"style-src 'self' 'nonce-{nonce}' https://cdn.jsdelivr.net" in header
        assert "'unsafe-inline'" not in header
        assert CSP.HEADER_ENFORCE not in resposta.headers


class TestRelatorio:
    def _enviar(self, client, corpo, content_type="application/csp-report"):
        return client.post(
            reverse("csp_relatorio"), data=corpo, content_type=content_type
        )

    def test_registra_relatorio_do_report_uri(self, caplog):
        client = Client(enforce_csrf_checks=True)

        with caplog.at_level(logging.WARNING, logger="omiva.core.views"):
            resposta = self._enviar(client, json.dumps(RELATORIO_ANTIGO))

        assert resposta.status_code == 204
        assert caplog.messages == [
            "Violação de CSP: diretiva=script-src-elem bloqueado=inline "
            "página=https://exemplo.test/pagamentos/1/"
        ]

    def test_registra_so_as_violacoes_da_reporting_api(self, client, caplog):
        with caplog.at_level(logging.WARNING, logger="omiva.core.views"):
            resposta = self._enviar(
                client,
                json.dumps(RELATORIO_REPORTING_API),
                content_type="application/reports+json",
            )

        assert resposta.status_code == 204
        assert caplog.messages == [
            "Violação de CSP: diretiva=style-src-attr bloqueado=inline "
            "página=https://exemplo.test/conteudos/"
        ]

    def test_json_sem_formato_conhecido_nao_registra_nada(self, client, caplog):
        with caplog.at_level(logging.WARNING, logger="omiva.core.views"):
            resposta = self._enviar(client, json.dumps({"qualquer": "coisa"}))

        assert resposta.status_code == 204
        assert caplog.messages == []

    def test_json_invalido_devolve_400(self, client):
        assert self._enviar(client, "{nao é json").status_code == 400

    def test_corpo_grande_devolve_413(self, client):
        corpo = json.dumps({"x": "a" * TAMANHO_MAXIMO_RELATORIO_CSP})

        assert self._enviar(client, corpo).status_code == 413

    def test_get_devolve_405(self, client):
        assert client.get(reverse("csp_relatorio")).status_code == 405

    @override_settings(STAFF_MFA_OBRIGATORIO=True)
    def test_staff_sem_2fa_nao_e_desviado_para_ativacao(self, client):
        client.force_login(UsuarioFactory(is_staff=True))

        resposta = self._enviar(client, json.dumps(RELATORIO_ANTIGO))

        assert resposta.status_code == 204
