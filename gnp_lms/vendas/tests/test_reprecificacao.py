"""Reprecificação do carrinho (issue #120): preço do produto, promoções e
cupom são snapshots de quando entraram no carrinho; o checkout e a página do
carrinho os trazem para os valores de agora."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from http import HTTPStatus

import pytest
from django.contrib.messages import constants as message_constants
from django.contrib.messages import get_messages
from django.urls import reverse
from django.utils import timezone

from gnp_lms.conteudos.tests.factories import ModuloFactory
from gnp_lms.usuarios.tests.factories import UsuarioFactory
from gnp_lms.vendas.models import Carrinho
from gnp_lms.vendas.models import CarrinhoItemDesconto
from gnp_lms.vendas.models import Pedido
from gnp_lms.vendas.models import Promocao
from gnp_lms.vendas.models import PromocaoItem
from gnp_lms.vendas.tests.factories import CupomFactory

pytestmark = pytest.mark.django_db


def _mensagens(response):
    return [str(m) for m in get_messages(response.wsgi_request)]


def _avisos(response):
    """Mensagens da reprecificação (ignora o "adicionado ao carrinho")."""
    return [
        str(m)
        for m in get_messages(response.wsgi_request)
        if m.level != message_constants.SUCCESS
    ]


def _promocao(modulo, *, valor, **kwargs):
    promocao = Promocao.objects.create(
        nome=f"Promo {valor}", tipo="percentual", valor=valor, **kwargs
    )
    PromocaoItem.objects.create(promocao=promocao, modulo=modulo)
    return promocao


@pytest.fixture
def cliente(client):
    client.force_login(UsuarioFactory())
    return client


@pytest.fixture
def modulo():
    return ModuloFactory(preco=Decimal("100.00"))


def _adicionar(client, modulo):
    client.post(reverse("vendas:carrinho_item_adicionar"), {"modulo_id": modulo.pk})
    return Carrinho.objects.get(pk=client.session["carrinho_id"])


def _checkout(client):
    return client.post(reverse("vendas:pedido_checkout"))


def _mudar_preco(modulo, preco):
    modulo.preco = preco
    modulo.save()


class TestPrecoDoProdutoNoCheckout:
    def test_preco_que_subiu_volta_ao_carrinho_com_o_preco_novo(self, cliente, modulo):
        carrinho = _adicionar(cliente, modulo)
        _mudar_preco(modulo, Decimal("120.00"))

        response = _checkout(cliente)

        assert response.url == reverse("vendas:carrinho_detalhar")
        mensagens = _mensagens(response)
        assert f"O preço de {modulo} mudou de R$ 100,00 para R$ 120,00." in mensagens
        assert "O valor do carrinho foi atualizado de R$ 100,00 para R$ 120,00." in (
            mensagens
        )
        assert not Pedido.objects.exists()
        carrinho.refresh_from_db()
        assert carrinho.itens.get().preco == Decimal("120.00")
        assert carrinho.preco == Decimal("120.00")

    def test_checkout_confirmado_depois_do_aviso_usa_o_preco_novo(
        self, cliente, modulo
    ):
        _adicionar(cliente, modulo)
        _mudar_preco(modulo, Decimal("120.00"))
        _checkout(cliente)

        response = _checkout(cliente)

        pedido = Pedido.objects.get()
        assert response.url == reverse(
            "vendas:pedido_detalhar", kwargs={"pk": pedido.pk}
        )
        assert pedido.itens.get().preco == Decimal("120.00")
        assert pedido.preco == Decimal("120.00")

    def test_preco_que_caiu_tambem_volta_ao_carrinho(self, cliente, modulo):
        _adicionar(cliente, modulo)
        _mudar_preco(modulo, Decimal("80.00"))

        response = _checkout(cliente)

        assert response.url == reverse("vendas:carrinho_detalhar")
        assert "O valor do carrinho foi atualizado de R$ 100,00 para R$ 80,00." in (
            _mensagens(response)
        )
        assert not Pedido.objects.exists()

    def test_sem_mudanca_cria_o_pedido_sem_avisos(self, cliente, modulo):
        _adicionar(cliente, modulo)

        response = _checkout(cliente)

        assert response.status_code == HTTPStatus.FOUND
        assert Pedido.objects.get().preco == Decimal("100.00")
        assert _avisos(response) == []


class TestPromocoesNoCheckout:
    def test_promocao_que_passou_a_valer_e_aplicada(self, cliente, modulo):
        carrinho = _adicionar(cliente, modulo)
        promocao = _promocao(modulo, valor=Decimal("20.00"))

        response = _checkout(cliente)

        assert response.url == reverse("vendas:carrinho_detalhar")
        assert f"A promoção {promocao.nome} foi aplicada." in _mensagens(response)
        carrinho.refresh_from_db()
        assert carrinho.preco == Decimal("80.00")
        assert carrinho.itens.get().descontos.get().promocao == promocao

    def test_promocao_melhor_substitui_a_anterior(self, cliente, modulo):
        antiga = _promocao(modulo, valor=Decimal("10.00"))
        carrinho = _adicionar(cliente, modulo)
        nova = _promocao(modulo, valor=Decimal("30.00"))

        response = _checkout(cliente)

        mensagens = _mensagens(response)
        assert f"A promoção {antiga.nome} não está mais vigente." in mensagens
        assert f"A promoção {nova.nome} foi aplicada." in mensagens
        carrinho.refresh_from_db()
        assert carrinho.itens.get().descontos.get().promocao == nova
        assert carrinho.preco == Decimal("70.00")

    def test_valor_da_promocao_alterado_atualiza_o_desconto(self, cliente, modulo):
        promocao = _promocao(modulo, valor=Decimal("20.00"))
        carrinho = _adicionar(cliente, modulo)
        promocao.valor = Decimal("30.00")
        promocao.save()

        response = _checkout(cliente)

        assert response.url == reverse("vendas:carrinho_detalhar")
        carrinho.refresh_from_db()
        assert carrinho.itens.get().descontos.get().valor == Decimal("30.00")
        assert carrinho.preco == Decimal("70.00")

    def test_promocao_recalculada_sobre_o_preco_novo(self, cliente, modulo):
        _promocao(modulo, valor=Decimal("20.00"))
        carrinho = _adicionar(cliente, modulo)
        _mudar_preco(modulo, Decimal("200.00"))

        _checkout(cliente)

        carrinho.refresh_from_db()
        assert carrinho.itens.get().descontos.get().valor == Decimal("40.00")
        assert carrinho.preco == Decimal("160.00")

    def test_desconto_de_item_sem_promocao_e_mantido(self, cliente, modulo):
        carrinho = _adicionar(cliente, modulo)
        item = carrinho.itens.get()
        CarrinhoItemDesconto.objects.create(carrinho_item=item, valor=Decimal("5.00"))
        carrinho.recalcular_preco()

        _checkout(cliente)

        pedido = Pedido.objects.get()
        assert pedido.itens.get().descontos.get().valor == Decimal("5.00")
        assert pedido.preco == Decimal("95.00")


class TestCupomNoCheckout:
    def test_cupom_percentual_e_recalculado_quando_a_promocao_expira(
        self, cliente, modulo
    ):
        """O desconto do cupom foi calculado sobre R$ 80 (com a promoção);
        sem ela, os 10% valem sobre R$ 100, e não sobre a base antiga."""
        promocao = _promocao(modulo, valor=Decimal("20.00"))
        carrinho = _adicionar(cliente, modulo)
        cupom = CupomFactory(tipo="percentual", valor=Decimal("10.00"))
        cliente.post(reverse("vendas:carrinho_cupom_aplicar"), {"codigo": cupom.codigo})
        promocao.data_fim = timezone.now() - timedelta(minutes=1)
        promocao.save()

        response = _checkout(cliente)

        assert "O valor do carrinho foi atualizado de R$ 72,00 para R$ 90,00." in (
            _mensagens(response)
        )
        carrinho.refresh_from_db()
        assert carrinho.descontos.get().valor == Decimal("10.00")
        assert carrinho.preco == Decimal("90.00")

        _checkout(cliente)

        pedido = Pedido.objects.get()
        assert pedido.descontos.get().valor == Decimal("10.00")
        assert pedido.preco == Decimal("90.00")


class TestReprecificacaoAoAbrirOCarrinho:
    def test_abrir_o_carrinho_mostra_o_preco_atual(self, cliente, modulo):
        _adicionar(cliente, modulo)
        _mudar_preco(modulo, Decimal("120.00"))

        response = cliente.get(reverse("vendas:carrinho_detalhar"))

        assert response.context["carrinho"].preco == Decimal("120.00")
        assert f"O preço de {modulo} mudou de R$ 100,00 para R$ 120,00." in (
            _mensagens(response)
        )

    def test_checkout_depois_de_abrir_o_carrinho_nao_e_bloqueado(
        self, cliente, modulo
    ):
        _adicionar(cliente, modulo)
        _mudar_preco(modulo, Decimal("120.00"))
        cliente.get(reverse("vendas:carrinho_detalhar"))

        _checkout(cliente)

        assert Pedido.objects.get().preco == Decimal("120.00")

    def test_abrir_o_carrinho_sem_mudanca_nao_recria_descontos(self, cliente, modulo):
        _promocao(modulo, valor=Decimal("20.00"))
        carrinho = _adicionar(cliente, modulo)
        desconto = CarrinhoItemDesconto.objects.get()

        response = cliente.get(reverse("vendas:carrinho_detalhar"))

        assert _avisos(response) == []
        assert CarrinhoItemDesconto.objects.get().pk == desconto.pk
        carrinho.refresh_from_db()
        assert carrinho.preco == Decimal("80.00")
