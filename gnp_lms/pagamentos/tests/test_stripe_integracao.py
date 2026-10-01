"""Testes contra a sandbox da Stripe (API de verdade, sem mocks).

Fora da suíte padrão; rodar com `pytest -m stripe`. Ver a fixture
`_isolar_testes_stripe` em conftest.py.
"""

from __future__ import annotations

import time
from datetime import timedelta

import pytest
from django.utils import timezone

from gnp_lms.pagamentos import services
from gnp_lms.pagamentos.gateways.stripe_gateway import StripeGateway
from gnp_lms.pagamentos.models import Pagamento
from gnp_lms.pagamentos.tests.factories import PagamentoFactory

pytestmark = [pytest.mark.stripe, pytest.mark.django_db]


def _pagamento_aprovado_na_stripe(
    gateway: StripeGateway, payment_method: str = "pm_card_visa"
) -> Pagamento:
    """Pagamento APROVADO com um PaymentIntent pago de verdade na sandbox.

    O Checkout (ui_mode "elements") só é confirmado pelo Stripe.js no
    navegador; aqui o PaymentIntent é criado e confirmado direto pela API,
    com o mesmo metadata que `criar_cobranca` põe em payment_intent_data.
    Os cartões `pm_card_*` são os PaymentMethods de teste da Stripe.
    """
    pagamento = PagamentoFactory(status=Pagamento.Status.APROVADO)
    payment_intent = gateway._client.v1.payment_intents.create(  # noqa: SLF001
        {
            "amount": services.para_centavos(pagamento.valor),
            "currency": services.MOEDA,
            "payment_method": payment_method,
            "confirm": True,
            "automatic_payment_methods": {
                "enabled": True,
                "allow_redirects": "never",
            },
            "metadata": {
                "pagamento_id": str(pagamento.pk),
                "pedido_id": str(pagamento.pedido_id),
            },
        }
    )
    assert payment_intent.status == "succeeded"
    pagamento.id_transacao_externo = payment_intent.id
    pagamento.save(update_fields=["id_transacao_externo"])
    return pagamento


def _aguardar(condicao, *, segundos: int = 60, intervalo: float = 2):
    """Consulta `condicao()` até ela devolver algo verdadeiro: parte do que a
    sandbox faz (abrir disputa, decidir disputa) é assíncrono."""
    limite = time.monotonic() + segundos
    while True:
        resultado = condicao()
        if resultado or time.monotonic() > limite:
            return resultado
        time.sleep(intervalo)


def test_checkout_session_idempotente_e_expiracao():
    gateway = StripeGateway()
    pagamento = PagamentoFactory(id_externo="")
    expira_em = timezone.now() + timedelta(hours=1)

    cobranca = gateway.criar_cobranca(
        pagamento, "https://example.com/retorno", expira_em=expira_em
    )
    # Repetir a criação (duplo clique, retry) devolve a mesma sessão.
    repetida = gateway.criar_cobranca(
        pagamento, "https://example.com/retorno", expira_em=expira_em
    )
    assert repetida.id_externo == cobranca.id_externo

    pagamento.id_externo = cobranca.id_externo
    assert gateway.consultar_status(pagamento).status == Pagamento.Status.PENDENTE

    gateway._client.v1.checkout.sessions.expire(cobranca.id_externo)  # noqa: SLF001
    assert gateway.consultar_status(pagamento).status == Pagamento.Status.CANCELADO


def test_estorno_total_idempotente_e_reconciliado():
    gateway = StripeGateway()
    pagamento = _pagamento_aprovado_na_stripe(gateway)

    refund_id = services.solicitar_estorno_total(
        pagamento.pk, usuario_id=pagamento.pedido.usuario_id
    )
    assert refund_id.startswith("re_")
    # Repetir o estorno (dois operadores, duplo clique) devolve o mesmo Refund.
    assert gateway.estornar(pagamento) == refund_id

    # Sem webhook, quem marca ESTORNADO é a reconciliação.
    assert services.reconciliar_estorno_disputa(pagamento.pk)
    pagamento.refresh_from_db()
    assert pagamento.status == Pagamento.Status.ESTORNADO


def test_disputa_aberta_reconciliada():
    gateway = StripeGateway()
    pagamento = _pagamento_aprovado_na_stripe(gateway, "pm_card_createDispute")

    # A sandbox abre a disputa sozinha, alguns segundos depois da cobrança.
    assert _aguardar(
        lambda: (
            gateway.consultar_estorno_disputa(pagamento) == Pagamento.Status.EM_DISPUTA
        )
    )

    assert services.reconciliar_estorno_disputa(pagamento.pk)
    pagamento.refresh_from_db()
    assert pagamento.status == Pagamento.Status.EM_DISPUTA


@pytest.mark.parametrize(
    ("evidencia", "status_final"),
    [
        ("winning_evidence", Pagamento.Status.APROVADO),
        ("losing_evidence", Pagamento.Status.CHARGEBACK),
    ],
)
def test_disputa_decidida_reconciliada(evidencia, status_final):
    gateway = StripeGateway()
    pagamento = _pagamento_aprovado_na_stripe(gateway, "pm_card_createDispute")
    disputas = gateway._client.v1.disputes  # noqa: SLF001
    disputa = _aguardar(
        lambda: next(
            iter(
                disputas.list({"payment_intent": pagamento.id_transacao_externo}).data
            ),
            None,
        )
    )
    assert disputa is not None
    assert services.reconciliar_estorno_disputa(pagamento.pk)

    # Na sandbox, o texto da evidência decide a disputa: "winning_evidence"
    # ganha e "losing_evidence" perde.
    disputas.update(
        disputa.id, {"evidence": {"uncategorized_text": evidencia}, "submit": True}
    )
    assert _aguardar(
        lambda: gateway.consultar_estorno_disputa(pagamento) == status_final
    )

    assert services.reconciliar_estorno_disputa(pagamento.pk)
    pagamento.refresh_from_db()
    assert pagamento.status == status_final
