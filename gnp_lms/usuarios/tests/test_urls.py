from __future__ import annotations

from typing import TYPE_CHECKING

from django.urls import resolve
from django.urls import reverse

if TYPE_CHECKING:
    from gnp_lms.usuarios.models import Usuario


def test_detail(user: Usuario):
    assert reverse("usuarios:detail", kwargs={"pk": user.pk}) == f"/usuarios/{user.pk}/"
    assert resolve(f"/usuarios/{user.pk}/").view_name == "usuarios:detail"


def test_update():
    assert reverse("usuarios:update") == "/usuarios/~update/"
    assert resolve("/usuarios/~update/").view_name == "usuarios:update"


def test_redirect():
    assert reverse("usuarios:redirect") == "/usuarios/~redirect/"
    assert resolve("/usuarios/~redirect/").view_name == "usuarios:redirect"
