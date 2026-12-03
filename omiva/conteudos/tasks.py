import logging
import shutil
import subprocess
import tempfile
from pathlib import Path

from celery import shared_task
from celery.exceptions import SoftTimeLimitExceeded
from django.core.mail import mail_admins

from omiva.conteudos import envios
from omiva.conteudos.models import Video
from omiva.conteudos.storage import caminho_local
from omiva.core.emails import url_absoluta

logger = logging.getLogger(__name__)

# Segmentos de 6 s, H.264/AAC em uma rendição de até 720p (sem ampliar
# vídeos menores). O nome dos segmentos é o que as views aceitam (ver
# SEGMENTO_HLS_RE em conteudos/views.py).
SEGMENTO_HLS_PADRAO = "seg_%05d.ts"


def _comando_ffmpeg(origem, destino):
    return [
        # Prioridade baixa: o site e a outra stack do servidor vêm primeiro.
        "nice",
        "-n",
        "10",
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(origem),
        "-map",
        "0:v:0",
        "-map",
        "0:a:0?",
        "-vf",
        "scale=-2:min(720\\,ih)",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "23",
        "-profile:v",
        "main",
        "-pix_fmt",
        "yuv420p",
        # Keyframe a cada 6 s: sem isso o x264 corta onde quiser e os
        # segmentos saem maiores que o -hls_time.
        "-force_key_frames",
        "expr:gte(t,n_forced*6)",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-ac",
        "2",
        "-f",
        "hls",
        "-hls_time",
        "6",
        "-hls_playlist_type",
        "vod",
        "-hls_segment_filename",
        str(destino / SEGMENTO_HLS_PADRAO),
        str(destino / Video.PLAYLIST_HLS),
    ]


def _duracao_segundos(origem):
    """Duração do vídeo pelo ffprobe, ou None se não der para ler. Sem ela o
    vídeo toca normalmente; só o percentual de progresso fica sem cálculo."""
    try:
        resultado = subprocess.run(  # noqa: S603
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(origem),
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=60,
        )
        return round(float(resultado.stdout))
    except (OSError, subprocess.SubprocessError, ValueError) as erro:
        logger.warning("Falha ao ler a duração do vídeo %s: %s", origem, erro)
        return None


# Transcodificar uma aula longa leva bem mais que o limite global de 5 min
# do Celery (config/settings/base.py), daí os limites próprios. Sem
# acks_late: com o Redis, uma task não confirmada em 1 h (visibility_timeout)
# seria entregue de novo e o mesmo vídeo seria transcodificado duas vezes.
# Se o worker morrer no meio, o vídeo fica PROCESSANDO e é reenviado pela
# ação "Gerar o HLS de novo" do admin.
@shared_task(soft_time_limit=3 * 60 * 60, time_limit=3 * 60 * 60 + 300)
def gerar_hls_video(video_id):
    """Gera a playlist HLS e os segmentos de um Video a partir do original.

    Escreve num diretório temporário ao lado do destino e só troca pelo
    definitivo no fim, para o player nunca ver um HLS pela metade.
    """
    video = Video.objects.filter(pk=video_id).first()
    if video is None or not video.video_url:
        return

    origem = caminho_local(video.video_url.name)
    destino = caminho_local(video.diretorio_hls)

    Video.objects.filter(pk=video.pk).update(status_hls=Video.StatusHLS.PROCESSANDO)
    destino.parent.mkdir(parents=True, exist_ok=True)
    temporario = Path(tempfile.mkdtemp(prefix="hls-", dir=destino.parent))
    # mkdtemp cria com 0700; o nginx (outro usuário, volume :ro) precisa ler.
    temporario.chmod(0o755)
    try:
        subprocess.run(  # noqa: S603
            _comando_ffmpeg(origem, temporario),
            check=True,
            capture_output=True,
            text=True,
        )
        if destino.exists():
            shutil.rmtree(destino)
        temporario.rename(destino)
    except (OSError, subprocess.SubprocessError, SoftTimeLimitExceeded) as erro:
        shutil.rmtree(temporario, ignore_errors=True)
        detalhe = getattr(erro, "stderr", "") or erro
        logger.exception("Falha ao gerar HLS do vídeo %s: %s", video.pk, detalhe)
        Video.objects.filter(pk=video.pk).update(status_hls=Video.StatusHLS.ERRO)
        _avisar_equipe_erro_hls(video, detalhe)
        return

    Video.objects.filter(pk=video.pk).update(
        status_hls=Video.StatusHLS.PRONTO, duracao_segundos=_duracao_segundos(origem)
    )


def _avisar_equipe_erro_hls(video, detalhe):
    """E-mail à equipe (ADMINS) quando um vídeo não vira HLS: o produtor vê
    o erro e pode reenviar, mas um arquivo corrompido ou um ffmpeg quebrado
    no servidor precisam de alguém olhando. Uma falha de SMTP fica no log
    e não muda o resultado da task."""
    aula = video.aula
    produto = aula.modulo.produto
    assunto = f"Erro ao gerar o HLS do vídeo #{video.pk} ({produto.nome})"
    mensagem = "\n".join(
        [
            f'O vídeo #{video.pk} ({video.nome}) da aula "{aula.nome}" do '
            f'produto "{produto.nome}" não pôde ser convertido para HLS.',
            f"Produtor: {produto.produtor.usuario.email}",
            f"Admin: {url_absoluta('admin:conteudos_video_change', object_id=video.pk)}",
            "",
            "O produtor vê o erro na área do produtor e pode processar de novo.",
            "",
            f"Detalhe: {detalhe}",
        ]
    )
    try:
        mail_admins(assunto, mensagem)
    except Exception:
        logger.exception("Falha ao avisar a equipe do erro no vídeo %s.", video.pk)


# Agendada pelo django-celery-beat (entrada criada em
# conteudos/migrations/0003_agendar_limpeza_de_envios.py).
@shared_task
def limpar_envios_abandonados():
    apagados = envios.limpar_envios_abandonados()
    if apagados:
        logger.info("%s envio(s) abandonado(s) apagado(s).", apagados)
    return apagados
