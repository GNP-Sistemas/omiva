"""Move os vídeos e arquivos já enviados de MEDIA_ROOT (servido publicamente
em /midia/) para o storage de mídia protegida, com nome uuid (issue #195).

Os vídeos ficam com status_hls PENDENTE; o HLS deles é gerado depois pelo
comando `python manage.py gerar_hls_pendentes` (não dá para depender do
broker do Celery dentro de uma migração).
"""

import logging

from django.core.exceptions import SuspiciousFileOperation
from django.core.files.storage import default_storage
from django.db import migrations

from gnp_lms.conteudos.models import gerar_caminho_midia_protegida_arquivo
from gnp_lms.conteudos.models import gerar_caminho_midia_protegida_video
from gnp_lms.conteudos.storage import storage_midia_protegida

logger = logging.getLogger(__name__)


def _mover(modelo, campo, gerar_caminho):
    protegido = storage_midia_protegida()
    for objeto in modelo.objects.exclude(**{campo: ""}):
        antigo = getattr(objeto, campo).name
        try:
            with default_storage.open(antigo) as conteudo:
                novo = protegido.save(gerar_caminho(objeto, antigo), conteudo)
        except (OSError, SuspiciousFileOperation):
            # Já movido (o nome novo não existe em MEDIA_ROOT) ou arquivo
            # perdido: não há o que mover.
            logger.warning("Mídia não encontrada em MEDIA_ROOT: %s", antigo)
            continue
        modelo.objects.filter(pk=objeto.pk).update(**{campo: novo})
        default_storage.delete(antigo)


def mover_midia(apps, schema_editor):
    _mover(
        apps.get_model("conteudos", "Arquivo"),
        "arquivo_url",
        gerar_caminho_midia_protegida_arquivo,
    )
    _mover(
        apps.get_model("conteudos", "Video"),
        "video_url",
        gerar_caminho_midia_protegida_video,
    )


class Migration(migrations.Migration):
    dependencies = [
        ("conteudos", "0011_midia_protegida_hls"),
    ]

    operations = [
        migrations.RunPython(mover_midia, migrations.RunPython.noop),
    ]
