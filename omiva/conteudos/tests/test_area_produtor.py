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
from omiva.conteudos.models import Arquivo
from omiva.conteudos.models import Aula
from omiva.conteudos.models import Envio
from omiva.conteudos.models import Modulo
from omiva.conteudos.models import Produto
from omiva.conteudos.models import Video
from omiva.conteudos.storage import caminho_local
from omiva.conteudos.tests.factories import ArquivoFactory
from omiva.conteudos.tests.factories import AulaFactory
from omiva.conteudos.tests.factories import EbookFactory
from omiva.conteudos.tests.factories import ModuloFactory
from omiva.conteudos.tests.factories import ProdutoFactory
from omiva.conteudos.tests.factories import ProdutoUsuarioFactory
from omiva.conteudos.tests.factories import VideoFactory
from omiva.core.models import ConfiguracaoConteudos
from omiva.usuarios.tests.factories import ProdutorFactory
from omiva.usuarios.tests.factories import UsuarioFactory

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


class TestAcesso:
    def test_anonimo_vai_para_o_login(self, client):
        response = client.get(reverse("produtor:produtos"))

        assert response.status_code == HTTPStatus.FOUND
        assert response.url.startswith(reverse("account_login"))

    def test_quem_nao_e_produtor_vai_para_quero_vender(self, client):
        client.force_login(UsuarioFactory())

        response = client.get(reverse("produtor:produtos"))

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse("meu_perfil_vender")

    def test_lista_so_os_produtos_do_produtor(self, client, produtor):
        meu = ProdutoFactory(produtor=produtor)
        ProdutoFactory()

        response = client.get(reverse("produtor:produtos"))

        assert list(response.context["produtos"]) == [meu]
        assert 'aria-current="page"' in response.content.decode()

    @pytest.mark.parametrize(
        ("rota", "metodo"),
        [
            ("produtor:produto", "get"),
            ("produtor:produto_editar", "get"),
            ("produtor:produto_editar", "post"),
            ("produtor:produto_publicar", "post"),
            ("produtor:produto_despublicar", "post"),
            ("produtor:produto_excluir", "post"),
            ("produtor:modulo_criar", "get"),
            ("produtor:arquivo_criar", "get"),
        ],
    )
    def test_produto_de_outro_produtor_da_404(self, client, produtor, rota, metodo):
        alheio = ProdutoFactory()

        response = getattr(client, metodo)(reverse(rota, args=[alheio.pk]))

        assert response.status_code == HTTPStatus.NOT_FOUND
        assert Produto.objects.filter(pk=alheio.pk, publicado=True).exists()

    @pytest.mark.parametrize(
        "rota",
        [
            "produtor:modulo_editar",
            "produtor:modulo_excluir",
            "produtor:modulo_mover",
            "produtor:aula_criar",
        ],
    )
    def test_modulo_de_outro_produtor_da_404(self, client, produtor, rota):
        alheio = ModuloFactory()

        response = client.post(reverse(rota, args=[alheio.pk]))

        assert response.status_code == HTTPStatus.NOT_FOUND
        assert Modulo.objects.filter(pk=alheio.pk).exists()

    @pytest.mark.parametrize(
        "rota",
        [
            "produtor:aula_editar",
            "produtor:aula_excluir",
            "produtor:aula_mover",
            "produtor:video_reprocessar",
        ],
    )
    def test_aula_de_outro_produtor_da_404(self, client, produtor, rota):
        alheia = AulaFactory()

        response = client.post(reverse(rota, args=[alheia.pk]))

        assert response.status_code == HTTPStatus.NOT_FOUND
        assert Aula.objects.filter(pk=alheia.pk).exists()

    @pytest.mark.parametrize(
        "rota", ["produtor:arquivo_editar", "produtor:arquivo_excluir"]
    )
    def test_arquivo_de_outro_produtor_da_404(self, client, produtor, rota):
        alheio = ArquivoFactory()

        response = client.post(reverse(rota, args=[alheio.pk]))

        assert response.status_code == HTTPStatus.NOT_FOUND
        assert Arquivo.objects.filter(pk=alheio.pk).exists()


class TestProduto:
    def _dados(self, **overrides):
        dados = {
            "tipo": "curso",
            "nome": "Curso de Python",
            "descricao": "Do zero ao avançado.",
            "preco": "49.90",
            "parcelas_sem_juros": 1,
            "garantia_dias": 7,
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

    def test_parcelas_sem_juros_ate_o_maximo_do_gateway(self, client, curso):
        response = client.get(reverse("produtor:produto_editar", args=[curso.pk]))

        campo = response.context["form"].fields["parcelas_sem_juros"]
        assert [valor for valor, _rotulo in campo.choices] == list(range(1, 13))

        client.post(
            reverse("produtor:produto_editar", args=[curso.pk]),
            self._dados(parcelas_sem_juros=3),
        )
        curso.refresh_from_db()
        assert curso.parcelas_sem_juros == 3  # noqa: PLR2004

    def test_parcelas_sem_juros_acima_do_maximo_e_recusado(self, client, curso):
        response = client.post(
            reverse("produtor:produto_editar", args=[curso.pk]),
            self._dados(parcelas_sem_juros=13),
        )

        assert "parcelas_sem_juros" in response.context["form"].errors

    def test_garantia_e_escolhida_entre_7_15_e_30_dias(self, client, curso):
        response = client.get(reverse("produtor:produto_editar", args=[curso.pk]))

        campo = response.context["form"].fields["garantia_dias"]
        assert [valor for valor, _rotulo in campo.choices] == [7, 15, 30]

        client.post(
            reverse("produtor:produto_editar", args=[curso.pk]),
            self._dados(garantia_dias=30),
        )
        curso.refresh_from_db()
        assert curso.garantia_dias == 30  # noqa: PLR2004

    @pytest.mark.parametrize("dias", [6, 10, 31])
    def test_garantia_fora_das_opcoes_e_recusada(self, client, curso, dias):
        response = client.post(
            reverse("produtor:produto_editar", args=[curso.pk]),
            self._dados(garantia_dias=dias),
        )

        assert "garantia_dias" in response.context["form"].errors
        curso.refresh_from_db()
        assert curso.garantia_dias == 7  # noqa: PLR2004

    def test_editar_mostra_quanto_recebe_sem_juros(self, client, curso):
        curso.preco = Decimal("100.00")
        curso.save()

        response = client.get(reverse("produtor:produto_editar", args=[curso.pk]))

        simulacao = response.context["simulacao_sem_juros"]
        assert [s.parcelas for s in simulacao] == list(range(2, 13))
        assert simulacao[-1].produtor == Decimal("67.63")
        assert simulacao[-1].custo == Decimal("20.48")
        assert "R$ 67,63" in response.content.decode()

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


class TestModulosEAulas:
    def test_criar_modulo_vai_para_o_fim(self, client, curso):
        ModuloFactory(produto=curso, ordem=4)

        response = client.post(
            reverse("produtor:modulo_criar", args=[curso.pk]), {"nome": "Avançado"}
        )

        novo = Modulo.objects.get(nome="Avançado")
        assert response.status_code == HTTPStatus.FOUND
        assert novo.ordem == 5
        assert _mensagens(response) == [("success", 'Módulo "Avançado" criado.')]

    def test_ebook_nao_tem_modulo(self, client, produtor):
        ebook = EbookFactory(produtor=produtor)

        response = client.get(reverse("produtor:modulo_criar", args=[ebook.pk]))

        assert response.status_code == HTTPStatus.NOT_FOUND

    def test_mover_modulo_troca_com_o_vizinho(self, client, curso):
        primeiro = ModuloFactory(produto=curso, ordem=0)
        segundo = ModuloFactory(produto=curso, ordem=0)

        response = client.post(
            reverse("produtor:modulo_mover", args=[segundo.pk]), {"direcao": "subir"}
        )

        assert list(curso.modulos.all()) == [segundo, primeiro]
        assert _mensagens(response)[0][0] == "success"

    def test_primeiro_nao_sobe(self, client, curso):
        primeiro = ModuloFactory(produto=curso)
        ModuloFactory(produto=curso)

        response = client.post(
            reverse("produtor:modulo_mover", args=[primeiro.pk]), {"direcao": "subir"}
        )

        assert curso.modulos.first() == primeiro
        assert _mensagens(response)[0][0] == "info"

    def test_mover_aula_dentro_do_modulo(self, client, curso):
        modulo = ModuloFactory(produto=curso)
        aula_a = AulaFactory(modulo=modulo, ordem=0)
        aula_b = AulaFactory(modulo=modulo, ordem=1)

        client.post(
            reverse("produtor:aula_mover", args=[aula_a.pk]), {"direcao": "descer"}
        )

        assert list(Aula.objects.filter(modulo=modulo)) == [aula_b, aula_a]

    def test_criar_aula_com_video_gera_o_hls(self, client, produtor, curso):
        modulo = ModuloFactory(produto=curso)
        envio = _envio(produtor.usuario, "Introdução.mp4", b"video")

        with mock.patch("omiva.conteudos.tasks.gerar_hls_video.delay") as gerar:
            with mock.patch("django.db.transaction.on_commit", lambda f: f()):
                response = client.post(
                    reverse("produtor:aula_criar", args=[modulo.pk]),
                    {
                        "modulo": modulo.pk,
                        "nome": "Introdução",
                        "descricao": "Primeira aula.",
                        "video_envio": str(envio.pk),
                    },
                )

        aula = Aula.objects.get()
        video = aula.video
        assert response.status_code == HTTPStatus.FOUND
        assert video.nome == "Introdução.mp4"
        assert video.status_hls == Video.StatusHLS.PENDENTE
        assert caminho_local(video.video_url.name).read_bytes() == b"video"
        assert video.video_url.name.startswith("videos/")
        assert not Envio.objects.exists()
        gerar.assert_called_once_with(video.pk)
        assert _mensagens(response) == [("success", 'Aula "Introdução" criada.')]

    def test_trocar_video_substitui_o_anterior(self, client, produtor, curso):
        aula = AulaFactory(modulo=ModuloFactory(produto=curso))
        video = VideoFactory(aula=aula)
        antigo = video.video_url.name
        Video.objects.filter(pk=video.pk).update(status_hls=Video.StatusHLS.PRONTO)
        envio = _envio(produtor.usuario, "nova.mp4", b"novo")

        with mock.patch("omiva.conteudos.tasks.gerar_hls_video.delay") as gerar:
            with mock.patch("django.db.transaction.on_commit", lambda f: f()):
                client.post(
                    reverse("produtor:aula_editar", args=[aula.pk]),
                    {
                        "modulo": aula.modulo.pk,
                        "nome": aula.nome,
                        "descricao": aula.descricao,
                        "video_envio": str(envio.pk),
                    },
                )

        video.refresh_from_db()
        assert video.video_url.name != antigo
        assert video.status_hls == Video.StatusHLS.PENDENTE
        assert not caminho_local(antigo).exists()
        gerar.assert_called_once_with(video.pk)

    def test_remover_video(self, client, curso):
        aula = AulaFactory(modulo=ModuloFactory(produto=curso))
        VideoFactory(aula=aula)

        client.post(
            reverse("produtor:aula_editar", args=[aula.pk]),
            {
                "modulo": aula.modulo.pk,
                "nome": aula.nome,
                "descricao": aula.descricao,
                "remover_video": "on",
            },
        )

        assert not Video.objects.exists()

    def test_envio_de_outro_usuario_nao_vira_video(self, client, curso):
        modulo = ModuloFactory(produto=curso)
        envio = _envio(UsuarioFactory(), "alheio.mp4")

        response = client.post(
            reverse("produtor:aula_criar", args=[modulo.pk]),
            {
                "modulo": modulo.pk,
                "nome": "Aula",
                "descricao": "x",
                "video_envio": str(envio.pk),
            },
        )

        assert response.status_code == HTTPStatus.OK
        assert "video_envio" in response.context["form"].errors
        assert not Aula.objects.exists()
        assert Envio.objects.filter(pk=envio.pk).exists()

    def test_aula_muda_de_modulo_so_no_mesmo_curso(self, client, curso):
        aula = AulaFactory(modulo=ModuloFactory(produto=curso))
        destino = ModuloFactory(produto=curso)
        AulaFactory(modulo=destino, ordem=7)
        de_outro_curso = ModuloFactory()

        recusado = client.post(
            reverse("produtor:aula_editar", args=[aula.pk]),
            {"modulo": de_outro_curso.pk, "nome": aula.nome, "descricao": "x"},
        )
        aceito = client.post(
            reverse("produtor:aula_editar", args=[aula.pk]),
            {"modulo": destino.pk, "nome": aula.nome, "descricao": "x"},
        )

        aula.refresh_from_db()
        assert "modulo" in recusado.context["form"].errors
        assert aceito.status_code == HTTPStatus.FOUND
        assert aula.modulo == destino
        assert aula.ordem == 8

    def test_reprocessar_so_video_com_erro(self, client, curso):
        aula = AulaFactory(modulo=ModuloFactory(produto=curso))
        video = VideoFactory(aula=aula)
        Video.objects.filter(pk=video.pk).update(status_hls=Video.StatusHLS.ERRO)

        with mock.patch(
            "omiva.conteudos.views_produtor.gerar_hls_video.delay"
        ) as gerar:
            response = client.post(
                reverse("produtor:video_reprocessar", args=[aula.pk])
            )
            de_novo = client.post(reverse("produtor:video_reprocessar", args=[aula.pk]))

        video.refresh_from_db()
        assert video.status_hls == Video.StatusHLS.PENDENTE
        gerar.assert_called_once_with(video.pk)
        assert _mensagens(response)[0][0] == "success"
        assert _mensagens(de_novo)[-1][0] == "info"

    def test_excluir_modulo_apaga_as_aulas(self, client, curso):
        modulo = ModuloFactory(produto=curso)
        AulaFactory(modulo=modulo)

        response = client.post(reverse("produtor:modulo_excluir", args=[modulo.pk]))

        assert not Aula.objects.exists()
        assert response.url == reverse("produtor:produto", args=[curso.pk])
        assert _mensagens(response)[0][0] == "success"

    def test_excluir_aula(self, client, curso):
        aula = AulaFactory(modulo=ModuloFactory(produto=curso))

        response = client.post(reverse("produtor:aula_excluir", args=[aula.pk]))

        assert not Aula.objects.exists()
        assert _mensagens(response) == [("success", f'Aula "{aula.nome}" excluída.')]


class TestArquivos:
    def test_enviar_arquivo_do_ebook(self, client, produtor):
        ebook = EbookFactory(produtor=produtor)
        envio = _envio(produtor.usuario, "apostila.pdf", b"%PDF")

        response = client.post(
            reverse("produtor:arquivo_criar", args=[ebook.pk]),
            {"nome": "Apostila", "arquivo_envio": str(envio.pk)},
        )

        arquivo = Arquivo.objects.get()
        assert response.status_code == HTTPStatus.FOUND
        assert arquivo.produto == ebook
        assert arquivo.nome_download == "Apostila.pdf"
        assert caminho_local(arquivo.arquivo_url.name).read_bytes() == b"%PDF"
        assert _mensagens(response) == [("success", 'Arquivo "Apostila" enviado.')]

    def test_arquivo_novo_exige_o_envio(self, client, produtor):
        ebook = EbookFactory(produtor=produtor)

        response = client.post(
            reverse("produtor:arquivo_criar", args=[ebook.pk]), {"nome": "Apostila"}
        )

        assert "arquivo_envio" in response.context["form"].errors
        assert _mensagens(response) == [ERRO_FORM]

    def test_material_de_aula_so_de_aula_do_mesmo_curso(self, client, produtor, curso):
        aula = AulaFactory(modulo=ModuloFactory(produto=curso))
        alheia = AulaFactory()
        envio = _envio(produtor.usuario, "slides.pdf")

        recusado = client.post(
            reverse("produtor:arquivo_criar", args=[curso.pk]),
            {"nome": "Slides", "aula": alheia.pk, "arquivo_envio": str(envio.pk)},
        )
        aceito = client.post(
            reverse("produtor:arquivo_criar", args=[curso.pk]),
            {"nome": "Slides", "aula": aula.pk, "arquivo_envio": str(envio.pk)},
        )

        assert "aula" in recusado.context["form"].errors
        assert aceito.status_code == HTTPStatus.FOUND
        assert Arquivo.objects.get().aula == aula

    def test_editar_sem_envio_mantem_o_arquivo(self, client, produtor):
        arquivo = ArquivoFactory(produto=EbookFactory(produtor=produtor))
        nome_no_disco = arquivo.arquivo_url.name

        response = client.post(
            reverse("produtor:arquivo_editar", args=[arquivo.pk]), {"nome": "Novo"}
        )

        arquivo.refresh_from_db()
        assert response.status_code == HTTPStatus.FOUND
        assert arquivo.nome == "Novo"
        assert arquivo.arquivo_url.name == nome_no_disco

    def test_trocar_arquivo_apaga_o_antigo(self, client, produtor):
        arquivo = ArquivoFactory(produto=EbookFactory(produtor=produtor))
        antigo = caminho_local(arquivo.arquivo_url.name)
        envio = _envio(produtor.usuario, "v2.pdf", b"v2")

        with mock.patch("django.db.transaction.on_commit", lambda f: f()):
            client.post(
                reverse("produtor:arquivo_editar", args=[arquivo.pk]),
                {"nome": arquivo.nome, "arquivo_envio": str(envio.pk)},
            )

        arquivo.refresh_from_db()
        assert caminho_local(arquivo.arquivo_url.name).read_bytes() == b"v2"
        assert not antigo.exists()

    def test_excluir_arquivo(self, client, produtor):
        arquivo = ArquivoFactory(produto=EbookFactory(produtor=produtor))

        response = client.post(reverse("produtor:arquivo_excluir", args=[arquivo.pk]))

        assert not Arquivo.objects.exists()
        assert _mensagens(response)[0][0] == "success"


class TestPrecoMinimo:
    def test_default_do_painel_e_cinco_reais(self, client, produtor):
        response = client.get(reverse("produtor:produto_criar"))

        assert response.context["form"].preco_minimo == Decimal("5.00")
        assert "Mínimo de R$ 5,00." in response.content.decode()
