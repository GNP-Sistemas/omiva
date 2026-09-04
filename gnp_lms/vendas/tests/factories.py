from __future__ import annotations

from decimal import Decimal

import factory
from factory.django import DjangoModelFactory

from gnp_lms.vendas.models import Cupom


class CupomFactory(DjangoModelFactory):
    codigo = factory.Sequence(lambda n: f"CUPOM{n}")
    tipo = "percentual"
    valor = Decimal("10.00")
    ativo = True

    class Meta:
        model = Cupom
