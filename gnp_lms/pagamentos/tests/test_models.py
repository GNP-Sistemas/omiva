from __future__ import annotations

from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError

from gnp_lms.pagamentos.models import Pagamento
from gnp_lms.vendas.tests.factories import PedidoFactory

pytestmark = pytest.mark.django_db


class TestPagamentoValorQuantizado:
    """`Pagamento.valor` é um DecimalField(decimal_places=2): se gravado via
    `.save()` direto, um valor com mais casas é arredondado silenciosamente
    pelo banco. `full_clean()` faz isso falhar cedo em vez de deixar a
    divergência só aparecer como centavo errado cobrado na Stripe (issue
    #110) — por isso os pontos de criação de Pagamento (PagamentoIniciarView,
    PedidoAdminCriarView) chamam full_clean() antes de save()."""

    def test_full_clean_aceita_valor_com_duas_casas(self):
        pagamento = Pagamento(
            pedido=PedidoFactory(),
            provedor=Pagamento.Provedor.STRIPE,
            valor=Decimal("199.99"),
        )

        pagamento.full_clean()  # não deve levantar

    def test_full_clean_rejeita_valor_com_mais_de_duas_casas(self):
        pagamento = Pagamento(
            pedido=PedidoFactory(),
            provedor=Pagamento.Provedor.STRIPE,
            valor=Decimal("199.999"),
        )

        with pytest.raises(ValidationError):
            pagamento.full_clean()
