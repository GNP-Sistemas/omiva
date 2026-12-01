from __future__ import annotations

from django.test import override_settings

from omiva.conftest import PROVEDOR_TESTE
from omiva.pagamentos.checks import verificar_configuracao_pagamentos


def _ids(mensagens):
    return [m.id for m in mensagens]


class TestVerificarConfiguracaoPagamentos:
    def test_gateway_registrado_e_prefixo_proprio_passam(self):
        with override_settings(
            DEBUG=False,
            PAGAMENTOS_GATEWAY_PADRAO=PROVEDOR_TESTE,
            PAGAMENTOS_IDEMPOTENCY_PREFIX="producao",
        ):
            assert verificar_configuracao_pagamentos(None) == []

    def test_sem_gateway_configurado_passa(self):
        """Enquanto não há adaptador, o pagamento pelo site fica
        indisponível, mas o boot não cai."""
        with override_settings(
            DEBUG=False,
            PAGAMENTOS_GATEWAY_PADRAO="",
            PAGAMENTOS_IDEMPOTENCY_PREFIX="producao",
        ):
            assert verificar_configuracao_pagamentos(None) == []

    def test_gateway_nao_registrado_e_erro(self):
        with override_settings(
            DEBUG=True,
            PAGAMENTOS_GATEWAY_PADRAO="inexistente",
            PAGAMENTOS_IDEMPOTENCY_PREFIX="producao",
        ):
            mensagens = verificar_configuracao_pagamentos(None)

        assert _ids(mensagens) == ["pagamentos.E001"]
        assert "'inexistente'" in mensagens[0].msg

    def test_prefixo_default_fora_de_debug_avisa(self):
        with override_settings(
            DEBUG=False,
            PAGAMENTOS_GATEWAY_PADRAO=PROVEDOR_TESTE,
            PAGAMENTOS_IDEMPOTENCY_PREFIX="omiva",
        ):
            assert _ids(verificar_configuracao_pagamentos(None)) == ["pagamentos.W003"]

    def test_prefixo_default_em_debug_nao_avisa(self):
        with override_settings(
            DEBUG=True,
            PAGAMENTOS_GATEWAY_PADRAO=PROVEDOR_TESTE,
            PAGAMENTOS_IDEMPOTENCY_PREFIX="omiva",
        ):
            assert verificar_configuracao_pagamentos(None) == []
