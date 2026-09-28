from celery import shared_task

from gnp_lms.pagamentos import services

# Agendada pelo django-celery-beat (Periodic tasks no admin; entrada criada
# em pagamentos/migrations/0006_agendar_reconciliacoes.py).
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


# Pagamentos APROVADO/EM_DISPUTA cujo webhook de estorno/disputa se perdeu:
# duas rotinas complementares (ver pagamentos/services.py). Agendadas como
# as de cima.


@shared_task(acks_late=True, soft_time_limit=4 * 60, time_limit=5 * 60)
def reconciliar_estornos_disputas(limite=100, dias=120):
    return services.reconciliar_estornos_disputas(limite=limite, dias=dias)


@shared_task(acks_late=True, soft_time_limit=4 * 60, time_limit=5 * 60)
def reconciliar_eventos_nao_entregues(limite=200, dias=3):
    return services.reconciliar_eventos_nao_entregues(limite=limite, dias=dias)


# Pedidos que venceram o prazo de pagamento sem serem pagos (issue #155).
# Agendada como as de cima (pagamentos/migrations/0007_agendar_cancelamento_pedidos.py).


@shared_task(acks_late=True, soft_time_limit=4 * 60, time_limit=5 * 60)
def cancelar_pedidos_vencidos(limite=100):
    return services.cancelar_pedidos_vencidos(limite=limite)
