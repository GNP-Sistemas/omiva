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
    """Pagamento à vista com o rateio calculado pelas taxas do painel. O
    produtor do rateio é o dono do primeiro item do pedido (ou um produtor
    novo, se o pedido não tem itens). `rateio=False` cria sem rateio."""

    pedido = factory.SubFactory(PedidoFactory)
    provedor = PROVEDOR_TESTE
    status = Pagamento.Status.PENDENTE
    valor = Decimal("100.00")
    id_externo = factory.Sequence(lambda n: f"cs_test_{n}")

    class Meta:
        model = Pagamento
        skip_postgeneration_save = True

    @factory.post_generation
    def rateio(self, create, extracted, **kwargs):
        if not create or extracted is False:
            return
        criar_rateio(self)


def criar_rateio(pagamento, *, parcelas: int = 1):
    """Rateio de `pagamento` como o checkout gravaria. Valores baixos demais
    para as taxas ficam todos com a plataforma (só acontece em teste)."""
    from omiva.financeiro.rateio import Calculo
    from omiva.financeiro.rateio import RateioInvalido
    from omiva.financeiro.services import calcular_para_pedido
    from omiva.financeiro.services import registrar_rateio
    from omiva.usuarios.tests.factories import ProdutorFactory

    item = pagamento.pedido.itens.select_related("produto__produtor").first()
    produtor = item.produto.produtor.usuario if item else ProdutorFactory().usuario
    total = para_centavos(pagamento.valor)
    pedido = pagamento.pedido
    preco_original = pedido.preco
    pedido.preco = pagamento.valor
    try:
        calculo = calcular_para_pedido(pedido, parcelas=parcelas)
    except RateioInvalido:
        calculo = Calculo(
            preco_centavos=total,
            parcelas=parcelas,
            sem_juros=False,
            juros_centavos=0,
            total_centavos=total,
            taxa_centavos=Decimal(total),
            plataforma_centavos=total,
            produtor_centavos=0,
            afiliado_centavos=0,
        )
    finally:
        pedido.preco = preco_original
    return registrar_rateio(pagamento, calculo, produtor)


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
