from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _midia_protegida_root(monkeypatch) -> None:
    """As factories de conteudos dependem dessa variável de ambiente (ver
    conteudos/tests/conftest.py)."""
    monkeypatch.setenv("MIDIA_PROTEGIDA_ROOT", "protegido")
