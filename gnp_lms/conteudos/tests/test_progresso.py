from datetime import timedelta
from http import HTTPStatus

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from gnp_lms.conteudos.models import Aula
from gnp_lms.conteudos.models import Modulo
from gnp_lms.conteudos.models import Progresso
from gnp_lms.conteudos.models import Video
from gnp_lms.conteudos.progresso import anotar_progresso_aulas
from gnp_lms.conteudos.progresso import anotar_progresso_modulos
from gnp_lms.conteudos.progresso import marcar_concluida
from gnp_lms.conteudos.progresso import registrar_posicao
from gnp_lms.conteudos.tests.factories import AulaFactory
from gnp_lms.conteudos.tests.factories import AulaUsuarioFactory
from gnp_lms.conteudos.tests.factories import ModuloFactory
from gnp_lms.conteudos.tests.factories import VideoFactory
from gnp_lms.core.models import ConfiguracaoConteudos
from gnp_lms.usuarios.tests.factories import UsuarioFactory

pytestmark = pytest.mark.django_db

DURACAO = 360


def _aula_com_video(duracao=DURACAO, **kwargs):
    return VideoFactory(
        status_hls=Video.StatusHLS.PRONTO, duracao_segundos=duracao, **kwargs
    ).aula


def _limiar(valor):
    configuracao = ConfiguracaoConteudos.carregar()
    configuracao.limiar_concluir_aula = valor
    configuracao.save()


def _progresso(usuario, aula):
    return Progresso.objects.get(usuario=usuario, aula=aula)


class TestRegistrarPosicao:
    def test_metade_do_video_e_50_por_cento(self, user):
        aula = _aula_com_video()

        progresso = registrar_posicao(user, aula, 180)

        assert progresso.posicao_segundos == 180
        assert progresso.percentual == 50  # noqa: PLR2004
        assert not progresso.concluido

    def test_voltar_no_video_nao_reduz_o_maximo_nem_o_percentual(self, user):
        aula = _aula_com_video()
        registrar_posicao(user, aula, 180)

        progresso = registrar_posicao(user, aula, 30)

        assert progresso.posicao_segundos == 30  # noqa: PLR2004
        assert progresso.posicao_maxima_segundos == 180  # noqa: PLR2004
        assert progresso.percentual == 50  # noqa: PLR2004

    def test_posicao_fora_do_video_e_limitada(self, user):
        aula = _aula_com_video()

        assert registrar_posicao(user, aula, -5).posicao_segundos == 0
        progresso = registrar_posicao(user, aula, 99999)

        assert progresso.posicao_segundos == DURACAO
        assert progresso.percentual == 100  # noqa: PLR2004

    def test_conclui_ao_atingir_o_limiar_padrao_de_90(self, user):
        aula = _aula_com_video()

        assert not registrar_posicao(user, aula, 323).concluido  # 89%
        progresso = registrar_posicao(user, aula, 324)  # 90%

        assert progresso.concluido
        assert progresso.data_conclusao is not None

    def test_limiar_vem_da_configuracao(self, user):
        _limiar(50)
        aula = _aula_com_video()

        assert registrar_posicao(user, aula, 180).concluido

    def test_subir_o_limiar_nao_desfaz_conclusao(self, user):
        _limiar(50)
        aula = _aula_com_video()
        concluida_em = registrar_posicao(user, aula, 180).data_conclusao
        _limiar(100)

        progresso = registrar_posicao(user, aula, 190)

        assert progresso.concluido
        assert progresso.data_conclusao == concluida_em

    def test_um_registro_por_usuario_e_aula(self, user):
        aula = _aula_com_video()

        registrar_posicao(user, aula, 10)
        registrar_posicao(user, aula, 20)

        assert Progresso.objects.filter(usuario=user, aula=aula).count() == 1

    @pytest.mark.parametrize(
        "video",
        [
            None,
            {"status_hls": Video.StatusHLS.PROCESSANDO, "duracao_segundos": DURACAO},
            {"status_hls": Video.StatusHLS.PRONTO, "duracao_segundos": None},
        ],
        ids=["sem-video", "hls-processando", "sem-duracao"],
    )
    def test_aula_sem_video_mensuravel_nao_registra(self, user, video):
        aula = AulaFactory() if video is None else VideoFactory(**video).aula

        with pytest.raises(ValueError, match="mensurável"):
            registrar_posicao(user, aula, 10)
        assert not Progresso.objects.exists()


class TestMarcarConcluida:
    def test_aula_sem_video_e_concluida(self, user):
        progresso = marcar_concluida(user, AulaFactory())

        assert progresso.concluido
        assert progresso.percentual == 100  # noqa: PLR2004
        assert progresso.data_conclusao is not None

    def test_e_idempotente(self, user):
        aula = AulaFactory()
        concluida_em = marcar_concluida(user, aula).data_conclusao

        assert marcar_concluida(user, aula).data_conclusao == concluida_em

    def test_aula_com_video_mensuravel_nao_conclui_a_mao(self, user):
        aula = _aula_com_video()

        with pytest.raises(ValueError, match="assistindo"):
            marcar_concluida(user, aula)
        assert not Progresso.objects.exists()


class TestTrocaDeVideo:
    def test_remover_o_video_zera_posicoes_e_mantem_a_conclusao(self, user):
        aula = _aula_com_video()
        registrar_posicao(user, aula, 340)

        aula.video.delete()

        progresso = _progresso(user, aula)
        assert progresso.posicao_segundos == 0
        assert progresso.posicao_maxima_segundos == 0
        assert progresso.percentual == 0
        assert progresso.concluido


class TestAnotacoes:
    def test_progresso_das_aulas_do_usuario(self, user):
        aula = _aula_com_video()
        sem_registro = AulaFactory(modulo=aula.modulo)
        registrar_posicao(user, aula, 180)
        registrar_posicao(UsuarioFactory(), _aula_com_video(), 360)

        aulas = {a.pk: a for a in anotar_progresso_aulas(Aula.objects.all(), user)}

        assert aulas[aula.pk].percentual == 50  # noqa: PLR2004
        assert not aulas[aula.pk].concluida
        assert aulas[sem_registro.pk].percentual == 0
        assert not aulas[sem_registro.pk].concluida

    def test_modulo_com_3_de_6_aulas_concluidas(self, user):
        modulo = ModuloFactory()
        aulas = [
            AulaUsuarioFactory(usuario=user, aula__modulo=modulo).aula for _ in range(6)
        ]
        for aula in aulas[:3]:
            marcar_concluida(user, aula)

        anotado = anotar_progresso_modulos(
            Modulo.objects.filter(pk=modulo.pk), user
        ).get()

        assert anotado.aulas_liberadas == 6  # noqa: PLR2004
        assert anotado.aulas_concluidas == 3  # noqa: PLR2004

    def test_aula_com_acesso_revogado_nao_conta(self, user):
        modulo = ModuloFactory()
        liberada = AulaUsuarioFactory(usuario=user, aula__modulo=modulo)
        revogada = AulaUsuarioFactory(usuario=user, aula__modulo=modulo)
        marcar_concluida(user, liberada.aula)
        marcar_concluida(user, revogada.aula)
        revogada.delete()

        anotado = anotar_progresso_modulos(
            Modulo.objects.filter(pk=modulo.pk), user
        ).get()

        assert (anotado.aulas_liberadas, anotado.aulas_concluidas) == (1, 1)

    def test_nao_conta_conclusao_de_outro_usuario(self, user):
        liberada = AulaUsuarioFactory(usuario=user)
        marcar_concluida(UsuarioFactory(), liberada.aula)

        anotado = anotar_progresso_modulos(
            Modulo.objects.filter(pk=liberada.aula.modulo_id), user
        ).get()

        assert (anotado.aulas_liberadas, anotado.aulas_concluidas) == (1, 0)

    def test_modulo_sem_aulas(self, user):
        modulo = ModuloFactory()

        anotado = anotar_progresso_modulos(
            Modulo.objects.filter(pk=modulo.pk), user
        ).get()

        assert (anotado.aulas_liberadas, anotado.aulas_concluidas) == (0, 0)


class TestAulaProgressoView:
    def _url(self, aula):
        return reverse("conteudos:aula_progresso", args=[aula.pk])

    def test_anonimo_vai_para_o_login(self, client):
        aula = _aula_com_video()

        response = client.post(self._url(aula), {"posicao": "10"})

        assert response.status_code == HTTPStatus.FOUND
        assert not Progresso.objects.exists()

    def test_sem_a_aula_da_404(self, client, user):
        aula = _aula_com_video()
        client.force_login(user)

        response = client.post(self._url(aula), {"posicao": "10"})

        assert response.status_code == HTTPStatus.NOT_FOUND

    def test_superuser_sem_a_aula_nao_registra(self, client):
        aula = _aula_com_video()
        client.force_login(UsuarioFactory(is_superuser=True, is_staff=True))

        response = client.post(self._url(aula), {"posicao": "10"})

        assert response.status_code == HTTPStatus.NOT_FOUND
        assert not Progresso.objects.exists()

    def test_registra_a_posicao(self, client, user):
        aula = _aula_com_video()
        AulaUsuarioFactory(usuario=user, aula=aula)
        client.force_login(user)

        response = client.post(self._url(aula), {"posicao": "180.7"})

        assert response.status_code == HTTPStatus.NO_CONTENT
        assert _progresso(user, aula).posicao_segundos == 180  # noqa: PLR2004

    @pytest.mark.parametrize(
        "dados", [{}, {"posicao": "abc"}, {"posicao": "nan"}, {"posicao": "inf"}]
    )
    def test_posicao_invalida_da_400(self, client, user, dados):
        aula = _aula_com_video()
        AulaUsuarioFactory(usuario=user, aula=aula)
        client.force_login(user)

        response = client.post(self._url(aula), dados)

        assert response.status_code == HTTPStatus.BAD_REQUEST
        assert not Progresso.objects.exists()

    def test_aula_sem_video_mensuravel_da_400(self, client, user):
        aula = AulaUsuarioFactory(usuario=user).aula
        client.force_login(user)

        response = client.post(self._url(aula), {"posicao": "10"})

        assert response.status_code == HTTPStatus.BAD_REQUEST

    def test_exige_csrf(self, user):
        aula = _aula_com_video()
        AulaUsuarioFactory(usuario=user, aula=aula)
        client = Client(enforce_csrf_checks=True)
        client.force_login(user)

        response = client.post(self._url(aula), {"posicao": "10"})

        assert response.status_code == HTTPStatus.FORBIDDEN
        assert not Progresso.objects.exists()

    @pytest.mark.usefixtures("ratelimit_ligado")
    def test_rate_limit_por_usuario(self, client, user):
        aula = _aula_com_video()
        AulaUsuarioFactory(usuario=user, aula=aula)
        client.force_login(user)

        respostas = [
            client.post(self._url(aula), {"posicao": "10"}).status_code
            for _ in range(31)
        ]

        assert respostas[:30] == [HTTPStatus.NO_CONTENT] * 30
        assert respostas[30] == HTTPStatus.TOO_MANY_REQUESTS


class TestAulaConcluirView:
    def _url(self, aula):
        return reverse("conteudos:aula_concluir", args=[aula.pk])

    def test_conclui_aula_sem_video(self, client, user):
        aula = AulaUsuarioFactory(usuario=user).aula
        client.force_login(user)

        response = client.post(self._url(aula))

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse("conteudos:aula_usuario_estudar", args=[aula.pk])
        assert _progresso(user, aula).concluido

    def test_aula_com_video_mensuravel_nao_conclui(self, client, user):
        aula = _aula_com_video()
        AulaUsuarioFactory(usuario=user, aula=aula)
        client.force_login(user)

        response = client.post(self._url(aula), follow=True)

        assert not Progresso.objects.exists()
        assert "concluída assistindo" in response.content.decode()

    def test_sem_a_aula_da_404(self, client, user):
        client.force_login(user)

        response = client.post(self._url(AulaFactory()))

        assert response.status_code == HTTPStatus.NOT_FOUND


class TestPaginaDeEstudo:
    def _get(self, client, aula):
        return client.get(reverse("conteudos:aula_usuario_estudar", args=[aula.pk]))

    def test_dono_com_video_mensuravel_tem_o_player_de_progresso(self, client, user):
        aula = _aula_com_video()
        AulaUsuarioFactory(usuario=user, aula=aula)
        registrar_posicao(user, aula, 120)
        client.force_login(user)

        html = self._get(client, aula).content.decode()

        assert reverse("conteudos:aula_progresso", args=[aula.pk]) in html
        assert 'data-progresso-posicao="120"' in html
        assert "progresso_aula.js" in html

    def test_superuser_sem_a_aula_nao_registra_progresso(self, client):
        aula = _aula_com_video()
        client.force_login(UsuarioFactory(is_superuser=True, is_staff=True))

        html = self._get(client, aula).content.decode()

        assert "data-progresso-url" not in html

    def test_aula_sem_video_tem_o_botao_de_concluir(self, client, user):
        aula = AulaUsuarioFactory(usuario=user).aula
        client.force_login(user)

        html = self._get(client, aula).content.decode()

        assert reverse("conteudos:aula_concluir", args=[aula.pk]) in html

    def test_aula_concluida_mostra_o_selo_e_nao_o_botao(self, client, user):
        aula = AulaUsuarioFactory(usuario=user).aula
        marcar_concluida(user, aula)
        client.force_login(user)

        html = self._get(client, aula).content.decode()

        assert "Concluída" in html
        assert reverse("conteudos:aula_concluir", args=[aula.pk]) not in html

    def test_curriculo_mostra_o_percentual_das_aulas(self, client, user):
        aula = _aula_com_video()
        AulaUsuarioFactory(usuario=user, aula=aula)
        registrar_posicao(user, aula, 90)
        client.force_login(user)

        html = self._get(client, aula).content.decode()

        assert "25%" in html


class TestMeusConteudosEDetalheDoModulo:
    def test_meus_conteudos_mostra_o_progresso_do_modulo(self, client, user):
        aula = AulaUsuarioFactory(usuario=user).aula
        AulaUsuarioFactory(usuario=user, aula__modulo=aula.modulo)
        user.modulos_liberados.create(modulo=aula.modulo)
        marcar_concluida(user, aula)
        client.force_login(user)

        html = client.get(reverse("conteudos:meus_conteudos")).content.decode()

        assert "1 de 2 aulas concluídas" in html
        assert 'value="50"' in html

    def test_detalhe_do_modulo_mostra_o_progresso(self, client, user):
        aula = AulaUsuarioFactory(usuario=user).aula
        marcar_concluida(user, aula)
        client.force_login(user)

        html = client.get(
            reverse("conteudos:modulo_detalhar", args=[aula.modulo_id])
        ).content.decode()

        assert "1 de 1 aula concluída" in html
        assert "bi-check-circle-fill" in html

    def test_detalhe_do_modulo_anonimo_sem_progresso(self, client):
        aula = AulaFactory()

        response = client.get(
            reverse("conteudos:modulo_detalhar", args=[aula.modulo_id])
        )

        assert response.status_code == HTTPStatus.OK
        assert "progresso-barra" not in response.content.decode()


@pytest.mark.django_db(transaction=True)
class TestMigracaoDeduplicarProgresso:
    ANTES = [("conteudos", "0016_video_aula_onetoone")]
    DEPOIS = [("conteudos", "0018_progresso_por_tempo_de_video")]

    def _migrar(self, alvo):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(alvo)
        return executor.loader.project_state(alvo).apps

    def test_fica_o_concluido_ou_o_mais_recente(self):
        usuario = UsuarioFactory()
        apps = self._migrar(self.ANTES)
        Modulo_ = apps.get_model("conteudos", "Modulo")
        Aula_ = apps.get_model("conteudos", "Aula")
        Progresso_ = apps.get_model("conteudos", "Progresso")
        modulo = Modulo_.objects.create(nome="M", slug="m", descricao="x")
        com_conclusao = Aula_.objects.create(
            modulo=modulo, nome="A", slug="a", descricao="x"
        )
        sem_conclusao = Aula_.objects.create(
            modulo=modulo, nome="B", slug="b", descricao="x"
        )
        concluido = Progresso_.objects.create(
            usuario_id=usuario.pk, aula=com_conclusao, concluido=True
        )
        Progresso_.objects.create(usuario_id=usuario.pk, aula=com_conclusao)
        antigo = Progresso_.objects.create(usuario_id=usuario.pk, aula=sem_conclusao)
        recente = Progresso_.objects.create(usuario_id=usuario.pk, aula=sem_conclusao)
        Progresso_.objects.filter(pk=antigo.pk).update(
            data_atualizacao=timezone.now() - timedelta(days=1)
        )

        apps = self._migrar(self.DEPOIS)

        restantes = set(
            apps.get_model("conteudos", "Progresso").objects.values_list(
                "pk", flat=True
            )
        )
        assert restantes == {concluido.pk, recente.pk}
