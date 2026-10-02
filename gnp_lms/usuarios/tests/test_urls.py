from __future__ import annotations

from django.urls import resolve
from django.urls import reverse


def test_meu_perfil():
    assert reverse("meu_perfil") == "/meu-perfil/"
    assert resolve("/meu-perfil/").view_name == "meu_perfil"


def test_usuario_listar_admin():
    assert reverse("usuarios:usuario_listar_admin") == "/usuarios/listar/"
    assert resolve("/usuarios/listar/").view_name == "usuarios:usuario_listar_admin"


def test_usuario_detalhar_admin():
    assert (
        reverse("usuarios:usuario_detalhar_admin", kwargs={"pk": 1}) == "/usuarios/1/"
    )
    assert resolve("/usuarios/1/").view_name == "usuarios:usuario_detalhar_admin"


def test_update():
    assert reverse("usuarios:update") == "/usuarios/~update/"
    assert resolve("/usuarios/~update/").view_name == "usuarios:update"


def test_redirect():
    assert reverse("usuarios:redirect") == "/usuarios/~redirect/"
    assert resolve("/usuarios/~redirect/").view_name == "usuarios:redirect"
