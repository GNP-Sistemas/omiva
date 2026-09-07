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
        if not tipo_evento.startswith("checkout.session."):
            # O endpoint deve ser configurado na Stripe para enviar apenas
            # eventos de checkout.session.* (é o objeto cujo id salvamos em
            # Pagamento.id_externo). Ignoramos qualquer outro tipo aqui
            # também, por segurança, em vez de falhar com 404/400.
            return EventoWebhook(
                id_externo="",
                status=Pagamento.Status.PENDENTE,
                tipo_evento=tipo_evento,
                payload={},
                ignorar=True,
            )

        objeto = evento["data"]["object"].to_dict()
        return EventoWebhook(
            id_externo=objeto["id"],
            status=self._status_da_sessao(tipo_evento, objeto),
            tipo_evento=tipo_evento,
            payload=evento.to_dict(),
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
