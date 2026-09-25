from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from http import HTTPStatus

import pytest
from django.contrib.messages import get_messages
from django.urls import reverse
from django.utils import timezone

from gnp_lms.conteudos.tests.factories import ArquivoFactory
from gnp_lms.conteudos.tests.factories import ModuloFactory
from gnp_lms.usuarios.tests.factories import UsuarioFactory
from gnp_lms.vendas.models import Carrinho
from gnp_lms.vendas.models import CarrinhoItemDesconto
from gnp_lms.vendas.models import Pedido
from gnp_lms.vendas.models import Promocao
from gnp_lms.vendas.models import PromocaoItem

pytestmark = pytest.mark.django_db


def _mensagens(response):
    return [str(m) for m in get_messages(response.wsgi_request)]


def _promocao(produto, *, tipo="percentual", valor=Decimal("20.00"), **kwargs):
    promocao = Promocao.objects.create(
        nome=f"Promo {valor}", tipo=tipo, valor=valor, **kwargs
    )
    campo = "modulo" if produto.__class__.__name__ == "Modulo" else "arquivo"
    PromocaoItem.objects.create(promocao=promocao, **{campo: produto})
    return promocao


def _adicionar(client, produto):
    campo = "modulo_id" if produto.__class__.__name__ == "Modulo" else "arquivo_id"
    client.post(reverse("vendas:carrinho_item_adicionar"), {campo: produto.pk})
    return Carrinho.objects.get(pk=client.session["carrinho_id"])


class TestPromocaoCalculo:
    def test_calcular_preco_e_quantizado_em_centavos(self):
        promocao = Promocao.objects.create(
            nome="P", tipo="percentual", valor=Decimal("33.00")
        )

        assert promocao.calcular_preco(Decimal("9.99")) == Decimal("6.69")
        assert promocao.calcular_desconto(Decimal("9.99")) == Decimal("3.30")

    def test_desconto_fixo_maior_que_o_preco_nao_negativa(self):
        promocao = Promocao.objects.create(
            nome="P", tipo="fixo", valor=Decimal("50.00")
        )

        assert promocao.calcular_preco(Decimal("30.00")) == Decimal("0.00")
        assert promocao.calcular_desconto(Decimal("30.00")) == Decimal("30.00")

    def test_vigente_para_escolhe_a_promocao_de_menor_preco(self):
        modulo = ModuloFactory(preco=Decimal("100.00"))
        _promocao(modulo, valor=Decimal("10.00"))
        melhor = _promocao(modulo, valor=Decimal("30.00"))
        _promocao(modulo, valor=Decimal("90.00"), ativo=False)

        assert Promocao.vigente_para(modulo) == melhor

    def test_vigente_para_sem_promocao_devolve_none(self):
        assert Promocao.vigente_para(ModuloFactory(preco=Decimal("100.00"))) is None


class TestPrecoPromocionalNoCarrinho:
    def test_item_com_promocao_vigente_entra_com_desconto(self, client):
        modulo = ModuloFactory(preco=Decimal("100.00"))
        promocao = _promocao(modulo, valor=Decimal("20.00"))

        carrinho = _adicionar(client, modulo)

        item = carrinho.itens.get()
        desconto = item.descontos.get()
        assert desconto.promocao == promocao
        assert desconto.valor == Decimal("20.00")
        assert item.preco == Decimal("100.00")
        assert item.preco_final == Decimal("80.00")
        assert carrinho.preco == Decimal("80.00")

    def test_preco_do_carrinho_bate_com_o_preco_promocional_da_vitrine(self, client):
        arquivo = ArquivoFactory(disponivel_avulso=True, preco=Decimal("9.99"))
        _promocao(arquivo, valor=Decimal("33.00"))

        carrinho = _adicionar(client, arquivo)

        assert carrinho.preco == arquivo.preco_promocional == Decimal("6.69")

    def test_promocao_expirada_nao_gera_desconto(self, client):
        modulo = ModuloFactory(preco=Decimal("100.00"))
        _promocao(modulo, data_fim=timezone.now() - timedelta(days=1))

        carrinho = _adicionar(client, modulo)

        assert not CarrinhoItemDesconto.objects.exists()
        assert carrinho.preco == Decimal("100.00")

    def test_promocao_inativa_nao_gera_desconto(self, client):
        modulo = ModuloFactory(preco=Decimal("100.00"))
        _promocao(modulo, ativo=False)

        carrinho = _adicionar(client, modulo)

        assert not CarrinhoItemDesconto.objects.exists()
        assert carrinho.preco == Decimal("100.00")

    def test_carrinho_exibe_desconto_do_item(self, client):
        modulo = ModuloFactory(preco=Decimal("100.00"))
        promocao = _promocao(modulo, valor=Decimal("20.00"))
        _adicionar(client, modulo)

        response = client.get(reverse("vendas:carrinho_detalhar"))

        conteudo = response.content.decode()
        assert promocao.nome in conteudo
        assert "R$ 80,00" in conteudo


class TestPromocaoNoCheckout:
    def test_pedido_copia_o_desconto_com_a_promocao(self, client):
        client.force_login(UsuarioFactory())
        modulo = ModuloFactory(preco=Decimal("100.00"))
        promocao = _promocao(modulo, valor=Decimal("20.00"))
        _adicionar(client, modulo)

        response = client.post(reverse("vendas:pedido_checkout"))

        assert response.status_code == HTTPStatus.FOUND
        pedido = Pedido.objects.get()
        desconto = pedido.itens.get().descontos.get()
        assert desconto.promocao == promocao
        assert desconto.valor == Decimal("20.00")
        assert pedido.preco == Decimal("80.00")

    def test_promocao_que_expirou_entre_carrinho_e_checkout_e_removida(self, client):
        client.force_login(UsuarioFactory())
        modulo = ModuloFactory(preco=Decimal("100.00"))
        promocao = _promocao(modulo, valor=Decimal("20.00"))
        carrinho = _adicionar(client, modulo)
        promocao.data_fim = timezone.now() - timedelta(minutes=1)
        promocao.save()

        response = client.post(reverse("vendas:pedido_checkout"))

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse("vendas:carrinho_detalhar")
        mensagens = _mensagens(response)
        assert f"A promoção {promocao.nome} não está mais vigente." in mensagens
        assert (
            "O valor do carrinho foi atualizado de R$ 80,00 para R$ 100,00."
            in mensagens
        )
        assert not Pedido.objects.exists()
        carrinho.refresh_from_db()
        assert not CarrinhoItemDesconto.objects.exists()
        assert carrinho.preco == Decimal("100.00")

    def test_promocao_e_cupom_se_acumulam_sobre_o_valor_restante(self, client):
        from gnp_lms.vendas.tests.factories import CupomFactory

        client.force_login(UsuarioFactory())
        modulo = ModuloFactory(preco=Decimal("100.00"))
        _promocao(modulo, valor=Decimal("20.00"))
        _adicionar(client, modulo)
        cupom = CupomFactory(tipo="percentual", valor=Decimal("10.00"))
        client.post(reverse("vendas:carrinho_cupom_aplicar"), {"codigo": cupom.codigo})

        client.post(reverse("vendas:pedido_checkout"))

        pedido = Pedido.objects.get()
        assert pedido.descontos.get().valor == Decimal("8.00")
        assert pedido.preco == Decimal("72.00")
