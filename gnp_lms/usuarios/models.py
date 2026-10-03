from typing import ClassVar

from django.contrib.auth.models import AbstractUser
from django.db.models import CharField
from django.db.models import EmailField
from django.utils.translation import gettext_lazy as _

from .managers import UserManager


class Usuario(AbstractUser):
    """
    Default custom user model for gnp-lms.
    If adding fields that need to be filled at user signup,
    check forms.SignupForm and forms.SocialSignupForms accordingly.
    """

    # First and last name do not cover name patterns around the globe
    nome = CharField(_("Nome do usuário"), blank=True, max_length=255)
    primeiro_nome = None  # type: ignore[assignment]
    ultimo_nome = None  # type: ignore[assignment]
    email = EmailField(_("Endereço de e-mail"), unique=True)
    username = None  # type: ignore[assignment]

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = []

    objects: ClassVar[UserManager] = UserManager()

    @property
    def iniciais(self) -> str:
        """Iniciais do primeiro e do último nome, para o avatar do perfil.
        Sem nome, usa a primeira letra do e-mail."""
        partes = self.nome.split()
        if not partes:
            return self.email[:1].upper()
        if len(partes) == 1:
            return partes[0][:1].upper()
        return (partes[0][:1] + partes[-1][:1]).upper()
