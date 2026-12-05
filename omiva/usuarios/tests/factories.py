from __future__ import annotations

from datetime import date
from decimal import Decimal

from factory import Faker
from factory import SubFactory
from factory import post_generation
from factory.django import DjangoModelFactory

from omiva.usuarios.models import DadosCadastrais
from omiva.usuarios.models import Produtor
from omiva.usuarios.models import Usuario


class UsuarioFactory(DjangoModelFactory[Usuario]):
    email = Faker("email")
    nome = Faker("name")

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


class DadosCadastraisFactory(DjangoModelFactory[DadosCadastrais]):
    usuario = SubFactory(UsuarioFactory)
    tipo_pessoa = DadosCadastrais.TipoPessoa.FISICA
    documento = "52998224725"
    telefone = "11987654321"
    nome_completo = Faker("name")
    data_nascimento = date(1990, 5, 20)
    renda_mensal = Decimal("5000.00")
    ocupacao = "Professora"
    cep = "01310100"
    logradouro = "Avenida Paulista"
    numero = "1000"
    bairro = "Bela Vista"
    cidade = "São Paulo"
    uf = "SP"

    class Meta:
        model = DadosCadastrais


class ProdutorFactory(DjangoModelFactory[Produtor]):
    """Produtor com conta de recebimento ativa no GatewayFalso, o gateway
    padrão dos testes: os produtos dele ficam à venda.
    `conta_recebimento=False` cria o produtor sem conta."""

    usuario = SubFactory(UsuarioFactory)

    class Meta:
        model = Produtor
        skip_postgeneration_save = True

    @post_generation
    def conta_recebimento(self, create, extracted, **kwargs):
        if not create or extracted is False:
            return
        from omiva.financeiro.tests.factories import ContaRecebimentoFactory

        ContaRecebimentoFactory(usuario=self.usuario)
