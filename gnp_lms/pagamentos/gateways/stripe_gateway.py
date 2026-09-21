import logging

import stripe
from django.conf import settings

from gnp_lms.pagamentos.gateways.base import CobrancaCriada
from gnp_lms.pagamentos.gateways.base import CobrancaFalhou
from gnp_lms.pagamentos.gateways.base import ConsultaFalhou
from gnp_lms.pagamentos.gateways.base import EstornoFalhou
from gnp_lms.pagamentos.gateways.base import EventoWebhook
from gnp_lms.pagamentos.gateways.base import PagamentoGateway
from gnp_lms.pagamentos.gateways.base import WebhookInvalido
from gnp_lms.pagamentos.models import Pagamento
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

    def criar_cobranca(self, pagamento: Pagamento, return_url: str) -> CobrancaCriada:
        metadata = {
            "pagamento_id": str(pagamento.pk),
            "pedido_id": str(pagamento.pedido_id),
        }
        try:
            session = self._client.v1.checkout.sessions.create(
                {
                    "ui_mode": "elements",
                    "mode": "payment",
                    "return_url": return_url,
                    "customer_email": pagamento.pedido.usuario.email,
                    "line_items": [
                        {
                            "quantity": 1,
                            "price_data": {
                                "currency": "brl",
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
                    "idempotency_key": f"pagamento-{pagamento.pk}-checkout-session"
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

    def recuperar_cobranca(self, pagamento: Pagamento) -> CobrancaCriada | None:
        try:
            session = self._client.v1.checkout.sessions.retrieve(pagamento.id_externo)
            if session.status != "open":
                # "complete" (pago ou aguardando boleto/pix) ou "expired":
                # nada a retomar — o webhook/reconciliação cuidam do status.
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
                    "idempotency_key": f"pagamento-{pagamento.pk}-checkout-expire"
                },
            )
        except stripe.StripeError as exc:
            msg = f"Falha ao consultar a Checkout Session do pagamento #{pagamento.pk} na Stripe."
            raise CobrancaFalhou(msg) from exc
        return None

    def consultar_status(self, pagamento: Pagamento) -> str:
        try:
            session = self._client.v1.checkout.sessions.retrieve(pagamento.id_externo)
        except stripe.StripeError as exc:
            msg = f"Falha ao consultar a Checkout Session do pagamento #{pagamento.pk} na Stripe."
            raise ConsultaFalhou(msg) from exc
        return self._status_da_sessao_consultada(session.status, session.payment_status)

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
                    "metadata": {
                        "pagamento_id": str(pagamento.pk),
                        "pedido_id": str(pagamento.pedido_id),
                    },
                },
                options={"idempotency_key": f"pagamento-{pagamento.pk}-refund-total"},
            )
        except stripe.StripeError as exc:
            msg = (
                f"Falha ao solicitar o estorno do pagamento #{pagamento.pk} na Stripe."
            )
            raise EstornoFalhou(msg) from exc
        return refund.id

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

        tipo_evento = evento["type"]
        id_evento = evento.get("id", "") or ""
        objeto = evento["data"]["object"].to_dict()

        if tipo_evento.startswith("checkout.session."):
            return EventoWebhook(
                id_externo=objeto["id"],
                status=self._status_da_sessao(tipo_evento, objeto),
                tipo_evento=tipo_evento,
                payload=evento.to_dict(),
                id_evento_externo=id_evento,
                # O PaymentIntent só existe depois que o cliente confirma o
                # pagamento (completed/async_*); em "expired" vem nulo.
                id_transacao_externo=objeto.get("payment_intent") or "",
            )

        if tipo_evento in _EVENTOS_ESTORNO_DISPUTA:
            # Um Refund não herda o metadata do Charge/PaymentIntent (ao
            # contrário do Charge, que herda do PaymentIntent) — por isso,
            # para os eventos de Refund, buscamos o Charge na API uma única
            # vez e o usamos tanto para resolver o pagamento_id quanto para
            # saber se o estorno é parcial ou total (Charge.refunded).
            charge = (
                self._carregar_charge_do_refund(objeto)
                if tipo_evento in _EVENTOS_REFUND
                else None
            )
            pagamento_id = self._resolver_pagamento_id(
                tipo_evento, objeto, charge=charge
            )
            if pagamento_id is None:
                # Sem o metadata esperado não há como saber a qual Pagamento
                # o evento se refere; ignoramos em vez de falhar o webhook
                # inteiro (a Stripe reenviaria o mesmo evento indefinidamente).
                return EventoWebhook(
                    id_externo="",
                    status=Pagamento.Status.PENDENTE,
                    tipo_evento=tipo_evento,
                    payload={},
                    ignorar=True,
                )
            return EventoWebhook(
                id_externo="",
                pagamento_id=pagamento_id,
                status=self._status_da_disputa(tipo_evento, objeto, charge=charge),
                tipo_evento=tipo_evento,
                payload=evento.to_dict(),
                id_evento_externo=id_evento,
            )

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

    @staticmethod
    def _status_da_sessao(tipo_evento: str, objeto: dict) -> str:
        if tipo_evento == "checkout.session.completed":
            # "completed" pode significar pagamento imediato (payment_status
            # "paid") ou início de um método de pagamento assíncrono (ex.:
            # boleto), cujo resultado só chega depois em
            # async_payment_succeeded/failed.
            if objeto.get("payment_status") == "unpaid":
                return Pagamento.Status.PENDENTE
            return Pagamento.Status.APROVADO
        return _EVENTOS_CHECKOUT_PARA_STATUS.get(tipo_evento, Pagamento.Status.PENDENTE)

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
            if objeto.get("status") != "succeeded":
                # Estorno ainda pendente (ex.: reembolso via boleto/pix pode
                # levar dias) ou cancelado: nenhum valor saiu de fato, o
                # pagamento continua válido. Se um estorno pendente depois
                # for concluído ou falhar, a Stripe envia um novo
                # "refund.updated"/"refund.failed" refletindo o status final.
                return Pagamento.Status.APROVADO
            if charge is not None and charge.get("refunded"):
                return Pagamento.Status.ESTORNADO
            # Estorno parcial (Charge.refunded continua False): mantém o
            # pagamento aprovado — só um estorno que zera o valor cobrado
            # justifica revogar o acesso ao conteúdo comprado.
            return Pagamento.Status.APROVADO
        if tipo_evento == "charge.dispute.created":
            return Pagamento.Status.EM_DISPUTA
        # charge.dispute.closed: a disputa foi decidida. "lost" significa que
        # o chargeback se confirmou (dinheiro revertido); "won"/"warning_closed"
        # significam que o pagamento continua válido.
        if objeto.get("status") in _STATUS_DISPUTA_A_FAVOR_DO_LOJISTA:
            return Pagamento.Status.APROVADO
        return Pagamento.Status.ESTORNADO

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

    def _resolver_pagamento_id(
        self,
        tipo_evento: str,
        objeto: dict,
        *,
        charge: dict | None = None,
    ) -> int | None:
        """Resolve o pk do Pagamento a partir do metadata de `pagamento_id`
        definido em `criar_cobranca` (payment_intent_data.metadata).

        Um Charge criado a partir de um PaymentIntent herda o metadata do
        PaymentIntent. Nem um Refund nem um Dispute herdam esse metadata —
        só a referência ao Charge/PaymentIntent — por isso, para esses
        eventos, é preciso buscar o Charge/PaymentIntent na API para ler o
        metadata (ver `_carregar_charge_do_refund` para o caso de Refund).
        """
        if tipo_evento in _EVENTOS_REFUND:
            metadata = (charge or {}).get("metadata") or {}
            pagamento_id = metadata.get("pagamento_id")
            return int(pagamento_id) if pagamento_id is not None else None

        metadata = objeto.get("metadata") or {}
        pagamento_id = metadata.get("pagamento_id")

        if pagamento_id is None and tipo_evento.startswith("charge.dispute."):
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
                pagamento_id = (payment_intent.metadata or {}).get("pagamento_id")

        return int(pagamento_id) if pagamento_id is not None else None
