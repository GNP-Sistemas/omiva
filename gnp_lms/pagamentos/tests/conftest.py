from __future__ import annotations

import uuid

import pytest


@pytest.fixture(autouse=True)
def _midia_protegida_root(monkeypatch) -> None:
    """Os testes de pagamentos criam Modulo/Arquivo via as factories de
    conteudos, que leem MIDIA_PROTEGIDA_ROOT direto do ambiente (ver
    conteudos/tests/conftest.py)."""
    monkeypatch.setenv("MIDIA_PROTEGIDA_ROOT", "protegido")


@pytest.fixture(autouse=True)
def _isolar_testes_stripe(request, settings) -> None:
    """Para testes marcados com `stripe` (que chamam a sandbox de verdade):

    - pula se a chave não for de teste — nunca rodar contra a conta live;
    - troca STRIPE_IDEMPOTENCY_PREFIX por um valor único por teste. A chave
      de idempotência é prefixo + pk do Pagamento, e a Stripe a guarda por
      24h com os parâmetros da requisição original. Entre execuções os pks
      se repetem (banco recriado, ou o mesmo pk no runserver e no teste) e,
      com o prefixo fixo, a Stripe recusaria a requisição (parâmetros
      diferentes) ou devolveria o objeto de uma execução anterior.
    """
    if request.node.get_closest_marker("stripe") is None:
        return
    if not settings.STRIPE_API_KEY.startswith("sk_test_"):
        pytest.skip("STRIPE_API_KEY ausente ou não é uma chave de teste (sk_test_).")
    settings.STRIPE_IDEMPOTENCY_PREFIX = f"teste-{uuid.uuid4().hex}"
