from __future__ import annotations

from factory import Faker
from factory import post_generation
from factory.django import DjangoModelFactory

from gnp_lms.usuarios.models import Usuario


class UsuarioFactory(DjangoModelFactory[Usuario]):
    email = Faker("email")
    name = Faker("name")

    @post_generation
    def password(self: Usuario, create: bool, extracted: str | None, **kwargs):  # noqa: FBT001
        password = (
            extracted
            if extracted
            else Faker(
                "password",
                length=42,
                special_chars=True,
                digits=True,
                upper_case=True,
                lower_case=True,
            ).evaluate(None, None, extra={"locale": None})
        )
        self.set_password(password)
        if create:
            self.save()

    class Meta:
        model = Usuario
        django_get_or_create = ["email"]
        skip_postgeneration_save = True
