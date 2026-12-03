from __future__ import annotations

from http import HTTPStatus

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.urls import reverse_lazy

from omiva.conteudos.tests.factories import ArquivoFactory
from omiva.conteudos.tests.factories import AulaFactory
from omiva.conteudos.tests.factories import EbookFactory
from omiva.conteudos.tests.factories import ModuloFactory
from omiva.conteudos.tests.factories import ProdutoFactory
from omiva.conteudos.tests.factories import ProdutoUsuarioFactory
from omiva.usuarios.tests.factories import UsuarioFactory
from omiva.vendas.models import Pedido
from omiva.vendas.models import PedidoItem

pytestmark = pytest.mark.django_db


def _estudar(client, aula):
    return client.get(reverse("conteudos:aula_usuario_estudar", kwargs={"pk": aula.pk}))


class TestAulaUsuarioEstudarView:
    def test_anonimo_e_redirecionado_para_login(self, client):
        response = _estudar(client, AulaFactory())

        assert response.status_code == HTTPStatus.FOUND
        assert response.url.startswith(reverse("account_login"))

    def test_comprador_do_curso_acessa(self, client):
        aula = AulaFactory()
        client.force_login(ProdutoUsuarioFactory(produto=aula.modulo.produto).usuario)

        response = _estudar(client, aula)

        assert response.status_code == HTTPStatus.OK
        assert response.context["aula"] == aula
        assert response.context["registra_progresso"] is True

    def test_comprador_acessa_aula_criada_depois_da_compra(self, client):
        posse = ProdutoUsuarioFactory()
        aula = AulaFactory(modulo=ModuloFactory(produto=posse.produto))
        client.force_login(posse.usuario)

        assert _estudar(client, aula).status_code == HTTPStatus.OK

    def test_usuario_sem_posse_recebe_404(self, client):
        client.force_login(UsuarioFactory())

        assert _estudar(client, AulaFactory()).status_code == HTTPStatus.NOT_FOUND

    def test_posse_de_outro_curso_nao_libera_acesso(self, client):
        client.force_login(ProdutoUsuarioFactory().usuario)

        assert _estudar(client, AulaFactory()).status_code == HTTPStatus.NOT_FOUND

    def test_dono_do_curso_acessa_sem_registrar_progresso(self, client):
        aula = AulaFactory()
        client.force_login(aula.modulo.produto.produtor.usuario)

        response = _estudar(client, aula)

        assert response.status_code == HTTPStatus.OK
        assert response.context["registra_progresso"] is False

    @pytest.mark.parametrize("papel", [{"is_staff": True}, {"is_superuser": True}])
    def test_equipe_acessa_qualquer_aula(self, client, papel):
        client.force_login(UsuarioFactory(**papel))

        assert _estudar(client, AulaFactory()).status_code == HTTPStatus.OK

    def test_comprador_continua_com_acesso_ao_curso_suspenso(self, client):
        aula = AulaFactory()
        client.force_login(ProdutoUsuarioFactory(produto=aula.modulo.produto).usuario)
        aula.modulo.produto.suspender("Denúncia")

        assert _estudar(client, aula).status_code == HTTPStatus.OK

    def test_curriculo_mostra_todos_os_modulos_do_curso(self, client):
        aula = AulaFactory(modulo__nome="Primeiro módulo", modulo__ordem=1)
        segundo = ModuloFactory(
            produto=aula.modulo.produto, nome="Segundo módulo", ordem=2
        )
        outra = AulaFactory(modulo=segundo, nome="Aula do segundo")
        client.force_login(ProdutoUsuarioFactory(produto=aula.modulo.produto).usuario)

        conteudo = _estudar(client, aula).content.decode()

        assert conteudo.index("Primeiro módulo") < conteudo.index("Segundo módulo")
        assert reverse("conteudos:aula_usuario_estudar", args=[outra.pk]) in conteudo

    def test_materiais_da_aula_tem_link_de_download(self, client):
        aula = AulaFactory()
        arquivo = ArquivoFactory(produto=aula.modulo.produto, aula=aula)
        client.force_login(ProdutoUsuarioFactory(produto=aula.modulo.produto).usuario)

        conteudo = _estudar(client, aula).content.decode()

        assert reverse("conteudos:arquivo_baixar", args=[arquivo.pk]) in conteudo


class TestMeusConteudosView:
    url = reverse_lazy("conteudos:meus_conteudos")

    def test_anonimo_e_redirecionado_para_login(self, client):
        response = client.get(self.url)

        assert response.status_code == HTTPStatus.FOUND
        assert response.url.startswith(reverse("account_login"))

    def test_usuario_sem_nada_ve_as_mensagens_de_vazio(self, client):
        ProdutoUsuarioFactory()
        ProdutoUsuarioFactory(produto=EbookFactory())
        client.force_login(UsuarioFactory())

        response = client.get(self.url)

        assert response.status_code == HTTPStatus.OK
        assert list(response.context["cursos"]) == []
        assert list(response.context["ebooks"]) == []
        conteudo = response.content.decode()
        assert "Você ainda não possui nenhum curso." in conteudo
        assert "Você ainda não possui nenhum e-book." in conteudo

    def test_curso_comprado_aparece_com_link(self, client):
        posse = ProdutoUsuarioFactory()
        ProdutoUsuarioFactory()  # curso de outro usuário
        client.force_login(posse.usuario)

        response = client.get(self.url)

        assert list(response.context["cursos"]) == [posse.produto]
        assert f'href="{posse.produto.get_absolute_url()}"' in (
            response.content.decode()
        )

    def test_ebook_comprado_aparece_e_o_link_baixa(self, client):
        arquivo = ArquivoFactory(arquivo_url__data=b"%PDF-1.4")
        posse = ProdutoUsuarioFactory(produto=arquivo.produto)
        client.force_login(posse.usuario)

        response = client.get(self.url)

        assert list(response.context["ebooks"]) == [arquivo.produto]
        url = reverse("conteudos:arquivo_baixar", args=[arquivo.pk])
        assert f'href="{url}"' in response.content.decode()
        download = client.get(url, follow=True)
        assert download.redirect_chain[0][1] == HTTPStatus.FOUND
        assert download.status_code == HTTPStatus.OK
        assert b"".join(download.streaming_content) == b"%PDF-1.4"

    def test_conteudo_some_depois_do_estorno(self, client):
        usuario = UsuarioFactory()
        curso, ebook = ProdutoFactory(), EbookFactory()
        pedido = Pedido.objects.create(usuario=usuario)
        for produto in (curso, ebook):
            PedidoItem.objects.create(
                pedido=pedido, produto=produto, preco=produto.preco
            )
        pedido.conceder_acesso()
        client.force_login(usuario)
        antes = client.get(self.url).context

        assert list(antes["cursos"]) == [curso]
        assert list(antes["ebooks"]) == [ebook]

        pedido.revogar_acesso()
        depois = client.get(self.url).context

        assert list(depois["cursos"]) == []
        assert list(depois["ebooks"]) == []

    @pytest.mark.parametrize("papel", [{"is_staff": True}, {"is_superuser": True}])
    def test_equipe_so_ve_o_que_possui(self, client, papel):
        ProdutoUsuarioFactory()
        client.force_login(UsuarioFactory(**papel))

        response = client.get(self.url)

        assert list(response.context["cursos"]) == []
        assert list(response.context["ebooks"]) == []

    def test_consultas_nao_crescem_com_o_numero_de_itens(self, client):
        usuario = UsuarioFactory()
        client.force_login(usuario)

        def consultas_com_mais_tres_itens():
            for _ in range(3):
                AulaFactory(
                    modulo__produto=ProdutoUsuarioFactory(usuario=usuario).produto
                )
                ArquivoFactory(
                    produto=ProdutoUsuarioFactory(
                        usuario=usuario, produto=EbookFactory()
                    ).produto
                )
            with CaptureQueriesContext(connection) as consultas:
                client.get(self.url)
            return len(consultas)

        client.get(self.url)  # aquece cache de configuração/sessão
        assert consultas_com_mais_tres_itens() == consultas_com_mais_tres_itens()
