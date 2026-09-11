from __future__ import annotations

from decimal import Decimal

import factory
from factory.django import DjangoModelFactory

from gnp_lms.vendas.models import Cupom
from gnp_lms.vendas.models import Pedido


class CupomFactory(DjangoModelFactory):
    codigo = factory.Sequence(lambda n: f"CUPOM{n}")
    tipo = "percentual"
    valor = Decimal("10.00")
    ativo = True

    class Meta:
        model = Cupom


class PedidoFactory(DjangoModelFactory):
    usuario = factory.SubFactory("gnp_lms.usuarios.tests.factories.UsuarioFactory")

    class Meta:
        model = Pedido
