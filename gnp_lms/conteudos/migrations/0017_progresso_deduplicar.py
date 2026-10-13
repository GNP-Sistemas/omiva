from django.db import migrations


def deduplicar(apps, schema_editor):
    """Antes da UniqueConstraint(usuario, aula) de Progresso (issue #223):
    fica um registro por par, o concluído ou, sem conclusão, o mais recente."""
    Progresso = apps.get_model("conteudos", "Progresso")
    par_atual = None
    for progresso in Progresso.objects.order_by(
        "usuario_id", "aula_id", "-concluido", "-data_atualizacao", "-pk"
    ):
        par = (progresso.usuario_id, progresso.aula_id)
        if par == par_atual:
            progresso.delete()
        par_atual = par


class Migration(migrations.Migration):
    dependencies = [
        ("conteudos", "0016_video_aula_onetoone"),
    ]

    operations = [
        migrations.RunPython(deduplicar, migrations.RunPython.noop),
    ]
