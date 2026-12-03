"""Upload em partes da área do produtor (conteudos/envios.py, issue #5)."""

from __future__ import annotations

from datetime import timedelta
from http import HTTPStatus

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from omiva.conteudos import envios
from omiva.conteudos.models import Envio
from omiva.conteudos.storage import caminho_local
from omiva.conteudos.tasks import limpar_envios_abandonados
from omiva.core.models import ConfiguracaoConteudos
from omiva.usuarios.tests.factories import ProdutorFactory
from omiva.usuarios.tests.factories import UsuarioFactory

pytestmark = pytest.mark.django_db


def _parte(conteudo):
    return SimpleUploadedFile("parte", conteudo)


def _envio_completo(usuario, conteudo=b"conteudo", nome="aula.mp4"):
    finalidade = (
        Envio.Finalidade.VIDEO if nome.endswith(".mp4") else Envio.Finalidade.ARQUIVO
    )
    envio = envios.criar_envio(usuario, finalidade, nome, len(conteudo))
    return envios.receber_parte(usuario, envio.pk, 0, _parte(conteudo))


class TestCriarEnvio:
    def test_registra_o_envio_com_o_caminho_das_partes(self):
        usuario = UsuarioFactory()

        envio = envios.criar_envio(usuario, Envio.Finalidade.VIDEO, "Aula 1.MP4", 100)

        assert envio.recebido == 0
        assert not envio.completo
        assert envio.caminho == f"envios/{envio.pk.hex}.parte"

    @pytest.mark.parametrize(
        ("finalidade", "nome"),
        [
            (Envio.Finalidade.VIDEO, "aula.exe"),
            (Envio.Finalidade.VIDEO, "aula.pdf"),
            (Envio.Finalidade.ARQUIVO, "apostila.mp4"),
            (Envio.Finalidade.ARQUIVO, "sem_extensao"),
        ],
    )
    def test_recusa_extensao_fora_da_lista_do_painel(self, finalidade, nome):
        with pytest.raises(ValidationError, match="Formato não aceito"):
            envios.criar_envio(UsuarioFactory(), finalidade, nome, 10)

    def test_extensoes_vem_do_painel(self):
        configuracao = ConfiguracaoConteudos.carregar()
        configuracao.arquivo_extensoes = "txt"
        configuracao.save()

        envio = envios.criar_envio(
            UsuarioFactory(), Envio.Finalidade.ARQUIVO, "notas.txt", 10
        )

        assert envio.pk
        with pytest.raises(ValidationError):
            envios.criar_envio(
                UsuarioFactory(), Envio.Finalidade.ARQUIVO, "apostila.pdf", 10
            )

    def test_recusa_arquivo_acima_do_limite_do_painel(self):
        configuracao = ConfiguracaoConteudos.carregar()
        configuracao.video_tamanho_maximo_mb = 1
        configuracao.save()

        with pytest.raises(ValidationError, match="limite de 1 MB"):
            envios.criar_envio(
                UsuarioFactory(), Envio.Finalidade.VIDEO, "a.mp4", envios.MB + 1
            )

    @pytest.mark.parametrize("tamanho", [0, -1, None])
    def test_recusa_tamanho_invalido(self, tamanho):
        with pytest.raises(ValidationError):
            envios.criar_envio(
                UsuarioFactory(), Envio.Finalidade.VIDEO, "a.mp4", tamanho
            )

    def test_recusa_finalidade_desconhecida(self):
        with pytest.raises(ValidationError):
            envios.criar_envio(UsuarioFactory(), "capa", "a.mp4", 10)

    def test_limita_envios_incompletos_por_usuario(self):
        usuario = UsuarioFactory()
        for _ in range(envios.ENVIOS_INCOMPLETOS_POR_USUARIO):
            envios.criar_envio(usuario, Envio.Finalidade.VIDEO, "a.mp4", 10)

        with pytest.raises(ValidationError, match="envios demais"):
            envios.criar_envio(usuario, Envio.Finalidade.VIDEO, "a.mp4", 10)
        assert envios.criar_envio(UsuarioFactory(), Envio.Finalidade.VIDEO, "a.mp4", 10)


class TestReceberParte:
    def test_junta_as_partes_em_ordem(self):
        usuario = UsuarioFactory()
        envio = envios.criar_envio(usuario, Envio.Finalidade.VIDEO, "a.mp4", 6)

        envios.receber_parte(usuario, envio.pk, 0, _parte(b"abc"))
        envio = envios.receber_parte(usuario, envio.pk, 3, _parte(b"def"))

        assert envio.completo
        assert caminho_local(envio.caminho).read_bytes() == b"abcdef"

    def test_parte_fora_de_ordem_informa_onde_retomar(self):
        usuario = UsuarioFactory()
        envio = envios.criar_envio(usuario, Envio.Finalidade.VIDEO, "a.mp4", 6)
        envios.receber_parte(usuario, envio.pk, 0, _parte(b"abc"))

        with pytest.raises(envios.InicioDivergente) as erro:
            envios.receber_parte(usuario, envio.pk, 0, _parte(b"abc"))

        assert erro.value.recebido == 3

    def test_parte_que_passa_do_tamanho_anunciado_e_recusada(self):
        usuario = UsuarioFactory()
        envio = envios.criar_envio(usuario, Envio.Finalidade.VIDEO, "a.mp4", 2)

        with pytest.raises(ValidationError):
            envios.receber_parte(usuario, envio.pk, 0, _parte(b"abc"))

        envio.refresh_from_db()
        assert envio.recebido == 0

    def test_parte_maior_que_o_limite_e_recusada(self, monkeypatch):
        monkeypatch.setattr(envios, "TAMANHO_PARTE", 2)
        usuario = UsuarioFactory()
        envio = envios.criar_envio(usuario, Envio.Finalidade.VIDEO, "a.mp4", 10)

        with pytest.raises(ValidationError):
            envios.receber_parte(usuario, envio.pk, 0, _parte(b"abc"))

    def test_regravar_descarta_bytes_de_uma_parte_interrompida(self):
        """Uma parte que caiu no meio deixa bytes depois do confirmado; o
        reenvio começa do confirmado e descarta o resto."""
        usuario = UsuarioFactory()
        envio = envios.criar_envio(usuario, Envio.Finalidade.VIDEO, "a.mp4", 6)
        envios.receber_parte(usuario, envio.pk, 0, _parte(b"abc"))
        with caminho_local(envio.caminho).open("ab") as arquivo:
            arquivo.write(b"lixo")

        envios.receber_parte(usuario, envio.pk, 3, _parte(b"def"))

        assert caminho_local(envio.caminho).read_bytes() == b"abcdef"

    def test_envio_de_outro_usuario_nao_existe(self):
        envio = envios.criar_envio(UsuarioFactory(), Envio.Finalidade.VIDEO, "a.mp4", 3)

        with pytest.raises(Envio.DoesNotExist):
            envios.receber_parte(UsuarioFactory(), envio.pk, 0, _parte(b"abc"))


class TestEnvioCompletoEConsumo:
    def test_envio_incompleto_e_recusado_pelo_form(self):
        usuario = UsuarioFactory()
        envio = envios.criar_envio(usuario, Envio.Finalidade.VIDEO, "a.mp4", 6)

        with pytest.raises(ValidationError, match="não terminou"):
            envios.envio_completo(usuario, envio.pk, Envio.Finalidade.VIDEO)

    def test_envio_de_outro_usuario_ou_finalidade_e_recusado(self):
        usuario = UsuarioFactory()
        envio = _envio_completo(usuario)

        with pytest.raises(ValidationError):
            envios.envio_completo(UsuarioFactory(), envio.pk, Envio.Finalidade.VIDEO)
        with pytest.raises(ValidationError):
            envios.envio_completo(usuario, envio.pk, Envio.Finalidade.ARQUIVO)

    def test_consumir_move_o_conteudo_e_apaga_o_envio(self):
        envio = _envio_completo(UsuarioFactory(), b"video")
        origem = caminho_local(envio.caminho)

        envios.consumir_envio(envio, "videos/abc/original.mp4")

        assert not origem.exists()
        assert caminho_local("videos/abc/original.mp4").read_bytes() == b"video"
        assert not Envio.objects.exists()


class TestLimpeza:
    def test_apaga_so_os_envios_parados_e_as_partes(self):
        usuario = UsuarioFactory()
        antigo = envios.criar_envio(usuario, Envio.Finalidade.VIDEO, "a.mp4", 6)
        envios.receber_parte(usuario, antigo.pk, 0, _parte(b"abc"))
        recente = envios.criar_envio(usuario, Envio.Finalidade.VIDEO, "b.mp4", 6)
        Envio.objects.filter(pk=antigo.pk).update(
            data_atualizacao=timezone.now()
            - envios.VALIDADE_ENVIO
            - timedelta(minutes=1)
        )

        assert limpar_envios_abandonados() == 1

        assert list(Envio.objects.all()) == [recente]
        assert not caminho_local(antigo.caminho).exists()

    def test_esta_agendada_no_beat(self):
        from django_celery_beat.models import PeriodicTask

        tarefa = PeriodicTask.objects.get(name="conteudos-limpar-envios-abandonados")

        assert tarefa.task == "omiva.conteudos.tasks.limpar_envios_abandonados"
        assert tarefa.enabled


class TestViewsDeEnvio:
    @pytest.fixture
    def produtor(self, client):
        produtor = ProdutorFactory()
        client.force_login(produtor.usuario)
        return produtor

    def test_fluxo_completo_pelas_rotas(self, client, produtor):
        criado = client.post(
            reverse("produtor:envio_criar"),
            {"finalidade": "video", "nome": "aula.mp4", "tamanho": "6"},
        )
        dados = criado.json()

        primeira = client.post(
            dados["url_partes"], {"inicio": "0", "parte": _parte(b"abc")}
        )
        repetida = client.post(
            dados["url_partes"], {"inicio": "0", "parte": _parte(b"abc")}
        )
        ultima = client.post(
            dados["url_partes"], {"inicio": "3", "parte": _parte(b"def")}
        )

        assert criado.status_code == HTTPStatus.CREATED
        assert dados["tamanho_parte"] == envios.TAMANHO_PARTE
        assert primeira.json() == {"recebido": 3, "completo": False}
        assert repetida.status_code == HTTPStatus.CONFLICT
        assert repetida.json() == {"recebido": 3}
        assert ultima.json() == {"recebido": 6, "completo": True}

    def test_criar_recusado_devolve_o_motivo(self, client, produtor):
        response = client.post(
            reverse("produtor:envio_criar"),
            {"finalidade": "video", "nome": "virus.exe", "tamanho": "6"},
        )

        assert response.status_code == HTTPStatus.BAD_REQUEST
        assert "Formato não aceito" in response.json()["erro"]

    def test_parte_sem_arquivo_ou_inicio_e_400(self, client, produtor):
        envio = envios.criar_envio(produtor.usuario, "video", "a.mp4", 3)
        url = reverse("produtor:envio_parte", args=[envio.pk])

        sem_arquivo = client.post(url, {"inicio": "0"})
        sem_inicio = client.post(url, {"parte": _parte(b"abc")})

        assert sem_arquivo.status_code == HTTPStatus.BAD_REQUEST
        assert sem_inicio.status_code == HTTPStatus.BAD_REQUEST

    def test_parte_de_envio_de_outro_usuario_e_404(self, client, produtor):
        envio = envios.criar_envio(UsuarioFactory(), "video", "a.mp4", 3)

        response = client.post(
            reverse("produtor:envio_parte", args=[envio.pk]),
            {"inicio": "0", "parte": _parte(b"abc")},
        )

        assert response.status_code == HTTPStatus.NOT_FOUND

    def test_quem_nao_e_produtor_nao_envia(self, client):
        client.force_login(UsuarioFactory())

        response = client.post(
            reverse("produtor:envio_criar"),
            {"finalidade": "video", "nome": "aula.mp4", "tamanho": "6"},
        )

        assert response.status_code == HTTPStatus.FOUND
        assert not Envio.objects.exists()
