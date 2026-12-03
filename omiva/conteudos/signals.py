from django.db import transaction
from django.db.models.signals import post_delete
from django.db.models.signals import post_save
from django.db.models.signals import pre_save
from django.dispatch import receiver

from omiva.conteudos.models import Arquivo
from omiva.conteudos.models import Video
from omiva.conteudos.progresso import zerar_posicoes_da_aula
from omiva.conteudos.storage import apagar_arquivo
from omiva.conteudos.storage import apagar_midia_de_video


@receiver(pre_save, sender=Video)
def preparar_troca_de_video(sender, instance, **kwargs):
    """Arquivo trocado no mesmo Video (ex.: novo upload pelo admin): a
    mídia antiga (original + HLS) sai do disco, o HLS volta a pendente e as
    posições gravadas, que eram do vídeo antigo, zeram."""
    instance._video_trocado = False  # noqa: SLF001
    if instance._state.adding or not instance.pk:  # noqa: SLF001
        return
    nome_antigo = (
        Video.objects.filter(pk=instance.pk).values_list("video_url", flat=True).first()
    )
    if nome_antigo is None or nome_antigo == instance.video_url.name:
        return
    instance._video_trocado = True  # noqa: SLF001
    instance.status_hls = Video.StatusHLS.PENDENTE
    instance.duracao_segundos = None
    apagar_midia_de_video(nome_antigo)
    zerar_posicoes_da_aula(instance.aula_id)


@receiver(post_save, sender=Video)
def enfileirar_geracao_hls(sender, instance, created, **kwargs):
    """Todo vídeo novo (ou trocado) vira HLS; o .mp4 original nunca chega
    ao aluno."""
    trocado = getattr(instance, "_video_trocado", False)
    if not (created or trocado) or not instance.video_url:
        return
    from omiva.conteudos.tasks import gerar_hls_video

    transaction.on_commit(lambda: gerar_hls_video.delay(instance.pk))


@receiver(post_delete, sender=Video)
def apagar_midia_do_video(sender, instance, **kwargs):
    """Remove o diretório do vídeo (original + HLS) junto com o registro,
    inclusive quando ele cai em cascata com a aula."""
    apagar_midia_de_video(instance.video_url.name)


@receiver(post_delete, sender=Video)
def zerar_progresso_do_video(sender, instance, **kwargs):
    """Vídeo removido ou trocado: as posições gravadas eram dele."""
    zerar_posicoes_da_aula(instance.aula_id)


@receiver(post_delete, sender=Arquivo)
def apagar_midia_do_arquivo(sender, instance, **kwargs):
    """Remove o arquivo do disco junto com o registro, inclusive quando ele
    cai em cascata com a aula ou o produto."""
    apagar_arquivo(instance.arquivo_url.name)


@receiver(pre_save, sender=Arquivo)
def apagar_midia_substituida(sender, instance, **kwargs):
    """Arquivo trocado (novo upload no mesmo registro): o antigo sai do
    disco."""
    if instance._state.adding or not instance.pk:  # noqa: SLF001
        return
    nome_antigo = (
        Arquivo.objects.filter(pk=instance.pk)
        .values_list("arquivo_url", flat=True)
        .first()
    )
    if nome_antigo and nome_antigo != instance.arquivo_url.name:
        apagar_arquivo(nome_antigo)
