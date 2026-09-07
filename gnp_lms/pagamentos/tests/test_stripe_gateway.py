from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from gnp_lms.pagamentos.gateways.stripe_gateway import StripeGateway
from gnp_lms.pagamentos.models import Pagamento


class _FakeStripeObject(dict):
    """Simula um objeto do SDK da Stripe: acessível como dict e com to_dict()."""

    def to_dict(self):
        return dict(self)


def _fake_evento(tipo_evento: str, objeto: dict) -> _FakeStripeObject:
    return _FakeStripeObject(
        {"type": tipo_evento, "data": {"object": _FakeStripeObject(objeto)}}
    )


def _gateway_com_evento(evento: _FakeStripeObject, payment_intent_metadata: dict | None = None):
    gateway = StripeGateway()
    gateway._client.construct_event = lambda *args, **kwargs: evento  # noqa: SLF001
    if payment_intent_metadata is not None:
        gateway._client.v1.payment_intents.retrieve = lambda *_args, **_kwargs: SimpleNamespace(
            metadata=payment_intent_metadata
        )
    return gateway


def _fake_request():
    return SimpleNamespace(headers={"Stripe-Signature": "assinatura-fake"}, body=b"{}")


class TestCheckoutSessionRegressao:
    """Garante que a reestruturação de processar_webhook não quebrou o
    caminho já existente de checkout.session.*."""

    def test_completed_com_pagamento_ja_efetuado_aprova(self):
        evento = _fake_evento(
            "checkout.session.completed",
            {"id": "cs_1", "payment_status": "paid"},
        )
        gateway = _gateway_com_evento(evento)

        resultado = gateway.processar_webhook(_fake_request())

        assert resultado.status == Pagamento.Status.APROVADO
        assert resultado.id_externo == "cs_1"
        assert resultado.pagamento_id is None
        assert not resultado.ignorar

    def test_completed_pagamento_assincrono_ainda_nao_pago_fica_pendente(self):
        evento = _fake_evento(
            "checkout.session.completed",
            {"id": "cs_2", "payment_status": "unpaid"},
        )
        gateway = _gateway_com_evento(evento)

        resultado = gateway.processar_webhook(_fake_request())

        assert resultado.status == Pagamento.Status.PENDENTE


class TestEstornoEDisputa:
    def test_charge_refunded_estorna_usando_metadata_do_proprio_charge(self):
        evento = _fake_evento(
            "charge.refunded",
            {"id": "ch_1", "metadata": {"pagamento_id": "42"}},
        )
        gateway = _gateway_com_evento(evento)

        resultado = gateway.processar_webhook(_fake_request())

        assert not resultado.ignorar
        assert resultado.status == Pagamento.Status.ESTORNADO
        assert resultado.pagamento_id == 42

    def test_charge_refunded_sem_metadata_e_ignorado(self):
        evento = _fake_evento("charge.refunded", {"id": "ch_2", "metadata": {}})
        gateway = _gateway_com_evento(evento)

        resultado = gateway.processar_webhook(_fake_request())

        assert resultado.ignorar

    def test_dispute_created_marca_em_disputa_resolvendo_via_payment_intent(self):
        evento = _fake_evento(
            "charge.dispute.created",
            {"id": "dp_1", "payment_intent": "pi_1"},
        )
        gateway = _gateway_com_evento(evento, payment_intent_metadata={"pagamento_id": "7"})

        resultado = gateway.processar_webhook(_fake_request())

        assert not resultado.ignorar
        assert resultado.status == Pagamento.Status.EM_DISPUTA
        assert resultado.pagamento_id == 7

    def test_dispute_closed_lost_estorna(self):
        evento = _fake_evento(
            "charge.dispute.closed",
            {"id": "dp_2", "status": "lost", "payment_intent": "pi_2"},
        )
        gateway = _gateway_com_evento(evento, payment_intent_metadata={"pagamento_id": "9"})

        resultado = gateway.processar_webhook(_fake_request())

        assert resultado.status == Pagamento.Status.ESTORNADO
        assert resultado.pagamento_id == 9

    def test_dispute_closed_won_volta_a_aprovado(self):
        evento = _fake_evento(
            "charge.dispute.closed",
            {"id": "dp_3", "status": "won", "payment_intent": "pi_3"},
        )
        gateway = _gateway_com_evento(evento, payment_intent_metadata={"pagamento_id": "9"})

        resultado = gateway.processar_webhook(_fake_request())

        assert resultado.status == Pagamento.Status.APROVADO

    def test_dispute_closed_warning_closed_volta_a_aprovado(self):
        evento = _fake_evento(
            "charge.dispute.closed",
            {"id": "dp_4", "status": "warning_closed", "payment_intent": "pi_4"},
        )
        gateway = _gateway_com_evento(evento, payment_intent_metadata={"pagamento_id": "9"})

        resultado = gateway.processar_webhook(_fake_request())

        assert resultado.status == Pagamento.Status.APROVADO

    def test_dispute_sem_payment_intent_resolvivel_e_ignorado(self):
        evento = _fake_evento(
            "charge.dispute.created",
            {"id": "dp_5", "payment_intent": "pi_5"},
        )
        gateway = _gateway_com_evento(evento, payment_intent_metadata={})

        resultado = gateway.processar_webhook(_fake_request())

        assert resultado.ignorar


class TestTipoDeEventoNaoTratado:
    def test_evento_desconhecido_e_ignorado(self):
        evento = _fake_evento("customer.created", {"id": "cus_1"})
        gateway = _gateway_com_evento(evento)

        resultado = gateway.processar_webhook(_fake_request())

        assert resultado.ignorar


def test_signature_verification_error_e_convertida_em_webhook_invalido():
    """WebhookInvalido é a única exceção que as views de pagamentos
    conhecem — o SDK da Stripe nunca deve vazar para fora do gateway."""
    import stripe

    from gnp_lms.pagamentos.gateways import WebhookInvalido

    gateway = StripeGateway()

    def _levanta(*_args, **_kwargs):
        raise stripe.SignatureVerificationError("assinatura inválida", "sig_header")

    with patch.object(gateway._client, "construct_event", _levanta):
        try:
            gateway.processar_webhook(_fake_request())
        except WebhookInvalido:
            pass
        else:
            msg = "Esperava WebhookInvalido"
            raise AssertionError(msg)
