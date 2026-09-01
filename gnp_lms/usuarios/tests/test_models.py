from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from gnp_lms.usuarios.models import Usuario


def test_user_get_absolute_url(user: Usuario):
    assert user.get_absolute_url() == f"/usuarios/{user.pk}/"
