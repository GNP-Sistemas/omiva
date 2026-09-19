"""Matriz de testes de `para_centavos` (issue #110).

Não usa o banco: `para_centavos` é uma função pura, e o ponto do teste é
justamente isolar a conversão de qualquer outra peça (Pedido, Promocao,
Cupom) que já quantiza seus próprios valores antes de chegar aqui.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP
from decimal import Decimal

import pytest

from gnp_lms.pagamentos.services import para_centavos


class TestParaCentavosValoresJaQuantizados:
    """Caminho feliz: valor lido do banco (DecimalField(decimal_places=2)),
    já com exatamente 2 casas — deve só multiplicar por 100."""

    @pytest.mark.parametrize(
        ("valor", "centavos_esperados"),
        [
            (Decimal("12.34"), 1234),
            (Decimal("0.01"), 1),
            (Decimal("0.00"), 0),
            (Decimal("199.90"), 19990),
            (Decimal("1000.00"), 100000),
        ],
    )
    def test_valor_com_duas_casas(self, valor, centavos_esperados):
        assert para_centavos(valor) == centavos_esperados
        # Para um valor já quantizado, bate com round() e com o truncamento
        # do int() antigo — a diferença só aparece nos casos "sujos" abaixo.
        assert para_centavos(valor) == round(valor * 100)


class TestParaCentavosValoresNaoQuantizadosEmMemoria:
    """O caminho de risco descrito na issue: um Decimal resultante de
    multiplicação/divisão (ex.: percentual de desconto) que, antes de ser
    quantizado, carrega mais de 2 casas decimais. Um `int(valor * 100)` cru
    trunca; `para_centavos` precisa arredondar (ROUND_HALF_UP)."""

    @pytest.mark.parametrize(
        ("valor", "centavos_esperados", "centavos_truncados_pelo_int_antigo"),
        [
            # 33% sobre 9,99: desconto de Decimal("9.99") * 33 / 100 = 3.2967
            (Decimal("9.99") * Decimal("33") / Decimal("100"), 330, 329),
            # 15% sobre 0,10: 0.10 * 15 / 100 = 0.015 (empate: HALF_UP sobe)
            (Decimal("0.10") * Decimal("15") / Decimal("100"), 2, 1),
            # 12,5% sobre 199,90: 199.90 * 12.5 / 100 = 24.9875
            (Decimal("199.90") * Decimal("12.5") / Decimal("100"), 2499, 2498),
            # valor terminando em ,005: garante ROUND_HALF_UP, não truncamento
            (Decimal("10.005"), 1001, 1000),
            (Decimal("0.005"), 1, 0),
            # dízima "comum": 3 casas por arredondamento de ponto flutuante
            (Decimal("12.345"), 1235, 1234),
        ],
    )
    def test_arredonda_em_vez_de_truncar(
        self, valor, centavos_esperados, centavos_truncados_pelo_int_antigo
    ):
        assert para_centavos(valor) == centavos_esperados
        # Documenta o bug que a issue #110 corrige: int(valor * 100) sozinho
        # truncava para este valor errado.
        assert int(valor * 100) == centavos_truncados_pelo_int_antigo
        assert para_centavos(valor) != int(valor * 100)


class TestParaCentavosTiposDeEntrada:
    def test_aceita_string(self):
        assert para_centavos("12.34") == 1234

    def test_aceita_int(self):
        assert para_centavos(100) == 10000


class TestParaCentavosCupomEPromocaoEmpilhados:
    """Cupom fixo aplicado sobre um subtotal que já tem desconto percentual
    de promoção — a soma dos dois arredondamentos não pode gerar um
    unit_amount diferente do preço final mostrado ao usuário."""

    def test_subtotal_com_desconto_percentual_e_cupom_fixo(self):
        subtotal = Decimal("199.90")
        desconto_promocao = (subtotal * Decimal("12.5") / Decimal("100")).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        preco_com_promocao = subtotal - desconto_promocao
        desconto_cupom = Decimal("10.00")
        preco_final = max(preco_com_promocao - desconto_cupom, Decimal("0.00"))

        assert preco_final == Decimal("164.91")
        assert para_centavos(preco_final) == 16491
