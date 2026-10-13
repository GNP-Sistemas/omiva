import posixpath
import shutil
from pathlib import Path

from django.db import transaction
from django.db.models.signals import post_delete
from django.db.models.signals import post_save
from django.dispatch import receiver

from gnp_lms.conteudos.models import Aula
from gnp_lms.conteudos.models import AulaUsuario
from gnp_lms.conteudos.models import ModuloUsuario
from gnp_lms.conteudos.models import Video
from gnp_lms.conteudos.storage import storage_midia_protegida


@receiver(post_save, sender=Aula)
def conceder_acesso_aula_aos_donos_do_modulo(sender, instance, created, **kwargs):
    """Libera uma aula recém-criada para quem já possui o módulo dela.

    Sem isso, comprar um módulo só libera as aulas existentes no momento da
    compra: uma aula adicionada depois ficaria invisível para quem já pagou
    pelo módulo até uma nova compra/reconciliação criar o AulaUsuario.
    """
    if not created:
        return

    usuarios_ids = ModuloUsuario.objects.filter(modulo=instance.modulo).values_list(
        "usuario_id", flat=True
    )
    AulaUsuario.objects.bulk_create(
        [
            AulaUsuario(usuario_id=usuario_id, aula=instance)
            for usuario_id in usuarios_ids
        ],
        ignore_conflicts=True,
    )


@receiver(post_save, sender=Video)
def enfileirar_geracao_hls(sender, instance, created, **kwargs):
    """Todo vídeo novo vira HLS; o .mp4 original nunca chega ao aluno."""
    if not created or not instance.video_url:
        return
    from gnp_lms.conteudos.tasks import gerar_hls_video

    transaction.on_commit(lambda: gerar_hls_video.delay(instance.pk))


@receiver(post_delete, sender=Video)
def apagar_midia_do_video(sender, instance, **kwargs):
    """Remove o diretório do vídeo (original + HLS) junto com o registro,
    inclusive quando ele cai em cascata com a aula."""
    nome = instance.video_url.name
    if not nome:
        return
    storage = storage_midia_protegida()
    diretorio = Path(storage.path(posixpath.dirname(nome)))
    raiz = Path(storage.path("videos"))
    if diretorio.parent != raiz:
        # Caminho fora do padrão videos/<uuid>/original.ext (dado antigo):
        # apaga só o arquivo, nunca um diretório compartilhado.
        storage.delete(nome)
        return
    transaction.on_commit(lambda: shutil.rmtree(diretorio, ignore_errors=True))
