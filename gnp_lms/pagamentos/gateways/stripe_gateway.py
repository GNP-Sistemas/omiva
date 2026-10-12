import logging
from datetime import datetime
from datetime import timedelta

import stripe
from django.conf import settings
from django.utils import timezone

from gnp_lms.pagamentos.gateways.base import CobrancaConcluida
from gnp_lms.pagamentos.gateways.base import CobrancaCriada
from gnp_lms.pagamentos.gateways.base import CobrancaFalhou
from gnp_lms.pagamentos.gateways.base import ConsultaFalhou
from gnp_lms.pagamentos.gateways.base import EstornoFalhou
from gnp_lms.pagamentos.gateways.base import EventoWebhook
from gnp_lms.pagamentos.gateways.base import PagamentoGateway
from gnp_lms.pagamentos.gateways.base import SituacaoCobranca
from gnp_lms.pagamentos.gateways.base import ValorCobrado
from gnp_lms.pagamentos.gateways.base import WebhookInvalido
from gnp_lms.pagamentos.models import Pagamento
from gnp_lms.pagamentos.services import CHAVE_AMBIENTE
from gnp_lms.pagamentos.services import MOEDA
from gnp_lms.pagamentos.services import chave_idempotencia
from gnp_lms.pagamentos.services import de_outro_ambiente
from gnp_lms.pagamentos.services import metadata_da_cobranca
from gnp_lms.pagamentos.services import para_centavos

logger = logging.getLogger(__name__)

# Eventos de checkout.session cujo status final não depende de outros campos
# do payload (ao contrário de "completed", que pode significar pagamento
# aprovado ou ainda pendente — ver StripeGateway._status_da_sessao).
_EVENTOS_CHECKOUT_PARA_STATUS = {
    "checkout.session.async_payment_succeeded": Pagamento.Status.APROVADO,
    "checkout.session.async_payment_failed": Pagamento.Status.RECUSADO,
    "checkout.session.expired": Pagamento.Status.CANCELADO,
}

# Eventos de estorno/disputa: chegam sobre o Refund/Dispute da Stripe, não
# sobre a checkout session — por isso são tratados à parte de
# _EVENTOS_CHECKOUT_PARA_STATUS (ver _status_da_disputa para "closed").
#
# Estorno é detectado pelos eventos do Refund, não por "charge.refunded":
# - "charge.refunded" dispara tanto em estornos parciais quanto totais (o
#   campo `refunded` do Charge, esse sim, só vira true no total) — usá-lo
#   direto marcaria um estorno parcial (ex.: cortesia parcial) como
#   ESTORNADO e revogaria o acesso inteiro indevidamente.
# - a própria Stripe recomenda não combinar "charge.refunded" com eventos
#   de Refund (podem chegar fora de ordem). "charge.refunded" continua
#   habilitado no endpoint por compatibilidade, mas é ignorado aqui de
#   propósito.
#
# Os três eventos de Refund são tratados pelo mesmo caminho, porque o
# momento em que cada um chega depende do método de pagamento:
# - "refund.created": o Refund nasceu. Para cartão ele já nasce com
#   status "succeeded" — e um estorno total feito no Dashboard pode gerar
#   apenas este evento (mais "charge.refunded"), sem nenhum
#   "refund.updated" depois. Tratar só "refund.updated" deixaria o acesso
#   liberado por dias, ou para sempre.
# - "refund.updated": atualização do Refund — metadata, chegada do ARN
#   (até 7 dias úteis) ou mudança de status em métodos assíncronos
#   (boleto/pix, que nascem "pending" e viram "succeeded" depois).
# - "refund.failed": o estorno falhou depois de criado (ex.: conta de
#   destino fechada); nenhum valor saiu, o pagamento continua válido.
# Como podem chegar quase juntos e fora de ordem, a decisão final fica
# com a máquina de estados de pagamentos.services.aplicar_status (um
# "pending" atrasado nunca reabre um pagamento já ESTORNADO).
_EVENTOS_REFUND = {
    "refund.created",
    "refund.updated",
    "refund.failed",
}

_EVENTOS_ESTORNO_DISPUTA = _EVENTOS_REFUND | {
    "charge.dispute.created",
    "charge.dispute.closed",
}

# Status finais de uma disputa da Stripe que não resultam em estorno: a
# disputa foi decidida a favor do lojista (won) ou encerrada sem chargeback
# (warning_closed, típico de "early fraud warning"/inquiry).
_STATUS_DISPUTA_A_FAVOR_DO_LOJISTA = {"won", "warning_closed"}

# A Stripe aceita `expires_at` de 30 minutos a 24 horas depois da criação da
# Checkout Session. As margens cobrem a diferença entre o nosso relógio e o
# momento em que a Stripe cria a sessão.
_VALIDADE_MINIMA_SESSAO = timedelta(minutes=31)
_VALIDADE_MAXIMA_SESSAO = timedelta(hours=24) - timedelta(minutes=1)


class StripeGateway(PagamentoGateway):
    """Implementação de PagamentoGateway usando a Checkout Sessions API da
    Stripe, com `ui_mode="elements"`: o Payment Element é embutido como
    iframe na própria página de checkout do app (sem redirecionar o usuário
    para uma página hospedada pela Stripe).

    Os preços são enviados dinamicamente via `price_data` a cada cobrança —
    não é necessário cadastrar Products/Prices previamente no Dashboard da
    Stripe, já que o valor de um Pedido varia por cupons/descontos
    aplicados. A Stripe cria o Product/Price internamente, de forma
    efêmera, a partir de `product_data`.
    """

    provedor = Pagamento.Provedor.STRIPE

    def __init__(self):
        # timeout=20s (padrão do SDK é 80s) e max_network_retries=2: seguro
        # porque toda chamada de escrita abaixo (checkout session, expire,
        # refund) usa idempotency_key, então uma repetição por falha de rede
        # nunca duplica o efeito colateral na Stripe.
        self._client = stripe.StripeClient(
            settings.STRIPE_API_KEY,
            max_network_retries=2,
            http_client=stripe.RequestsClient(timeout=20),
        )

    def criar_cobranca(
        self, pagamento: Pagamento, return_url: str, *, expira_em: datetime
    ) -> CobrancaCriada:
        metadata = metadata_da_cobranca(pagamento)
        try:
            session = self._client.v1.checkout.sessions.create(
                {
                    "ui_mode": "elements",
                    "mode": "payment",
                    "return_url": return_url,
                    "expires_at": self._expires_at(expira_em),
                    "customer_email": pagamento.pedido.usuario.email,
                    "line_items": [
                        {
                            "quantity": 1,
                            "price_data": {
                                "currency": MOEDA,
                                "unit_amount": para_centavos(pagamento.valor),
                                "product_data": {
                                    "name": f"Pedido #{pagamento.pedido_id}",
                                },
                            },
                        },
                    ],
                    "metadata": metadata,
                    "payment_intent_data": {"metadata": metadata},
                },
                options={
                    "idempotency_key": chave_idempotencia(pagamento, "checkout-session")
                },
            )
        except stripe.StripeError as exc:
            # Cobre erros de rede, autenticação, rate limit, requisição
            # inválida etc. — qualquer falha aqui deixaria `pagamento` já
            # criado no banco (ver PagamentoIniciarView) sem id_externo e
            # presa em "pendente" para sempre se não fosse tratada.
            msg = f"Falha ao criar cobrança na Stripe para o pagamento #{pagamento.pk}."
            raise CobrancaFalhou(msg) from exc
        return CobrancaCriada(
            id_externo=session.id, client_secret=session.client_secret
        )

    @staticmethod
    def _expires_at(expira_em: datetime) -> int:
        """`expires_at` da Checkout Session: o fim do prazo do pedido, dentro
        da validade que a Stripe aceita. Faltando menos de 30 minutos, a
        sessão dura 30 minutos (o cliente que começou a pagar consegue
        terminar); com prazo acima de 24 horas, dura 24 horas e o cliente
        gera outra depois, se o pedido ainda estiver no prazo."""
        agora = timezone.now()
        expira_em = max(expira_em, agora + _VALIDADE_MINIMA_SESSAO)
        expira_em = min(expira_em, agora + _VALIDADE_MAXIMA_SESSAO)
        return int(expira_em.timestamp())

    def recuperar_cobranca(self, pagamento: Pagamento) -> CobrancaCriada | None:
        try:
            session = self._client.v1.checkout.sessions.retrieve(pagamento.id_externo)
            if session.status == "complete":
                # Pago, ou aguardando boleto/pix: nada a retomar, e também
                # nada a substituir — o webhook/reconciliação decidem o status.
                msg = (
                    f"A Checkout Session do pagamento #{pagamento.pk} já foi concluída."
                )
                raise CobrancaConcluida(msg)
            if session.status != "open":
                # "expired": a Stripe garante que nada mais será processado.
                return None
            client_secret = getattr(session, "client_secret", None)
            if client_secret:
                return CobrancaCriada(
                    id_externo=session.id, client_secret=client_secret
                )
            # Sessão aberta, mas sem client_secret para reembutir o Payment
            # Element. Em vez de deixá-la pagável em paralelo a uma nova,
            # expiramos aqui: no máximo uma sessão aberta por pedido.
            self._client.v1.checkout.sessions.expire(
                session.id,
                options={
                    "idempotency_key": chave_idempotencia(pagamento, "checkout-expire")
                },
            )
        except stripe.StripeError as exc:
            msg = f"Falha ao consultar a Checkout Session do pagamento #{pagamento.pk} na Stripe."
            raise CobrancaFalhou(msg) from exc
        return None

    def consultar_status(self, pagamento: Pagamento) -> SituacaoCobranca:
        try:
            session = self._client.v1.checkout.sessions.retrieve(pagamento.id_externo)
        except stripe.StripeError as exc:
            msg = f"Falha ao consultar a Checkout Session do pagamento #{pagamento.pk} na Stripe."
            raise ConsultaFalhou(msg) from exc
        sessao = session.to_dict()
        return SituacaoCobranca(
            status=self._status_da_sessao_consultada(
                sessao["status"], sessao["payment_status"]
            ),
            cobrado=self._cobrado_da_sessao(sessao),
            concluida=sessao["status"] == "complete",
        )

    def consultar_id_transacao(self, pagamento: Pagamento) -> str:
        try:
            session = self._client.v1.checkout.sessions.retrieve(pagamento.id_externo)
        except stripe.StripeError as exc:
            msg = f"Falha ao consultar a Checkout Session do pagamento #{pagamento.pk} na Stripe."
            raise ConsultaFalhou(msg) from exc
        # `payment_intent` é o id (string) por padrão; seria um objeto só se
        # pedíssemos `expand`, o que não fazemos.
        return getattr(session, "payment_intent", None) or ""

    def estornar(self, pagamento: Pagamento) -> str:
        # A idempotency key fixa por Pagamento faz a Stripe devolver o mesmo
        # Refund se a ação for repetida (duplo clique, dois operadores) em
        # vez de tentar um segundo estorno. Sem `amount`: estorno total.
        try:
            refund = self._client.v1.refunds.create(
                {
                    "payment_intent": pagamento.id_transacao_externo,
                    "metadata": metadata_da_cobranca(pagamento),
                },
                options={
                    "idempotency_key": chave_idempotencia(pagamento, "refund-total")
                },
            )
        except stripe.StripeError as exc:
            msg = (
                f"Falha ao solicitar o estorno do pagamento #{pagamento.pk} na Stripe."
            )
            raise EstornoFalhou(msg) from exc
        return refund.id

    def consultar_estorno_disputa(self, pagamento: Pagamento) -> str:
        # Duas consultas (a mais recente disputa e o mais recente reembolso
        # do PaymentIntent) porque um webhook perdido pode ser de qualquer
        # um dos dois tipos — refunds.list/disputes.list não têm um
        # equivalente combinado. limit=1: só o estado mais atual importa,
        # como _status_da_disputa já faz com o payload de um único evento.
        try:
            disputas = self._client.v1.disputes.list(
                {"payment_intent": pagamento.id_transacao_externo, "limit": 1}
            )
            reembolsos = self._client.v1.refunds.list(
                {"payment_intent": pagamento.id_transacao_externo, "limit": 1}
            )
        except stripe.StripeError as exc:
            msg = (
                f"Falha ao consultar estorno/disputa do pagamento #{pagamento.pk} "
                "na Stripe."
            )
            raise ConsultaFalhou(msg) from exc

        disputa = disputas.data[0].to_dict() if disputas.data else None
        reembolso = reembolsos.data[0].to_dict() if reembolsos.data else None

        charge = None
        if (
            reembolso is not None
            and reembolso.get("status") == "succeeded"
            and reembolso.get("charge")
        ):
            # Só para saber se o reembolso zerou o valor cobrado
            # (Charge.refunded) — o Refund não traz isso. Só vale a pena
            # consultar quando o reembolso já foi concluído (um "pending"
            # não afeta o pagamento de qualquer forma).
            try:
                charge = self._client.v1.charges.retrieve(reembolso["charge"]).to_dict()
            except stripe.StripeError as exc:
                msg = (
                    f"Falha ao consultar o Charge do pagamento #{pagamento.pk} "
                    "na Stripe."
                )
                raise ConsultaFalhou(msg) from exc

        return self._status_estorno_disputa_consultados(disputa, reembolso, charge)

    @staticmethod
    def _status_estorno_disputa_consultados(
        disputa: dict | None, reembolso: dict | None, charge: dict | None
    ) -> str:
        """Mapeia o estado mais recente de disputa/estorno consultado na API
        (refunds.list/disputes.list) para um Pagamento.Status, com os mesmos
        critérios de `_status_da_disputa` (payload de um evento de webhook),
        via os helpers compartilhados `_status_da_disputa_por_status` e
        `_reembolso_zerou_a_cobranca`: uma disputa aberta ou perdida tem
        prioridade sobre o reembolso (uma disputa pode existir sem que o
        reembolso associado apareça em refunds.list).
        """
        if disputa is not None:
            resultado = StripeGateway._status_da_disputa_por_status(disputa["status"])
            if resultado != Pagamento.Status.APROVADO:
                return resultado
        if reembolso is not None and StripeGateway._reembolso_zerou_a_cobranca(
            reembolso["status"], charge
        ):
            return Pagamento.Status.ESTORNADO
        return Pagamento.Status.APROVADO

    def eventos_nao_entregues(
        self, *, desde: "datetime", limite: int = 200
    ) -> list[EventoWebhook]:
        try:
            pagina = self._client.v1.events.list(
                {
                    "types": list(_EVENTOS_ESTORNO_DISPUTA),
                    "delivery_success": False,
                    "created": {"gte": int(desde.timestamp())},
                    "limit": min(limite, 100),
                }
            )
        except stripe.StripeError as exc:
            msg = "Falha ao listar eventos não entregues na Stripe."
            raise ConsultaFalhou(msg) from exc

        eventos = []
        try:
            for evento in pagina.auto_paging_iter():
                if len(eventos) >= limite:
                    break
                evento_dict = evento.to_dict()
                # Isolado por evento: a normalização de um único evento pode
                # levantar StripeError ao buscar o Charge/PaymentIntent
                # associado (_carregar_charge_do_refund/_metadata_da_cobranca
                # deixam propagar de propósito para o caminho do webhook,
                # onde isso vira 500 e a Stripe reentrega). Aqui, um evento
                # problemático não pode derrubar o lote inteiro — pula só
                # ele e tenta de novo na próxima execução.
                try:
                    eventos.append(self._normalizar_evento_estorno_disputa(evento_dict))
                except stripe.StripeError:
                    logger.warning(
                        "Reconciliação de eventos não entregues: falha ao normalizar "
                        "o evento %s (%s); pulando.",
                        evento_dict.get("id"),
                        evento_dict.get("type"),
                        exc_info=True,
                    )
        except stripe.StripeError as exc:
            msg = "Falha ao paginar eventos não entregues na Stripe."
            raise ConsultaFalhou(msg) from exc
        return eventos

    @staticmethod
    def _status_da_sessao_consultada(status: str, payment_status: str) -> str:
        """Mapeia (status, payment_status) de uma Checkout Session consultada
        na API para um Pagamento.Status:

        | status   | payment_status | resultado                              |
        |----------|----------------|----------------------------------------|
        | complete | paid           | APROVADO                               |
        | complete | unpaid         | PENDENTE (boleto/pix ainda em aberto)  |
        | expired  | qualquer       | CANCELADO                              |
        | open     | qualquer       | PENDENTE                               |
        """
        if status == "complete":
            if payment_status == "paid":
                return Pagamento.Status.APROVADO
            if payment_status == "no_payment_required":
                # Sessão de valor zero: nunca deveria existir (o checkout
                # barra pedidos abaixo do mínimo). Não aprovamos sem
                # cobrança — fica pendente e chama atenção no log.
                logger.warning(
                    "Checkout Session completa sem cobrança (no_payment_required)."
                )
            return Pagamento.Status.PENDENTE
        if status == "expired":
            return Pagamento.Status.CANCELADO
        return Pagamento.Status.PENDENTE

    def processar_webhook(self, request) -> EventoWebhook:
        assinatura = request.headers.get("Stripe-Signature", "")
        try:
            evento = self._client.construct_event(
                request.body,
                assinatura,
                settings.STRIPE_WEBHOOK_SECRET,
            )
        except (ValueError, stripe.SignatureVerificationError) as exc:
            msg = "Assinatura ou payload do webhook Stripe inválido."
            raise WebhookInvalido(msg) from exc

        # Desde o stripe-python 15 os objetos do SDK não são mais dict
        # (.get() levanta AttributeError): convertemos uma vez aqui e daqui
        # em diante só lidamos com dicts.
        evento_dict = evento.to_dict()
        tipo_evento = evento_dict["type"]
        id_evento = evento_dict.get("id", "") or ""
        objeto = evento_dict["data"]["object"]

        if tipo_evento.startswith("checkout.session."):
            return EventoWebhook(
                id_externo=objeto["id"],
                status=self._status_da_sessao(tipo_evento, objeto),
                tipo_evento=tipo_evento,
                payload=evento_dict,
                id_evento_externo=id_evento,
                # O PaymentIntent só existe depois que o cliente confirma o
                # pagamento (completed/async_*); em "expired" vem nulo.
                id_transacao_externo=objeto.get("payment_intent") or "",
                cobrado=self._cobrado_da_sessao(objeto),
            )

        if tipo_evento in _EVENTOS_ESTORNO_DISPUTA:
            return self._normalizar_evento_estorno_disputa(evento_dict)

        # O endpoint deve ser configurado na Stripe para enviar apenas os
        # tipos de evento tratados acima. Ignoramos qualquer outro tipo
        # aqui também, por segurança, em vez de falhar com 404/400.
        return EventoWebhook(
            id_externo="",
            status=Pagamento.Status.PENDENTE,
            tipo_evento=tipo_evento,
            payload={},
            ignorar=True,
        )

    def _normalizar_evento_estorno_disputa(self, evento_dict: dict) -> EventoWebhook:
        """Normaliza um evento de estorno/disputa (Refund/Dispute) da Stripe
        num EventoWebhook, a partir do dict completo do evento — recebido ao
        vivo por `processar_webhook` ou buscado depois por
        `eventos_nao_entregues` (reconciliação de eventos não entregues).
        """
        tipo_evento = evento_dict["type"]
        id_evento = evento_dict.get("id", "") or ""
        objeto = evento_dict["data"]["object"]

        # Um Refund não herda o metadata do Charge/PaymentIntent (ao
        # contrário do Charge, que herda do PaymentIntent) — por isso, para
        # os eventos de Refund, buscamos o Charge na API uma única vez e o
        # usamos tanto para ler o metadata quanto para saber se o
        # estorno é parcial ou total (Charge.refunded).
        charge = (
            self._carregar_charge_do_refund(objeto)
            if tipo_evento in _EVENTOS_REFUND
            else None
        )
        metadata = self._metadata_da_cobranca(tipo_evento, objeto, charge=charge)
        pagamento_id = metadata.get("pagamento_id")
        if pagamento_id is None or de_outro_ambiente(metadata):
            # Sem o metadata esperado não há como saber a qual Pagamento o
            # evento se refere; de outro ambiente na mesma conta da Stripe,
            # o Pagamento não é daqui (issue #201). Ignoramos em vez de
            # falhar (o webhook faria a Stripe reentregar o mesmo evento
            # indefinidamente; a reconciliação de eventos não entregues
            # simplesmente pula).
            if pagamento_id is not None:
                logger.info(
                    "Evento %s (%s) ignorado: cobrança de outro ambiente (%r).",
                    id_evento,
                    tipo_evento,
                    metadata.get(CHAVE_AMBIENTE),
                )
            return EventoWebhook(
                id_externo="",
                status=Pagamento.Status.PENDENTE,
                tipo_evento=tipo_evento,
                payload={},
                ignorar=True,
            )
        return EventoWebhook(
            id_externo="",
            pagamento_id=int(pagamento_id),
            status=self._status_da_disputa(tipo_evento, objeto, charge=charge),
            tipo_evento=tipo_evento,
            payload=evento_dict,
            id_evento_externo=id_evento,
            # Refund e Dispute trazem o PaymentIntent; confrontado com o do
            # Pagamento antes de aplicar o status (services.conferir_transacao).
            id_transacao_externo=objeto.get("payment_intent")
            or (charge or {}).get("payment_intent")
            or "",
        )

    @staticmethod
    def _status_da_sessao(tipo_evento: str, objeto: dict) -> str:
        if tipo_evento == "checkout.session.completed":
            # "completed" pode significar pagamento imediato (payment_status
            # "paid") ou início de um método de pagamento assíncrono (ex.:
            # boleto), cujo resultado só chega depois em
            # async_payment_succeeded/failed. É a mesma sessão "complete" da
            # consulta ativa, então o mapeamento é o mesmo — inclusive
            # "no_payment_required" não aprova.
            return StripeGateway._status_da_sessao_consultada(
                "complete", objeto.get("payment_status")
            )
        return _EVENTOS_CHECKOUT_PARA_STATUS.get(tipo_evento, Pagamento.Status.PENDENTE)

    @staticmethod
    def _cobrado_da_sessao(sessao: dict) -> ValorCobrado:
        return ValorCobrado(
            centavos=sessao.get("amount_total"),
            moeda=sessao.get("currency") or "",
            metadata=sessao.get("metadata") or {},
        )

    @staticmethod
    def _status_da_disputa(
        tipo_evento: str, objeto: dict, *, charge: dict | None = None
    ) -> str:
        if tipo_evento == "refund.failed":
            # O estorno falhou depois de criado: o valor não saiu, o
            # pagamento continua válido. Fica em WARNING porque alguém
            # precisa refazer o estorno pelo Dashboard (ou por outro meio).
            logger.warning(
                "Estorno %s falhou na Stripe (charge=%s, motivo=%s); pagamento mantido como aprovado.",
                objeto.get("id"),
                objeto.get("charge"),
                objeto.get("failure_reason"),
            )
            return Pagamento.Status.APROVADO
        if tipo_evento in _EVENTOS_REFUND:
            if StripeGateway._reembolso_zerou_a_cobranca(objeto.get("status"), charge):
                return Pagamento.Status.ESTORNADO
            # Pendente, cancelado ou parcial (Charge.refunded continua
            # False): nenhum valor saiu de fato ainda — só um estorno que
            # zera o valor cobrado justifica revogar o acesso. Se um estorno
            # pendente depois for concluído ou falhar, a Stripe envia um
            # novo "refund.updated"/"refund.failed" refletindo o resultado.
            return Pagamento.Status.APROVADO
        if tipo_evento == "charge.dispute.created":
            return Pagamento.Status.EM_DISPUTA
        # charge.dispute.closed: a disputa foi decidida.
        return StripeGateway._status_da_disputa_por_status(objeto.get("status"))

    @staticmethod
    def _status_da_disputa_por_status(status: str) -> str:
        """Deriva o Pagamento.Status a partir do status *atual* de uma
        Dispute da Stripe — fechada (won/lost/warning_closed) ou, na
        consulta ativa da reconciliação, ainda aberta (needs_response e
        afins). Compartilhado entre o payload de um evento de webhook
        (`_status_da_disputa`, para "charge.dispute.closed") e
        `_status_estorno_disputa_consultados`, para as duas nunca
        divergirem no que cada status de disputa significa. "lost" indica
        que o chargeback se confirmou (dinheiro revertido); "won"/
        "warning_closed" que o pagamento continua válido; qualquer outro
        status é uma disputa ainda em aberto.
        """
        if status in _STATUS_DISPUTA_A_FAVOR_DO_LOJISTA:
            return Pagamento.Status.APROVADO
        if status == "lost":
            return Pagamento.Status.CHARGEBACK
        return Pagamento.Status.EM_DISPUTA

    @staticmethod
    def _reembolso_zerou_a_cobranca(status_reembolso: str, charge: dict | None) -> bool:
        """True se um reembolso nesse status já zerou de fato o valor
        cobrado (succeeded e Charge.refunded) — um reembolso parcial ou
        ainda pendente/cancelado não conta. Compartilhado entre o payload de
        um evento refund.* (`_status_da_disputa`) e a consulta ativa de
        refunds.list (`_status_estorno_disputa_consultados`).
        """
        return (
            status_reembolso == "succeeded"
            and bool(charge)
            and bool(charge.get("refunded"))
        )

    def _carregar_charge_do_refund(self, objeto: dict) -> dict | None:
        """Busca na API o Charge referenciado por um evento de Refund, para
        ler seu metadata (que o Refund não herda) e seu campo `refunded`
        (que diferencia estorno parcial de total).
        """
        charge_id = objeto.get("charge")
        if not charge_id:
            return None
        try:
            return self._client.v1.charges.retrieve(charge_id).to_dict()
        except stripe.StripeError:
            # Deixa propagar (processar_webhook não captura StripeError): a
            # view responde 500 e a Stripe reentrega o webhook depois — mais
            # seguro do que engolir o erro e arriscar um estorno não aplicado.
            logger.exception(
                "Falha ao consultar o Charge %s na Stripe durante o processamento de um webhook de estorno.",
                charge_id,
            )
            raise

    def _metadata_da_cobranca(
        self,
        tipo_evento: str,
        objeto: dict,
        *,
        charge: dict | None = None,
    ) -> dict:
        """Devolve o metadata definido em `criar_cobranca`
        (payment_intent_data.metadata) — `pagamento_id`, `pedido_id` e o
        ambiente — da cobrança a que um evento de estorno/disputa se refere.

        Um Charge criado a partir de um PaymentIntent herda o metadata do
        PaymentIntent. Nem um Refund nem um Dispute herdam esse metadata —
        só a referência ao Charge/PaymentIntent — por isso, para esses
        eventos, é preciso buscar o Charge/PaymentIntent na API para ler o
        metadata (ver `_carregar_charge_do_refund` para o caso de Refund).
        """
        if tipo_evento in _EVENTOS_REFUND:
            return (charge or {}).get("metadata") or {}

        metadata = objeto.get("metadata") or {}

        if "pagamento_id" not in metadata and tipo_evento.startswith("charge.dispute."):
            payment_intent_id = objeto.get("payment_intent")
            if payment_intent_id:
                try:
                    payment_intent = self._client.v1.payment_intents.retrieve(
                        payment_intent_id
                    )
                except stripe.StripeError:
                    # Mesmo raciocínio de _carregar_charge_do_refund: propaga
                    # para virar 500 e a Stripe reentregar o webhook.
                    logger.exception(
                        "Falha ao consultar o PaymentIntent %s na Stripe durante o processamento de um webhook de disputa.",
                        payment_intent_id,
                    )
                    raise
                metadata = payment_intent.to_dict().get("metadata") or {}

        return metadata
