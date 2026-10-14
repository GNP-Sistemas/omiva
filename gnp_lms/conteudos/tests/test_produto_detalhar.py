"""Páginas públicas de detalhe de arquivo e de pacote e a regra única de
visibilidade dos três produtos (issues #248 e #250)."""

from __future__ import annotations

import re
from decimal import Decimal
from http import HTTPStatus

import pytest
from django.contrib.auth.models import Permission
from django.urls import reverse

from gnp_lms.conteudos.models import Modulo
from gnp_lms.conteudos.models import PacoteUsuario
from gnp_lms.conteudos.tests.factories import ArquivoFactory
from gnp_lms.conteudos.tests.factories import ArquivoUsuarioFactory
from gnp_lms.conteudos.tests.factories import ModuloFactory
from gnp_lms.conteudos.tests.factories import ModuloUsuarioFactory
from gnp_lms.conteudos.tests.factories import PacoteFactory
from gnp_lms.usuarios.tests.factories import UsuarioFactory
from gnp_lms.vendas.models import Promocao
from gnp_lms.vendas.models import PromocaoItem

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
    "pacote": (
        lambda: PacoteFactory(preco=PRECO),
        lambda: PacoteFactory(preco=PRECO, ativo=False),
    ),
}
FORA_DE_VENDA_POR_PRECO_ZERO = {
    "modulo": lambda: ModuloFactory(preco=0),
    "arquivo": lambda: ArquivoFactory(preco=0, disponivel_avulso=True),
    "pacote": lambda: PacoteFactory(preco=0),
}


def _detalhar(client, produto):
    return client.get(produto.get_absolute_url())


def _formulario_de_compra(conteudo, produto):
    return re.search(
        rf'name="{produto.tipo_produto}_id"\s+value="{produto.pk}"', conteudo
    )


class TestVisibilidade:
    @pytest.mark.parametrize("tipo", PRODUTOS)
    def test_anonimo_ve_produto_a_venda_com_botao_de_compra(self, client, tipo):
        produto = PRODUTOS[tipo][0]()

        response = _detalhar(client, produto)

        assert response.status_code == HTTPStatus.OK
        conteudo = response.content.decode()
        assert reverse("vendas:carrinho_item_adicionar") in conteudo
        assert _formulario_de_compra(conteudo, produto)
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
        produto = PRODUTOS["pacote"][1]()
        client.force_login(UsuarioFactory(is_staff=True))

        assert _detalhar(client, produto).status_code == HTTPStatus.NOT_FOUND

    def test_arquivo_nao_avulso_aparece_para_dono_do_modulo_que_o_contem(self, client):
        arquivo = PRODUTOS["arquivo"][1]()
        posse = ModuloUsuarioFactory(modulo__preco=PRECO)
        posse.modulo.arquivos.add(arquivo)
        client.force_login(posse.usuario)

        assert _detalhar(client, arquivo).status_code == HTTPStatus.OK

    def test_pacote_fora_de_venda_aparece_para_quem_o_comprou(self, client):
        pacote = PRODUTOS["pacote"][1]()
        usuario = UsuarioFactory()
        PacoteUsuario.objects.create(usuario=usuario, pacote=pacote)
        client.force_login(usuario)

        assert _detalhar(client, pacote).status_code == HTTPStatus.OK


class TestArquivoDetalharView:
    def test_mostra_descricao_extensao_tamanho_e_preco_promocional(self, client):
        arquivo = ArquivoFactory(
            preco=PRECO, disponivel_avulso=True, descricao="Planilha de custos."
        )
        promocao = Promocao.objects.create(
            nome="Promo", ativo=True, tipo="percentual", valor=10
        )
        PromocaoItem.objects.create(promocao=promocao, arquivo=arquivo)

        conteudo = _detalhar(client, arquivo).content.decode()

        assert "Planilha de custos." in conteudo
        assert "PDF" in conteudo
        assert "arquivo-tamanho" in conteudo
        assert "R$ 90,00" in conteudo

    def test_sem_o_arquivo_no_storage_abre_sem_o_tamanho(self, client):
        arquivo = ArquivoFactory(preco=PRECO, disponivel_avulso=True)
        arquivo.arquivo_url.storage.delete(arquivo.arquivo_url.name)

        response = _detalhar(client, arquivo)

        assert response.status_code == HTTPStatus.OK
        assert "arquivo-tamanho" not in response.content.decode()

    def test_dono_ve_baixar_em_vez_de_comprar(self, client):
        posse = ArquivoUsuarioFactory(
            arquivo__preco=PRECO, arquivo__disponivel_avulso=True
        )
        client.force_login(posse.usuario)

        response = _detalhar(client, posse.arquivo)

        conteudo = response.content.decode()
        assert response.context["possui_arquivo"] is True
        assert reverse("conteudos:arquivo_baixar", args=[posse.arquivo.pk]) in conteudo
        assert not _formulario_de_compra(conteudo, posse.arquivo)

    def test_quem_nao_e_dono_ve_comprar(self, client):
        arquivo = PRODUTOS["arquivo"][0]()
        client.force_login(UsuarioFactory())

        response = _detalhar(client, arquivo)

        conteudo = response.content.decode()
        assert response.context["possui_arquivo"] is False
        assert _formulario_de_compra(conteudo, arquivo)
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

    def test_lista_so_modulos_e_pacotes_a_venda_que_o_incluem(self, client):
        arquivo = PRODUTOS["arquivo"][0]()
        modulo = ModuloFactory(nome="Módulo à venda", preco=PRECO)
        ModuloFactory(nome="Módulo rascunho", preco=PRECO, ativo=False).arquivos.add(
            arquivo
        )
        pacote = PacoteFactory(nome="Pacote à venda", preco=PRECO)
        PacoteFactory(nome="Pacote sem preço", preco=0).arquivos.add(arquivo)
        modulo.arquivos.add(arquivo)
        pacote.arquivos.add(arquivo)

        response = _detalhar(client, arquivo)

        assert list(response.context["modulos"]) == [modulo]
        assert list(response.context["pacotes"]) == [pacote]
        conteudo = response.content.decode()
        assert "Módulo rascunho" not in conteudo
        assert "Pacote sem preço" not in conteudo


class TestPacoteDetalharView:
    @staticmethod
    def _pacote_com_itens():
        pacote = PacoteFactory(preco=PRECO, descricao="Kit completo.")
        modulo_a_venda = ModuloFactory(nome="Módulo à venda", preco=PRECO)
        modulo_rascunho = ModuloFactory(
            nome="Módulo rascunho", preco=PRECO, ativo=False
        )
        arquivo_avulso = ArquivoFactory(
            nome="Arquivo avulso", preco=PRECO, disponivel_avulso=True
        )
        arquivo_do_pacote = ArquivoFactory(nome="Arquivo só no pacote", preco=PRECO)
        pacote.modulos.add(modulo_a_venda, modulo_rascunho)
        pacote.arquivos.add(arquivo_avulso, arquivo_do_pacote)
        return (
            pacote,
            modulo_a_venda,
            modulo_rascunho,
            arquivo_avulso,
            arquivo_do_pacote,
        )

    def test_item_vira_link_so_se_tiver_pagina_visivel(self, client):
        pacote, modulo_a_venda, modulo_rascunho, arquivo_avulso, arquivo_do_pacote = (
            self._pacote_com_itens()
        )

        conteudo = _detalhar(client, pacote).content.decode()

        assert "Kit completo." in conteudo
        for com_link in (modulo_a_venda, arquivo_avulso):
            assert f'href="{com_link.get_absolute_url()}"' in conteudo
        for sem_link in (modulo_rascunho, arquivo_do_pacote):
            assert sem_link.nome in conteudo
            assert f'href="{sem_link.get_absolute_url()}"' not in conteudo

    def test_posse_parcial_marca_os_itens_e_mantem_a_compra(self, client):
        pacote, modulo_a_venda, modulo_rascunho, *_ = self._pacote_com_itens()
        posse = ModuloUsuarioFactory(modulo=modulo_rascunho)
        client.force_login(posse.usuario)

        response = _detalhar(client, pacote)

        conteudo = response.content.decode()
        assert response.context["possui_pacote"] is False
        assert _formulario_de_compra(conteudo, pacote)
        assert conteudo.count("Você já possui") == 1
        # O dono vê a página do módulo, mesmo em rascunho: o item vira link.
        assert f'href="{modulo_rascunho.get_absolute_url()}"' in conteudo

    def test_quem_tem_todos_os_itens_ja_possui_o_pacote(self, client):
        pacote, *modulos_e_arquivos = self._pacote_com_itens()
        usuario = UsuarioFactory()
        for item in modulos_e_arquivos:
            if isinstance(item, Modulo):
                ModuloUsuarioFactory(usuario=usuario, modulo=item)
            else:
                ArquivoUsuarioFactory(usuario=usuario, arquivo=item)
        client.force_login(usuario)

        response = _detalhar(client, pacote)

        conteudo = response.content.decode()
        assert response.context["possui_pacote"] is True
        assert "Você já possui este pacote" in conteudo
        assert reverse("conteudos:meus_conteudos") in conteudo
        assert not _formulario_de_compra(conteudo, pacote)

    def test_quem_comprou_o_pacote_ja_o_possui(self, client):
        pacote, *_ = self._pacote_com_itens()
        usuario = UsuarioFactory()
        PacoteUsuario.objects.create(usuario=usuario, pacote=pacote)
        client.force_login(usuario)

        response = _detalhar(client, pacote)

        assert response.context["possui_pacote"] is True
        assert not _formulario_de_compra(response.content.decode(), pacote)

    def test_pacote_vazio_nao_conta_como_possuido(self, client):
        pacote = PRODUTOS["pacote"][0]()
        client.force_login(UsuarioFactory())

        response = _detalhar(client, pacote)

        assert response.context["possui_pacote"] is False
        assert _formulario_de_compra(response.content.decode(), pacote)

    def test_sem_n_mais_1_nos_itens(self, client, django_assert_max_num_queries):
        pacote, *_ = self._pacote_com_itens()
        usuario = UsuarioFactory()
        client.force_login(usuario)
        _detalhar(client, pacote)
        with django_assert_max_num_queries(40) as consultas:
            _detalhar(client, pacote)
        poucos = len(consultas)

        for i in range(5):
            pacote.modulos.add(ModuloFactory(nome=f"Extra {i}", preco=PRECO))
            pacote.arquivos.add(ArquivoFactory(nome=f"Arquivo extra {i}", preco=PRECO))

        with django_assert_max_num_queries(poucos):
            _detalhar(client, pacote)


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
        pacote = PacoteFactory(nome="Geometria completa", preco=PRECO)

        sugestoes = client.get(
            reverse("paginas:catalogo_sugestoes"), {"q": "geometria"}
        ).json()["sugestoes"]

        assert {s["url"] for s in sugestoes} == {
            reverse("conteudos:arquivo_detalhar", kwargs={"pk": arquivo.pk}),
            reverse("conteudos:pacote_detalhar", kwargs={"pk": pacote.pk}),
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
