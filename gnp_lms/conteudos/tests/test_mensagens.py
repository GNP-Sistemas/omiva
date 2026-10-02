"""Mensagens (toasts) exibidas pelas views de cadastro de conteúdos."""

from __future__ import annotations

from http import HTTPStatus

import pytest
from django.contrib.messages import get_messages
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from gnp_lms.conteudos.tests.factories import ArquivoFactory
from gnp_lms.conteudos.tests.factories import AulaFactory
from gnp_lms.conteudos.tests.factories import ModuloFactory
from gnp_lms.conteudos.tests.factories import PacoteFactory
from gnp_lms.usuarios.tests.factories import UsuarioFactory
from gnp_lms.vendas.models import Carrinho
from gnp_lms.vendas.models import CarrinhoItem

pytestmark = pytest.mark.django_db

ERRO_FORM = ("danger", "Corrija os erros indicados no formulário.")


@pytest.fixture
def admin_client(client):
    client.force_login(UsuarioFactory(is_superuser=True, is_staff=True))
    return client


def _mensagens(response):
    return [(m.level_tag, str(m)) for m in get_messages(response.wsgi_request)]


def _upload(nome="material.pdf"):
    return SimpleUploadedFile(nome, b"conteudo", content_type="application/pdf")


class TestMensagensModulo:
    def test_criar(self, admin_client):
        response = admin_client.post(
            reverse("conteudos:modulo_criar"),
            data={"nome": "Python", "descricao": "Descrição", "preco": "10.00"},
        )

        assert response.status_code == HTTPStatus.FOUND
        assert _mensagens(response) == [
            ("success", 'Módulo "Python" criado com sucesso.')
        ]

    def test_criar_com_erro(self, admin_client):
        response = admin_client.post(reverse("conteudos:modulo_criar"), data={})

        assert response.status_code == HTTPStatus.OK
        assert _mensagens(response) == [ERRO_FORM]

    def test_atualizar(self, admin_client):
        modulo = ModuloFactory(nome="Python")

        response = admin_client.post(
            reverse("conteudos:modulo_atualizar", kwargs={"pk": modulo.pk}),
            data={"nome": "Django", "descricao": "Descrição", "preco": "10.00"},
        )

        assert response.status_code == HTTPStatus.FOUND
        assert _mensagens(response) == [
            ("success", 'Módulo "Django" atualizado com sucesso.')
        ]

    @pytest.mark.parametrize(
        ("quantidade", "sufixo"),
        [(1, " 1 arquivo removido."), (2, " 2 arquivos removidos.")],
    )
    def test_atualizar_informa_arquivos_removidos(
        self, admin_client, quantidade, sufixo
    ):
        modulo = ModuloFactory(nome="Python")
        arquivos = ArquivoFactory.create_batch(quantidade)
        modulo.arquivos.add(*arquivos)
        # Arquivo de outro módulo não é removido nem contado.
        arquivo_alheio = ArquivoFactory()
        ModuloFactory().arquivos.add(arquivo_alheio)

        response = admin_client.post(
            reverse("conteudos:modulo_atualizar", kwargs={"pk": modulo.pk}),
            data={
                "nome": modulo.nome,
                "descricao": modulo.descricao,
                "preco": modulo.preco,
                "arquivos_remover": [a.pk for a in arquivos] + [arquivo_alheio.pk],
            },
        )

        assert response.status_code == HTTPStatus.FOUND
        assert _mensagens(response) == [
            ("success", f'Módulo "Python" atualizado com sucesso.{sufixo}')
        ]

    def test_atualizar_com_erro(self, admin_client):
        modulo = ModuloFactory()

        response = admin_client.post(
            reverse("conteudos:modulo_atualizar", kwargs={"pk": modulo.pk}),
            data={},
        )

        assert response.status_code == HTTPStatus.OK
        assert _mensagens(response) == [ERRO_FORM]

    def test_excluir(self, admin_client):
        modulo = ModuloFactory(nome="Python")

        response = admin_client.post(
            reverse("conteudos:modulo_excluir", kwargs={"pk": modulo.pk})
        )

        assert response.status_code == HTTPStatus.FOUND
        assert _mensagens(response) == [
            ("success", 'Módulo "Python" excluído com sucesso.')
        ]

    def test_sem_permissao_nao_recebe_mensagem(self, client):
        modulo = ModuloFactory()
        client.force_login(UsuarioFactory())

        response = client.post(
            reverse("conteudos:modulo_excluir", kwargs={"pk": modulo.pk})
        )

        assert response.status_code == HTTPStatus.FORBIDDEN
        assert _mensagens(response) == []


class TestMensagensAula:
    def test_criar(self, admin_client):
        modulo = ModuloFactory()

        response = admin_client.post(
            reverse("conteudos:aula_criar"),
            data={"modulo": modulo.pk, "nome": "Introdução", "descricao": "D"},
        )

        assert response.status_code == HTTPStatus.FOUND
        assert _mensagens(response) == [
            ("success", 'Aula "Introdução" criada com sucesso.')
        ]

    def test_criar_com_erro(self, admin_client):
        response = admin_client.post(reverse("conteudos:aula_criar"), data={})

        assert response.status_code == HTTPStatus.OK
        assert _mensagens(response) == [ERRO_FORM]

    def test_atualizar(self, admin_client):
        aula = AulaFactory()

        response = admin_client.post(
            reverse("conteudos:aula_atualizar", kwargs={"pk": aula.pk}),
            data={"modulo": aula.modulo_id, "nome": "Revisão", "descricao": "D"},
        )

        assert response.status_code == HTTPStatus.FOUND
        assert _mensagens(response) == [
            ("success", 'Aula "Revisão" atualizada com sucesso.')
        ]

    def test_atualizar_com_erro(self, admin_client):
        aula = AulaFactory()

        response = admin_client.post(
            reverse("conteudos:aula_atualizar", kwargs={"pk": aula.pk}), data={}
        )

        assert response.status_code == HTTPStatus.OK
        assert _mensagens(response) == [ERRO_FORM]

    def test_excluir(self, admin_client):
        aula = AulaFactory(nome="Introdução")

        response = admin_client.post(
            reverse("conteudos:aula_excluir", kwargs={"pk": aula.pk})
        )

        assert response.status_code == HTTPStatus.FOUND
        assert _mensagens(response) == [
            ("success", 'Aula "Introdução" excluída com sucesso.')
        ]


class TestMensagensArquivo:
    def test_criar(self, admin_client):
        response = admin_client.post(
            reverse("conteudos:arquivo_criar"),
            data={"nome": "Apostila", "arquivo_url": _upload(), "preco": "10.00"},
        )

        assert response.status_code == HTTPStatus.FOUND
        assert _mensagens(response) == [
            ("success", 'Arquivo "Apostila" criado com sucesso.')
        ]

    def test_criar_com_erro(self, admin_client):
        response = admin_client.post(reverse("conteudos:arquivo_criar"), data={})

        assert response.status_code == HTTPStatus.OK
        assert _mensagens(response) == [ERRO_FORM]

    def test_atualizar(self, admin_client):
        arquivo = ArquivoFactory()

        response = admin_client.post(
            reverse("conteudos:arquivo_atualizar", kwargs={"pk": arquivo.pk}),
            data={"nome": "Apostila v2", "preco": "25.00"},
        )

        assert response.status_code == HTTPStatus.FOUND
        assert _mensagens(response) == [
            ("success", 'Arquivo "Apostila v2" atualizado com sucesso.')
        ]

    def test_atualizar_com_erro(self, admin_client):
        arquivo = ArquivoFactory()

        response = admin_client.post(
            reverse("conteudos:arquivo_atualizar", kwargs={"pk": arquivo.pk}),
            data={"nome": "", "preco": "abc"},
        )

        assert response.status_code == HTTPStatus.OK
        assert _mensagens(response) == [ERRO_FORM]

    def test_excluir(self, admin_client):
        arquivo = ArquivoFactory(nome="Apostila")

        response = admin_client.post(
            reverse("conteudos:arquivo_excluir", kwargs={"pk": arquivo.pk})
        )

        assert response.status_code == HTTPStatus.FOUND
        assert _mensagens(response) == [
            ("success", 'Arquivo "Apostila" excluído com sucesso.')
        ]


class TestMensagensPacote:
    def test_criar(self, admin_client):
        response = admin_client.post(
            reverse("conteudos:pacote_criar"),
            data={
                "nome": "Combo",
                "descricao": "Tudo",
                "preco": "50.00",
                "modulos": [ModuloFactory().pk],
            },
        )

        assert response.status_code == HTTPStatus.FOUND
        assert _mensagens(response) == [
            ("success", 'Pacote "Combo" criado com sucesso.')
        ]

    def test_criar_vazio_mostra_erro(self, admin_client):
        response = admin_client.post(
            reverse("conteudos:pacote_criar"),
            data={"nome": "Vazio", "descricao": "Nada", "preco": "10.00"},
        )

        assert response.status_code == HTTPStatus.OK
        assert _mensagens(response) == [ERRO_FORM]

    def test_atualizar(self, admin_client):
        pacote = PacoteFactory()

        response = admin_client.post(
            reverse("conteudos:pacote_atualizar", kwargs={"pk": pacote.pk}),
            data={
                "nome": "Combo",
                "descricao": "Tudo",
                "preco": "50.00",
                "arquivos": [ArquivoFactory().pk],
            },
        )

        assert response.status_code == HTTPStatus.FOUND
        assert _mensagens(response) == [
            ("success", 'Pacote "Combo" atualizado com sucesso.')
        ]

    def test_atualizar_com_erro(self, admin_client):
        pacote = PacoteFactory()

        response = admin_client.post(
            reverse("conteudos:pacote_atualizar", kwargs={"pk": pacote.pk}),
            data={},
        )

        assert response.status_code == HTTPStatus.OK
        assert _mensagens(response) == [ERRO_FORM]

    def test_excluir(self, admin_client):
        pacote = PacoteFactory(nome="Combo")

        response = admin_client.post(
            reverse("conteudos:pacote_excluir", kwargs={"pk": pacote.pk})
        )

        assert response.status_code == HTTPStatus.FOUND
        assert _mensagens(response) == [
            ("success", 'Pacote "Combo" excluído com sucesso.')
        ]

    def test_excluir_protegido_mostra_so_o_erro(self, admin_client):
        pacote = PacoteFactory()
        carrinho = Carrinho.objects.create()
        CarrinhoItem.objects.create(carrinho=carrinho, pacote=pacote, preco=10)

        response = admin_client.post(
            reverse("conteudos:pacote_excluir", kwargs={"pk": pacote.pk})
        )

        assert response.status_code == HTTPStatus.FOUND
        mensagens = _mensagens(response)
        assert len(mensagens) == 1
        assert mensagens[0][0] == "danger"
        assert "não pode ser excluído" in mensagens[0][1]
