"""Registro e leitura do progresso do aluno nas aulas (issue #223).

O progresso de uma aula com vídeo é a posição máxima atingida sobre a
duração do vídeo. Não resiste a quem arrasta a barra até o fim: é
informativo, não vale para certificado. Aula sem vídeo pronto (ou sem
duração conhecida) é concluída à mão.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db import transaction
from django.db.models import BooleanField
from django.db.models import Count
from django.db.models import IntegerField
from django.db.models import OuterRef
from django.db.models import Subquery
from django.db.models import Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from gnp_lms.conteudos.models import AulaUsuario
from gnp_lms.conteudos.models import Progresso
from gnp_lms.core.models import ConfiguracaoConteudos

if TYPE_CHECKING:
    from django.db.models import QuerySet

    from gnp_lms.conteudos.models import Aula
    from gnp_lms.conteudos.models import Video
    from gnp_lms.usuarios.models import Usuario


def video_mensuravel(aula: Aula) -> Video | None:
    """O vídeo da aula, se dá para medir o progresso por ele: HLS pronto e
    duração conhecida. Senão, None e a aula é concluída à mão."""
    video = getattr(aula, "video", None)
    if video is not None and video.hls_pronto and video.duracao_segundos:
        return video
    return None


def _concluir(progresso: Progresso) -> None:
    progresso.concluido = True
    progresso.data_conclusao = timezone.now()


def registrar_posicao(usuario: Usuario, aula: Aula, posicao: int) -> Progresso:
    """Grava a posição do player. A posição máxima e o percentual só sobem,
    e a aula conclui ao atingir o limiar de ConfiguracaoConteudos."""
    video = video_mensuravel(aula)
    if video is None:
        msg = "Aula sem vídeo mensurável não registra posição."
        raise ValueError(msg)
    with transaction.atomic():
        progresso, _ = Progresso.objects.select_for_update().get_or_create(
            usuario=usuario, aula=aula
        )
        posicao = min(max(posicao, 0), video.duracao_segundos)
        progresso.posicao_segundos = posicao
        progresso.posicao_maxima_segundos = max(
            progresso.posicao_maxima_segundos, posicao
        )
        progresso.percentual = (
            progresso.posicao_maxima_segundos * 100 // video.duracao_segundos
        )
        limiar = ConfiguracaoConteudos.carregar().limiar_concluir_aula
        if not progresso.concluido and progresso.percentual >= limiar:
            _concluir(progresso)
        progresso.save()
    return progresso


def marcar_concluida(usuario: Usuario, aula: Aula) -> Progresso:
    """Conclusão manual, só para aula cujo progresso não dá para medir pelo
    vídeo (ver video_mensuravel). Idempotente."""
    if video_mensuravel(aula) is not None:
        msg = "Aula com vídeo é concluída assistindo."
        raise ValueError(msg)
    with transaction.atomic():
        progresso, _ = Progresso.objects.select_for_update().get_or_create(
            usuario=usuario, aula=aula
        )
        if not progresso.concluido:
            _concluir(progresso)
            progresso.percentual = 100
            progresso.save()
    return progresso


def zerar_posicoes_da_aula(aula_id: int) -> None:
    """O vídeo da aula mudou: posições e percentual antigos perdem o sentido.
    Conclusões ficam."""
    Progresso.objects.filter(aula_id=aula_id).update(
        posicao_segundos=0, posicao_maxima_segundos=0, percentual=0
    )


def anotar_progresso_aulas(aulas: QuerySet, usuario: Usuario) -> QuerySet:
    """Anota em cada aula `percentual` e `concluida` do usuário (0/False sem
    registro)."""
    progresso = Progresso.objects.filter(usuario=usuario, aula=OuterRef("pk"))
    return aulas.annotate(
        percentual=Coalesce(
            Subquery(progresso.values("percentual")[:1]),
            Value(0),
            output_field=IntegerField(),
        ),
        concluida=Coalesce(
            Subquery(progresso.values("concluido")[:1]),
            Value(False),
            output_field=BooleanField(),
        ),
    )


def _contagem(queryset: QuerySet) -> Coalesce:
    return Coalesce(
        Subquery(
            queryset.order_by()
            .values("aula__modulo")
            .annotate(total=Count("pk"))
            .values("total")
        ),
        Value(0),
        output_field=IntegerField(),
    )


def anotar_progresso_modulos(modulos: QuerySet, usuario: Usuario) -> QuerySet:
    """Anota em cada módulo `aulas_liberadas` e `aulas_concluidas` do
    usuário. Conta só aulas com AulaUsuario: conclusão de aula com acesso
    revogado não entra."""
    liberadas = AulaUsuario.objects.filter(usuario=usuario, aula__modulo=OuterRef("pk"))
    concluidas = liberadas.filter(
        aula__progresso__usuario=usuario, aula__progresso__concluido=True
    )
    return modulos.annotate(
        aulas_liberadas=_contagem(liberadas),
        aulas_concluidas=_contagem(concluidas),
    )
