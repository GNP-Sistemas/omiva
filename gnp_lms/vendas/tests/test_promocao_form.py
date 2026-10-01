from __future__ import annotations

from http import HTTPStatus

import pytest
from django.urls import reverse

from gnp_lms.conteudos.tests.factories import ArquivoFactory
from gnp_lms.conteudos.tests.factories import ModuloFactory
from gnp_lms.conteudos.tests.factories import PacoteFactory
from gnp_lms.usuarios.tests.factories import UsuarioFactory
from gnp_lms.vendas.models import Promocao
from gnp_lms.vendas.models import PromocaoItem

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin_client(client):
    client.force_login(UsuarioFactory(is_superuser=True, is_staff=True))
    return client


def _dados(**produtos):
    return {
        "nome": "Black Friday",
        "tipo": "percentual",
        "valor": "10.00",
        "ativo": "on",
        **produtos,
    }


def _produtos(promocao):
    return {item.produto for item in promocao.promocao_itens.all()}


class TestPromocaoProdutos:
    def test_cria_promocao_vinculando_modulo_arquivo_e_pacote(self, admin_client):
        modulo = ModuloFactory()
        arquivo = ArquivoFactory()
        pacote = PacoteFactory()

        response = admin_client.post(
            reverse("vendas:promocao_criar"),
            _dados(modulos=[modulo.pk], arquivos=[arquivo.pk], pacotes=[pacote.pk]),
        )

        assert response.status_code == HTTPStatus.FOUND
        promocao = Promocao.objects.get(nome="Black Friday")
        assert _produtos(promocao) == {modulo, arquivo, pacote}

    def test_cria_promocao_sem_produtos(self, admin_client):
        response = admin_client.post(reverse("vendas:promocao_criar"), _dados())

        assert response.status_code == HTTPStatus.FOUND
        assert not PromocaoItem.objects.exists()

    def test_edicao_mostra_produtos_vinculados(self, admin_client):
        modulo = ModuloFactory()
        pacote = PacoteFactory()
        promocao = Promocao.objects.create(nome="P", tipo="fixo", valor=5)
        PromocaoItem.objects.create(promocao=promocao, modulo=modulo)
        PromocaoItem.objects.create(promocao=promocao, pacote=pacote)

        response = admin_client.get(
            reverse("vendas:promocao_atualizar", kwargs={"pk": promocao.pk})
        )

        initial = response.context["form"].initial
        assert initial["modulos"] == [modulo.pk]
        assert initial["arquivos"] == []
        assert initial["pacotes"] == [pacote.pk]

    def test_edicao_adiciona_e_remove_produtos(self, admin_client):
        mantido = ModuloFactory()
        removido = ModuloFactory()
        arquivo_novo = ArquivoFactory()
        promocao = Promocao.objects.create(nome="P", tipo="fixo", valor=5)
        item_mantido = PromocaoItem.objects.create(promocao=promocao, modulo=mantido)
        PromocaoItem.objects.create(promocao=promocao, modulo=removido)

        response = admin_client.post(
            reverse("vendas:promocao_atualizar", kwargs={"pk": promocao.pk}),
            _dados(modulos=[mantido.pk], arquivos=[arquivo_novo.pk]),
        )

        assert response.status_code == HTTPStatus.FOUND
        assert _produtos(promocao) == {mantido, arquivo_novo}
        # o item que continuou marcado não é recriado
        assert PromocaoItem.objects.filter(pk=item_mantido.pk).exists()

    def test_promocao_criada_pelo_formulario_aparece_na_home(self, admin_client):
        pacote = PacoteFactory(preco=100)

        admin_client.post(reverse("vendas:promocao_criar"), _dados(pacotes=[pacote.pk]))
        response = admin_client.get(reverse("paginas:home"))

        assert "R$ 90,00" in response.content.decode()
