from __future__ import annotations

import logging
import threading
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.db import connection
from django.db import transaction
from django.utils import timezone

from gnp_lms.conteudos.models import ModuloUsuario
from gnp_lms.conteudos.tests.factories import ModuloFactory
from gnp_lms.pagamentos import services
from gnp_lms.pagamentos.gateways import ConsultaFalhou
from gnp_lms.pagamentos.gateways import PagamentoGateway
from gnp_lms.pagamentos.models import Pagamento
from gnp_lms.pagamentos.tasks import reconciliar_pagamentos_pendentes
from gnp_lms.pagamentos.tests.factories import PagamentoFactory
from gnp_lms.vendas.models import PedidoItem

pytestmark = pytest.mark.django_db

Status = Pagamento.Status


class GatewayConsultaFake(PagamentoGateway):
    """Devolve, por id_externo, o status configurado (ou levanta a exceção
    configurada) e registra quem foi consultado. `ids_transacao` faz o mesmo
    para consultar_id_transacao."""

    provedor = Pagamento.Provedor.STRIPE

    def __init__(self, respostas=None, ids_transacao=None):
        self.respostas = respostas or {}
        self.ids_transacao = ids_transacao or {}
        self.consultados = []
        self.ids_consultados = []

    def criar_cobranca(self, pagamento, return_url):
        raise NotImplementedError

    def recuperar_cobranca(self, pagamento):
        raise NotImplementedError

    def processar_webhook(self, request):
        raise NotImplementedError

    def consultar_status(self, pagamento):
        self.consultados.append(pagamento.id_externo)
        resposta = self.respostas.get(pagamento.id_externo, Status.PENDENTE)
        if isinstance(resposta, Exception):
            raise resposta
        return resposta

    def consultar_id_transacao(self, pagamento):
        self.ids_consultados.append(pagamento.id_externo)
        resposta = self.ids_transacao.get(pagamento.id_externo, "")
        if isinstance(resposta, Exception):
            raise resposta
        return resposta

    def estornar(self, pagamento):
        raise NotImplementedError


def _com_gateway(gateway):
    return patch("gnp_lms.pagamentos.services.obter_gateway", return_value=gateway)


def _envelhecer(pagamento, **delta):
    """auto_now impede setar data_atualizacao pelo save(); update() passa direto."""
    antes = timezone.now() - timedelta(**delta)
    Pagamento.objects.filter(pk=pagamento.pk).update(
        data_atualizacao=antes, data_criacao=antes
    )


class TestReconciliarPagamento:
    def test_aprovado_no_provedor_corrige_e_concede_acesso(self, caplog):
        pagamento = PagamentoFactory(id_externo="cs_pago")
        modulo = ModuloFactory()
        PedidoItem.objects.create(
            pedido=pagamento.pedido, modulo=modulo, preco=modulo.preco
        )
        gateway = GatewayConsultaFake({"cs_pago": Status.APROVADO})

        with (
            _com_gateway(gateway),
            caplog.at_level(logging.WARNING, logger="gnp_lms.pagamentos.services"),
        ):
            corrigido = services.reconciliar_pagamento(pagamento.pk)

        assert corrigido
        pagamento.refresh_from_db()
        assert pagamento.status == Status.APROVADO
        assert ModuloUsuario.objects.filter(
            usuario=pagamento.pedido.usuario, modulo=modulo
        ).exists()
        evento = pagamento.eventos.get()
        assert evento.origem == "reconciliacao"
        assert evento.payload == {"status_consultado": "aprovado"}
        assert "Reconciliação corrigiu o pagamento" in caplog.text

    def test_aprovado_no_provedor_preenche_o_id_da_transacao(self):
        pagamento = PagamentoFactory(id_externo="cs_pago")
        gateway = GatewayConsultaFake(
            {"cs_pago": Status.APROVADO}, ids_transacao={"cs_pago": "pi_rec"}
        )

        with _com_gateway(gateway):
            services.reconciliar_pagamento(pagamento.pk)

        pagamento.refresh_from_db()
        assert pagamento.status == Status.APROVADO
        assert pagamento.id_transacao_externo == "pi_rec"

    def test_falha_ao_consultar_o_id_da_transacao_nao_impede_a_aprovacao(self, caplog):
        pagamento = PagamentoFactory(id_externo="cs_pago")
        gateway = GatewayConsultaFake(
            {"cs_pago": Status.APROVADO},
            ids_transacao={"cs_pago": ConsultaFalhou("rede")},
        )

        with (
            _com_gateway(gateway),
            caplog.at_level(logging.WARNING, logger="gnp_lms.pagamentos.services"),
        ):
            services.reconciliar_pagamento(pagamento.pk)

        pagamento.refresh_from_db()
        assert pagamento.status == Status.APROVADO
        assert pagamento.id_transacao_externo == ""
        assert "id da transação" in caplog.text

    def test_cancelado_no_provedor_nao_consulta_o_id_da_transacao(self):
        pagamento = PagamentoFactory(id_externo="cs_exp")
        gateway = GatewayConsultaFake({"cs_exp": Status.CANCELADO})

        with _com_gateway(gateway):
            services.reconciliar_pagamento(pagamento.pk)

        assert gateway.ids_consultados == []

    def test_expirado_no_provedor_cancela(self):
        pagamento = PagamentoFactory(id_externo="cs_exp")

        with _com_gateway(GatewayConsultaFake({"cs_exp": Status.CANCELADO})):
            assert services.reconciliar_pagamento(pagamento.pk)

        pagamento.refresh_from_db()
        assert pagamento.status == Status.CANCELADO

    def test_ainda_pendente_no_provedor_nao_gera_evento(self):
        pagamento = PagamentoFactory(id_externo="cs_open")

        with _com_gateway(GatewayConsultaFake({"cs_open": Status.PENDENTE})):
            assert not services.reconciliar_pagamento(pagamento.pk)

        pagamento.refresh_from_db()
        assert pagamento.status == Status.PENDENTE
        assert not pagamento.eventos.exists()

    def test_pagamento_ja_aprovado_nao_e_consultado(self):
        pagamento = PagamentoFactory(status=Status.APROVADO)
        gateway = GatewayConsultaFake({pagamento.id_externo: Status.CANCELADO})

        with _com_gateway(gateway):
            assert not services.reconciliar_pagamento(pagamento.pk)

        pagamento.refresh_from_db()
        assert pagamento.status == Status.APROVADO
        assert gateway.consultados == []

    def test_pagamento_sem_id_externo_nao_e_consultado(self):
        pagamento = PagamentoFactory(id_externo="")
        gateway = GatewayConsultaFake()

        with _com_gateway(gateway):
            assert not services.reconciliar_pagamento(pagamento.pk)

        assert gateway.consultados == []

    def test_pagamento_manual_nao_e_consultado(self):
        pagamento = PagamentoFactory(provedor=Pagamento.Provedor.MANUAL, id_externo="x")
        gateway = GatewayConsultaFake()

        with _com_gateway(gateway):
            assert not services.reconciliar_pagamento(pagamento.pk)

        assert gateway.consultados == []

    def test_falha_na_consulta_propaga(self):
        pagamento = PagamentoFactory(id_externo="cs_err")

        with (
            _com_gateway(GatewayConsultaFake({"cs_err": ConsultaFalhou("x")})),
            pytest.raises(ConsultaFalhou),
        ):
            services.reconciliar_pagamento(pagamento.pk)

        pagamento.refresh_from_db()
        assert pagamento.status == Status.PENDENTE


@pytest.mark.django_db(transaction=True)
class TestReconciliarPagamentoComLinhaTravada:
    def test_skip_locked_pula_linha_travada_por_outro_processo(self):
        """Simula um webhook processando o mesmo Pagamento: a reconciliação
        não espera nem sobrescreve, apenas pula."""
        pagamento = PagamentoFactory(id_externo="cs_lock")
        travou = threading.Event()
        liberar = threading.Event()

        def segurar_lock():
            try:
                with transaction.atomic():
                    Pagamento.objects.select_for_update().get(pk=pagamento.pk)
                    travou.set()
                    liberar.wait(timeout=10)
            finally:
                connection.close()

        thread = threading.Thread(target=segurar_lock)
        thread.start()
        try:
            assert travou.wait(timeout=10)
            gateway = GatewayConsultaFake({"cs_lock": Status.APROVADO})
            with _com_gateway(gateway):
                corrigido = services.reconciliar_pagamento(pagamento.pk)
        finally:
            liberar.set()
            thread.join()

        assert not corrigido
        assert gateway.consultados == []
        pagamento.refresh_from_db()
        assert pagamento.status == Status.PENDENTE


class TestReconciliarPagamentosPendentes:
    def test_reconcilia_so_os_antigos_e_segue_apos_falha(self):
        antigo_pago = PagamentoFactory(id_externo="cs_a")
        antigo_erro = PagamentoFactory(id_externo="cs_b")
        antigo_ok = PagamentoFactory(id_externo="cs_c")
        recente = PagamentoFactory(id_externo="cs_d")
        for pagamento in (antigo_pago, antigo_erro, antigo_ok):
            _envelhecer(pagamento, minutes=30)
        gateway = GatewayConsultaFake(
            {
                "cs_a": Status.APROVADO,
                "cs_b": ConsultaFalhou("x"),
                "cs_c": Status.PENDENTE,
                "cs_d": Status.APROVADO,
            }
        )

        with _com_gateway(gateway):
            resultado = services.reconciliar_pagamentos_pendentes(minutos=15)

        assert resultado == {"verificados": 3, "corrigidos": 1, "falhas": 1}
        assert set(gateway.consultados) == {"cs_a", "cs_b", "cs_c"}
        antigo_pago.refresh_from_db()
        recente.refresh_from_db()
        assert antigo_pago.status == Status.APROVADO
        assert recente.status == Status.PENDENTE

    def test_respeita_o_limite_do_mais_antigo_para_o_mais_novo(self):
        mais_antigo = PagamentoFactory(id_externo="cs_1")
        mais_novo = PagamentoFactory(id_externo="cs_2")
        _envelhecer(mais_antigo, hours=2)
        _envelhecer(mais_novo, hours=1)
        gateway = GatewayConsultaFake()

        with _com_gateway(gateway):
            resultado = services.reconciliar_pagamentos_pendentes(limite=1)

        assert resultado["verificados"] == 1
        assert gateway.consultados == ["cs_1"]


class TestCancelarPagamentosSemCobranca:
    def test_cancela_pendentes_antigos_sem_id_externo(self):
        antigo = PagamentoFactory(id_externo="")
        recente = PagamentoFactory(id_externo="")
        com_cobranca = PagamentoFactory(id_externo="cs_x")
        _envelhecer(antigo, hours=48)
        _envelhecer(com_cobranca, hours=48)

        cancelados = services.cancelar_pagamentos_sem_cobranca(horas=24)

        assert cancelados == 1
        antigo.refresh_from_db()
        recente.refresh_from_db()
        com_cobranca.refresh_from_db()
        assert antigo.status == Status.CANCELADO
        assert antigo.eventos.get().tipo_evento == "sem_cobranca"
        assert recente.status == Status.PENDENTE
        assert com_cobranca.status == Status.PENDENTE


class TestTaskEComando:
    def test_task_roda_eager_e_devolve_resumo(self):
        pagamento = PagamentoFactory(id_externo="cs_t")
        sem_cobranca = PagamentoFactory(id_externo="")
        _envelhecer(pagamento, minutes=30)
        _envelhecer(sem_cobranca, hours=48)

        with _com_gateway(GatewayConsultaFake({"cs_t": Status.APROVADO})):
            resultado = reconciliar_pagamentos_pendentes.delay().get()

        assert resultado == {
            "verificados": 1,
            "corrigidos": 1,
            "falhas": 0,
            "cancelados_sem_cobranca": 1,
        }
        pagamento.refresh_from_db()
        assert pagamento.status == Status.APROVADO

    def test_task_esta_agendada_no_beat(self, settings):
        agenda = settings.CELERY_BEAT_SCHEDULE["pagamentos-reconciliar-pendentes"]

        assert agenda["task"] == reconciliar_pagamentos_pendentes.name
        assert agenda["schedule"] == 10 * 60

    def test_comando_reconciliar_pagamentos(self):
        pagamento = PagamentoFactory(id_externo="cs_cmd")
        _envelhecer(pagamento, minutes=30)
        saida = StringIO()

        with _com_gateway(GatewayConsultaFake({"cs_cmd": Status.CANCELADO})):
            call_command("reconciliar_pagamentos", "--minutos", "15", stdout=saida)

        assert (
            "Verificados: 1; corrigidos: 1; falhas de consulta: 0; cancelados sem cobrança: 0."
            in saida.getvalue()
        )
        assert "confira se o webhook" in saida.getvalue()
        pagamento.refresh_from_db()
        assert pagamento.status == Status.CANCELADO


class TestPreencherIdsTransacao:
    def test_preenche_so_os_aprovados_sem_id_e_segue_apos_falha(self):
        sem_id = PagamentoFactory(status=Status.APROVADO, id_externo="cs_a")
        com_falha = PagamentoFactory(status=Status.APROVADO, id_externo="cs_b")
        ja_preenchido = PagamentoFactory(
            status=Status.APROVADO, id_externo="cs_c", id_transacao_externo="pi_c"
        )
        pendente = PagamentoFactory(status=Status.PENDENTE, id_externo="cs_d")
        manual = PagamentoFactory(
            status=Status.APROVADO, provedor=Pagamento.Provedor.MANUAL, id_externo=""
        )
        gateway = GatewayConsultaFake(
            ids_transacao={
                "cs_a": "pi_a",
                "cs_b": ConsultaFalhou("rede"),
                "cs_d": "pi_d",
            },
        )

        with _com_gateway(gateway):
            resultado = services.preencher_ids_transacao()

        assert resultado == {"verificados": 2, "preenchidos": 1, "falhas": 1}
        assert gateway.ids_consultados == ["cs_a", "cs_b"]
        sem_id.refresh_from_db()
        assert sem_id.id_transacao_externo == "pi_a"
        com_falha.refresh_from_db()
        assert com_falha.id_transacao_externo == ""
        ja_preenchido.refresh_from_db()
        assert ja_preenchido.id_transacao_externo == "pi_c"
        pendente.refresh_from_db()
        assert pendente.id_transacao_externo == ""
        manual.refresh_from_db()
        assert manual.id_transacao_externo == ""

    def test_provedor_sem_transacao_ainda_nao_conta_como_preenchido(self):
        PagamentoFactory(status=Status.APROVADO, id_externo="cs_vazio")
        gateway = GatewayConsultaFake(ids_transacao={"cs_vazio": ""})

        with _com_gateway(gateway):
            resultado = services.preencher_ids_transacao()

        assert resultado == {"verificados": 1, "preenchidos": 0, "falhas": 0}

    def test_comando_preencher_id_transacao_externo(self):
        PagamentoFactory(status=Status.APROVADO, id_externo="cs_cmd")
        gateway = GatewayConsultaFake(ids_transacao={"cs_cmd": "pi_cmd"})
        saida = StringIO()

        with _com_gateway(gateway):
            call_command("preencher_id_transacao_externo", stdout=saida)

        assert (
            "Verificados: 1; preenchidos: 1; falhas de consulta: 0." in saida.getvalue()
        )
