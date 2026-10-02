from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from gnp_lms.usuarios.models import Usuario


import pytest

from gnp_lms.usuarios.tests.factories import UsuarioFactory


def test_user_nao_tem_get_absolute_url(user: Usuario):
    # O perfil fica em /meu-perfil/ (sempre o usuário logado), então não há
    # uma URL por usuário para o "Ver no site" do admin.
    assert not hasattr(user, "get_absolute_url")


@pytest.mark.parametrize(
    ("nome", "esperado"),
    [
        ("Gustavo Nelson Paganelli", "GP"),
        ("  maria   silva ", "MS"),
        ("Ana", "A"),
        ("", "Z"),
    ],
)
def test_iniciais(db, nome: str, esperado: str):
    usuario = UsuarioFactory.create(nome=nome, email="zeca@example.com")
    assert usuario.iniciais == esperado
