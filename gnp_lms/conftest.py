from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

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
