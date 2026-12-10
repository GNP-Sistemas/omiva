"""Link de afiliado, cookie e atribuição da venda (#10), de ponta a ponta
com o GatewayFalso: clicar no link, fechar o pedido no checkout, pagar e
conferir o rateio, o livro-razão e o e-mail da comissão."""

from __future__ import annotations

import uuid
from decimal import Decimal
from http import HTTPStatus
from unittest.mock import patch

import pytest
from django.urls import reverse

from omiva.afiliados.models import Afiliacao
from omiva.afiliados.models import Clique
from omiva.afiliados.services import nome_do_cookie
from omiva.afiliados.tests.factories import AfiliacaoFactory
from omiva.afiliados.tests.factories import tornar_recebedor
from omiva.conteudos.models import Produto
from omiva.conteudos.tests.factories import ProdutoFactory
from omiva.financeiro.models import ContaRecebimento
from omiva.financeiro.models import Lancamento
from omiva.pagamentos.gateways import Papel
from omiva.pagamentos.gateways import SituacaoRecebedor
from omiva.pagamentos.gateways.falso import GatewayFalso
from omiva.usuarios.models import DadosCadastrais
from omiva.usuarios.tests.factories import UsuarioFactory
from omiva.vendas.models import Pedido

pytestmark = pytest.mark.django_db

Status = Afiliacao.Status
CPF_COMPRADOR = "52998224725"


@pytest.fixture
def produto():
    return ProdutoFactory(
        nome="Curso X",
        preco=Decimal("100.00"),
        afiliacao=Produto.Afiliacao.ABERTA,
        comissao_afiliado=50,
    )


@pytest.fixture
def afiliacao(produto):
    return AfiliacaoFactory(produto=produto, usuario__nome_completo="Ana Afiliada")


@pytest.fixture
def gateway():
    falso = GatewayFalso()
    with (
        patch("omiva.pagamentos.views.obter_gateway", return_value=falso),
        patch("omiva.vendas.views_checkout.obter_gateway", return_value=falso),
    ):
        yield falso


def _link(afiliacao):
    return reverse("afiliados_link:link", kwargs={"codigo": afiliacao.codigo})


def _comprar(client, produto, **campos):
    return client.post(
        reverse("checkout:produto", kwargs={"slug": produto.slug}),
        {
            "nome": "Maria da Silva",
            "email": "maria@example.com",
            "cpf": CPF_COMPRADOR,
            "telefone": "11987654321",
            "cupom": "",
            "meio": "pix",
            "chave": str(uuid.uuid4()),
            **campos,
        },
    )


def _aprovar(client, pedido):
    pagamento = pedido.pagamentos.order_by("-pk").first()
    client.post(
        reverse(
            "pagamentos:gateway_falso_cobranca", kwargs={"pagamento_pk": pagamento.pk}
        ),
        {"acao": "aprovar"},
    )
    pagamento.refresh_from_db()
    return pagamento


class TestLink:
    def test_conta_o_clique_grava_o_cookie_e_leva_ao_produto(
        self, client, afiliacao, produto
    ):
        response = client.get(_link(afiliacao))

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == produto.get_absolute_url()
        cookie = response.cookies[nome_do_cookie(produto.pk)]
        assert cookie["max-age"] == 60 * 24 * 60 * 60
        assert cookie["httponly"]
        assert cookie["samesite"] == "Lax"
        assert afiliacao.codigo in cookie.value
        assert Clique.objects.filter(afiliacao=afiliacao).count() == 1

    def test_prazo_do_cookie_e_o_do_produto(self, client, afiliacao, produto):
        Produto.objects.filter(pk=produto.pk).update(cookie_afiliado_dias=7)

        response = client.get(_link(afiliacao))

        assert response.cookies[nome_do_cookie(produto.pk)]["max-age"] == 7 * 86400

    def test_leva_a_pagina_de_vendas_externa(self, client, afiliacao, produto):
        Produto.objects.filter(pk=produto.pk).update(
            url_pagina_vendas="https://vendas.example/curso"
        )

        response = client.get(_link(afiliacao))

        assert response.url == "https://vendas.example/curso"
        assert nome_do_cookie(produto.pk) in response.cookies

    @pytest.mark.parametrize(
        "status", [Status.PENDENTE, Status.RECUSADA, Status.REVOGADA]
    )
    def test_afiliacao_que_nao_atribui_so_redireciona(
        self, client, afiliacao, produto, status
    ):
        Afiliacao.objects.filter(pk=afiliacao.pk).update(status=status)

        response = client.get(_link(afiliacao))

        assert response.url == produto.get_absolute_url()
        assert nome_do_cookie(produto.pk) not in response.cookies
        assert not Clique.objects.exists()

    def test_produto_fora_de_venda_so_redireciona(self, client, afiliacao, produto):
        Produto.objects.filter(pk=produto.pk).update(publicado=False)

        response = client.get(_link(afiliacao))

        assert nome_do_cookie(produto.pk) not in response.cookies
        assert not Clique.objects.exists()

    def test_codigo_desconhecido_da_404(self, client):
        response = client.get("/a/naoexiste/")

        assert response.status_code == HTTPStatus.NOT_FOUND

    def test_acima_do_limite_redireciona_sem_contar(
        self, client, afiliacao, ratelimit_ligado
    ):
        for _ in range(31):
            response = client.get(_link(afiliacao))

        assert response.status_code == HTTPStatus.FOUND
        assert nome_do_cookie(afiliacao.produto_id) in response.cookies
        assert Clique.objects.count() == 30


class TestAtribuicaoNoCheckout:
    def test_venda_pelo_link_paga_a_comissao_e_avisa_o_afiliado(
        self,
        client,
        gateway,
        afiliacao,
        produto,
        mailoutbox,
        django_capture_on_commit_callbacks,
    ):
        client.get(_link(afiliacao))

        with django_capture_on_commit_callbacks(execute=True):
            _comprar(client, produto)
            pedido = Pedido.objects.get()
            pagamento = _aprovar(client, pedido)

        assert pedido.afiliacao == afiliacao
        assert pedido.comissao_afiliado == 50
        rateio = pagamento.rateio
        assert rateio.afiliado == afiliacao.usuario
        assert rateio.afiliado_centavos == 4405
        assert rateio.produtor_centavos == 4406
        assert rateio.plataforma_centavos == 1189
        assert (
            sum(
                Lancamento.objects.filter(
                    usuario=afiliacao.usuario, papel=Papel.AFILIADO
                ).values_list("centavos", flat=True)
            )
            == 4405
        )
        (email,) = [m for m in mailoutbox if m.to == [afiliacao.usuario.email]]
        assert "Você ganhou uma comissão: Curso X" in email.subject
        assert "R$ 44,05" in email.body
        assert "/recebimentos/" in email.body

    def test_sem_cookie_a_venda_nao_tem_afiliado(self, client, gateway, produto):
        _comprar(client, produto)
        pagamento = _aprovar(client, Pedido.objects.get())

        assert pagamento.pedido.afiliacao is None
        assert pagamento.rateio.afiliado is None
        assert pagamento.rateio.afiliado_centavos == 0

    def test_ultimo_clique_leva_a_venda(self, client, gateway, afiliacao, produto):
        outra = AfiliacaoFactory(produto=produto)
        client.get(_link(afiliacao))
        client.get(_link(outra))

        _comprar(client, produto)

        assert Pedido.objects.get().afiliacao == outra

    def test_visita_direta_nao_apaga_o_cookie(
        self, client, gateway, afiliacao, produto
    ):
        client.get(_link(afiliacao))
        client.get(produto.get_absolute_url())
        client.get(reverse("checkout:produto", kwargs={"slug": produto.slug}))

        _comprar(client, produto)

        assert Pedido.objects.get().afiliacao == afiliacao

    def test_revogada_antes_do_checkout_nao_atribui(
        self, client, gateway, afiliacao, produto
    ):
        client.get(_link(afiliacao))
        Afiliacao.objects.filter(pk=afiliacao.pk).update(status=Status.REVOGADA)

        _comprar(client, produto)

        assert Pedido.objects.get().afiliacao is None

    def test_revogada_depois_do_checkout_continua_do_afiliado(
        self, client, gateway, afiliacao, produto
    ):
        """Decisão 13: o pedido fechado antes da revogação (o Pix pago
        depois) continua do afiliado."""
        client.get(_link(afiliacao))
        _comprar(client, produto)
        Afiliacao.objects.filter(pk=afiliacao.pk).update(status=Status.REVOGADA)

        pagamento = _aprovar(client, Pedido.objects.get())

        assert pagamento.rateio.afiliado == afiliacao.usuario
        assert pagamento.rateio.afiliado_centavos == 4405

    @pytest.mark.parametrize("como", ["email", "cpf_do_perfil", "cpf_do_cadastro"])
    def test_compra_do_proprio_afiliado_nao_gera_comissao(
        self, client, gateway, afiliacao, produto, como
    ):
        afiliado = afiliacao.usuario
        campos = {}
        if como == "email":
            campos["email"] = afiliado.email.upper()
        elif como == "cpf_do_perfil":
            afiliado.cpf = CPF_COMPRADOR
            afiliado.save()
        else:
            DadosCadastrais.objects.filter(usuario=afiliado).update(
                documento=CPF_COMPRADOR
            )
        client.get(_link(afiliacao))

        _comprar(client, produto, **campos)

        assert Pedido.objects.get().afiliacao is None

    def test_afiliado_logado_comprando_nao_gera_comissao(
        self, client, gateway, afiliacao, produto
    ):
        client.force_login(afiliacao.usuario)
        client.get(_link(afiliacao))

        _comprar(client, produto, email=afiliacao.usuario.email)

        assert Pedido.objects.get().afiliacao is None

    def test_afiliado_sem_conta_que_recebe_nao_atribui(
        self, client, gateway, afiliacao, produto
    ):
        client.get(_link(afiliacao))
        ContaRecebimento.objects.filter(usuario=afiliacao.usuario).update(
            situacao=SituacaoRecebedor.RECUSADA
        )

        _comprar(client, produto)

        assert Pedido.objects.get().afiliacao is None

    def test_conta_recusada_na_cobranca_a_venda_segue_sem_afiliado(
        self, client, gateway, afiliacao, produto
    ):
        """Decisão 2: a venda não cai; a comissão fica com o produtor."""
        client.get(_link(afiliacao))
        with patch("omiva.pagamentos.views.afiliado_da_cobranca", return_value=None):
            _comprar(client, produto)

        pagamento = _aprovar(client, Pedido.objects.get())

        assert pagamento.pedido.afiliacao == afiliacao
        assert pagamento.rateio.afiliado is None
        assert pagamento.rateio.produtor_centavos == 8811

    def test_pedido_em_aberto_so_e_reaproveitado_com_o_mesmo_afiliado(
        self, client, gateway, afiliacao, produto
    ):
        dados = {"chave": str(uuid.uuid4())}
        _comprar(client, produto, meio="cartao", **dados)
        client.get(_link(afiliacao))

        _comprar(client, produto, meio="cartao")

        pedidos = list(Pedido.objects.order_by("pk"))
        assert [p.afiliacao for p in pedidos] == [None, afiliacao]

    def test_parcelas_que_a_comissao_nao_fecha_saem_do_checkout(
        self, client, gateway, afiliacao, produto
    ):
        Produto.objects.filter(pk=produto.pk).update(
            parcelas_sem_juros=12, comissao_afiliado=80
        )
        url = reverse("checkout:produto", kwargs={"slug": produto.slug})
        assert "12x de R$ 8,33 sem juros" in client.get(url).text

        client.get(_link(afiliacao))

        assert "12x de R$ 8,33 sem juros" not in client.get(url).text


def test_comissao_sai_na_estimativa_do_produtor(client):
    produto = ProdutoFactory(nome="Curso Z", comissao_afiliado=50)
    tornar_recebedor(UsuarioFactory())
    client.force_login(produto.produtor.usuario)

    response = client.get(reverse("produtor_afiliados:produto", args=[produto.pk]))

    assert "cerca de R$ 44,05 ao afiliado" in response.text


def test_email_da_comissao_nao_sai_se_o_pagamento_foi_estornado(
    client, gateway, afiliacao, produto, mailoutbox
):
    from omiva.afiliados.tasks import enviar_email_comissao
    from omiva.pagamentos.models import Pagamento

    client.get(_link(afiliacao))
    _comprar(client, produto)
    pagamento = _aprovar(client, Pedido.objects.get())
    Pagamento.objects.filter(pk=pagamento.pk).update(status=Pagamento.Status.ESTORNADO)
    mailoutbox.clear()

    enviar_email_comissao.delay(pagamento.pk)

    assert mailoutbox == []
