from __future__ import annotations

import pytest
from django.contrib import messages
from django.contrib.messages.storage.base import Message
from django.template.loader import render_to_string
from django.urls import reverse

from gnp_lms.core.mixins import MensagemSucessoMixin


def _render(*mensagens):
    return render_to_string("base/_mensagens.html", {"messages": list(mensagens)})


class TestToastsDeMensagens:
    def test_sem_mensagens_nao_renderiza_container(self):
        assert 'id="mensagens"' not in _render()

    @pytest.mark.parametrize(
        ("nivel", "classe"),
        [
            (messages.SUCCESS, "text-bg-success"),
            (messages.INFO, "text-bg-info"),
            (messages.WARNING, "text-bg-warning"),
            (messages.ERROR, "text-bg-danger"),
            (messages.DEBUG, "text-bg-secondary"),
        ],
    )
    def test_cor_do_toast_segue_o_nivel(self, nivel, classe):
        assert classe in _render(Message(nivel, "Oi"))

    def test_sucesso_fecha_sozinho_e_erro_nao(self):
        sucesso = _render(Message(messages.SUCCESS, "Salvo"))
        erro = _render(Message(messages.ERROR, "Falhou"))

        assert 'data-bs-delay="5000"' in sucesso
        assert 'data-bs-autohide="false"' not in sucesso
        assert 'data-bs-autohide="false"' in erro
        assert 'role="alert"' in erro

    def test_texto_da_mensagem_e_escapado(self):
        html = _render(Message(messages.SUCCESS, '<script>alert("x")</script>'))

        assert "<script>alert" not in html
        assert "&lt;script&gt;" in html

    @pytest.mark.django_db
    def test_toast_aparece_nas_paginas_do_allauth(self, client, settings):
        # entrance.html sobrescreve o block body; o include fica fora dele
        response = client.get(reverse("account_login"))

        assert response.status_code == 200
        templates = [t.name for t in response.templates]
        assert "base/_mensagens.html" in templates


class TestMensagemSucessoMixin:
    def test_formata_com_o_objeto_e_os_campos_do_form(self):
        class View(MensagemSucessoMixin):
            success_message = 'Cupom "%(objeto)s" salvo (%(tipo)s).'

        view = View()
        view.object = "BLACK10"

        assert (
            view.get_success_message({"tipo": "fixo"})
            == 'Cupom "BLACK10" salvo (fixo).'
        )
