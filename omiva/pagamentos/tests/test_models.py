from __future__ import annotations

from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError

from omiva.conftest import PROVEDOR_TESTE
from omiva.pagamentos.models import Pagamento
from omiva.vendas.tests.factories import PedidoFactory

pytestmark = pytest.mark.django_db


class TestPagamentoValorQuantizado:
    """`Pagamento.valor` é um DecimalField(decimal_places=2): se gravado via
    `.save()` direto, um valor com mais casas é arredondado silenciosamente
    pelo banco. `full_clean()` faz isso falhar cedo em vez de deixar a
    divergência só aparecer como centavo errado cobrado no provedor (issue
    #110) — por isso quem cria Pagamento (PagamentoIniciarView) chama
    full_clean() antes de save()."""

    def test_full_clean_aceita_valor_com_duas_casas(self):
        pagamento = Pagamento(
            pedido=PedidoFactory(),
            provedor=PROVEDOR_TESTE,
            valor=Decimal("199.99"),
        )

        pagamento.full_clean()  # não deve levantar

    def test_full_clean_rejeita_valor_com_mais_de_duas_casas(self):
        pagamento = Pagamento(
            pedido=PedidoFactory(),
            provedor=PROVEDOR_TESTE,
            valor=Decimal("199.999"),
        )

        with pytest.raises(ValidationError):
            pagamento.full_clean()


class TestPagamentoProvedor:
    """O provedor de um Pagamento novo precisa estar em GATEWAYS."""

    def test_full_clean_aceita_provedor_registrado(self):
        pagamento = Pagamento(
            pedido=PedidoFactory(), provedor=PROVEDOR_TESTE, valor=Decimal("10.00")
        )

        pagamento.full_clean()  # não deve levantar

    def test_full_clean_rejeita_provedor_nao_registrado(self):
        pagamento = Pagamento(
            pedido=PedidoFactory(), provedor="desconhecido", valor=Decimal("10.00")
        )

        with pytest.raises(ValidationError) as erro:
            pagamento.full_clean()

        assert "provedor" in erro.value.message_dict
