from celery import shared_task
from django.contrib.auth import get_user_model

from omiva.core.emails import enviar_email
from omiva.core.emails import url_absoluta
from omiva.financeiro import services
from omiva.financeiro.models import Repasse
from omiva.financeiro.rateio import de_centavos
from omiva.pagamentos.gateways import RecebedorFalhou

# Enfileirada quando o usuário grava os dados cadastrais ("Quero vender" ou
# "Dados de recebimento", em usuarios.views) e, por criar_contas_do_gateway,
# quando a equipe troca o gateway padrão no painel. Uma falha do gateway é
# tentada de novo com espera crescente; a chave de idempotência do recebedor
# evita criar dois no provedor.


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
    """Uma task por recebedor (produtor ou afiliado) sem conta no
    `provedor`."""
    ids = sorted(services.recebedores_sem_conta(provedor))
    for usuario_id in ids:
        criar_conta_recebimento.delay(usuario_id, provedor)
    return len(ids)


# Agendada pelo django-celery-beat (financeiro/migrations/0002_agendar_conferencia.py).


@shared_task(acks_late=True, soft_time_limit=9 * 60, time_limit=10 * 60)
def conferir_saldos():
    return services.conferir_saldos()


# Enfileirada por services.solicitar_repasse e services.atualizar_repasse,
# depois do commit. `status` é o da mudança que gerou o e-mail.


@shared_task(bind=True, max_retries=5)
def enviar_email_repasse(self, repasse_id, status):
    repasse = Repasse.objects.select_related("usuario").get(pk=repasse_id)
    enviar_email(
        self,
        "financeiro/email/saque",
        repasse.usuario.email,
        {
            "repasse": repasse,
            "status": status,
            "valor": de_centavos(repasse.centavos),
            "taxa": de_centavos(repasse.taxa_centavos),
            "url_recebimentos": url_absoluta("recebimentos:recebimentos"),
        },
    )


# Enfileirada por views_paineis.ContestarView (#11): a contestação de um dia
# da agenda de recebíveis vai para o contato da plataforma, com o que a
# agenda tinha naquele dia no momento do envio.


@shared_task(bind=True, max_retries=5)
def enviar_email_contestacao(self, usuario_id, data_iso, motivo):
    from datetime import date

    from omiva.core.models import ConfiguracaoSistema
    from omiva.financeiro.paineis import agenda_do_dia

    usuario = get_user_model().objects.get(pk=usuario_id)
    data = date.fromisoformat(data_iso)
    enviar_email(
        self,
        "financeiro/email/contestacao",
        ConfiguracaoSistema.carregar().email_contato,
        {
            "recebedor": usuario,
            "data": data,
            "motivo": motivo,
            "dia": agenda_do_dia(usuario, data),
        },
    )
