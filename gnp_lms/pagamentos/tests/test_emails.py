"""E-mail de pagamento confirmado ao comprador (issue #245): sai uma vez, na
transição para APROVADO, seja qual for a origem, e nunca derruba quem
aprovou."""

from __future__ import annotations

import logging
from decimal import Decimal
from http import HTTPStatus
from smtplib import SMTPException
from unittest.mock import patch

import pytest
from celery.exceptions import Retry
from django.db import transaction
from django.urls import reverse

from gnp_lms.conteudos.tests.factories import ModuloFactory
from gnp_lms.pagamentos import services
from gnp_lms.pagamentos.models import Pagamento
from gnp_lms.pagamentos.models import PagamentoEvento
from gnp_lms.pagamentos.services import aplicar_status
from gnp_lms.pagamentos.tasks import enviar_email_pagamento_confirmado
from gnp_lms.pagamentos.tests.factories import PagamentoFactory
from gnp_lms.pagamentos.tests.test_reconciliacao import GatewayConsultaFake
from gnp_lms.pagamentos.tests.test_views import GatewayFake
from gnp_lms.pagamentos.tests.test_views import _evento
from gnp_lms.pagamentos.tests.test_views import _get_com_gateway
from gnp_lms.pagamentos.tests.test_views import _post_iniciar
from gnp_lms.pagamentos.tests.test_views import _post_webhook
from gnp_lms.pagamentos.tests.test_views import _situacao_concluida
from gnp_lms.vendas.models import PedidoItem

pytestmark = pytest.mark.django_db

Status = Pagamento.Status
ASSUNTO = "Pagamento do pedido #{} confirmado"


@pytest.fixture
def pagamento():
    pagamento = PagamentoFactory(id_externo="cs_1")
    pedido = pagamento.pedido
    modulo = ModuloFactory(nome="Módulo de Teste", preco=Decimal("100.00"))
    PedidoItem.objects.create(pedido=pedido, modulo=modulo, preco=modulo.preco)
    pedido.recalcular_preco()
    return pagamento


def _confirmacoes(mailoutbox, pagamento):
    assunto = ASSUNTO.format(pagamento.pedido.pk)
    return [m for m in mailoutbox if assunto in m.subject]


class TestOrigensDaAprovacao:
    def test_webhook(
        self, client, pagamento, mailoutbox, django_capture_on_commit_callbacks
    ):
        with django_capture_on_commit_callbacks(execute=True):
            response = _post_webhook(
                client, GatewayFake(_evento(pagamento, Status.APROVADO))
            )

        assert response.status_code == HTTPStatus.OK
        (email,) = mailoutbox
        assert email.to == [pagamento.pedido.usuario.email]
        assert email.subject.endswith(ASSUNTO.format(pagamento.pedido.pk))

    def test_pagar_agora_com_a_sessao_concluida(
        self, client, pagamento, mailoutbox, django_capture_on_commit_callbacks
    ):
        client.force_login(pagamento.pedido.usuario)
        gateway = GatewayFake(
            recuperar_concluida=True,
            situacao=_situacao_concluida(pagamento, Status.APROVADO),
        )

        with django_capture_on_commit_callbacks(execute=True):
            _post_iniciar(client, gateway, pagamento.pedido)

        assert len(_confirmacoes(mailoutbox, pagamento)) == 1

    @pytest.mark.parametrize("pagina", ["pedido", "retorno"])
    def test_consulta_ao_abrir_a_pagina(
        self, client, pagamento, pagina, mailoutbox, django_capture_on_commit_callbacks
    ):
        client.force_login(pagamento.pedido.usuario)
        url = (
            reverse("vendas:pedido_detalhar", kwargs={"pk": pagamento.pedido.pk})
            if pagina == "pedido"
            else reverse(
                "pagamentos:pagamento_retorno", kwargs={"pagamento_pk": pagamento.pk}
            )
        )
        gateway = GatewayFake(situacao=_situacao_concluida(pagamento, Status.APROVADO))

        with django_capture_on_commit_callbacks(execute=True):
            _get_com_gateway(client, url, gateway)

        assert len(_confirmacoes(mailoutbox, pagamento)) == 1

    def test_reconciliacao(
        self, pagamento, mailoutbox, django_capture_on_commit_callbacks
    ):
        gateway = GatewayConsultaFake({"cs_1": Status.APROVADO})

        with (
            patch("gnp_lms.pagamentos.services.obter_gateway", return_value=gateway),
            django_capture_on_commit_callbacks(execute=True),
        ):
            assert services.reconciliar_pagamento(pagamento.pk)

        assert len(_confirmacoes(mailoutbox, pagamento)) == 1

    def test_reabertura_de_cancelado_avisa_o_cliente_e_a_equipe(
        self, client, pagamento, mailoutbox, django_capture_on_commit_callbacks
    ):
        Pagamento.objects.filter(pk=pagamento.pk).update(status=Status.CANCELADO)
        pagamento.refresh_from_db()

        with django_capture_on_commit_callbacks(execute=True):
            _post_webhook(client, GatewayFake(_evento(pagamento, Status.APROVADO)))

        assert len(_confirmacoes(mailoutbox, pagamento)) == 1
        assert any("aprovado depois de cancelado" in m.subject for m in mailoutbox)


class TestNaoReenvia:
    def test_webhook_reentregue(
        self, client, pagamento, mailoutbox, django_capture_on_commit_callbacks
    ):
        gateway = GatewayFake(_evento(pagamento, Status.APROVADO, id_evento="evt_dup"))

        with django_capture_on_commit_callbacks(execute=True):
            _post_webhook(client, gateway)
            _post_webhook(client, gateway)

        assert len(mailoutbox) == 1

    def test_outro_evento_de_aprovacao_do_mesmo_pagamento(
        self, client, pagamento, mailoutbox, django_capture_on_commit_callbacks
    ):
        """checkout.session.completed seguido de async_payment_succeeded, ou
        "resend" pelo Dashboard: o segundo evento cai no "mesmo status"."""
        with django_capture_on_commit_callbacks(execute=True):
            _post_webhook(
                client, GatewayFake(_evento(pagamento, Status.APROVADO, id_evento="a"))
            )
            _post_webhook(
                client, GatewayFake(_evento(pagamento, Status.APROVADO, id_evento="b"))
            )

        assert len(mailoutbox) == 1

    def test_aprovacao_repetida(
        self, pagamento, mailoutbox, django_capture_on_commit_callbacks
    ):
        Pagamento.objects.filter(pk=pagamento.pk).update(status=Status.APROVADO)
        pagamento.refresh_from_db()

        with django_capture_on_commit_callbacks(execute=True):
            aplicado = aplicar_status(
                pagamento,
                Status.APROVADO,
                origem=PagamentoEvento.Origem.RECONCILIACAO,
            )

        assert not aplicado
        assert mailoutbox == []

    def test_disputa_ganha(
        self, pagamento, mailoutbox, django_capture_on_commit_callbacks
    ):
        Pagamento.objects.filter(pk=pagamento.pk).update(status=Status.EM_DISPUTA)
        pagamento.refresh_from_db()

        with django_capture_on_commit_callbacks(execute=True):
            assert aplicar_status(
                pagamento, Status.APROVADO, origem=PagamentoEvento.Origem.WEBHOOK
            )

        assert mailoutbox == []

    def test_transacao_desfeita(
        self, pagamento, mailoutbox, django_capture_on_commit_callbacks
    ):
        with django_capture_on_commit_callbacks(execute=True) as callbacks:
            with pytest.raises(RuntimeError), transaction.atomic():
                aplicar_status(
                    pagamento, Status.APROVADO, origem=PagamentoEvento.Origem.WEBHOOK
                )
                raise RuntimeError

        assert callbacks == []
        assert mailoutbox == []

    def test_pagamento_que_deixou_de_estar_aprovado_antes_da_task(
        self, pagamento, mailoutbox
    ):
        Pagamento.objects.filter(pk=pagamento.pk).update(status=Status.ESTORNADO)

        enviar_email_pagamento_confirmado.delay(pagamento.pk)

        assert mailoutbox == []


def _smtp_fora_do_ar():
    return patch(
        "allauth.account.adapter.DefaultAccountAdapter.send_mail",
        side_effect=SMTPException("fora do ar"),
    )


class TestFalhas:
    def test_falha_de_smtp_nao_derruba_o_webhook(
        self, client, pagamento, django_capture_on_commit_callbacks
    ):
        with _smtp_fora_do_ar(), django_capture_on_commit_callbacks(execute=True):
            response = _post_webhook(
                client, GatewayFake(_evento(pagamento, Status.APROVADO))
            )

        assert response.status_code == HTTPStatus.OK
        pagamento.refresh_from_db()
        assert pagamento.status == Status.APROVADO

    @pytest.mark.parametrize(("tentativa", "espera"), [(0, 60), (2, 240)])
    def test_falha_de_smtp_reagenda_com_espera_crescente(
        self, pagamento, tentativa, espera
    ):
        Pagamento.objects.filter(pk=pagamento.pk).update(status=Status.APROVADO)
        tarefa = enviar_email_pagamento_confirmado

        with (
            _smtp_fora_do_ar(),
            patch.object(tarefa, "retry", side_effect=Retry) as retry,
        ):
            resultado = tarefa.apply(
                args=(pagamento.pk,), retries=tentativa, throw=False
            )

        assert resultado.state == "RETRY"
        retry.assert_called_once()
        assert retry.call_args.kwargs["countdown"] == espera
        assert isinstance(retry.call_args.kwargs["exc"], SMTPException)

    def test_esgotadas_as_tentativas_fica_no_log(self, pagamento, caplog):
        Pagamento.objects.filter(pk=pagamento.pk).update(status=Status.APROVADO)
        tarefa = enviar_email_pagamento_confirmado

        with (
            _smtp_fora_do_ar(),
            caplog.at_level(logging.ERROR, logger="gnp_lms.core.emails"),
        ):
            resultado = tarefa.apply(args=(pagamento.pk,), retries=tarefa.max_retries)

        assert resultado.successful()
        assert "Falha ao enviar o e-mail" in caplog.text
        assert f"desistindo após {tarefa.max_retries + 1} tentativas" in caplog.text

    def test_falha_ao_enfileirar_nao_derruba_o_webhook_e_fica_no_log(
        self, client, pagamento, caplog, django_capture_on_commit_callbacks
    ):
        with (
            patch.object(
                enviar_email_pagamento_confirmado,
                "delay",
                side_effect=ConnectionError("broker fora do ar"),
            ),
            caplog.at_level(logging.ERROR, logger="gnp_lms.core.emails"),
            django_capture_on_commit_callbacks(execute=True),
        ):
            response = _post_webhook(
                client, GatewayFake(_evento(pagamento, Status.APROVADO))
            )

        assert response.status_code == HTTPStatus.OK
        assert "Falha ao enfileirar o e-mail" in caplog.text


class TestConteudo:
    def test_resumo_e_link_absoluto_para_meus_conteudos(
        self, pagamento, mailoutbox, settings
    ):
        settings.URL_BASE = "https://cursos.exemplo.com.br"
        Pagamento.objects.filter(pk=pagamento.pk).update(status=Status.APROVADO)

        enviar_email_pagamento_confirmado.delay(pagamento.pk)

        (email,) = mailoutbox
        html = email.alternatives[0].content
        url = "https://cursos.exemplo.com.br" + reverse("conteudos:meus_conteudos")
        for corpo in (email.body, html):
            assert f"pedido #{pagamento.pedido.pk}" in corpo
            assert "Módulo de Teste" in corpo
            assert "R$ 100,00" in corpo
            assert url in corpo
