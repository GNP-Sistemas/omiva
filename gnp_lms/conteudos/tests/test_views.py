from __future__ import annotations

from decimal import Decimal
from http import HTTPStatus

import pytest
from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from gnp_lms.conteudos.models import Arquivo
from gnp_lms.conteudos.models import Modulo
from gnp_lms.conteudos.models import Video
from gnp_lms.conteudos.tests.factories import ArquivoFactory
from gnp_lms.conteudos.tests.factories import AulaFactory
from gnp_lms.conteudos.tests.factories import AulaUsuarioFactory
from gnp_lms.conteudos.tests.factories import ModuloFactory
from gnp_lms.conteudos.tests.factories import ModuloUsuarioFactory
from gnp_lms.conteudos.tests.factories import VideoFactory
from gnp_lms.usuarios.tests.factories import UsuarioFactory

pytestmark = pytest.mark.django_db


class TestAulaUsuarioListarView:
    def test_anonymous_e_redirecionado_para_login(self, client):
        response = client.get(reverse("conteudos:aula_usuario_listar"))

        assert response.status_code == HTTPStatus.FOUND
        assert response.url.startswith(reverse("account_login"))

    def test_usuario_ve_apenas_suas_aulas(self, client):
        minha_posse = AulaUsuarioFactory()
        AulaUsuarioFactory()  # aula de outro usuário, não deve aparecer
        client.force_login(minha_posse.usuario)

        response = client.get(reverse("conteudos:aula_usuario_listar"))

        assert response.status_code == HTTPStatus.OK
        aulas = list(response.context["aulas"])
        assert aulas == [minha_posse.aula]

    def test_usuario_sem_nenhuma_aula_ve_lista_vazia(self, client):
        AulaUsuarioFactory()  # aula de outro usuário
        client.force_login(UsuarioFactory())

        response = client.get(reverse("conteudos:aula_usuario_listar"))

        assert response.status_code == HTTPStatus.OK
        assert list(response.context["aulas"]) == []

    def test_superuser_ve_todas_as_aulas(self, client):
        AulaUsuarioFactory()
        AulaFactory()  # aula sem nenhum dono, também deve aparecer
        client.force_login(UsuarioFactory(is_superuser=True))

        response = client.get(reverse("conteudos:aula_usuario_listar"))

        assert response.status_code == HTTPStatus.OK
        assert len(response.context["aulas"]) == 2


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


class TestModuloUsuarioListarView:
    """Também cobre a regressão: a view chegou a retornar registros
    ModuloUsuario em vez de instâncias de Modulo, quebrando o template."""

    def test_anonymous_e_redirecionado_para_login(self, client):
        response = client.get(reverse("conteudos:modulo_usuario_listar"))

        assert response.status_code == HTTPStatus.FOUND
        assert response.url.startswith(reverse("account_login"))

    def test_usuario_ve_apenas_seus_modulos_como_instancias_de_modulo(self, client):
        minha_posse = ModuloUsuarioFactory()
        ModuloUsuarioFactory()  # módulo de outro usuário, não deve aparecer
        client.force_login(minha_posse.usuario)

        response = client.get(reverse("conteudos:modulo_usuario_listar"))

        assert response.status_code == HTTPStatus.OK
        modulos = list(response.context["modulos"])
        assert modulos == [minha_posse.modulo]
        assert all(isinstance(modulo, Modulo) for modulo in modulos)
        assert minha_posse.modulo.nome.encode() in response.content

    def test_usuario_sem_nenhum_modulo_ve_lista_vazia(self, client):
        ModuloUsuarioFactory()  # módulo de outro usuário
        client.force_login(UsuarioFactory())

        response = client.get(reverse("conteudos:modulo_usuario_listar"))

        assert response.status_code == HTTPStatus.OK
        assert list(response.context["modulos"]) == []


class TestModuloDetalharView:
    """Catálogo de módulos é público; o controle de posse vale para o
    conteúdo em si (aulas/arquivos), não para a vitrine do módulo."""

    def test_visitante_anonimo_pode_ver_detalhes_do_modulo(self, client):
        modulo = ModuloFactory()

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
        modulo = ModuloFactory()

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
        modulo = ModuloFactory()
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
        modulo = ModuloFactory()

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

        listagem = client.get(reverse("conteudos:modulo_listar"))
        home = client.get(reverse("paginas:home"))

        assert list(listagem.context["modulos"]) == [a_venda]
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

    def test_modulo_ativo_de_preco_zero_aparece_sem_botao_de_comprar(self, client):
        modulo = ModuloFactory(preco=Decimal("0.00"))

        response = self._detalhar(client, modulo)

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
                "videos_remover": [video.pk],
            },
        )

        assert response.status_code == HTTPStatus.FOUND
        assert not Video.objects.filter(pk=video.pk).exists()

    def test_nao_remove_video_de_outra_aula(self, client):
        aula = AulaFactory()
        outra_aula = AulaFactory()
        video_de_outra_aula = VideoFactory(aula=outra_aula)
        client.force_login(UsuarioFactory(is_superuser=True))

        response = client.post(
            reverse("conteudos:aula_atualizar", kwargs={"pk": aula.pk}),
            data={
                "modulo": aula.modulo_id,
                "nome": aula.nome,
                "descricao": aula.descricao,
                "videos_remover": [video_de_outra_aula.pk],
            },
        )

        assert response.status_code == HTTPStatus.FOUND
        assert Video.objects.filter(pk=video_de_outra_aula.pk).exists()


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
