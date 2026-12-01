from django.db import migrations
from django.utils import timezone

# Agenda inicial das tarefas periódicas de pagamentos no django-celery-beat.
# Depois de criadas, os intervalos são ajustados no painel de configurações
# (ver pagamentos/configuracoes.py) e o beat aplica a mudança sem reiniciar.
AGENDA = [
    # Pagamentos PENDENTE cujo webhook não chegou: consulta o provedor e
    # corrige o status (ver pagamentos/services.py).
    (
        "pagamentos-reconciliar-pendentes",
        "omiva.pagamentos.tasks.reconciliar_pagamentos_pendentes",
        5,
    ),
    # Pagamentos APROVADO/EM_DISPUTA cujo webhook de estorno/disputa se
    # perdeu: consulta o provedor por Pagamento numa janela de 120 dias
    # (prazo típico de chargeback). Roda 1x/dia por ser uma consulta por
    # Pagamento.
    (
        "pagamentos-reconciliar-estornos-disputas",
        "omiva.pagamentos.tasks.reconciliar_estornos_disputas",
        24 * 60,
    ),
    # Pedidos que venceram o prazo de pagamento sem serem pagos. Um pedido
    # vencido já é recusado no "Pagar agora" antes de a task passar; ela só
    # registra o cancelamento e libera o cupom.
    (
        "pagamentos-cancelar-pedidos-vencidos",
        "omiva.pagamentos.tasks.cancelar_pedidos_vencidos",
        10,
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
        ("pagamentos", "0001_initial"),
        ("django_celery_beat", "0019_alter_periodictasks_options"),
    ]

    operations = [migrations.RunPython(agendar, desagendar)]
