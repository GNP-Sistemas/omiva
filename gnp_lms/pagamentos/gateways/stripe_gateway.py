import stripe
from django.conf import settings

from gnp_lms.pagamentos.gateways.base import CobrancaCriada
from gnp_lms.pagamentos.gateways.base import EventoWebhook
from gnp_lms.pagamentos.gateways.base import PagamentoGateway
from gnp_lms.pagamentos.gateways.base import WebhookInvalido
from gnp_lms.pagamentos.models import Pagamento

_STATUS_STRIPE_PARA_INTERNO = {
    "succeeded": Pagamento.Status.APROVADO,
    "processing": Pagamento.Status.PENDENTE,
    "requires_payment_method": Pagamento.Status.RECUSADO,
    "requires_action": Pagamento.Status.PENDENTE,
    "requires_confirmation": Pagamento.Status.PENDENTE,
    "canceled": Pagamento.Status.CANCELADO,
}


class StripeGateway(PagamentoGateway):
    """Implementação de PagamentoGateway usando Stripe PaymentIntents."""

    provedor = Pagamento.Provedor.STRIPE

    def __init__(self):
        stripe.api_key = settings.STRIPE_API_KEY

    def criar_cobranca(self, pagamento: Pagamento) -> CobrancaCriada:
        intent = stripe.PaymentIntent.create(
            amount=int(pagamento.valor * 100),
            currency="brl",
            metadata={
                "pagamento_id": str(pagamento.pk),
                "pedido_id": str(pagamento.pedido_id),
            },
        )
        return CobrancaCriada(id_externo=intent.id, client_secret=intent.client_secret)

    def processar_webhook(self, request) -> EventoWebhook:
        assinatura = request.headers.get("Stripe-Signature", "")
        try:
            evento = stripe.Webhook.construct_event(
                request.body,
                assinatura,
                settings.STRIPE_WEBHOOK_SECRET,
            )
        except (ValueError, stripe.SignatureVerificationError) as exc:
            msg = "Assinatura ou payload do webhook Stripe inválido."
            raise WebhookInvalido(msg) from exc

        objeto = evento["data"]["object"]
        status_interno = _STATUS_STRIPE_PARA_INTERNO.get(
            objeto.get("status"),
            Pagamento.Status.PENDENTE,
        )
        return EventoWebhook(
            id_externo=objeto["id"],
            status=status_interno,
            tipo_evento=evento["type"],
            payload=dict(evento),
        )
