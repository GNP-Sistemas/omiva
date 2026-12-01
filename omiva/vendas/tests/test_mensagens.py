"""Mensagens (toasts) das views de vendas (issue #178)."""

from __future__ import annotations

from http import HTTPStatus

import pytest
from django.contrib.messages import get_messages
from django.urls import reverse

from omiva.usuarios.tests.factories import UsuarioFactory
from omiva.vendas.models import Cupom
from omiva.vendas.tests.factories import CupomFactory

pytestmark = pytest.mark.django_db

ERRO_FORM = ("danger", "Corrija os erros indicados no formulário.")


def _mensagens(response):
    return [(m.level_tag, str(m)) for m in get_messages(response.wsgi_request)]


@pytest.fixture
def admin_client(client):
    client.force_login(UsuarioFactory(is_superuser=True, is_staff=True))
    return client


def _dados_cupom(**overrides):
    dados = {
        "codigo": "BEMVINDO10",
        "tipo": "percentual",
        "valor": "10",
        "data_inicio": "",
        "data_fim": "",
        "uso_maximo": "",
        "ativo": "on",
    }
    dados.update(overrides)
    return dados


class TestMensagensCupom:
    def test_criar(self, admin_client):
        response = admin_client.post(reverse("vendas:cupom_criar"), _dados_cupom())

        assert response.status_code == HTTPStatus.FOUND
        assert _mensagens(response) == [
            ("success", 'Cupom "BEMVINDO10" criado com sucesso.')
        ]

    def test_criar_com_erro(self, admin_client):
        response = admin_client.post(
            reverse("vendas:cupom_criar"), _dados_cupom(valor="0")
        )

        assert response.status_code == HTTPStatus.OK
        assert _mensagens(response) == [ERRO_FORM]
        assert not Cupom.objects.exists()

    def test_atualizar(self, admin_client):
        cupom = CupomFactory(codigo="ANTIGO")

        response = admin_client.post(
            reverse("vendas:cupom_atualizar", kwargs={"pk": cupom.pk}),
            _dados_cupom(codigo="NOVO"),
        )

        assert response.status_code == HTTPStatus.FOUND
        assert _mensagens(response) == [
            ("success", 'Cupom "NOVO" atualizado com sucesso.')
        ]

    def test_atualizar_com_erro(self, admin_client):
        cupom = CupomFactory()

        response = admin_client.post(
            reverse("vendas:cupom_atualizar", kwargs={"pk": cupom.pk}),
            _dados_cupom(valor="0"),
        )

        assert response.status_code == HTTPStatus.OK
        assert _mensagens(response) == [ERRO_FORM]

    def test_excluir(self, admin_client):
        cupom = CupomFactory(codigo="ADEUS")

        response = admin_client.post(
            reverse("vendas:cupom_excluir", kwargs={"pk": cupom.pk})
        )

        assert response.status_code == HTTPStatus.FOUND
        assert _mensagens(response) == [
            ("success", 'Cupom "ADEUS" excluído com sucesso.')
        ]

    def test_sem_permissao_nao_recebe_mensagem(self, client):
        client.force_login(UsuarioFactory())
        cupom = CupomFactory()

        response = client.post(reverse("vendas:cupom_excluir", kwargs={"pk": cupom.pk}))

        assert response.status_code == HTTPStatus.FORBIDDEN
        assert _mensagens(response) == []
        assert Cupom.objects.filter(pk=cupom.pk).exists()
