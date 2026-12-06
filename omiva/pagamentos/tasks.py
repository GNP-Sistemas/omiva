from celery import shared_task

from omiva.core.emails import enviar_email
from omiva.core.emails import url_absoluta
from omiva.core.models import ConfiguracaoVendas
from omiva.pagamentos import services
from omiva.pagamentos.models import Pagamento
from omiva.usuarios.primeiro_acesso import link_primeiro_acesso
from omiva.vendas.compradores import conta_nova

# Agendada pelo django-celery-beat (Periodic tasks no admin; entrada criada
# em pagamentos/migrations/0002_agendar_tarefas.py).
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


# Pagamentos APROVADO/EM_DISPUTA cujo webhook de estorno/disputa se perdeu
# (ver pagamentos/services.py). Agendada como a de cima.


@shared_task(acks_late=True, soft_time_limit=4 * 60, time_limit=5 * 60)
def reconciliar_estornos_disputas(limite=100, dias=120):
    return services.reconciliar_estornos_disputas(limite=limite, dias=dias)


# Pedidos que venceram o prazo de pagamento sem serem pagos (issue #155).
# Agendada como as de cima.


@shared_task(acks_late=True, soft_time_limit=4 * 60, time_limit=5 * 60)
def cancelar_pedidos_vencidos(limite=100):
    return services.cancelar_pedidos_vencidos(limite=limite)


# Enfileirada por services.aplicar_status na aprovação (issue #245), depois do
# commit. Se, até a task rodar (ou numa nova tentativa), o pagamento deixou de
# estar aprovado (estorno, disputa), o e-mail não sai.


@shared_task(bind=True, max_retries=5)
def enviar_email_pagamento_confirmado(self, pagamento_id):
    pagamento = Pagamento.objects.select_related("pedido__usuario").get(pk=pagamento_id)
    pedido = pagamento.pedido
    if pagamento.status != Pagamento.Status.APROVADO or pedido.usuario is None:
        return
    contexto = {
        "pedido": pedido,
        "url_meus_conteudos": url_absoluta("conteudos:meus_conteudos"),
    }
    # Conta criada nesta compra (sem login): o e-mail leva o link para
    # definir a senha.
    if conta_nova(pedido.usuario):
        contexto["url_primeiro_acesso"] = link_primeiro_acesso(pedido.usuario)
        contexto["dias_primeiro_acesso"] = (
            ConfiguracaoVendas.carregar().primeiro_acesso_validade_dias
        )
    enviar_email(
        self,
        "pagamentos/email/pagamento_confirmado",
        pedido.usuario.email,
        contexto,
    )
