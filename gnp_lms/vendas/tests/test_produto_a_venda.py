"""Só entra no carrinho, passa pelo checkout e é cobrado o que está à venda
(issue #198): pacote ativo, arquivo avulso, módulo ativo, sempre com preço
maior que zero."""

from __future__ import annotations

from decimal import Decimal

import pytest
from django.contrib.messages import get_messages
from django.urls import reverse

from gnp_lms.conteudos.models import Arquivo
from gnp_lms.conteudos.models import Modulo
from gnp_lms.conteudos.models import Pacote
from gnp_lms.conteudos.tests.factories import ArquivoFactory
from gnp_lms.conteudos.tests.factories import ModuloFactory
from gnp_lms.conteudos.tests.factories import PacoteFactory
from gnp_lms.usuarios.tests.factories import UsuarioFactory
from gnp_lms.vendas.models import Carrinho
from gnp_lms.vendas.models import CarrinhoItem
from gnp_lms.vendas.models import Pedido

pytestmark = pytest.mark.django_db

PRECO = Decimal("100.00")
INDISPONIVEL = "Este produto não está disponível para venda."


def _mensagens(response):
    return [str(m) for m in get_messages(response.wsgi_request)]


def _adicionar(client, campo, produto):
    return client.post(
        reverse("vendas:carrinho_item_adicionar"), {f"{campo}_id": produto.pk}
    )


@pytest.fixture
def cliente(client):
    client.force_login(UsuarioFactory())
    return client


A_VENDA = [
    ("modulo", lambda: ModuloFactory(preco=PRECO)),
    ("arquivo", lambda: ArquivoFactory(preco=PRECO, disponivel_avulso=True)),
    ("pacote", lambda: PacoteFactory(preco=PRECO)),
]

FORA_DE_VENDA = [
    ("modulo", lambda: ModuloFactory(preco=PRECO, ativo=False)),
    ("modulo", lambda: ModuloFactory(preco=Decimal("0.00"))),
    ("arquivo", lambda: ArquivoFactory(preco=PRECO, disponivel_avulso=False)),
    ("arquivo", lambda: ArquivoFactory(preco=Decimal("0.00"), disponivel_avulso=True)),
    ("pacote", lambda: PacoteFactory(preco=PRECO, ativo=False)),
    ("pacote", lambda: PacoteFactory(preco=Decimal("0.00"))),
]
IDS_FORA_DE_VENDA = [
    "modulo_inativo",
    "modulo_preco_zero",
    "arquivo_nao_avulso",
    "arquivo_preco_zero",
    "pacote_inativo",
    "pacote_preco_zero",
]


class TestProdutoAVenda:
    @pytest.mark.parametrize(
        ("campo", "fabricar"), A_VENDA, ids=["modulo", "arquivo", "pacote"]
    )
    def test_produto_a_venda(self, campo, fabricar):
        produto = fabricar()

        assert produto.a_venda
        assert list(type(produto).objects.a_venda()) == [produto]

    @pytest.mark.parametrize(
        ("campo", "fabricar"), FORA_DE_VENDA, ids=IDS_FORA_DE_VENDA
    )
    def test_produto_fora_de_venda(self, campo, fabricar):
        produto = fabricar()

        assert not produto.a_venda
        assert not type(produto).objects.a_venda().exists()

    def test_modulo_existente_continua_ativo_por_padrao(self):
        assert Modulo().ativo is True
        assert Pacote().ativo is True
        assert Arquivo().disponivel_avulso is False


class TestAdicionarAoCarrinho:
    @pytest.mark.parametrize(
        ("campo", "fabricar"), A_VENDA, ids=["modulo", "arquivo", "pacote"]
    )
    def test_produto_a_venda_entra_no_carrinho(self, cliente, campo, fabricar):
        produto = fabricar()

        response = _adicionar(cliente, campo, produto)

        assert response.url == reverse("vendas:carrinho_detalhar")
        carrinho = Carrinho.objects.get(pk=cliente.session["carrinho_id"])
        assert carrinho.itens.get().produto == produto

    @pytest.mark.parametrize(
        ("campo", "fabricar"), FORA_DE_VENDA, ids=IDS_FORA_DE_VENDA
    )
    def test_produto_fora_de_venda_e_recusado(self, cliente, campo, fabricar):
        produto = fabricar()

        response = _adicionar(cliente, campo, produto)

        assert response.url == reverse("vendas:carrinho_detalhar")
        assert INDISPONIVEL in _mensagens(response)
        assert not CarrinhoItem.objects.exists()

    def test_pk_inexistente_tem_a_mesma_resposta(self, cliente):
        response = cliente.post(
            reverse("vendas:carrinho_item_adicionar"), {"pacote_id": 999999}
        )

        assert response.url == reverse("vendas:carrinho_detalhar")
        assert INDISPONIVEL in _mensagens(response)

    def test_recusa_nao_revela_o_nome_do_produto(self, cliente):
        pacote = PacoteFactory(nome="Pacote secreto", preco=PRECO, ativo=False)

        response = _adicionar(cliente, "pacote", pacote)

        assert all("Pacote secreto" not in m for m in _mensagens(response))


class TestProdutoSaiDeVendaComItemNoCarrinho:
    @pytest.fixture
    def modulo(self):
        return ModuloFactory(preco=PRECO)

    @pytest.fixture
    def carrinho(self, cliente, modulo):
        _adicionar(cliente, "modulo", modulo)
        return Carrinho.objects.get(pk=cliente.session["carrinho_id"])

    def test_carrinho_remove_o_item_e_avisa(self, cliente, carrinho, modulo):
        Modulo.objects.filter(pk=modulo.pk).update(ativo=False)

        response = cliente.get(reverse("vendas:carrinho_detalhar"))

        assert f'"{modulo}" não está mais à venda e foi removido do carrinho.' in (
            _mensagens(response)
        )
        assert not carrinho.itens.exists()
        carrinho.refresh_from_db()
        assert carrinho.preco == Decimal("0.00")

    def test_checkout_remove_o_item_e_volta_ao_carrinho(
        self, cliente, carrinho, modulo
    ):
        outro = ModuloFactory(preco=PRECO)
        _adicionar(cliente, "modulo", outro)
        Modulo.objects.filter(pk=modulo.pk).update(preco=Decimal("0.00"))

        response = cliente.post(reverse("vendas:pedido_checkout"))

        assert response.url == reverse("vendas:carrinho_detalhar")
        assert f'"{modulo}" não está mais à venda e foi removido do carrinho.' in (
            _mensagens(response)
        )
        assert not Pedido.objects.exists()
        assert [item.produto for item in carrinho.itens.all()] == [outro]

    def test_checkout_volta_ao_carrinho_mesmo_sem_mudar_o_total(
        self, cliente, carrinho, modulo
    ):
        """Um item de valor final zero (promoção de 100%) que sai de venda
        não muda o total, mas o cliente precisa ver que ele saiu antes de
        pagar."""
        outro = ModuloFactory(preco=PRECO)
        _adicionar(cliente, "modulo", outro)
        item = carrinho.itens.get(modulo=modulo)
        item.descontos.create(valor=PRECO)
        carrinho.recalcular_preco()
        Modulo.objects.filter(pk=modulo.pk).update(ativo=False)

        response = cliente.post(reverse("vendas:pedido_checkout"))

        assert response.url == reverse("vendas:carrinho_detalhar")
        assert not Pedido.objects.exists()
        assert [item.produto for item in carrinho.itens.all()] == [outro]

        response = cliente.post(reverse("vendas:pedido_checkout"))

        pedido = Pedido.objects.get()
        assert [item.produto for item in pedido.itens.all()] == [outro]
