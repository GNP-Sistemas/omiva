"""Página pública do produto e a regra única de visibilidade (acesso.py)."""

from __future__ import annotations

import re
from decimal import Decimal
from http import HTTPStatus

import pytest
from django.contrib.auth.models import Permission
from django.urls import reverse

from omiva.conteudos.tests.factories import ArquivoFactory
from omiva.conteudos.tests.factories import AulaFactory
from omiva.conteudos.tests.factories import EbookFactory
from omiva.conteudos.tests.factories import ModuloFactory
from omiva.conteudos.tests.factories import ProdutoFactory
from omiva.conteudos.tests.factories import ProdutoUsuarioFactory
from omiva.usuarios.models import DadosCadastrais
from omiva.usuarios.tests.factories import DadosCadastraisFactory
from omiva.usuarios.tests.factories import UsuarioFactory

pytestmark = pytest.mark.django_db


def _suspenso(**campos):
    produto = ProdutoFactory(**campos)
    produto.suspender("Denúncia")
    return produto


FORA_DE_VENDA = {
    "rascunho": lambda: ProdutoFactory(publicado=False),
    "suspenso": _suspenso,
    "preco_zero": lambda: ProdutoFactory(preco=Decimal("0.00")),
    "dono_inativo": lambda: ProdutoFactory(produtor__usuario__is_active=False),
}


def _detalhar(client, produto):
    return client.get(produto.get_absolute_url())


def test_url_publica_e_por_id():
    produto = ProdutoFactory()

    assert produto.get_absolute_url() == f"/produtos/{produto.pk}/"


class TestVisibilidade:
    @pytest.mark.parametrize("fabricar", [ProdutoFactory, EbookFactory])
    def test_anonimo_ve_produto_a_venda(self, client, fabricar):
        produto = fabricar()

        response = _detalhar(client, produto)

        assert response.status_code == HTTPStatus.OK
        conteudo = response.content.decode()
        assert "não está à venda" not in conteudo
        assert "Você já possui" not in conteudo

    @pytest.mark.parametrize(
        "fabricar", FORA_DE_VENDA.values(), ids=FORA_DE_VENDA.keys()
    )
    def test_fora_de_venda_da_404_para_anonimo_e_para_outro_usuario(
        self, client, fabricar
    ):
        produto = fabricar()

        assert _detalhar(client, produto).status_code == HTTPStatus.NOT_FOUND
        client.force_login(UsuarioFactory())
        assert _detalhar(client, produto).status_code == HTTPStatus.NOT_FOUND

    def test_fora_de_venda_aparece_para_staff_com_permissao(self, client):
        produto = ProdutoFactory(publicado=False)
        staff = UsuarioFactory(is_staff=True)
        staff.user_permissions.add(
            Permission.objects.get(
                codename="view_produto", content_type__app_label="conteudos"
            )
        )
        client.force_login(staff)

        response = _detalhar(client, produto)

        assert response.status_code == HTTPStatus.OK
        assert "Rascunho" in response.content.decode()

    def test_staff_sem_permissao_nao_ve_fora_de_venda(self, client):
        produto = ProdutoFactory(publicado=False)
        client.force_login(UsuarioFactory(is_staff=True))

        assert _detalhar(client, produto).status_code == HTTPStatus.NOT_FOUND

    def test_dono_ve_o_proprio_rascunho(self, client):
        produto = ProdutoFactory(publicado=False)
        client.force_login(produto.produtor.usuario)

        assert _detalhar(client, produto).status_code == HTTPStatus.OK

    def test_comprador_continua_vendo_produto_suspenso(self, client):
        produto = _suspenso()
        posse = ProdutoUsuarioFactory(produto=produto)
        client.force_login(posse.usuario)

        response = _detalhar(client, produto)

        assert response.status_code == HTTPStatus.OK
        conteudo = response.content.decode()
        assert "Você já possui este curso" in conteudo
        assert "Suspenso" in conteudo


class TestPor:
    """#30: o "Por" usa `Produtor.nome_publico` e nunca sai vazio."""

    def test_pessoa_fisica_mostra_o_nome_completo(self, client):
        produto = ProdutoFactory(produtor__usuario__nome_completo="Ana Souza")

        assert "Por Ana Souza" in _detalhar(client, produto).text

    def test_pessoa_juridica_mostra_o_nome_fantasia(self, client):
        produto = ProdutoFactory(produtor__usuario__nome_completo="Ana Souza")
        DadosCadastraisFactory(
            usuario=produto.produtor.usuario,
            tipo_pessoa=DadosCadastrais.TipoPessoa.JURIDICA,
            documento="11222333000181",
            razao_social="Ana Cursos LTDA",
            nome_fantasia="Ana Cursos",
        )

        html = _detalhar(client, produto).text

        assert "Por Ana Cursos" in html
        assert "Ana Souza" not in html

    def test_sem_nome_a_linha_some(self, client):
        produto = ProdutoFactory(produtor__usuario__nome_completo="")

        html = _detalhar(client, produto).text

        assert not re.search(r'<p class="text-muted small">\s*Por\b', html)
        assert produto.produtor.usuario.email not in html


class TestCurso:
    def test_mostra_modulos_e_aulas_na_ordem(self, client):
        curso = ProdutoFactory()
        segundo = ModuloFactory(produto=curso, nome="Módulo B", ordem=2)
        primeiro = ModuloFactory(produto=curso, nome="Módulo A", ordem=1)
        AulaFactory(modulo=segundo, nome="Aula 3")
        AulaFactory(modulo=primeiro, nome="Aula 2", ordem=2)
        AulaFactory(modulo=primeiro, nome="Aula 1", ordem=1)

        conteudo = _detalhar(client, curso).content.decode()

        posicoes = [
            conteudo.index(texto)
            for texto in ("Módulo A", "Aula 1", "Aula 2", "Módulo B", "Aula 3")
        ]
        assert posicoes == sorted(posicoes)

    def test_quem_nao_possui_nao_ve_o_link_das_aulas(self, client):
        aula = AulaFactory()
        client.force_login(UsuarioFactory())

        conteudo = _detalhar(client, aula.modulo.produto).content.decode()

        assert reverse("conteudos:aula_usuario_estudar", args=[aula.pk]) not in conteudo

    def test_comprador_ve_o_link_das_aulas_e_o_progresso(self, client):
        aula = AulaFactory()
        posse = ProdutoUsuarioFactory(produto=aula.modulo.produto)
        client.force_login(posse.usuario)

        response = _detalhar(client, posse.produto)

        conteudo = response.content.decode()
        assert reverse("conteudos:aula_usuario_estudar", args=[aula.pk]) in conteudo
        assert response.context["progresso_produto"].total_aulas == 1
        assert "0 de 1 aula concluída" in conteudo

    def test_dono_ve_o_link_das_aulas_sem_progresso(self, client):
        aula = AulaFactory()
        client.force_login(aula.modulo.produto.produtor.usuario)

        response = _detalhar(client, aula.modulo.produto)

        assert reverse("conteudos:aula_usuario_estudar", args=[aula.pk]) in (
            response.content.decode()
        )
        assert "progresso_produto" not in response.context


class TestArquivos:
    def test_ebook_lista_os_arquivos_sem_link_para_quem_nao_possui(self, client):
        arquivo = ArquivoFactory(nome="Capítulo 1")

        conteudo = _detalhar(client, arquivo.produto).content.decode()

        assert "Capítulo 1" in conteudo
        assert reverse("conteudos:arquivo_baixar", args=[arquivo.pk]) not in conteudo

    def test_comprador_do_ebook_ve_o_link_de_download(self, client):
        arquivo = ArquivoFactory()
        posse = ProdutoUsuarioFactory(produto=arquivo.produto)
        client.force_login(posse.usuario)

        conteudo = _detalhar(client, arquivo.produto).content.decode()

        assert reverse("conteudos:arquivo_baixar", args=[arquivo.pk]) in conteudo
        assert "Você já possui este e-book" in conteudo

    def test_curso_lista_so_os_materiais_sem_aula(self, client):
        aula = AulaFactory()
        curso = aula.modulo.produto
        ArquivoFactory(produto=curso, nome="Apostila geral")
        ArquivoFactory(produto=curso, aula=aula, nome="Slides da aula")

        response = _detalhar(client, curso)

        assert [a.nome for a in response.context["arquivos_do_produto"]] == [
            "Apostila geral"
        ]

    @pytest.mark.parametrize("comprador", [False, True])
    def test_caminho_do_arquivo_protegido_nunca_vai_para_o_html(
        self, client, comprador
    ):
        arquivo = ArquivoFactory()
        if comprador:
            client.force_login(ProdutoUsuarioFactory(produto=arquivo.produto).usuario)

        conteudo = _detalhar(client, arquivo.produto).content.decode()

        caminho = arquivo.arquivo_url.name
        assert caminho
        assert caminho not in conteudo
        assert caminho.rsplit("/", 1)[-1] not in conteudo


class TestLinks:
    def test_meus_conteudos_linka_o_produto(self, client):
        posse = ProdutoUsuarioFactory()
        client.force_login(posse.usuario)

        conteudo = client.get(reverse("conteudos:meus_conteudos")).content.decode()

        assert f'href="{posse.produto.get_absolute_url()}"' in conteudo

    def test_sugestao_da_busca_aponta_para_a_pagina_do_produto(self, client):
        ebook = EbookFactory(nome="Geometria")
        curso = ProdutoFactory(nome="Geometria completa")

        sugestoes = client.get(
            reverse("paginas:catalogo_sugestoes"), {"q": "geometria"}
        ).json()["sugestoes"]

        assert {s["url"] for s in sugestoes} == {
            ebook.get_absolute_url(),
            curso.get_absolute_url(),
        }
