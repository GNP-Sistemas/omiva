import stripe
from django.conf import settings

from gnp_lms.pagamentos.gateways.base import CobrancaCriada
from gnp_lms.pagamentos.gateways.base import EventoWebhook
from gnp_lms.pagamentos.gateways.base import PagamentoGateway
from gnp_lms.pagamentos.gateways.base import WebhookInvalido
from gnp_lms.pagamentos.models import Pagamento

# Eventos de checkout.session cujo status final não depende de outros campos
# do payload (ao contrário de "completed", que pode significar pagamento
# aprovado ou ainda pendente — ver StripeGateway._status_da_sessao).
_EVENTOS_CHECKOUT_PARA_STATUS = {
    "checkout.session.async_payment_succeeded": Pagamento.Status.APROVADO,
    "checkout.session.async_payment_failed": Pagamento.Status.RECUSADO,
    "checkout.session.expired": Pagamento.Status.CANCELADO,
}

# Eventos de estorno/disputa: chegam sobre o Charge ou o Dispute da Stripe,
# não sobre a checkout session — por isso são tratados à parte de
# _EVENTOS_CHECKOUT_PARA_STATUS (ver _status_da_disputa para "closed").
_EVENTOS_ESTORNO_DISPUTA = {
    "charge.refunded",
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
        self._client = stripe.StripeClient(settings.STRIPE_API_KEY)

    def criar_cobranca(self, pagamento: Pagamento, return_url: str) -> CobrancaCriada:
        metadata = {
            "pagamento_id": str(pagamento.pk),
            "pedido_id": str(pagamento.pedido_id),
        }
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
                            "unit_amount": int(pagamento.valor * 100),
                            "product_data": {
                                "name": f"Pedido #{pagamento.pedido_id}",
                            },
                        },
                    },
                ],
                "metadata": metadata,
                "payment_intent_data": {"metadata": metadata},
            },
            options={"idempotency_key": f"pagamento-{pagamento.pk}-checkout-session"},
        )
        return CobrancaCriada(id_externo=session.id, client_secret=session.client_secret)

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
        objeto = evento["data"]["object"].to_dict()

        if tipo_evento.startswith("checkout.session."):
            return EventoWebhook(
                id_externo=objeto["id"],
                status=self._status_da_sessao(tipo_evento, objeto),
                tipo_evento=tipo_evento,
                payload=evento.to_dict(),
            )

        if tipo_evento in _EVENTOS_ESTORNO_DISPUTA:
            pagamento_id = self._resolver_pagamento_id(tipo_evento, objeto)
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
                status=self._status_da_disputa(tipo_evento, objeto),
                tipo_evento=tipo_evento,
                payload=evento.to_dict(),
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
    def _status_da_disputa(tipo_evento: str, objeto: dict) -> str:
        if tipo_evento == "charge.refunded":
            return Pagamento.Status.ESTORNADO
        if tipo_evento == "charge.dispute.created":
            return Pagamento.Status.EM_DISPUTA
        # charge.dispute.closed: a disputa foi decidida. "lost" significa que
        # o chargeback se confirmou (dinheiro revertido); "won"/"warning_closed"
        # significam que o pagamento continua válido.
        if objeto.get("status") in _STATUS_DISPUTA_A_FAVOR_DO_LOJISTA:
            return Pagamento.Status.APROVADO
        return Pagamento.Status.ESTORNADO

    def _resolver_pagamento_id(self, tipo_evento: str, objeto: dict) -> int | None:
        """Resolve o pk do Pagamento a partir do metadata de `pagamento_id`
        definido em `criar_cobranca` (payment_intent_data.metadata).

        Um Charge criado a partir de um PaymentIntent herda o metadata do
        PaymentIntent, então em `charge.refunded` o metadata já vem no
        próprio objeto do evento. Um Dispute não carrega esse metadata, só a
        referência ao payment_intent — por isso, para eventos de disputa, é
        preciso buscar o PaymentIntent na API para ler o metadata.
        """
        metadata = objeto.get("metadata") or {}
        pagamento_id = metadata.get("pagamento_id")

        if pagamento_id is None and tipo_evento.startswith("charge.dispute."):
            payment_intent_id = objeto.get("payment_intent")
            if payment_intent_id:
                payment_intent = self._client.v1.payment_intents.retrieve(payment_intent_id)
                pagamento_id = (payment_intent.metadata or {}).get("pagamento_id")

        return int(pagamento_id) if pagamento_id is not None else None
