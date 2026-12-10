from __future__ import annotations

from http import HTTPStatus

import pytest
from django.contrib.admin.helpers import ACTION_CHECKBOX_NAME
from django.contrib.auth.models import Permission
from django.contrib.messages import get_messages
from django.urls import reverse

from omiva.conteudos.models import Produto
from omiva.conteudos.tests.factories import AulaFactory
from omiva.conteudos.tests.factories import ProdutoFactory
from omiva.conteudos.tests.factories import ProdutoUsuarioFactory
from omiva.usuarios.models import Suspensao
from omiva.usuarios.tests.factories import ProdutorFactory
from omiva.usuarios.tests.factories import UsuarioFactory

pytestmark = pytest.mark.django_db

LISTA = reverse("admin:conteudos_produto_changelist")


def _acao(admin_client, acao, produtos, **dados):
    return admin_client.post(
        LISTA,
        {
            "action": acao,
            ACTION_CHECKBOX_NAME: [p.pk for p in produtos],
            **dados,
        },
    )


def _mensagens(response):
    return [str(m) for m in get_messages(response.wsgi_request)]


class TestSuspender:
    def test_primeiro_pede_o_motivo(self, admin_client):
        produto = ProdutoFactory(nome="Curso X")

        response = _acao(admin_client, "suspender", [produto])

        assert response.status_code == HTTPStatus.OK
        assert "Curso X" in response.content.decode()
        assert "Quem já comprou mantém o acesso" in response.content.decode()
        produto.refresh_from_db()
        assert not produto.suspenso

    def test_sem_motivo_nao_suspende(self, admin_client):
        produto = ProdutoFactory()

        response = _acao(admin_client, "suspender", [produto], aplicar="sim", motivo="")

        assert response.status_code == HTTPStatus.OK
        produto.refresh_from_db()
        assert not produto.suspenso

    def test_com_motivo_suspende_e_tira_da_venda(self, admin_client):
        produto = ProdutoFactory()
        comprador = ProdutoUsuarioFactory(produto=produto)

        response = _acao(
            admin_client, "suspender", [produto], aplicar="sim", motivo="Plágio"
        )

        assert response.status_code == HTTPStatus.FOUND
        assert "1 produto(s) suspenso(s)." in _mensagens(response)
        produto.refresh_from_db()
        assert produto.suspenso
        assert produto.motivo_suspensao == "Plágio"
        assert not Produto.objects.a_venda().exists()
        assert comprador.produto.posses.filter(usuario=comprador.usuario).exists()

    def test_ja_suspenso_mantem_o_motivo_original(self, admin_client):
        produto = ProdutoFactory()
        produto.suspender("Primeiro motivo")

        _acao(admin_client, "suspender", [produto], aplicar="sim", motivo="Outro")

        produto.refresh_from_db()
        assert produto.motivo_suspensao == "Primeiro motivo"

    def test_passa_pelo_servico_com_registro_e_email(
        self, admin_client, mailoutbox, django_capture_on_commit_callbacks
    ):
        """As ações do admin usam usuarios.suspensoes (#11): registram quem
        suspendeu e avisam o produtor."""
        produto = ProdutoFactory(nome="Curso X")

        with django_capture_on_commit_callbacks(execute=True):
            _acao(admin_client, "suspender", [produto], aplicar="sim", motivo="Plágio")

        registro = Suspensao.objects.get()
        assert registro.produto == produto
        assert registro.motivo == "Plágio"
        assert registro.por.email == "admin@example.com"
        (email,) = mailoutbox
        assert email.to == [produto.produtor.usuario.email]

    def test_produto_de_superusuario_vira_aviso(self, admin_client):
        produto = ProdutoFactory(
            produtor__usuario=UsuarioFactory(is_staff=True, is_superuser=True)
        )

        response = _acao(
            admin_client, "suspender", [produto], aplicar="sim", motivo="Plágio"
        )

        assert "0 produto(s) suspenso(s)." in _mensagens(response)
        assert any("superusuário" in m for m in _mensagens(response))
        produto.refresh_from_db()
        assert not produto.suspenso

    def test_staff_sem_a_permissao_nao_ve_as_acoes(self, client):
        staff = UsuarioFactory(is_staff=True)
        staff.user_permissions.add(
            *Permission.objects.filter(
                codename__in=["view_produto", "change_produto", "delete_produto"],
                content_type__app_label="conteudos",
            )
        )
        client.force_login(staff)

        response = client.get(LISTA)

        acoes = dict(response.context["action_form"].fields["action"].choices)
        assert "delete_selected" in acoes
        assert "suspender" not in acoes
        assert "reativar" not in acoes


class TestReativar:
    def test_reativa_e_volta_a_venda(self, admin_client):
        produto = ProdutoFactory()
        produto.suspender("Denúncia")

        response = _acao(admin_client, "reativar", [produto])

        assert response.status_code == HTTPStatus.FOUND
        assert "1 produto(s) reativado(s)." in _mensagens(response)
        produto.refresh_from_db()
        assert not produto.suspenso
        assert produto.a_venda


class TestCadastro:
    def test_staff_cadastra_curso_escolhendo_o_dono(self, admin_client):
        produtor = ProdutorFactory()

        response = admin_client.post(
            reverse("admin:conteudos_produto_add"),
            {
                "produtor": produtor.pk,
                "tipo": Produto.Tipo.CURSO,
                "nome": "Curso de Excel",
                "descricao": "Do básico ao avançado.",
                "preco": "97.00",
                "publicado": "on",
                "modulos-TOTAL_FORMS": "1",
                "modulos-INITIAL_FORMS": "0",
                "modulos-0-nome": "Introdução",
                "modulos-0-ordem": "1",
                "arquivos-TOTAL_FORMS": "0",
                "arquivos-INITIAL_FORMS": "0",
            },
        )

        assert response.status_code == HTTPStatus.FOUND
        produto = Produto.objects.get()
        assert produto.produtor == produtor
        assert produto.slug == "curso-de-excel"
        assert produto.a_venda
        assert list(produto.modulos.values_list("nome", flat=True)) == ["Introdução"]

    def test_suspensao_nao_e_editavel_no_formulario(self, admin_client):
        produto = ProdutoFactory()

        response = admin_client.get(
            reverse("admin:conteudos_produto_change", args=[produto.pk])
        )

        form = response.context["adminform"].form
        assert "suspenso" not in form.fields
        assert "motivo_suspensao" not in form.fields
        assert "em_alta" in form.fields

    def test_tipo_so_e_escolhido_na_criacao(self, admin_client):
        produto = ProdutoFactory()

        criar = admin_client.get(reverse("admin:conteudos_produto_add"))
        editar = admin_client.get(
            reverse("admin:conteudos_produto_change", args=[produto.pk])
        )

        assert "tipo" in criar.context["adminform"].form.fields
        assert "tipo" not in editar.context["adminform"].form.fields

    def test_inline_de_arquivos_so_oferece_aulas_do_produto(self, admin_client):
        aula = AulaFactory()
        AulaFactory()  # aula de outro curso
        produto = aula.modulo.produto

        response = admin_client.get(
            reverse("admin:conteudos_produto_change", args=[produto.pk])
        )

        formset = next(
            f
            for f in response.context["inline_admin_formsets"]
            if f.formset.prefix == "arquivos"
        )
        aulas = formset.formset.empty_form.fields["aula"].queryset
        assert list(aulas) == [aula]
