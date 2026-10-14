from __future__ import annotations

from decimal import Decimal
from http import HTTPStatus

import pytest
from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.urls import reverse_lazy

from gnp_lms.conteudos.models import Arquivo
from gnp_lms.conteudos.models import AulaArquivo
from gnp_lms.conteudos.models import ModuloArquivo
from gnp_lms.conteudos.models import PacoteArquivo
from gnp_lms.conteudos.models import Video
from gnp_lms.conteudos.tests.factories import ArquivoFactory
from gnp_lms.conteudos.tests.factories import ArquivoUsuarioFactory
from gnp_lms.conteudos.tests.factories import AulaFactory
from gnp_lms.conteudos.tests.factories import AulaUsuarioFactory
from gnp_lms.conteudos.tests.factories import ModuloFactory
from gnp_lms.conteudos.tests.factories import ModuloUsuarioFactory
from gnp_lms.conteudos.tests.factories import PacoteFactory
from gnp_lms.conteudos.tests.factories import VideoFactory
from gnp_lms.usuarios.tests.factories import UsuarioFactory
from gnp_lms.vendas.models import Pedido
from gnp_lms.vendas.models import PedidoItem

pytestmark = pytest.mark.django_db


class TestAulaUsuarioEstudarView:
    def test_anonymous_e_redirecionado_para_login(self, client):
        aula = AulaFactory()

        response = client.get(
            reverse("conteudos:aula_usuario_estudar", kwargs={"pk": aula.pk})
        )

        assert response.status_code == HTTPStatus.FOUND
        assert response.url.startswith(reverse("account_login"))

    def test_dono_da_aula_acessa(self, client):
        posse = AulaUsuarioFactory()
        client.force_login(posse.usuario)

        response = client.get(
            reverse("conteudos:aula_usuario_estudar", kwargs={"pk": posse.aula.pk})
        )

        assert response.status_code == HTTPStatus.OK
        assert response.context["aula"] == posse.aula

    def test_usuario_sem_posse_recebe_404(self, client):
        aula = AulaFactory()
        client.force_login(UsuarioFactory())

        response = client.get(
            reverse("conteudos:aula_usuario_estudar", kwargs={"pk": aula.pk})
        )

        assert response.status_code == HTTPStatus.NOT_FOUND

    def test_posse_de_outra_aula_nao_libera_acesso(self, client):
        posse_de_outra_aula = AulaUsuarioFactory()
        aula_sem_posse = AulaFactory()
        client.force_login(posse_de_outra_aula.usuario)

        response = client.get(
            reverse("conteudos:aula_usuario_estudar", kwargs={"pk": aula_sem_posse.pk})
        )

        assert response.status_code == HTTPStatus.NOT_FOUND

    def test_superuser_acessa_qualquer_aula(self, client):
        aula = AulaFactory()
        client.force_login(UsuarioFactory(is_superuser=True))

        response = client.get(
            reverse("conteudos:aula_usuario_estudar", kwargs={"pk": aula.pk})
        )

        assert response.status_code == HTTPStatus.OK


class TestMeusConteudosView:
    """Página única com tudo o que o usuário possui (issue #207)."""

    url = reverse_lazy("conteudos:meus_conteudos")

    def test_anonimo_e_redirecionado_para_login(self, client):
        response = client.get(self.url)

        assert response.status_code == HTTPStatus.FOUND
        assert response.url.startswith(reverse("account_login"))

    def test_usuario_sem_nada_ve_as_tres_mensagens_de_vazio(self, client):
        ModuloUsuarioFactory()
        AulaUsuarioFactory()
        ArquivoUsuarioFactory()
        client.force_login(UsuarioFactory())

        response = client.get(self.url)

        assert response.status_code == HTTPStatus.OK
        assert list(response.context["modulos"]) == []
        assert list(response.context["aulas"]) == []
        assert list(response.context["arquivos"]) == []
        conteudo = response.content.decode()
        assert "Você ainda não possui nenhum módulo." in conteudo
        assert "Você ainda não possui nenhuma aula." in conteudo
        assert "Você ainda não possui nenhum arquivo avulso." in conteudo

    def test_modulo_comprado_aparece_com_link(self, client):
        posse = ModuloUsuarioFactory()
        ModuloUsuarioFactory()  # módulo de outro usuário
        client.force_login(posse.usuario)

        response = client.get(self.url)

        assert list(response.context["modulos"]) == [posse.modulo]
        url = reverse("conteudos:modulo_detalhar", args=[posse.modulo.pk])
        assert f'href="{url}"' in response.content.decode()

    def test_aulas_aparecem_agrupadas_por_modulo(self, client):
        usuario = UsuarioFactory()
        modulo_b = ModuloFactory(nome="Zeta Grupo")
        modulo_a = ModuloFactory(nome="Alfa Grupo")
        aula_b = AulaUsuarioFactory(usuario=usuario, aula__modulo=modulo_b).aula
        aula_a2 = AulaUsuarioFactory(usuario=usuario, aula__modulo=modulo_a).aula
        aula_a1 = AulaUsuarioFactory(usuario=usuario, aula__modulo=modulo_a).aula
        AulaUsuarioFactory(aula__modulo=modulo_a)  # aula de outro usuário
        client.force_login(usuario)

        response = client.get(self.url)

        assert list(response.context["aulas"]) == [aula_a2, aula_a1, aula_b]
        conteudo = response.content.decode()
        assert conteudo.index(">Alfa Grupo</h3>") < conteudo.index(">Zeta Grupo</h3>")
        url = reverse("conteudos:aula_usuario_estudar", args=[aula_a1.pk])
        assert f'href="{url}"' in conteudo

    def test_aula_avulsa_sem_o_modulo_aparece(self, client):
        posse = AulaUsuarioFactory()
        client.force_login(posse.usuario)

        response = client.get(self.url)

        assert list(response.context["modulos"]) == []
        assert list(response.context["aulas"]) == [posse.aula]

    def test_arquivo_avulso_aparece_e_o_link_baixa(self, client):
        posse = ArquivoUsuarioFactory(arquivo__arquivo_url__data=b"%PDF-1.4")
        ArquivoUsuarioFactory()  # arquivo de outro usuário
        client.force_login(posse.usuario)

        response = client.get(self.url)

        assert list(response.context["arquivos"]) == [posse.arquivo]
        url = reverse("conteudos:arquivo_baixar", args=[posse.arquivo.pk])
        assert f'href="{url}"' in response.content.decode()
        download = client.get(url, follow=True)
        assert download.redirect_chain[0][1] == HTTPStatus.FOUND
        assert download.status_code == HTTPStatus.OK
        assert b"".join(download.streaming_content) == b"%PDF-1.4"

    def test_arquivo_de_pacote_aparece(self, client):
        usuario = UsuarioFactory()
        arquivo = ArquivoFactory()
        pacote = PacoteFactory()
        PacoteArquivo.objects.create(pacote=pacote, arquivo=arquivo)
        pedido = Pedido.objects.create(usuario=usuario)
        PedidoItem.objects.create(pedido=pedido, pacote=pacote, preco=pacote.preco)
        pedido.conceder_acesso()
        client.force_login(usuario)

        response = client.get(self.url)

        assert list(response.context["arquivos"]) == [arquivo]

    def test_material_de_aula_e_modulo_nao_entra_em_arquivos(self, client):
        posse = ModuloUsuarioFactory()
        aula = AulaFactory(modulo=posse.modulo)  # signal libera a aula ao dono
        ModuloArquivo.objects.create(modulo=posse.modulo, arquivo=ArquivoFactory())
        AulaArquivo.objects.create(aula=aula, arquivo=ArquivoFactory())
        client.force_login(posse.usuario)

        response = client.get(self.url)

        assert list(response.context["arquivos"]) == []

    def test_conteudo_some_depois_do_estorno(self, client):
        usuario = UsuarioFactory()
        modulo = ModuloFactory()
        AulaFactory(modulo=modulo)
        arquivo = ArquivoFactory()
        pedido = Pedido.objects.create(usuario=usuario)
        PedidoItem.objects.create(pedido=pedido, modulo=modulo, preco=modulo.preco)
        PedidoItem.objects.create(pedido=pedido, arquivo=arquivo, preco=arquivo.preco)
        pedido.conceder_acesso()
        client.force_login(usuario)
        antes = client.get(self.url).context

        assert list(antes["modulos"]) == [modulo]
        assert len(antes["aulas"]) == 1
        assert list(antes["arquivos"]) == [arquivo]

        pedido.revogar_acesso()
        depois = client.get(self.url).context

        assert list(depois["modulos"]) == []
        assert list(depois["aulas"]) == []
        assert list(depois["arquivos"]) == []

    @pytest.mark.parametrize("papel", [{"is_staff": True}, {"is_superuser": True}])
    def test_equipe_so_ve_o_que_possui(self, client, papel):
        ModuloUsuarioFactory()
        AulaUsuarioFactory()
        ArquivoUsuarioFactory()
        AulaFactory()
        client.force_login(UsuarioFactory(**papel))

        response = client.get(self.url)

        assert list(response.context["modulos"]) == []
        assert list(response.context["aulas"]) == []
        assert list(response.context["arquivos"]) == []

    def test_consultas_nao_crescem_com_o_numero_de_itens(self, client):
        usuario = UsuarioFactory()
        client.force_login(usuario)

        def consultas_com_mais_tres_itens():
            for _ in range(3):
                modulo = ModuloUsuarioFactory(usuario=usuario).modulo
                AulaFactory(modulo=modulo)  # signal libera a aula ao dono
                ArquivoUsuarioFactory(usuario=usuario)
            with CaptureQueriesContext(connection) as consultas:
                client.get(self.url)
            return len(consultas)

        client.get(self.url)  # aquece cache de configuração/sessão
        assert consultas_com_mais_tres_itens() == consultas_com_mais_tres_itens()

    @pytest.mark.parametrize(
        "rota_antiga",
        ["/conteudos/modulos/meus-modulos/", "/conteudos/aulas/minhas-aulas/"],
    )
    def test_rotas_antigas_redirecionam(self, client, rota_antiga):
        response = client.get(rota_antiga)

        assert response.status_code == HTTPStatus.MOVED_PERMANENTLY
        assert response.url == reverse("conteudos:meus_conteudos")


class TestModuloDetalharView:
    """Catálogo de módulos é público; o controle de posse vale para o
    conteúdo em si (aulas/arquivos), não para a vitrine do módulo."""

    def test_visitante_anonimo_pode_ver_detalhes_do_modulo(self, client):
        modulo = ModuloFactory(preco=Decimal("100.00"))

        response = client.get(
            reverse("conteudos:modulo_detalhar", kwargs={"pk": modulo.pk})
        )

        assert response.status_code == HTTPStatus.OK

    def test_aulas_do_usuario_aparecem_apenas_para_dono(self, client):
        posse = AulaUsuarioFactory()
        modulo = posse.aula.modulo
        client.force_login(posse.usuario)

        response = client.get(
            reverse("conteudos:modulo_detalhar", kwargs={"pk": modulo.pk})
        )

        assert response.status_code == HTTPStatus.OK
        assert list(response.context["aulas_do_usuario"]) == [posse.aula]

    def test_aulas_do_usuario_vazio_para_anonimo(self, client):
        modulo = ModuloFactory(preco=Decimal("100.00"))

        response = client.get(
            reverse("conteudos:modulo_detalhar", kwargs={"pk": modulo.pk})
        )

        assert response.status_code == HTTPStatus.OK
        assert "aulas_do_usuario" not in response.context

    def test_dono_do_modulo_ve_botao_de_acessar_em_vez_de_comprar(self, client):
        posse = ModuloUsuarioFactory()
        client.force_login(posse.usuario)

        response = client.get(
            reverse("conteudos:modulo_detalhar", kwargs={"pk": posse.modulo.pk})
        )

        assert response.status_code == HTTPStatus.OK
        assert response.context["possui_modulo"] is True
        assert "Adicionar ao carrinho".encode() not in response.content

    def test_usuario_sem_posse_ve_botao_de_comprar(self, client):
        modulo = ModuloFactory(preco=Decimal("100.00"))
        client.force_login(UsuarioFactory())

        response = client.get(
            reverse("conteudos:modulo_detalhar", kwargs={"pk": modulo.pk})
        )

        assert response.status_code == HTTPStatus.OK
        assert response.context["possui_modulo"] is False
        assert "Adicionar ao carrinho".encode() in response.content
        assert "Acessar módulo".encode() not in response.content

    def test_superuser_ve_botao_de_acessar_mesmo_sem_registro_de_posse(self, client):
        modulo = ModuloFactory()
        client.force_login(UsuarioFactory(is_superuser=True))

        response = client.get(
            reverse("conteudos:modulo_detalhar", kwargs={"pk": modulo.pk})
        )

        assert response.status_code == HTTPStatus.OK
        assert response.context["possui_modulo"] is True

    def test_anonimo_nao_recebe_possui_modulo_no_contexto(self, client):
        modulo = ModuloFactory(preco=Decimal("100.00"))

        response = client.get(
            reverse("conteudos:modulo_detalhar", kwargs={"pk": modulo.pk})
        )

        assert response.status_code == HTTPStatus.OK
        assert "possui_modulo" not in response.context
        assert "Adicionar ao carrinho".encode() in response.content

    def test_materiais_aparecem_sem_link_de_download_para_quem_nao_possui(
        self,
        client,
    ):
        modulo = ModuloFactory(preco=Decimal("100.00"))
        arquivo = ArquivoFactory()
        modulo.arquivos.add(arquivo)

        response = client.get(
            reverse("conteudos:modulo_detalhar", kwargs={"pk": modulo.pk})
        )

        assert response.status_code == HTTPStatus.OK
        assert arquivo.nome.encode() in response.content
        assert (
            reverse("conteudos:arquivo_baixar", args=[arquivo.pk]).encode()
            not in response.content
        )

    def test_materiais_tem_link_de_download_para_dono_do_modulo(self, client):
        posse = ModuloUsuarioFactory()
        arquivo = ArquivoFactory()
        posse.modulo.arquivos.add(arquivo)
        client.force_login(posse.usuario)

        response = client.get(
            reverse("conteudos:modulo_detalhar", kwargs={"pk": posse.modulo.pk})
        )

        assert response.status_code == HTTPStatus.OK
        assert (
            reverse("conteudos:arquivo_baixar", args=[arquivo.pk]).encode()
            in response.content
        )

    def test_sem_materiais_mostra_mensagem_vazia(self, client):
        modulo = ModuloFactory(preco=Decimal("100.00"))

        response = client.get(
            reverse("conteudos:modulo_detalhar", kwargs={"pk": modulo.pk})
        )

        assert response.status_code == HTTPStatus.OK
        assert (
            "Nenhum material cadastrado para este módulo ainda.".encode()
            in response.content
        )


class TestModuloForaDeVenda:
    """Issue #198: módulo inativo (rascunho ou retirado de venda) some da
    vitrine e só staff e quem já o possui veem a página dele; sem estar à
    venda, ninguém vê o botão de comprar."""

    @staticmethod
    def _detalhar(client, modulo):
        return client.get(
            reverse("conteudos:modulo_detalhar", kwargs={"pk": modulo.pk})
        )

    def test_listagem_e_home_mostram_so_modulos_a_venda(self, client):
        a_venda = ModuloFactory(preco=Decimal("100.00"), em_alta=True)
        ModuloFactory(preco=Decimal("100.00"), em_alta=True, ativo=False)
        ModuloFactory(preco=Decimal("0.00"), em_alta=True)

        listagem = client.get(reverse("paginas:catalogo"), {"tipo": "modulo"})
        home = client.get(reverse("paginas:home"))

        assert list(listagem.context["produtos"]) == [a_venda]
        assert list(home.context["modulos_em_alta"]) == [a_venda]

    def test_anonimo_recebe_404_em_modulo_inativo(self, client):
        modulo = ModuloFactory(preco=Decimal("100.00"), ativo=False)

        assert self._detalhar(client, modulo).status_code == HTTPStatus.NOT_FOUND

    def test_usuario_sem_posse_recebe_404_em_modulo_inativo(self, client):
        modulo = ModuloFactory(preco=Decimal("100.00"), ativo=False)
        client.force_login(UsuarioFactory())

        assert self._detalhar(client, modulo).status_code == HTTPStatus.NOT_FOUND

    def test_dono_ve_modulo_inativo(self, client):
        posse = ModuloUsuarioFactory(modulo__ativo=False)
        client.force_login(posse.usuario)

        response = self._detalhar(client, posse.modulo)

        assert response.status_code == HTTPStatus.OK
        assert response.context["possui_modulo"] is True

    def test_staff_com_permissao_ve_modulo_inativo_sem_botao_de_comprar(self, client):
        modulo = ModuloFactory(preco=Decimal("100.00"), ativo=False)
        staff = UsuarioFactory(is_staff=True)
        staff.user_permissions.add(
            Permission.objects.get(
                codename="view_modulo", content_type__app_label="conteudos"
            )
        )
        client.force_login(staff)

        response = self._detalhar(client, modulo)

        assert response.status_code == HTTPStatus.OK
        assert "Adicionar ao carrinho".encode() not in response.content
        assert "Este módulo não está à venda no momento.".encode() in (response.content)

    def test_modulo_ativo_de_preco_zero_da_404_para_quem_nao_e_dono(self, client):
        """Issue #250: preço 0 também é fora de venda, não só o inativo."""
        modulo = ModuloFactory(preco=Decimal("0.00"))

        assert self._detalhar(client, modulo).status_code == HTTPStatus.NOT_FOUND
        client.force_login(UsuarioFactory())
        assert self._detalhar(client, modulo).status_code == HTTPStatus.NOT_FOUND

    def test_modulo_ativo_de_preco_zero_aparece_para_dono_sem_botao_de_comprar(
        self, client
    ):
        posse = ModuloUsuarioFactory(modulo__preco=Decimal("0.00"))
        client.force_login(posse.usuario)

        response = self._detalhar(client, posse.modulo)

        assert response.status_code == HTTPStatus.OK
        assert "Adicionar ao carrinho".encode() not in response.content

    def test_formulario_desativa_o_modulo(self, client):
        modulo = ModuloFactory(preco=Decimal("100.00"))
        client.force_login(UsuarioFactory(is_superuser=True))

        client.post(
            reverse("conteudos:modulo_atualizar", kwargs={"pk": modulo.pk}),
            data={"nome": modulo.nome, "descricao": modulo.descricao, "preco": "10.00"},
        )

        modulo.refresh_from_db()
        assert modulo.ativo is False


class TestModuloRedirecionaParaListagemAdmin:
    def test_criar(self, client):
        client.force_login(UsuarioFactory(is_superuser=True))

        response = client.post(
            reverse("conteudos:modulo_criar"),
            data={"nome": "Novo módulo", "descricao": "Descrição", "preco": "10.00"},
        )

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse("conteudos:modulo_listar_admin")

    def test_atualizar(self, client):
        modulo = ModuloFactory()
        client.force_login(UsuarioFactory(is_superuser=True))

        response = client.post(
            reverse("conteudos:modulo_atualizar", kwargs={"pk": modulo.pk}),
            data={"nome": modulo.nome, "descricao": modulo.descricao, "preco": "10.00"},
        )

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse("conteudos:modulo_listar_admin")

    def test_excluir(self, client):
        modulo = ModuloFactory()
        client.force_login(UsuarioFactory(is_superuser=True))

        response = client.post(
            reverse("conteudos:modulo_excluir", kwargs={"pk": modulo.pk}),
        )

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse("conteudos:modulo_listar_admin")


class TestModuloAtualizarView:
    def test_upload_de_arquivos_cria_moduloarquivo(self, client):
        modulo = ModuloFactory()
        client.force_login(UsuarioFactory(is_superuser=True))
        arquivo = SimpleUploadedFile(
            "material.pdf",
            b"conteudo",
            content_type="application/pdf",
        )

        response = client.post(
            reverse("conteudos:modulo_atualizar", kwargs={"pk": modulo.pk}),
            data={
                "nome": modulo.nome,
                "descricao": modulo.descricao,
                "preco": modulo.preco,
                "arquivos": [arquivo],
            },
        )

        assert response.status_code == HTTPStatus.FOUND
        assert modulo.arquivos.count() == 1
        assert modulo.arquivos.first().nome == "material.pdf"

    def test_dois_uploads_sequenciais_nao_colidem_no_slug(self, client):
        modulo = ModuloFactory()
        client.force_login(UsuarioFactory(is_superuser=True))

        for _ in range(2):
            arquivo = SimpleUploadedFile(
                "material.pdf",
                b"conteudo",
                content_type="application/pdf",
            )
            response = client.post(
                reverse("conteudos:modulo_atualizar", kwargs={"pk": modulo.pk}),
                data={
                    "nome": modulo.nome,
                    "descricao": modulo.descricao,
                    "preco": modulo.preco,
                    "arquivos": [arquivo],
                },
            )
            assert response.status_code == HTTPStatus.FOUND

        assert modulo.arquivos.count() == 2
        slugs = list(modulo.arquivos.values_list("slug", flat=True))
        assert all(slugs)
        assert len(set(slugs)) == 2

    def test_marcar_arquivo_para_remover_apaga_arquivo_e_vinculo(self, client):
        modulo = ModuloFactory()
        arquivo = ArquivoFactory()
        modulo.arquivos.add(arquivo)
        client.force_login(UsuarioFactory(is_superuser=True))

        response = client.post(
            reverse("conteudos:modulo_atualizar", kwargs={"pk": modulo.pk}),
            data={
                "nome": modulo.nome,
                "descricao": modulo.descricao,
                "preco": modulo.preco,
                "arquivos_remover": [arquivo.pk],
            },
        )

        assert response.status_code == HTTPStatus.FOUND
        assert not Arquivo.objects.filter(pk=arquivo.pk).exists()
        assert modulo.arquivos.count() == 0

    def test_nao_remove_arquivo_de_outro_modulo(self, client):
        modulo = ModuloFactory()
        outro_modulo = ModuloFactory()
        arquivo_de_outro_modulo = ArquivoFactory()
        outro_modulo.arquivos.add(arquivo_de_outro_modulo)
        client.force_login(UsuarioFactory(is_superuser=True))

        response = client.post(
            reverse("conteudos:modulo_atualizar", kwargs={"pk": modulo.pk}),
            data={
                "nome": modulo.nome,
                "descricao": modulo.descricao,
                "preco": modulo.preco,
                "arquivos_remover": [arquivo_de_outro_modulo.pk],
            },
        )

        assert response.status_code == HTTPStatus.FOUND
        assert Arquivo.objects.filter(pk=arquivo_de_outro_modulo.pk).exists()


class TestAulaUpdateView:
    def test_post_trocando_o_modulo_e_ignorado(self, client):
        """Issue #202: o acesso à aula vem do módulo; trocá-lo deixaria os
        compradores do módulo antigo com acesso e os do novo sem. O módulo
        enviado é ignorado e o resto da edição é salvo."""
        aula = AulaFactory()
        modulo_original = aula.modulo
        dono_do_original = AulaUsuarioFactory(aula=aula).usuario
        outro_modulo = ModuloFactory()
        client.force_login(UsuarioFactory(is_superuser=True))

        response = client.post(
            reverse("conteudos:aula_atualizar", kwargs={"pk": aula.pk}),
            data={
                "modulo": outro_modulo.pk,
                "nome": "Nome novo",
                "descricao": aula.descricao,
            },
        )

        assert response.status_code == HTTPStatus.FOUND
        aula.refresh_from_db()
        assert aula.modulo == modulo_original
        assert aula.nome == "Nome novo"
        assert aula.aulas_usuarios.filter(usuario=dono_do_original).exists()

    def test_campo_modulo_aparece_desabilitado_na_edicao(self, client):
        aula = AulaFactory()
        client.force_login(UsuarioFactory(is_superuser=True))

        response = client.get(
            reverse("conteudos:aula_atualizar", kwargs={"pk": aula.pk})
        )

        assert response.context["form"].fields["modulo"].disabled
        assert "não pode ser trocado" in response.content.decode()

    def test_dois_uploads_sequenciais_nao_colidem_no_slug(self, client):
        aula = AulaFactory()
        client.force_login(UsuarioFactory(is_superuser=True))

        for _ in range(2):
            arquivo = SimpleUploadedFile(
                "material.pdf",
                b"conteudo",
                content_type="application/pdf",
            )
            response = client.post(
                reverse("conteudos:aula_atualizar", kwargs={"pk": aula.pk}),
                data={
                    "modulo": aula.modulo_id,
                    "nome": aula.nome,
                    "descricao": aula.descricao,
                    "arquivos": [arquivo],
                },
            )
            assert response.status_code == HTTPStatus.FOUND

        assert aula.arquivos.count() == 2
        slugs = list(aula.arquivos.values_list("slug", flat=True))
        assert all(slugs)
        assert len(set(slugs)) == 2

    def test_marcar_arquivo_para_remover_apaga_arquivo_e_vinculo(self, client):
        aula = AulaFactory()
        arquivo = ArquivoFactory()
        aula.arquivos.add(arquivo)
        client.force_login(UsuarioFactory(is_superuser=True))

        response = client.post(
            reverse("conteudos:aula_atualizar", kwargs={"pk": aula.pk}),
            data={
                "modulo": aula.modulo_id,
                "nome": aula.nome,
                "descricao": aula.descricao,
                "arquivos_remover": [arquivo.pk],
            },
        )

        assert response.status_code == HTTPStatus.FOUND
        assert not Arquivo.objects.filter(pk=arquivo.pk).exists()
        assert aula.arquivos.count() == 0

    def test_nao_remove_arquivo_de_outra_aula(self, client):
        aula = AulaFactory()
        outra_aula = AulaFactory()
        arquivo_de_outra_aula = ArquivoFactory()
        outra_aula.arquivos.add(arquivo_de_outra_aula)
        client.force_login(UsuarioFactory(is_superuser=True))

        response = client.post(
            reverse("conteudos:aula_atualizar", kwargs={"pk": aula.pk}),
            data={
                "modulo": aula.modulo_id,
                "nome": aula.nome,
                "descricao": aula.descricao,
                "arquivos_remover": [arquivo_de_outra_aula.pk],
            },
        )

        assert response.status_code == HTTPStatus.FOUND
        assert Arquivo.objects.filter(pk=arquivo_de_outra_aula.pk).exists()

    def test_marcar_video_para_remover_apaga_video(self, client):
        aula = AulaFactory()
        video = VideoFactory(aula=aula)
        client.force_login(UsuarioFactory(is_superuser=True))

        response = client.post(
            reverse("conteudos:aula_atualizar", kwargs={"pk": aula.pk}),
            data={
                "modulo": aula.modulo_id,
                "nome": aula.nome,
                "descricao": aula.descricao,
                "video_remover": "1",
            },
        )

        assert response.status_code == HTTPStatus.FOUND
        assert not Video.objects.filter(pk=video.pk).exists()

    def test_sem_marcar_remover_mantem_video(self, client):
        aula = AulaFactory()
        video = VideoFactory(aula=aula)
        client.force_login(UsuarioFactory(is_superuser=True))

        response = client.post(
            reverse("conteudos:aula_atualizar", kwargs={"pk": aula.pk}),
            data={
                "modulo": aula.modulo_id,
                "nome": aula.nome,
                "descricao": aula.descricao,
            },
        )

        assert response.status_code == HTTPStatus.FOUND
        assert Video.objects.filter(pk=video.pk).exists()


class TestArquivoListarAdminView:
    def test_anonimo_e_redirecionado_para_login(self, client):
        response = client.get(reverse("conteudos:arquivo_listar_admin"))

        assert response.status_code == HTTPStatus.FOUND
        assert response.url.startswith(reverse("account_login"))

    def test_usuario_sem_permissao_recebe_403(self, client):
        client.force_login(UsuarioFactory())

        response = client.get(reverse("conteudos:arquivo_listar_admin"))

        assert response.status_code == HTTPStatus.FORBIDDEN

    def test_superuser_ve_todos_os_arquivos(self, client):
        ArquivoFactory.create_batch(2)
        client.force_login(UsuarioFactory(is_superuser=True))

        response = client.get(reverse("conteudos:arquivo_listar_admin"))

        assert response.status_code == HTTPStatus.OK
        assert len(response.context["arquivos"]) == 2


class TestArquivoCriarView:
    def test_cria_arquivo_e_vincula_modulos_e_aulas(self, client):
        modulo = ModuloFactory()
        aula = AulaFactory()
        client.force_login(UsuarioFactory(is_superuser=True))
        arquivo_upload = SimpleUploadedFile(
            "material.pdf",
            b"conteudo",
            content_type="application/pdf",
        )

        response = client.post(
            reverse("conteudos:arquivo_criar"),
            data={
                "nome": "Material novo",
                "arquivo_url": arquivo_upload,
                "preco": "10.00",
                "disponivel_avulso": True,
                "modulos": [modulo.pk],
                "aulas": [aula.pk],
            },
        )

        assert response.status_code == HTTPStatus.FOUND
        arquivo_criado = Arquivo.objects.get(nome="Material novo")
        assert arquivo_criado.disponivel_avulso is True
        assert list(arquivo_criado.modulos.all()) == [modulo]
        assert list(arquivo_criado.aulas.all()) == [aula]


class TestArquivoAtualizarView:
    def test_atualiza_dados_do_arquivo(self, client):
        arquivo = ArquivoFactory(preco=10, disponivel_avulso=False)
        client.force_login(UsuarioFactory(is_superuser=True))

        response = client.post(
            reverse("conteudos:arquivo_atualizar", kwargs={"pk": arquivo.pk}),
            data={
                "nome": arquivo.nome,
                "preco": "25.00",
                "disponivel_avulso": True,
            },
        )

        assert response.status_code == HTTPStatus.FOUND
        arquivo.refresh_from_db()
        assert arquivo.preco == Decimal("25.00")
        assert arquivo.disponivel_avulso is True

    def test_atualizar_vinculos_substitui_modulos_e_aulas_anteriores(self, client):
        arquivo = ArquivoFactory()
        modulo_antigo = ModuloFactory()
        modulo_antigo.arquivos.add(arquivo)
        modulo_novo = ModuloFactory()
        client.force_login(UsuarioFactory(is_superuser=True))

        response = client.post(
            reverse("conteudos:arquivo_atualizar", kwargs={"pk": arquivo.pk}),
            data={
                "nome": arquivo.nome,
                "preco": arquivo.preco,
                "modulos": [modulo_novo.pk],
            },
        )

        assert response.status_code == HTTPStatus.FOUND
        assert list(arquivo.modulos.all()) == [modulo_novo]


class TestArquivoExcluirView:
    def test_exclui_arquivo_e_remove_arquivo_do_storage(self, client):
        arquivo = ArquivoFactory()
        client.force_login(UsuarioFactory(is_superuser=True))

        response = client.post(
            reverse("conteudos:arquivo_excluir", kwargs={"pk": arquivo.pk})
        )

        assert response.status_code == HTTPStatus.FOUND
        assert not Arquivo.objects.filter(pk=arquivo.pk).exists()
