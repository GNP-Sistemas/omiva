from __future__ import annotations

from datetime import timedelta

import pytest
from allauth.account.models import EmailAddress
from allauth.mfa.models import Authenticator
from django.utils import timezone

from gnp_lms.conteudos.models import PacoteUsuario
from gnp_lms.conteudos.models import Progresso
from gnp_lms.conteudos.progresso import marcar_concluida
from gnp_lms.conteudos.tests.factories import AulaUsuarioFactory
from gnp_lms.conteudos.tests.factories import ModuloFactory
from gnp_lms.conteudos.tests.factories import ModuloUsuarioFactory
from gnp_lms.conteudos.tests.factories import PacoteFactory
from gnp_lms.usuarios.perfil import LIMITE_CONTINUAR_ESTUDANDO
from gnp_lms.usuarios.perfil import LIMITE_PEDIDOS_RECENTES
from gnp_lms.usuarios.perfil import ResumoProgresso
from gnp_lms.usuarios.perfil import continuar_estudando
from gnp_lms.usuarios.perfil import pedidos_recentes
from gnp_lms.usuarios.perfil import progresso_por_modulo
from gnp_lms.usuarios.perfil import resumo_progresso
from gnp_lms.usuarios.perfil import seguranca
from gnp_lms.usuarios.tests.factories import UsuarioFactory
from gnp_lms.vendas.models import PedidoHistorico
from gnp_lms.vendas.tests.factories import PedidoFactory

pytestmark = pytest.mark.django_db


class TestResumoProgresso:
    def test_usuario_sem_nada(self, user):
        assert resumo_progresso(user) == ResumoProgresso(0, 0, 0, 0)
        assert resumo_progresso(user).percentual_concluido == 0

    def test_conta_aulas_e_conclusoes(self, user):
        liberadas = AulaUsuarioFactory.create_batch(4, usuario=user)
        Progresso.objects.create(usuario=user, aula=liberadas[0].aula, concluido=True)
        Progresso.objects.create(usuario=user, aula=liberadas[1].aula, concluido=False)

        resumo = resumo_progresso(user)

        assert resumo.aulas_liberadas == 4
        assert resumo.aulas_concluidas == 1
        assert resumo.percentual_concluido == 25

    def test_conclusao_de_aula_nao_liberada_nao_conta(self, user):
        AulaUsuarioFactory.create(usuario=user)
        outra = AulaUsuarioFactory.create()
        Progresso.objects.create(usuario=user, aula=outra.aula, concluido=True)

        assert resumo_progresso(user).aulas_concluidas == 0

    def test_conta_modulos_e_pacotes_do_usuario(self, user):
        ModuloUsuarioFactory.create_batch(2, usuario=user)
        PacoteUsuario.objects.create(usuario=user, pacote=PacoteFactory.create())

        resumo = resumo_progresso(user)

        assert resumo.modulos == 2
        assert resumo.pacotes == 1

    def test_nao_conta_dados_de_outro_usuario(self, user):
        AulaUsuarioFactory.create()
        ModuloUsuarioFactory.create()

        assert resumo_progresso(user) == ResumoProgresso(0, 0, 0, 0)


class TestContinuarEstudando:
    def test_exclui_aulas_concluidas_e_de_outros_usuarios(self, user):
        pendente = AulaUsuarioFactory.create(usuario=user)
        concluida = AulaUsuarioFactory.create(usuario=user)
        Progresso.objects.create(usuario=user, aula=concluida.aula, concluido=True)
        AulaUsuarioFactory.create()

        assert continuar_estudando(user) == [pendente]

    def test_aula_concluida_por_outro_usuario_continua_na_lista(self, user):
        pendente = AulaUsuarioFactory.create(usuario=user)
        Progresso.objects.create(
            usuario=UsuarioFactory.create(), aula=pendente.aula, concluido=True
        )

        assert continuar_estudando(user) == [pendente]

    def test_atividade_recente_vem_primeiro(self, user):
        sem_progresso = AulaUsuarioFactory.create(usuario=user)
        antiga = AulaUsuarioFactory.create(usuario=user)
        recente = AulaUsuarioFactory.create(usuario=user)
        Progresso.objects.create(usuario=user, aula=antiga.aula)
        Progresso.objects.create(usuario=user, aula=recente.aula)
        Progresso.objects.filter(aula=antiga.aula).update(
            data_atualizacao=timezone.now() - timedelta(days=2)
        )

        assert continuar_estudando(user) == [recente, antiga, sem_progresso]

    def test_limita_a_quantidade(self, user):
        AulaUsuarioFactory.create_batch(LIMITE_CONTINUAR_ESTUDANDO + 2, usuario=user)

        assert len(continuar_estudando(user)) == LIMITE_CONTINUAR_ESTUDANDO

    def test_traz_o_percentual_de_cada_aula(self, user):
        em_andamento = AulaUsuarioFactory.create(usuario=user)
        sem_progresso = AulaUsuarioFactory.create(usuario=user)
        Progresso.objects.create(usuario=user, aula=em_andamento.aula, percentual=40)

        percentuais = {a.pk: a.percentual for a in continuar_estudando(user)}

        assert percentuais == {em_andamento.pk: 40, sem_progresso.pk: None}


class TestProgressoPorModulo:
    def test_modulos_com_aulas_liberadas_e_conclusoes(self, user):
        modulo_b = ModuloFactory.create(nome="B")
        modulo_a = ModuloFactory.create(nome="A")
        concluida = AulaUsuarioFactory.create(usuario=user, aula__modulo=modulo_a)
        AulaUsuarioFactory.create(usuario=user, aula__modulo=modulo_a)
        AulaUsuarioFactory.create(usuario=user, aula__modulo=modulo_b)
        AulaUsuarioFactory.create(aula__modulo=ModuloFactory.create())
        marcar_concluida(user, concluida.aula)

        modulos = progresso_por_modulo(user)

        assert [(m.nome, m.aulas_liberadas, m.aulas_concluidas) for m in modulos] == [
            ("A", 2, 1),
            ("B", 1, 0),
        ]

    def test_usuario_sem_aulas(self, user):
        assert progresso_por_modulo(user) == []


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
