from __future__ import annotations

import pytest
from django.db.models import ProtectedError

from omiva.conteudos.models import ProdutoUsuario
from omiva.conteudos.tests.factories import EbookFactory
from omiva.conteudos.tests.factories import ProdutoFactory
from omiva.pagamentos.models import Pagamento
from omiva.usuarios.tests.factories import UsuarioFactory
from omiva.vendas.models import Pedido
from omiva.vendas.models import PedidoHistorico
from omiva.vendas.models import PedidoItem

pytestmark = pytest.mark.django_db


def _pedido_com(usuario, *produtos):
    pedido = Pedido.objects.create(usuario=usuario)
    for produto in produtos:
        PedidoItem.objects.create(pedido=pedido, produto=produto, preco=produto.preco)
    return pedido


def _possui(usuario, produto):
    return ProdutoUsuario.objects.filter(usuario=usuario, produto=produto).exists()


def _aprovar(pedido):
    Pagamento.objects.create(
        pedido=pedido,
        provedor="manual",
        status=Pagamento.Status.APROVADO,
        valor=pedido.preco,
    )


class TestPedidoConcederAcesso:
    def test_da_a_posse_de_cada_produto_do_pedido(self):
        usuario = UsuarioFactory()
        curso, ebook = ProdutoFactory(), EbookFactory()
        pedido = _pedido_com(usuario, curso, ebook)

        pedido.conceder_acesso()

        assert _possui(usuario, curso)
        assert _possui(usuario, ebook)

    def test_idempotente_nao_duplica_ao_chamar_duas_vezes(self):
        usuario = UsuarioFactory()
        curso = ProdutoFactory()
        pedido = _pedido_com(usuario, curso)

        pedido.conceder_acesso()
        pedido.conceder_acesso()

        assert ProdutoUsuario.objects.filter(usuario=usuario).count() == 1

    def test_honra_produto_suspenso_depois_da_compra(self):
        usuario = UsuarioFactory()
        curso = ProdutoFactory()
        pedido = _pedido_com(usuario, curso)
        curso.suspender("Denúncia")

        pedido.conceder_acesso()

        assert _possui(usuario, curso)

    def test_pedido_sem_usuario_nao_concede_nada(self):
        pedido = _pedido_com(None, ProdutoFactory())

        pedido.conceder_acesso()

        assert not ProdutoUsuario.objects.exists()


class TestPedidoRevogarAcesso:
    """Um estorno/chargeback desfaz o que conceder_acesso concedeu."""

    def test_revoga_a_posse(self):
        usuario = UsuarioFactory()
        curso = ProdutoFactory()
        pedido = _pedido_com(usuario, curso)
        pedido.conceder_acesso()

        pedido.revogar_acesso()

        assert not _possui(usuario, curso)

    def test_idempotente_nao_falha_ao_chamar_duas_vezes(self):
        usuario = UsuarioFactory()
        curso = ProdutoFactory()
        pedido = _pedido_com(usuario, curso)
        pedido.conceder_acesso()

        pedido.revogar_acesso()
        pedido.revogar_acesso()

        assert not _possui(usuario, curso)

    def test_preserva_a_posse_se_outro_pedido_aprovado_da_o_mesmo_produto(self):
        usuario = UsuarioFactory()
        curso = ProdutoFactory()
        pedido_1 = _pedido_com(usuario, curso)
        pedido_2 = _pedido_com(usuario, curso)
        _aprovar(pedido_2)
        pedido_1.conceder_acesso()
        pedido_2.conceder_acesso()

        pedido_1.revogar_acesso()

        assert _possui(usuario, curso)

    def test_revoga_se_outro_pedido_do_mesmo_produto_nao_esta_aprovado(self):
        usuario = UsuarioFactory()
        curso = ProdutoFactory()
        pedido_1 = _pedido_com(usuario, curso)
        pedido_2 = _pedido_com(usuario, curso)
        Pagamento.objects.create(
            pedido=pedido_2,
            provedor="manual",
            status=Pagamento.Status.PENDENTE,
            valor=curso.preco,
        )
        pedido_1.conceder_acesso()

        pedido_1.revogar_acesso()

        assert not _possui(usuario, curso)

    def test_so_revoga_os_produtos_do_pedido(self):
        usuario = UsuarioFactory()
        curso, ebook = ProdutoFactory(), EbookFactory()
        pedido_curso = _pedido_com(usuario, curso)
        pedido_ebook = _pedido_com(usuario, ebook)
        pedido_curso.conceder_acesso()
        pedido_ebook.conceder_acesso()

        pedido_curso.revogar_acesso()

        assert not _possui(usuario, curso)
        assert _possui(usuario, ebook)


class TestPedidoItem:
    def test_produto_vendido_nao_pode_ser_apagado(self):
        curso = ProdutoFactory()
        _pedido_com(UsuarioFactory(), curso)

        with pytest.raises(ProtectedError):
            curso.delete()

    def test_str_traz_o_pedido_e_o_produto(self):
        curso = ProdutoFactory(nome="Curso X")
        pedido = _pedido_com(UsuarioFactory(), curso)

        assert str(pedido.itens.get()) == f"Pedido #{pedido.pk} - Curso X"


class TestPedidoHistorico:
    def test_historico_vem_em_ordem_cronologica_sem_order_by(self):
        """Regressão da #25: um UPDATE de coluna indexada grava a linha numa
        posição física nova no PostgreSQL. Sem `Meta.ordering`, a transição
        mais antiga passava a vir depois das outras."""
        pedido = Pedido.objects.create(usuario=UsuarioFactory())
        outro = Pedido.objects.create(usuario=UsuarioFactory())
        primeira = PedidoHistorico.objects.create(pedido=pedido, status_novo="pago")
        PedidoHistorico.objects.create(
            pedido=pedido, status_anterior="pago", status_novo="em_disputa"
        )
        PedidoHistorico.objects.create(
            pedido=pedido, status_anterior="em_disputa", status_novo="pago"
        )
        PedidoHistorico.objects.filter(pk=primeira.pk).update(pedido=outro)
        PedidoHistorico.objects.filter(pk=primeira.pk).update(pedido=pedido)

        assert list(pedido.historico.values_list("status_novo", flat=True)) == [
            "pago",
            "em_disputa",
            "pago",
        ]
        assert pedido.historico.all()[0].pk == primeira.pk
