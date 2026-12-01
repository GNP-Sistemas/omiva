from __future__ import annotations

from decimal import Decimal

import factory
from factory.django import DjangoModelFactory

from omiva.conftest import PROVEDOR_TESTE
from omiva.pagamentos.gateways import ValorCobrado
from omiva.pagamentos.models import Pagamento
from omiva.pagamentos.services import metadata_da_cobranca
from omiva.pagamentos.services import para_centavos
from omiva.vendas.tests.factories import PedidoFactory


class PagamentoFactory(DjangoModelFactory):
    pedido = factory.SubFactory(PedidoFactory)
    provedor = PROVEDOR_TESTE
    status = Pagamento.Status.PENDENTE
    valor = Decimal("100.00")
    id_externo = factory.Sequence(lambda n: f"cs_test_{n}")

    class Meta:
        model = Pagamento


def valor_cobrado_de(pagamento, **campos) -> ValorCobrado:
    """O ValorCobrado que o provedor informaria para a cobrança deste
    Pagamento; `campos` sobrescreve qualquer um para simular divergência."""
    return ValorCobrado(
        **{
            "centavos": para_centavos(pagamento.valor),
            "moeda": "brl",
            "metadata": metadata_da_cobranca(pagamento),
            **campos,
        }
    )
