"""Regras de negócio do app pagamentos que precisam ser compartilhadas por
mais de um ponto de entrada (webhook, reconciliação periódica, estorno pelo
app, cancelamento no checkout).

A peça central é `aplicar_status`: a única função que deve mudar o status
de um Pagamento depois de criado. Ela concentra a tabela de transições
permitidas e os efeitos colaterais (histórico do pedido, concessão/revogação
de acesso), para que nenhum caminho consiga, por exemplo, voltar um
pagamento ESTORNADO para APROVADO e liberar o conteúdo de novo.
"""

import logging

from gnp_lms.pagamentos.models import Pagamento
from gnp_lms.pagamentos.models import PagamentoEvento
from gnp_lms.vendas.models import PedidoHistorico

logger = logging.getLogger(__name__)

Status = Pagamento.Status

# Transições permitidas: status atual -> conjunto de status de destino.
# RECUSADO, CANCELADO e ESTORNADO são terminais: nada os tira de lá. Uma nova
# tentativa de pagamento é sempre um Pagamento novo, nunca a reabertura de um
# antigo.
TRANSICOES: dict[str, frozenset[str]] = {
    Status.PENDENTE: frozenset({Status.APROVADO, Status.RECUSADO, Status.CANCELADO}),
    Status.APROVADO: frozenset({Status.ESTORNADO, Status.EM_DISPUTA}),
    Status.EM_DISPUTA: frozenset({Status.APROVADO, Status.ESTORNADO}),
    Status.RECUSADO: frozenset(),
    Status.CANCELADO: frozenset(),
    Status.ESTORNADO: frozenset(),
}

# Como cada status de Pagamento aparece no histórico do Pedido
# (PedidoHistorico.status_novo). Status que não mudam a situação do pedido
# (recusado/cancelado: o pedido continua "criado" e pode ser pago de novo)
# não geram entrada no histórico.
_STATUS_PEDIDO = {
    Status.APROVADO: "pago",
    Status.EM_DISPUTA: "em_disputa",
    Status.ESTORNADO: "estornado",
}


def transicao_permitida(status_atual: str, novo_status: str) -> bool:
    return novo_status in TRANSICOES.get(status_atual, frozenset())


def aplicar_status(
    pagamento: Pagamento,
    novo_status: str,
    *,
    origem: str,
    tipo_evento: str = "",
    payload: dict | None = None,
    id_evento_externo: str = "",
) -> bool:
    """Registra o evento e, se a transição for permitida, muda o status do
    Pagamento aplicando os efeitos colaterais correspondentes.

    Deve ser chamada com o Pagamento já travado (`select_for_update`) dentro
    de `transaction.atomic()`: o webhook, a reconciliação e o estorno podem
    disparar quase ao mesmo tempo para a mesma linha.

    O PagamentoEvento é gravado sempre, inclusive quando a transição é
    recusada ou o status é o mesmo: ele é a trilha de auditoria do que o
    provedor mandou, independente do que fizemos com isso.

    Returns:
        True se o status foi alterado; False se era o mesmo status (no-op)
        ou se a transição não é permitida (logada em WARNING).
    """
    PagamentoEvento.objects.create(
        pagamento=pagamento,
        origem=origem,
        tipo_evento=tipo_evento or origem,
        payload=payload if payload is not None else {},
        id_evento_externo=id_evento_externo,
    )

    status_anterior = pagamento.status
    if novo_status == status_anterior:
        return False

    if not transicao_permitida(status_anterior, novo_status):
        logger.warning(
            "Transição de status ignorada para o pagamento #%s: %s -> %s (origem=%s, evento=%s).",
            pagamento.pk,
            status_anterior,
            novo_status,
            origem,
            tipo_evento,
        )
        return False

    pagamento.status = novo_status
    pagamento.save(update_fields=["status", "data_atualizacao"])
    logger.info(
        "Pagamento #%s: %s -> %s (origem=%s, evento=%s).",
        pagamento.pk,
        status_anterior,
        novo_status,
        origem,
        tipo_evento,
    )

    status_pedido_novo = _STATUS_PEDIDO.get(novo_status)
    if status_pedido_novo is not None:
        PedidoHistorico.objects.create(
            pedido=pagamento.pedido,
            status_anterior=_STATUS_PEDIDO.get(status_anterior, ""),
            status_novo=status_pedido_novo,
        )

    if novo_status == Status.APROVADO:
        # Idempotente: também cobre EM_DISPUTA -> APROVADO (disputa ganha),
        # caso em que o acesso nunca chegou a ser revogado.
        pagamento.pedido.conceder_acesso()
    elif novo_status == Status.ESTORNADO:
        pagamento.pedido.revogar_acesso()

    return True
