"""Module for all Form Tests."""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.utils.translation import gettext_lazy as _

from gnp_lms.usuarios.forms import UsuarioAdminCreationForm

if TYPE_CHECKING:
    from gnp_lms.usuarios.models import Usuario


class TestUsuarioAdminCreationForm:
    """
    Test class for all tests related to the UsuarioAdminCreationForm
    """

    def test_email_validation_error_msg(self, user: Usuario):
        """
        Tests UsuarioAdminCreation Form's unique validator functions correctly by testing:
            1) A new user with an existing email cannot be added.
            2) Only 1 error is raised by the UsuarioAdminCreationForm
            3) The desired error message is raised
        """

        # The user already exists,
        # hence cannot be created.
        form = UsuarioAdminCreationForm(
            {
                "email": user.email,
                "password1": user.password,
                "password2": user.password,
            },
        )

        assert not form.is_valid()
        assert len(form.errors) == 1
        assert "email" in form.errors
        assert form.errors["email"][0] == _("Esse e-mail já está sendo usado.")
