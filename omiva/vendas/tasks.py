from celery import shared_task

from omiva.core.emails import enviar_email
from omiva.pagamentos.models import Pagamento
from omiva.vendas.acesso import link_do_pedido
from omiva.vendas.models import Pedido


# E-mail "pedido recebido" ao comprador. Enfileirado depois do commit
# (core.emails.agendar_email) pelo checkout (vendas.checkout.fechar_pedido).
# O link abre o pedido sem login (vendas.acesso), para quem comprou sem conta
# voltar a ele e pagar. Pedido já pago quando a task roda (cartão aprovado na
# hora) não recebe o e-mail: o de pagamento confirmado já basta.
@shared_task(bind=True, max_retries=5)
def enviar_email_pedido_criado(self, pedido_id):
    pedido = Pedido.objects.select_related("usuario").get(pk=pedido_id)
    email = pedido.email_contato
    pago = pedido.pagamentos.filter(status=Pagamento.Status.APROVADO).exists()
    if not email or pago:
        return
    enviar_email(
        self,
        "vendas/email/pedido_criado",
        email,
        {"pedido": pedido, "url_pedido": link_do_pedido(pedido)},
    )
