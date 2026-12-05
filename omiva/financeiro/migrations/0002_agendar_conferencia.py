from django.db import migrations
from django.utils import timezone

# Agenda inicial da conferência diária de saldos no django-celery-beat. O
# intervalo é ajustado depois no painel de configurações (ver
# financeiro/configuracoes.py), e o beat aplica sem reiniciar.
AGENDA = [
    (
        "financeiro-conferir-saldos",
        "omiva.financeiro.tasks.conferir_saldos",
        24 * 60,
    ),
]


def agendar(apps, schema_editor):
    IntervalSchedule = apps.get_model("django_celery_beat", "IntervalSchedule")
    PeriodicTask = apps.get_model("django_celery_beat", "PeriodicTask")
    PeriodicTasks = apps.get_model("django_celery_beat", "PeriodicTasks")
    for nome, task, minutos in AGENDA:
        intervalo, _ = IntervalSchedule.objects.get_or_create(
            every=minutos, period="minutes"
        )
        PeriodicTask.objects.get_or_create(
            name=nome, defaults={"task": task, "interval": intervalo}
        )
    _avisar_beat(PeriodicTasks)


def desagendar(apps, schema_editor):
    PeriodicTask = apps.get_model("django_celery_beat", "PeriodicTask")
    PeriodicTasks = apps.get_model("django_celery_beat", "PeriodicTasks")
    PeriodicTask.objects.filter(name__in=[nome for nome, _, _ in AGENDA]).delete()
    _avisar_beat(PeriodicTasks)


def _avisar_beat(PeriodicTasks):
    # O modelo histórico não dispara os signals com que o django-celery-beat
    # avisa o beat de que a agenda mudou (PeriodicTasks.update_changed).
    PeriodicTasks.objects.update_or_create(
        ident=1, defaults={"last_update": timezone.now()}
    )


class Migration(migrations.Migration):
    dependencies = [
        ("financeiro", "0001_initial"),
        ("django_celery_beat", "0019_alter_periodictasks_options"),
    ]

    operations = [migrations.RunPython(agendar, desagendar)]
