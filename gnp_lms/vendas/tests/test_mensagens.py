"""Mensagens (toasts) das views de vendas (issue #178)."""

from __future__ import annotations

from decimal import Decimal
from http import HTTPStatus

import pytest
from django.contrib.messages import get_messages
from django.test import Client
from django.urls import reverse

from gnp_lms.conteudos.tests.factories import ModuloFactory
from gnp_lms.usuarios.tests.factories import UsuarioFactory
from gnp_lms.vendas.models import Carrinho
from gnp_lms.vendas.models import Cupom
from gnp_lms.vendas.models import Promocao
from gnp_lms.vendas.tests.factories import CupomFactory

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


def _dados_promocao(*linhas, **overrides):
    dados = {
        "nome": "Black Friday",
        "tipo": "percentual",
        "valor": "10.00",
        "ativo": "on",
        "itens-TOTAL_FORMS": str(len(linhas)),
        "itens-INITIAL_FORMS": "0",
        "itens-MIN_NUM_FORMS": "0",
        "itens-MAX_NUM_FORMS": "1000",
    }
    for indice, linha in enumerate(linhas):
        for campo, valor in linha.items():
            dados[f"itens-{indice}-{campo}"] = valor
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


class TestMensagensPromocao:
    def test_criar(self, admin_client):
        response = admin_client.post(
            reverse("vendas:promocao_criar"),
            _dados_promocao({"produto": f"modulo:{ModuloFactory().pk}"}),
        )

        assert response.status_code == HTTPStatus.FOUND
        assert _mensagens(response) == [
            ("success", 'Promoção "Black Friday" criada com sucesso.')
        ]

    def test_criar_com_form_invalido(self, admin_client):
        response = admin_client.post(
            reverse("vendas:promocao_criar"), _dados_promocao(valor="0")
        )

        assert response.status_code == HTTPStatus.OK
        assert _mensagens(response) == [ERRO_FORM]

    def test_criar_com_formset_invalido(self, admin_client):
        modulo = ModuloFactory()

        response = admin_client.post(
            reverse("vendas:promocao_criar"),
            _dados_promocao(
                {"produto": f"modulo:{modulo.pk}"}, {"produto": f"modulo:{modulo.pk}"}
            ),
        )

        assert response.status_code == HTTPStatus.OK
        assert _mensagens(response) == [ERRO_FORM]
        assert not Promocao.objects.exists()

    def test_criar_com_form_e_formset_invalidos_avisa_uma_vez(self, admin_client):
        modulo = ModuloFactory()

        response = admin_client.post(
            reverse("vendas:promocao_criar"),
            _dados_promocao(
                {"produto": f"modulo:{modulo.pk}"},
                {"produto": f"modulo:{modulo.pk}"},
                valor="0",
            ),
        )

        assert response.status_code == HTTPStatus.OK
        assert _mensagens(response) == [ERRO_FORM]

    def test_atualizar(self, admin_client):
        promocao = Promocao.objects.create(nome="Antiga", tipo="fixo", valor=5)

        response = admin_client.post(
            reverse("vendas:promocao_atualizar", kwargs={"pk": promocao.pk}),
            _dados_promocao(nome="Nova"),
        )

        assert response.status_code == HTTPStatus.FOUND
        assert _mensagens(response) == [
            ("success", 'Promoção "Nova" atualizada com sucesso.')
        ]

    def test_atualizar_com_formset_invalido(self, admin_client):
        promocao = Promocao.objects.create(nome="P", tipo="fixo", valor=5)
        modulo = ModuloFactory()

        response = admin_client.post(
            reverse("vendas:promocao_atualizar", kwargs={"pk": promocao.pk}),
            _dados_promocao(
                {"produto": f"modulo:{modulo.pk}"},
                {"produto": f"modulo:{modulo.pk}"},
                nome="Nova",
            ),
        )

        assert response.status_code == HTTPStatus.OK
        assert _mensagens(response) == [ERRO_FORM]
        promocao.refresh_from_db()
        assert promocao.nome == "P"

    def test_excluir(self, admin_client):
        promocao = Promocao.objects.create(nome="Natal", tipo="fixo", valor=5)

        response = admin_client.post(
            reverse("vendas:promocao_excluir", kwargs={"pk": promocao.pk})
        )

        assert response.status_code == HTTPStatus.FOUND
        assert _mensagens(response) == [
            ("success", 'Promoção "Natal" excluída com sucesso.')
        ]


class TestMensagensCarrinho:
    def test_adicionar_item(self, client):
        modulo = ModuloFactory(nome="Álgebra", preco=Decimal("100.00"))

        response = client.post(
            reverse("vendas:carrinho_item_adicionar"), {"modulo_id": modulo.pk}
        )

        assert ("success", '"Álgebra" adicionado ao carrinho.') in _mensagens(response)

    def test_remover_item(self, client):
        modulo = ModuloFactory(nome="Álgebra", preco=Decimal("100.00"))
        client.post(reverse("vendas:carrinho_item_adicionar"), {"modulo_id": modulo.pk})
        carrinho = Carrinho.objects.get(pk=client.session["carrinho_id"])
        item = carrinho.itens.get()

        response = client.post(
            reverse("vendas:carrinho_item_remover", kwargs={"item_pk": item.pk})
        )

        assert response.status_code == HTTPStatus.FOUND
        assert ("success", '"Álgebra" removido do carrinho.') in _mensagens(response)
        assert not carrinho.itens.exists()

    def test_remover_item_de_outro_carrinho_nao_avisa(self, client):
        modulo = ModuloFactory(preco=Decimal("100.00"))
        client.post(reverse("vendas:carrinho_item_adicionar"), {"modulo_id": modulo.pk})
        item = Carrinho.objects.get(pk=client.session["carrinho_id"]).itens.get()

        outro = Client()
        response = outro.post(
            reverse("vendas:carrinho_item_remover", kwargs={"item_pk": item.pk})
        )

        assert response.status_code == HTTPStatus.NOT_FOUND
        assert _mensagens(response) == []


class TestMensagensPedidoAdmin:
    def _dados(self, usuario, produto=""):
        return {
            "usuario": usuario.pk if usuario else "",
            "itens-TOTAL_FORMS": "1",
            "itens-INITIAL_FORMS": "0",
            "itens-MIN_NUM_FORMS": "0",
            "itens-MAX_NUM_FORMS": "1000",
            "itens-0-produto": produto,
        }

    def test_criar(self, admin_client):
        modulo = ModuloFactory(preco=Decimal("100.00"))

        response = admin_client.post(
            reverse("vendas:pedido_admin_criar"),
            self._dados(UsuarioFactory(), f"modulo:{modulo.pk}"),
        )

        assert response.status_code == HTTPStatus.FOUND
        (mensagem,) = _mensagens(response)
        assert mensagem[0] == "success"
        assert mensagem[1].startswith("Pedido #")
        assert mensagem[1].endswith(" criado com sucesso.")

    def test_form_invalido(self, admin_client):
        response = admin_client.post(
            reverse("vendas:pedido_admin_criar"), self._dados(None)
        )

        assert response.status_code == HTTPStatus.OK
        assert _mensagens(response) == [ERRO_FORM]
