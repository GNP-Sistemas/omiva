from __future__ import annotations

import pytest

from gnp_lms.conteudos.models import ArquivoUsuario
from gnp_lms.conteudos.models import AulaUsuario
from gnp_lms.conteudos.models import ModuloUsuario
from gnp_lms.conteudos.models import Pacote
from gnp_lms.conteudos.models import PacoteModulo
from gnp_lms.conteudos.tests.factories import ArquivoFactory
from gnp_lms.conteudos.tests.factories import AulaFactory
from gnp_lms.conteudos.tests.factories import ModuloFactory
from gnp_lms.pagamentos.models import Pagamento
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

        assert not ArquivoUsuario.objects.filter(
            usuario=usuario, arquivo=arquivo
        ).exists()

    def test_idempotente_nao_falha_ao_chamar_duas_vezes(self):
        usuario = UsuarioFactory()
        modulo = ModuloFactory()
        pedido = Pedido.objects.create(usuario=usuario)
        PedidoItem.objects.create(pedido=pedido, modulo=modulo, preco=modulo.preco)
        pedido.conceder_acesso()

        pedido.revogar_acesso()
        pedido.revogar_acesso()

        assert not ModuloUsuario.objects.filter(usuario=usuario, modulo=modulo).exists()

    def test_preserva_acesso_se_outro_pedido_aprovado_da_o_mesmo_modulo(self):
        usuario = UsuarioFactory()
        modulo = ModuloFactory()
        aula = AulaFactory(modulo=modulo)
        pedido_1 = Pedido.objects.create(usuario=usuario)
        pedido_2 = Pedido.objects.create(usuario=usuario)
        PedidoItem.objects.create(pedido=pedido_1, modulo=modulo, preco=modulo.preco)
        PedidoItem.objects.create(pedido=pedido_2, modulo=modulo, preco=modulo.preco)
        Pagamento.objects.create(
            pedido=pedido_2,
            provedor=Pagamento.Provedor.MANUAL,
            status=Pagamento.Status.APROVADO,
            valor=modulo.preco,
        )
        pedido_1.conceder_acesso()
        pedido_2.conceder_acesso()

        pedido_1.revogar_acesso()

        assert ModuloUsuario.objects.filter(usuario=usuario, modulo=modulo).exists()
        assert AulaUsuario.objects.filter(usuario=usuario, aula=aula).exists()

    def test_preserva_acesso_se_outro_pedido_aprovado_da_o_mesmo_arquivo(self):
        usuario = UsuarioFactory()
        arquivo = ArquivoFactory()
        pedido_1 = Pedido.objects.create(usuario=usuario)
        pedido_2 = Pedido.objects.create(usuario=usuario)
        PedidoItem.objects.create(pedido=pedido_1, arquivo=arquivo, preco=arquivo.preco)
        PedidoItem.objects.create(pedido=pedido_2, arquivo=arquivo, preco=arquivo.preco)
        Pagamento.objects.create(
            pedido=pedido_2,
            provedor=Pagamento.Provedor.MANUAL,
            status=Pagamento.Status.APROVADO,
            valor=arquivo.preco,
        )
        pedido_1.conceder_acesso()
        pedido_2.conceder_acesso()

        pedido_1.revogar_acesso()

        assert ArquivoUsuario.objects.filter(usuario=usuario, arquivo=arquivo).exists()

    def test_preserva_acesso_se_outro_pedido_aprovado_da_o_modulo_via_pacote(self):
        usuario = UsuarioFactory()
        modulo = ModuloFactory()
        pacote = Pacote.objects.create(nome="Pacote X", descricao="desc")
        PacoteModulo.objects.create(pacote=pacote, modulo=modulo)
        pedido_1 = Pedido.objects.create(usuario=usuario)
        pedido_2 = Pedido.objects.create(usuario=usuario)
        PedidoItem.objects.create(pedido=pedido_1, modulo=modulo, preco=modulo.preco)
        PedidoItem.objects.create(pedido=pedido_2, pacote=pacote, preco=pacote.preco)
        Pagamento.objects.create(
            pedido=pedido_2,
            provedor=Pagamento.Provedor.MANUAL,
            status=Pagamento.Status.APROVADO,
            valor=pacote.preco,
        )
        pedido_1.conceder_acesso()
        pedido_2.conceder_acesso()

        pedido_1.revogar_acesso()

        assert ModuloUsuario.objects.filter(usuario=usuario, modulo=modulo).exists()

    def test_revoga_se_outro_pedido_do_mesmo_modulo_nao_esta_aprovado(self):
        usuario = UsuarioFactory()
        modulo = ModuloFactory()
        pedido_1 = Pedido.objects.create(usuario=usuario)
        pedido_2 = Pedido.objects.create(usuario=usuario)
        PedidoItem.objects.create(pedido=pedido_1, modulo=modulo, preco=modulo.preco)
        PedidoItem.objects.create(pedido=pedido_2, modulo=modulo, preco=modulo.preco)
        Pagamento.objects.create(
            pedido=pedido_2,
            provedor=Pagamento.Provedor.MANUAL,
            status=Pagamento.Status.PENDENTE,
            valor=modulo.preco,
        )
        pedido_1.conceder_acesso()

        pedido_1.revogar_acesso()

        assert not ModuloUsuario.objects.filter(usuario=usuario, modulo=modulo).exists()
