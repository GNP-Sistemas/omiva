from __future__ import annotations

import pytest
from django.urls import Resolver404
from django.urls import resolve
from django.urls import reverse


def test_meu_perfil():
    assert reverse("meu_perfil") == "/meu-perfil/"
    assert resolve("/meu-perfil/").view_name == "meu_perfil"


def test_rota_antiga_do_perfil_por_id_nao_existe():
    with pytest.raises(Resolver404):
        resolve("/usuarios/1/")


def test_update():
    assert reverse("usuarios:update") == "/usuarios/~update/"
    assert resolve("/usuarios/~update/").view_name == "usuarios:update"


def test_redirect():
    assert reverse("usuarios:redirect") == "/usuarios/~redirect/"
    assert resolve("/usuarios/~redirect/").view_name == "usuarios:redirect"
