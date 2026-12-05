from __future__ import annotations

from django.test import override_settings

from omiva.pagamentos import gateways
from omiva.pagamentos.checks import verificar_configuracao_pagamentos
from omiva.pagamentos.gateways import Capacidades
from omiva.pagamentos.gateways import Meio
from omiva.pagamentos.gateways.falso import GatewayFalso


def _ids(mensagens):
    return [m.id for m in mensagens]


class GatewaySemSplit(GatewayFalso):
    provedor = "sem_split"
    capacidades = Capacidades(
        split_n_recebedores=False,
        repasse_controlado=False,
        meios=frozenset({Meio.PIX}),
    )


class GatewayComChaveErrada(GatewayFalso):
    provedor = "outro_nome"


class TestVerificarConfiguracaoPagamentos:
    def test_gateway_registrado_e_prefixo_proprio_passam_em_debug(self):
        with override_settings(DEBUG=True, PAGAMENTOS_IDEMPOTENCY_PREFIX="producao"):
            assert verificar_configuracao_pagamentos(None) == []

    def test_sem_gateway_registrado_passa(self, monkeypatch):
        """Sem adaptador, nada fica à venda, mas o boot não cai."""
        monkeypatch.setattr(gateways, "GATEWAYS", {})
        monkeypatch.setattr("omiva.pagamentos.checks.GATEWAYS", {})
        with override_settings(DEBUG=False, PAGAMENTOS_IDEMPOTENCY_PREFIX="producao"):
            assert verificar_configuracao_pagamentos(None) == []

    def test_gateway_sem_as_capacidades_obrigatorias_e_erro(self, monkeypatch):
        monkeypatch.setitem(
            gateways.GATEWAYS,
            "sem_split",
            "omiva.pagamentos.tests.test_checks.GatewaySemSplit",
        )
        with override_settings(DEBUG=True, PAGAMENTOS_IDEMPOTENCY_PREFIX="producao"):
            mensagens = verificar_configuracao_pagamentos(None)

        assert _ids(mensagens) == ["pagamentos.E002"]
        assert "'sem_split'" in mensagens[0].msg
        assert "split com vários recebedores" in mensagens[0].msg
        assert "repasse controlado pela plataforma" in mensagens[0].msg

    def test_chave_do_registro_diferente_do_provedor_e_erro(self, monkeypatch):
        monkeypatch.setitem(
            gateways.GATEWAYS,
            "chave",
            "omiva.pagamentos.tests.test_checks.GatewayComChaveErrada",
        )
        with override_settings(DEBUG=True, PAGAMENTOS_IDEMPOTENCY_PREFIX="producao"):
            mensagens = verificar_configuracao_pagamentos(None)

        assert _ids(mensagens) == ["pagamentos.E002"]
        assert "'outro_nome'" in mensagens[0].msg

    def test_gateway_falso_fora_de_debug_e_erro(self):
        with override_settings(DEBUG=False, PAGAMENTOS_IDEMPOTENCY_PREFIX="producao"):
            assert _ids(verificar_configuracao_pagamentos(None)) == ["pagamentos.E003"]

    def test_prefixo_default_fora_de_debug_avisa(self, monkeypatch):
        monkeypatch.delitem(gateways.GATEWAYS, "falso")
        with override_settings(DEBUG=False, PAGAMENTOS_IDEMPOTENCY_PREFIX="omiva"):
            assert _ids(verificar_configuracao_pagamentos(None)) == ["pagamentos.W003"]

    def test_prefixo_default_em_debug_nao_avisa(self):
        with override_settings(DEBUG=True, PAGAMENTOS_IDEMPOTENCY_PREFIX="omiva"):
            assert verificar_configuracao_pagamentos(None) == []
