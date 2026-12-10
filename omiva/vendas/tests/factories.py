from __future__ import annotations

from decimal import Decimal

import factory
from factory.django import DjangoModelFactory

from omiva.vendas.models import Cupom
from omiva.vendas.models import Pedido

# CPF que passa nos dígitos verificadores (gerado para teste).
CPF_VALIDO = "52998224725"


class CupomFactory(DjangoModelFactory):
    produtor = factory.SubFactory("omiva.usuarios.tests.factories.ProdutorFactory")
    codigo = factory.Sequence(lambda n: f"CUPOM{n}")
    tipo = "percentual"
    valor = Decimal("10.00")
    ativo = True

    class Meta:
        model = Cupom


class PedidoFactory(DjangoModelFactory):
    """Pedido de um usuário logado, com os dados do comprador que o checkout
    grava (os da conta, um CPF válido e um celular)."""

    usuario = factory.SubFactory("omiva.usuarios.tests.factories.UsuarioFactory")
    comprador_nome = factory.LazyAttribute(
        lambda o: (o.usuario.nome_completo if o.usuario else "") or "Comprador Teste"
    )
    comprador_email = factory.LazyAttribute(
        lambda o: o.usuario.email if o.usuario else "comprador@example.com"
    )
    comprador_cpf = CPF_VALIDO
    comprador_telefone = "11987654321"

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
