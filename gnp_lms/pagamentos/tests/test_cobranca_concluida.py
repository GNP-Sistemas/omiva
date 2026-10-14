"""Issue #197: "Pagar agora" depois de a Checkout Session ser concluída
(paga ou boleto/pix aguardando compensação), e a aprovação que chega para
um Pagamento já CANCELADO."""

from __future__ import annotations

import logging
from unittest.mock import patch

import pytest

from gnp_lms.conteudos.models import ModuloUsuario
from gnp_lms.conteudos.tests.factories import ModuloFactory
from gnp_lms.pagamentos import services
from gnp_lms.pagamentos.gateways import ConsultaFalhou
from gnp_lms.pagamentos.gateways import SituacaoCobranca
from gnp_lms.pagamentos.models import Pagamento
from gnp_lms.pagamentos.services import aplicar_status
from gnp_lms.pagamentos.services import sincronizar_cobranca
from gnp_lms.pagamentos.services import sincronizar_cobrancas_do_pedido
from gnp_lms.pagamentos.services import transicao_permitida
from gnp_lms.pagamentos.tests.factories import PagamentoFactory
from gnp_lms.pagamentos.tests.factories import valor_cobrado_de
from gnp_lms.pagamentos.tests.test_reconciliacao import GatewayConsultaFake
from gnp_lms.vendas.models import PedidoItem

pytestmark = pytest.mark.django_db

Status = Pagamento.Status


def _com_modulo(pagamento):
    modulo = ModuloFactory()
    PedidoItem.objects.create(
        pedido=pagamento.pedido, modulo=modulo, preco=modulo.preco
    )
    return modulo


def _tem_acesso(pagamento, modulo):
    return ModuloUsuario.objects.filter(
        usuario=pagamento.pedido.usuario, modulo=modulo
    ).exists()


def _concluida(pagamento, status):
    return SituacaoCobranca(
        status=status, cobrado=valor_cobrado_de(pagamento), concluida=True
    )


class TestReaberturaDeCancelado:
    @pytest.mark.parametrize("origem", ["webhook", "reconciliacao"])
    def test_provedor_pode_reabrir_cancelado_como_aprovado(self, origem):
        assert transicao_permitida(Status.CANCELADO, Status.APROVADO, origem=origem)

    @pytest.mark.parametrize("origem", ["checkout", "admin", ""])
    def test_app_nao_reabre_cancelado(self, origem):
        assert not transicao_permitida(Status.CANCELADO, Status.APROVADO, origem=origem)

    @pytest.mark.parametrize("terminal", [Status.ESTORNADO, Status.CHARGEBACK])
    def test_reabertura_nao_vale_para_estornado_ou_contestado(self, terminal):
        assert not transicao_permitida(terminal, Status.APROVADO, origem="webhook")

    def test_aprovacao_de_cancelado_concede_acesso_e_alerta_a_equipe(
        self, mailoutbox, django_capture_on_commit_callbacks, caplog, settings
    ):
        settings.ADMINS = ["equipe@example.com"]
        cancelado = PagamentoFactory(
            status=Status.CANCELADO, id_externo="cs_antiga", id_transacao_externo="pi_1"
        )
        PagamentoFactory(
            pedido=cancelado.pedido, status=Status.APROVADO, id_externo="cs_nova"
        )
        modulo = _com_modulo(cancelado)

        with (
            django_capture_on_commit_callbacks(execute=True),
            caplog.at_level(logging.WARNING, logger="gnp_lms.pagamentos.services"),
        ):
            aplicado = aplicar_status(
                cancelado,
                Status.APROVADO,
                origem="webhook",
                tipo_evento="checkout.session.completed",
            )

        assert aplicado
        cancelado.refresh_from_db()
        assert cancelado.status == Status.APROVADO
        assert _tem_acesso(cancelado, modulo)
        # O outro é o de pagamento confirmado ao cliente (ver test_emails.py).
        (email,) = [m for m in mailoutbox if m.to == ["equipe@example.com"]]
        assert (
            f"Pagamento #{cancelado.pk} aprovado depois de cancelado" in email.subject
        )
        assert "cs_antiga" in email.body
        assert "cs_nova" in email.body
        assert "checkout.session.completed" in email.body
        (registro,) = [
            r for r in caplog.records if r.name == "gnp_lms.pagamentos.services"
        ]
        assert registro.levelno == logging.WARNING

    def test_email_so_sai_depois_do_commit(
        self, mailoutbox, django_capture_on_commit_callbacks
    ):
        cancelado = PagamentoFactory(status=Status.CANCELADO, id_externo="cs_1")

        with django_capture_on_commit_callbacks(execute=False) as callbacks:
            aplicar_status(cancelado, Status.APROVADO, origem="webhook")

        assert mailoutbox == []
        # O alerta à equipe e o e-mail de pagamento confirmado ao cliente.
        assert len(callbacks) == 2

    def test_falha_no_envio_do_email_nao_desfaz_a_aprovacao(
        self, django_capture_on_commit_callbacks, caplog
    ):
        cancelado = PagamentoFactory(status=Status.CANCELADO, id_externo="cs_1")

        with (
            patch.object(services, "mail_admins", side_effect=OSError("smtp")),
            django_capture_on_commit_callbacks(execute=True),
            caplog.at_level(logging.ERROR, logger="gnp_lms.pagamentos.services"),
        ):
            aplicar_status(cancelado, Status.APROVADO, origem="webhook")

        cancelado.refresh_from_db()
        assert cancelado.status == Status.APROVADO
        assert "Falha ao enviar o alerta" in caplog.text

    def test_aprovacao_normal_nao_alerta(
        self, mailoutbox, django_capture_on_commit_callbacks
    ):
        pagamento = PagamentoFactory(id_externo="cs_1")

        with django_capture_on_commit_callbacks(execute=True):
            aplicar_status(pagamento, Status.APROVADO, origem="webhook")

        assert [m.to for m in mailoutbox] == [[pagamento.pedido.usuario.email]]


class TestSincronizarCobranca:
    def test_sessao_paga_aprova_na_hora(self):
        pagamento = PagamentoFactory(id_externo="cs_1")
        modulo = _com_modulo(pagamento)
        gateway = GatewayConsultaFake(
            {"cs_1": _concluida(pagamento, Status.APROVADO)},
            ids_transacao={"cs_1": "pi_1"},
        )

        situacao = sincronizar_cobranca(
            pagamento, gateway, origem="checkout", tipo_evento="cobranca_concluida"
        )

        assert situacao.concluida
        pagamento.refresh_from_db()
        assert pagamento.status == Status.APROVADO
        assert pagamento.id_transacao_externo == "pi_1"
        assert _tem_acesso(pagamento, modulo)
        evento = pagamento.eventos.get()
        assert evento.origem == "checkout"
        assert evento.tipo_evento == "cobranca_concluida"

    def test_boleto_aguardando_continua_pendente_sem_gerar_evento(self):
        pagamento = PagamentoFactory(id_externo="cs_1")
        gateway = GatewayConsultaFake({"cs_1": _concluida(pagamento, Status.PENDENTE)})

        situacao = sincronizar_cobranca(
            pagamento, gateway, origem="checkout", tipo_evento="x"
        )

        assert situacao.concluida
        pagamento.refresh_from_db()
        assert pagamento.status == Status.PENDENTE
        assert not pagamento.eventos.exists()

    def test_valor_divergente_nao_aprova(self, caplog):
        pagamento = PagamentoFactory(id_externo="cs_1")
        situacao = SituacaoCobranca(
            status=Status.APROVADO,
            cobrado=valor_cobrado_de(pagamento, centavos=1),
            concluida=True,
        )

        with caplog.at_level(logging.ERROR, logger="gnp_lms.pagamentos.services"):
            sincronizar_cobranca(
                pagamento,
                GatewayConsultaFake({"cs_1": situacao}),
                origem="checkout",
                tipo_evento="x",
            )

        pagamento.refresh_from_db()
        assert pagamento.status == Status.PENDENTE
        assert "NÃO aprovado" in caplog.text


class TestSincronizarCobrancasDoPedido:
    def _sincronizar(self, pedido, gateway):
        with patch("gnp_lms.pagamentos.services.obter_gateway", return_value=gateway):
            return sincronizar_cobrancas_do_pedido(pedido)

    def test_boleto_aguardando_e_pagamento_em_processamento(self):
        pagamento = PagamentoFactory(id_externo="cs_1")
        gateway = GatewayConsultaFake({"cs_1": _concluida(pagamento, Status.PENDENTE)})

        assert self._sincronizar(pagamento.pedido, gateway)

        pagamento.refresh_from_db()
        assert pagamento.status == Status.PENDENTE

    def test_sessao_paga_aprova_e_nao_fica_em_processamento(self):
        pagamento = PagamentoFactory(id_externo="cs_1")
        gateway = GatewayConsultaFake({"cs_1": _concluida(pagamento, Status.APROVADO)})

        assert not self._sincronizar(pagamento.pedido, gateway)

        pagamento.refresh_from_db()
        assert pagamento.status == Status.APROVADO
        assert pagamento.eventos.get().tipo_evento == "consulta_pedido"

    def test_sessao_aberta_nao_esta_em_processamento(self):
        pagamento = PagamentoFactory(id_externo="cs_1")
        gateway = GatewayConsultaFake({"cs_1": Status.PENDENTE})

        assert not self._sincronizar(pagamento.pedido, gateway)
        assert gateway.consultados == ["cs_1"]

    def test_sessao_expirada_cancela(self):
        pagamento = PagamentoFactory(id_externo="cs_1")
        gateway = GatewayConsultaFake({"cs_1": Status.CANCELADO})

        assert not self._sincronizar(pagamento.pedido, gateway)

        pagamento.refresh_from_db()
        assert pagamento.status == Status.CANCELADO

    def test_falha_do_provedor_nao_derruba_a_pagina(self, caplog):
        pagamento = PagamentoFactory(id_externo="cs_1")
        gateway = GatewayConsultaFake({"cs_1": ConsultaFalhou("fora do ar")})

        with caplog.at_level(logging.WARNING, logger="gnp_lms.pagamentos.services"):
            assert not self._sincronizar(pagamento.pedido, gateway)

        pagamento.refresh_from_db()
        assert pagamento.status == Status.PENDENTE
        assert "Falha ao consultar a cobrança" in caplog.text

    def test_so_consulta_pendentes_com_cobranca(self):
        pedido = PagamentoFactory(status=Status.APROVADO, id_externo="cs_ok").pedido
        PagamentoFactory(pedido=pedido, id_externo="")
        PagamentoFactory(
            pedido=pedido, id_externo="", provedor=Pagamento.Provedor.MANUAL
        )
        gateway = GatewayConsultaFake()

        assert not self._sincronizar(pedido, gateway)
        assert gateway.consultados == []
