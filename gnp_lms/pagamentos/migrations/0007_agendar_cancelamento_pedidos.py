from django.db import migrations
from django.utils import timezone

NOME = "pagamentos-cancelar-pedidos-vencidos"
TASK = "gnp_lms.pagamentos.tasks.cancelar_pedidos_vencidos"
# Pedidos que venceram o prazo de pagamento sem serem pagos (ver
# pagamentos/services.py). Um pedido vencido já é recusado no "Pagar agora"
# antes de a task passar; ela só registra o cancelamento e libera o cupom.
MINUTOS = 10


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
    # Ver 0006_agendar_reconciliacoes.py: o modelo histórico não dispara os
    # signals com que o django-celery-beat avisa o beat da mudança.
    PeriodicTasks.objects.update_or_create(
        ident=1, defaults={"last_update": timezone.now()}
    )


class Migration(migrations.Migration):
    dependencies = [
        ("pagamentos", "0006_agendar_reconciliacoes"),
        ("django_celery_beat", "0019_alter_periodictasks_options"),
    ]

    operations = [migrations.RunPython(agendar, desagendar)]
