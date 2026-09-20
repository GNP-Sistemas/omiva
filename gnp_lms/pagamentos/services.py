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
from datetime import timedelta
from decimal import ROUND_HALF_UP
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from gnp_lms.pagamentos.gateways import GATEWAYS
from gnp_lms.pagamentos.gateways import ConsultaFalhou
from gnp_lms.pagamentos.gateways import obter_gateway
from gnp_lms.pagamentos.models import Pagamento
from gnp_lms.pagamentos.models import PagamentoEvento
from gnp_lms.vendas.models import PedidoHistorico

logger = logging.getLogger(__name__)

Status = Pagamento.Status

_CENTAVOS = Decimal("0.01")


def para_centavos(valor) -> int:
    """Converte um valor monetário em reais para a quantidade inteira de
    centavos que os gateways de pagamento esperam (ex.: `unit_amount` da
    Stripe).

    Quantiza para 2 casas com ROUND_HALF_UP antes de multiplicar por 100:
    um `int()` direto sobre `valor * 100` trunca em vez de arredondar
    (`int(Decimal("12.345") * 100) == 1234`, quando o correto são 1235
    centavos), e nada garante que um Decimal calculado em memória (ex.:
    percentual de desconto) já chegue aqui com exatamente 2 casas."""
    return int(Decimal(valor).quantize(_CENTAVOS, rounding=ROUND_HALF_UP) * 100)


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


def registrar_id_transacao(pagamento: Pagamento, id_transacao_externo: str) -> bool:
    """Grava `Pagamento.id_transacao_externo` (o PaymentIntent, na Stripe)
    se ainda não conhecido. Uma vez gravado não muda: a transação cobrada
    de um Pagamento é uma só.

    Returns:
        True se gravou; False se veio vazio ou já estava preenchido.
    """
    if not id_transacao_externo or pagamento.id_transacao_externo:
        return False
    pagamento.id_transacao_externo = id_transacao_externo
    pagamento.save(update_fields=["id_transacao_externo"])
    return True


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


# Reconciliação periódica
# ------------------------------------------------------------------------------
# Se o webhook não chega (endpoint fora do ar por mais de 3 dias, segredo
# errado, evento desabilitado no Dashboard, bug), o Pagamento fica PENDENTE
# para sempre e o cliente que pagou não recebe acesso. As funções abaixo
# consultam o provedor ativamente; são chamadas pela task Celery
# (pagamentos.tasks) e pelo management command reconciliar_pagamentos.


def reconciliar_pagamento(pagamento_id: int) -> bool:
    """Consulta o provedor sobre um Pagamento PENDENTE e corrige o status
    pela máquina de estados.

    A linha é travada com `skip_locked=True`: se um webhook estiver
    processando o mesmo Pagamento neste instante, a reconciliação
    simplesmente pula (o webhook vai deixá-lo correto) em vez de esperar.

    Returns:
        True se o status foi corrigido. False se não havia nada a fazer
        (já não é PENDENTE, não tem cobrança no provedor, está travado ou
        o provedor confirmou que continua pendente).

    Raises:
        ConsultaFalhou: o provedor não respondeu; quem chama decide se
            aborta ou segue para o próximo.
    """
    with transaction.atomic():
        pagamento = (
            Pagamento.objects.select_for_update(skip_locked=True)
            .filter(
                pk=pagamento_id, status=Status.PENDENTE, provedor__in=list(GATEWAYS)
            )
            .exclude(id_externo="")
            .first()
        )
        if pagamento is None:
            return False

        gateway = obter_gateway(pagamento.provedor)
        status_consultado = gateway.consultar_status(pagamento)
        if status_consultado == pagamento.status:
            # Nada a corrigir: não gera PagamentoEvento (a cada 10 min isso
            # encheria a tabela para um boleto legitimamente em aberto).
            return False

        if status_consultado == Status.APROVADO:
            # O webhook de checkout.session.completed traria o PaymentIntent;
            # como ele não chegou, buscamos aqui para o estorno pelo app
            # continuar possível. Falhar nesta consulta não impede a
            # aprovação (o command preencher_id_transacao_externo cobre).
            try:
                registrar_id_transacao(
                    pagamento, gateway.consultar_id_transacao(pagamento)
                )
            except ConsultaFalhou:
                logger.warning(
                    "Reconciliação: não foi possível obter o id da transação do pagamento #%s.",
                    pagamento.pk,
                    exc_info=True,
                )

        aplicado = aplicar_status(
            pagamento,
            status_consultado,
            origem=PagamentoEvento.Origem.RECONCILIACAO,
            tipo_evento="reconciliacao",
            payload={"status_consultado": status_consultado},
        )
        if aplicado:
            # WARNING de propósito: se a reconciliação corrige com frequência,
            # o webhook está quebrado e alguém precisa olhar.
            logger.warning(
                "Reconciliação corrigiu o pagamento #%s (%s): PENDENTE -> %s. "
                "Se isso se repete, o webhook do provedor não está chegando.",
                pagamento.pk,
                pagamento.provedor,
                status_consultado,
            )
        return aplicado


def reconciliar_pagamentos_pendentes(
    *, limite: int = 100, minutos: int = 15
) -> dict[str, int]:
    """Reconcilia, do mais antigo para o mais novo, até `limite` Pagamentos
    PENDENTE com cobrança no provedor e sem atualização há mais de
    `minutos` (dá tempo de o webhook normal chegar antes de consultarmos).
    Falha ao consultar uma linha não aborta o lote.
    """
    corte = timezone.now() - timedelta(minutes=minutos)
    ids = list(
        Pagamento.objects.filter(
            status=Status.PENDENTE,
            provedor__in=list(GATEWAYS),
            data_atualizacao__lt=corte,
        )
        .exclude(id_externo="")
        .order_by("data_atualizacao")
        .values_list("pk", flat=True)[:limite]
    )
    resultado = {"verificados": len(ids), "corrigidos": 0, "falhas": 0}
    for pk in ids:
        try:
            if reconciliar_pagamento(pk):
                resultado["corrigidos"] += 1
        except ConsultaFalhou:
            resultado["falhas"] += 1
            logger.warning(
                "Reconciliação: falha ao consultar o pagamento #%s no provedor; seguindo.",
                pk,
                exc_info=True,
            )
    return resultado


def cancelar_pagamentos_sem_cobranca(*, horas: int = 24, limite: int = 100) -> int:
    """Pagamentos PENDENTE que nunca chegaram a ter cobrança no provedor
    (`id_externo` vazio — a criação da cobrança falhou entre o INSERT e o
    save do id, ou o processo caiu) há mais de `horas`: marca CANCELADO.
    Não há nada a consultar no provedor para eles.
    """
    corte = timezone.now() - timedelta(hours=horas)
    ids = list(
        Pagamento.objects.filter(
            status=Status.PENDENTE, id_externo="", data_criacao__lt=corte
        )
        .order_by("data_criacao")
        .values_list("pk", flat=True)[:limite]
    )
    cancelados = 0
    for pk in ids:
        with transaction.atomic():
            pagamento = (
                Pagamento.objects.select_for_update(skip_locked=True)
                .filter(pk=pk, status=Status.PENDENTE, id_externo="")
                .first()
            )
            if pagamento is None:
                continue
            if aplicar_status(
                pagamento,
                Status.CANCELADO,
                origem=PagamentoEvento.Origem.RECONCILIACAO,
                tipo_evento="sem_cobranca",
            ):
                cancelados += 1
    return cancelados


def preencher_ids_transacao(*, limite: int = 100) -> dict[str, int]:
    """Consulta o provedor para preencher `id_transacao_externo` dos
    Pagamentos APROVADO anteriores à existência desse campo (ou cujo webhook
    de aprovação não o trouxe). Sem ele o estorno pelo app não é possível.
    Falha ao consultar uma linha não aborta o lote.
    """
    ids = list(
        Pagamento.objects.filter(
            status=Status.APROVADO,
            provedor__in=list(GATEWAYS),
            id_transacao_externo="",
        )
        .exclude(id_externo="")
        .order_by("pk")
        .values_list("pk", flat=True)[:limite]
    )
    resultado = {"verificados": len(ids), "preenchidos": 0, "falhas": 0}
    for pk in ids:
        with transaction.atomic():
            pagamento = (
                Pagamento.objects.select_for_update(skip_locked=True)
                .filter(pk=pk, id_transacao_externo="")
                .first()
            )
            if pagamento is None:
                continue
            gateway = obter_gateway(pagamento.provedor)
            try:
                id_transacao = gateway.consultar_id_transacao(pagamento)
            except ConsultaFalhou:
                resultado["falhas"] += 1
                logger.warning(
                    "Falha ao consultar o id da transação do pagamento #%s no provedor; seguindo.",
                    pk,
                    exc_info=True,
                )
                continue
            if registrar_id_transacao(pagamento, id_transacao):
                resultado["preenchidos"] += 1
    return resultado


# Estorno pelo app
# ------------------------------------------------------------------------------


class EstornoNaoPermitido(Exception):
    """O Pagamento não está em condição de ser estornado pelo app (não está
    APROVADO, ou a transação no provedor não é conhecida)."""


def solicitar_estorno_total(pagamento_id: int, *, usuario_id: int) -> str:
    """Dispara no provedor o estorno total de um Pagamento APROVADO e
    registra a solicitação em PagamentoEvento ("app.estorno_solicitado").

    Não muda o status do Pagamento: o webhook de estorno do provedor
    (refund.created/refund.updated na Stripe) continua sendo a fonte da
    verdade — é ele que marca ESTORNADO e revoga o acesso, pela máquina de
    estados de `aplicar_status`.

    A linha é travada durante a chamada ao provedor para serializar dois
    operadores disparando ao mesmo tempo e um webhook de estorno chegando
    no meio; a idempotência do estorno em si fica a cargo do gateway.

    Returns:
        O identificador do estorno no provedor.

    Raises:
        EstornoNaoPermitido: o Pagamento não é APROVADO ou não tem
            `id_transacao_externo` (checado sob lock, então vale mesmo que a
            tela do operador estivesse desatualizada).
        EstornoFalhou: o provedor recusou/falhou.
    """
    with transaction.atomic():
        pagamento = Pagamento.objects.select_for_update().get(pk=pagamento_id)
        if not pagamento.pode_ser_estornado:
            msg = (
                f"Pagamento #{pagamento.pk} não pode ser estornado: "
                f"status {pagamento.get_status_display()!r}"
                + (
                    ""
                    if pagamento.id_transacao_externo
                    else ", transação no provedor desconhecida"
                )
                + "."
            )
            raise EstornoNaoPermitido(msg)

        gateway = obter_gateway(pagamento.provedor)
        refund_id = gateway.estornar(pagamento)

        PagamentoEvento.objects.create(
            pagamento=pagamento,
            origem=PagamentoEvento.Origem.ADMIN,
            tipo_evento="app.estorno_solicitado",
            payload={"refund_id": refund_id, "usuario_id": usuario_id},
        )
        logger.info(
            "Pagamento #%s: estorno total solicitado ao provedor (refund=%s, usuario=%s).",
            pagamento.pk,
            refund_id,
            usuario_id,
        )
        return refund_id
