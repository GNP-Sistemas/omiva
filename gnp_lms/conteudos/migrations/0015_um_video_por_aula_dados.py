from django.db import migrations

from gnp_lms.conteudos.storage import apagar_midia_de_video


def manter_so_o_video_mais_recente(apps, schema_editor):
    """Antes de Video.aula virar OneToOne (issue #234): em aula com mais de
    um vídeo, fica o mais recente. Os outros saem com os arquivos, já que o
    post_delete de Video não dispara no model histórico."""
    Video = apps.get_model("conteudos", "Video")
    aula_atual = None
    for video in Video.objects.order_by("aula_id", "-data_criacao", "-pk"):
        if video.aula_id == aula_atual:
            apagar_midia_de_video(video.video_url.name)
            video.delete()
        aula_atual = video.aula_id


class Migration(migrations.Migration):
    dependencies = [
        ("conteudos", "0014_remove_valido_ate"),
    ]

    operations = [
        migrations.RunPython(manter_so_o_video_mais_recente, migrations.RunPython.noop),
    ]
