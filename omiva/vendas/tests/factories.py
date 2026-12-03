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
