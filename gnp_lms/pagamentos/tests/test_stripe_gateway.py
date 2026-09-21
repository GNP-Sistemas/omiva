from __future__ import annotations

import logging
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import pytest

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


def _gateway_com_evento(
    evento: _FakeStripeObject,
    payment_intent_metadata: dict | None = None,
    charge: dict | None = None,
):
    gateway = StripeGateway()
    gateway._client.construct_event = lambda *args, **kwargs: evento  # noqa: SLF001
    if payment_intent_metadata is not None:
        gateway._client.v1.payment_intents.retrieve = lambda *_args, **_kwargs: (
            SimpleNamespace(metadata=payment_intent_metadata)
        )
    if charge is not None:
        gateway._client.v1.charges.retrieve = lambda *_args, **_kwargs: (
            _FakeStripeObject(charge)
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
        evento["id"] = "evt_cs_1"
        gateway = _gateway_com_evento(evento)

        resultado = gateway.processar_webhook(_fake_request())

        assert resultado.status == Pagamento.Status.APROVADO
        assert resultado.id_externo == "cs_1"
        assert resultado.id_evento_externo == "evt_cs_1"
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
    def test_charge_refunded_sozinho_e_ignorado(self):
        """Estorno é detectado via "refund.updated", não "charge.refunded"
        (ver comentário de _EVENTOS_ESTORNO_DISPUTA em stripe_gateway.py) —
        "charge.refunded" continua chegando (habilitado no endpoint por
        compatibilidade), mas deve ser ignorado."""
        evento = _fake_evento(
            "charge.refunded",
            {"id": "ch_1", "metadata": {"pagamento_id": "42"}},
        )
        gateway = _gateway_com_evento(evento)

        resultado = gateway.processar_webhook(_fake_request())

        assert resultado.ignorar

    def test_refund_updated_total_estorna_buscando_metadata_via_charge(self):
        evento = _fake_evento(
            "refund.updated",
            {"id": "re_1", "status": "succeeded", "charge": "ch_1"},
        )
        gateway = _gateway_com_evento(
            evento,
            charge={"id": "ch_1", "refunded": True, "metadata": {"pagamento_id": "42"}},
        )

        resultado = gateway.processar_webhook(_fake_request())

        assert not resultado.ignorar
        assert resultado.status == Pagamento.Status.ESTORNADO
        assert resultado.pagamento_id == 42

    def test_refund_updated_parcial_mantem_aprovado(self):
        """Um estorno parcial (Charge.refunded ainda False) não deve
        revogar o acesso ao conteúdo comprado."""
        evento = _fake_evento(
            "refund.updated",
            {"id": "re_2", "status": "succeeded", "charge": "ch_2"},
        )
        gateway = _gateway_com_evento(
            evento,
            charge={
                "id": "ch_2",
                "refunded": False,
                "metadata": {"pagamento_id": "43"},
            },
        )

        resultado = gateway.processar_webhook(_fake_request())

        assert not resultado.ignorar
        assert resultado.status == Pagamento.Status.APROVADO
        assert resultado.pagamento_id == 43

    def test_refund_updated_pendente_mantem_aprovado(self):
        """Um estorno que ainda não foi concluído (ex.: reembolso via boleto/
        pix) não deve mudar o status enquanto o resultado final não chega
        em um novo "refund.updated"."""
        evento = _fake_evento(
            "refund.updated",
            {"id": "re_3", "status": "pending", "charge": "ch_3"},
        )
        gateway = _gateway_com_evento(
            evento,
            charge={
                "id": "ch_3",
                "refunded": False,
                "metadata": {"pagamento_id": "44"},
            },
        )

        resultado = gateway.processar_webhook(_fake_request())

        assert resultado.status == Pagamento.Status.APROVADO

    def test_refund_updated_que_falhou_mantem_aprovado(self):
        evento = _fake_evento(
            "refund.updated",
            {"id": "re_4", "status": "failed", "charge": "ch_4"},
        )
        gateway = _gateway_com_evento(
            evento,
            charge={
                "id": "ch_4",
                "refunded": False,
                "metadata": {"pagamento_id": "45"},
            },
        )

        resultado = gateway.processar_webhook(_fake_request())

        assert resultado.status == Pagamento.Status.APROVADO

    def test_refund_created_total_estorna(self):
        """Estorno de cartão nasce "succeeded" em refund.created e pode
        nunca gerar refund.updated — precisa revogar o acesso já aqui."""
        evento = _fake_evento(
            "refund.created",
            {"id": "re_10", "status": "succeeded", "charge": "ch_10"},
        )
        gateway = _gateway_com_evento(
            evento,
            charge={
                "id": "ch_10",
                "refunded": True,
                "metadata": {"pagamento_id": "50"},
            },
        )

        resultado = gateway.processar_webhook(_fake_request())

        assert not resultado.ignorar
        assert resultado.status == Pagamento.Status.ESTORNADO
        assert resultado.pagamento_id == 50

    def test_refund_created_parcial_mantem_aprovado(self):
        evento = _fake_evento(
            "refund.created",
            {"id": "re_11", "status": "succeeded", "charge": "ch_11"},
        )
        gateway = _gateway_com_evento(
            evento,
            charge={
                "id": "ch_11",
                "refunded": False,
                "metadata": {"pagamento_id": "51"},
            },
        )

        resultado = gateway.processar_webhook(_fake_request())

        assert resultado.status == Pagamento.Status.APROVADO
        assert resultado.pagamento_id == 51

    def test_refund_created_pendente_mantem_aprovado(self):
        """Reembolso assíncrono (boleto/pix) nasce "pending": o resultado
        chega depois em refund.updated/refund.failed."""
        evento = _fake_evento(
            "refund.created",
            {"id": "re_12", "status": "pending", "charge": "ch_12"},
        )
        gateway = _gateway_com_evento(
            evento,
            charge={
                "id": "ch_12",
                "refunded": True,
                "metadata": {"pagamento_id": "52"},
            },
        )

        resultado = gateway.processar_webhook(_fake_request())

        assert resultado.status == Pagamento.Status.APROVADO

    def test_refund_failed_mantem_aprovado_e_loga_warning(self, caplog):
        evento = _fake_evento(
            "refund.failed",
            {
                "id": "re_13",
                "status": "failed",
                "charge": "ch_13",
                "failure_reason": "expired_or_canceled_card",
            },
        )
        gateway = _gateway_com_evento(
            evento,
            charge={
                "id": "ch_13",
                "refunded": True,
                "metadata": {"pagamento_id": "53"},
            },
        )

        with caplog.at_level(
            logging.WARNING, logger="gnp_lms.pagamentos.gateways.stripe_gateway"
        ):
            resultado = gateway.processar_webhook(_fake_request())

        assert not resultado.ignorar
        assert resultado.status == Pagamento.Status.APROVADO
        assert resultado.pagamento_id == 53
        assert "re_13" in caplog.text

    def test_evento_carrega_id_evento_externo(self):
        evento = _fake_evento(
            "refund.created", {"id": "re_14", "status": "succeeded", "charge": "ch_14"}
        )
        evento["id"] = "evt_14"
        gateway = _gateway_com_evento(
            evento,
            charge={
                "id": "ch_14",
                "refunded": True,
                "metadata": {"pagamento_id": "54"},
            },
        )

        resultado = gateway.processar_webhook(_fake_request())

        assert resultado.id_evento_externo == "evt_14"

    def test_refund_updated_sem_metadata_no_charge_e_ignorado(self):
        evento = _fake_evento(
            "refund.updated",
            {"id": "re_5", "status": "succeeded", "charge": "ch_5"},
        )
        gateway = _gateway_com_evento(
            evento,
            charge={"id": "ch_5", "refunded": True, "metadata": {}},
        )

        resultado = gateway.processar_webhook(_fake_request())

        assert resultado.ignorar

    def test_dispute_created_marca_em_disputa_resolvendo_via_payment_intent(self):
        evento = _fake_evento(
            "charge.dispute.created",
            {"id": "dp_1", "payment_intent": "pi_1"},
        )
        gateway = _gateway_com_evento(
            evento, payment_intent_metadata={"pagamento_id": "7"}
        )

        resultado = gateway.processar_webhook(_fake_request())

        assert not resultado.ignorar
        assert resultado.status == Pagamento.Status.EM_DISPUTA
        assert resultado.pagamento_id == 7

    def test_dispute_closed_lost_estorna(self):
        evento = _fake_evento(
            "charge.dispute.closed",
            {"id": "dp_2", "status": "lost", "payment_intent": "pi_2"},
        )
        gateway = _gateway_com_evento(
            evento, payment_intent_metadata={"pagamento_id": "9"}
        )

        resultado = gateway.processar_webhook(_fake_request())

        assert resultado.status == Pagamento.Status.ESTORNADO
        assert resultado.pagamento_id == 9

    def test_dispute_closed_won_volta_a_aprovado(self):
        evento = _fake_evento(
            "charge.dispute.closed",
            {"id": "dp_3", "status": "won", "payment_intent": "pi_3"},
        )
        gateway = _gateway_com_evento(
            evento, payment_intent_metadata={"pagamento_id": "9"}
        )

        resultado = gateway.processar_webhook(_fake_request())

        assert resultado.status == Pagamento.Status.APROVADO

    def test_dispute_closed_warning_closed_volta_a_aprovado(self):
        evento = _fake_evento(
            "charge.dispute.closed",
            {"id": "dp_4", "status": "warning_closed", "payment_intent": "pi_4"},
        )
        gateway = _gateway_com_evento(
            evento, payment_intent_metadata={"pagamento_id": "9"}
        )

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

    def test_erro_da_stripe_ao_buscar_charge_do_refund_propaga_e_loga(self, caplog):
        """Diferente de criar_cobranca/estornar/consultar_status, o webhook
        não converte StripeError em exceção de domínio: precisa propagar
        para a view responder 500 e a Stripe reentregar o evento depois
        (engolir o erro arriscaria um estorno nunca aplicado)."""
        import stripe

        evento = _fake_evento(
            "refund.updated",
            {"id": "re_9", "status": "succeeded", "charge": "ch_9"},
        )
        gateway = StripeGateway()
        gateway._client.construct_event = lambda *a, **k: evento  # noqa: SLF001

        def _falha(*_a, **_k):
            raise stripe.APIConnectionError("falha de rede")

        gateway._client.v1.charges.retrieve = _falha  # noqa: SLF001

        with caplog.at_level(logging.ERROR):
            with pytest.raises(stripe.APIConnectionError):
                gateway.processar_webhook(_fake_request())

        assert "ch_9" in caplog.text

    def test_erro_da_stripe_ao_buscar_payment_intent_da_disputa_propaga_e_loga(
        self, caplog
    ):
        import stripe

        evento = _fake_evento(
            "charge.dispute.created",
            {"id": "dp_9", "payment_intent": "pi_9"},
        )
        gateway = StripeGateway()
        gateway._client.construct_event = lambda *a, **k: evento  # noqa: SLF001

        def _falha(*_a, **_k):
            raise stripe.APIConnectionError("falha de rede")

        gateway._client.v1.payment_intents.retrieve = _falha  # noqa: SLF001

        with caplog.at_level(logging.ERROR):
            with pytest.raises(stripe.APIConnectionError):
                gateway.processar_webhook(_fake_request())

        assert "pi_9" in caplog.text


def _fake_pagamento(
    *, pk=1, pedido_id=10, valor=100, email="cliente@example.com", id_externo=""
):
    return SimpleNamespace(
        pk=pk,
        pedido_id=pedido_id,
        valor=valor,
        id_externo=id_externo,
        pedido=SimpleNamespace(usuario=SimpleNamespace(email=email)),
    )


class TestCriarCobranca:
    """Erros da Stripe ao criar a cobrança (rede, autenticação, requisição
    inválida, rate limit, etc.) nunca devem vazar como exceção do SDK — a
    view só conhece CobrancaFalhou."""

    def test_erro_da_stripe_vira_cobranca_falhou(self):
        import stripe

        from gnp_lms.pagamentos.gateways import CobrancaFalhou

        gateway = StripeGateway()

        def _levanta(*_args, **_kwargs):
            raise stripe.APIConnectionError("falha de rede")

        with patch.object(gateway._client.v1.checkout.sessions, "create", _levanta):
            try:
                gateway.criar_cobranca(_fake_pagamento(), "https://example.com/retorno")
            except CobrancaFalhou:
                pass
            else:
                msg = "Esperava CobrancaFalhou"
                raise AssertionError(msg)

    def test_unit_amount_e_convertido_com_para_centavos(self):
        """`unit_amount` precisa vir de `para_centavos` (arredondamento
        explícito), não de um `int(valor * 100)` que trunca — ver issue
        #110. Decimal("12.345") é o caso que expõe a diferença: um valor não
        quantizado (ex.: resultado de um cálculo de desconto em memória)
        truncaria para 1234 centavos; o correto é 1235."""
        chamadas = []

        def _create(params, options=None):
            chamadas.append(params)
            return SimpleNamespace(id="cs_1", client_secret="secret_1")

        gateway = StripeGateway()
        gateway._client.v1.checkout.sessions.create = _create  # noqa: SLF001

        gateway.criar_cobranca(
            _fake_pagamento(valor=Decimal("12.345")), "https://example.com/retorno"
        )

        unit_amount = chamadas[0]["line_items"][0]["price_data"]["unit_amount"]
        assert unit_amount == 1235

    def test_unit_amount_com_valor_ja_quantizado(self):
        chamadas = []

        def _create(params, options=None):
            chamadas.append(params)
            return SimpleNamespace(id="cs_1", client_secret="secret_1")

        gateway = StripeGateway()
        gateway._client.v1.checkout.sessions.create = _create  # noqa: SLF001

        gateway.criar_cobranca(
            _fake_pagamento(valor=Decimal("199.90")), "https://example.com/retorno"
        )

        unit_amount = chamadas[0]["line_items"][0]["price_data"]["unit_amount"]
        assert unit_amount == 19990


class TestRecuperarCobranca:
    def _gateway(self, session=None, *, erro=None):
        gateway = StripeGateway()
        expiradas = []

        def _retrieve(*_args, **_kwargs):
            if erro is not None:
                raise erro
            return session

        def _expire(sid, *_args, **kwargs):
            expiradas.append((sid, kwargs.get("options")))

        gateway._client.v1.checkout.sessions.retrieve = _retrieve  # noqa: SLF001
        gateway._client.v1.checkout.sessions.expire = _expire  # noqa: SLF001
        return gateway, expiradas

    def test_sessao_aberta_com_client_secret_e_reaproveitada(self):
        gateway, expiradas = self._gateway(
            SimpleNamespace(id="cs_1", status="open", client_secret="cs_1_secret")
        )

        cobranca = gateway.recuperar_cobranca(_fake_pagamento(id_externo="cs_1"))

        assert cobranca is not None
        assert cobranca.id_externo == "cs_1"
        assert cobranca.client_secret == "cs_1_secret"
        assert expiradas == []

    @pytest.mark.parametrize("status", ["expired", "complete"])
    def test_sessao_encerrada_nao_e_reaproveitada(self, status):
        gateway, expiradas = self._gateway(
            SimpleNamespace(id="cs_2", status=status, client_secret="cs_2_secret")
        )

        assert gateway.recuperar_cobranca(_fake_pagamento(id_externo="cs_2")) is None
        assert expiradas == []

    def test_sessao_aberta_sem_client_secret_e_expirada(self):
        """Fallback: se o retrieve não devolver client_secret, expira a
        sessão antiga antes de a view criar uma nova — nunca duas abertas."""
        gateway, expiradas = self._gateway(
            SimpleNamespace(id="cs_3", status="open", client_secret=None)
        )

        assert (
            gateway.recuperar_cobranca(
                _fake_pagamento(pk=1, id_externo="cs_3")
            )
            is None
        )
        assert expiradas == [
            ("cs_3", {"idempotency_key": "pagamento-1-checkout-expire"})
        ]

    def test_erro_da_stripe_vira_cobranca_falhou(self):
        import stripe

        from gnp_lms.pagamentos.gateways import CobrancaFalhou

        gateway, _expiradas = self._gateway(
            erro=stripe.APIConnectionError("falha de rede")
        )

        with pytest.raises(CobrancaFalhou):
            gateway.recuperar_cobranca(_fake_pagamento(id_externo="cs_4"))


class TestConsultarStatus:
    @pytest.mark.parametrize(
        ("status", "payment_status", "esperado"),
        [
            ("complete", "paid", Pagamento.Status.APROVADO),
            ("complete", "unpaid", Pagamento.Status.PENDENTE),
            ("complete", "no_payment_required", Pagamento.Status.PENDENTE),
            ("expired", "unpaid", Pagamento.Status.CANCELADO),
            ("expired", "paid", Pagamento.Status.CANCELADO),
            ("open", "unpaid", Pagamento.Status.PENDENTE),
        ],
    )
    def test_mapeia_status_da_sessao(self, status, payment_status, esperado):
        gateway = StripeGateway()
        gateway._client.v1.checkout.sessions.retrieve = lambda *_a, **_k: (
            SimpleNamespace(  # noqa: SLF001
                id="cs_1", status=status, payment_status=payment_status
            )
        )

        assert gateway.consultar_status(_fake_pagamento(id_externo="cs_1")) == esperado

    def test_erro_da_stripe_vira_consulta_falhou(self):
        import stripe

        from gnp_lms.pagamentos.gateways import ConsultaFalhou

        gateway = StripeGateway()

        def _levanta(*_a, **_k):
            raise stripe.APIConnectionError("falha de rede")

        with (
            patch.object(gateway._client.v1.checkout.sessions, "retrieve", _levanta),
            pytest.raises(ConsultaFalhou),
        ):
            gateway.consultar_status(_fake_pagamento(id_externo="cs_2"))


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


class TestIdTransacao:
    def test_checkout_completed_traz_o_payment_intent(self):
        evento = _fake_evento(
            "checkout.session.completed",
            {"id": "cs_pi", "payment_status": "paid", "payment_intent": "pi_123"},
        )
        gateway = _gateway_com_evento(evento)

        resultado = gateway.processar_webhook(_fake_request())

        assert resultado.id_transacao_externo == "pi_123"

    def test_checkout_expired_sem_payment_intent_vem_vazio(self):
        evento = _fake_evento(
            "checkout.session.expired",
            {"id": "cs_exp", "payment_status": "unpaid", "payment_intent": None},
        )
        gateway = _gateway_com_evento(evento)

        resultado = gateway.processar_webhook(_fake_request())

        assert resultado.id_transacao_externo == ""

    def test_consultar_id_transacao_le_a_sessao(self):
        gateway = StripeGateway()
        gateway._client.v1.checkout.sessions.retrieve = lambda *_a, **_k: (
            SimpleNamespace(  # noqa: SLF001
                payment_intent="pi_456"
            )
        )

        assert (
            gateway.consultar_id_transacao(SimpleNamespace(pk=1, id_externo="cs_1"))
            == "pi_456"
        )

    def test_consultar_id_transacao_falha_vira_consulta_falhou(self):
        import stripe

        from gnp_lms.pagamentos.gateways import ConsultaFalhou

        def _falha(*_a, **_k):
            raise stripe.APIConnectionError("rede")

        gateway = StripeGateway()
        gateway._client.v1.checkout.sessions.retrieve = _falha  # noqa: SLF001

        with pytest.raises(ConsultaFalhou):
            gateway.consultar_id_transacao(SimpleNamespace(pk=1, id_externo="cs_1"))


class TestEstornar:
    @staticmethod
    def _pagamento():
        return SimpleNamespace(pk=7, pedido_id=3, id_transacao_externo="pi_7")

    def test_cria_refund_total_idempotente_e_devolve_o_id(self):
        chamadas = []

        def _create(params, options=None):
            chamadas.append((params, options))
            return SimpleNamespace(id="re_7")

        gateway = StripeGateway()
        gateway._client.v1.refunds.create = _create  # noqa: SLF001

        assert gateway.estornar(self._pagamento()) == "re_7"
        assert gateway.estornar(self._pagamento()) == "re_7"

        assert len(chamadas) == 2
        params, options = chamadas[0]
        assert params == {
            "payment_intent": "pi_7",
            "metadata": {"pagamento_id": "7", "pedido_id": "3"},
        }
        assert "amount" not in params  # total, não parcial
        assert options == {"idempotency_key": "pagamento-7-refund-total"}
        assert (
            chamadas[1] == chamadas[0]
        )  # mesma chave: a Stripe devolve o mesmo Refund

    def test_erro_da_stripe_vira_estorno_falhou(self):
        import stripe

        from gnp_lms.pagamentos.gateways import EstornoFalhou

        def _falha(*_a, **_k):
            raise stripe.InvalidRequestError(
                "charge_already_refunded", "payment_intent"
            )

        gateway = StripeGateway()
        gateway._client.v1.refunds.create = _falha  # noqa: SLF001

        with pytest.raises(EstornoFalhou):
            gateway.estornar(self._pagamento())


class TestRetryDeRede:
    """issue #113: o cliente é configurado com max_network_retries=2, então
    uma falha de conexão isolada (timeout, reset, DNS) deve ser repetida
    automaticamente pelo próprio SDK, sem propagar como erro — a
    idempotency_key de criar_cobranca garante que a repetição não crie uma
    segunda Checkout Session.

    O mock aqui é no nível mais baixo do SDK (RequestsClient.request, quem
    de fato faz a chamada HTTP) para exercitar o laço de retry real do
    stripe-python (stripe._http_client._request_with_retries_internal),
    e não apenas os métodos de `_client.v1.*` usados nos demais testes
    deste arquivo.
    """

    def test_falha_de_conexao_isolada_e_repetida_e_a_cobranca_e_criada(self):
        import json

        import stripe

        gateway = StripeGateway()
        http_client = gateway._client._requestor._client  # noqa: SLF001
        tentativas = []

        def _request_com_uma_falha(method, url, headers, post_data=None):
            tentativas.append((method, url))
            if len(tentativas) == 1:
                raise stripe.APIConnectionError(
                    "falha de rede simulada", should_retry=True
                )
            corpo = json.dumps(
                {
                    "id": "cs_retry_1",
                    "object": "checkout.session",
                    "client_secret": "secret_retry_1",
                }
            ).encode("utf-8")
            return corpo, 200, {}

        http_client.request = _request_com_uma_falha

        cobranca = gateway.criar_cobranca(
            _fake_pagamento(pk=99), "https://example.com/retorno"
        )

        assert len(tentativas) == 2  # 1ª falhou, 2ª (retry) teve sucesso
        assert cobranca.id_externo == "cs_retry_1"
        assert cobranca.client_secret == "secret_retry_1"

    def test_falha_de_conexao_persistente_esgota_as_tentativas_e_vira_cobranca_falhou(
        self,
    ):
        """max_network_retries=2: a 1ª tentativa + 2 retries (3 chamadas no
        total) precisam falhar antes de desistir."""
        import stripe

        from gnp_lms.pagamentos.gateways import CobrancaFalhou

        gateway = StripeGateway()
        http_client = gateway._client._requestor._client  # noqa: SLF001
        tentativas = []

        def _sempre_falha(method, url, headers, post_data=None):
            tentativas.append((method, url))
            raise stripe.APIConnectionError(
                "falha de rede simulada", should_retry=True
            )

        http_client.request = _sempre_falha

        with pytest.raises(CobrancaFalhou):
            gateway.criar_cobranca(
                _fake_pagamento(pk=98), "https://example.com/retorno"
            )

        assert len(tentativas) == 3  # tentativa original + 2 retries
