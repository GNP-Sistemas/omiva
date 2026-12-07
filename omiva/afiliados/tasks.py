"""E-mails da afiliação (#10), enfileirados por core.emails.agendar_email
depois do commit. Cada task confere o estado atual antes de enviar: uma
decisão desfeita até a task rodar não sai por e-mail."""

from celery import shared_task

from omiva.afiliados.models import Afiliacao
from omiva.core.emails import enviar_email
from omiva.core.emails import url_absoluta
from omiva.financeiro.rateio import de_centavos
from omiva.pagamentos.models import Pagamento


@shared_task(bind=True, max_retries=5)
def enviar_email_pedido_afiliacao(self, afiliacao_id):
    """Ao produtor, quando alguém pede afiliação a um produto com
    aprovação."""
    afiliacao = Afiliacao.objects.select_related(
        "usuario", "produto__produtor__usuario"
    ).get(pk=afiliacao_id)
    if afiliacao.status != Afiliacao.Status.PENDENTE:
        return
    enviar_email(
        self,
        "afiliados/email/pedido_afiliacao",
        afiliacao.produto.produtor.usuario.email,
        {
            "afiliacao": afiliacao,
            "url_afiliados": url_absoluta(
                "produtor_afiliados:produto", pk=afiliacao.produto_id
            ),
        },
    )


@shared_task(bind=True, max_retries=5)
def enviar_email_afiliacao_decidida(self, afiliacao_id, status):
    """Ao afiliado, quando o produtor aprova ou recusa o pedido dele.
    `status` é o da decisão: se ela mudou até a task rodar, nada sai."""
    afiliacao = Afiliacao.objects.select_related("usuario", "produto").get(
        pk=afiliacao_id
    )
    if afiliacao.status != status or status not in (
        Afiliacao.Status.APROVADA,
        Afiliacao.Status.RECUSADA,
    ):
        return
    enviar_email(
        self,
        "afiliados/email/afiliacao_decidida",
        afiliacao.usuario.email,
        {
            "afiliacao": afiliacao,
            "aprovada": afiliacao.aprovada,
            "url_afiliacoes": url_absoluta("afiliados:minhas"),
            "url_vitrine": url_absoluta("afiliados:vitrine"),
        },
    )


@shared_task(bind=True, max_retries=5)
def enviar_email_comissao(self, pagamento_id):
    """Ao afiliado, na venda aprovada com comissão. Se o pagamento deixou
    de estar aprovado até a task rodar (estorno, disputa), nada sai."""
    pagamento = Pagamento.objects.select_related("pedido", "rateio__afiliado").get(
        pk=pagamento_id
    )
    rateio = getattr(pagamento, "rateio", None)
    if (
        pagamento.status != Pagamento.Status.APROVADO
        or rateio is None
        or rateio.afiliado is None
        or not rateio.afiliado_centavos
    ):
        return
    enviar_email(
        self,
        "afiliados/email/comissao",
        rateio.afiliado.email,
        {
            "pedido": pagamento.pedido,
            "produto": pagamento.pedido.itens.select_related("produto").first().produto,
            "comissao": de_centavos(rateio.afiliado_centavos),
            "garantia_ate": pagamento.garantia_ate,
            "url_recebimentos": url_absoluta("recebimentos:recebimentos"),
        },
    )
