from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _midia_protegida_root(monkeypatch) -> None:
    """Os testes de pagamentos criam Modulo/Arquivo via as factories de
    conteudos, que leem MIDIA_PROTEGIDA_ROOT direto do ambiente (ver
    conteudos/tests/conftest.py)."""
    monkeypatch.setenv("MIDIA_PROTEGIDA_ROOT", "protegido")
