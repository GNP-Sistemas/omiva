from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _midia_protegida_root(monkeypatch) -> None:
    """Garante um MIDIA_PROTEGIDA_ROOT relativo e previsível nos testes.

    gerar_caminho_midia_protegida_arquivo/video leem essa variável de
    ambiente diretamente (fora do settings), então sem isso os testes
    ficam reféns do valor configurado na máquina de quem os executa.
    """
    monkeypatch.setenv("MIDIA_PROTEGIDA_ROOT", "protegido")
