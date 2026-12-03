"""Cupons na área do produtor (/produtor/cupons/, issue #5): só os do
produtor logado, com toast em cada ação."""

from __future__ import annotations

from http import HTTPStatus

import pytest
from django.contrib.messages import get_messages
from django.urls import reverse

from omiva.conteudos.tests.factories import ProdutoFactory
from omiva.usuarios.tests.factories import ProdutorFactory
from omiva.usuarios.tests.factories import UsuarioFactory
from omiva.vendas.models import Cupom
from omiva.vendas.models import PedidoDesconto
from omiva.vendas.tests.factories import CupomFactory
from omiva.vendas.tests.factories import PedidoFactory

pytestmark = pytest.mark.django_db

ERRO_FORM = ("danger", "Corrija os erros indicados no formulário.")


def _mensagens(response):
    return [(m.level_tag, str(m)) for m in get_messages(response.wsgi_request)]


@pytest.fixture
def produtor(client):
    produtor = ProdutorFactory()
    client.force_login(produtor.usuario)
    return produtor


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


class TestAcesso:
    def test_anonimo_vai_para_o_login(self, client):
        response = client.get(reverse("produtor_cupons:cupons"))

        assert response.status_code == HTTPStatus.FOUND
        assert response.url.startswith(reverse("account_login"))

    def test_quem_nao_e_produtor_vai_para_quero_vender(self, client):
        client.force_login(UsuarioFactory())

        response = client.get(reverse("produtor_cupons:cupom_criar"))

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse("meu_perfil_vender")
        assert _mensagens(response) == [
            ("info", "Cadastre-se como produtor para vender seus conteúdos.")
        ]

    def test_lista_so_os_cupons_do_produtor(self, client, produtor):
        meu = CupomFactory(produtor=produtor)
        CupomFactory()

        response = client.get(reverse("produtor_cupons:cupons"))

        assert list(response.context["cupons"]) == [meu]

    @pytest.mark.parametrize("rota", ["cupom_editar", "cupom_excluir"])
    def test_cupom_de_outro_produtor_da_404(self, client, produtor, rota):
        alheio = CupomFactory()

        get = client.get(reverse(f"produtor_cupons:{rota}", args=[alheio.pk]))
        post = client.post(
            reverse(f"produtor_cupons:{rota}", args=[alheio.pk]), _dados_cupom()
        )

        assert get.status_code == HTTPStatus.NOT_FOUND
        assert post.status_code == HTTPStatus.NOT_FOUND
        assert Cupom.objects.get(pk=alheio.pk).codigo == alheio.codigo


class TestCriarEditarExcluir:
    def test_criar_grava_o_cupom_do_produtor(self, client, produtor):
        produto = ProdutoFactory(produtor=produtor)

        response = client.post(
            reverse("produtor_cupons:cupom_criar"),
            _dados_cupom(codigo="bemvindo10", produtos=[produto.pk]),
        )

        cupom = Cupom.objects.get()
        assert response.status_code == HTTPStatus.FOUND
        assert cupom.produtor == produtor
        assert cupom.codigo == "BEMVINDO10"
        assert list(cupom.produtos.all()) == [produto]
        assert _mensagens(response) == [("success", 'Cupom "BEMVINDO10" criado.')]

    def test_criar_com_erro(self, client, produtor):
        response = client.post(
            reverse("produtor_cupons:cupom_criar"), _dados_cupom(valor="0")
        )

        assert response.status_code == HTTPStatus.OK
        assert _mensagens(response) == [ERRO_FORM]
        assert not Cupom.objects.exists()

    def test_editar(self, client, produtor):
        cupom = CupomFactory(produtor=produtor, codigo="ANTIGO")

        response = client.post(
            reverse("produtor_cupons:cupom_editar", args=[cupom.pk]),
            _dados_cupom(codigo="NOVO"),
        )

        assert response.status_code == HTTPStatus.FOUND
        assert Cupom.objects.get(pk=cupom.pk).codigo == "NOVO"
        assert _mensagens(response) == [("success", 'Cupom "NOVO" atualizado.')]

    def test_editar_com_erro(self, client, produtor):
        cupom = CupomFactory(produtor=produtor)

        response = client.post(
            reverse("produtor_cupons:cupom_editar", args=[cupom.pk]),
            _dados_cupom(valor="0"),
        )

        assert response.status_code == HTTPStatus.OK
        assert _mensagens(response) == [ERRO_FORM]

    def test_excluir(self, client, produtor):
        cupom = CupomFactory(produtor=produtor, codigo="ADEUS")

        response = client.post(
            reverse("produtor_cupons:cupom_excluir", args=[cupom.pk])
        )

        assert response.status_code == HTTPStatus.FOUND
        assert not Cupom.objects.exists()
        assert _mensagens(response) == [("success", 'Cupom "ADEUS" excluído.')]

    def test_cupom_usado_em_pedido_nao_e_excluido(self, client, produtor):
        cupom = CupomFactory(produtor=produtor)
        PedidoDesconto.objects.create(pedido=PedidoFactory(), cupom=cupom, valor=1)

        response = client.post(
            reverse("produtor_cupons:cupom_excluir", args=[cupom.pk])
        )

        assert response.status_code == HTTPStatus.FOUND
        assert Cupom.objects.filter(pk=cupom.pk).exists()
        assert _mensagens(response) == [
            (
                "danger",
                "Este cupom já foi usado em pedidos e não pode ser excluído. "
                "Desative-o para que não seja mais aceito.",
            )
        ]
