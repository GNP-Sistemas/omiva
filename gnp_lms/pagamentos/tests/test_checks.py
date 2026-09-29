from __future__ import annotations

from django.test import override_settings

from gnp_lms.pagamentos.checks import verificar_configuracao_stripe

_CHAVES_OK = {
    "PAGAMENTOS_GATEWAY_PADRAO": "stripe",
    "STRIPE_API_KEY": "sk_live_x",
    "STRIPE_PUBLIC_KEY": "pk_live_x",
    "STRIPE_WEBHOOK_SECRET": "whsec_x",
    "STRIPE_IDEMPOTENCY_PREFIX": "producao",
}


def _ids(mensagens):
    return [m.id for m in mensagens]


class TestVerificarConfiguracaoStripe:
    def test_tudo_preenchido_nao_reclama(self):
        with override_settings(DEBUG=False, **_CHAVES_OK):
            assert verificar_configuracao_stripe(None) == []

    def test_chave_vazia_fora_de_debug_e_erro(self):
        with override_settings(
            DEBUG=False, **{**_CHAVES_OK, "STRIPE_WEBHOOK_SECRET": ""}
        ):
            mensagens = verificar_configuracao_stripe(None)

        assert _ids(mensagens) == ["pagamentos.E001"]
        assert "STRIPE_WEBHOOK_SECRET" in mensagens[0].msg

    def test_chave_vazia_em_debug_e_so_aviso(self):
        with override_settings(DEBUG=True, **{**_CHAVES_OK, "STRIPE_API_KEY": ""}):
            assert _ids(verificar_configuracao_stripe(None)) == ["pagamentos.W001"]

    def test_chave_de_teste_fora_de_debug_e_aviso(self):
        with override_settings(
            DEBUG=False, **{**_CHAVES_OK, "STRIPE_API_KEY": "sk_test_x"}
        ):
            assert _ids(verificar_configuracao_stripe(None)) == ["pagamentos.W002"]

    def test_chave_de_teste_em_debug_nao_reclama(self):
        with override_settings(
            DEBUG=True, **{**_CHAVES_OK, "STRIPE_API_KEY": "sk_test_x"}
        ):
            assert verificar_configuracao_stripe(None) == []

    def test_outro_gateway_nao_exige_chaves_da_stripe(self):
        with override_settings(
            DEBUG=False,
            PAGAMENTOS_GATEWAY_PADRAO="manual",
            STRIPE_API_KEY="",
            STRIPE_PUBLIC_KEY="",
            STRIPE_WEBHOOK_SECRET="",
            STRIPE_IDEMPOTENCY_PREFIX="",
        ):
            assert verificar_configuracao_stripe(None) == []

    def test_prefixo_de_idempotencia_default_fora_de_debug_e_aviso(self):
        with override_settings(
            DEBUG=False, **{**_CHAVES_OK, "STRIPE_IDEMPOTENCY_PREFIX": "gnp-lms"}
        ):
            assert _ids(verificar_configuracao_stripe(None)) == ["pagamentos.W003"]

    def test_prefixo_de_idempotencia_default_em_debug_nao_reclama(self):
        with override_settings(
            DEBUG=True, **{**_CHAVES_OK, "STRIPE_IDEMPOTENCY_PREFIX": "gnp-lms"}
        ):
            assert verificar_configuracao_stripe(None) == []

    def test_prefixo_de_idempotencia_customizado_nao_reclama(self):
        with override_settings(DEBUG=False, **_CHAVES_OK):
            assert verificar_configuracao_stripe(None) == []
