"""Checkout por produto e compra sem conta (#7), de ponta a ponta com o
GatewayFalso: fechar o pedido, pagar, aprovar, criar a conta e o primeiro
acesso."""

from __future__ import annotations

import re
import uuid
from datetime import timedelta
from decimal import Decimal
from http import HTTPStatus
from unittest.mock import patch

import pytest
from allauth.account.models import EmailAddress
from django.contrib.messages import get_messages
from django.urls import reverse
from django.utils import timezone

from omiva.conteudos.models import ProdutoUsuario
from omiva.conteudos.tests.factories import ProdutoFactory
from omiva.core.models import ConfiguracaoPagamentos
from omiva.core.models import ConfiguracaoVendas
from omiva.financeiro.services import opcoes_de_parcelamento
from omiva.pagamentos.gateways.falso import TOKEN_RECUSADO
from omiva.pagamentos.gateways.falso import GatewayFalso
from omiva.pagamentos.models import Pagamento
from omiva.usuarios.models import Usuario
from omiva.usuarios.primeiro_acesso import link_primeiro_acesso
from omiva.usuarios.tests.factories import DadosCadastraisFactory
from omiva.usuarios.tests.factories import ProdutorFactory
from omiva.usuarios.tests.factories import UsuarioFactory
from omiva.vendas.acesso import link_do_pedido
from omiva.vendas.models import Pedido
from omiva.vendas.tests.factories import CPF_VALIDO
from omiva.vendas.tests.factories import CupomFactory

pytestmark = pytest.mark.django_db

Status = Pagamento.Status


@pytest.fixture
def produto():
    return ProdutoFactory(nome="Curso de Teste", preco=Decimal("100.00"))


@pytest.fixture
def gateway():
    """GatewayFalso único da requisição, para conferir as chamadas."""
    falso = GatewayFalso()
    with (
        patch("omiva.pagamentos.views.obter_gateway", return_value=falso),
        patch("omiva.vendas.views_checkout.obter_gateway", return_value=falso),
    ):
        yield falso


def _url(produto):
    return reverse("checkout:produto", kwargs={"slug": produto.slug})


def _dados(**campos):
    return {
        "nome": "Maria  da Silva",
        "email": "Maria@Example.com",
        "cpf": "529.982.247-25",
        "telefone": "(11) 98765-4321",
        "cupom": "",
        "meio": "pix",
        "chave": str(uuid.uuid4()),
        **campos,
    }


def _comprar(client, produto, **campos):
    return client.post(_url(produto), _dados(**campos))


def _mensagens(response):
    return [str(m) for m in get_messages(response.wsgi_request)]


def _aprovar_pix(client, pedido):
    pagamento = pedido.pagamentos.get()
    return client.post(
        reverse(
            "pagamentos:gateway_falso_cobranca", kwargs={"pagamento_pk": pagamento.pk}
        ),
        {"acao": "aprovar"},
    )


class TestPaginaDoCheckout:
    def test_visitante_ve_os_dados_os_meios_e_as_parcelas(self, client, produto):
        response = client.get(_url(produto))

        assert response.status_code == HTTPStatus.OK
        html = response.content.decode()
        assert "Curso de Teste" in html
        assert 'name="cpf"' in html
        assert 'value="pix"' in html
        assert 'value="cartao"' in html
        assert "tokenizacao_falsa.js" in html
        assert "À vista: R$ 100,00" in html
        assert "12x de R$ 10,04 (total R$ 120,48)" in html
        assert 'name="chave"' in html

    def test_usuario_logado_ve_os_dados_da_conta(self, client, produto):
        usuario = UsuarioFactory(
            nome_completo="Ana Lima", cpf=CPF_VALIDO, telefone="11912345678"
        )
        client.force_login(usuario)

        response = client.get(_url(produto))

        form = response.context["form"]
        assert form.fields["email"].disabled
        assert form.initial["email"] == usuario.email
        assert form.initial["nome"] == "Ana Lima"
        assert not form.fields["nome"].disabled
        assert form.initial["cpf"] == CPF_VALIDO
        assert form.initial["telefone"] == "11912345678"

    def test_mostra_por_quem_vende(self, client, produto):
        """#30: o "Por" vem de `Produtor.nome_publico`."""
        usuario = produto.produtor.usuario
        usuario.nome_completo = "Ana Souza"
        usuario.save()

        assert "Por Ana Souza" in client.get(_url(produto)).text

    def test_sem_nome_do_produtor_o_por_some(self, client, produto):
        usuario = produto.produtor.usuario
        usuario.nome_completo = ""
        usuario.save()

        html = client.get(_url(produto)).text

        assert not re.search(r'<p class="text-muted small">\s*Por\b', html)

    def test_produto_fora_de_venda_volta_para_a_pagina_dele(self, client, produto):
        dono = produto.produtor.usuario
        produto.publicado = False
        produto.save()
        client.force_login(dono)

        response = client.get(_url(produto))

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse("produtos:detalhar", kwargs={"pk": produto.pk})

    def test_produto_inexistente_ou_invisivel_da_404(self, client, produto):
        produto.publicado = False
        produto.save()

        assert client.get(_url(produto)).status_code == HTTPStatus.NOT_FOUND
        url = reverse("checkout:produto", kwargs={"slug": "nao-existe"})
        assert client.get(url).status_code == HTTPStatus.NOT_FOUND

    def test_quem_ja_possui_vai_para_o_produto(self, client, produto):
        usuario = UsuarioFactory()
        ProdutoUsuario.objects.create(usuario=usuario, produto=produto)
        client.force_login(usuario)

        response = client.post(_url(produto), _dados())

        assert response.status_code == HTTPStatus.FOUND
        assert "Você já possui este produto." in _mensagens(response)
        assert not Pedido.objects.exists()

    def test_dono_nao_compra_o_proprio_produto(self, client, produto):
        client.force_login(produto.produtor.usuario)

        response = client.get(_url(produto))

        assert response.status_code == HTTPStatus.FOUND
        assert not Pedido.objects.exists()

    def test_botao_comprar_da_pagina_do_produto(self, client, produto):
        response = client.get(reverse("produtos:detalhar", kwargs={"pk": produto.pk}))

        assert _url(produto) in response.content.decode()


class TestCompraSemContaComPix:
    def test_fecha_o_pedido_e_mostra_o_pix(
        self, client, produto, gateway, mailoutbox, django_capture_on_commit_callbacks
    ):
        with django_capture_on_commit_callbacks(execute=True):
            response = _comprar(client, produto)

        assert response.status_code == HTTPStatus.OK
        assert "pagamentos/pagamento_checkout_pix.html" in [
            t.name for t in response.templates
        ]
        pedido = Pedido.objects.get()
        assert pedido.usuario is None
        assert pedido.comprador_nome == "Maria da Silva"
        assert pedido.comprador_email == "maria@example.com"
        assert pedido.comprador_cpf == CPF_VALIDO
        assert pedido.comprador_telefone == "11987654321"
        assert pedido.preco == Decimal("100.00")
        assert list(pedido.itens.values_list("produto_id", flat=True)) == [produto.pk]
        assert not Usuario.objects.filter(email="maria@example.com").exists()

        (metodo, argumentos), *_ = [
            c for c in gateway.chamadas if c[0] == "criar_cobranca"
        ]
        comprador = argumentos["comprador"]
        assert comprador.email == "maria@example.com"
        assert comprador.documento == CPF_VALIDO
        assert comprador.telefone == "11987654321"

        (email,) = mailoutbox
        assert email.to == ["maria@example.com"]
        assert f"Pedido #{pedido.pk} recebido" in email.subject

    def test_aprovacao_cria_a_conta_e_manda_o_primeiro_acesso(
        self, client, produto, mailoutbox, django_capture_on_commit_callbacks
    ):
        _comprar(client, produto)
        pedido = Pedido.objects.get()

        with django_capture_on_commit_callbacks(execute=True):
            _aprovar_pix(client, pedido)

        pedido.refresh_from_db()
        usuario = pedido.usuario
        assert usuario.email == "maria@example.com"
        assert usuario.nome_completo == "Maria da Silva"
        assert usuario.cpf == CPF_VALIDO
        assert not usuario.has_usable_password()
        assert ProdutoUsuario.objects.filter(usuario=usuario, produto=produto).exists()
        endereco = EmailAddress.objects.get(user=usuario)
        assert endereco.primary
        assert not endereco.verified

        (confirmacao,) = [m for m in mailoutbox if "confirmado" in m.subject]
        assert confirmacao.to == ["maria@example.com"]
        assert "Criar minha senha" in confirmacao.body
        assert "/usuarios/primeiro-acesso/" in confirmacao.body

    def test_pagina_do_pix_mostra_para_onde_vai_o_acesso(self, client, produto):
        _comprar(client, produto)
        pedido = Pedido.objects.get()
        _aprovar_pix(client, pedido)

        pagamento = pedido.pagamentos.get()
        response = client.get(
            reverse(
                "pagamentos:pagamento_retorno", kwargs={"pagamento_pk": pagamento.pk}
            )
        )

        html = response.content.decode()
        assert "Pagamento aprovado!" in html
        assert "Enviamos para maria@example.com" in html

    def test_email_de_uma_conta_existente_vai_para_ela(
        self, client, produto, mailoutbox, django_capture_on_commit_callbacks
    ):
        existente = UsuarioFactory(email="maria@example.com", nome_completo="")
        _comprar(client, produto)
        pedido = Pedido.objects.get()
        assert pedido.usuario is None

        with django_capture_on_commit_callbacks(execute=True):
            _aprovar_pix(client, pedido)

        pedido.refresh_from_db()
        assert pedido.usuario == existente
        assert Usuario.objects.filter(email__iexact="maria@example.com").count() == 1
        assert ProdutoUsuario.objects.filter(
            usuario=existente, produto=produto
        ).exists()
        (confirmacao,) = [m for m in mailoutbox if "confirmado" in m.subject]
        assert "Criar minha senha" not in confirmacao.body
        # A conta existente não ganha os dados digitados por um visitante,
        # nem o nome (#30): o e-mail digitado não prova que a conta é dele.
        existente.refresh_from_db()
        assert existente.cpf == ""
        assert existente.nome_completo == ""

    def test_pagina_do_pedido_pela_sessao(self, client, produto):
        _comprar(client, produto)
        pedido = Pedido.objects.get()

        response = client.get(
            reverse("vendas:pedido_detalhar", kwargs={"pk": pedido.pk})
        )

        assert response.status_code == HTTPStatus.OK

    def test_outro_navegador_nao_ve_o_pedido(self, client, produto):
        _comprar(client, produto)
        pedido = Pedido.objects.get()
        client.cookies.clear()

        url = reverse("vendas:pedido_detalhar", kwargs={"pk": pedido.pk})
        response = client.get(url)
        assert response.status_code == HTTPStatus.FOUND
        assert response.url.startswith(reverse("account_login"))
        status = reverse("pagamentos:pedido_status", kwargs={"pedido_pk": pedido.pk})
        assert client.get(status).status_code == HTTPStatus.NOT_FOUND
        iniciar = reverse(
            "pagamentos:pagamento_iniciar", kwargs={"pedido_pk": pedido.pk}
        )
        assert client.post(iniciar, {"meio": "pix"}).status_code == HTTPStatus.NOT_FOUND


class TestCompraComCartao:
    def test_parcelado_com_juros_bate_com_a_simulacao(self, client, produto, gateway):
        response = _comprar(
            client, produto, meio="cartao", parcelas="3", token_cartao="tok_falso_4242"
        )

        assert response.status_code == HTTPStatus.FOUND
        pagamento = Pagamento.objects.get()
        (opcao,) = [
            o
            for o in opcoes_de_parcelamento(
                Decimal("100.00"), parcelas_sem_juros=1, parcelas_max=12
            )
            if o.parcelas == 3  # noqa: PLR2004
        ]
        assert opcao.com_juros
        assert pagamento.parcelas == 3  # noqa: PLR2004
        assert pagamento.valor == opcao.total
        assert pagamento.rateio.total_centavos == int(opcao.total * 100)
        (_, argumentos), *_ = [c for c in gateway.chamadas if c[0] == "criar_cobranca"]
        assert argumentos["token_cartao"] == "tok_falso_4242"

        retorno = client.get(response.url)
        pagamento.refresh_from_db()
        assert pagamento.status == Status.APROVADO
        assert "Pagamento aprovado!" in retorno.content.decode()

    def test_sem_juros_do_produtor(self, client, produto):
        produto.parcelas_sem_juros = 3
        produto.save()

        _comprar(
            client, produto, meio="cartao", parcelas="3", token_cartao="tok_falso_4242"
        )

        pagamento = Pagamento.objects.get()
        assert pagamento.pedido.parcelas_sem_juros == 3  # noqa: PLR2004
        assert pagamento.valor == Decimal("100.00")
        assert pagamento.rateio.sem_juros
        assert pagamento.rateio.produtor_centavos < 100_00 - 11_89

    def test_pagina_mostra_as_parcelas_sem_juros(self, client, produto):
        produto.parcelas_sem_juros = 2
        produto.save()

        html = client.get(_url(produto)).content.decode()

        assert "2x de R$ 50,00 sem juros" in html
        assert "3x de R$ " in html
        assert "(total R$ " in html

    def test_parcelamento_fora_das_opcoes_e_recusado(self, client, produto):
        configuracao = ConfiguracaoPagamentos.carregar()
        configuracao.valor_minimo_parcela = Decimal("40.00")
        configuracao.save()

        response = _comprar(
            client, produto, meio="cartao", parcelas="3", token_cartao="tok_falso_4242"
        )

        assert "Escolha um meio de pagamento válido." in _mensagens(response)
        assert not Pagamento.objects.exists()

    def test_cartao_recusado(self, client, produto):
        response = _comprar(
            client, produto, meio="cartao", parcelas="1", token_cartao=TOKEN_RECUSADO
        )

        retorno = client.get(response.url)
        assert Pagamento.objects.get().status == Status.RECUSADO
        assert "Pagamento recusado" in retorno.content.decode()

    def test_cartao_sem_token_abre_o_formulario_do_cartao(self, client, produto):
        response = _comprar(client, produto, meio="cartao", parcelas="1")

        assert response.status_code == HTTPStatus.OK
        assert "pagamentos/pagamento_checkout_cartao.html" in [
            t.name for t in response.templates
        ]
        assert not Pagamento.objects.exists()


class TestUsuarioLogado:
    def test_compra_sem_redigitar_e_completa_a_conta(self, client, produto):
        usuario = UsuarioFactory(nome_completo="Ana Lima")
        client.force_login(usuario)
        dados = _dados(email="outro@example.com")

        client.post(_url(produto), dados)

        pedido = Pedido.objects.get()
        assert pedido.usuario == usuario
        # O e-mail é sempre o da conta, mesmo que o POST traga outro.
        assert pedido.comprador_email == usuario.email
        assert pedido.comprador_nome == "Maria da Silva"
        usuario.refresh_from_db()
        # O nome é um só (#30): o digitado vira o da conta.
        assert usuario.nome_completo == "Maria da Silva"
        assert usuario.cpf == CPF_VALIDO
        assert usuario.telefone == "11987654321"

    def test_cpf_e_celular_ja_preenchidos_nao_mudam(self, client, produto):
        usuario = UsuarioFactory(cpf="11144477735", telefone="11912345678")
        client.force_login(usuario)

        client.post(_url(produto), _dados())

        usuario.refresh_from_db()
        assert usuario.cpf == "11144477735"
        assert usuario.telefone == "11912345678"


class TestNomeDoRecebedor:
    """#30: o gateway já tem o cadastro de quem é recebedor com o nome da
    conta, então o checkout não o troca."""

    @pytest.fixture
    def recebedor(self):
        return DadosCadastraisFactory(usuario__nome_completo="Ana Lima").usuario

    def test_nome_valido_vem_bloqueado(self, client, produto, recebedor):
        client.force_login(recebedor)

        form = client.get(_url(produto)).context["form"]

        assert form.fields["nome"].disabled
        assert form.initial["nome"] == "Ana Lima"
        assert form.fields["nome"].help_text == "Para trocar, edite seu perfil."

    def test_nome_enviado_e_ignorado(self, client, produto, recebedor):
        client.force_login(recebedor)

        client.post(_url(produto), _dados(nome="Outra Pessoa"))

        recebedor.refresh_from_db()
        assert recebedor.nome_completo == "Ana Lima"
        assert Pedido.objects.get().comprador_nome == "Ana Lima"

    def test_produtor_sem_dados_cadastrais_tambem_e_recebedor(self, client, produto):
        produtor = ProdutorFactory(usuario__nome_completo="Ana Lima").usuario
        client.force_login(produtor)

        client.post(_url(produto), _dados(nome="Outra Pessoa"))

        produtor.refresh_from_db()
        assert produtor.nome_completo == "Ana Lima"

    @pytest.mark.parametrize("nome_da_conta", ["", "Ana"])
    def test_sem_nome_valido_o_digitado_vai_para_a_conta(
        self, client, produto, recebedor, nome_da_conta
    ):
        Usuario.objects.filter(pk=recebedor.pk).update(nome_completo=nome_da_conta)
        client.force_login(recebedor)

        form = client.get(_url(produto)).context["form"]
        client.post(_url(produto), _dados())

        assert not form.fields["nome"].disabled
        recebedor.refresh_from_db()
        assert recebedor.nome_completo == "Maria da Silva"


class TestDuplicidade:
    def test_mesmo_envio_devolve_o_mesmo_pedido(self, client, produto, gateway):
        dados = _dados()

        client.post(_url(produto), dados)
        client.post(_url(produto), dados)

        assert Pedido.objects.count() == 1
        assert Pagamento.objects.count() == 1

    def test_duas_abas_reaproveitam_o_pedido_em_aberto(self, client, produto):
        _comprar(client, produto)
        _comprar(client, produto)

        assert Pedido.objects.count() == 1
        assert Pagamento.objects.count() == 1

    def test_outro_navegador_com_o_mesmo_email_abre_outro_pedido(self, client, produto):
        _comprar(client, produto)
        client.cookies.clear()

        _comprar(client, produto)

        assert Pedido.objects.count() == 2  # noqa: PLR2004

    def test_pedido_vencido_nao_e_reaproveitado(self, client, produto):
        _comprar(client, produto)
        Pedido.objects.update(data_criacao=timezone.now() - timedelta(days=2))

        _comprar(client, produto)

        assert Pedido.objects.count() == 2  # noqa: PLR2004

    def test_chave_de_outro_checkout_e_recusada(self, client, produto):
        dados = _dados()
        client.post(_url(produto), dados)
        outro = ProdutoFactory()

        response = client.post(_url(outro), dados)

        assert response.status_code == HTTPStatus.OK
        assert "Este formulário expirou" in response.content.decode()
        assert Pedido.objects.count() == 1


class TestGarantia:
    """Garantia do produto (#9): aparece na compra e fica congelada no
    pedido."""

    def test_aparece_no_checkout_e_na_pagina_do_produto(self, client, produto):
        produto.garantia_dias = 30
        produto.save()

        checkout = client.get(_url(produto)).content.decode()
        pagina = client.get(
            reverse("produtos:detalhar", kwargs={"pk": produto.pk})
        ).content.decode()

        assert "Garantia de 30 dias" in checkout
        assert "Garantia de 30 dias" in pagina

    def test_vale_a_do_momento_da_compra(self, client, produto):
        produto.garantia_dias = 30
        produto.save()
        _comprar(client, produto)
        produto.garantia_dias = 7
        produto.save()

        pedido = Pedido.objects.get()
        _aprovar_pix(client, pedido)

        pagamento = pedido.pagamentos.get()
        assert pedido.garantia_dias == 30  # noqa: PLR2004
        assert pagamento.garantia_ate == pagamento.aprovado_em + timedelta(days=30)

    def test_garantia_mudada_abre_outro_pedido(self, client, produto):
        _comprar(client, produto)
        produto.garantia_dias = 15
        produto.save()

        _comprar(client, produto)

        assert list(
            Pedido.objects.order_by("pk").values_list("garantia_dias", flat=True)
        ) == [7, 15]


class TestCupom:
    def test_cupom_valido_da_desconto(self, client, produto):
        CupomFactory(produtor=produto.produtor, codigo="PROMO10", valor=Decimal("10"))

        _comprar(client, produto, cupom="promo10")

        pedido = Pedido.objects.get()
        assert pedido.preco == Decimal("90.00")
        assert pedido.descontos.get().valor == Decimal("10.00")

    @pytest.mark.parametrize(
        ("campos", "mensagem"),
        [
            ({"codigo": "OUTRO"}, "Cupom inválido ou fora da validade."),
            ({"ativo": False}, "Cupom inválido ou fora da validade."),
            ({"valor": Decimal("100")}, "Este cupom não pode ser usado neste produto."),
        ],
    )
    def test_cupom_recusado(self, client, produto, campos, mensagem):
        CupomFactory(produtor=produto.produtor, **{"codigo": "PROMO", **campos})

        response = _comprar(client, produto, cupom="PROMO")

        assert response.status_code == HTTPStatus.OK
        assert mensagem in response.content.decode()
        assert not Pedido.objects.exists()

    def test_cupom_de_outro_produtor_nao_vale(self, client, produto):
        CupomFactory(codigo="PROMO")

        response = _comprar(client, produto, cupom="PROMO")

        assert "Cupom inválido ou fora da validade." in response.content.decode()

    def test_cupom_esgotado(self, client, produto):
        cupom = CupomFactory(produtor=produto.produtor, codigo="PROMO", uso_maximo=1)
        _comprar(client, produto, cupom="PROMO")
        client.cookies.clear()

        response = _comprar(client, produto, cupom="PROMO", email="outra@example.com")

        assert "Este cupom esgotou." in response.content.decode()
        assert cupom.pedido_descontos.count() == 1

    def test_pedido_reaproveitado_nao_conta_o_cupom_duas_vezes(self, client, produto):
        CupomFactory(produtor=produto.produtor, codigo="PROMO", uso_maximo=1)

        _comprar(client, produto, cupom="PROMO")
        response = _comprar(client, produto, cupom="PROMO")

        assert "Este cupom esgotou." not in response.content.decode()
        assert Pedido.objects.count() == 1

    def test_aplicar_devolve_preco_e_parcelas(self, client, produto):
        CupomFactory(produtor=produto.produtor, codigo="PROMO10", valor=Decimal("10"))
        url = reverse("checkout:cupom", kwargs={"slug": produto.slug})

        dados = client.post(url, {"cupom": "promo10"}).json()

        assert dados["valido"]
        assert dados["preco"] == "R$ 90,00"
        assert "R$ 10,00 de desconto" in dados["mensagem"]
        assert dados["opcoes"][0] == {"parcelas": 1, "rotulo": "À vista: R$ 90,00"}
        assert not Pedido.objects.exists()

    def test_aplicar_cupom_invalido(self, client, produto):
        url = reverse("checkout:cupom", kwargs={"slug": produto.slug})

        dados = client.post(url, {"cupom": "NADA"}).json()

        assert dados == {
            "valido": False,
            "mensagem": "Cupom inválido ou fora da validade.",
        }


class TestValidacao:
    @pytest.mark.parametrize(
        ("campo", "valor"),
        [
            ("nome", "Maria"),
            ("nome", "Maria 2"),
            ("cpf", "111.111.111-11"),
            ("cpf", "123"),
            ("telefone", "98765-4321"),
        ],
    )
    def test_dado_invalido_nao_fecha_pedido(self, client, produto, campo, valor):
        response = _comprar(client, produto, **{campo: valor})

        assert response.status_code == HTTPStatus.OK
        assert response.context["form"].errors[campo]
        assert not Pedido.objects.exists()


class TestRateLimit:
    @pytest.mark.usefixtures("ratelimit_ligado")
    def test_checkout(self, client, produto):
        for _ in range(10):
            client.post(_url(produto), {})

        assert (
            client.post(_url(produto), {}).status_code == HTTPStatus.TOO_MANY_REQUESTS
        )

    @pytest.mark.usefixtures("ratelimit_ligado")
    def test_cupom(self, client, produto):
        url = reverse("checkout:cupom", kwargs={"slug": produto.slug})
        for _ in range(20):
            client.post(url, {"cupom": "X"})

        assert client.post(url, {"cupom": "X"}).status_code == (
            HTTPStatus.TOO_MANY_REQUESTS
        )

    @pytest.mark.usefixtures("ratelimit_ligado")
    def test_status_do_pedido_por_ip(self, client, produto):
        _comprar(client, produto)
        pedido = Pedido.objects.get()
        url = reverse("pagamentos:pedido_status", kwargs={"pedido_pk": pedido.pk})
        for _ in range(30):
            client.get(url)

        assert client.get(url).status_code == HTTPStatus.TOO_MANY_REQUESTS


class TestLinkDoPedido:
    def test_link_abre_o_pedido_em_outro_navegador(self, client, produto, settings):
        settings.URL_BASE = ""
        _comprar(client, produto)
        pedido = Pedido.objects.get()
        client.cookies.clear()

        response = client.get(link_do_pedido(pedido))

        url_pedido = reverse("vendas:pedido_detalhar", kwargs={"pk": pedido.pk})
        assert response.url == url_pedido
        assert client.get(url_pedido).status_code == HTTPStatus.OK

    def test_link_vencido(self, client, produto, settings):
        settings.URL_BASE = ""
        _comprar(client, produto)
        pedido = Pedido.objects.get()
        link = link_do_pedido(pedido)
        client.cookies.clear()
        horas = ConfiguracaoVendas.carregar().pedido_prazo_pagamento_horas

        with patch("django.core.signing.time.time") as relogio:
            relogio.return_value = timezone.now().timestamp() + (horas + 1) * 3600
            response = client.get(link)

        assert response.url == reverse("account_login")
        assert "Este link do pedido venceu." in " ".join(_mensagens(response))

    def test_email_pedido_criado_leva_o_link(
        self, client, produto, mailoutbox, settings, django_capture_on_commit_callbacks
    ):
        settings.URL_BASE = "https://omiva.test"
        with django_capture_on_commit_callbacks(execute=True):
            _comprar(client, produto)

        (email,) = mailoutbox
        assert "https://omiva.test/vendas/pedidos/acessar/" in email.body


class TestPrimeiroAcesso:
    @pytest.fixture
    def conta(self):
        usuario = Usuario.objects.create_user(email="nova@example.com")
        EmailAddress.objects.create(
            user=usuario, email=usuario.email, primary=True, verified=False
        )
        return usuario

    @pytest.fixture(autouse=True)
    def _url_base(self, settings):
        settings.URL_BASE = ""

    def test_define_a_senha_verifica_o_email_e_entra(self, client, conta):
        response = client.get(link_primeiro_acesso(conta))
        assert response.url == reverse("usuarios:primeiro_acesso_senha")
        assert "primeiro-acesso/definir-senha" in response.url

        response = client.post(
            response.url,
            {"new_password1": "Senha-forte-123", "new_password2": "Senha-forte-123"},
        )

        assert response.url == reverse("conteudos:meus_conteudos")
        conta.refresh_from_db()
        assert conta.check_password("Senha-forte-123")
        assert EmailAddress.objects.get(user=conta).verified
        assert int(client.session["_auth_user_id"]) == conta.pk

    def test_link_so_vale_uma_vez(self, client, conta):
        link = link_primeiro_acesso(conta)
        destino = client.get(link).url
        client.post(
            destino,
            {"new_password1": "Senha-forte-123", "new_password2": "Senha-forte-123"},
        )
        client.logout()

        response = client.get(link)

        assert response.status_code == HTTPStatus.BAD_REQUEST
        assert "Este link não vale mais" in response.content.decode()

    def test_link_vencido(self, client, conta):
        link = link_primeiro_acesso(conta)
        dias = ConfiguracaoVendas.carregar().primeiro_acesso_validade_dias

        with patch("django.core.signing.time.time") as relogio:
            relogio.return_value = timezone.now().timestamp() + (dias + 1) * 86400
            response = client.get(link)

        assert response.status_code == HTTPStatus.BAD_REQUEST

    def test_link_adulterado(self, client, conta):
        link = link_primeiro_acesso(conta)

        response = client.get(re.sub(r"/([^/]+)/$", r"/x\1/", link))

        assert response.status_code == HTTPStatus.BAD_REQUEST

    def test_definir_senha_sem_link_na_sessao(self, client):
        response = client.get(reverse("usuarios:primeiro_acesso_senha"))

        assert response.status_code == HTTPStatus.BAD_REQUEST
