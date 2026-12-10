from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from omiva.usuarios.models import Usuario


import pytest

from django.core.exceptions import ValidationError

from omiva.usuarios.models import DadosCadastrais
from omiva.usuarios.tests.factories import DadosCadastraisFactory
from omiva.usuarios.tests.factories import ProdutorFactory
from omiva.usuarios.tests.factories import UsuarioFactory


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
    usuario = UsuarioFactory.create(nome_completo=nome, email="zeca@example.com")
    assert usuario.iniciais == esperado


class TestNomeCompleto:
    def test_salva_com_os_espacos_normalizados(self, db):
        usuario = UsuarioFactory(nome_completo="  Ana   Souza ")

        usuario.refresh_from_db()
        assert usuario.nome_completo == "Ana Souza"

    def test_opcional_mas_validado_se_preenchido(self, db):
        usuario = UsuarioFactory(nome_completo="")
        usuario.full_clean()

        usuario.nome_completo = "Ana"
        with pytest.raises(ValidationError) as erro:
            usuario.full_clean()
        assert "nome_completo" in erro.value.message_dict


class TestEhRecebedor:
    def test_comprador_nao_e(self, db):
        assert not UsuarioFactory().eh_recebedor

    def test_quem_tem_dados_cadastrais_e(self, db):
        assert DadosCadastraisFactory().usuario.eh_recebedor

    def test_produtor_e(self, db):
        assert ProdutorFactory(conta_recebimento=False).usuario.eh_recebedor


class TestNomePublico:
    """#30: o "Por" da página do produto e do checkout."""

    def test_pessoa_fisica_usa_o_nome_completo(self, db):
        produtor = ProdutorFactory(usuario__nome_completo="Ana Souza")
        DadosCadastraisFactory(usuario=produtor.usuario)

        assert produtor.nome_publico == "Ana Souza"

    def test_pessoa_juridica_usa_o_nome_fantasia(self, db):
        produtor = ProdutorFactory(usuario__nome_completo="Ana Souza")
        DadosCadastraisFactory(
            usuario=produtor.usuario,
            tipo_pessoa=DadosCadastrais.TipoPessoa.JURIDICA,
            documento="11222333000181",
            razao_social="Ana Cursos LTDA",
            nome_fantasia="Ana Cursos",
        )

        assert produtor.nome_publico == "Ana Cursos"

    def test_pessoa_juridica_sem_fantasia_usa_a_razao_social(self, db):
        produtor = ProdutorFactory()
        DadosCadastraisFactory(
            usuario=produtor.usuario,
            tipo_pessoa=DadosCadastrais.TipoPessoa.JURIDICA,
            documento="11222333000181",
            razao_social="Ana Cursos LTDA",
        )

        assert produtor.nome_publico == "Ana Cursos LTDA"

    def test_sem_dados_cadastrais_usa_o_nome_da_conta(self, db):
        produtor = ProdutorFactory(usuario__nome_completo="Ana Souza")

        assert produtor.nome_publico == "Ana Souza"

    def test_sem_nome_fica_vazio(self, db):
        assert ProdutorFactory(usuario__nome_completo="").nome_publico == ""
