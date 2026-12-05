from __future__ import annotations

from decimal import Decimal

import factory
from factory.django import DjangoModelFactory

from omiva.vendas.models import Cupom
from omiva.vendas.models import Pedido


class CupomFactory(DjangoModelFactory):
    produtor = factory.SubFactory("omiva.usuarios.tests.factories.ProdutorFactory")
    codigo = factory.Sequence(lambda n: f"CUPOM{n}")
    tipo = "percentual"
    valor = Decimal("10.00")
    ativo = True

    class Meta:
        model = Cupom


class PedidoFactory(DjangoModelFactory):
    usuario = factory.SubFactory("omiva.usuarios.tests.factories.UsuarioFactory")

    class Meta:
        model = Pedido


class PedidoComItemFactory(PedidoFactory):
    """Pedido com um item, de um produto à venda, pelo preço do pedido: o
    rateio do pagamento precisa do produtor dos itens."""

    preco = Decimal("100.00")

    @factory.post_generation
    def item(self, create, extracted, **kwargs):
        if not create:
            return
        from omiva.conteudos.tests.factories import ProdutoFactory
        from omiva.vendas.models import PedidoItem

        produto = extracted or ProdutoFactory(preco=self.preco)
        PedidoItem.objects.create(pedido=self, produto=produto, preco=self.preco)

    class Meta:
        skip_postgeneration_save = True
