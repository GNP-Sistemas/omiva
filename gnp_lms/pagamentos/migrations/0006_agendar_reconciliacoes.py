from django.db import migrations
from django.utils import timezone

# Agenda inicial das reconciliações no django-celery-beat. Depois de criadas,
# os intervalos são ajustados pelo admin (Periodic tasks) e o beat aplica a
# mudança sem reiniciar.
AGENDA = [
    # Pagamentos PENDENTE cujo webhook não chegou: consulta o provedor e
    # corrige o status (ver pagamentos/services.py).
    (
        "pagamentos-reconciliar-pendentes",
        "gnp_lms.pagamentos.tasks.reconciliar_pagamentos_pendentes",
        5,
    ),
    # Pagamentos APROVADO/EM_DISPUTA cujo webhook de estorno/disputa se
    # perdeu (refund.*, charge.dispute.*): consulta refunds.list/disputes.list
    # por Pagamento numa janela de 120 dias (prazo típico de chargeback) e
    # corrige o status. Rede de segurança completa; roda 1x/dia por ser uma
    # consulta por Pagamento (mais cara que a de baixo).
    (
        "pagamentos-reconciliar-estornos-disputas",
        "gnp_lms.pagamentos.tasks.reconciliar_estornos_disputas",
        24 * 60,
    ),
    # Mesmo objetivo, mais barata: busca em lote os eventos de estorno/disputa
    # que a Stripe não conseguiu entregar (events.list com
    # delivery_success=False) e reprocessa pelo caminho do webhook. Roda com
    # mais frequência para pegar webhooks recém-perdidos sem esperar o ciclo
    # diário, mas a API de eventos da Stripe só cobre os últimos 30 dias —
    # não substitui a tarefa acima.
    (
        "pagamentos-reconciliar-eventos-nao-entregues",
        "gnp_lms.pagamentos.tasks.reconciliar_eventos_nao_entregues",
        4 * 60,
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
        ("pagamentos", "0005_pagamento_id_transacao_externo_estornar"),
        ("django_celery_beat", "0019_alter_periodictasks_options"),
    ]

    operations = [migrations.RunPython(agendar, desagendar)]
