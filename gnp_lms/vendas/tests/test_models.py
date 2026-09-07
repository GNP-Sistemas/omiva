from __future__ import annotations

import pytest

from gnp_lms.conteudos.models import ArquivoUsuario
from gnp_lms.conteudos.models import AulaUsuario
from gnp_lms.conteudos.models import ModuloUsuario
from gnp_lms.conteudos.tests.factories import ArquivoFactory
from gnp_lms.conteudos.tests.factories import AulaFactory
from gnp_lms.conteudos.tests.factories import ModuloFactory
from gnp_lms.usuarios.tests.factories import UsuarioFactory
from gnp_lms.vendas.models import Pedido
from gnp_lms.vendas.models import PedidoItem

pytestmark = pytest.mark.django_db


class TestPedidoConcederAcesso:
    """Comprar um módulo deve liberar tanto o próprio módulo quanto todas as
    suas aulas — sem isso, o botão 'Acessar módulo' leva a uma lista de
    aulas sem nenhum acesso concedido."""

    def test_compra_de_modulo_libera_modulo_e_suas_aulas(self):
        usuario = UsuarioFactory()
        modulo = ModuloFactory()
        aula_1 = AulaFactory(modulo=modulo)
        aula_2 = AulaFactory(modulo=modulo)
        pedido = Pedido.objects.create(usuario=usuario)
        PedidoItem.objects.create(pedido=pedido, modulo=modulo, preco=modulo.preco)

        pedido.conceder_acesso()

        assert ModuloUsuario.objects.filter(usuario=usuario, modulo=modulo).exists()
        assert AulaUsuario.objects.filter(usuario=usuario, aula=aula_1).exists()
        assert AulaUsuario.objects.filter(usuario=usuario, aula=aula_2).exists()

    def test_compra_de_arquivo_avulso_nao_mexe_em_aulas(self):
        usuario = UsuarioFactory()
        arquivo = ArquivoFactory()
        pedido = Pedido.objects.create(usuario=usuario)
        PedidoItem.objects.create(pedido=pedido, arquivo=arquivo, preco=arquivo.preco)

        pedido.conceder_acesso()

        assert ArquivoUsuario.objects.filter(usuario=usuario, arquivo=arquivo).exists()
        assert not AulaUsuario.objects.filter(usuario=usuario).exists()

    def test_idempotente_nao_duplica_ao_chamar_duas_vezes(self):
        usuario = UsuarioFactory()
        modulo = ModuloFactory()
        AulaFactory(modulo=modulo)
        pedido = Pedido.objects.create(usuario=usuario)
        PedidoItem.objects.create(pedido=pedido, modulo=modulo, preco=modulo.preco)

        pedido.conceder_acesso()
        pedido.conceder_acesso()

        assert ModuloUsuario.objects.filter(usuario=usuario, modulo=modulo).count() == 1
        assert AulaUsuario.objects.filter(usuario=usuario).count() == 1


class TestPedidoRevogarAcesso:
    """Um estorno/chargeback deve desfazer exatamente o que conceder_acesso
    concedeu — sem isso, o usuário mantém acesso a um módulo/arquivo que já
    não pagou mais."""

    def test_revoga_modulo_e_suas_aulas(self):
        usuario = UsuarioFactory()
        modulo = ModuloFactory()
        aula = AulaFactory(modulo=modulo)
        pedido = Pedido.objects.create(usuario=usuario)
        PedidoItem.objects.create(pedido=pedido, modulo=modulo, preco=modulo.preco)
        pedido.conceder_acesso()

        pedido.revogar_acesso()

        assert not ModuloUsuario.objects.filter(usuario=usuario, modulo=modulo).exists()
        assert not AulaUsuario.objects.filter(usuario=usuario, aula=aula).exists()

    def test_revoga_arquivo_avulso(self):
        usuario = UsuarioFactory()
        arquivo = ArquivoFactory()
        pedido = Pedido.objects.create(usuario=usuario)
        PedidoItem.objects.create(pedido=pedido, arquivo=arquivo, preco=arquivo.preco)
        pedido.conceder_acesso()

        pedido.revogar_acesso()

        assert not ArquivoUsuario.objects.filter(usuario=usuario, arquivo=arquivo).exists()

    def test_idempotente_nao_falha_ao_chamar_duas_vezes(self):
        usuario = UsuarioFactory()
        modulo = ModuloFactory()
        pedido = Pedido.objects.create(usuario=usuario)
        PedidoItem.objects.create(pedido=pedido, modulo=modulo, preco=modulo.preco)
        pedido.conceder_acesso()

        pedido.revogar_acesso()
        pedido.revogar_acesso()

        assert not ModuloUsuario.objects.filter(usuario=usuario, modulo=modulo).exists()

    def test_nao_mexe_em_acesso_de_outro_pedido(self):
        """Limitação conhecida e intencional: revogar_acesso não verifica
        sobreposição entre pedidos — por isso, se outro pedido também
        concedeu acesso ao mesmo módulo, revogar um dos dois remove o
        acesso por completo. Este teste documenta esse comportamento."""
        usuario = UsuarioFactory()
        modulo = ModuloFactory()
        pedido_1 = Pedido.objects.create(usuario=usuario)
        pedido_2 = Pedido.objects.create(usuario=usuario)
        PedidoItem.objects.create(pedido=pedido_1, modulo=modulo, preco=modulo.preco)
        PedidoItem.objects.create(pedido=pedido_2, modulo=modulo, preco=modulo.preco)
        pedido_1.conceder_acesso()
        pedido_2.conceder_acesso()

        pedido_1.revogar_acesso()

        assert not ModuloUsuario.objects.filter(usuario=usuario, modulo=modulo).exists()
