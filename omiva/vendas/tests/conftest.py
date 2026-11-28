from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _midia_protegida_root(monkeypatch) -> None:
    """Garante um MIDIA_PROTEGIDA_ROOT relativo e previsível nos testes.

    Os testes de vendas criam Arquivo/Aula via as factories de conteudos,
    que dependem dessa variável de ambiente (ver conteudos/tests/conftest.py).
    """
    monkeypatch.setenv("MIDIA_PROTEGIDA_ROOT", "protegido")
