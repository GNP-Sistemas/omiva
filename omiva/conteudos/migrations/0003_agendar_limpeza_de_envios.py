from django.db import migrations
from django.utils import timezone

# Agenda inicial da limpeza de envios abandonados no django-celery-beat.
# Depois de criada, o intervalo é ajustado no painel de configurações (ver
# conteudos/configuracoes.py).
NOME = "conteudos-limpar-envios-abandonados"
TASK = "omiva.conteudos.tasks.limpar_envios_abandonados"
MINUTOS = 60


def agendar(apps, schema_editor):
    IntervalSchedule = apps.get_model("django_celery_beat", "IntervalSchedule")
    PeriodicTask = apps.get_model("django_celery_beat", "PeriodicTask")
    PeriodicTasks = apps.get_model("django_celery_beat", "PeriodicTasks")
    intervalo, _ = IntervalSchedule.objects.get_or_create(
        every=MINUTOS, period="minutes"
    )
    PeriodicTask.objects.get_or_create(
        name=NOME, defaults={"task": TASK, "interval": intervalo}
    )
    _avisar_beat(PeriodicTasks)


def desagendar(apps, schema_editor):
    PeriodicTask = apps.get_model("django_celery_beat", "PeriodicTask")
    PeriodicTasks = apps.get_model("django_celery_beat", "PeriodicTasks")
    PeriodicTask.objects.filter(name=NOME).delete()
    _avisar_beat(PeriodicTasks)


def _avisar_beat(PeriodicTasks):
    # O modelo histórico não dispara os signals com que o django-celery-beat
    # avisa o beat de que a agenda mudou (PeriodicTasks.update_changed).
    PeriodicTasks.objects.update_or_create(
        ident=1, defaults={"last_update": timezone.now()}
    )


class Migration(migrations.Migration):
    dependencies = [
        ("conteudos", "0002_envio"),
        ("django_celery_beat", "0019_alter_periodictasks_options"),
    ]

    operations = [migrations.RunPython(agendar, desagendar)]
