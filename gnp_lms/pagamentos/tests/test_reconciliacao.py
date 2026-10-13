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
from django_celery_beat.models import PeriodicTask

from gnp_lms.conteudos.models import ModuloUsuario
from gnp_lms.conteudos.tests.factories import ModuloFactory
from gnp_lms.pagamentos import services
from gnp_lms.pagamentos.gateways import ConsultaFalhou
from gnp_lms.pagamentos.gateways import EventoWebhook
from gnp_lms.pagamentos.gateways import PagamentoGateway
from gnp_lms.pagamentos.gateways import SituacaoCobranca
from gnp_lms.pagamentos.models import Pagamento
from gnp_lms.pagamentos.tasks import reconciliar_estornos_disputas
from gnp_lms.pagamentos.tasks import reconciliar_eventos_nao_entregues
from gnp_lms.pagamentos.tasks import reconciliar_pagamentos_pendentes
from gnp_lms.pagamentos.tests.factories import PagamentoFactory
from gnp_lms.pagamentos.tests.factories import valor_cobrado_de
from gnp_lms.vendas.models import PedidoItem

pytestmark = pytest.mark.django_db

Status = Pagamento.Status


class GatewayConsultaFake(PagamentoGateway):
    """Devolve, por id_externo, o status configurado (com o valor cobrado
    batendo com o Pagamento), a SituacaoCobranca configurada ou levanta a
    exceção configurada, e registra quem foi consultado. `ids_transacao` faz o mesmo
    para consultar_id_transacao; `estorno_disputa` (por id_transacao_externo)
    para consultar_estorno_disputa; `eventos` (lista de EventoWebhook, ou uma
    exceção) para eventos_nao_entregues."""

    provedor = Pagamento.Provedor.STRIPE

    def __init__(
        self,
        respostas=None,
        ids_transacao=None,
        estorno_disputa=None,
        eventos=None,
    ):
        self.respostas = respostas or {}
        self.ids_transacao = ids_transacao or {}
        self.estorno_disputa = estorno_disputa or {}
        self.eventos = eventos if eventos is not None else []
        self.consultados = []
        self.ids_consultados = []
        self.estorno_disputa_consultados = []
        self.eventos_desde = []

    def criar_cobranca(self, pagamento, return_url, *, expira_em):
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
        if isinstance(resposta, SituacaoCobranca):
            return resposta
        return SituacaoCobranca(status=resposta, cobrado=valor_cobrado_de(pagamento))

    def consultar_id_transacao(self, pagamento):
        self.ids_consultados.append(pagamento.id_externo)
        resposta = self.ids_transacao.get(pagamento.id_externo, "")
        if isinstance(resposta, Exception):
            raise resposta
        return resposta

    def estornar(self, pagamento):
        raise NotImplementedError

    def consultar_estorno_disputa(self, pagamento):
        self.estorno_disputa_consultados.append(pagamento.id_transacao_externo)
        resposta = self.estorno_disputa.get(
            pagamento.id_transacao_externo, Status.APROVADO
        )
        if isinstance(resposta, Exception):
            raise resposta
        return resposta

    def eventos_nao_entregues(self, *, desde, limite=200):
        self.eventos_desde.append(desde)
        if isinstance(self.eventos, Exception):
            raise self.eventos
        return self.eventos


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

    def test_valor_cobrado_divergente_nao_aprova(self, caplog):
        """Sem a conferência aqui, um pagamento barrado no webhook seria
        aprovado pela reconciliação logo depois."""
        pagamento = PagamentoFactory(id_externo="cs_divergente")
        situacao = SituacaoCobranca(
            status=Status.APROVADO,
            cobrado=valor_cobrado_de(pagamento, centavos=1),
        )
        gateway = GatewayConsultaFake(
            {"cs_divergente": situacao}, ids_transacao={"cs_divergente": "pi_1"}
        )

        with (
            _com_gateway(gateway),
            caplog.at_level(logging.ERROR, logger="gnp_lms.pagamentos.services"),
        ):
            assert services.reconciliar_pagamento(pagamento.pk) is False

        pagamento.refresh_from_db()
        assert pagamento.status == Status.PENDENTE
        assert not pagamento.eventos.exists()
        assert gateway.ids_consultados == []
        assert "NÃO aprovado" in caplog.text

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

    def test_task_esta_agendada_no_beat(self):
        agenda = PeriodicTask.objects.get(name="pagamentos-reconciliar-pendentes")

        assert agenda.task == reconciliar_pagamentos_pendentes.name
        assert agenda.enabled
        assert agenda.interval.schedule.run_every == timedelta(minutes=5)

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


class TestReconciliarEstornoDisputa:
    def test_estorno_confirmado_corrige_e_revoga_acesso(self, caplog):
        pagamento = PagamentoFactory(
            status=Status.APROVADO, id_transacao_externo="pi_estornado"
        )
        modulo = ModuloFactory()
        PedidoItem.objects.create(
            pedido=pagamento.pedido, modulo=modulo, preco=modulo.preco
        )
        pagamento.pedido.conceder_acesso()
        gateway = GatewayConsultaFake(
            estorno_disputa={"pi_estornado": Status.ESTORNADO}
        )

        with (
            _com_gateway(gateway),
            caplog.at_level(logging.WARNING, logger="gnp_lms.pagamentos.services"),
        ):
            corrigido = services.reconciliar_estorno_disputa(pagamento.pk)

        assert corrigido
        pagamento.refresh_from_db()
        assert pagamento.status == Status.ESTORNADO
        assert not ModuloUsuario.objects.filter(
            usuario=pagamento.pedido.usuario, modulo=modulo
        ).exists()
        evento = pagamento.eventos.get()
        assert evento.origem == "reconciliacao"
        assert evento.tipo_evento == "reconciliacao_estorno_disputa"
        assert evento.payload == {"status_consultado": "estornado"}
        assert "estorno/disputa do provedor não está chegando" in caplog.text

    def test_disputa_aberta_corrige_sem_revogar_acesso(self):
        pagamento = PagamentoFactory(
            status=Status.APROVADO, id_transacao_externo="pi_disputa"
        )
        modulo = ModuloFactory()
        PedidoItem.objects.create(
            pedido=pagamento.pedido, modulo=modulo, preco=modulo.preco
        )
        pagamento.pedido.conceder_acesso()
        gateway = GatewayConsultaFake(estorno_disputa={"pi_disputa": Status.EM_DISPUTA})

        with _com_gateway(gateway):
            assert services.reconciliar_estorno_disputa(pagamento.pk)

        pagamento.refresh_from_db()
        assert pagamento.status == Status.EM_DISPUTA
        assert ModuloUsuario.objects.filter(
            usuario=pagamento.pedido.usuario, modulo=modulo
        ).exists()

    def test_disputa_ganha_volta_para_aprovado(self):
        pagamento = PagamentoFactory(
            status=Status.EM_DISPUTA, id_transacao_externo="pi_ganhou"
        )
        gateway = GatewayConsultaFake(estorno_disputa={"pi_ganhou": Status.APROVADO})

        with _com_gateway(gateway):
            assert services.reconciliar_estorno_disputa(pagamento.pk)

        pagamento.refresh_from_db()
        assert pagamento.status == Status.APROVADO

    @pytest.mark.parametrize("status_local", [Status.APROVADO, Status.EM_DISPUTA])
    def test_disputa_perdida_vira_chargeback_e_revoga_acesso(self, status_local):
        """APROVADO cobre a disputa perdida cujo charge.dispute.created se
        perdeu ou chegou depois do closed."""
        pagamento = PagamentoFactory(
            status=status_local, id_transacao_externo="pi_perdeu"
        )
        modulo = ModuloFactory()
        PedidoItem.objects.create(
            pedido=pagamento.pedido, modulo=modulo, preco=modulo.preco
        )
        pagamento.pedido.conceder_acesso()
        gateway = GatewayConsultaFake(estorno_disputa={"pi_perdeu": Status.CHARGEBACK})

        with _com_gateway(gateway):
            assert services.reconciliar_estorno_disputa(pagamento.pk)

        pagamento.refresh_from_db()
        assert pagamento.status == Status.CHARGEBACK
        assert not ModuloUsuario.objects.filter(
            usuario=pagamento.pedido.usuario, modulo=modulo
        ).exists()

    def test_ainda_aprovado_no_provedor_nao_gera_evento(self):
        pagamento = PagamentoFactory(
            status=Status.APROVADO, id_transacao_externo="pi_ok"
        )
        gateway = GatewayConsultaFake(estorno_disputa={"pi_ok": Status.APROVADO})

        with _com_gateway(gateway):
            assert not services.reconciliar_estorno_disputa(pagamento.pk)

        pagamento.refresh_from_db()
        assert pagamento.status == Status.APROVADO
        assert not pagamento.eventos.exists()

    def test_pagamento_pendente_nao_e_consultado(self):
        pagamento = PagamentoFactory(
            status=Status.PENDENTE, id_transacao_externo="pi_pendente"
        )
        gateway = GatewayConsultaFake(estorno_disputa={"pi_pendente": Status.ESTORNADO})

        with _com_gateway(gateway):
            assert not services.reconciliar_estorno_disputa(pagamento.pk)

        assert gateway.estorno_disputa_consultados == []

    def test_pagamento_sem_id_transacao_nao_e_consultado(self):
        pagamento = PagamentoFactory(status=Status.APROVADO, id_transacao_externo="")
        gateway = GatewayConsultaFake()

        with _com_gateway(gateway):
            assert not services.reconciliar_estorno_disputa(pagamento.pk)

        assert gateway.estorno_disputa_consultados == []

    def test_pagamento_manual_nao_e_consultado(self):
        pagamento = PagamentoFactory(
            status=Status.APROVADO,
            provedor=Pagamento.Provedor.MANUAL,
            id_transacao_externo="x",
        )
        gateway = GatewayConsultaFake()

        with _com_gateway(gateway):
            assert not services.reconciliar_estorno_disputa(pagamento.pk)

        assert gateway.estorno_disputa_consultados == []

    def test_falha_na_consulta_propaga(self):
        pagamento = PagamentoFactory(
            status=Status.APROVADO, id_transacao_externo="pi_err"
        )
        gateway = GatewayConsultaFake(estorno_disputa={"pi_err": ConsultaFalhou("x")})

        with (
            _com_gateway(gateway),
            pytest.raises(ConsultaFalhou),
        ):
            services.reconciliar_estorno_disputa(pagamento.pk)

        pagamento.refresh_from_db()
        assert pagamento.status == Status.APROVADO


class TestReconciliarEstornosDisputas:
    def test_reconcilia_aprovados_e_em_disputa_recentes_e_segue_apos_falha(self):
        estornado = PagamentoFactory(
            status=Status.APROVADO, id_transacao_externo="pi_a"
        )
        disputa_ganha = PagamentoFactory(
            status=Status.EM_DISPUTA, id_transacao_externo="pi_b"
        )
        PagamentoFactory(status=Status.APROVADO, id_transacao_externo="pi_c")
        PagamentoFactory(status=Status.APROVADO, id_transacao_externo="pi_d")
        fora_da_janela = PagamentoFactory(
            status=Status.APROVADO, id_transacao_externo="pi_e"
        )
        _envelhecer(fora_da_janela, days=200)
        gateway = GatewayConsultaFake(
            estorno_disputa={
                "pi_a": Status.ESTORNADO,
                "pi_b": Status.APROVADO,
                "pi_c": ConsultaFalhou("x"),
                "pi_d": Status.APROVADO,
                "pi_e": Status.ESTORNADO,
            }
        )

        with _com_gateway(gateway):
            resultado = services.reconciliar_estornos_disputas(dias=120)

        assert resultado == {"verificados": 4, "corrigidos": 2, "falhas": 1}
        assert set(gateway.estorno_disputa_consultados) == {
            "pi_a",
            "pi_b",
            "pi_c",
            "pi_d",
        }
        estornado.refresh_from_db()
        disputa_ganha.refresh_from_db()
        assert estornado.status == Status.ESTORNADO
        assert disputa_ganha.status == Status.APROVADO

    def test_ignora_pendente_cancelado_recusado_e_sem_id_transacao(self):
        PagamentoFactory(status=Status.PENDENTE, id_transacao_externo="pi_pendente")
        PagamentoFactory(status=Status.CANCELADO, id_transacao_externo="pi_cancelado")
        PagamentoFactory(status=Status.RECUSADO, id_transacao_externo="pi_recusado")
        PagamentoFactory(status=Status.APROVADO, id_transacao_externo="")
        gateway = GatewayConsultaFake()

        with _com_gateway(gateway):
            resultado = services.reconciliar_estornos_disputas()

        assert resultado == {"verificados": 0, "corrigidos": 0, "falhas": 0}
        assert gateway.estorno_disputa_consultados == []

    def test_respeita_o_limite_do_mais_antigo_para_o_mais_novo(self):
        mais_antigo = PagamentoFactory(
            status=Status.APROVADO, id_transacao_externo="pi_1"
        )
        mais_novo = PagamentoFactory(
            status=Status.APROVADO, id_transacao_externo="pi_2"
        )
        _envelhecer(mais_antigo, hours=2)
        _envelhecer(mais_novo, hours=1)
        gateway = GatewayConsultaFake()

        with _com_gateway(gateway):
            resultado = services.reconciliar_estornos_disputas(limite=1)

        assert resultado["verificados"] == 1
        assert gateway.estorno_disputa_consultados == ["pi_1"]


class TestReconciliarEventosNaoEntregues:
    def test_reprocessa_evento_e_deduplica_por_id_evento_externo(self):
        pagamento = PagamentoFactory(
            status=Status.APROVADO, id_transacao_externo="pi_novo"
        )
        ja_processado = PagamentoFactory(
            status=Status.APROVADO, id_transacao_externo="pi_dup"
        )
        ja_processado.eventos.create(
            tipo_evento="refund.updated", payload={}, id_evento_externo="evt_dup"
        )
        gateway = GatewayConsultaFake(
            eventos=[
                EventoWebhook(
                    id_externo="",
                    pagamento_id=pagamento.pk,
                    status=Status.ESTORNADO,
                    tipo_evento="refund.updated",
                    payload={"tipo": "novo"},
                    id_evento_externo="evt_novo",
                    id_transacao_externo="pi_novo",
                ),
                EventoWebhook(
                    id_externo="",
                    pagamento_id=ja_processado.pk,
                    status=Status.ESTORNADO,
                    tipo_evento="refund.updated",
                    payload={"tipo": "duplicado"},
                    id_evento_externo="evt_dup",
                    id_transacao_externo="pi_dup",
                ),
            ]
        )

        with _com_gateway(gateway):
            resultado = services.reconciliar_eventos_nao_entregues()

        assert resultado == {"verificados": 2, "corrigidos": 1, "falhas": 0}
        pagamento.refresh_from_db()
        assert pagamento.status == Status.ESTORNADO
        assert pagamento.eventos.get().origem == "reconciliacao"
        ja_processado.refresh_from_db()
        assert ja_processado.status == Status.APROVADO
        assert ja_processado.eventos.count() == 1

    def test_evento_sem_cobranca_nao_aprova_pagamento_pendente(self):
        """Um refund.failed (status APROVADO) sobre um Pagamento ainda
        PENDENTE não traz a cobrança: não pode aprovar."""
        pagamento = PagamentoFactory(id_transacao_externo="pi_pendente")
        gateway = GatewayConsultaFake(
            eventos=[
                EventoWebhook(
                    id_externo="",
                    pagamento_id=pagamento.pk,
                    status=Status.APROVADO,
                    tipo_evento="refund.failed",
                    payload={},
                    id_evento_externo="evt_falhou",
                    id_transacao_externo="pi_pendente",
                ),
            ]
        )

        with _com_gateway(gateway):
            resultado = services.reconciliar_eventos_nao_entregues()

        assert resultado["corrigidos"] == 0
        pagamento.refresh_from_db()
        assert pagamento.status == Status.PENDENTE
        assert pagamento.eventos.get().id_evento_externo == "evt_falhou"

    def test_evento_ignorado_pelo_gateway_nao_e_aplicado(self):
        gateway = GatewayConsultaFake(
            eventos=[
                EventoWebhook(
                    id_externo="",
                    status=Status.PENDENTE,
                    tipo_evento="refund.updated",
                    payload={},
                    ignorar=True,
                ),
            ]
        )

        with _com_gateway(gateway):
            resultado = services.reconciliar_eventos_nao_entregues()

        assert resultado == {"verificados": 1, "corrigidos": 0, "falhas": 0}

    def test_pagamento_nao_encontrado_loga_e_segue(self, caplog):
        gateway = GatewayConsultaFake(
            eventos=[
                EventoWebhook(
                    id_externo="cs_inexistente",
                    status=Status.ESTORNADO,
                    tipo_evento="refund.updated",
                    payload={},
                    id_evento_externo="evt_orfao",
                ),
            ]
        )

        with (
            _com_gateway(gateway),
            caplog.at_level(logging.WARNING, logger="gnp_lms.pagamentos.services"),
        ):
            resultado = services.reconciliar_eventos_nao_entregues()

        assert resultado == {"verificados": 1, "corrigidos": 0, "falhas": 0}
        assert "pagamento não encontrado" in caplog.text.lower()

    def test_evento_com_transacao_de_outro_pagamento_e_ignorado(self, caplog):
        """Issue #201: `pagamento_id` válido, mas o PaymentIntent do evento
        não é o deste Pagamento (ex.: estorno do #42 de outro ambiente na
        mesma conta da Stripe)."""
        pagamento = PagamentoFactory(
            status=Status.APROVADO, id_transacao_externo="pi_daqui"
        )
        gateway = GatewayConsultaFake(
            eventos=[
                EventoWebhook(
                    id_externo="",
                    pagamento_id=pagamento.pk,
                    status=Status.ESTORNADO,
                    tipo_evento="refund.created",
                    payload={},
                    id_evento_externo="evt_alheio",
                    id_transacao_externo="pi_de_la",
                ),
            ]
        )

        with (
            _com_gateway(gateway),
            caplog.at_level(logging.WARNING, logger="gnp_lms.pagamentos.services"),
        ):
            resultado = services.reconciliar_eventos_nao_entregues()

        assert resultado == {"verificados": 1, "corrigidos": 0, "falhas": 0}
        pagamento.refresh_from_db()
        assert pagamento.status == Status.APROVADO
        assert not pagamento.eventos.exists()
        assert "não é a do pagamento" in caplog.text

    def test_sem_transacao_gravada_consulta_e_aplica_se_bater(self):
        pagamento = PagamentoFactory(status=Status.APROVADO, id_transacao_externo="")
        gateway = GatewayConsultaFake(
            ids_transacao={pagamento.id_externo: "pi_consultado"},
            eventos=[
                EventoWebhook(
                    id_externo="",
                    pagamento_id=pagamento.pk,
                    status=Status.ESTORNADO,
                    tipo_evento="refund.created",
                    payload={},
                    id_evento_externo="evt_sem_pi",
                    id_transacao_externo="pi_consultado",
                ),
            ],
        )

        with _com_gateway(gateway):
            resultado = services.reconciliar_eventos_nao_entregues()

        assert resultado["corrigidos"] == 1
        pagamento.refresh_from_db()
        assert pagamento.id_transacao_externo == "pi_consultado"
        assert pagamento.status == Status.ESTORNADO

    def test_falha_ao_consultar_transacao_pula_o_evento(self):
        pagamento = PagamentoFactory(status=Status.APROVADO, id_transacao_externo="")
        gateway = GatewayConsultaFake(
            ids_transacao={pagamento.id_externo: ConsultaFalhou("rede")},
            eventos=[
                EventoWebhook(
                    id_externo="",
                    pagamento_id=pagamento.pk,
                    status=Status.ESTORNADO,
                    tipo_evento="refund.created",
                    payload={},
                    id_evento_externo="evt_falha",
                    id_transacao_externo="pi_x",
                ),
            ],
        )

        with _com_gateway(gateway):
            resultado = services.reconciliar_eventos_nao_entregues()

        assert resultado["corrigidos"] == 0
        pagamento.refresh_from_db()
        assert pagamento.status == Status.APROVADO
        assert not pagamento.eventos.exists()

    def test_falha_ao_listar_eventos_conta_como_falha(self):
        gateway = GatewayConsultaFake(eventos=ConsultaFalhou("rede"))

        resultado = None
        with _com_gateway(gateway):
            resultado = services.reconciliar_eventos_nao_entregues()

        assert resultado == {"verificados": 0, "corrigidos": 0, "falhas": 1}


class TestTaskEComandoEstornosDisputas:
    def test_task_reconciliar_estornos_disputas_roda_eager(self):
        pagamento = PagamentoFactory(
            status=Status.APROVADO, id_transacao_externo="pi_t"
        )
        gateway = GatewayConsultaFake(estorno_disputa={"pi_t": Status.ESTORNADO})

        with _com_gateway(gateway):
            resultado = reconciliar_estornos_disputas.delay().get()

        assert resultado == {"verificados": 1, "corrigidos": 1, "falhas": 0}
        pagamento.refresh_from_db()
        assert pagamento.status == Status.ESTORNADO

    def test_task_reconciliar_estornos_disputas_esta_agendada_no_beat(self):
        agenda = PeriodicTask.objects.get(
            name="pagamentos-reconciliar-estornos-disputas"
        )

        assert agenda.task == reconciliar_estornos_disputas.name
        assert agenda.enabled
        assert agenda.interval.schedule.run_every == timedelta(hours=24)

    def test_comando_reconciliar_estornos_disputas(self):
        pagamento = PagamentoFactory(
            status=Status.APROVADO, id_transacao_externo="pi_cmd"
        )
        gateway = GatewayConsultaFake(estorno_disputa={"pi_cmd": Status.ESTORNADO})
        saida = StringIO()

        with _com_gateway(gateway):
            call_command("reconciliar_estornos_disputas", stdout=saida)

        assert (
            "Verificados: 1; corrigidos: 1; falhas de consulta: 0." in saida.getvalue()
        )
        assert "confira se o webhook" in saida.getvalue()
        pagamento.refresh_from_db()
        assert pagamento.status == Status.ESTORNADO

    def test_task_reconciliar_eventos_nao_entregues_roda_eager(self):
        pagamento = PagamentoFactory(
            status=Status.APROVADO, id_transacao_externo="pi_evt"
        )
        gateway = GatewayConsultaFake(
            eventos=[
                EventoWebhook(
                    id_externo="",
                    pagamento_id=pagamento.pk,
                    status=Status.ESTORNADO,
                    tipo_evento="refund.updated",
                    payload={},
                    id_evento_externo="evt_task",
                    id_transacao_externo="pi_evt",
                ),
            ]
        )

        with _com_gateway(gateway):
            resultado = reconciliar_eventos_nao_entregues.delay().get()

        assert resultado == {"verificados": 1, "corrigidos": 1, "falhas": 0}
        pagamento.refresh_from_db()
        assert pagamento.status == Status.ESTORNADO

    def test_task_reconciliar_eventos_nao_entregues_esta_agendada_no_beat(self):
        agenda = PeriodicTask.objects.get(
            name="pagamentos-reconciliar-eventos-nao-entregues"
        )

        assert agenda.task == reconciliar_eventos_nao_entregues.name
        assert agenda.enabled
        assert agenda.interval.schedule.run_every == timedelta(hours=4)

    def test_comando_reconciliar_eventos_nao_entregues(self):
        pagamento = PagamentoFactory(
            status=Status.APROVADO, id_transacao_externo="pi_evt_cmd"
        )
        gateway = GatewayConsultaFake(
            eventos=[
                EventoWebhook(
                    id_externo="",
                    pagamento_id=pagamento.pk,
                    status=Status.ESTORNADO,
                    tipo_evento="refund.updated",
                    payload={},
                    id_evento_externo="evt_cmd",
                    id_transacao_externo="pi_evt_cmd",
                ),
            ]
        )
        saida = StringIO()

        with _com_gateway(gateway):
            call_command("reconciliar_eventos_nao_entregues", stdout=saida)

        assert (
            "Verificados: 1; corrigidos: 1; falhas de consulta: 0." in saida.getvalue()
        )
        pagamento.refresh_from_db()
        assert pagamento.status == Status.ESTORNADO
