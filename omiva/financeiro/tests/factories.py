from __future__ import annotations

import factory
from factory.django import DjangoModelFactory

from omiva.financeiro.models import ContaRecebimento
from omiva.pagamentos.gateways import SituacaoRecebedor


class ContaRecebimentoFactory(DjangoModelFactory[ContaRecebimento]):
    usuario = factory.SubFactory("omiva.usuarios.tests.factories.UsuarioFactory")
    provedor = "falso"
    id_externo = factory.LazyAttribute(lambda conta: f"rec_falso_{conta.usuario.pk}")
    situacao = SituacaoRecebedor.ATIVA

    class Meta:
        model = ContaRecebimento


def vender(
    produto,
    *,
    afiliacao=None,
    preco="100.00",
    parcelas=1,
    meio="pix",
    aprovado_em=None,
    **pedido,
):
    """Venda aprovada de `produto` como o checkout e o webhook fariam:
    pedido, rateio (com o afiliado de `afiliacao`) e créditos no
    livro-razão. `aprovado_em` fixa a data da aprovação."""
    from decimal import Decimal

    from django.db import transaction

    from omiva.financeiro import services
    from omiva.financeiro.rateio import de_centavos
    from omiva.pagamentos.models import Pagamento
    from omiva.pagamentos.models import PagamentoEvento
    from omiva.pagamentos.services import aplicar_status
    from omiva.pagamentos.tests.factories import PagamentoFactory
    from omiva.vendas.tests.factories import PedidoComItemFactory

    if afiliacao is not None:
        pedido.setdefault("afiliacao", afiliacao)
        pedido.setdefault("comissao_afiliado", produto.comissao_afiliado)
    pedido = PedidoComItemFactory(preco=Decimal(preco), item=produto, **pedido)
    calculo = services.calcular_para_pedido(pedido, parcelas=parcelas)
    pagamento = PagamentoFactory(
        pedido=pedido,
        valor=de_centavos(calculo.total_centavos),
        meio=meio,
        parcelas=parcelas,
        rateio=False,
    )
    services.registrar_rateio(
        pagamento,
        calculo,
        services.produtor_do_pedido(pedido),
        afiliado=afiliacao.usuario if afiliacao is not None else None,
    )
    if aprovado_em is not None:
        pagamento.registrar_aprovacao(agora=aprovado_em)
    with transaction.atomic():
        pagamento = Pagamento.objects.select_for_update().get(pk=pagamento.pk)
        aplicar_status(
            pagamento, Pagamento.Status.APROVADO, origem=PagamentoEvento.Origem.WEBHOOK
        )
    pagamento.refresh_from_db()
    return pagamento
