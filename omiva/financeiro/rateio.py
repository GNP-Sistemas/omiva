"""Cálculo do rateio de uma venda, em centavos, sem banco nem gateway.

Regras (decisões da issue #6):

- A taxa da plataforma é percentual + fixa, sobre o preço à vista. As taxas
  do gateway saem de dentro dela.
- No cartão parcelado, os juros seguem a Tabela Price pela taxa mensal do
  painel e são todos da plataforma. Com juros, o comprador paga o preço mais
  os juros. Sem juros (oferecido pelo produtor), o comprador paga o preço à
  vista e os juros saem da parte do produtor: a plataforma recebe o mesmo
  que numa venda com juros.
- A comissão do afiliado (#10) é um percentual do preço à vista menos a
  taxa da plataforma, arredondada para baixo. Nunca paga juros, e o custo
  do "sem juros" fica só com o produtor. Com cupom, o preço é o já com
  desconto: o desconto se divide entre todos na proporção das partes.
- O centavo que sobra dos arredondamentos fica com a plataforma: a parte do
  produtor é arredondada para baixo e a plataforma fica com o resto.
"""

from dataclasses import dataclass
from decimal import ROUND_FLOOR
from decimal import ROUND_HALF_UP
from decimal import Decimal

_UM = Decimal(1)
_CEM = Decimal(100)
_CENTAVOS = Decimal("0.01")


def para_centavos(valor) -> int:
    """Converte um valor monetário em reais para a quantidade inteira de
    centavos que os gateways de pagamento esperam.

    Quantiza para 2 casas com ROUND_HALF_UP antes de multiplicar por 100:
    um `int()` direto sobre `valor * 100` trunca em vez de arredondar
    (`int(Decimal("12.345") * 100) == 1234`, quando o correto são 1235
    centavos), e nada garante que um Decimal calculado em memória (ex.:
    percentual de desconto) já chegue aqui com exatamente 2 casas."""
    return int(Decimal(valor).quantize(_CENTAVOS, rounding=ROUND_HALF_UP) * 100)


def de_centavos(centavos: int) -> Decimal:
    """Centavos de volta para reais, com 2 casas."""
    return (Decimal(centavos) / _CEM).quantize(_CENTAVOS)


class RateioInvalido(Exception):
    """A venda não fecha: a parte do produtor ficaria zerada ou negativa
    (preço baixo demais para as taxas e os juros), ou os dados de entrada
    são inválidos."""


@dataclass(frozen=True)
class Calculo:
    """Resultado de `calcular`, em centavos.

    `total_centavos` é o valor cobrado do comprador e é sempre igual à soma
    das três partes.
    """

    preco_centavos: int
    parcelas: int
    sem_juros: bool
    juros_centavos: int
    total_centavos: int
    taxa_centavos: Decimal
    plataforma_centavos: int
    produtor_centavos: int
    afiliado_centavos: int

    @property
    def valor_parcela_centavos(self) -> int:
        """Valor de cada parcela para o comprador (o resto da divisão fica
        na primeira, como os gateways fazem)."""
        return self.total_centavos // self.parcelas


def juros_price(principal_centavos: int, parcelas: int, juros_mensal: Decimal) -> int:
    """Juros, em centavos, de `principal_centavos` em `parcelas` pela
    Tabela Price a `juros_mensal` % ao mês: parcela fixa arredondada ao
    centavo, vezes o número de parcelas, menos o principal.

    >>> juros_price(10000, 12, Decimal("2.99"))
    2048
    """
    if parcelas <= 1 or juros_mensal <= 0:
        return 0
    taxa = Decimal(juros_mensal) / _CEM
    parcela = Decimal(principal_centavos) * taxa / (_UM - (_UM + taxa) ** -parcelas)
    parcela_centavos = int(parcela.quantize(_UM, rounding=ROUND_HALF_UP))
    return parcela_centavos * parcelas - principal_centavos


def calcular(
    *,
    preco_centavos: int,
    parcelas: int = 1,
    sem_juros: bool = False,
    juros_mensal: Decimal,
    taxa_percentual: Decimal,
    taxa_fixa_centavos: int,
    comissao_afiliado: int = 0,
) -> Calculo:
    """Divide uma venda entre plataforma, produtor e afiliado.
    `comissao_afiliado` é o percentual do afiliado (0 sem afiliado).

    Exemplo (R$ 100 em 12x a 2,99% a.m., taxa de 9,9% + R$ 1,99): com juros
    o comprador paga R$ 120,48, o produtor recebe R$ 88,11 e a plataforma
    R$ 32,37; sem juros o comprador paga R$ 100, o produtor recebe R$ 67,63
    e a plataforma os mesmos R$ 32,37. Com 50% de comissão, à vista: o
    afiliado recebe R$ 44,05 (metade de R$ 100 - R$ 11,89), o produtor
    R$ 44,06 e a plataforma R$ 11,89.

    Raises:
        RateioInvalido: parcelas < 1, valores negativos ou parte do produtor
            zerada ou negativa.
    """
    if parcelas < 1 or preco_centavos <= 0:
        msg = "O preço precisa ser positivo e haver ao menos uma parcela."
        raise RateioInvalido(msg)
    if not 0 <= comissao_afiliado < 100 or taxa_fixa_centavos < 0:
        msg = "A comissão vai de 0 a 99% e a taxa fixa não pode ser negativa."
        raise RateioInvalido(msg)

    juros = juros_price(preco_centavos, parcelas, juros_mensal)
    total = preco_centavos if sem_juros else preco_centavos + juros
    taxa = (
        Decimal(preco_centavos) * Decimal(taxa_percentual) / _CEM + taxa_fixa_centavos
    )
    liquido = Decimal(preco_centavos) - taxa
    afiliado = max(
        0,
        int(
            (liquido * comissao_afiliado / _CEM).to_integral_value(rounding=ROUND_FLOOR)
        ),
    )
    produtor_exato = liquido - afiliado - (juros if sem_juros else 0)
    produtor = int(produtor_exato.to_integral_value(rounding=ROUND_FLOOR))
    if produtor <= 0:
        msg = (
            "O valor da venda não cobre a taxa da plataforma, a comissão e os "
            "juros do parcelamento."
        )
        raise RateioInvalido(msg)

    return Calculo(
        preco_centavos=preco_centavos,
        parcelas=parcelas,
        sem_juros=sem_juros,
        juros_centavos=juros,
        total_centavos=total,
        taxa_centavos=taxa,
        plataforma_centavos=total - produtor - afiliado,
        produtor_centavos=produtor,
        afiliado_centavos=afiliado,
    )


def dividir(centavos: int, partes: int) -> list[int]:
    """Divide `centavos` em `partes` inteiras que somam o total; o resto
    vai para a primeira.

    >>> dividir(1000, 3)
    [334, 333, 333]
    """
    base, resto = divmod(centavos, partes)
    return [base + resto, *([base] * (partes - 1))]


def ratear(valor: int, pesos: list[int], prioridade: list[bool]) -> list[int]:
    """Distribui `valor` na proporção de `pesos` (cada parte arredondada para
    baixo, nunca passando do próprio peso) e soma os centavos que sobram
    primeiro às partes com `prioridade` (a plataforma), depois às outras,
    sempre sem passar do peso. Usado para dividir um estorno entre os
    créditos que ele reverte.

    >>> ratear(100, [70, 30], [False, True])
    [70, 30]
    """
    total = sum(pesos)
    if valor <= 0 or total <= 0:
        return [0] * len(pesos)
    valor = min(valor, total)
    partes = [peso * valor // total for peso in pesos]
    sobra = valor - sum(partes)
    for preferida in (True, False):
        for i, peso in enumerate(pesos):
            if sobra == 0:
                break
            if prioridade[i] is preferida and partes[i] < peso:
                acrescimo = min(sobra, peso - partes[i])
                partes[i] += acrescimo
                sobra -= acrescimo
    return partes
