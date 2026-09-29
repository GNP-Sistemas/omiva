from __future__ import annotations

from decimal import Decimal

import factory
from factory.django import DjangoModelFactory

from gnp_lms.pagamentos.gateways import ValorCobrado
from gnp_lms.pagamentos.models import Pagamento
from gnp_lms.pagamentos.services import para_centavos
from gnp_lms.vendas.tests.factories import PedidoFactory


class PagamentoFactory(DjangoModelFactory):
    pedido = factory.SubFactory(PedidoFactory)
    provedor = Pagamento.Provedor.STRIPE
    status = Pagamento.Status.PENDENTE
    valor = Decimal("100.00")
    id_externo = factory.Sequence(lambda n: f"cs_test_{n}")

    class Meta:
        model = Pagamento


def valor_cobrado_de(pagamento, **campos) -> ValorCobrado:
    """O ValorCobrado que a Stripe informaria para a cobrança deste
    Pagamento; `campos` sobrescreve qualquer um para simular divergência."""
    return ValorCobrado(
        **{
            "centavos": para_centavos(pagamento.valor),
            "moeda": "brl",
            "metadata": {
                "pagamento_id": str(pagamento.pk),
                "pedido_id": str(pagamento.pedido_id),
            },
            **campos,
        }
    )
