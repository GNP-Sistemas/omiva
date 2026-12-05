from __future__ import annotations

import logging

import pytest
from django.test import override_settings

from omiva.conteudos.models import ProdutoUsuario
from omiva.conteudos.tests.factories import ProdutoFactory
from omiva.pagamentos.models import Pagamento
from omiva.pagamentos.models import PagamentoEvento
from omiva.pagamentos.services import REABERTURAS
from omiva.pagamentos.services import TRANSICOES
from omiva.pagamentos.services import EstornoNaoPermitido
from omiva.pagamentos.services import aplicar_status
from omiva.pagamentos.services import chave_idempotencia
from omiva.pagamentos.services import conferir_aprovacao
from omiva.pagamentos.services import registrar_id_transacao
from omiva.pagamentos.services import solicitar_estorno_total
from omiva.pagamentos.services import transicao_permitida
from omiva.pagamentos.tests.factories import PagamentoFactory
from omiva.pagamentos.tests.factories import valor_cobrado_de
from omiva.vendas.models import PedidoItem

pytestmark = pytest.mark.django_db

Status = Pagamento.Status

TRANSICOES_PERMITIDAS = [
    (Status.PENDENTE, Status.APROVADO),
    (Status.PENDENTE, Status.RECUSADO),
    (Status.PENDENTE, Status.CANCELADO),
    (Status.APROVADO, Status.ESTORNADO),
    (Status.APROVADO, Status.EM_DISPUTA),
    (Status.APROVADO, Status.CHARGEBACK),
    (Status.EM_DISPUTA, Status.APROVADO),
    (Status.EM_DISPUTA, Status.CHARGEBACK),
]

TRANSICOES_BLOQUEADAS = [
    (atual, novo)
    for atual in Status
    for novo in Status
    if atual != novo and (atual, novo) not in TRANSICOES_PERMITIDAS
]


def _pagamento_com_produto(status):
    pagamento = PagamentoFactory(status=status)
    produto = ProdutoFactory()
    PedidoItem.objects.create(
        pedido=pagamento.pedido, produto=produto, preco=produto.preco
    )
    return pagamento, produto


class TestTabelaDeTransicoes:
    def test_tabela_cobre_todos_os_status(self):
        assert set(TRANSICOES) == set(Status)

    @pytest.mark.parametrize(("atual", "novo"), TRANSICOES_PERMITIDAS)
    def test_transicoes_permitidas(self, atual, novo):
        assert transicao_permitida(atual, novo)

    @pytest.mark.parametrize(("atual", "novo"), TRANSICOES_BLOQUEADAS)
    def test_transicoes_bloqueadas(self, atual, novo):
        assert not transicao_permitida(atual, novo)

    def test_status_terminais_nao_saem_de_la(self):
        for terminal in (
            Status.RECUSADO,
            Status.CANCELADO,
            Status.ESTORNADO,
            Status.CHARGEBACK,
        ):
            assert TRANSICOES[terminal] == frozenset()


class TestAplicarStatus:
    @pytest.mark.parametrize(("atual", "novo"), TRANSICOES_PERMITIDAS)
    def test_transicao_permitida_altera_status_e_grava_evento(self, atual, novo):
        pagamento = PagamentoFactory(status=atual)

        aplicado = aplicar_status(pagamento, novo, origem="webhook", tipo_evento="x")

        pagamento.refresh_from_db()
        assert aplicado
        assert pagamento.status == novo
        evento = pagamento.eventos.get()
        assert evento.tipo_evento == "x"
        assert evento.origem == "webhook"

    @pytest.mark.parametrize(
        ("atual", "novo"),
        [par for par in TRANSICOES_BLOQUEADAS if par not in REABERTURAS],
    )
    def test_transicao_bloqueada_mantem_status_mas_grava_evento(
        self, atual, novo, caplog
    ):
        pagamento = PagamentoFactory(status=atual)

        with caplog.at_level(logging.WARNING, logger="omiva.pagamentos.services"):
            aplicado = aplicar_status(
                pagamento, novo, origem="webhook", tipo_evento="x"
            )

        pagamento.refresh_from_db()
        assert not aplicado
        assert pagamento.status == atual
        assert pagamento.eventos.count() == 1
        assert "Transição de status ignorada" in caplog.text

    def test_mesmo_status_e_no_op_mas_grava_evento(self):
        pagamento = PagamentoFactory(status=Status.APROVADO)

        aplicado = aplicar_status(
            pagamento, Status.APROVADO, origem="webhook", tipo_evento="x"
        )

        assert not aplicado
        assert pagamento.eventos.count() == 1
        assert not pagamento.pedido.historico.exists()

    def test_aprovar_concede_acesso_e_registra_historico(self):
        pagamento, produto = _pagamento_com_produto(Status.PENDENTE)

        aplicar_status(pagamento, Status.APROVADO, origem="webhook")

        assert ProdutoUsuario.objects.filter(
            usuario=pagamento.pedido.usuario, produto=produto
        ).exists()
        historico = pagamento.pedido.historico.get()
        assert historico.status_novo == "pago"
        assert historico.status_anterior == ""

    def test_estornar_revoga_acesso_e_registra_historico(self):
        pagamento, produto = _pagamento_com_produto(Status.PENDENTE)
        aplicar_status(pagamento, Status.APROVADO, origem="webhook")

        aplicar_status(pagamento, Status.ESTORNADO, origem="webhook")

        assert not ProdutoUsuario.objects.filter(
            usuario=pagamento.pedido.usuario, produto=produto
        ).exists()
        ultimo = pagamento.pedido.historico.order_by("-pk").first()
        assert ultimo.status_anterior == "pago"
        assert ultimo.status_novo == "estornado"

    def test_estornado_nao_volta_a_aprovado_nem_reconcede_acesso(self):
        """O cenário que motivou a máquina de estados: um refund.updated
        atrasado (status "pending") ou um "resend" de
        checkout.session.completed não podem liberar o conteúdo de novo."""
        pagamento, produto = _pagamento_com_produto(Status.PENDENTE)
        aplicar_status(pagamento, Status.APROVADO, origem="webhook")
        aplicar_status(pagamento, Status.ESTORNADO, origem="webhook")

        aplicado = aplicar_status(pagamento, Status.APROVADO, origem="webhook")

        pagamento.refresh_from_db()
        assert not aplicado
        assert pagamento.status == Status.ESTORNADO
        assert not ProdutoUsuario.objects.filter(
            usuario=pagamento.pedido.usuario, produto=produto
        ).exists()

    def test_disputa_nao_revoga_acesso_e_disputa_ganha_mantem(self):
        pagamento, produto = _pagamento_com_produto(Status.PENDENTE)
        aplicar_status(pagamento, Status.APROVADO, origem="webhook")

        aplicar_status(pagamento, Status.EM_DISPUTA, origem="webhook")
        assert ProdutoUsuario.objects.filter(
            usuario=pagamento.pedido.usuario, produto=produto
        ).exists()

        aplicar_status(pagamento, Status.APROVADO, origem="webhook")
        assert ProdutoUsuario.objects.filter(
            usuario=pagamento.pedido.usuario, produto=produto
        ).exists()
        assert list(
            pagamento.pedido.historico.values_list("status_novo", flat=True)
        ) == [
            "pago",
            "em_disputa",
            "pago",
        ]

    def test_disputa_perdida_revoga_acesso_e_registra_contestado(self):
        pagamento, produto = _pagamento_com_produto(Status.PENDENTE)
        aplicar_status(pagamento, Status.APROVADO, origem="webhook")
        aplicar_status(pagamento, Status.EM_DISPUTA, origem="webhook")

        aplicar_status(pagamento, Status.CHARGEBACK, origem="webhook")

        pagamento.refresh_from_db()
        assert pagamento.status == Status.CHARGEBACK
        assert not ProdutoUsuario.objects.filter(
            usuario=pagamento.pedido.usuario, produto=produto
        ).exists()
        assert list(
            pagamento.pedido.historico.values_list("status_novo", flat=True)
        ) == ["pago", "em_disputa", "contestado"]

    def test_recusado_e_cancelado_nao_geram_historico_do_pedido(self):
        for novo in (Status.RECUSADO, Status.CANCELADO):
            pagamento = PagamentoFactory(status=Status.PENDENTE)
            aplicar_status(pagamento, novo, origem="webhook")
            assert not pagamento.pedido.historico.exists()

    def test_id_evento_externo_e_unico_quando_preenchido(self):
        pagamento = PagamentoFactory()
        aplicar_status(
            pagamento, Status.PENDENTE, origem="webhook", id_evento_externo="evt_1"
        )

        from django.db import IntegrityError
        from django.db import transaction

        with pytest.raises(IntegrityError), transaction.atomic():
            aplicar_status(
                pagamento, Status.PENDENTE, origem="webhook", id_evento_externo="evt_1"
            )

    def test_id_evento_externo_vazio_nao_e_unico(self):
        pagamento = PagamentoFactory()
        aplicar_status(pagamento, Status.PENDENTE, origem="reconciliacao")
        aplicar_status(pagamento, Status.PENDENTE, origem="reconciliacao")

        assert PagamentoEvento.objects.filter(pagamento=pagamento).count() == 2


class TestConferirAprovacao:
    def test_cobranca_que_confere_aprova(self, caplog):
        pagamento = PagamentoFactory()

        with caplog.at_level(logging.ERROR, logger="omiva.pagamentos.services"):
            resultado = conferir_aprovacao(
                pagamento, Status.APROVADO, valor_cobrado_de(pagamento)
            )

        assert resultado == Status.APROVADO
        assert not caplog.records

    @pytest.mark.parametrize(
        ("campos", "trecho_do_log"),
        [
            ({"centavos": 9999}, "valor em centavos: esperado 10000, recebido 9999"),
            ({"centavos": None}, "valor em centavos: esperado 10000, recebido None"),
            ({"moeda": "usd"}, "moeda: esperado 'brl', recebido 'usd'"),
            ({"metadata": {}}, "pagamento_id: esperado"),
        ],
    )
    def test_divergencia_mantem_pendente_e_loga_error(
        self, caplog, campos, trecho_do_log
    ):
        pagamento = PagamentoFactory()

        with caplog.at_level(logging.ERROR, logger="omiva.pagamentos.services"):
            resultado = conferir_aprovacao(
                pagamento, Status.APROVADO, valor_cobrado_de(pagamento, **campos)
            )

        assert resultado == Status.PENDENTE
        assert caplog.records[0].levelno == logging.ERROR
        assert f"#{pagamento.pk} NÃO aprovado" in caplog.text
        assert trecho_do_log in caplog.text

    @pytest.mark.parametrize("campo", ["pagamento_id", "pedido_id"])
    def test_metadata_de_outra_cobranca_mantem_pendente(self, campo):
        pagamento = PagamentoFactory()
        cobrado = valor_cobrado_de(pagamento)
        metadata = {**cobrado.metadata, campo: "999999"}

        resultado = conferir_aprovacao(
            pagamento,
            Status.APROVADO,
            valor_cobrado_de(pagamento, metadata=metadata),
        )

        assert resultado == Status.PENDENTE

    def test_cobranca_de_outro_ambiente_mantem_pendente(self, caplog):
        """issue #201: metadata de outro ambiente na mesma conta do provedor."""
        pagamento = PagamentoFactory()
        metadata = {**valor_cobrado_de(pagamento).metadata, "ambiente": "outro"}

        with caplog.at_level(logging.ERROR, logger="omiva.pagamentos.services"):
            resultado = conferir_aprovacao(
                pagamento,
                Status.APROVADO,
                valor_cobrado_de(pagamento, metadata=metadata),
            )

        assert resultado == Status.PENDENTE
        assert "ambiente: esperado" in caplog.text

    def test_cobranca_anterior_a_chave_de_ambiente_aprova(self):
        pagamento = PagamentoFactory()
        metadata = {
            "pagamento_id": str(pagamento.pk),
            "pedido_id": str(pagamento.pedido_id),
        }

        resultado = conferir_aprovacao(
            pagamento,
            Status.APROVADO,
            valor_cobrado_de(pagamento, metadata=metadata),
        )

        assert resultado == Status.APROVADO

    def test_sem_cobranca_informada_mantem_pendente(self):
        pagamento = PagamentoFactory()

        assert conferir_aprovacao(pagamento, Status.APROVADO, None) == Status.PENDENTE

    def test_disputa_ganha_nao_e_conferida(self):
        """EM_DISPUTA -> APROVADO chega por evento de disputa, que não traz a
        cobrança; só a aprovação inicial é conferida."""
        pagamento = PagamentoFactory(status=Status.EM_DISPUTA)

        assert conferir_aprovacao(pagamento, Status.APROVADO, None) == Status.APROVADO

    def test_reabertura_de_cancelado_tambem_e_conferida(self, caplog):
        """CANCELADO -> APROVADO (issue #197) libera acesso como a aprovação
        inicial, então passa pela mesma conferência; a divergência mantém
        o status atual."""
        pagamento = PagamentoFactory(status=Status.CANCELADO)

        with caplog.at_level(logging.ERROR, logger="omiva.pagamentos.services"):
            resultado = conferir_aprovacao(
                pagamento, Status.APROVADO, valor_cobrado_de(pagamento, centavos=1)
            )

        assert resultado == Status.CANCELADO
        assert "NÃO aprovado" in caplog.text

    def test_outros_status_passam_direto(self):
        pagamento = PagamentoFactory()

        assert conferir_aprovacao(pagamento, Status.CANCELADO, None) == Status.CANCELADO


class TestRegistrarIdTransacao:
    def test_grava_quando_vazio(self):
        pagamento = PagamentoFactory()

        assert registrar_id_transacao(pagamento, "pi_1")

        pagamento.refresh_from_db()
        assert pagamento.id_transacao_externo == "pi_1"

    def test_nao_sobrescreve_nem_grava_vazio(self):
        pagamento = PagamentoFactory(id_transacao_externo="pi_1")

        assert not registrar_id_transacao(pagamento, "pi_2")
        assert not registrar_id_transacao(PagamentoFactory(), "")

        pagamento.refresh_from_db()
        assert pagamento.id_transacao_externo == "pi_1"


class TestChaveIdempotencia:
    def test_inclui_prefixo_pk_e_operacao(self):
        with override_settings(PAGAMENTOS_IDEMPOTENCY_PREFIX="staging"):
            pagamento = PagamentoFactory()

            assert (
                chave_idempotencia(pagamento, "checkout-session")
                == f"staging-pagamento-{pagamento.pk}-checkout-session"
            )

    def test_prefixos_diferentes_geram_chaves_diferentes(self):
        """issue #118: o mesmo pk em dois ambientes não pode gerar a mesma
        idempotency key."""
        pagamento = PagamentoFactory()

        with override_settings(PAGAMENTOS_IDEMPOTENCY_PREFIX="producao"):
            chave_producao = chave_idempotencia(pagamento, "refund-total")
        with override_settings(PAGAMENTOS_IDEMPOTENCY_PREFIX="staging"):
            chave_staging = chave_idempotencia(pagamento, "refund-total")

        assert chave_producao != chave_staging


class TestSolicitarEstornoTotal:
    @staticmethod
    def _com_gateway(refund_id="re_1"):
        from unittest.mock import MagicMock
        from unittest.mock import patch

        gateway = MagicMock()
        gateway.estornar.return_value = refund_id
        return gateway, patch(
            "omiva.pagamentos.services.obter_gateway", return_value=gateway
        )

    def test_aprovado_chama_o_gateway_e_registra_evento_sem_mudar_status(self):
        pagamento = PagamentoFactory(
            status=Status.APROVADO, id_transacao_externo="pi_1"
        )
        gateway, patcher = self._com_gateway()

        with patcher:
            refund_id = solicitar_estorno_total(pagamento.pk, usuario_id=99)

        assert refund_id == "re_1"
        gateway.estornar.assert_called_once()
        assert gateway.estornar.call_args.args[0].pk == pagamento.pk
        pagamento.refresh_from_db()
        assert pagamento.status == Status.APROVADO
        evento = pagamento.eventos.get()
        assert evento.origem == PagamentoEvento.Origem.ADMIN
        assert evento.tipo_evento == "app.estorno_solicitado"
        assert evento.payload == {
            "refund_id": "re_1",
            "usuario_id": 99,
            "centavos": 10000,
        }

    @pytest.mark.parametrize(
        ("status", "id_transacao"),
        [
            (Status.PENDENTE, "pi_1"),
            (Status.ESTORNADO, "pi_1"),
            (Status.EM_DISPUTA, "pi_1"),
            (Status.APROVADO, ""),
        ],
    )
    def test_recusa_sem_chamar_o_gateway(self, status, id_transacao):
        pagamento = PagamentoFactory(status=status, id_transacao_externo=id_transacao)
        gateway, patcher = self._com_gateway()

        with patcher, pytest.raises(EstornoNaoPermitido):
            solicitar_estorno_total(pagamento.pk, usuario_id=99)

        gateway.estornar.assert_not_called()
        assert not pagamento.eventos.exists()
