from __future__ import annotations

from datetime import timedelta

import pytest
from allauth.account.models import EmailAddress
from allauth.mfa.models import Authenticator
from django.utils import timezone

from omiva.conteudos.models import Progresso
from omiva.conteudos.progresso import marcar_concluida
from omiva.conteudos.tests.factories import AulaFactory
from omiva.conteudos.tests.factories import EbookFactory
from omiva.conteudos.tests.factories import ModuloFactory
from omiva.conteudos.tests.factories import ProdutoFactory
from omiva.conteudos.tests.factories import ProdutoUsuarioFactory
from omiva.usuarios.perfil import LIMITE_CONTINUAR_ESTUDANDO
from omiva.usuarios.perfil import LIMITE_PEDIDOS_RECENTES
from omiva.usuarios.perfil import ResumoProgresso
from omiva.usuarios.perfil import continuar_estudando
from omiva.usuarios.perfil import pedidos_recentes
from omiva.usuarios.perfil import progresso_por_curso
from omiva.usuarios.perfil import resumo_progresso
from omiva.usuarios.perfil import seguranca
from omiva.usuarios.tests.factories import UsuarioFactory
from omiva.vendas.models import PedidoHistorico
from omiva.vendas.tests.factories import PedidoFactory

pytestmark = pytest.mark.django_db


def _aula_liberada(usuario=None, **campos):
    """Aula de um curso que `usuario` (ou outro usuário qualquer) possui."""
    aula = AulaFactory(**campos)
    ProdutoUsuarioFactory(
        produto=aula.modulo.produto, **({"usuario": usuario} if usuario else {})
    )
    return aula


class TestResumoProgresso:
    def test_usuario_sem_nada(self, user):
        assert resumo_progresso(user) == ResumoProgresso(0, 0, 0)
        assert resumo_progresso(user).percentual_concluido == 0

    def test_conta_aulas_e_conclusoes(self, user):
        liberadas = [_aula_liberada(user) for _ in range(4)]
        Progresso.objects.create(usuario=user, aula=liberadas[0], concluido=True)
        Progresso.objects.create(usuario=user, aula=liberadas[1], concluido=False)

        resumo = resumo_progresso(user)

        assert resumo.aulas_liberadas == 4
        assert resumo.aulas_concluidas == 1
        assert resumo.percentual_concluido == 25

    def test_conclusao_de_aula_nao_liberada_nao_conta(self, user):
        _aula_liberada(user)
        Progresso.objects.create(usuario=user, aula=_aula_liberada(), concluido=True)

        assert resumo_progresso(user).aulas_concluidas == 0

    def test_conta_os_produtos_do_usuario(self, user):
        ProdutoUsuarioFactory(usuario=user)
        ProdutoUsuarioFactory(usuario=user, produto=EbookFactory())

        assert resumo_progresso(user).produtos == 2

    def test_nao_conta_dados_de_outro_usuario(self, user):
        _aula_liberada()
        ProdutoUsuarioFactory()

        assert resumo_progresso(user) == ResumoProgresso(0, 0, 0)


class TestContinuarEstudando:
    def test_exclui_aulas_concluidas_e_de_outros_usuarios(self, user):
        pendente = _aula_liberada(user)
        concluida = _aula_liberada(user)
        Progresso.objects.create(usuario=user, aula=concluida, concluido=True)
        _aula_liberada()

        assert continuar_estudando(user) == [pendente]

    def test_aula_concluida_por_outro_usuario_continua_na_lista(self, user):
        pendente = _aula_liberada(user)
        Progresso.objects.create(
            usuario=UsuarioFactory.create(), aula=pendente, concluido=True
        )

        assert continuar_estudando(user) == [pendente]

    def test_atividade_recente_vem_primeiro(self, user):
        sem_progresso = _aula_liberada(user)
        antiga = _aula_liberada(user)
        recente = _aula_liberada(user)
        Progresso.objects.create(usuario=user, aula=antiga)
        Progresso.objects.create(usuario=user, aula=recente)
        Progresso.objects.filter(aula=antiga).update(
            data_atualizacao=timezone.now() - timedelta(days=2)
        )

        assert continuar_estudando(user) == [recente, antiga, sem_progresso]

    def test_sem_progresso_segue_a_ordem_do_curso(self, user):
        curso = ProdutoUsuarioFactory(usuario=user).produto
        segundo = ModuloFactory(produto=curso, ordem=2)
        primeiro = ModuloFactory(produto=curso, ordem=1)
        aula_3 = AulaFactory(modulo=segundo)
        aula_2 = AulaFactory(modulo=primeiro, ordem=2)
        aula_1 = AulaFactory(modulo=primeiro, ordem=1)

        assert continuar_estudando(user) == [aula_1, aula_2, aula_3]

    def test_limita_a_quantidade(self, user):
        for _ in range(LIMITE_CONTINUAR_ESTUDANDO + 2):
            _aula_liberada(user)

        assert len(continuar_estudando(user)) == LIMITE_CONTINUAR_ESTUDANDO

    def test_traz_o_percentual_de_cada_aula(self, user):
        em_andamento = _aula_liberada(user)
        sem_progresso = _aula_liberada(user)
        Progresso.objects.create(usuario=user, aula=em_andamento, percentual=40)

        percentuais = {a.pk: a.percentual for a in continuar_estudando(user)}

        assert percentuais == {em_andamento.pk: 40, sem_progresso.pk: None}


class TestProgressoPorCurso:
    def test_cursos_do_usuario_com_total_e_conclusoes(self, user):
        curso_b = ProdutoFactory(nome="B")
        curso_a = ProdutoFactory(nome="A")
        concluida = AulaFactory(modulo__produto=curso_a)
        AulaFactory(modulo__produto=curso_a)
        AulaFactory(modulo__produto=curso_b)
        ProdutoUsuarioFactory(usuario=user, produto=curso_a)
        ProdutoUsuarioFactory(usuario=user, produto=curso_b)
        ProdutoUsuarioFactory(usuario=user, produto=EbookFactory())
        _aula_liberada()
        marcar_concluida(user, concluida)

        cursos = progresso_por_curso(user)

        assert [(c.nome, c.total_aulas, c.aulas_concluidas) for c in cursos] == [
            ("A", 2, 1),
            ("B", 1, 0),
        ]

    def test_usuario_sem_cursos(self, user):
        assert progresso_por_curso(user) == []


class TestPedidosRecentes:
    def test_so_do_usuario_mais_recentes_primeiro_e_limitados(self, user):
        pedidos = PedidoFactory.create_batch(LIMITE_PEDIDOS_RECENTES + 2, usuario=user)
        PedidoFactory.create()

        recentes = pedidos_recentes(user)

        assert len(recentes) == LIMITE_PEDIDOS_RECENTES
        assert all(p.usuario_id == user.pk for p in recentes)
        assert [p.pk for p in recentes] == sorted(
            (p.pk for p in pedidos), reverse=True
        )[:LIMITE_PEDIDOS_RECENTES]

    def test_status_vem_do_ultimo_historico(self, user):
        pedido = PedidoFactory.create(usuario=user)
        PedidoHistorico.objects.create(pedido=pedido, status_novo="criado")
        PedidoHistorico.objects.create(
            pedido=pedido, status_anterior="criado", status_novo="pago"
        )

        [recente] = pedidos_recentes(user)

        assert (recente.status_rotulo, recente.status_cor) == ("Pago", "success")

    def test_pedido_sem_historico_e_status_desconhecido(self, user):
        sem_historico = PedidoFactory.create(usuario=user)
        desconhecido = PedidoFactory.create(usuario=user)
        PedidoHistorico.objects.create(pedido=desconhecido, status_novo="novo_status")

        status = {p.pk: (p.status_rotulo, p.status_cor) for p in pedidos_recentes(user)}

        assert status[sem_historico.pk] == ("", "secondary")
        assert status[desconhecido.pk] == ("novo_status", "secondary")


class TestSeguranca:
    def test_sem_email_verificado_e_sem_mfa(self, user):
        resultado = seguranca(user)

        assert not resultado.email_verificado
        assert not resultado.mfa_ativo

    def test_email_principal_verificado(self, user):
        EmailAddress.objects.create(
            user=user, email=user.email.upper(), verified=True, primary=True
        )

        assert seguranca(user).email_verificado

    def test_outro_email_verificado_nao_conta(self, user):
        EmailAddress.objects.create(user=user, email=user.email, verified=False)
        EmailAddress.objects.create(user=user, email="outro@example.com", verified=True)

        assert not seguranca(user).email_verificado

    def test_mfa_ativo_com_totp(self, user):
        Authenticator.objects.create(user=user, type=Authenticator.Type.TOTP, data={})

        assert seguranca(user).mfa_ativo

    def test_so_codigos_de_recuperacao_nao_contam_como_mfa(self, user):
        Authenticator.objects.create(
            user=user, type=Authenticator.Type.RECOVERY_CODES, data={}
        )

        assert not seguranca(user).mfa_ativo
