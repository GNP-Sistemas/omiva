"""Área do produtor (/produtor/, issue #5): produtos, módulos, aulas e
arquivos do produtor logado."""

from __future__ import annotations

import io
import os
from decimal import Decimal
from http import HTTPStatus
from unittest import mock

import pytest
from django.contrib.messages import get_messages
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from PIL import Image

from omiva.conteudos import envios
from omiva.conteudos.models import Envio
from omiva.conteudos.models import Produto
from omiva.conteudos.storage import caminho_local
from omiva.conteudos.tests.factories import ArquivoFactory
from omiva.conteudos.tests.factories import AulaFactory
from omiva.conteudos.tests.factories import EbookFactory
from omiva.conteudos.tests.factories import ModuloFactory
from omiva.conteudos.tests.factories import ProdutoFactory
from omiva.conteudos.tests.factories import ProdutoUsuarioFactory
from omiva.core.models import ConfiguracaoConteudos
from omiva.usuarios.tests.factories import ProdutorFactory

pytestmark = pytest.mark.django_db

ERRO_FORM = ("danger", "Corrija os erros indicados no formulário.")


def _mensagens(response):
    return [(m.level_tag, str(m)) for m in get_messages(response.wsgi_request)]


def _imagem(formato="PNG", nome="capa.png", tamanho=(10, 10)):
    buffer = io.BytesIO()
    Image.new("RGB", tamanho).save(buffer, formato)
    return SimpleUploadedFile(nome, buffer.getvalue())


def _envio(usuario, nome, conteudo=b"conteudo"):
    finalidade = Envio.Finalidade.VIDEO if nome.endswith(".mp4") else "arquivo"
    envio = envios.criar_envio(usuario, finalidade, nome, len(conteudo))
    return envios.receber_parte(
        usuario, envio.pk, 0, SimpleUploadedFile("parte", conteudo)
    )


@pytest.fixture
def produtor(client):
    produtor = ProdutorFactory()
    client.force_login(produtor.usuario)
    return produtor


@pytest.fixture
def curso(produtor):
    return ProdutoFactory(produtor=produtor, publicado=False)


class TestProduto:
    def _dados(self, **overrides):
        dados = {
            "tipo": "curso",
            "nome": "Curso de Python",
            "descricao": "Do zero ao avançado.",
            "preco": "49.90",
        }
        dados.update(overrides)
        return dados

    def test_criar_comeca_como_rascunho_do_produtor(self, client, produtor):
        response = client.post(
            reverse("produtor:produto_criar"),
            {**self._dados(), "foto": _imagem()},
        )

        produto = Produto.objects.get()
        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse("produtor:produto", args=[produto.pk])
        assert produto.produtor == produtor
        assert not produto.publicado
        assert not produto.em_alta
        assert _mensagens(response) == [
            (
                "success",
                'Produto "Curso de Python" criado. Cadastre o conteúdo e publique.',
            )
        ]

    def test_produtor_nao_marca_em_alta_nem_suspende(self, client, produtor):
        client.post(
            reverse("produtor:produto_criar"),
            self._dados(em_alta="on", suspenso="on", publicado="on"),
        )

        produto = Produto.objects.get()
        assert not produto.em_alta
        assert not produto.suspenso
        assert not produto.publicado

    def test_preco_abaixo_do_minimo_do_painel_e_recusado(self, client, produtor):
        response = client.post(
            reverse("produtor:produto_criar"), self._dados(preco="4.99")
        )

        assert response.status_code == HTTPStatus.OK
        assert "preco" in response.context["form"].errors
        assert _mensagens(response) == [ERRO_FORM]

    @pytest.mark.parametrize(
        "foto",
        [
            pytest.param(lambda: _imagem("GIF", "capa.gif"), id="gif"),
            pytest.param(
                lambda: SimpleUploadedFile("capa.png", b"nao e imagem"), id="falsa"
            ),
        ],
    )
    def test_capa_fora_dos_formatos_e_recusada(self, client, produtor, foto):
        response = client.post(
            reverse("produtor:produto_criar"), {**self._dados(), "foto": foto()}
        )

        assert "foto" in response.context["form"].errors
        assert not Produto.objects.exists()

    def test_capa_acima_do_limite_e_recusada(self, client, produtor):
        configuracao = ConfiguracaoConteudos.carregar()
        configuracao.capa_tamanho_maximo_mb = 1
        configuracao.save()
        # Ruído não comprime: o PNG passa de 1 MB.
        buffer = io.BytesIO()
        Image.frombytes("RGB", (800, 800), os.urandom(800 * 800 * 3)).save(
            buffer, "PNG"
        )
        grande = SimpleUploadedFile("capa.png", buffer.getvalue())
        assert grande.size > envios.MB

        response = client.post(
            reverse("produtor:produto_criar"), {**self._dados(), "foto": grande}
        )

        assert response.status_code == HTTPStatus.OK
        assert "limite de 1 MB" in str(response.context["form"].errors["foto"])
        assert not Produto.objects.exists()

    def test_editar_nao_muda_o_tipo(self, client, curso):
        response = client.post(
            reverse("produtor:produto_editar", args=[curso.pk]),
            self._dados(tipo="ebook", nome="Novo nome"),
        )

        curso.refresh_from_db()
        assert response.status_code == HTTPStatus.FOUND
        assert curso.nome == "Novo nome"
        assert curso.tipo == Produto.Tipo.CURSO
        assert _mensagens(response) == [("success", 'Produto "Novo nome" atualizado.')]

    def test_publicar_com_pendencias_avisa_o_que_falta(self, client, curso):
        response = client.post(reverse("produtor:produto_publicar", args=[curso.pk]))

        curso.refresh_from_db()
        assert not curso.publicado
        assert _mensagens(response) == [
            (
                "danger",
                "Ainda não dá para publicar: Envie a imagem de capa. "
                "Cadastre ao menos uma aula.",
            )
        ]

    def test_publicar_e_despublicar(self, client, curso):
        curso.foto = _imagem()
        curso.save()
        AulaFactory(modulo=ModuloFactory(produto=curso))

        publicar = client.post(reverse("produtor:produto_publicar", args=[curso.pk]))
        curso.refresh_from_db()
        assert curso.publicado
        assert curso.a_venda
        assert _mensagens(publicar) == [
            ("success", f'Produto "{curso.nome}" publicado.')
        ]

        despublicar = client.post(
            reverse("produtor:produto_despublicar", args=[curso.pk])
        )
        curso.refresh_from_db()
        assert not curso.publicado
        assert _mensagens(despublicar)[0][0] == "success"

    def test_painel_mostra_pendencias_e_suspensao(self, client, curso):
        curso.suspender("Conteúdo copiado de terceiros.")

        response = client.get(reverse("produtor:produto", args=[curso.pk]))

        conteudo = response.content.decode()
        assert "Conteúdo copiado de terceiros." in conteudo
        assert "Produto suspenso pela equipe" in conteudo
        assert "Cadastre ao menos uma aula." in conteudo
        assert reverse("admin:index") not in conteudo

    def test_excluir_produto_sem_vendas_apaga_a_midia(self, client, produtor):
        ebook = EbookFactory(produtor=produtor)
        arquivo = ArquivoFactory(produto=ebook)
        caminho = caminho_local(arquivo.arquivo_url.name)

        with mock.patch("django.db.transaction.on_commit", lambda f: f()):
            response = client.post(reverse("produtor:produto_excluir", args=[ebook.pk]))

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse("produtor:produtos")
        assert not Produto.objects.exists()
        assert not caminho.exists()
        assert _mensagens(response) == [
            ("success", f'Produto "{ebook.nome}" excluído.')
        ]

    def test_produto_vendido_nao_e_excluido(self, client, curso):
        ProdutoUsuarioFactory(produto=curso)

        pagina = client.get(reverse("produtor:produto_excluir", args=[curso.pk]))
        response = client.post(reverse("produtor:produto_excluir", args=[curso.pk]))

        assert "despublique-o" in pagina.content.decode()
        assert "Sim, excluir" not in pagina.content.decode()
        assert Produto.objects.filter(pk=curso.pk).exists()
        assert _mensagens(response)[0][0] == "danger"


class TestPrecoMinimo:
    def test_default_do_painel_e_cinco_reais(self, client, produtor):
        response = client.get(reverse("produtor:produto_criar"))

        assert response.context["form"].preco_minimo == Decimal("5.00")
        assert "Mínimo de R$ 5,00." in response.content.decode()
