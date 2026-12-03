from __future__ import annotations

import posixpath
import re
import time
from http import HTTPStatus
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs
from urllib.parse import urlencode
from urllib.parse import urlsplit

import pytest
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import override_settings
from django.urls import reverse

from omiva.conteudos import midia_protegida
from omiva.conteudos import tasks
from omiva.conteudos.models import ProdutoUsuario
from omiva.conteudos.models import Video
from omiva.conteudos.storage import storage_midia_protegida
from omiva.conteudos.tests.factories import ArquivoFactory
from omiva.conteudos.tests.factories import AulaFactory
from omiva.conteudos.tests.factories import ProdutoUsuarioFactory
from omiva.conteudos.tests.factories import VideoFactory
from omiva.usuarios.tests.factories import UsuarioFactory

pytestmark = pytest.mark.django_db

PLAYLIST = """#EXTM3U
#EXT-X-VERSION:3
#EXT-X-TARGETDURATION:6
#EXT-X-PLAYLIST-TYPE:VOD
#EXTINF:6.000000,
seg_00000.ts
#EXTINF:2.500000,
seg_00001.ts
#EXT-X-ENDLIST
"""


def _video_pronto(playlist=PLAYLIST):
    video = VideoFactory(status_hls=Video.StatusHLS.PRONTO)
    storage = storage_midia_protegida()
    storage.save(
        posixpath.join(video.diretorio_hls, Video.PLAYLIST_HLS),
        ContentFile(playlist.encode()),
    )
    for segmento in ("seg_00000.ts", "seg_00001.ts"):
        storage.save(
            posixpath.join(video.diretorio_hls, segmento),
            ContentFile(f"conteudo {segmento}".encode()),
        )
    return video


def _comprador(video):
    return ProdutoUsuarioFactory(produto=video.aula.modulo.produto).usuario


def _arquivo_comprado(**campos):
    """Arquivo de um e-book e um comprador dele."""
    arquivo = ArquivoFactory(**campos)
    return arquivo, ProdutoUsuarioFactory(produto=arquivo.produto).usuario


def _urls_dos_segmentos(client, video):
    response = client.get(reverse("conteudos:video_playlist_hls", args=[video.pk]))
    assert response.status_code == HTTPStatus.OK
    return [
        linha
        for linha in response.content.decode().splitlines()
        if linha and not linha.startswith("#")
    ]


def _trocar_parametro(url, nome, valor):
    partes = urlsplit(url)
    parametros = {k: v[0] for k, v in parse_qs(partes.query).items()}
    parametros[nome] = valor
    return f"{partes.path}?{urlencode(parametros)}"


class TestStorage:
    def test_arquivo_vai_para_o_storage_protegido_com_nome_uuid(self, settings):
        arquivo = ArquivoFactory(arquivo_url__filename="apostila-curso-x.pdf")

        assert re.fullmatch(r"arquivos/[0-9a-f]{32}\.pdf", arquivo.arquivo_url.name)
        caminho = Path(settings.MIDIA_PROTEGIDA_ROOT) / arquivo.arquivo_url.name
        assert caminho.exists()
        assert not default_storage.exists(arquivo.arquivo_url.name)

    def test_video_ganha_diretorio_proprio(self):
        video = VideoFactory()

        assert re.fullmatch(r"videos/[0-9a-f]{32}/original\.mp4", video.video_url.name)
        assert video.diretorio_hls == (posixpath.dirname(video.video_url.name) + "/hls")

    def test_midia_protegida_nao_tem_url_publica(self):
        assert ArquivoFactory().arquivo_url.url == ""
        assert VideoFactory().video_url.url == ""

    def test_nome_download_acrescenta_extensao_real(self):
        arquivo = ArquivoFactory(nome="Apostila", arquivo_url__filename="x.pdf")
        assert arquivo.nome_download == "Apostila.pdf"

        arquivo = ArquivoFactory(nome="Apostila.pdf", arquivo_url__filename="x.pdf")
        assert arquivo.nome_download == "Apostila.pdf"


class TestAssinatura:
    def test_secure_link_bate_com_o_vetor_da_documentacao_do_nginx(self, settings):
        # echo -n '2147483647/s/link127.0.0.1 secret' | openssl md5 -binary
        #   | openssl base64 | tr +/ -_ | tr -d =
        settings.MIDIA_PROTEGIDA_SECURE_LINK_SECRET = "secret"
        assinatura = midia_protegida._assinatura_secure_link(
            "/s/link127.0.0.1", 2147483647
        )
        assert assinatura == "_e4Nc3iduzkWRm01TBBNYw"


class TestPlaylistHls:
    def test_anonimo_recebe_403(self, client):
        video = _video_pronto()

        response = client.get(reverse("conteudos:video_playlist_hls", args=[video.pk]))

        assert response.status_code == HTTPStatus.FORBIDDEN

    def test_nao_comprador_recebe_403(self, client):
        video = _video_pronto()
        client.force_login(UsuarioFactory())

        response = client.get(reverse("conteudos:video_playlist_hls", args=[video.pk]))

        assert response.status_code == HTTPStatus.FORBIDDEN

    def test_comprador_recebe_segmentos_com_url_assinada(self, client):
        video = _video_pronto()
        client.force_login(_comprador(video))

        response = client.get(reverse("conteudos:video_playlist_hls", args=[video.pk]))

        assert response.status_code == HTTPStatus.OK
        assert response["Content-Type"] == "application/vnd.apple.mpegurl"
        assert response["Cache-Control"] == "private, no-store"
        conteudo = response.content.decode()
        assert "#EXT-X-ENDLIST" in conteudo
        urls = _urls_dos_segmentos(client, video)
        assert len(urls) == 2
        for url, segmento in zip(urls, ["seg_00000.ts", "seg_00001.ts"], strict=True):
            partes = urlsplit(url)
            assert partes.path == reverse(
                "midia_protegida:segmento_hls", args=[video.pk, segmento]
            )
            assert set(parse_qs(partes.query)) == {"e", "s", "t"}
        assert video.diretorio_hls not in conteudo

    def test_staff_sem_compra_acessa(self, client):
        video = _video_pronto()
        client.force_login(UsuarioFactory(is_staff=True))

        response = client.get(reverse("conteudos:video_playlist_hls", args=[video.pk]))

        assert response.status_code == HTTPStatus.OK

    def test_dono_do_curso_acessa(self, client):
        video = _video_pronto()
        client.force_login(video.aula.modulo.produto.produtor.usuario)

        response = client.get(reverse("conteudos:video_playlist_hls", args=[video.pk]))

        assert response.status_code == HTTPStatus.OK

    def test_comprador_de_outro_curso_recebe_403(self, client):
        video = _video_pronto()
        client.force_login(ProdutoUsuarioFactory().usuario)

        response = client.get(reverse("conteudos:video_playlist_hls", args=[video.pk]))

        assert response.status_code == HTTPStatus.FORBIDDEN

    def test_curso_suspenso_continua_para_quem_comprou(self, client):
        video = _video_pronto()
        client.force_login(_comprador(video))
        video.aula.modulo.produto.suspender("Denúncia")

        response = client.get(reverse("conteudos:video_playlist_hls", args=[video.pk]))

        assert response.status_code == HTTPStatus.OK

    def test_video_sem_hls_pronto_recebe_404(self, client):
        video = VideoFactory()
        client.force_login(_comprador(video))

        response = client.get(reverse("conteudos:video_playlist_hls", args=[video.pk]))

        assert response.status_code == HTTPStatus.NOT_FOUND

    def test_playlist_com_caminho_fora_do_padrao_e_recusada(self, client):
        video = _video_pronto(playlist="#EXTM3U\n../original.mp4\n")
        client.force_login(_comprador(video))

        response = client.get(reverse("conteudos:video_playlist_hls", args=[video.pk]))

        assert response.status_code == HTTPStatus.NOT_FOUND


class TestSegmentoHls:
    @override_settings(MIDIA_PROTEGIDA_USAR_X_ACCEL=True)
    def test_comprador_recebe_x_accel_redirect(self, client):
        video = _video_pronto()
        client.force_login(_comprador(video))
        url = _urls_dos_segmentos(client, video)[0]

        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        assert response["X-Accel-Redirect"] == (
            f"/_midia_protegida_interna/{video.diretorio_hls}/seg_00000.ts"
        )
        assert response["Content-Type"] == "video/mp2t"
        assert response.content == b""

    def test_sem_nginx_o_django_entrega_o_arquivo(self, client):
        video = _video_pronto()
        client.force_login(_comprador(video))
        url = _urls_dos_segmentos(client, video)[1]

        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        assert b"".join(response.streaming_content) == b"conteudo seg_00001.ts"
        assert "X-Accel-Redirect" not in response

    def test_anonimo_recebe_403(self, client):
        video = _video_pronto()
        client.force_login(_comprador(video))
        url = _urls_dos_segmentos(client, video)[0]
        client.logout()

        response = client.get(url)

        assert response.status_code == HTTPStatus.FORBIDDEN

    def test_sem_assinatura_recebe_403(self, client):
        video = _video_pronto()
        client.force_login(_comprador(video))

        response = client.get(
            reverse("midia_protegida:segmento_hls", args=[video.pk, "seg_00000.ts"])
        )

        assert response.status_code == HTTPStatus.FORBIDDEN

    def test_url_expirada_e_rejeitada(self, client, settings):
        video = _video_pronto()
        client.force_login(_comprador(video))
        settings.MIDIA_PROTEGIDA_URL_VALIDADE_SEGUNDOS = -1
        url = _urls_dos_segmentos(client, video)[0]

        response = client.get(url)

        assert response.status_code == HTTPStatus.FORBIDDEN

    @pytest.mark.parametrize("parametro", ["s", "t", "e"])
    def test_url_adulterada_e_rejeitada(self, client, parametro):
        video = _video_pronto()
        client.force_login(_comprador(video))
        url = _urls_dos_segmentos(client, video)[0]
        valor = "9999999999" if parametro == "e" else "x" * 22

        response = client.get(_trocar_parametro(url, parametro, valor))

        assert response.status_code == HTTPStatus.FORBIDDEN

    def test_url_de_outro_usuario_e_rejeitada(self, client):
        video = _video_pronto()
        client.force_login(_comprador(video))
        url = _urls_dos_segmentos(client, video)[0]
        client.force_login(_comprador(video))

        response = client.get(url)

        assert response.status_code == HTTPStatus.FORBIDDEN

    def test_url_de_outra_sessao_do_mesmo_usuario_e_rejeitada(self, client):
        video = _video_pronto()
        usuario = _comprador(video)
        client.force_login(usuario)
        url = _urls_dos_segmentos(client, video)[0]
        client.logout()
        client.force_login(usuario)

        response = client.get(url)

        assert response.status_code == HTTPStatus.FORBIDDEN

    def test_acesso_revogado_bloqueia_url_ainda_valida(self, client):
        video = _video_pronto()
        usuario = _comprador(video)
        client.force_login(usuario)
        url = _urls_dos_segmentos(client, video)[0]
        ProdutoUsuario.objects.filter(usuario=usuario).delete()

        response = client.get(url)

        assert response.status_code == HTTPStatus.FORBIDDEN

    def test_url_de_segmento_de_outro_video_e_rejeitada(self, client):
        video = _video_pronto()
        outro = _video_pronto()
        usuario = _comprador(video)
        ProdutoUsuarioFactory(usuario=usuario, produto=outro.aula.modulo.produto)
        client.force_login(usuario)
        url = _urls_dos_segmentos(client, video)[0]
        partes = urlsplit(url)
        caminho_outro = reverse(
            "midia_protegida:segmento_hls", args=[outro.pk, "seg_00000.ts"]
        )

        response = client.get(f"{caminho_outro}?{partes.query}")

        assert response.status_code == HTTPStatus.FORBIDDEN


class TestArquivoBaixar:
    def test_anonimo_vai_para_o_login(self, client):
        arquivo = ArquivoFactory()

        response = client.get(reverse("conteudos:arquivo_baixar", args=[arquivo.pk]))

        assert response.status_code == HTTPStatus.FOUND
        assert response.url.startswith(reverse("account_login"))

    def test_nao_comprador_recebe_403(self, client):
        arquivo = ArquivoFactory()
        client.force_login(UsuarioFactory())

        response = client.get(reverse("conteudos:arquivo_baixar", args=[arquivo.pk]))

        assert response.status_code == HTTPStatus.FORBIDDEN

    def test_comprador_do_ebook_baixa_com_nome_original(self, client):
        arquivo, usuario = _arquivo_comprado(
            nome="Apostila", arquivo_url__data=b"%PDF-1.4"
        )
        client.force_login(usuario)

        response = client.get(
            reverse("conteudos:arquivo_baixar", args=[arquivo.pk]), follow=True
        )

        assert response.status_code == HTTPStatus.OK
        assert response.redirect_chain[0][0].startswith(
            reverse("midia_protegida:arquivo", args=[arquivo.pk]) + "?"
        )
        assert response["Content-Disposition"] == (
            'attachment; filename="Apostila.pdf"'
        )
        assert response["Content-Type"] == "application/pdf"
        assert b"".join(response.streaming_content) == b"%PDF-1.4"

    def test_material_da_aula_vem_com_o_curso(self, client):
        aula = AulaFactory()
        arquivo = ArquivoFactory(produto=aula.modulo.produto, aula=aula)
        client.force_login(ProdutoUsuarioFactory(produto=aula.modulo.produto).usuario)

        response = client.get(reverse("conteudos:arquivo_baixar", args=[arquivo.pk]))

        assert response.status_code == HTTPStatus.FOUND

    def test_dono_do_produto_baixa(self, client):
        arquivo = ArquivoFactory()
        client.force_login(arquivo.produto.produtor.usuario)

        response = client.get(reverse("conteudos:arquivo_baixar", args=[arquivo.pk]))

        assert response.status_code == HTTPStatus.FOUND

    def test_comprador_de_outro_produto_recebe_403(self, client):
        arquivo = ArquivoFactory()
        client.force_login(ProdutoUsuarioFactory().usuario)

        response = client.get(reverse("conteudos:arquivo_baixar", args=[arquivo.pk]))

        assert response.status_code == HTTPStatus.FORBIDDEN

    @override_settings(MIDIA_PROTEGIDA_USAR_X_ACCEL=True)
    def test_url_assinada_responde_com_x_accel(self, client):
        arquivo, usuario = _arquivo_comprado()
        client.force_login(usuario)
        url = client.get(reverse("conteudos:arquivo_baixar", args=[arquivo.pk])).url

        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        assert response["X-Accel-Redirect"] == (
            f"/_midia_protegida_interna/{arquivo.arquivo_url.name}"
        )

    def test_url_assinada_nao_vale_para_quem_perdeu_o_acesso(self, client):
        arquivo, usuario = _arquivo_comprado()
        client.force_login(usuario)
        url = client.get(reverse("conteudos:arquivo_baixar", args=[arquivo.pk])).url
        ProdutoUsuario.objects.filter(usuario=usuario).delete()

        response = client.get(url)

        assert response.status_code == HTTPStatus.FORBIDDEN

    def test_url_assinada_sem_login_recebe_403(self, client):
        arquivo, usuario = _arquivo_comprado()
        client.force_login(usuario)
        url = client.get(reverse("conteudos:arquivo_baixar", args=[arquivo.pk])).url
        client.logout()

        response = client.get(url)

        assert response.status_code == HTTPStatus.FORBIDDEN


class TestAulaEstudarTemplate:
    def test_video_pronto_usa_o_player_hls(self, client):
        video = _video_pronto()
        client.force_login(_comprador(video))

        response = client.get(
            reverse("conteudos:aula_usuario_estudar", args=[video.aula.pk])
        )

        assert response.status_code == HTTPStatus.OK
        assert (
            f'data-hls-src="{reverse("conteudos:video_playlist_hls", args=[video.pk])}"'
        ).encode() in response.content
        assert b".mp4" not in response.content

    def test_video_em_processamento_mostra_aviso(self, client):
        video = VideoFactory()
        client.force_login(_comprador(video))

        response = client.get(
            reverse("conteudos:aula_usuario_estudar", args=[video.aula.pk])
        )

        assert "sendo processado".encode() in response.content
        assert b"data-hls-src" not in response.content
        assert b"data-marca-email" not in response.content


class TestMarcaDaguaPlayer:
    def _abrir_aula(self, client):
        video = _video_pronto()
        usuario = _comprador(video)
        client.force_login(usuario)
        antes = int(time.time())
        response = client.get(
            reverse("conteudos:aula_usuario_estudar", args=[video.aula.pk])
        )
        depois = int(time.time())
        assert response.status_code == HTTPStatus.OK
        return response.content.decode(), usuario, antes, depois

    def test_player_recebe_dados_da_marca_do_usuario_logado(self, client):
        html, usuario, antes, depois = self._abrir_aula(client)

        assert f'data-marca-email="{usuario.email}"' in html
        assert f'data-marca-usuario="{usuario.pk}"' in html
        assert 'data-marca-fuso="America/Sao_Paulo"' in html
        inicio = int(re.search(r'data-marca-inicio="(\d+)"', html).group(1))
        assert antes <= inicio <= depois
        assert "conteudos/js/marca_dagua.js" in html

    def test_player_bloqueia_saidas_que_escondem_a_marca(self, client):
        html, *_ = self._abrir_aula(client)

        assert 'controlslist="nodownload nofullscreen"' in html
        assert "disablepictureinpicture" in html
        assert "playsinline" in html
        assert "data-tela-cheia" in html


class TestGerarHlsVideo:
    def _ffmpeg_falso(self, comando, **kwargs):
        if comando[0] == "ffprobe":
            return mock.Mock(returncode=0, stdout="361.6\n")
        destino = Path(comando[-1]).parent
        (destino / Video.PLAYLIST_HLS).write_text(PLAYLIST)
        (destino / "seg_00000.ts").write_bytes(b"ts")
        return mock.Mock(returncode=0)

    def test_gera_hls_e_marca_pronto(self):
        video = VideoFactory()

        with mock.patch.object(
            tasks.subprocess, "run", side_effect=self._ffmpeg_falso
        ) as run:
            tasks.gerar_hls_video(video.pk)

        video.refresh_from_db()
        assert video.status_hls == Video.StatusHLS.PRONTO
        storage = storage_midia_protegida()
        assert storage.exists(f"{video.diretorio_hls}/{Video.PLAYLIST_HLS}")
        diretorio = Path(storage.path(video.diretorio_hls))
        assert diretorio.stat().st_mode & 0o777 == 0o755
        comando = run.call_args_list[0].args[0]
        assert comando[:4] == ["nice", "-n", "10", "ffmpeg"]
        assert storage.path(video.video_url.name) in comando
        assert "scale=-2:min(720\\,ih)" in comando

    def test_grava_a_duracao_lida_pelo_ffprobe(self):
        video = VideoFactory()

        with mock.patch.object(
            tasks.subprocess, "run", side_effect=self._ffmpeg_falso
        ) as run:
            tasks.gerar_hls_video(video.pk)

        video.refresh_from_db()
        assert video.duracao_segundos == 362
        ffprobe = run.call_args_list[-1].args[0]
        assert ffprobe[0] == "ffprobe"
        assert ffprobe[-1] == storage_midia_protegida().path(video.video_url.name)

    def test_falha_do_ffprobe_deixa_o_video_pronto_sem_duracao(self):
        video = VideoFactory()

        def run(comando, **kwargs):
            if comando[0] == "ffprobe":
                raise tasks.subprocess.CalledProcessError(1, "ffprobe")
            return self._ffmpeg_falso(comando, **kwargs)

        with mock.patch.object(tasks.subprocess, "run", side_effect=run):
            tasks.gerar_hls_video(video.pk)

        video.refresh_from_db()
        assert video.status_hls == Video.StatusHLS.PRONTO
        assert video.duracao_segundos is None

    def test_reprocessar_substitui_o_hls_anterior(self):
        video = VideoFactory()
        storage = storage_midia_protegida()
        storage.save(f"{video.diretorio_hls}/seg_99999.ts", ContentFile(b"velho"))

        with mock.patch.object(tasks.subprocess, "run", side_effect=self._ffmpeg_falso):
            tasks.gerar_hls_video(video.pk)

        assert not storage.exists(f"{video.diretorio_hls}/seg_99999.ts")
        assert storage.exists(f"{video.diretorio_hls}/seg_00000.ts")

    def test_falha_do_ffmpeg_avisa_a_equipe_por_email(self, mailoutbox, settings):
        settings.ADMINS = ["equipe@omiva.com.br"]
        video = VideoFactory()

        with mock.patch.object(
            tasks.subprocess,
            "run",
            side_effect=tasks.subprocess.CalledProcessError(
                1, "ffmpeg", stderr="moov atom not found"
            ),
        ):
            tasks.gerar_hls_video(video.pk)

        [email] = mailoutbox
        assert email.to == ["equipe@omiva.com.br"]
        assert f"vídeo #{video.pk}" in email.subject
        assert video.aula.modulo.produto.nome in email.subject
        assert video.aula.modulo.produto.produtor.usuario.email in email.body
        assert "moov atom not found" in email.body

    def test_falha_ao_enviar_o_aviso_nao_derruba_a_task(self):
        video = VideoFactory()

        with (
            mock.patch.object(
                tasks.subprocess,
                "run",
                side_effect=tasks.subprocess.CalledProcessError(1, "ffmpeg"),
            ),
            mock.patch.object(tasks, "mail_admins", side_effect=OSError),
        ):
            tasks.gerar_hls_video(video.pk)

        video.refresh_from_db()
        assert video.status_hls == Video.StatusHLS.ERRO

    def test_falha_do_ffmpeg_marca_erro_e_limpa_temporario(self):
        video = VideoFactory()

        with mock.patch.object(
            tasks.subprocess,
            "run",
            side_effect=tasks.subprocess.CalledProcessError(1, "ffmpeg", stderr="x"),
        ):
            tasks.gerar_hls_video(video.pk)

        video.refresh_from_db()
        assert video.status_hls == Video.StatusHLS.ERRO
        diretorio_video = Path(
            storage_midia_protegida().path(posixpath.dirname(video.video_url.name))
        )
        assert sorted(p.name for p in diretorio_video.iterdir()) == ["original.mp4"]


class TestSinaisVideo:
    def test_video_novo_enfileira_hls_no_commit(
        self, django_capture_on_commit_callbacks
    ):
        with (
            mock.patch.object(tasks.gerar_hls_video, "delay") as delay,
            django_capture_on_commit_callbacks(execute=True),
        ):
            video = VideoFactory()

        delay.assert_called_once_with(video.pk)

    def test_excluir_video_apaga_original_e_hls(
        self, django_capture_on_commit_callbacks
    ):
        video = _video_pronto()
        storage = storage_midia_protegida()
        diretorio = Path(storage.path(posixpath.dirname(video.video_url.name)))
        assert diretorio.exists()

        with django_capture_on_commit_callbacks(execute=True):
            video.aula.delete()

        assert not diretorio.exists()


class TestTrocaDeVideo:
    def test_novo_arquivo_no_mesmo_video_apaga_a_midia_e_gera_hls_de_novo(
        self, django_capture_on_commit_callbacks
    ):
        video = _video_pronto()
        video.duracao_segundos = 100
        video.save()
        diretorio_antigo = Path(
            storage_midia_protegida().path(posixpath.dirname(video.video_url.name))
        )

        with (
            mock.patch.object(tasks.gerar_hls_video, "delay") as delay,
            django_capture_on_commit_callbacks(execute=True),
        ):
            video.video_url = SimpleUploadedFile(
                "nova.mp4", b"mp4", content_type="video/mp4"
            )
            video.save()

        video.refresh_from_db()
        assert video.status_hls == Video.StatusHLS.PENDENTE
        assert video.duracao_segundos is None
        assert not diretorio_antigo.exists()
        delay.assert_called_once_with(video.pk)

    def test_salvar_sem_trocar_o_arquivo_nao_reprocessa(
        self, django_capture_on_commit_callbacks
    ):
        video = _video_pronto()

        with (
            mock.patch.object(tasks.gerar_hls_video, "delay") as delay,
            django_capture_on_commit_callbacks(execute=True),
        ):
            video.nome = "Outro nome"
            video.save()

        video.refresh_from_db()
        assert video.status_hls == Video.StatusHLS.PRONTO
        delay.assert_not_called()


class TestAdminVideo:
    def test_video_enviado_pelo_admin_na_aula_e_salvo(self, admin_client):
        aula = AulaFactory()

        with mock.patch.object(tasks.gerar_hls_video, "delay"):
            response = admin_client.post(
                reverse("admin:conteudos_aula_change", args=[aula.pk]),
                data={
                    "modulo": aula.modulo_id,
                    "nome": aula.nome,
                    "descricao": aula.descricao,
                    "ordem": 0,
                    "video-TOTAL_FORMS": "1",
                    "video-INITIAL_FORMS": "0",
                    "video-MIN_NUM_FORMS": "0",
                    "video-MAX_NUM_FORMS": "1",
                    "video-0-nome": "Aula 1",
                    "video-0-video_url": SimpleUploadedFile(
                        "aula.mp4", b"mp4", content_type="video/mp4"
                    ),
                },
            )

        assert response.status_code == HTTPStatus.FOUND
        assert Video.objects.get(aula=aula).status_hls == Video.StatusHLS.PENDENTE


class TestComandoGerarHlsPendentes:
    def test_enfileira_so_pendentes(self):
        pendente = VideoFactory()
        VideoFactory(status_hls=Video.StatusHLS.PRONTO)
        erro = VideoFactory(status_hls=Video.StatusHLS.ERRO)

        with mock.patch.object(tasks.gerar_hls_video, "delay") as delay:
            call_command("gerar_hls_pendentes")
        assert [c.args[0] for c in delay.call_args_list] == [pendente.pk]

        with mock.patch.object(tasks.gerar_hls_video, "delay") as delay:
            call_command("gerar_hls_pendentes", "--incluir-erros")
        assert sorted(c.args[0] for c in delay.call_args_list) == sorted(
            [pendente.pk, erro.pk]
        )


def test_gerar_hls_vai_para_a_fila_dedicada():
    from config.celery_app import app

    rota = app.amqp.router.route({}, tasks.gerar_hls_video.name)

    assert rota["queue"].name == "hls"
