from __future__ import annotations

from pathlib import Path

import pytest
from django.conf import settings
from django.core.files.base import ContentFile

from omiva.conteudos.tests.factories import ArquivoFactory

pytestmark = pytest.mark.django_db


def _no_disco(arquivo):
    return Path(settings.MIDIA_PROTEGIDA_ROOT) / arquivo.arquivo_url.name


class TestArquivoNoDisco:
    def test_apagar_o_registro_apaga_o_arquivo(
        self, django_capture_on_commit_callbacks
    ):
        arquivo = ArquivoFactory()
        caminho = _no_disco(arquivo)
        assert caminho.exists()

        with django_capture_on_commit_callbacks(execute=True):
            arquivo.delete()

        assert not caminho.exists()

    def test_apagar_o_produto_apaga_os_arquivos(
        self, django_capture_on_commit_callbacks
    ):
        arquivo = ArquivoFactory()
        caminho = _no_disco(arquivo)

        with django_capture_on_commit_callbacks(execute=True):
            arquivo.produto.delete()

        assert not caminho.exists()

    def test_trocar_o_arquivo_apaga_o_antigo(self, django_capture_on_commit_callbacks):
        arquivo = ArquivoFactory()
        antigo = _no_disco(arquivo)

        with django_capture_on_commit_callbacks(execute=True):
            arquivo.arquivo_url.save("novo.pdf", ContentFile(b"novo"))

        assert not antigo.exists()
        assert _no_disco(arquivo).exists()

    def test_salvar_sem_trocar_o_arquivo_mantem(
        self, django_capture_on_commit_callbacks
    ):
        arquivo = ArquivoFactory()
        caminho = _no_disco(arquivo)

        with django_capture_on_commit_callbacks(execute=True):
            arquivo.nome = "Outro nome"
            arquivo.save()

        assert caminho.exists()
