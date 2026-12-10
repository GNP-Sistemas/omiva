"""Suspensão e reativação de usuário, produtor e produto pela equipe (#11):
o serviço (usuarios.suspensoes), o registro, o e-mail e o efeito de cada
suspensão na venda, no login, na publicação, no link de afiliado e no
saldo."""

from __future__ import annotations

from http import HTTPStatus

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.urls import reverse

from omiva.afiliados.models import Clique
from omiva.afiliados.tests.factories import AfiliacaoFactory
from omiva.conteudos.models import Produto
from omiva.conteudos.tests.factories import AulaFactory
from omiva.conteudos.tests.factories import ProdutoFactory
from omiva.financeiro import services as financeiro
from omiva.financeiro.tests.factories import vender
from omiva.pagamentos.gateways import Papel
from omiva.usuarios import suspensoes
from omiva.usuarios.models import Produtor
from omiva.usuarios.models import Suspensao
from omiva.usuarios.tests.factories import ProdutorFactory
from omiva.usuarios.tests.factories import UsuarioFactory

pytestmark = pytest.mark.django_db

SENHA = "uma-senha-bem-comprida-123"


@pytest.fixture
def equipe():
    return UsuarioFactory(is_staff=True, is_superuser=True)


# Serviço: estado, registro e regras
# ------------------------------------------------------------------------------


class TestSuspenderUsuario:
    def test_desativa_e_registra(self, equipe):
        usuario = UsuarioFactory()

        registro = suspensoes.suspender_usuario(usuario, "  Fraude  ", por=equipe)

        usuario.refresh_from_db()
        assert not usuario.is_active
        assert registro.alvo == Suspensao.Alvo.USUARIO
        assert registro.acao == Suspensao.Acao.SUSPENSAO
        assert registro.usuario == usuario
        assert registro.produto is None
        assert registro.motivo == "Fraude"
        assert registro.por == equipe

    def test_motivo_e_obrigatorio(self, equipe):
        usuario = UsuarioFactory()

        with pytest.raises(ValidationError, match="motivo"):
            suspensoes.suspender_usuario(usuario, "   ", por=equipe)

        usuario.refresh_from_db()
        assert usuario.is_active
        assert not Suspensao.objects.exists()

    def test_ja_suspenso_nao_registra_de_novo(self, equipe):
        usuario = UsuarioFactory(is_active=False)

        with pytest.raises(ValidationError, match="já está suspenso"):
            suspensoes.suspender_usuario(usuario, "Fraude", por=equipe)

        assert not Suspensao.objects.exists()

    def test_reativa_com_motivo_opcional(self, equipe):
        usuario = UsuarioFactory()
        suspensoes.suspender_usuario(usuario, "Fraude", por=equipe)

        registro = suspensoes.reativar_usuario(usuario, por=equipe)

        usuario.refresh_from_db()
        assert usuario.is_active
        assert registro.acao == Suspensao.Acao.REATIVACAO
        assert registro.motivo == ""
        assert usuario.suspensoes.count() == 2  # noqa: PLR2004

    def test_reativar_quem_nao_esta_suspenso_falha(self, equipe):
        with pytest.raises(ValidationError, match="não está suspenso"):
            suspensoes.reativar_usuario(UsuarioFactory(), por=equipe)


class TestQuemPodeSuspender:
    def test_ninguem_suspende_a_si_mesmo(self, equipe):
        with pytest.raises(ValidationError, match="a si mesmo"):
            suspensoes.suspender_usuario(equipe, "Teste", por=equipe)

    def test_superusuario_nao_e_suspenso(self, equipe):
        outro = UsuarioFactory(is_staff=True, is_superuser=True)

        with pytest.raises(ValidationError, match="superusuário"):
            suspensoes.suspender_usuario(outro, "Teste", por=equipe)

    def test_so_superusuario_suspende_alguem_da_equipe(self):
        staff = UsuarioFactory(is_staff=True)
        colega = UsuarioFactory(is_staff=True)

        with pytest.raises(ValidationError, match="Só um superusuário"):
            suspensoes.suspender_usuario(colega, "Teste", por=staff)
        suspensoes.suspender_usuario(
            colega, "Teste", por=UsuarioFactory(is_staff=True, is_superuser=True)
        )

    def test_a_regra_vale_para_o_dono_do_produto(self):
        staff = UsuarioFactory(is_staff=True)
        produto = ProdutoFactory(produtor__usuario=staff)

        with pytest.raises(ValidationError, match="a si mesmo"):
            suspensoes.suspender_produto(produto, "Teste", por=staff)
        with pytest.raises(ValidationError, match="a si mesmo"):
            suspensoes.suspender_produtor(produto.produtor, "Teste", por=staff)

    def test_staff_comum_suspende_usuario_comum(self):
        staff = UsuarioFactory(is_staff=True)

        suspensoes.suspender_usuario(UsuarioFactory(), "Spam", por=staff)


class TestSuspenderProdutorEProduto:
    def test_suspende_e_reativa_o_produtor(self, equipe):
        produtor = ProdutorFactory()

        suspensoes.suspender_produtor(produtor, "Chargebacks", por=equipe)
        produtor.refresh_from_db()
        assert produtor.suspenso
        assert produtor.motivo_suspensao == "Chargebacks"
        assert produtor.suspenso_em is not None

        suspensoes.reativar_produtor(produtor, "Resolvido", por=equipe)
        produtor.refresh_from_db()
        assert not produtor.suspenso
        assert produtor.motivo_suspensao == ""
        assert produtor.suspenso_em is None
        assert list(
            produtor.usuario.suspensoes.values_list("alvo", "acao", "motivo")
        ) == [
            ("produtor", "reativacao", "Resolvido"),
            ("produtor", "suspensao", "Chargebacks"),
        ]

    def test_suspende_e_reativa_o_produto(self, equipe):
        produto = ProdutoFactory()

        registro = suspensoes.suspender_produto(produto, "Plágio", por=equipe)

        produto.refresh_from_db()
        assert produto.suspenso
        assert registro.produto == produto
        assert registro.usuario == produto.produtor.usuario
        suspensoes.reativar_produto(produto, por=equipe)
        produto.refresh_from_db()
        assert not produto.suspenso

    def test_produtor_ja_suspenso_falha(self, equipe):
        produtor = ProdutorFactory()
        suspensoes.suspender_produtor(produtor, "Chargebacks", por=equipe)

        with pytest.raises(ValidationError, match="já está suspenso"):
            suspensoes.suspender_produtor(produtor, "De novo", por=equipe)

    def test_produtor_suspenso_exige_data(self):
        produtor = ProdutorFactory()

        with pytest.raises(IntegrityError):
            Produtor.objects.filter(pk=produtor.pk).update(suspenso=True)


class TestRegistro:
    def test_suspensao_sem_motivo_e_barrada_pelo_banco(self, equipe):
        with pytest.raises(IntegrityError):
            Suspensao.objects.create(
                alvo=Suspensao.Alvo.USUARIO,
                acao=Suspensao.Acao.SUSPENSAO,
                usuario=UsuarioFactory(),
                por=equipe,
            )

    def test_produto_so_no_alvo_produto(self, equipe):
        with pytest.raises(IntegrityError):
            Suspensao.objects.create(
                alvo=Suspensao.Alvo.USUARIO,
                acao=Suspensao.Acao.SUSPENSAO,
                usuario=UsuarioFactory(),
                produto=ProdutoFactory(),
                motivo="x",
                por=equipe,
            )


# E-mail
# ------------------------------------------------------------------------------


class TestEmail:
    @pytest.mark.parametrize(
        ("alvo", "assunto"),
        [
            ("usuario", "Sua conta foi suspensa"),
            ("produtor", "Suas vendas foram suspensas"),
            ("produto", "foi suspenso"),
        ],
    )
    def test_suspensao_avisa_o_atingido_com_o_motivo(
        self, equipe, mailoutbox, django_capture_on_commit_callbacks, alvo, assunto
    ):
        produto = ProdutoFactory(nome="Curso X")
        dono = produto.produtor.usuario
        acao = {
            "usuario": lambda: suspensoes.suspender_usuario(
                dono, "Motivo do teste", por=equipe
            ),
            "produtor": lambda: suspensoes.suspender_produtor(
                produto.produtor, "Motivo do teste", por=equipe
            ),
            "produto": lambda: suspensoes.suspender_produto(
                produto, "Motivo do teste", por=equipe
            ),
        }[alvo]

        with django_capture_on_commit_callbacks(execute=True):
            acao()

        (email,) = mailoutbox
        assert email.to == [dono.email]
        assert assunto in email.subject
        assert "Motivo do teste" in email.body
        html = email.alternatives[0][0]
        assert "Motivo do teste" in html

    def test_reativacao_do_usuario_leva_ao_login(
        self, equipe, mailoutbox, django_capture_on_commit_callbacks
    ):
        usuario = UsuarioFactory(is_active=False)

        with django_capture_on_commit_callbacks(execute=True):
            suspensoes.reativar_usuario(usuario, por=equipe)

        (email,) = mailoutbox
        assert "Sua conta foi reativada" in email.subject
        assert reverse("account_login") in email.body
        assert "Motivo" not in email.body

    def test_produto_leva_a_tela_do_produto(
        self, equipe, mailoutbox, django_capture_on_commit_callbacks
    ):
        produto = ProdutoFactory()

        with django_capture_on_commit_callbacks(execute=True):
            suspensoes.suspender_produto(produto, "Plágio", por=equipe)

        (email,) = mailoutbox
        assert reverse("produtor:produto", args=[produto.pk]) in email.body

    def test_so_o_ultimo_registro_do_alvo_sai(
        self, equipe, mailoutbox, django_capture_on_commit_callbacks
    ):
        """Suspender e reativar antes de a task rodar não manda o aviso da
        suspensão que já não vale."""
        usuario = UsuarioFactory()

        with django_capture_on_commit_callbacks(execute=True):
            suspensoes.suspender_usuario(usuario, "Engano", por=equipe)
            suspensoes.reativar_usuario(usuario, por=equipe)

        (email,) = mailoutbox
        assert "reativada" in email.subject


# Efeitos
# ------------------------------------------------------------------------------


class TestProdutorSuspenso:
    def test_produtos_saem_da_venda_e_voltam_na_reativacao(self, equipe):
        produto = ProdutoFactory()

        suspensoes.suspender_produtor(produto.produtor, "Chargebacks", por=equipe)

        produto = Produto.objects.get(pk=produto.pk)
        assert not produto.a_venda
        assert not Produto.objects.a_venda().exists()
        assert produto.publicado  # não despublica: volta sozinho
        suspensoes.reativar_produtor(produto.produtor, por=equipe)
        assert Produto.objects.get(pk=produto.pk).a_venda
        assert Produto.objects.a_venda().filter(pk=produto.pk).exists()

    def test_nao_publica_mas_edita(self, client, equipe):
        produto = ProdutoFactory(publicado=False, descricao="Pronto", foto="x.jpg")
        AulaFactory(modulo__produto=produto)
        suspensoes.suspender_produtor(produto.produtor, "Chargebacks", por=equipe)
        client.force_login(produto.produtor.usuario)

        gerenciar = client.get(reverse("produtor:produto", args=[produto.pk]))
        publicar = client.post(
            reverse("produtor:produto_publicar", args=[produto.pk]), follow=True
        )
        editar = client.get(reverse("produtor:produto_editar", args=[produto.pk]))

        assert "Suas vendas estão suspensas pela equipe" in gerenciar.content.decode()
        assert "Chargebacks" in gerenciar.content.decode()
        produto.refresh_from_db()
        assert not produto.publicado
        assert "Ainda não dá para publicar" in publicar.content.decode()
        assert editar.status_code == HTTPStatus.OK

    def test_cria_rascunho(self, client, equipe):
        produtor = ProdutorFactory()
        suspensoes.suspender_produtor(produtor, "Chargebacks", por=equipe)
        client.force_login(produtor.usuario)

        response = client.get(reverse("produtor:produto_criar"))

        assert response.status_code == HTTPStatus.OK

    def test_continua_vendo_o_saldo(self, client, equipe):
        produto = ProdutoFactory()
        vender(produto)
        suspensoes.suspender_produtor(produto.produtor, "Chargebacks", por=equipe)
        client.force_login(produto.produtor.usuario)

        response = client.get(reverse("recebimentos:recebimentos"))

        assert response.status_code == HTTPStatus.OK
        assert financeiro.saldo(produto.produtor.usuario, "falso").total_centavos > 0

    def test_link_de_afiliado_do_produto_so_redireciona(self, client, equipe):
        afiliacao = AfiliacaoFactory()
        suspensoes.suspender_produtor(
            afiliacao.produto.produtor, "Chargebacks", por=equipe
        )

        client.get(reverse("afiliados_link:link", args=[afiliacao.codigo]))

        assert not Clique.objects.exists()

    def test_afiliacoes_dele_como_afiliado_continuam(self, client, equipe):
        afiliacao = AfiliacaoFactory()
        ProdutorFactory(usuario=afiliacao.usuario, conta_recebimento=False)
        suspensoes.suspender_produtor(
            afiliacao.usuario.produtor, "Chargebacks", por=equipe
        )

        client.get(reverse("afiliados_link:link", args=[afiliacao.codigo]))

        assert Clique.objects.filter(afiliacao=afiliacao).exists()


class TestUsuarioSuspenso:
    def test_nao_entra(self, client, equipe):
        usuario = UsuarioFactory(password=SENHA)
        suspensoes.suspender_usuario(usuario, "Fraude", por=equipe)

        response = client.post(
            reverse("account_login"), {"login": usuario.email, "password": SENHA}
        )

        assert "_auth_user_id" not in client.session
        assert response.status_code in {HTTPStatus.OK, HTTPStatus.FOUND}

    def test_a_sessao_aberta_cai(self, client, equipe):
        usuario = UsuarioFactory()
        client.force_login(usuario)
        assert client.get(reverse("meu_perfil")).status_code == HTTPStatus.OK

        suspensoes.suspender_usuario(usuario, "Fraude", por=equipe)
        response = client.get(reverse("meu_perfil"))

        assert response.status_code == HTTPStatus.FOUND
        assert response.url.startswith(reverse("account_login"))

    def test_produtos_saem_da_venda(self, equipe):
        produto = ProdutoFactory()

        suspensoes.suspender_usuario(produto.produtor.usuario, "Fraude", por=equipe)

        assert not Produto.objects.a_venda().exists()

    def test_link_de_afiliado_para_de_atribuir(self, client, equipe):
        afiliacao = AfiliacaoFactory()
        suspensoes.suspender_usuario(afiliacao.usuario, "Fraude", por=equipe)

        response = client.get(reverse("afiliados_link:link", args=[afiliacao.codigo]))

        assert response.url == afiliacao.produto.get_absolute_url()
        assert not Clique.objects.exists()

    def test_vendas_fechadas_continuam_no_saldo(self, equipe):
        produto = ProdutoFactory()
        vender(produto, preco="100.00")
        dono = produto.produtor.usuario
        antes = financeiro.saldo(dono, "falso")

        suspensoes.suspender_usuario(dono, "Fraude", por=equipe)

        assert antes.total_centavos > 0
        assert financeiro.saldo(dono, "falso") == antes
        assert dono.lancamentos.filter(papel=Papel.PRODUTOR).exists()
