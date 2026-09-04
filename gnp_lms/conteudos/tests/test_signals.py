from __future__ import annotations

import pytest

from gnp_lms.conteudos.models import AulaUsuario
from gnp_lms.conteudos.tests.factories import AulaFactory
from gnp_lms.conteudos.tests.factories import ModuloFactory
from gnp_lms.conteudos.tests.factories import ModuloUsuarioFactory
from gnp_lms.usuarios.tests.factories import UsuarioFactory

pytestmark = pytest.mark.django_db


def test_aula_criada_apos_compra_do_modulo_libera_acesso_para_donos():
    modulo = ModuloFactory()
    dono = ModuloUsuarioFactory(modulo=modulo).usuario

    aula = AulaFactory(modulo=modulo)

    assert AulaUsuario.objects.filter(usuario=dono, aula=aula).exists()


def test_aula_criada_nao_libera_para_usuario_sem_o_modulo():
    modulo = ModuloFactory()
    ModuloUsuarioFactory(modulo=ModuloFactory())  # dono de outro módulo
    outro_usuario = UsuarioFactory()

    aula = AulaFactory(modulo=modulo)

    assert not AulaUsuario.objects.filter(usuario=outro_usuario, aula=aula).exists()
    assert AulaUsuario.objects.filter(aula=aula).count() == 0


def test_atualizar_aula_existente_nao_duplica_acesso():
    modulo = ModuloFactory()
    dono = ModuloUsuarioFactory(modulo=modulo).usuario
    aula = AulaFactory(modulo=modulo)

    assert AulaUsuario.objects.filter(usuario=dono, aula=aula).count() == 1

    aula.descricao = "Descrição atualizada"
    aula.save()

    assert AulaUsuario.objects.filter(usuario=dono, aula=aula).count() == 1
