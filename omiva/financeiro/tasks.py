from celery import shared_task
from django.contrib.auth import get_user_model

from omiva.financeiro import services
from omiva.pagamentos.gateways import RecebedorFalhou

# Enfileirada quando o usuário vira produtor (usuarios.views.QueroVenderView)
# e, por criar_contas_do_gateway, quando a equipe troca o gateway padrão no
# painel. Uma falha do gateway é tentada de novo com espera crescente; a
# chave de idempotência do recebedor evita criar dois no provedor.


@shared_task(
    bind=True,
    autoretry_for=(RecebedorFalhou,),
    retry_backoff=60,
    retry_backoff_max=60 * 60,
    max_retries=8,
)
def criar_conta_recebimento(self, usuario_id, provedor):
    usuario = get_user_model().objects.get(pk=usuario_id)
    services.criar_conta_recebimento(usuario, provedor)


@shared_task
def criar_contas_do_gateway(provedor):
    """Uma task por produtor ativo sem conta no `provedor`."""
    ids = list(services.produtores_sem_conta(provedor))
    for usuario_id in ids:
        criar_conta_recebimento.delay(usuario_id, provedor)
    return len(ids)


# Agendada pelo django-celery-beat (financeiro/migrations/0002_agendar_conferencia.py).


@shared_task(acks_late=True, soft_time_limit=9 * 60, time_limit=10 * 60)
def conferir_saldos():
    return services.conferir_saldos()
