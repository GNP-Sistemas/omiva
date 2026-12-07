"""Regras de negócio do app pagamentos que precisam ser compartilhadas por
mais de um ponto de entrada (webhook, reconciliação periódica, estorno pelo
app, cancelamento no checkout).

A peça central é `aplicar_status`: a única função que deve mudar o status
de um Pagamento depois de criado. Ela concentra a tabela de transições
permitidas e os efeitos colaterais (histórico do pedido, conta de quem comprou
sem login, concessão/revogação de acesso, e-mail de pagamento confirmado, lançamentos no livro-razão do app
`financeiro`), para que nenhum caminho consiga,
por exemplo, voltar um pagamento ESTORNADO (ou CHARGEBACK) para APROVADO e
liberar o conteúdo de novo.
"""

import logging
from datetime import timedelta

from django.conf import settings
from django.core.mail import mail_admins
from django.db import transaction
from django.db.models import Exists
from django.db.models import OuterRef
from django.utils import timezone

from omiva.core.emails import agendar_email
from omiva.core.models import ConfiguracaoVendas
from omiva.financeiro import services as financeiro
from omiva.financeiro.rateio import para_centavos
from omiva.pagamentos.gateways import GATEWAYS
from omiva.pagamentos.gateways import Assunto
from omiva.pagamentos.gateways import Comprador
from omiva.pagamentos.gateways import ConsultaFalhou
from omiva.pagamentos.gateways import EventoWebhook
from omiva.pagamentos.gateways import PagamentoGateway
from omiva.pagamentos.gateways import SituacaoCobranca
from omiva.pagamentos.gateways import ValorCobrado
from omiva.pagamentos.gateways import obter_gateway
from omiva.pagamentos.models import Pagamento
from omiva.pagamentos.models import PagamentoEvento
from omiva.pagamentos.models import Reembolso
from omiva.vendas.compradores import vincular_conta
from omiva.vendas.models import Pedido
from omiva.vendas.models import PedidoHistorico

logger = logging.getLogger(__name__)

Status = Pagamento.Status

# Moeda de toda cobrança do app (código ISO em minúsculas).
MOEDA = "brl"

# Chave do metadata que identifica o ambiente que criou a cobrança/estorno
# (issue #201). O valor é o mesmo prefixo das idempotency keys
# (`PAGAMENTOS_IDEMPOTENCY_PREFIX`), que já distingue os ambientes.
CHAVE_AMBIENTE = "ambiente"


def metadata_da_cobranca(pagamento: Pagamento) -> dict[str, str]:
    """Metadata enviado ao provedor em toda cobrança/estorno de `pagamento`:
    é por ele que os eventos de estorno/disputa chegam ao Pagamento (ver
    `conferir_transacao`) e que a aprovação é conferida
    (`conferir_aprovacao`)."""
    return {
        "pagamento_id": str(pagamento.pk),
        "pedido_id": str(pagamento.pedido_id),
        CHAVE_AMBIENTE: settings.PAGAMENTOS_IDEMPOTENCY_PREFIX,
    }


def comprador_do_pedido(pedido: Pedido) -> Comprador:
    """Os dados do comprador gravados no checkout, no formato do gateway."""
    return Comprador(
        nome=pedido.comprador_nome,
        email=pedido.comprador_email,
        documento=pedido.comprador_cpf,
        telefone=pedido.comprador_telefone,
    )


def de_outro_ambiente(metadata: dict) -> bool:
    """True se o metadata foi gravado por outro ambiente que usa a mesma
    conta do provedor. Sem a chave (cobranças anteriores à
    issue #201) não há como saber: não é tratado como de outro ambiente."""
    ambiente = metadata.get(CHAVE_AMBIENTE)
    return ambiente is not None and ambiente != settings.PAGAMENTOS_IDEMPOTENCY_PREFIX


def conferir_aprovacao(
    pagamento: Pagamento, novo_status: str, cobrado: ValorCobrado | None
) -> str:
    """Confere, antes de aprovar um Pagamento PENDENTE, se o que o provedor
    diz ter cobrado é esta cobrança: valor, moeda e metadata (`pagamento_id`,
    `pedido_id` e o ambiente, enviados em `criar_cobranca`). O valor é definido
    server-side, então uma divergência só aparece por bug nosso (sessão de
    outro pedido, conversão de centavos, metadata trocado) — e aprovar nesse
    caso liberaria acesso por um valor que não foi pago.

    Só a aprovação que vem da cobrança é conferida — a inicial
    (PENDENTE -> APROVADO) e a reabertura de um CANCELADO (ver
    `aplicar_status`): as demais transições para APROVADO (ex.: disputa
    ganha) não trazem a cobrança.

    Returns:
        `novo_status`, ou o status atual do Pagamento se houver divergência
        (logada em ERROR a cada vez que for detectada: o cliente pagou e
        está sem acesso até alguém resolver manualmente).
    """
    if novo_status != Status.APROVADO or pagamento.status not in (
        Status.PENDENTE,
        Status.CANCELADO,
    ):
        return novo_status

    if cobrado is None:
        divergencias = ["o provedor não informou o que foi cobrado"]
    else:
        comparacoes = {
            "valor em centavos": (para_centavos(pagamento.valor), cobrado.centavos),
            "moeda": (MOEDA, cobrado.moeda),
            "pagamento_id": (str(pagamento.pk), cobrado.metadata.get("pagamento_id")),
            "pedido_id": (str(pagamento.pedido_id), cobrado.metadata.get("pedido_id")),
        }
        if CHAVE_AMBIENTE in cobrado.metadata:
            # Cobranças anteriores à issue #201 não têm a chave.
            comparacoes["ambiente"] = (
                settings.PAGAMENTOS_IDEMPOTENCY_PREFIX,
                cobrado.metadata[CHAVE_AMBIENTE],
            )
        divergencias = [
            f"{campo}: esperado {valor_esperado!r}, recebido {recebido!r}"
            for campo, (valor_esperado, recebido) in comparacoes.items()
            if recebido != valor_esperado
        ]

    if not divergencias:
        return novo_status

    logger.error(
        "Pagamento #%s NÃO aprovado: cobrança no provedor diverge do pagamento (%s). "
        "O cliente pode ter pago; verifique no provedor e resolva manualmente.",
        pagamento.pk,
        "; ".join(divergencias),
    )
    return pagamento.status


def chave_idempotencia(pagamento: Pagamento, operacao: str) -> str:
    """Monta a idempotency key enviada ao gateway de pagamento para uma
    operação de escrita sobre `pagamento` (ex.: "cobranca",
    "refund-total") — ver issue #118.

    O prefixo de `PAGAMENTOS_IDEMPOTENCY_PREFIX` isola os ambientes: sem
    ele, dois ambientes apontando para a mesma conta do provedor fariam o
    pk 42 de um colidir com o pk 42 do outro nas mesmas chaves.
    """
    return (
        f"{settings.PAGAMENTOS_IDEMPOTENCY_PREFIX}-pagamento-{pagamento.pk}-{operacao}"
    )


# Transições permitidas: status atual -> conjunto de status de destino.
# RECUSADO, CANCELADO, ESTORNADO e CHARGEBACK são terminais: nada os tira de
# lá. Uma nova tentativa de pagamento é sempre um Pagamento novo, nunca a
# reabertura de um antigo.
#
# ESTORNADO é só o estorno feito pelo lojista; a disputa perdida
# (chargeback) é CHARGEBACK — ver issue #165. Uma cobrança em disputa não
# pode ser estornada no provedor, por isso EM_DISPUTA não vai para ESTORNADO.
# APROVADO -> CHARGEBACK é permitido porque o evento de abertura da disputa
# pode se perder ou chegar depois do de encerramento (os provedores não
# garantem ordem), e a reconciliação pode encontrar a disputa já perdida.
#
# A única exceção é REABERTURAS, abaixo.
TRANSICOES: dict[str, frozenset[str]] = {
    Status.PENDENTE: frozenset({Status.APROVADO, Status.RECUSADO, Status.CANCELADO}),
    Status.APROVADO: frozenset(
        {Status.ESTORNADO, Status.EM_DISPUTA, Status.CHARGEBACK}
    ),
    Status.EM_DISPUTA: frozenset({Status.APROVADO, Status.CHARGEBACK}),
    Status.RECUSADO: frozenset(),
    Status.CANCELADO: frozenset(),
    Status.ESTORNADO: frozenset(),
    Status.CHARGEBACK: frozenset(),
}

# Transições fora da tabela acima, aceitas só quando o novo status vem do
# próprio provedor (webhook ou reconciliação), nunca de uma ação do app.
#
# CANCELADO -> APROVADO: o CANCELADO de um Pagamento com cobrança é uma
# decisão nossa (ex.: "Pagar agora" achou a cobrança encerrada), e o
# provedor não deveria aprovar uma cobrança que ele mesmo expirou. Se uma aprovação chega
# mesmo assim, o cliente pagou: o acesso é concedido e a equipe é avisada
# por e-mail, porque provavelmente há outra cobrança paga no mesmo pedido
# para estornar (issue #197).
REABERTURAS: dict[tuple[str, str], frozenset[str]] = {
    (Status.CANCELADO, Status.APROVADO): frozenset(
        {PagamentoEvento.Origem.WEBHOOK, PagamentoEvento.Origem.RECONCILIACAO}
    ),
}

# Como cada status de Pagamento aparece no histórico do Pedido
# (PedidoHistorico.status_novo). Status que não mudam a situação do pedido
# (recusado/cancelado: o pedido continua "criado" e pode ser pago de novo)
# não geram entrada no histórico.
_STATUS_PEDIDO = {
    Status.APROVADO: "pago",
    Status.EM_DISPUTA: "em_disputa",
    Status.ESTORNADO: "estornado",
    Status.CHARGEBACK: "contestado",
}


def transicao_permitida(
    status_atual: str, novo_status: str, *, origem: str = ""
) -> bool:
    return novo_status in TRANSICOES.get(status_atual, frozenset()) or (
        origem in REABERTURAS.get((status_atual, novo_status), frozenset())
    )


def registrar_id_transacao(pagamento: Pagamento, id_transacao_externo: str) -> bool:
    """Grava `Pagamento.id_transacao_externo` se ainda não conhecido. Uma vez gravado não muda: a transação cobrada
    de um Pagamento é uma só.

    Returns:
        True se gravou; False se veio vazio ou já estava preenchido.
    """
    if not id_transacao_externo or pagamento.id_transacao_externo:
        return False
    pagamento.id_transacao_externo = id_transacao_externo
    pagamento.save(update_fields=["id_transacao_externo"])
    return True


def conferir_transacao(
    gateway: PagamentoGateway, pagamento: Pagamento, evento: EventoWebhook
) -> bool:
    """Confere, antes de aplicar um evento localizado por `pagamento_id`
    (estorno/disputa, cujo vínculo vem só do metadata), se a transação do
    evento é a deste Pagamento (issue #201). Sem isso, o metadata
    `pagamento_id=42` de outro ambiente ou sistema na mesma conta do provedor
    estornaria o Pagamento #42 daqui, de outro cliente.

    Sem `id_transacao_externo` gravado (pagamento antigo, ou webhook de
    checkout ainda não processado), consulta a cobrança deste próprio
    Pagamento no provedor e grava a transação antes de comparar. Eventos
    localizados por `id_externo` (checkout) já são da cobrança certa e
    passam direto.

    Returns:
        True se o evento pode ser aplicado; False (logado em WARNING) se a
        transação diverge ou não pôde ser determinada.

    Raises:
        ConsultaFalhou: a consulta ao provedor falhou — quem chama decide
            se reentrega (webhook) ou tenta na próxima execução.
    """
    if evento.pagamento_id is None:
        return True
    if not pagamento.id_transacao_externo:
        registrar_id_transacao(pagamento, gateway.consultar_id_transacao(pagamento))
    if (
        evento.id_transacao_externo
        and evento.id_transacao_externo == pagamento.id_transacao_externo
    ):
        return True
    logger.warning(
        "Evento %s (%s) ignorado: a transação do evento (%r) não é a do pagamento #%s (%r).",
        evento.id_evento_externo,
        evento.tipo_evento,
        evento.id_transacao_externo,
        pagamento.pk,
        pagamento.id_transacao_externo,
    )
    return False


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

    if not transicao_permitida(status_anterior, novo_status, origem=origem):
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
        pedido = pagamento.pedido
        if pedido.cancelado_em is not None:
            # Não deveria acontecer: o pedido só é cancelado sem cobrança
            # aberta (ver cancelar_pedidos_vencidos). Se o cliente pagou
            # mesmo assim, o pagamento vale e o pedido deixa de estar
            # cancelado.
            logger.error(
                "Pagamento #%s aprovado para o pedido #%s, cancelado em %s por "
                "vencer o prazo de pagamento. O pedido foi reaberto como pago; "
                "confira a cobrança no provedor.",
                pagamento.pk,
                pedido.pk,
                pedido.cancelado_em,
            )
            pedido.cancelado_em = None
            pedido.save(update_fields=["cancelado_em", "data_atualizacao"])
        # Compra sem login: a conta (nova ou a do e-mail) só agora é ligada.
        vincular_conta(pedido)
        # Idempotente: também cobre EM_DISPUTA -> APROVADO (disputa ganha),
        # caso em que o acesso nunca chegou a ser revogado.
        pedido.conceder_acesso()
        if status_anterior == Status.CANCELADO:
            _alertar_aprovacao_de_cancelado(pagamento, origem, tipo_evento)
        # Só na transição: reentregas e reconsultas de um pagamento já
        # aprovado caem no "mesmo status" acima. A disputa ganha
        # (EM_DISPUTA -> APROVADO) não avisa de novo nem credita de novo: o
        # cliente já recebeu e a venda já está no livro-razão.
        if status_anterior in (Status.PENDENTE, Status.CANCELADO):
            financeiro.lancar_venda(pagamento, obter_gateway(pagamento.provedor))
            # Import tardio: pagamentos.tasks importa este módulo.
            from omiva.afiliados.tasks import enviar_email_comissao
            from omiva.pagamentos.tasks import enviar_email_pagamento_confirmado

            agendar_email(enviar_email_pagamento_confirmado, pagamento.pk)
            if pagamento.pedido.afiliacao_id:
                agendar_email(enviar_email_comissao, pagamento.pk)
    elif novo_status == Status.ESTORNADO:
        financeiro.registrar_estorno_total(pagamento)
        pagamento.pedido.revogar_acesso()
        from omiva.pagamentos.tasks import enviar_email_reembolso_concluido
        from omiva.pagamentos.tasks import enviar_email_venda_reembolsada

        agendar_email(enviar_email_reembolso_concluido, pagamento.pk)
        agendar_email(enviar_email_venda_reembolsada, pagamento.pk)
    elif novo_status == Status.EM_DISPUTA:
        from omiva.pagamentos.tasks import enviar_email_contestacao

        agendar_email(enviar_email_contestacao, pagamento.pk, novo_status)
    elif novo_status == Status.CHARGEBACK:
        financeiro.lancar_chargeback(pagamento)
        pagamento.pedido.revogar_acesso()
        from omiva.pagamentos.tasks import enviar_email_contestacao

        agendar_email(enviar_email_contestacao, pagamento.pk, novo_status)

    return True


def _alertar_aprovacao_de_cancelado(
    pagamento: Pagamento, origem: str, tipo_evento: str
) -> None:
    """Avisa a equipe (ADMINS) que um Pagamento CANCELADO foi reaberto como
    APROVADO (ver REABERTURAS): o cliente já tem acesso, mas alguém precisa
    conferir no provedor se ele pagou duas vezes e estornar a cobrança extra.

    O e-mail sai explicitamente por `mail_admins`, depois do commit (só avisa
    do que foi gravado). O log fica em WARNING de propósito: em produção um
    ERROR de `omiva.pagamentos` já vira e-mail para ADMINS pelo LOGGING, e
    a equipe receberia o mesmo alerta duas vezes.
    """
    pedido = pagamento.pedido
    linhas = [
        f"- Pagamento #{p.pk}: {p.get_status_display()}, R$ {p.valor}, "
        f"cobrança {p.id_externo or '-'}, transação {p.id_transacao_externo or '-'}"
        for p in pedido.pagamentos.order_by("pk")
    ]
    assunto = (
        f"Pagamento #{pagamento.pk} aprovado depois de cancelado "
        f"(pedido #{pedido.pk}): confira cobrança em dobro"
    )
    mensagem = "\n".join(
        [
            f"O pagamento #{pagamento.pk} do pedido #{pedido.pk} "
            f"({pedido.usuario.email}) estava CANCELADO e o provedor confirmou "
            f"a cobrança (origem={origem}, evento={tipo_evento}).",
            "O pagamento foi reaberto como APROVADO e o acesso foi concedido.",
            "",
            "Confira no provedor se o cliente pagou mais de uma vez este pedido "
            "e, se sim, estorne a cobrança extra. Pagamentos do pedido:",
            *linhas,
        ]
    )
    logger.warning("%s\n%s", assunto, mensagem)

    def _enviar():
        try:
            mail_admins(assunto, mensagem)
        except Exception:
            # O pagamento já foi gravado: uma falha de SMTP não pode virar
            # 500 no webhook (a reentrega cairia na deduplicação e o alerta
            # se perderia do mesmo jeito). Fica no log para alguém ver.
            logger.exception(
                "Falha ao enviar o alerta de aprovação do pagamento cancelado #%s.",
                pagamento.pk,
            )

    transaction.on_commit(_enviar)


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

        status_anterior = pagamento.status
        sincronizar_cobranca(
            pagamento,
            obter_gateway(pagamento.provedor),
            origem=PagamentoEvento.Origem.RECONCILIACAO,
            tipo_evento="reconciliacao",
        )
        aplicado = pagamento.status != status_anterior
        if aplicado:
            # WARNING de propósito: se a reconciliação corrige com frequência,
            # o webhook está quebrado e alguém precisa olhar.
            logger.warning(
                "Reconciliação corrigiu o pagamento #%s (%s): PENDENTE -> %s. "
                "Se isso se repete, o webhook do provedor não está chegando.",
                pagamento.pk,
                pagamento.provedor,
                pagamento.status,
            )
        return aplicado


def sincronizar_cobranca(
    pagamento: Pagamento,
    gateway: PagamentoGateway,
    *,
    origem: str,
    tipo_evento: str,
) -> SituacaoCobranca:
    """Consulta no provedor a cobrança de um Pagamento PENDENTE e aplica o
    status consultado pela máquina de estados: aprova uma cobrança paga
    (com a conferência de `conferir_aprovacao`) e cancela uma expirada.

    Mesmo critério da reconciliação periódica, usado também com o cliente
    presente (página do pedido, "Pagar agora" com a sessão já concluída),
    para não depender só do webhook, que pode atrasar. Aprovar duas vezes é inofensivo: `aplicar_status` é no-op no
    mesmo status e `conceder_acesso` é idempotente.

    Deve ser chamada com o Pagamento travado (`select_for_update`) dentro de
    `transaction.atomic()`. Não grava PagamentoEvento quando o status não
    muda (um boleto em aberto seria consultado a cada visita à página).

    Returns:
        A situação consultada; `situacao.concluida` com o Pagamento ainda
        PENDENTE é um pagamento em processamento (boleto/pix aguardando
        compensação, ou valor divergente aguardando alguém resolver).

    Raises:
        ConsultaFalhou: o provedor não respondeu.
    """
    situacao = gateway.consultar_status(pagamento)
    status_consultado = conferir_aprovacao(pagamento, situacao.status, situacao.cobrado)
    if status_consultado == pagamento.status:
        return situacao

    if status_consultado == Status.APROVADO:
        # O webhook de aprovação traria o id da transação; como ele não
        # chegou, buscamos aqui para o estorno pelo app continuar possível. Falhar nesta consulta não impede a
        # aprovação (o command preencher_id_transacao_externo cobre).
        try:
            registrar_id_transacao(pagamento, gateway.consultar_id_transacao(pagamento))
        except ConsultaFalhou:
            logger.warning(
                "Não foi possível obter o id da transação do pagamento #%s (origem=%s).",
                pagamento.pk,
                origem,
                exc_info=True,
            )

    aplicar_status(
        pagamento,
        status_consultado,
        origem=origem,
        tipo_evento=tipo_evento,
        payload={"status_consultado": status_consultado},
    )
    return situacao


def sincronizar_cobrancas_do_pedido(pedido: Pedido) -> bool:
    """Sincroniza com o provedor (`sincronizar_cobranca`) cada Pagamento
    PENDENTE com cobrança do pedido, para a página do pedido mostrar a
    situação real com o cliente presente: aprova o que já foi pago, cancela
    o que expirou e identifica o pagamento em processamento.

    As linhas são travadas com `skip_locked=True`: um webhook ou "Pagar
    agora" processando o mesmo Pagamento vence, e a página só mostra o que
    já está no banco. Falha do provedor também não derruba a página — o
    "Pagar agora" refaz a consulta e nunca cancela uma cobrança concluída.

    Returns:
        True se algum Pagamento continua PENDENTE com a cobrança concluída
        no provedor (pagamento em processamento: não oferecer "Pagar agora").
    """
    em_processamento = False
    pendentes = (
        Pagamento.objects.select_for_update(skip_locked=True)
        .filter(pedido=pedido, status=Status.PENDENTE, provedor__in=list(GATEWAYS))
        .exclude(id_externo="")
        .order_by("pk")
    )
    for pagamento in pendentes:
        try:
            situacao = sincronizar_cobranca(
                pagamento,
                obter_gateway(pagamento.provedor),
                origem=PagamentoEvento.Origem.CHECKOUT,
                tipo_evento="consulta_pedido",
            )
        except ConsultaFalhou:
            logger.warning(
                "Falha ao consultar a cobrança do pagamento #%s ao abrir o pedido #%s.",
                pagamento.pk,
                pedido.pk,
                exc_info=True,
            )
            continue
        if pagamento.status == Status.PENDENTE and situacao.concluida:
            em_processamento = True
    return em_processamento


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


# Prazo de pagamento do pedido
# ------------------------------------------------------------------------------
# O pedido guarda os preços do checkout; sem prazo, um pedido pendente
# seguraria o preço para sempre (issue #155). O prazo vem de
# ConfiguracaoVendas.pedido_prazo_pagamento_horas e é imposto em três
# pontos: a cobrança nasce expirando no fim do prazo (`expira_em` de
# PagamentoGateway.criar_cobranca), PagamentoIniciarView recusa pedido
# vencido e a task abaixo cancela o que venceu.


def _pedidos_vencidos(corte):
    """Pedidos não cancelados, criados antes de `corte`, que nunca foram
    pagos e sem cobrança em andamento no provedor.

    Um Pagamento PENDENTE com `id_externo` é uma cobrança aberta (o próprio
    provedor a expira no fim do prazo) ou um meio assíncrono (boleto/pix)
    aguardando compensação: o pedido espera ela se resolver e é cancelado
    numa execução seguinte, se não for pago. Um PENDENTE sem `id_externo`
    nunca chegou ao provedor e não impede o cancelamento.
    """
    pagamentos = Pagamento.objects.filter(pedido=OuterRef("pk"))
    ja_pago = pagamentos.filter(
        status__in=(
            Status.APROVADO,
            Status.EM_DISPUTA,
            Status.ESTORNADO,
            Status.CHARGEBACK,
        )
    )
    cobranca_em_andamento = pagamentos.filter(status=Status.PENDENTE).exclude(
        id_externo=""
    )
    return Pedido.objects.filter(
        cancelado_em__isnull=True, data_criacao__lt=corte
    ).exclude(Exists(ja_pago) | Exists(cobranca_em_andamento))


def cancelar_pedidos_vencidos(*, limite: int = 100) -> int:
    """Cancela, do mais antigo para o mais novo, até `limite` pedidos que
    venceram o prazo de pagamento sem serem pagos (ver `_pedidos_vencidos`):
    marca `cancelado_em`, registra "cancelado" no histórico e cancela os
    Pagamentos PENDENTE que nunca chegaram ao provedor.

    O Pedido é travado com `skip_locked=True` e revalidado sob o lock:
    PagamentoIniciarView trava a mesma linha, então um pagamento sendo
    iniciado agora vence e o pedido fica para a próxima execução.

    Returns:
        Quantos pedidos foram cancelados.
    """
    horas = ConfiguracaoVendas.carregar().pedido_prazo_pagamento_horas
    corte = timezone.now() - timedelta(hours=horas)
    ids = list(
        _pedidos_vencidos(corte)
        .order_by("data_criacao")
        .values_list("pk", flat=True)[:limite]
    )
    cancelados = 0
    for pk in ids:
        with transaction.atomic():
            pedido = (
                _pedidos_vencidos(corte)
                .select_for_update(skip_locked=True)
                .filter(pk=pk)
                .first()
            )
            if pedido is None:
                continue
            sem_cobranca = pedido.pagamentos.select_for_update().filter(
                status=Status.PENDENTE, id_externo=""
            )
            for pagamento in sem_cobranca:
                aplicar_status(
                    pagamento,
                    Status.CANCELADO,
                    origem=PagamentoEvento.Origem.RECONCILIACAO,
                    tipo_evento="pedido_vencido",
                )
            pedido.cancelado_em = timezone.now()
            pedido.save(update_fields=["cancelado_em", "data_atualizacao"])
            PedidoHistorico.objects.create(
                pedido=pedido, status_anterior="criado", status_novo="cancelado"
            )
            cancelados += 1
    if cancelados:
        logger.info(
            "Pedidos cancelados por vencer o prazo de pagamento: %s.", cancelados
        )
    return cancelados


# Reconciliação de estornos/disputas em pagamentos já aprovados
# ------------------------------------------------------------------------------
# A reconciliação acima cobre o Pagamento nunca ter sido confirmado. Esta
# cobre o caso inverso: o Pagamento já está APROVADO (ou EM_DISPUTA) e um
# webhook de estorno/disputa se perdeu, deixando o acesso liberado mesmo
# depois de o provedor já ter revertido o dinheiro. Roda 1x/dia (ver
# pagamentos.tasks), consultando o provedor por Pagamento numa janela de
# `dias` (padrão 120, prazo típico de chargeback).


def reconciliar_estorno_disputa(pagamento_id: int) -> bool:
    """Consulta o provedor sobre um Pagamento APROVADO/EM_DISPUTA e corrige o status pela máquina de estados.

    Mesma semântica de `reconciliar_pagamento`: lock com `skip_locked=True`
    (um webhook processando a mesma linha vence, a reconciliação só pula) e
    nenhum PagamentoEvento é gravado quando o status consultado não muda
    (evita encher a tabela todo dia para a maioria dos pagamentos, que nunca
    são estornados).

    Returns:
        True se o status foi corrigido.

    Raises:
        ConsultaFalhou: o provedor não respondeu; quem chama decide se
            aborta ou segue para o próximo.
    """
    with transaction.atomic():
        pagamento = (
            Pagamento.objects.select_for_update(skip_locked=True)
            .filter(
                pk=pagamento_id,
                status__in=(Status.APROVADO, Status.EM_DISPUTA),
                provedor__in=list(GATEWAYS),
            )
            .exclude(id_transacao_externo="")
            .first()
        )
        if pagamento is None:
            return False

        gateway = obter_gateway(pagamento.provedor)
        status_consultado = gateway.consultar_estorno_disputa(pagamento)
        if status_consultado == pagamento.status:
            return False

        status_anterior = pagamento.status
        aplicado = aplicar_status(
            pagamento,
            status_consultado,
            origem=PagamentoEvento.Origem.RECONCILIACAO,
            tipo_evento="reconciliacao_estorno_disputa",
            payload={"status_consultado": status_consultado},
        )
        if aplicado:
            # WARNING de propósito: se isso se repete, o webhook de
            # estorno/disputa não está chegando.
            logger.warning(
                "Reconciliação corrigiu o pagamento #%s (%s): %s -> %s. "
                "Se isso se repete, o webhook de estorno/disputa do provedor não está chegando.",
                pagamento.pk,
                pagamento.provedor,
                status_anterior,
                status_consultado,
            )
        return aplicado


def reconciliar_estornos_disputas(
    *, limite: int = 100, dias: int = 120
) -> dict[str, int]:
    """Reconcilia, do mais antigo para o mais novo, até `limite` Pagamentos
    APROVADO/EM_DISPUTA com transação conhecida (`id_transacao_externo`),
    atualizados nos últimos `dias` (prazo típico de chargeback, para não
    varrer o histórico inteiro todo dia). Falha ao consultar uma linha não
    aborta o lote.
    """
    corte = timezone.now() - timedelta(days=dias)
    ids = list(
        Pagamento.objects.filter(
            status__in=(Status.APROVADO, Status.EM_DISPUTA),
            provedor__in=list(GATEWAYS),
            data_atualizacao__gte=corte,
        )
        .exclude(id_transacao_externo="")
        .order_by("data_atualizacao")
        .values_list("pk", flat=True)[:limite]
    )
    resultado = {"verificados": len(ids), "corrigidos": 0, "falhas": 0}
    for pk in ids:
        try:
            if reconciliar_estorno_disputa(pk):
                resultado["corrigidos"] += 1
        except ConsultaFalhou:
            resultado["falhas"] += 1
            logger.warning(
                "Reconciliação de estorno/disputa: falha ao consultar o pagamento #%s no provedor; seguindo.",
                pk,
                exc_info=True,
            )
    return resultado


def preencher_ids_transacao(*, limite: int = 100) -> dict[str, int]:
    """Consulta o provedor para preencher `id_transacao_externo` dos
    Pagamentos APROVADO cujo webhook de aprovação não o trouxe (e cuja
    consulta na aprovação falhou). Sem ele o estorno pelo app não é possível.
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
    APROVADO, a transação no provedor não é conhecida, não tem rateio, o
    valor é inválido ou o provedor não faz estorno parcial)."""


def solicitar_estorno(
    pagamento_id: int,
    *,
    usuario_id: int,
    centavos: int | None = None,
    origem: str = PagamentoEvento.Origem.ADMIN,
) -> str:
    """Dispara no provedor o estorno de um Pagamento APROVADO, total
    (`centavos` None: o que falta estornar) ou parcial, e registra a
    solicitação em PagamentoEvento ("app.estorno_solicitado").

    O valor sai de cada recebedor na proporção da venda
    (`financeiro.partes_do_estorno`). Não muda o status nem o livro-razão:
    o webhook de estorno do provedor continua sendo a fonte da verdade — é
    ele que registra o Estorno, debita as partes e, no total, marca
    ESTORNADO e revoga o acesso.

    A linha é travada durante a chamada ao provedor para serializar dois
    operadores disparando ao mesmo tempo e um webhook de estorno chegando
    no meio. A chave de idempotência leva o que já foi estornado e o valor:
    um clique duplo antes da confirmação repete a mesma chave, e um segundo
    estorno parcial legítimo, depois dela, gera outra.

    Returns:
        O identificador do estorno no provedor.

    Raises:
        EstornoNaoPermitido: checado sob lock, então vale mesmo que a tela
            do operador estivesse desatualizada.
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
        if not hasattr(pagamento, "rateio"):
            msg = f"Pagamento #{pagamento.pk} sem rateio: o estorno não tem como ser dividido."
            raise EstornoNaoPermitido(msg)

        ja_estornado = financeiro.estornado_centavos(pagamento)
        restante = para_centavos(pagamento.valor) - ja_estornado
        valor = restante if centavos is None else centavos
        if not 0 < valor <= restante:
            msg = f"Valor de estorno inválido: {valor} centavos (restam {restante})."
            raise EstornoNaoPermitido(msg)
        gateway = obter_gateway(pagamento.provedor)
        if valor < restante and not gateway.capacidades.estorno_parcial:
            msg = f"O gateway {gateway.nome} não faz estorno parcial."
            raise EstornoNaoPermitido(msg)

        refund_id = gateway.estornar(
            pagamento,
            centavos=valor,
            rateio=financeiro.partes_do_estorno(pagamento, valor),
            chave=chave_idempotencia(pagamento, f"estorno-{ja_estornado}-{valor}"),
        )

        PagamentoEvento.objects.create(
            pagamento=pagamento,
            origem=origem,
            tipo_evento="app.estorno_solicitado",
            payload={
                "refund_id": refund_id,
                "usuario_id": usuario_id,
                "centavos": valor,
            },
        )
        logger.info(
            "Pagamento #%s: estorno de %s centavos solicitado ao provedor (refund=%s, usuario=%s).",
            pagamento.pk,
            valor,
            refund_id,
            usuario_id,
        )
        return refund_id


def solicitar_estorno_total(pagamento_id: int, *, usuario_id: int) -> str:
    """Estorno de tudo o que falta estornar (ver `solicitar_estorno`)."""
    return solicitar_estorno(pagamento_id, usuario_id=usuario_id)


# Reembolso pelo comprador (issue #9)
# ------------------------------------------------------------------------------


class ReembolsoNaoPermitido(Exception):
    """O comprador não pode pedir o reembolso deste pedido (não é o dono,
    não está pago, está fora da garantia, em disputa ou já pedido)."""


def pagamento_aprovado(pedido: Pedido) -> Pagamento | None:
    return pedido.pagamentos.filter(status=Status.APROVADO).order_by("-pk").first()


def pagamentos_reembolsaveis(agora=None):
    """Pagamentos que o comprador ainda pode reembolsar: aprovados, dentro
    da garantia e sem reembolso pedido. Em disputa o pagamento não está
    APROVADO, então não entra."""
    return Pagamento.objects.filter(
        status=Status.APROVADO,
        garantia_ate__gte=agora or timezone.now(),
        reembolso__isnull=True,
    )


def pode_pedir_reembolso(pedido: Pedido, usuario, agora=None) -> bool:
    """Só a conta dona do pedido pede o reembolso (#9): a sessão do
    navegador e o link do e-mail não bastam."""
    if not usuario.is_authenticated or pedido.usuario_id != usuario.pk:
        return False
    return pagamentos_reembolsaveis(agora).filter(pedido=pedido).exists()


def solicitar_reembolso(
    pedido: Pedido, usuario, *, motivo: str = "", comentario: str = ""
) -> Reembolso:
    """Reembolso automático pedido pelo comprador dentro da garantia (#9):
    dispara no gateway o estorno do que falta (`solicitar_estorno`) e
    guarda o pedido com o motivo. O webhook de estorno continua sendo a
    fonte da verdade: ele leva o Pagamento a ESTORNADO, debita as partes e
    revoga o acesso.

    Raises:
        ReembolsoNaoPermitido: conferido sob lock (`pode_pedir_reembolso`).
        EstornoNaoPermitido, EstornoFalhou: o estorno não pôde ser pedido.
    """
    with transaction.atomic():
        Pedido.objects.select_for_update().get(pk=pedido.pk)
        if not pode_pedir_reembolso(pedido, usuario):
            msg = f"Pedido #{pedido.pk}: reembolso não permitido."
            raise ReembolsoNaoPermitido(msg)
        pagamento = pagamento_aprovado(pedido)
        centavos = para_centavos(pagamento.valor) - financeiro.estornado_centavos(
            pagamento
        )
        id_externo = solicitar_estorno(
            pagamento.pk, usuario_id=usuario.pk, origem=PagamentoEvento.Origem.COMPRADOR
        )
        reembolso = Reembolso.objects.create(
            pagamento=pagamento,
            usuario=usuario,
            motivo=motivo,
            comentario=comentario,
            centavos=centavos,
            id_externo=id_externo,
        )
    # Import tardio: pagamentos.tasks importa este módulo.
    from omiva.pagamentos.tasks import enviar_email_reembolso_solicitado

    agendar_email(enviar_email_reembolso_solicitado, reembolso.pk)
    return reembolso


# Eventos do provedor (webhook e simulação)
# ------------------------------------------------------------------------------


def processar_evento(gateway: PagamentoGateway, evento: EventoWebhook) -> int:
    """Aplica um evento normalizado do provedor e devolve o status HTTP que
    o webhook deve responder: 200 quando o evento foi tratado ou não há o
    que fazer com ele (reentregar não mudaria nada), 500 quando vale a
    reentrega (consulta ao provedor falhou).

    Eventos de recebedor e de repasse atualizam o app `financeiro`; os de
    cobrança passam pela máquina de estados (`aplicar_status`) e registram
    o estorno que trouxerem.
    """
    if evento.assunto == Assunto.RECEBEDOR:
        financeiro.atualizar_conta(
            gateway.provedor, evento.id_recebedor, evento.situacao_recebedor
        )
        return 200
    if evento.assunto == Assunto.REPASSE:
        financeiro.atualizar_repasse(
            gateway.provedor, evento.id_repasse, evento.status_repasse
        )
        return 200

    # select_for_update + atomic: os provedores reentregam webhooks (timeout,
    # 5xx, etc.), então duas entregas do mesmo evento podem chegar quase
    # simultaneamente. Travar a linha do Pagamento serializa as duas: a
    # segunda só roda depois que a primeira gravou seu PagamentoEvento,
    # e então é reconhecida como duplicada pelo id_evento_externo. A
    # tabela de transições em aplicar_status cuida do resto (eventos
    # fora de ordem, "resend" pelo Dashboard, etc.).
    with transaction.atomic():
        pagamentos = Pagamento.objects.select_for_update().filter(
            provedor=gateway.provedor
        )
        if evento.pagamento_id is not None:
            pagamento = pagamentos.filter(pk=evento.pagamento_id).first()
        else:
            pagamento = pagamentos.filter(id_externo=evento.id_externo).first()
        if pagamento is None:
            # 200: para o provedor, 404 é falha e ele reentrega o mesmo
            # evento por dias, contaminando as métricas de saúde do
            # endpoint. Um Pagamento não encontrado (ambiente errado,
            # registro perdido) não vai se resolver com reentrega — só fica
            # registrado no log para investigação.
            logger.warning(
                "Webhook %s: pagamento não encontrado (pagamento_id=%s, id_externo=%r, "
                "tipo_evento=%s, id_evento_externo=%s).",
                gateway.provedor,
                evento.pagamento_id,
                evento.id_externo,
                evento.tipo_evento,
                evento.id_evento_externo,
            )
            return 200

        if (
            evento.id_evento_externo
            and pagamento.eventos.filter(
                id_evento_externo=evento.id_evento_externo
            ).exists()
        ):
            logger.info(
                "Webhook %s (%s) já processado para o pagamento #%s; ignorando reentrega.",
                evento.id_evento_externo,
                evento.tipo_evento,
                pagamento.pk,
            )
            return 200

        try:
            transacao_confere = conferir_transacao(gateway, pagamento, evento)
        except ConsultaFalhou:
            # 500: o provedor reentrega e a consulta é tentada de novo.
            logger.warning(
                "Webhook %s: falha ao consultar a transação do pagamento #%s "
                "para conferir o evento %s.",
                gateway.provedor,
                pagamento.pk,
                evento.id_evento_externo,
                exc_info=True,
            )
            return 500
        if not transacao_confere:
            # 200: reentregar não muda a transação do evento. Nada é
            # gravado no Pagamento — o evento é de outra cobrança.
            return 200

        # Antes de aplicar o status, para que o id da transação fique
        # gravado mesmo quando a transição é recusada (ex.: "resend" de
        # um evento de aprovação de um pagamento aprovado antes de o campo
        # existir).
        registrar_id_transacao(pagamento, evento.id_transacao_externo)

        # O estorno identificado pelo evento é registrado antes da mudança
        # de status: num estorno total, ESTORNADO só debita o que faltar.
        if evento.estorno is not None and pagamento.status in (
            Status.APROVADO,
            Status.EM_DISPUTA,
        ):
            financeiro.registrar_estorno(pagamento, evento.estorno)

        # Uma divergência mantém o Pagamento PENDENTE, mas o evento é
        # gravado e a resposta continua 200: reentregar o mesmo evento
        # não mudaria o que o provedor cobrou.
        aplicar_status(
            pagamento,
            conferir_aprovacao(pagamento, evento.status, evento.cobrado),
            origem=PagamentoEvento.Origem.WEBHOOK,
            tipo_evento=evento.tipo_evento,
            payload=evento.payload,
            id_evento_externo=evento.id_evento_externo,
        )
    return 200
