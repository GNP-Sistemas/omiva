from __future__ import annotations

from decimal import Decimal

import pytest

from omiva.financeiro.rateio import RateioInvalido
from omiva.financeiro.rateio import calcular
from omiva.financeiro.rateio import de_centavos
from omiva.financeiro.rateio import dividir
from omiva.financeiro.rateio import juros_price
from omiva.financeiro.rateio import para_centavos
from omiva.financeiro.rateio import ratear

TAXAS = {
    "juros_mensal": Decimal("2.99"),
    "taxa_percentual": Decimal("9.90"),
    "taxa_fixa_centavos": 199,
}


class TestJurosPrice:
    def test_exemplo_da_issue(self):
        # R$ 100 em 12x a 2,99% a.m.: parcela de R$ 10,04.
        assert juros_price(10000, 12, Decimal("2.99")) == 2048

    @pytest.mark.parametrize(
        ("parcelas", "juros"), [(1, Decimal("2.99")), (12, Decimal("0"))]
    )
    def test_a_vista_ou_sem_taxa_nao_tem_juros(self, parcelas, juros):
        assert juros_price(10000, parcelas, juros) == 0


class TestCalcular:
    def test_a_vista(self):
        calculo = calcular(preco_centavos=10000, **TAXAS)

        assert calculo.total_centavos == 10000
        assert calculo.juros_centavos == 0
        assert calculo.produtor_centavos == 8811
        assert calculo.plataforma_centavos == 1189

    def test_parcelado_com_juros_o_comprador_paga_os_juros(self):
        calculo = calcular(preco_centavos=10000, parcelas=12, **TAXAS)

        assert calculo.total_centavos == 12048
        assert calculo.valor_parcela_centavos == 1004
        assert calculo.produtor_centavos == 8811
        assert calculo.plataforma_centavos == 3237

    def test_parcelado_sem_juros_o_produtor_paga_o_juro_cheio(self):
        """Decisão de 2026-12-04: a plataforma recebe o mesmo que numa
        venda com juros, e o custo sai da parte do produtor."""
        calculo = calcular(preco_centavos=10000, parcelas=12, sem_juros=True, **TAXAS)

        assert calculo.total_centavos == 10000
        assert calculo.produtor_centavos == 6763
        assert calculo.plataforma_centavos == 3237

    def test_comissao_do_afiliado_e_sobre_o_liquido_depois_da_taxa(self):
        """Decisão 3 da #10: 50% de (R$ 100 - R$ 11,89) = R$ 44,055, para
        baixo; o centavo de sobra fica com o produtor."""
        calculo = calcular(preco_centavos=10000, comissao_afiliado=50, **TAXAS)

        assert calculo.afiliado_centavos == 4405
        assert calculo.produtor_centavos == 4406
        assert calculo.plataforma_centavos == 1189

    def test_cupom_divide_o_desconto_na_proporcao_das_partes(self):
        """Decisão 4 da #10: com 10% de cupom (R$ 90), a taxa cai para
        R$ 10,90 e a comissão sai do preço com desconto."""
        calculo = calcular(preco_centavos=9000, comissao_afiliado=50, **TAXAS)

        assert calculo.plataforma_centavos == 1090
        assert calculo.afiliado_centavos == 3955
        assert calculo.produtor_centavos == 3955

    def test_comissao_nao_paga_juros_com_juros(self):
        calculo = calcular(
            preco_centavos=10000, parcelas=12, comissao_afiliado=50, **TAXAS
        )

        assert calculo.afiliado_centavos == 4405
        assert calculo.produtor_centavos == 4406
        assert calculo.plataforma_centavos == 3237

    def test_sem_juros_sai_so_do_produtor(self):
        calculo = calcular(
            preco_centavos=10000,
            parcelas=12,
            sem_juros=True,
            comissao_afiliado=50,
            **TAXAS,
        )

        assert calculo.total_centavos == 10000
        assert calculo.afiliado_centavos == 4405
        assert calculo.produtor_centavos == 2358
        assert calculo.plataforma_centavos == 3237

    def test_comissao_que_zera_o_produtor_e_recusada(self):
        with pytest.raises(RateioInvalido):
            calcular(
                preco_centavos=10000,
                parcelas=12,
                sem_juros=True,
                comissao_afiliado=80,
                **TAXAS,
            )

    def test_o_centavo_de_sobra_fica_com_a_plataforma(self):
        # Taxa exata de R$ 33,33: 9,9% (R$ 3,29967) + R$ 1,99 = R$ 5,28967. O
        # produtor fica com R$ 28,04 (para baixo) e a plataforma com R$ 5,29.
        calculo = calcular(preco_centavos=3333, **TAXAS)

        assert calculo.produtor_centavos == 2804
        assert calculo.plataforma_centavos == 529

    @pytest.mark.parametrize("preco", [500, 999, 1990, 4999, 10000, 123457, 999999])
    @pytest.mark.parametrize("parcelas", [1, 2, 3, 6, 10, 12])
    @pytest.mark.parametrize("sem_juros", [False, True])
    @pytest.mark.parametrize("comissao", [0, 1, 33, 80])
    def test_partes_fecham_no_centavo(self, preco, parcelas, sem_juros, comissao):
        try:
            calculo = calcular(
                preco_centavos=preco,
                parcelas=parcelas,
                sem_juros=sem_juros,
                comissao_afiliado=comissao,
                **TAXAS,
            )
        except RateioInvalido:
            # Só parcelamentos sem juros (pagos pelo produtor) não fecham, e
            # só quando os juros comem a parte dele.
            assert sem_juros
            assert comissao or preco < 2000
            return

        assert (
            calculo.plataforma_centavos
            + calculo.produtor_centavos
            + calculo.afiliado_centavos
            == calculo.total_centavos
        )
        assert calculo.produtor_centavos > 0
        liquido = preco - calculo.taxa_centavos
        assert calculo.afiliado_centavos <= liquido * comissao / 100
        assert calculo.afiliado_centavos > liquido * comissao / 100 - 1
        # A plataforma nunca fica com menos do que a taxa exata.
        juros = calculo.juros_centavos
        assert calculo.plataforma_centavos >= calculo.taxa_centavos + juros - 1
        assert calculo.plataforma_centavos < calculo.taxa_centavos + juros + 1

    def test_valor_que_nao_cobre_as_taxas_e_recusado(self):
        with pytest.raises(RateioInvalido):
            calcular(preco_centavos=200, **TAXAS)

    @pytest.mark.parametrize(
        "erro",
        [
            {"preco_centavos": 0},
            {"preco_centavos": 1000, "parcelas": 0},
            {"preco_centavos": 1000, "comissao_afiliado": -1},
            {"preco_centavos": 1000, "comissao_afiliado": 100},
        ],
    )
    def test_entradas_invalidas_sao_recusadas(self, erro):
        with pytest.raises(RateioInvalido):
            calcular(**{**TAXAS, **erro})


class TestDividirERatear:
    def test_dividir_poe_o_resto_na_primeira(self):
        assert dividir(1000, 3) == [334, 333, 333]
        assert sum(dividir(8811, 12)) == 8811

    def test_ratear_proporcional(self):
        assert ratear(50, [80, 20], [False, True]) == [40, 10]

    def test_ratear_a_sobra_vai_primeiro_para_a_prioridade(self):
        # 33 de [50, 50]: 16 e 16 e sobra 1, que vai para a plataforma.
        assert ratear(33, [50, 50], [False, True]) == [16, 17]

    def test_ratear_nunca_passa_do_peso(self):
        assert ratear(500, [80, 20], [False, True]) == [80, 20]

    def test_ratear_sem_valor(self):
        assert ratear(0, [80, 20], [False, True]) == [0, 0]


def test_conversao_de_centavos_ida_e_volta():
    assert para_centavos(Decimal("12.345")) == 1235
    assert de_centavos(1235) == Decimal("12.35")
