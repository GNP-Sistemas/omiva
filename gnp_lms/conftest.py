from __future__ import annotations

from typing import TYPE_CHECKING

import types

import django_ratelimit.core
import pytest
from django.core.cache import cache

from gnp_lms.usuarios.tests.factories import UsuarioFactory

if TYPE_CHECKING:
    from gnp_lms.usuarios.models import Usuario


@pytest.fixture(autouse=True)
def _media_storage(settings, tmpdir) -> None:
    settings.MEDIA_ROOT = tmpdir.strpath
    settings.MIDIA_PROTEGIDA_ROOT = tmpdir.join("midia_protegida").strpath


@pytest.fixture
def user(db) -> Usuario:
    return UsuarioFactory.create()


@pytest.fixture
def ratelimit_ligado(settings, monkeypatch) -> None:
    """Liga o rate limit (desligado em config/settings/test.py) com o cache
    limpo e o relógio do django-ratelimit parado.

    A janela dele é fixa e vira num segundo que depende da chave
    (django_ratelimit.core._get_window); sem o relógio parado, as requisições
    de um teste podem cruzar essa virada e o contador zera no meio (#230).
    Só o `time` visto por django_ratelimit.core é trocado, não o global.
    """
    settings.RATELIMIT_ENABLE = True
    cache.clear()
    agora = django_ratelimit.core.time.time()
    monkeypatch.setattr(
        django_ratelimit.core, "time", types.SimpleNamespace(time=lambda: agora)
    )
