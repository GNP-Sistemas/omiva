"""Suíte de contrato que todo adaptador de gateway precisa passar.

Para um adaptador novo, crie no app um teste que herda daqui e fornece a
fixture `gateway` (e, se o adaptador fala com a rede, os dublês ou o sandbox
que ele usa):

    class TestContratoPagarme(ContratoGateway):
        @pytest.fixture
        def gateway(self):
            return GatewayPagarme()

`requisicao_webhook_invalida` pode ser sobrescrita se o adaptador lê a
assinatura de outro jeito. Ver docs/gateways.rst.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.test import RequestFactory
from django.utils import timezone

from omiva.financeiro import services as financeiro
from omiva.financeiro.rateio import de_centavos
from omiva.pagamentos.gateways import GATEWAYS
from omiva.pagamentos.gateways import CobrancaConcluida
from omiva.pagamentos.gateways import CobrancaCriada
from omiva.pagamentos.gateways import Meio
from omiva.pagamentos.gateways import Recebedor
from omiva.pagamentos.gateways import RepasseCriado
from omiva.pagamentos.gateways import Saldo
from omiva.pagamentos.gateways import SituacaoCobranca
from omiva.pagamentos.gateways import SituacaoRecebedor
from omiva.pagamentos.gateways import StatusRepasse
from omiva.pagamentos.gateways import TipoCheckout
from omiva.pagamentos.gateways import WebhookInvalido
from omiva.pagamentos.models import Pagamento
from omiva.pagamentos.services import comprador_do_pedido
from omiva.pagamentos.tests.factories import PagamentoFactory
from omiva.usuarios.tests.factories import DadosCadastraisFactory
from omiva.vendas.tests.factories import PedidoComItemFactory


@pytest.mark.django_db
class ContratoGateway:
    @pytest.fixture
    def gateway(self):
        raise NotImplementedError

    def requisicao_webhook_invalida(self):
        return RequestFactory().post(
            "/pagamentos/webhook/x/", data=b"{}", content_type="application/json"
        )

    def _pagamento(self, gateway, *, meio=Meio.PIX, parcelas=1):
        pedido = PedidoComItemFactory(preco=Decimal("100.00"))
        calculo = financeiro.calcular_para_pedido(pedido, parcelas=parcelas)
        pagamento = PagamentoFactory(
            pedido=pedido,
            provedor=gateway.provedor,
            valor=de_centavos(calculo.total_centavos),
            meio=meio,
            parcelas=parcelas,
            id_externo="",
            rateio=False,
        )
        rateio = financeiro.registrar_rateio(
            pagamento, calculo, financeiro.produtor_do_pedido(pedido)
        )
        return pagamento, rateio

    # Declaração
    # --------------------------------------------------------------------------

    def test_registrado_com_a_propria_chave(self, gateway):
        assert gateway.provedor in GATEWAYS
        assert gateway.nome

    def test_tem_as_capacidades_obrigatorias(self, gateway):
        capacidades = gateway.capacidades
        assert capacidades.faltas_obrigatorias() == []
        assert capacidades.meios <= set(Meio.values)
        assert capacidades.parcelas_max >= 1
        assert capacidades.valor_minimo_centavos >= 0

    def test_config_checkout_de_cada_meio(self, gateway):
        for meio in gateway.capacidades.meios:
            config = gateway.config_checkout(meio)
            assert config.tipo in TipoCheckout.values
            if config.tipo == TipoCheckout.CARTAO:
                assert config.scripts, "o cartão precisa de JS de tokenização"
            for script in config.scripts:
                if script.startswith("https://"):
                    origem = "/".join(script.split("/")[:3])
                    assert origem in config.origens_csp.get("script-src", ()), (
                        f"{origem} precisa estar na CSP"
                    )

    # Cobrança
    # --------------------------------------------------------------------------

    def test_cobranca_pix(self, gateway):
        if Meio.PIX not in gateway.capacidades.meios:
            pytest.skip("gateway sem Pix")
        pagamento, rateio = self._pagamento(gateway)

        cobranca = gateway.criar_cobranca(
            pagamento,
            "https://omiva.test/retorno/",
            expira_em=timezone.now() + timedelta(hours=24),
            rateio=financeiro.partes_para_gateway(rateio),
            comprador=comprador_do_pedido(pagamento.pedido),
        )

        assert isinstance(cobranca, CobrancaCriada)
        assert cobranca.id_externo
        if gateway.config_checkout(Meio.PIX).tipo == TipoCheckout.PIX:
            assert cobranca.pix_copia_e_cola
        else:
            assert cobranca.url_pagamento

        pagamento.id_externo = cobranca.id_externo
        pagamento.save()
        situacao = gateway.consultar_status(pagamento)
        assert isinstance(situacao, SituacaoCobranca)
        assert situacao.status in Pagamento.Status.values
        assert situacao.cobrado.centavos == rateio.total_centavos
        assert situacao.cobrado.metadata["pagamento_id"] == str(pagamento.pk)

        recuperada = None
        try:
            recuperada = gateway.recuperar_cobranca(pagamento)
        except CobrancaConcluida:
            pass
        assert recuperada is None or recuperada.id_externo

    def test_cobranca_cartao_parcelado(self, gateway):
        capacidades = gateway.capacidades
        if Meio.CARTAO not in capacidades.meios or capacidades.parcelas_max < 3:
            pytest.skip("gateway sem cartão parcelado")
        pagamento, rateio = self._pagamento(gateway, meio=Meio.CARTAO, parcelas=3)

        cobranca = gateway.criar_cobranca(
            pagamento,
            "https://omiva.test/retorno/",
            expira_em=timezone.now() + timedelta(hours=24),
            rateio=financeiro.partes_para_gateway(rateio),
            comprador=comprador_do_pedido(pagamento.pedido),
            token_cartao=self.token_cartao_aprovado(),
        )

        assert cobranca.id_externo

    def token_cartao_aprovado(self):
        return "tok_falso_4242"

    def test_prazos_de_liquidacao(self, gateway):
        aprovado_em = timezone.now()
        for meio in gateway.capacidades.meios:
            parcelas = gateway.capacidades.parcelas_max if meio == Meio.CARTAO else 1
            prazos = gateway.prazos_liquidacao(meio, parcelas, aprovado_em)
            assert len(prazos) == parcelas
            assert all(prazo >= aprovado_em for prazo in prazos)
            assert prazos == sorted(prazos)

    def test_estorno_idempotente_pela_chave(self, gateway):
        pagamento, rateio = self._pagamento(gateway)
        pagamento.status = Pagamento.Status.APROVADO
        pagamento.id_transacao_externo = "tr_contrato"
        pagamento.save()
        partes = financeiro.partes_do_estorno(pagamento, rateio.total_centavos)

        primeiro = gateway.estornar(
            pagamento, centavos=rateio.total_centavos, rateio=partes, chave="k1"
        )
        segundo = gateway.estornar(
            pagamento, centavos=rateio.total_centavos, rateio=partes, chave="k1"
        )

        assert primeiro
        assert primeiro == segundo

    # Recebedor, saldo e repasse
    # --------------------------------------------------------------------------

    def test_recebedor(self, gateway):
        usuario = DadosCadastraisFactory(
            usuario__nome_completo="Ana Recebedora"
        ).usuario

        recebedor = gateway.criar_recebedor(usuario, chave=f"contrato-{usuario.pk}")

        assert isinstance(recebedor, Recebedor)
        assert recebedor.id_externo
        assert recebedor.situacao in SituacaoRecebedor.values
        consultado = gateway.consultar_recebedor(recebedor.id_externo)
        assert consultado.id_externo == recebedor.id_externo
        assert consultado.situacao in SituacaoRecebedor.values
        assert gateway.link_verificacao(recebedor.id_externo)

        saldo = gateway.consultar_saldo(recebedor.id_externo)
        assert isinstance(saldo, Saldo)
        assert isinstance(saldo.total_centavos, int)

    def test_repasse_idempotente_pela_chave(self, gateway):
        usuario = DadosCadastraisFactory(
            usuario__nome_completo="Ana Recebedora"
        ).usuario
        recebedor = gateway.criar_recebedor(usuario, chave=f"contrato-{usuario.pk}")

        primeiro = gateway.criar_repasse(recebedor.id_externo, 1000, chave="r1")
        segundo = gateway.criar_repasse(recebedor.id_externo, 1000, chave="r1")

        assert isinstance(primeiro, RepasseCriado)
        assert primeiro.status in StatusRepasse.values
        assert primeiro.id_externo == segundo.id_externo

    # Webhook
    # --------------------------------------------------------------------------

    def test_webhook_sem_assinatura_valida_e_recusado(self, gateway):
        with pytest.raises(WebhookInvalido):
            gateway.processar_webhook(self.requisicao_webhook_invalida())
