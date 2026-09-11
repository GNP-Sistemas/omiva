from __future__ import annotations

from decimal import Decimal

import factory
from factory.django import DjangoModelFactory

from gnp_lms.pagamentos.models import Pagamento
from gnp_lms.vendas.tests.factories import PedidoFactory


class PagamentoFactory(DjangoModelFactory):
    pedido = factory.SubFactory(PedidoFactory)
    provedor = Pagamento.Provedor.STRIPE
    status = Pagamento.Status.PENDENTE
    valor = Decimal("100.00")
    id_externo = factory.Sequence(lambda n: f"cs_test_{n}")

    class Meta:
        model = Pagamento
