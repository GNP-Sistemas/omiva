"""Página pública de detalhe do arquivo e a regra única de visibilidade dos
produtos (issues #248 e #250)."""

from __future__ import annotations

from decimal import Decimal
from http import HTTPStatus

import pytest
from django.contrib.auth.models import Permission
from django.urls import reverse

from omiva.conteudos.tests.factories import ArquivoFactory
from omiva.conteudos.tests.factories import ArquivoUsuarioFactory
from omiva.conteudos.tests.factories import ModuloFactory
from omiva.conteudos.tests.factories import ModuloUsuarioFactory
from omiva.usuarios.tests.factories import UsuarioFactory

pytestmark = pytest.mark.django_db

PRECO = Decimal("100.00")

# tipo -> (factory de um produto à venda, factory de um produto fora de venda)
PRODUTOS = {
    "modulo": (
        lambda: ModuloFactory(preco=PRECO),
        lambda: ModuloFactory(preco=PRECO, ativo=False),
    ),
    "arquivo": (
        lambda: ArquivoFactory(preco=PRECO, disponivel_avulso=True),
        lambda: ArquivoFactory(preco=PRECO, disponivel_avulso=False),
    ),
}
FORA_DE_VENDA_POR_PRECO_ZERO = {
    "modulo": lambda: ModuloFactory(preco=0),
    "arquivo": lambda: ArquivoFactory(preco=0, disponivel_avulso=True),
}


def _detalhar(client, produto):
    return client.get(produto.get_absolute_url())


class TestVisibilidade:
    @pytest.mark.parametrize("tipo", PRODUTOS)
    def test_anonimo_ve_produto_a_venda(self, client, tipo):
        produto = PRODUTOS[tipo][0]()

        response = _detalhar(client, produto)

        assert response.status_code == HTTPStatus.OK
        conteudo = response.content.decode()
        assert "não está à venda" not in conteudo
        assert "Você já possui" not in conteudo
        assert "Baixar" not in conteudo

    @pytest.mark.parametrize("tipo", PRODUTOS)
    def test_fora_de_venda_da_404_para_anonimo_e_para_quem_nao_e_dono(
        self, client, tipo
    ):
        inativo = PRODUTOS[tipo][1]()
        sem_preco = FORA_DE_VENDA_POR_PRECO_ZERO[tipo]()

        for produto in (inativo, sem_preco):
            assert _detalhar(client, produto).status_code == HTTPStatus.NOT_FOUND
        client.force_login(UsuarioFactory())
        for produto in (inativo, sem_preco):
            assert _detalhar(client, produto).status_code == HTTPStatus.NOT_FOUND

    @pytest.mark.parametrize("tipo", PRODUTOS)
    def test_fora_de_venda_aparece_para_staff_com_permissao(self, client, tipo):
        produto = PRODUTOS[tipo][1]()
        staff = UsuarioFactory(is_staff=True)
        staff.user_permissions.add(
            Permission.objects.get(
                codename=f"view_{tipo}", content_type__app_label="conteudos"
            )
        )
        client.force_login(staff)

        assert _detalhar(client, produto).status_code == HTTPStatus.OK

    def test_staff_sem_permissao_nao_ve_fora_de_venda(self, client):
        produto = PRODUTOS["modulo"][1]()
        client.force_login(UsuarioFactory(is_staff=True))

        assert _detalhar(client, produto).status_code == HTTPStatus.NOT_FOUND

    def test_arquivo_nao_avulso_aparece_para_dono_do_modulo_que_o_contem(self, client):
        arquivo = PRODUTOS["arquivo"][1]()
        posse = ModuloUsuarioFactory(modulo__preco=PRECO)
        posse.modulo.arquivos.add(arquivo)
        client.force_login(posse.usuario)

        assert _detalhar(client, arquivo).status_code == HTTPStatus.OK


class TestArquivoDetalharView:
    def test_mostra_descricao_extensao_tamanho_e_preco(self, client):
        arquivo = ArquivoFactory(
            preco=PRECO, disponivel_avulso=True, descricao="Planilha de custos."
        )

        conteudo = _detalhar(client, arquivo).content.decode()

        assert "Planilha de custos." in conteudo
        assert "PDF" in conteudo
        assert "arquivo-tamanho" in conteudo
        assert "R$ 100,00" in conteudo

    def test_sem_o_arquivo_no_storage_abre_sem_o_tamanho(self, client):
        arquivo = ArquivoFactory(preco=PRECO, disponivel_avulso=True)
        arquivo.arquivo_url.storage.delete(arquivo.arquivo_url.name)

        response = _detalhar(client, arquivo)

        assert response.status_code == HTTPStatus.OK
        assert "arquivo-tamanho" not in response.content.decode()

    def test_dono_ve_baixar(self, client):
        posse = ArquivoUsuarioFactory(
            arquivo__preco=PRECO, arquivo__disponivel_avulso=True
        )
        client.force_login(posse.usuario)

        response = _detalhar(client, posse.arquivo)

        conteudo = response.content.decode()
        assert response.context["possui_arquivo"] is True
        assert reverse("conteudos:arquivo_baixar", args=[posse.arquivo.pk]) in conteudo
        assert "Você já possui este arquivo" in conteudo

    def test_quem_nao_e_dono_nao_ve_baixar(self, client):
        arquivo = PRODUTOS["arquivo"][0]()
        client.force_login(UsuarioFactory())

        response = _detalhar(client, arquivo)

        conteudo = response.content.decode()
        assert response.context["possui_arquivo"] is False
        assert reverse("conteudos:arquivo_baixar", args=[arquivo.pk]) not in conteudo

    @pytest.mark.parametrize("dono", [False, True])
    def test_caminho_do_arquivo_protegido_nunca_vai_para_o_html(self, client, dono):
        if dono:
            arquivo = ArquivoUsuarioFactory(
                arquivo__preco=PRECO, arquivo__disponivel_avulso=True
            ).arquivo
            client.force_login(arquivo.usuarios_liberados.get().usuario)
        else:
            arquivo = PRODUTOS["arquivo"][0]()

        conteudo = _detalhar(client, arquivo).content.decode()

        caminho = arquivo.arquivo_url.name
        assert caminho
        assert caminho not in conteudo
        assert caminho.rsplit("/", 1)[-1] not in conteudo

    def test_lista_so_modulos_a_venda_que_o_incluem(self, client):
        arquivo = PRODUTOS["arquivo"][0]()
        modulo = ModuloFactory(nome="Módulo à venda", preco=PRECO)
        ModuloFactory(nome="Módulo rascunho", preco=PRECO, ativo=False).arquivos.add(
            arquivo
        )
        modulo.arquivos.add(arquivo)

        response = _detalhar(client, arquivo)

        assert list(response.context["modulos"]) == [modulo]
        assert "Módulo rascunho" not in response.content.decode()


class TestLinksParaAsPaginasDeDetalhe:
    def test_meus_conteudos_linka_o_arquivo(self, client):
        posse = ArquivoUsuarioFactory(
            arquivo__preco=PRECO, arquivo__disponivel_avulso=True
        )
        client.force_login(posse.usuario)

        conteudo = client.get(reverse("conteudos:meus_conteudos")).content.decode()

        assert f'href="{posse.arquivo.get_absolute_url()}"' in conteudo

    def test_sugestao_da_busca_aponta_para_o_detalhe(self, client):
        arquivo = ArquivoFactory(nome="Geometria", preco=PRECO, disponivel_avulso=True)
        modulo = ModuloFactory(nome="Geometria completa", preco=PRECO)

        sugestoes = client.get(
            reverse("paginas:catalogo_sugestoes"), {"q": "geometria"}
        ).json()["sugestoes"]

        assert {s["url"] for s in sugestoes} == {
            reverse("conteudos:arquivo_detalhar", kwargs={"pk": arquivo.pk}),
            reverse("conteudos:modulo_detalhar", kwargs={"pk": modulo.pk}),
        }

    def test_busca_acha_arquivo_pela_descricao(self, client):
        arquivo = ArquivoFactory(
            nome="Planilha",
            descricao="Controle de estoque",
            preco=PRECO,
            disponivel_avulso=True,
        )

        response = client.get(reverse("paginas:catalogo"), {"q": "estoque"})

        assert list(response.context["produtos"]) == [arquivo]
