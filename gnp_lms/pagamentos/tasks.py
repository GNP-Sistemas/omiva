from celery import shared_task

from gnp_lms.pagamentos import services

# Agendada em CELERY_BEAT_SCHEDULE (config/settings/base.py) a cada 10 min.
# acks_late: se o worker morrer no meio, a task volta para a fila — é segura
# de repetir porque cada linha é reconciliada em transação própria e a
# máquina de estados torna a aplicação idempotente.


@shared_task(acks_late=True, soft_time_limit=4 * 60, time_limit=5 * 60)
def reconciliar_pagamentos_pendentes(limite=100, minutos=15, horas_sem_cobranca=24):
    resultado = services.reconciliar_pagamentos_pendentes(
        limite=limite, minutos=minutos
    )
    resultado["cancelados_sem_cobranca"] = services.cancelar_pagamentos_sem_cobranca(
        horas=horas_sem_cobranca,
        limite=limite,
    )
    return resultado
